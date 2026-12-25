"""Independent StarCode session, key, readback and release examples."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.starcode import Starcode, build

_ELEVATE = "star_elevate"
_LIFT = "star_elevate:adjustable_comfort_m1x12"
_LEGACY = "starcode_abm5_4"
_BOX = "starcode_abm5_4:box25"
_M1 = "starcode_m1x12"
_M5 = "starcode_m5x5"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_LEGACY_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_REV = "00002a28-0000-1000-8000-00805f9b34fb"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_UP = "05020000000100"
_STOP = "05020000000000"
_LIFT_STOP = "5a010310300fa5"
_LIFT_INTERRUPT = "5a010310304fa5"  # The app's interruptMotor, which only a pressed Stop sends.
_STEPS = {
    "massage_head_up": "05020000080000",
    "massage_head_down": "05020080000000",
    "massage_foot_up": "05020000040000",
    "massage_foot_down": "05020100000000",
}
_WAVES = {"massage_wave_next": "05021000000000", "massage_wave_previous": "05020400000000"}


def _route(sid: str) -> Route:
    scenario, layout = wire_inputs.case(sid)
    return Route(
        scenario.bed_type, scenario.protocol_variant, "arbitrary", layout, scenario.entry_data
    )


def test_route_and_sender_reject_crossed_envelopes_and_missing_release() -> None:
    base = _route(_M1)
    assert (
        build(replace(base, entry_data={**base.entry_data, "starcode_m1x12_profile": "f23"}))
        is None
    )
    assert build(replace(base, entry_data={"ble_device_name": "STAR252201"})) is None
    assert build(replace(_route(_LIFT), variant="other")) is None
    assert build(replace(_route(_BOX), layout=_route(_LEGACY).layout)) is None
    assert (
        build(replace(_route(_LEGACY), entry_data={"starcode_abm5_4_command_selector": "BOX15"}))
        is None
    )
    recipe = build(base)
    assert recipe and isinstance(recipe.bed, Starcode)
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), 100, notify)

    with pytest.raises(ValueError, match="not initialized"):
        write(_UP)
    bed.respond("read", _REV, b"", 0, notify)
    with pytest.raises(ValueError, match="before subscription"):
        bed.respond("read", _MAKER, b"", 0, notify)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    assert bed.respond("read", _MAKER, b"", 0, notify) == b"Star "
    with pytest.raises(ValueError, match="GATT role"):
        bed.respond("write", _LEGACY_WRITE, bytes.fromhex(_UP), 100, notify)
    with pytest.raises(ValueError, match="envelope"):
        write("05020000080000")  # M5X5 C intensity, not M1X12's V-C-INT-0.
    with pytest.raises(ValueError, match="extended"):
        write("04e007040000")
    write(_UP)
    with pytest.raises(ValueError, match="before STOP"):
        write("05020000000200")
    with pytest.raises(ValueError, match="missing"):
        bed.respond("before", "-", b"", 200, notify)

    error = "M1X12 sender is not ready"
    assert not bed.intended("fault:link_loss", "ConnectionError", error, declared=True)
    bed.respond("disconnect", "-", b"", 250, notify)
    assert bed.intended("fault:link_loss", "ConnectionError", error, declared=True)
    assert not bed.intended("fault:link_loss", "ConnectionError", "changed", declared=True)
    assert not bed.intended("head_up", "ConnectionError", error, declared=True)
    with pytest.raises(ValueError, match="not initialized"):
        write(_UP)


def _capture(
    sid: str,
    instant: int,
) -> tuple[dict, wire_contract.Timeline, dict[str, list[tuple[int, str]]]]:
    data = wire_store.load(family="starcode")
    case = data["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    assert not info.get("gaps") and not info.get("interrupted_writes")
    run = wire_contract.timeline(case, data["chars"], instant)
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in run.operations:
        if op.kind == "read":
            assert op.characteristic in {_REV, _MAKER}
        elif op.kind == "notify":
            assert op.characteristic == _NOTIFY and sid != _LEGACY
        else:
            assert op.characteristic == (_LEGACY_WRITE if sid == _LEGACY else _WRITE)
            assert op.kind is (
                sid == _LEGACY
                or (sid == _BOX and op.command == "connect" and op.payload.hex() == "5a0b00a5")
            )
            writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    for at, ordinal, kind, uuid, payload, *rest in run.device:
        if kind == "disconnect":
            continue
        op = run.operations[ordinal - 1]
        if kind == "value":
            assert (op.kind, op.characteristic, op.at_ms) == ("read", uuid, at)
            assert payload == ("312e303720" if uuid == _REV else "5374617220")
        else:
            assert kind == "notify" and uuid == _NOTIFY
            if payload.startswith("a50c"):
                assert op.kind == "notify" and at == op.at_ms
            else:
                assert op.kind is False and at == op.at_ms + 7
            assert rest == [
                int(op.command in ("reconnect:fault:link_loss", "after_reconnect:down"))
            ]
    return commands, run, writes


def _series(frame: str, count: int, start: int = 0, gap: int = 100) -> list[tuple[int, str]]:
    return [(start + i * gap, frame) for i in range(count)]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_ELEVATE, _LIFT, _LEGACY, _BOX, _M1, _M5])
def test_refresh_past_renewal_and_stop(sid: str, instant: int) -> None:
    commands, _, writes = _capture(sid, instant)
    lift = sid in (_LIFT, _ELEVATE)
    up, stop = ("5a0103103040a5", _LIFT_STOP) if lift else (_UP, _STOP)
    for end, until in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row, expired = commands[name], end == "expire"
        call = row["call"]
        assert call["mode"] == "stream" and call["ceiling_ms"] == 30_000
        assert (call["duration_ms"], call["renew_after_ms"], row["ended_ms"]) == (1200, 800, until)
        if lift:
            held = _series(
                up, 19 if expired else 13, 100 if sid == _LIFT else 0, 100 if sid == _LIFT else 107
            )
            release = _series(stop, 1 if expired else 2, until, 7)
            if not expired:
                release.append((until + 14, _LIFT_INTERRUPT))
        elif sid in (_LEGACY, _BOX):
            held = _series(up, 21 if expired else 14)
            release = [(2007, stop)] if expired else [(1375, stop), (1382, stop)]
        else:
            held = _series(up, 20 if expired else 13, 93)
            release = [(2093, stop)] if expired else [(1393, stop), (1493, stop)]
        assert row["before_release"] == len(held)
        assert writes[name] == held + release


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_ELEVATE, _LIFT])
def test_lift_has_separate_actuators_and_no_base_feedback(sid: str, instant: int) -> None:
    commands, run, writes = _capture(sid, instant)
    assert [op.characteristic for op in run.operations if op.command == "connect"] == (
        [_REV, _NOTIFY, _WRITE] if sid == _LIFT else [_NOTIFY, _WRITE]
    )
    assert writes["connect"] == [(0, "5a0b00a5")]  # M5X5 V21, M1X12 P2.
    assert run.device == ([[0, 1, "value", _REV, "312e303720"]] if sid == _LIFT else [])
    assert run.published == ([[0, 1, "state", "firmware", "1.07 "]] if sid == _LIFT else [])
    for axis, up, down in (
        ("actuator_1", "40", "41"),
        ("actuator_2", "42", "43"),
        ("both", "44", "45"),
    ):
        for action, key in (("open", up), ("close", down)):
            frame = f"5a01031030{key}a5"
            assert writes[f"cover:elevate_{axis}_{action}"] == _series(frame, 10, gap=107) + [
                (970, _LIFT_STOP)
            ]
            interrupted = f"stop:elevate_{axis}_{action}"
            assert commands[interrupted]["call"]["stop_after_ms"] == 300
            assert writes[interrupted] == _series(frame, 3, gap=107) + [
                (321, _LIFT_STOP),
                (328, _LIFT_STOP),
                (335, _LIFT_INTERRUPT),
            ]
    assert writes["preset_flat"] == [(0, "5a0103103046a5")]
    for name in ("memory_recall_1", "memory_program_1"):
        assert commands[name]["error"] == "ServiceValidationError"
        assert commands[name]["intended"] and commands[name]["writes"] == []


def _feedback(
    run: wire_contract.Timeline,
    command: str,
    request: str,
    expected: str,
) -> dict[str, object]:
    """Join one published update to the device event and the operation that caused it."""
    [(index, at, payload)] = [
        (index, event[0], event[4])
        for index, event in enumerate(run.device, 1)
        if event[2] == "notify"
        and run.operations[event[1] - 1].command == command
        and run.operations[event[1] - 1].payload.hex() == request
    ]
    assert payload == expected
    return {
        key: value
        for time, count, kind, key, value in run.published
        if (time, count, kind) == (at, index, "state")
    }


@pytest.mark.parametrize("instant", [0, 1])
def test_abm_restored_legacy_transport_keeps_ui_blocked(instant: int) -> None:
    commands, run, writes = _capture(_LEGACY, instant)
    assert writes["connect"] == [(500, "00b0")]
    assert run.device == [
        [0, 1, "value", _MAKER, "5374617220"],
        [1507, 13, "value", _REV, "312e303720"],
    ]
    assert all(op.kind != "notify" for op in run.operations)
    assert writes["head_up"] == _series(_UP, 10) + [(1000, _STOP)]
    assert writes["preset_flat"] == _series("05020800000000", 7)
    assert writes["massage_toggle"] == [(0, "05020008000000"), (107, _STOP), (314, "00b0")]
    assert writes["button:starcode_abm5_4_light_plus"] == [(0, "04e000020000")]
    # Manufacturer classification never rewrites D7 or the restored none
    # selector. Only the adoption action changes C and U for this address.
    adopt = commands["button:starcode_abm5_4_use_detected_profile"]["at_ms"]
    for name in ("command_selector", "ui_selector"):
        key = f"starcode_abm5_4_{name}"
        assert [1507, 2, "state", key, "none"] in run.published
        assert [adopt, 2, "state", key, "BOX3633"] in run.published
    assert {
        name for name, row in commands.items() if row.get("intended")
    } == _STEPS.keys() | _WAVES.keys()
    recipe = build(_route(_LEGACY))
    assert recipe
    for name in _STEPS | _WAVES:
        row = commands[name]
        assert row["error"] == "ValueError" and row["writes"] == []
        assert not recipe.bed.intended(name, "ValueError", "changed", declared=False)
        assert not recipe.bed.intended(name, "ValueError", row["detail"], declared=True)


@pytest.mark.parametrize("instant", [0, 1])
def test_abm_box25_status_enables_levels_and_massage(instant: int) -> None:
    commands, run, writes = _capture(_BOX, instant)
    assert not any(row.get("intended") for row in commands.values())
    assert [(op.at_ms, op.characteristic, op.kind) for op in run.operations[:4]] == [
        (0, _WRITE, True),
        (7, _NOTIFY, "notify"),
        (7, _MAKER, "read"),
        (500, _WRITE, False),
    ]
    assert writes["connect"] == [(0, "5a0b00a5"), (500, "00b0")]
    assert [1507, 5, "state", "starcode_abm5_4_firmware", "1.07 "] in run.published
    initial = _feedback(run, "connect", "00b0", "a50b000000000200000000000000410000000000")
    assert initial["starcode_abm5_4_light_level"] == 4 and initial["under_bed_lights_on"] is True
    assert initial["starcode_abm5_4_massage_on"] is False
    level = "number:starcode_abm5_4_light_level="
    assert writes[level + "6"] == [(0, "04e000060000")]
    assert writes[level + "0"] == [(0, "04e001000000")]
    assert writes["light:on"] == [(0, "04e001010000")]
    assert writes["light:readback"] == [(0, "00b0")]
    assert writes["preset_flat"] == _series("05020800000000", 7) + [(607, _STOP)]
    assert writes["hold_union_up"] == _series("05020000000500", 10) + [(1000, _STOP)]
    assert writes["hold_save_tv"] == _series("05028000400000", 60) + [(6000, _STOP)]
    assert writes["memory_program_1"] == _series("05020001000000", 60) + [(6000, _STOP)]
    assert writes["massage_toggle"] == [(0, "05020008000000"), (107, _STOP), (314, "00b0")]
    active = _feedback(run, "massage_toggle", "00b0", "a50b000002580223000000000000600000000000")
    assert active["starcode_abm5_4_massage_on"] is True and active["massage_timer"] == 10
    # ABM duplicates the low nibble into both raw fields.
    assert active["starcode_abm5_4_raw_13"] == active["starcode_abm5_4_raw_1b"] == 3
    for name, frame in _STEPS.items():
        assert writes[name] == [(0, frame), (107, _STOP), (314, "00b0")]
    for name, frame in _WAVES.items():
        assert writes[name] == _series(frame, 10) + [(1100, _STOP), (1307, "00b0")]
    assert writes["massage_timer_30"] == [(0, "04e007030000"), (107, _STOP), (314, "00b0")]
    changed = _feedback(run, "massage_timer_30", "00b0", "a50b000007080223000000000000600000000000")
    assert changed["massage_timer"] == 30 and changed["starcode_abm5_4_head_intensity"] == 2


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_M1, _M5])
def test_cb25_startup_and_control_sequences(sid: str, instant: int) -> None:
    commands, run, writes = _capture(sid, instant)
    m1 = sid == _M1
    roles = [_REV, _NOTIFY] if m1 else [_NOTIFY, _REV]
    for name in ("connect", "reconnect:fault:link_loss"):
        assert [op.characteristic for op in run.operations if op.command == name] == [
            *roles,
            _MAKER,
            _WRITE,
        ]
        assert writes[name] == [(100, "00b0")]
    # A trailing space in "Star " leaves the maker flag in C. The pending
    # alarm report is interpreted only after the manufacturer value arrives.
    assert [0, 1 if m1 else 3, "state", "firmware", "1.07 "] in run.published
    if m1:
        assert [0, 3, "state", "alarm_0", False] in run.published
    else:
        assert run.device[0] == [0, 1, "notify", _NOTIFY, "a50c00007f01173bdd01005509061eee00", 0]
        assert [
            0,
            3,
            "state",
            "alarm_0_details",
            {
                "index": 0,
                "isOn": True,
                "hour": 23,
                "minute": 59,
                "repeat_raw": 127,
                "wake": "zg",
            },
        ] in run.published
    # Only a STAR box has a second alarm.
    assert not any(event[3] == "alarm_1" for event in run.published)
    status = _feedback(
        run,
        "connect",
        "00b0",
        "a50b000000003200010123420900400000000000",
    )
    assert status["light_brightness"] == 4 and status["light_mode"] == 0
    assert status["sonic_frequency"] == 40 and status["sonic_active"] is True
    assert (status["sonic_mode"], status["sonic_massage_type"]) == (3, 1)

    assert writes["head_up"] == _series(_UP, 10, 93) + [(1093, _STOP)]
    assert run.device[4:6] == [
        [207, 5, "notify", _NOTIFY, "a50d000020172c3313003e0000000000000100", 0],
        [1207, 15, "notify", _NOTIFY, "a50d00002a172c3313003e0000000000000000", 0],
    ]
    for at, ordinal, position, stopped in ((207, 5, 32.0, False), (1207, 6, 42.0, True)):
        assert [at, ordinal, "position", "head" if m1 else "back", position] in run.published
        assert [at, ordinal, "state", "motor_stopped", stopped] in run.published

    for slot, recall, save in (
        (1, "05020001000000", "05020801000000"),
        (2, "05020004000000", "05020804000000"),
    ):
        assert writes[f"memory_recall_{slot}"] == _series(recall, 3, 93) + [(393, _STOP)]
        programming = [(93, _STOP), *_series(save, 55, 193)]
        assert writes[f"memory_program_{slot}"] == [*programming, (5693, _STOP)]
    assert writes["lights_on"] == _series("08020000000000000040", 2, 93) + [(293, _STOP)]
    assert writes["lights_off"] == _series("08020000000000000080", 2, 93) + [(293, _STOP)]
    mode = "button:starcode_m1x12_light_mode_1" if m1 else "button:starcode_light_mode"
    assert writes[mode] == _series("05020002000400", 35, 93)
    if m1:
        assert writes["hold_part_16_up"] == _series("5a010310300aa5", 10, 93) + [(1093, _STOP)]
        for key, frame in {
            "head_up": "5a0100000800a5",
            "head_down": "5a0100800000a5",
            "foot_up": "5a0100000400a5",
            "foot_down": "5a0101000000a5",
            "both_up": "5a0100000c00a5",
            "both_down": "5a0101800000a5",
        }.items():
            assert writes[f"hold_massage_{key}"] == _series(frame, 10, 93) + [
                (1093, _STOP), (1193, "00b0"),
            ]
    else:
        # Head and foot strength go out in an S frame. The query follows the neutral
        # even for wave.
        framed = {name: f"5a01{frame[4:12]}a5" for name, frame in _STEPS.items()}
        for name, frame in (framed | _WAVES).items():
            assert writes[name] == _series(frame, 10, 93) + [(1093, _STOP), (1193, "00b0")]
    assert {k for k, row in commands.items() if row.get("intended")} == {"fault:link_loss"}


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_M1, _M5])
def test_cb25_link_loss_rebinds_and_preserves_bed_state(sid: str, instant: int) -> None:
    commands, run, writes = _capture(sid, instant)
    fault = commands["fault:link_loss"]
    assert fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 293
    assert writes["fault:link_loss"] == [(93, _UP), (193, _UP)]
    assert run.device[-7] == [
        fault["at_ms"] + 250,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    reconnect = commands["reconnect:fault:link_loss"]
    assert reconnect["at_ms"] == fault["at_ms"] + 293
    assert reconnect["handles"] == [[258, _REV], [259, _MAKER], [261, _WRITE], [262, _NOTIFY]]
    expected = (
        "a50b000007083223010123420900610000000000"
        if sid == _M1
        else "a50b0000070832bb010123420900610000000000"
    )
    for name in ("status:latest", "reconnect:fault:link_loss"):
        status = _feedback(run, name, "00b0", expected)
        assert status["massage_time_raw"] == 1800 and status["light_brightness"] == 6
    assert writes["after_reconnect:down"] == _series("05020000000200", 10, 93) + [(1093, _STOP)]
    # 65 at the interrupted press, 66 at reconnect, then ten steps back down.
    assert [bytes.fromhex(run.device[i][4])[4] for i in (-8, -2, -1)] == [65, 66, 56]
    assert [
        run.device[-1][0],
        len(run.device),
        "position",
        "head" if sid == _M1 else "back",
        56.0,
    ] in run.published


async def test_replay_rejects_a_stale_stopped_position() -> None:
    data = wire_store.load(family="starcode")
    assert await wire_snapshot.replay(data, [_M5], require_full=True) == {}
    events = data["scenarios"][_M5]["info"]["device"]
    # Both are well-formed stopped reports, at 42 and 32 respectively.
    assert events[5][4] != events[7][4]
    events[7][4] = events[5][4]
    failures = await wire_snapshot.replay(data, [_M5], require_full=True)
    assert "published" in failures[_M5]
