"""Meise Motion app literals and the two receiver timelines."""

from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.meise_motion import _MeiseMotion, build

_NORDIC = "-b5a3-f393-e0a9-e50e24dcca9e"
_SIG = "-0000-1000-8000-00805f9b34fb"
_NUS_TX, _NUS_RX = "6e400002" + _NORDIC, "6e400003" + _NORDIC
_FFE_TX, _FFE_RX = "0000ffe9" + _SIG, "0000ffe4" + _SIG


@pytest.mark.parametrize(
    ("layout", "name", "clock", "altered", "move", "stop", "delay"),
    [
        (
            "four",
            "SLEEP",
            "07047e0b0606132a23",
            "07047e0b0607132a23",
            "05020000001000",
            "05020000000000",
            100,
        ),
        (
            "six",
            "OKIN",
            "e780017e0b06132a23a8",
            "e780017e0b06132a23a9",
            "05022000001000",
            "e6fe16000000000005",
            300,
        ),
    ],
)
def test_report_literals_and_release_gate(
    layout: str,
    name: str,
    clock: str,
    altered: str,
    move: str,
    stop: str,
    delay: int,
) -> None:
    # Both classifiers can use the same GATT roles. Select by entry data even
    # when neither layout nor classifier matches the scenario label.
    gatt = {"services": {"6e400001" + _NORDIC: [_NUS_TX, _NUS_RX]}}
    recipe = build(
        Route(
            "meise_motion",
            None,
            "unrelated-label",
            gatt,
            {
                "product_type": layout,
                "ble_device_name": name,
                "has_light": True,
                "has_massage": True,
            },
        )
    )
    assert recipe is not None and isinstance(recipe.bed, _MeiseMotion)
    bed, notify = recipe.bed, Mock()

    def send(frame: str, at: int) -> None:
        bed.respond("write", _NUS_TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="unexpected.*write"):
        send(clock, 0)
    bed.respond("subscribe", _NUS_RX, b"", 0, notify)
    send(clock, 1)
    assert bed.clock == datetime(2026, 12, 6, 19, 42, 35)
    with pytest.raises(ValueError, match="clock"):
        send(altered, 2)
    send(move, 7)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 7 + delay, notify)
    with pytest.raises(ValueError, match="before.*release"):
        send(stop, 6 + delay)
    send(stop, 7 + delay)
    bed.respond("before", "-", b"", 7 + delay, notify)
    if layout == "six":
        with pytest.raises(ValueError, match="unexpected.*command"):
            send("e6fe16000002000003", 7 + delay)
        start, wave, end = "e6fe16000100000004", "e6fe160000001000f5", "e6fe16000000020003"
    else:
        send("05020002000000", 7 + delay)
        assert bed.light is True
        send("05020002000000", 14 + delay)
        assert bed.light is False
        start, wave, end = "05020000010000", "05021000000000", "05020200000000"
    send(start, 21 + delay)
    assert bed.massage is True
    send(wave, 28 + delay)
    assert bed.massage_steps == {"wave": 1}
    send(end, 35 + delay)
    assert bed.massage is False
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("six", [False, True])
def test_captured_clock_alarm_and_leases(instant: int, six: bool) -> None:
    snapshot = wire_store.load(family="meise_motion")
    case = snapshot["scenarios"]["meise_motion:okin:six" if six else "meise_motion"]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    tx, rx = (_FFE_TX, _FFE_RX) if six else (_NUS_TX, _NUS_RX)
    calls = case["commands"]
    assert not wire_contract.missing_time_controls(case)

    def writes(command: str) -> list[tuple[int, str]]:
        rows = [op for op in trace.operations if op.command == command and op.kind is False]
        assert rows and all(op.characteristic == tx for op in rows)
        return [(op.at_ms - rows[0].at_ms, op.payload.hex()) for op in rows]

    # Local start is Friday 03:04:05 in UTC, then Thursday 02:19:56 in Kathmandu.
    if six:
        clock = ("e780017e00020304050b", "e780017e0610021338b6")[instant]
        assert writes("connect") == [(0, clock), (7, clock)]
        manual = ("e780017e0002030417f9", "e780017e061002140edf")[instant]
        assert writes("sync_clock") == [(0, manual), (7, manual)]
        query, disable = "e180039b", "ed80030000000000000000000000008f"
        one_shot = ("ed80034011020f00000000000000002d", "ed80032011020f00000000000000004d")[instant]
        recurring, mode = "ed8003c211020f0000000000000000ab", "11"
        move, stop, delay = "e6fe16010000000004", "e6fe16000000000005", 300
        assert writes("cover:neck_open") == [(0, "05022000001000"), (500, stop)]
        assert writes("cover:bed_height_open") == [(0, "05020000005000"), (500, stop)]
        assert writes("cover:tilt_open") == [(0, "e6fe161000000000f5"), (500, stop)]
        blocked = {"preset_anti_snore", "lights_toggle"}
    else:
        clock = ("07047e000204030405", "07047e061003021338")[instant]
        assert writes("connect") == [(0, clock), (7, "00b0"), (314, "00b0")]
        assert writes("sync_clock") == [(0, ("07047e00020403040f", "07047e061003021406")[instant])]
        query, disable = "00c0", "070500000000000000"
        one_shot = ("07054005020f000101", "07052005020f000101")[instant]
        recurring, mode = "0705c205020f000101", "05"
        move, stop, delay = "05020000000100", "05020000000000", 100
        assert writes("cover:neck_open") == [(0, "05020000001000"), (300, stop)]
        blocked = {"preset_tv", "memory_program_1", "memory_program_2"}
    assert {key for key, call in calls.items() if call.get("intended")} == blocked
    assert all(calls[key]["writes"] == [] for key in blocked)
    assert trace.operations[0].characteristic == rx and trace.operations[0].kind == "notify"

    def readback(command: str, prefix: str) -> tuple[list[object], dict[str, object]]:
        index, event = next(
            (idx, row)
            for idx, row in enumerate(trace.device, 1)
            if row[4].startswith(prefix) and trace.operations[row[1] - 1].command == command
        )
        assert event[0] - trace.operations[event[1] - 1].at_ms == 7
        published = {
            key: value for _, trigger, _, key, value in trace.published if trigger == index
        }
        return event, published

    if not six:
        _, settings = readback("anti_snore:head_medium", "a50b")
        assert settings["meise_motion_anti_snore"] is True
        assert settings["meise_motion_anti_snore_level"] == "Medium"
        _, privacy = readback("switch:meise_motion_privacy=on", "a50b")
        assert privacy["meise_motion_privacy"] is True

    for end, count, elapsed in (("expire", 10, 2000), ("stop", 7, 1375)):
        command = f"lease:{end}"
        assert calls[command]["before_release"] == count
        assert calls[command]["ended_ms"] == elapsed
        traffic = writes(command)
        assert traffic[:count] == [(index * 200, move) for index in range(count)]
        assert traffic[count] == (elapsed + delay, stop)
        assert all(frame == stop for _, frame in traffic[count:])

    mask = ("40", "20")[instant]
    for command, frame, reply, enabled, weekdays in (
        ("alarm:one_shot", one_shot, f"a50c0e00{mask}{mode}020f0001", True, []),
        ("alarm:weekdays", recurring, f"a50c0e00c2{mode}020f0001", True, ["monday", "saturday"]),
        ("alarm:disable", disable, "a50c0e00000000000000", False, None),
    ):
        assert writes(command) == [(0, frame), (307, query)]
        event, published = readback(command, "a50c0e")
        assert event[2:5] == ["notify", rx, reply]
        assert published == {
            "meise_motion_alarm_enabled": enabled,
            "meise_motion_alarm_time": "02:15" if enabled else None,
            "weekdays": weekdays,
            "wake_action": "memory_1" if enabled else None,
        }
