"""Leggett app timer vectors and the additional U-Series BLE parser boundaries."""

import pytest

from custom_components.adjustable_bed.codec.okin_nframe import (
    frame,
    gateway_frame,
    parse_status,
)
from custom_components.adjustable_bed.profiles.okin_nframe import (
    LEGGETT_PROFILES,
    leggett_alarm,
    leggett_sleep_timer,
)


def build_sleep_timer(profile: str, minutes: int, action: int) -> int | bytes:
    """Prodigy packets bypass the envelope, so they are whole frames."""
    word, plain = leggett_sleep_timer(LEGGETT_PROFILES[profile], minutes, action)
    return frame(word) if plain else word


def build_alarm(profile: str, minutes: int | None) -> int:
    return leggett_alarm(LEGGETT_PROFILES[profile], minutes)


@pytest.mark.parametrize("profile", ["prodigy2l", "prodigy2", "prodigy4"])
@pytest.mark.parametrize(
    ("action", "expected"),
    [(1, "0402ff00005a"), (2, "0402ff01005a"), (3, "0402ff02005a"), (4, "0402ff03005a")],
)
def test_prodigy_sleep_bypasses_revision_zero_framing(profile, action, expected):
    # The packet remains six bytes even when ordinary keys use E5 FE 16.
    assert build_sleep_timer(profile, 90, action) == bytes.fromhex(expected)


@pytest.mark.parametrize(
    ("action", "minutes", "expected_key", "r0", "r1"),
    [
        (0, 15, 0xFF10000F, "e5fe16ff10000fe8", "0402ff10000f"),
        (1, 30, 0xFF00001E, "e5fe16ff00001ee9", "0402ff00001e"),
        (2, 45, 0xFF01002D, "e5fe16ff01002dd9", "0402ff01002d"),
        (3, 90, 0xFF02005A, "e5fe16ff02005aab", "0402ff02005a"),
    ],
)
def test_useries_sleep_uses_the_existing_key_revision_builder(
    action, minutes, expected_key, r0, r1
):
    key = build_sleep_timer("useries", minutes, action)
    assert key == expected_key
    assert isinstance(key, int)
    assert gateway_frame(key).hex() == r0
    assert frame(key).hex() == r1


@pytest.mark.parametrize("profile", [key for key in LEGGETT_PROFILES if key != "lp_control"])
def test_alarm_duration_and_profile_specific_stop(profile):
    key = build_alarm(profile, 90)
    assert key == 0xFD00005A
    assert gateway_frame(key).hex() == "e5fe16fd00005aaf"
    assert frame(key).hex() == "0402fd00005a"
    assert build_alarm(profile, 1440) == 0xFD0005A0
    if profile == "useries":
        assert build_alarm(profile, None) == 0xFD000000
        assert gateway_frame(build_alarm(profile, None)).hex() == "e5fe16fd00000009"
    else:
        assert build_alarm(profile, None) == 0xFD200000
        assert gateway_frame(build_alarm(profile, None)).hex() == "e5fe16fd200000e9"
    assert gateway_frame(LEGGETT_PROFILES[profile].keys["sleep_cancel"]).hex() == "e5fe16ff200000e7"


def test_lp_control_sets_its_alarm_with_the_cancel_prefix():
    """LP Control 2.9.0's frozen vector: a 90-minute alarm is 04 02 FD 20 00 5A."""
    assert frame(build_alarm("lp_control", 90)).hex() == "0402fd20005a"
    assert frame(build_alarm("lp_control", None)).hex() == "0402fd200000"


@pytest.mark.parametrize("profile", ["prodigy2l", "prodigy2", "prodigy4"])
def test_sleep_picker_bounds_shared_by_all_prodigy_apps(profile):
    assert build_sleep_timer(profile, 1, 1) == bytes.fromhex("0402ff000001")
    assert build_sleep_timer(profile, 1439, 4) == bytes.fromhex("0402ff03059f")
    # 1440 is a defensive zero-normalization path; the app picker excludes zero.
    for minutes in (0, 1440, -1, True, 1.5):
        with pytest.raises(ValueError, match="sleep minutes"):
            build_sleep_timer(profile, minutes, 1)
    for action in (0, 5, True, 1.5):
        with pytest.raises(ValueError, match="favorite slot"):
            build_sleep_timer(profile, 30, action)


def test_useries_accepts_only_its_actual_picker_actions_and_delays():
    for minutes in (15, 30, 45, 60, 75, 90):
        assert build_sleep_timer("useries", minutes, 0) == 0xFF100000 | minutes
    for minutes in (0, 1, 16, 91, True, 15.5):
        with pytest.raises(ValueError):
            build_sleep_timer("useries", minutes, 0)
    for action in (-1, 4, True, 1.5):
        with pytest.raises(ValueError, match="sleep action"):
            build_sleep_timer("useries", 30, action)
    for minutes in (0, -1, 1441, True, 90.5):
        with pytest.raises(ValueError, match="alarm minutes"):
            build_alarm("useries", minutes)


def test_profile_actuators_and_memory_do_not_inherit_dead_keys():
    assert LEGGETT_PROFILES["prodigy2l"].axes == ("head", "feet", "lumbar")
    assert LEGGETT_PROFILES["prodigy2"].axes == ("head", "feet", "pillow")
    assert LEGGETT_PROFILES["prodigy4"].axes == ("head", "feet", "pillow", "lumbar")
    u = LEGGETT_PROFILES["useries"]
    assert (u.axes, u.memory_slots, u.control_mode) == (("head", "feet", "pillow"), 2, None)
    assert all(
        LEGGETT_PROFILES[name].memory_slots == 4
        for name in ("prodigy2l", "prodigy2", "prodigy4")
    )


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ("0600060000017f0002", (0x077F0003, 127)),
        ("060007ffffff80000f", (0x007FFFF0, -128)),
        ("05000b99f30f73ff", (0x0000710F, -1)),
        ("0f00060102030405060708090a0b0c0d0e0f", (0x0E0D0E0F, 4)),
    ],
)
def test_existing_ble_parser_covers_useries_long_wrap_and_odd_partition(payload, expected):
    assert parse_status(bytes.fromhex(payload)) == expected
