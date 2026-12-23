"""Artifact-vector tests for the Linak Bed Control protocol helpers."""

from __future__ import annotations

import itertools

import pytest

from custom_components.adjustable_bed.beds.linak.protocol import (
    LINAK_ERROR_NAMES,
    LinakAlarmAction,
    LinakAlarmStep,
    LinakCapabilitySnapshot,
    LinakModelVariant,
    LinakProfile,
    advertises_pairing_window,
    build_automatic_drive,
    build_simultaneous_command,
    build_timer_event,
    build_timer_recurrence,
    decode_error,
    decode_reference,
    decode_timer,
)


def test_reference_vector_decodes_extension_flags_and_speed() -> None:
    """Freeze the modern app's exact four-byte reference vector."""
    state = decode_reference(bytes.fromhex("D2 04 A5 00"))

    assert state.extension == pytest.approx(12.34)
    assert state.raw_extension == 1234
    assert state.status_flags == 5
    assert state.raw_speed == 10
    assert state.speed == pytest.approx(0.9765625)
    assert state.speed_direction == "positive"
    assert state.sls is True
    assert state.end_position_up is False
    assert state.end_position_down is True
    assert state.position_lost is False


@pytest.mark.parametrize(
    ("payload", "raw_extension", "extension"),
    [("FE FF 00 00", 0xFFFE, -0.02), ("FF FF 00 00", 0xFFFF, -0.01)],
)
def test_reference_extension_is_signed(
    payload: str,
    raw_extension: int,
    extension: float,
) -> None:
    """Keep the raw word while publishing sub-zero extension counts as signed."""
    state = decode_reference(bytes.fromhex(payload))

    assert state.raw_extension == raw_extension
    assert state.extension == pytest.approx(extension)


def test_reference_speed_is_sign_extended_but_reported_as_magnitude() -> None:
    """The high twelve bits are signed; the app publishes their magnitude."""
    word = 1234 | (0x0A << 16) | (0xFF6 << 20)
    state = decode_reference(word.to_bytes(4, "little"))

    assert state.raw_speed == -10
    assert state.speed == pytest.approx(0.9765625)
    assert state.speed_direction == "negative"
    assert state.end_position_up is True
    assert state.position_lost is True


@pytest.mark.parametrize("length", [0, 1, 2, 3, 5])
def test_reference_parser_rejects_every_non_four_byte_payload(length: int) -> None:
    with pytest.raises(ValueError, match="exactly 4 bytes"):
        decode_reference(bytes(length))


def test_all_104_error_codes_keep_the_gaps_of_the_apps() -> None:
    """The apps skip 20 to 22 and 97 to 99, so a name's place in the list is not its code."""
    assert sorted(LINAK_ERROR_NAMES) == [*range(1, 20), *range(23, 97), *range(100, 111)]
    assert len(set(LINAK_ERROR_NAMES.values())) == 104
    for code, name in {
        1: "position_lost", 18: "missing_initialisation_plug", 19: "lin_power_below_acceptable_level",
        23: "channel_one_missing", 28: "channel_six_missing", 29: "channel_one_type",
        35: "channel_one_pulse", 41: "channel_one_overload_up", 46: "channel_six_overload_up",
        47: "channel_one_overload_down", 52: "channel_six_overload_down",
        53: "channel_one_anti_collision", 59: "channel_one_sls_activation", 65: "channel_one_b_type",
        71: "channel_one_a_shorted", 72: "channel_one_b_shorted", 82: "channel_six_b_shorted",
        83: "massage", 86: "master", 89: "slave_three", 90: "motor_temp_exceeded", 96: "oem_id",
        100: "forced_initialisation_reference_one", 107: "forced_initialisation_reference_eight",
        108: "error_ref_input", 110: "error_slave_reset",
    }.items():
        assert LINAK_ERROR_NAMES[code] == name
    for code in LINAK_ERROR_NAMES:
        state = decode_error(bytes((1, 0, code, 0xAA)))
        assert state is not None
        assert state.code == code
        assert state.payload == bytes((code, 0xAA))

    assert decode_error(bytes((1, 0, 0))) is None
    assert decode_error(b"") is None
    with pytest.raises(ValueError, match="Unsupported Linak error type"):
        decode_error(bytes((2, 0, 1)))
    for code in (20, 22, 97, 99, 111):
        with pytest.raises(ValueError, match="Unknown Linak error code"):
            decode_error(bytes((1, 0, code)))


def test_timer_builders_match_frozen_vectors() -> None:
    assert build_timer_event(
        3600,
        (LinakAlarmStep(LinakAlarmAction.MEMORY_1),),
    ) == bytes.fromhex("00 10 0E 01 0E 00 01 00")
    assert build_timer_event(
        70000,
        (LinakAlarmStep(LinakAlarmAction.MASSAGE_TOGGLE),),
    ) == bytes.fromhex("01 70 11 01 91 00 01 00")
    assert build_timer_event(
        3600,
        (
            LinakAlarmStep(LinakAlarmAction.MEMORY_1),
            LinakAlarmStep(LinakAlarmAction.LIGHT_TOGGLE, lifetime=2, pause=3),
        ),
    ) == bytes.fromhex("00 10 0E 01 0E 00 01 00 94 00 02 03")
    assert build_timer_recurrence(31, 1440) == bytes.fromhex("10 A0 FD")


def test_timer_parser_covers_info_lifecycle_and_errors() -> None:
    info = decode_timer(bytes.fromhex("20 10 0E 01 0E 00 01 00"))
    assert info.status == "scheduled"
    assert info.enabled is True
    assert info.seconds == 3600
    assert info.first_action == LinakAlarmStep(LinakAlarmAction.MEMORY_1)

    high = decode_timer(bytes.fromhex("21 70 11 01 91 00 02 03"))
    assert high.seconds == 70000
    assert high.first_action == LinakAlarmStep(
        LinakAlarmAction.MASSAGE_TOGGLE,
        lifetime=2,
        pause=3,
    )

    for prefix, status in ((0x80, "elapsed"), (0x90, "interrupted"), (0xA0, "action_done")):
        for offset in range(4):
            state = decode_timer(bytes((prefix + offset,)))
            assert state.status == status
            assert state.timer_index == offset + 1

    for code, name in {
        1: "unsupported_action",
        2: "illegal_length",
        3: "illegal_event_action",
        4: "illegal_recurrence",
    }.items():
        state = decode_timer(bytes((0xFF, code)))
        assert state.status == f"error_{name}"
        assert state.error_code == code


def test_aa_timer_info_uses_signed_time_and_action_bytes() -> None:
    disabled = bytes.fromhex("20 00 80 01")
    enabled = bytes.fromhex("21 00 80 01 0e 00 05 00")
    info = decode_timer(disabled, signed_info=True)
    assert (info.status, info.enabled, info.seconds, info.first_action) == (
        "disabled", False, -32768, None
    )
    info = decode_timer(enabled, signed_info=True)
    assert (info.status, info.enabled, info.seconds) == ("scheduled", True, 32768)
    assert info.timer_index == 1
    assert info.first_action == LinakAlarmStep(LinakAlarmAction.MEMORY_1, lifetime=5)
    action_bytes = bytes.fromhex("20 01 00 01 0e 00 ff 80")
    assert decode_timer(action_bytes, signed_info=True).first_action == LinakAlarmStep(
        LinakAlarmAction.MEMORY_1, lifetime=-1, pause=-128
    )
    assert decode_timer(disabled).seconds == 32768
    assert decode_timer(enabled).seconds == 98304
    assert decode_timer(b"", signed_info=True).status == "error"
    assert decode_timer(enabled + bytes.fromhex("91 00 05 00"), signed_info=True) == info
    for length in range(4, 8):
        with pytest.raises(ValueError, match="action"):
            decode_timer(enabled[:length], signed_info=True)


def test_configuration_and_all_40_two_section_commands() -> None:
    assert build_automatic_drive(True) == bytes.fromhex("89 3B 80 00 01")
    assert build_automatic_drive(False) == bytes.fromhex("89 3B 80 00 00")
    assert build_simultaneous_command("back", True, "legs", False) == bytes.fromhex("35 00")

    axes = ("base", "feet", "head", "legs", "back")
    packets = {
        build_simultaneous_command(first, first_up, second, second_up)
        for first, second in itertools.combinations(axes, 2)
        for first_up in (False, True)
        for second_up in (False, True)
    }
    assert len(packets) == 40
    assert packets == {bytes((opcode, 0)) for opcode in range(0x10, 0x38)}


@pytest.mark.parametrize(
    ("variant", "mask", "axes", "memory_slots"),
    [
        (LinakModelVariant.STANDARD, None, (), 0),
        (LinakModelVariant.TD3, 0, (), 4),
        (LinakModelVariant.ADVANCED, 0xC0, ("back", "legs"), 4),
        (
            LinakModelVariant.ADVANCED_WITH_ALARM,
            0xF8,
            ("back", "legs", "head", "feet", "base"),
            4,
        ),
    ],
)
def test_model_snapshot_gates_exact_axes_and_memories(
    variant: LinakModelVariant,
    mask: int | None,
    axes: tuple[str, ...],
    memory_slots: int,
) -> None:
    snapshot = LinakCapabilitySnapshot(
        model_variant=variant,
        actuator_mask=mask,
        timer_supported=variant is LinakModelVariant.ADVANCED_WITH_ALARM,
        discovery_complete=True,
    )

    assert snapshot.position_axes == axes
    assert snapshot.memory_slots == memory_slots
    assert (
        LinakCapabilitySnapshot.from_mapping(
            snapshot.as_dict(),
            profile=LinakProfile.BED_CONTROL,
        )
        == snapshot
    )


def test_performance_snapshot_has_four_memories_without_position_claims() -> None:
    snapshot = LinakCapabilitySnapshot(
        profile=LinakProfile.PERFORMANCE,
        discovery_complete=True,
    )

    assert snapshot.memory_slots == 4
    assert snapshot.position_axes == ()


@pytest.mark.parametrize(
    ("advertisement", "expected"),
    [
        # Captured from an Advanced controller: after power-on, then afterwards.
        ("020105 020a04 11068af715029c00498a24108a330100fa99", True),
        ("020104 020af8", False),
        # A flags structure without its byte must not read the next length as flags.
        ("0101 03ff0000", False),
        ("", False),
    ],
)
def test_pairing_window_is_the_limited_discoverable_flag(advertisement: str, expected: bool) -> None:
    assert advertises_pairing_window(bytes.fromhex(advertisement)) is expected
    assert advertises_pairing_window(None) is False
