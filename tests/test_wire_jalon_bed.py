"""OkinComfortBed II 1.4 wire assertions for com.ore.jalon.neworebeding_android."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from functools import partial
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.jalon_bed import JalonBed, build

_TX_SERVICE = "0000ffe5-0000-1000-8000-00805f9b34fb"
_RX_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"

# V001-V020, V029/V030/V033. The two headrest directions are distinct from back.
_STOP = "e6fe16000000000005"
_MOTORS = {
    "back": ("e6fe16010000000004", "e6fe16020000000003"),
    "feet": ("e6fe16040000000001", "e6fe160800000000fd"),
    "head": ("e6fe161000000000f5", "e6fe162000000000e5"),
    "lumbar": ("e6fe164000000000c5", "e6fe16800000000085"),
}
_UTILITY = {
    "massage_toggle": "e6fe16000100000004",
    "button:jalon_massage_timer": "e6fe16000200000003",
    "button:jalon_massage_feet": "e6fe16000400000001",
    "button:jalon_massage_head": "e6fe160008000000fd",
    "lights_toggle": "e6fe16000002000003",
    "massage_mode_step": "e6fe160000001000f5",
}
_PRESETS = {
    "flat": "e6fe160000000800fd",
    "zero_g": "e6fe160010000000f5",
    "lounge": "e6fe160020000000e5",
    "tv": "e6fe160040000000c5",
    "anti_snore": "e6fe16008000000085",
    "memory_1": "e6fe16000001000004",
    "memory_2": "e6fe16000004000001",
}
_COMBINED = "e6fe160010000800ed"
_DISABLED = "ed80030000000000000000000000008f"  # V041
_WORKDAYS = "ed8003071ebe1100000000000000009b"  # V042
_PREFIX = "f4fe1600000000000000000000000000000040f2"


def test_gatt_layout_and_motor_release_gates() -> None:
    assert build(Route("jalon", None, "other", {}, {})) is None
    assert build(Route("jalon_bed", None, "unused", {}, {"product_type": "21"})) is None
    bed, notify = JalonBed("20"), Mock()

    def send(frame: str) -> None:
        bed.respond_gatt("write", _TX_SERVICE, _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        send(_STOP)
    with pytest.raises(ValueError, match="FFE4 under FFE0"):
        bed.respond_gatt("subscribe", _TX_SERVICE, _RX, b"", 0, notify)
    bed.respond_gatt("subscribe", _RX_SERVICE, _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="nonzero model"):
        send("e6fe167856341214dd")  # V036 is a builder test, layout 20 still uses model 0.
    with pytest.raises(ValueError, match="checksum"):
        send("e6fe16000000000004")
    with pytest.raises(ValueError, match="three STOPs"):
        send(_MOTORS["back"][0])
    for _ in range(3):
        send(_STOP)
    with pytest.raises(ValueError, match="unavailable"):
        send(_MOTORS["head"][0])
    send(_MOTORS["back"][0])
    with pytest.raises(ValueError, match="missing three releases"):
        bed.respond("before", "-", b"", 100, notify)
    for _ in range(3):
        send(_STOP)
    bed.respond("before", "-", b"", 200, notify)
    notify.assert_not_called()
    detail = "This bed has no such motor"
    assert bed.intended("head_up", "ValueError", detail, declared=False)
    assert JalonBed("30").intended("head_up", "ValueError", detail, declared=False) is None
    assert bed.intended("head_up", "ValueError", "changed failure", declared=False) is None


def test_clock_must_precede_schedule_but_not_disable() -> None:
    bed, notify = JalonBed("40"), Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)

    def send(frame: str, at: int) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="clock"):
        send(_WORKDAYS, 0)
    send("e780017e0a0a052800d8", 7)  # V050
    assert bed.clock == datetime(2026, 11, 10, 5, 40)
    with pytest.raises(ValueError, match="100 ms"):
        send(_WORKDAYS, 106)
    send("ed80030c22040000000000000000005d", 114)  # V045, Tuesday once.
    send(_STOP, 121)
    assert bed.alarm == bytes.fromhex("0c220400")
    bed.respond("before", "-", b"", 121, notify)
    send(_DISABLED, 128)
    send(_DISABLED, 135)
    send(_STOP, 142)
    bed.respond("before", "-", b"", 142, notify)
    assert bed.alarm is None
    notify.assert_not_called()


def _writes(stream: wire_contract.Timeline, commands: dict, name: str) -> list[tuple[int, str]]:
    start = commands[name]["at_ms"]
    return [(op.at_ms - start, op.payload.hex()) for op in stream.operations if op.command == name]


@pytest.mark.parametrize("instant", [0, 1])
def test_layouts_presets_and_renewed_motor_streams(instant: int) -> None:
    data = wire_store.load(family="jalon_bed")
    axes = {
        "20": {"back", "feet"},
        "30": {"head", "back", "feet"},
        "31": {"back", "feet", "lumbar"},
        "40": {"head", "back", "feet", "lumbar"},
    }
    expected = {"jalon_bed": "40", **{f"jalon_bed:layout_{n}": n for n in ("20", "30", "31")}}
    assert data["scenarios"].keys() == expected.keys()
    for sid, case in data["scenarios"].items():
        wire_store.require_full(case)
        commands = case["commands"]
        setup = case["info"]["setup"]
        layout = setup["entry_data"]["product_type"]
        assert layout == expected[sid]
        assert setup["gatt"]["services"] == [[_TX_SERVICE, [_TX]], [_RX_SERVICE, [_RX]]]
        stream = wire_contract.timeline(case, data["chars"], instant)
        assert stream.operations[0] == (0, "connect", _RX, "notify", b"")
        for op in stream.operations:
            if op.command in ("connect", "reconnect:fault:link_loss"):
                assert op.kind == "notify" and op.characteristic == _RX
            else:
                assert op.kind is True and op.characteristic == _TX

        writes = partial(_writes, stream, commands)

        before = [(0, _STOP), (7, _STOP), (14, _STOP)]
        for axis, directions in _MOTORS.items():
            for action, frame in zip(("open", "close"), directions, strict=True):
                name = f"cover:{axis}_{action}"
                if axis not in axes[layout]:
                    assert name not in commands
                    continue
                assert writes(name) == [
                    *before,
                    *((21 + 100 * i, frame) for i in range(10)),
                    (928, _STOP),
                    (935, _STOP),
                    (942, _STOP),
                ]
        for key in ("head_up", "head_down"):
            if "head" not in axes[layout]:
                assert commands[key]["intended"] and writes(key) == []
            else:
                assert commands[key]["status"] == "ok"
        for ending, deadline, releases in (("expire", 2000, 3), ("stop", 1375, 6)):
            label = f"lease:{ending}"
            row = commands[label]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            refresh = [(at, _MOTORS["back"][1]) for at in range(21, deadline, 100)]
            assert (row["ended_ms"], row["before_release"]) == (deadline, 3 + len(refresh))
            assert writes(label) == before + refresh + [
                (deadline + 7 * i, _STOP) for i in range(releases)
            ]
        for name, frame in _PRESETS.items():
            tap = (
                name.replace("memory_", "memory_recall_")
                if name.startswith("memory_")
                else f"preset_{name}"
            )
            count = 2 if name == "flat" else 3
            assert writes(tap) == [(7 * i, frame) for i in range(count)] + [(7 * count, _STOP)]
            assert writes(f"hold_{name}") == [(i * 100, frame) for i in range(10)]
        # V033 stops refreshing after eight seconds. It has no release word.
        assert writes("button:jalon_flat_zero_g") == [(i * 100, _COMBINED) for i in range(80)]


@pytest.mark.parametrize("instant", [0, 1])
def test_light_waits_for_status_and_timer_waits_for_the_fragment_tail(instant: int) -> None:
    data = wire_store.load(family="jalon_bed")
    for case in data["scenarios"].values():
        commands = {**case["commands"], **(case["info"]["second"]["commands"] if instant else {})}
        stream = wire_contract.timeline(case, data["chars"], instant)
        for label in ("lights_on", "lights_off"):
            assert commands[label]["intended"] and not commands[label]["writes"]
            assert commands["lights_toggle"]["step"] < commands[label]["step"]
            assert commands[label]["at_ms"] < stream.device[0][0]
        for name, frame in {
            **_UTILITY,
            "light:off": _UTILITY["lights_toggle"],
            "light:on": _UTILITY["lights_toggle"],
            "timer:next": _UTILITY["button:jalon_massage_timer"],
        }.items():
            assert _writes(stream, commands, name) == [
                (0, frame),
                (7, frame),
                (14, frame),
                (21, _STOP),
                (28, _STOP),
            ]
        assert commands["light:already_on"]["status"] == "no_writes"
        expected = [
            ("button:jalon_massage_timer", "00000000000000400100", 10, True),
            ("light:off", "00000000000000000000000000c00100", 10, False),
            ("light:on", "00000000000000000000000000400100", 10, True),
            ("timer:next", _PREFIX, None, None),
            ("timer:next", "000000", 20, True),
        ]
        for n, (name, payload, minutes, light) in enumerate(expected, 1):
            t, trigger, kind, uuid, report, index = stream.device[n - 1]
            op = stream.operations[trigger - 1]
            assert (op.command, op.payload.hex(), op.at_ms + 7) == (name, _STOP, t)
            assert (kind, uuid, report, index) == ("notify", _RX, payload, 0)
            messages = [row for row in stream.published if row[1] == n]
            assert messages == (
                [
                    [t, n, "state", "jalon_massage_timer_bucket", minutes],
                    [t, n, "state", "under_bed_lights_on", light],
                ]
                if minutes is not None
                else []
            )
        assert stream.device[3][1] == stream.device[4][1]


@pytest.mark.parametrize("instant", [0, 1])
def test_local_calendar_alarm_modes_and_disconnect_in_the_delay(instant: int) -> None:
    data = wire_store.load(family="jalon_bed")
    start = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
    # 02:45 is tomorrow (Saturday) in UTC, still today (Thursday) in Kathmandu.
    once = ("ed8003022d4000000000000000000020", "ed8003022d1000000000000000000050")[instant]
    for sid, case in data["scenarios"].items():
        assert case["info"]["time_controls"] == ["clock", "alarm"]
        stream = wire_contract.timeline(case, data["chars"], instant)
        commands = case["commands"]
        for op in stream.operations:
            if op.payload.startswith(b"\xe7"):
                now = start + timedelta(milliseconds=op.at_ms)
                assert op.payload[:9] == bytes(
                    (0xE7, 0x80, 1, 126, now.month - 1, now.day, now.hour, now.minute, now.second)
                )
                assert len(op.payload) == 10 and sum(op.payload) % 256 == 255
        assert _writes(stream, commands, "sync_clock")[0][1].startswith("e78001")
        for key, frame in (
            ("workdays", _WORKDAYS),
            ("daily", "ed8003173bff1300000000000000002b"),
            ("sunday", "ed8003060081090000000000000000ff"),
            ("once", once),
        ):
            clock, alarm, stop = _writes(stream, commands, f"alarm:{key}")
            assert clock[0] == 0 and clock[1].startswith("e78001")
            assert (alarm, stop) == ((107, frame), (114, _STOP))
        assert _writes(stream, commands, "alarm:disable") == [
            (0, _DISABLED),
            (7, _DISABLED),
            (14, _STOP),
        ]
        if sid == "jalon_bed":
            fault = commands["fault:link_loss"]
            assert fault["intended"] and fault["elapsed_ms"] == 107
            (sync,) = _writes(stream, commands, "fault:link_loss")
            assert sync[0] == 0 and sync[1].startswith("e78001")
            assert stream.device[-1] == [
                fault["at_ms"] + 50,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ]
            assert stream.published[-2:] == [
                [fault["at_ms"] + 50, 6, "state", "jalon_massage_timer_bucket", None],
                [fault["at_ms"] + 50, 6, "state", "under_bed_lights_on", None],
            ]
            assert commands["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [260, _RX]]
            sync, alarm, stop = _writes(stream, commands, "after_reconnect:alarm")
            assert sync[0] == 0 and sync[1].startswith("e78001")
            assert (alarm, stop) == ((107, _WORKDAYS), (114, _STOP))


def test_replay_detects_a_different_assembled_timer_and_a_stale_light_report() -> None:
    data = wire_store.load(family="jalon_bed")
    sid = "jalon_bed"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(data, [sid], require_full=True)) == {}
        prefix = data["scenarios"][sid]["info"]["device"][3]
        assert prefix[4] == _PREFIX
        prefix[4] = _PREFIX[:-2] + "f3"
        assert "published" in runner.run(wire_snapshot.replay(data, [sid], require_full=True))[sid]
        prefix[4] = _PREFIX
        # Reporting the light still on after off suppresses the next five-write burst.
        off = data["scenarios"][sid]["info"]["device"][1]
        off[4] = "00000000000000000000000000400100"
        assert (
            "plan_end_ms" in runner.run(wire_snapshot.replay(data, [sid], require_full=True))[sid]
        )
