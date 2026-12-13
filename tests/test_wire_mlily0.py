"""MLILY 3.1.1 (31100) original literals and 2026-12-05 alarm follow-up."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.wire_beds import Notify, Route
from scripts.wire_beds.mlily0 import _Alarm, _Receiver, build
from scripts.wire_contract import Operation, missing_time_controls, read_json, timeline
from scripts.wire_inputs import load_inputs
from scripts.wire_snapshot import capture_scenario

_SNAPSHOT = Path(__file__).parent / "fixtures/wire_snapshot/mlily0.json"
_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_RESTORED = "mlily0:restored-alarm"
_ADD = "6e07010177"
_CANCEL = "6e07010278"


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return read_json(_SNAPSHOT)


def _frame(op: int, first: int, second: int) -> bytes:
    payload = bytes((0x6E, op, first, second))
    return payload + bytes((sum(payload) & 0xFF,))


def _schedule_frames(
    name: str,
    local: datetime,
    writes: list[Operation],
    request: dict,
    variant: str,
) -> dict:
    frames = [op.payload for op in writes]
    if not request["enabled"]:
        assert [frame.hex() for frame in frames] == ["6e05000073", "6e06000074"]
        return {}

    hour, minute, wake = request["hour"], request["minute"], request["wake_action"]
    assert (hour, minute) == (2, 30)
    assert request["reference_time"] == "local_start"
    # Integration counts from the current minute. Q1's app calculation uses
    # whole minutes from the current second. These captures expose the extra
    # minute rather than selecting fixtures that make both calculations agree.
    target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    seconds = (target - local).total_seconds()
    app_minutes = int(seconds / 60)
    if app_minutes <= 0:
        app_minutes = int((seconds + 86400) / 60)
    host_minutes = (hour * 60 + minute - local.hour * 60 - local.minute) % 1440
    assert host_minutes == app_minutes + 1

    # Selections whose product codes override the enum default take priority.
    preset = {
        "memory_2": 0xF0,
        "reading": 0x30,
        "get_up": 0x3D,
        "deep_sleep": 0xC5,
        "memory_1": 0x2E,
        "flat": 0x31,
    }[wake]
    assert frames[:2] == [
        _frame(0x05, host_minutes % 256, 0),
        _frame(0x06, host_minutes // 256, preset),
    ]
    assert tuple(request["weekdays"]) == (tuple(range(7)) if name.endswith("_daily") else ())
    daily = bool(request["weekdays"])
    if variant in {"bednl400", "bedpowercool"}:
        assert len(frames) == 2 and not daily
    else:
        assert [frame.hex() for frame in frames[2:]] == ["6e1401fe81" if daily else "6e1400fe80"]
        assert writes[2].at_ms - writes[1].at_ms == 107
    return {"hour": hour, "minute": minute, "wake_action": wake, "daily": daily}


@pytest.mark.parametrize("instant", (0, 1))
def test_product_layout_matrix(snapshot: dict, instant: int) -> None:
    capture = snapshot["capture"]
    instant_settings = capture["instants"][instant]
    start = datetime.fromisoformat(instant_settings["utc"]).replace(tzinfo=UTC)
    zone = ZoneInfo(instant_settings["zone"])
    coverage = set()
    alarm_routes = 0
    repeat_routes = 0
    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        commands = case["commands"] | (info["second"]["commands"] if instant else {})
        stream = timeline(case, snapshot["chars"], instant, write_ms=capture["write_ms"])
        ((service, (tx, rx)),) = info["setup"]["gatt"]["services"]
        variant = info["setup"]["protocol_variant"]
        coverage.add((variant, service))
        assert info["receiver"] == "model" and not info.get("gaps"), sid
        assert not missing_time_controls(case), sid
        assert stream.operations[0][1:4] == ("connect", rx, "notify"), sid

        writes: dict[str, list[Operation]] = defaultdict(list)
        last_write = -100
        for op in stream.operations:
            if type(op.kind) is bool:
                assert op.characteristic == tx and op.kind is False, sid
                assert op.at_ms - last_write >= 100, (sid, op)
                writes[op.command].append(op)
                last_write = op.at_ms
            else:
                assert op.kind in {"notify", "unnotify", "disconnect"}, (sid, op)
        assert "connect" not in writes, sid

        clock_at = (start + timedelta(milliseconds=commands["sync_clock"]["at_ms"])).astimezone(
            zone
        )
        assert [op.payload for op in writes["sync_clock"]] == [
            _frame(0x13, clock_at.hour, clock_at.minute),
            _frame(0x14, clock_at.second, 0xFF),
        ], sid

        # Original head-up and STOP vectors, including Nordic's bare 6E.
        move, stop = ("24", "6e") if service == _NORDIC else ("6e01002493", "6e01006edd")
        for ending, duration, release_ms in (
            ("expire", 2000, [2000]),
            ("stop", 1375, [1400, 1500]),
        ):
            key = f"lease:{ending}"
            row = commands[key]
            call = row["call"]
            assert (row["status"], row["ended_ms"], call["mode"]) == ("ok", duration, "stream"), sid
            assert (call["duration_ms"], call["renew_after_ms"]) == (1200, 800), sid
            ops = writes[key]
            held = row["before_release"]
            assert [op.payload.hex() for op in ops] == [move] * held + [stop] * len(release_ms), sid
            assert held == (release_ms[0] // 100 - 1), sid
            assert [op.at_ms - row["at_ms"] for op in ops] == [
                *range(100, release_ms[0], 100),
                *release_ms,
            ], sid

        if variant in {"bedHP", "bednl400"}:
            pillow = 0x41 if variant == "bedHP" else 0x3F
            assert writes["head_up"][0].payload == (
                bytes((pillow,)) if service == _NORDIC else _frame(1, 0, pillow)
            ), sid
        else:
            for name in ("head_up", "head_down"):
                assert (
                    commands[name]["intended"]
                    == "This MLILY 3.1.1 product lacks a separate pillow actuator"
                ), sid
                assert name not in writes, sid

        alarm_routes += "alarm" in info["time_controls"]
        repeat_routes += "alarm:enable_daily" in commands
        diagnostics = []
        acks = []
        for name in (
            "button:mlily0_reapply_alarm",
            "alarm:enable_once",
            "alarm:enable_daily",
            "alarm:disable",
        ):
            if name not in commands:
                continue
            ops = writes[name]
            row = commands[name]
            assert row["status"] == "ok", (sid, name)
            if name == "button:mlily0_reapply_alarm":
                assert sid == _RESTORED
                assert [op.payload.hex() for op in ops] == [
                    ("6e052c009f", "6e055800cb")[instant],
                    "6e06012fa4",
                    "6e1401fe81",
                ]
                expected = {"hour": 8, "minute": 4, "wake_action": "memory_2", "daily": True}
            else:
                local = (start + timedelta(milliseconds=row["at_ms"])).astimezone(zone)
                expected = _schedule_frames(
                    name, local, ops, row["call"]["args"][0]["alarm"], variant
                )
            diagnostics.append(expected)
            high = ops[1]
            acks.append(
                [
                    high.at_ms + capture["write_ms"],
                    stream.operations.index(high) + 1,
                    "notify",
                    rx,
                    _ADD if expected else _CANCEL,
                    0,
                ]
            )
        assert stream.device == acks, sid
        assert [
            value
            for _, _, kind, key, value in stream.published
            if kind == "diagnostic" and key == "last_acknowledged_alarm"
        ] == diagnostics, sid
        assert [
            value
            for _, _, kind, key, value in stream.published
            if kind == "state" and key == "mlily0_saved_alarm_available"
        ] == ([True, False] if diagnostics else []), sid

    assert len(snapshot["scenarios"]) == 164
    assert len(coverage) == 27 * 6
    assert alarm_routes == 18 * 6 + 2
    assert repeat_routes == 16 * 6 + 2


def test_receiver_requires_complete_alarm_and_honors_motion_stop() -> None:
    layout = {"services": {_NORDIC: [_TX, _RX]}}
    bed = build(Route("mlily0", "bedc", "arbitrary label", layout, {})).bed
    assert isinstance(bed, _Receiver)
    replies: list[tuple[str, str]] = []

    def notify(uuid: str, packet: bytes) -> None:
        replies.append((uuid, packet.hex()))

    def write(ms: int, payload: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(payload), ms, notify)

    bed.respond("subscribe", _RX, b"", 0, notify)
    for ms, packet in (
        (100, "24"),
        (200, "24"),
        (300, "6e"),
        (400, "2b"),
        (500, "25"),
        (600, "6e"),
        (700, "2e"),
    ):
        write(ms, packet)
    assert bed.position == {"back": 200} and bed.pressed is None
    assert replies == []

    for ms, packet in ((800, "6e13080992"), (900, "6e140aff8b"), (1000, "6e052c009f")):
        write(ms, packet)
    assert bed.clock == (8, 9, 10)
    assert bed.alarm is None and replies == []
    # A valid high frame for the bedM6 memory override is invalid on bedc.
    with pytest.raises(ValueError, match="countdown/preset is unavailable"):
        write(1100, "6e0601f065")
    assert bed.alarm is None and replies == []
    for ms, packet in ((1200, "6e052c009f"), (1300, "6e06012ea3"), (1400, "6e1401fe81")):
        write(ms, packet)
    armed = _Alarm(300, 46, True)
    assert bed.alarm == armed
    assert replies == [(_RX, _ADD)]
    write(1500, "6e05000073")
    assert bed.alarm == armed and replies == [(_RX, _ADD)]
    write(1600, "6e06000074")
    assert bed.alarm is None and replies == [(_RX, _ADD), (_RX, _CANCEL)]


@pytest.mark.asyncio
@pytest.mark.parametrize("corrupt_ack", (False, True))
async def test_nordic_response_mode_and_exact_alarm_ack(
    monkeypatch: pytest.MonkeyPatch,
    corrupt_ack: bool,
) -> None:
    if corrupt_ack:
        respond = _Receiver.respond

        def alter_ack(
            bed: _Receiver,
            action: str,
            uuid: str,
            data: bytes,
            now_ms: int,
            notify: Notify,
        ) -> bytes:
            def deliver(target: str, frame: bytes) -> None:
                if frame.hex() == _ADD:
                    frame = bytes.fromhex("6e07010176")
                notify(target, frame)

            return respond(bed, action, uuid, data, now_ms, deliver)

        monkeypatch.setattr(_Receiver, "respond", alter_ack)

    inputs = load_inputs("mlily0")
    scenario = inputs.scenarios["mlily0:bedM6:n1"]
    assert scenario.layout_id is not None
    layout = {**inputs.layouts[scenario.layout_id], "properties": {_TX: ["write"], _RX: ["notify"]}}
    case = await capture_scenario(scenario, layout)
    assert case["receiver"] == "model" and not case.get("gaps")
    assert [event[4] for event in case["device"]] == [
        ("6e07010176" if corrupt_ack else _ADD)
    ] * 2 + [_CANCEL]
    assert [
        value
        for _, _, kind, key, value in case["published"]
        if kind == "state" and key == "mlily0_saved_alarm_available"
    ] == ([] if corrupt_ack else [True, False])
    for overlay in ({}, case["second"]["commands"]):
        commands = case["commands"] | overlay
        destinations = {
            (char, kind)
            for row in commands.values()
            for _, char, kind, _, _, _ in row.get("writes", [])
            if type(kind) is bool
        }
        assert destinations == {(_TX, True)}
        assert [frame[3] for frame in commands["memory_recall_2"]["writes"]] == ["f0"]
        assert [frame[3] for frame in commands["memory_program_2"]["writes"]] == ["f1"]
        assert commands["alarm:enable_daily"]["writes"][1][3][6:8] == "f0"
