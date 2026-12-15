"""FFE9 and FFE4 traces for the two independently selected ORE apps."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_startup, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ore_ultramatic import OreUltramatic, build

_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FFF0 = "0000fff0-0000-1000-8000-00805f9b34fb"
_FAMILY = "ore_ultramatic"
_LOCAL = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))


def _vectors(app: str) -> dict[int, str]:
    rows = json.loads((Path(__file__).parent / "fixtures" / app / "vectors.json").read_text())
    return {int(row["id"][1:]): row["expected_bytes"].replace(" ", "").lower() for row in rows}


@pytest.mark.parametrize("missing", [_TX, _RX])
async def test_setup_needs_both_characteristics(missing: str) -> None:
    scenario, layout = wire_inputs.case("leva_sleep:P2:2")
    for chars in layout["services"].values():
        if missing in chars:
            chars.remove(missing)
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
    controller = await wire_snapshot._build(scenario, client)
    assert scenario.startup
    with pytest.raises(ValueError, match="^Leva Sleep requires both FFE9 and FFE4$"):
        await wire_startup.run(controller, scenario.startup, None, None)
    assert recorder.operations == 0


def test_rejects_wrong_route_layout_or_incomplete_gesture() -> None:
    assert build(Route("keeson", "other", "unused", {}, {})) is None
    bed = OreUltramatic(leva=False, p1=False, motors=2)
    notify = Mock()

    def send(frame: str, target: str = _TX) -> None:
        bed.respond("write", target, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        send("e6fe16010000000004")
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="FFE9"):
        send("e6fe16010000000004", _RX)
    with pytest.raises(ValueError, match="checksum"):
        send("e6fe16010000000005")
    with pytest.raises(ValueError, match="P2 frame"):
        send("e5fe160000000105")
    with pytest.raises(ValueError, match="layout"):
        send("e6fe161000000000f5")  # Three-motor head, not combined.
    with pytest.raises(ValueError, match="layout"):
        send("e6fe16000001000004")  # Leva Sleep M1.
    send("e6fe16050000000000")
    with pytest.raises(ValueError, match="missing zero release"):
        bed.respond("before", "-", b"", 100, notify)
    with pytest.raises(ValueError, match="changed key"):
        send("e6fe16010000000004")
    send("e6fe16000000000005")
    bed.respond("before", "-", b"", 200, notify)
    notify.assert_not_called()


def test_alarm_requires_own_clock_app_action_and_query() -> None:
    bed, notify = OreUltramatic(leva=True, p1=False, motors=4), Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)

    def send(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="clock"):
        send("ed8003062383130000000000000000d0")  # V80
    send("e780017e0a1a0a172ca8")  # V76
    with pytest.raises(ValueError, match="action"):
        send("ed8003071e820d0000000000000000db")  # Ultramatic V076
    send("ed8003062383130000000000000000d0")
    notify.assert_not_called()
    with pytest.raises(ValueError, match="missing readback"):
        bed.respond("before", "-", b"", 500, notify)
    send("e28003009a")
    notify.assert_called_once_with(_RX, bytes.fromhex("ed800306238313000000000000000000"))
    detail = "Leva Sleep P2 has no programmable presets"
    assert bed.intended("memory_program_2", "ValueError", detail, declared=False)
    assert not bed.intended("memory_program_2", "ValueError", detail, declared=True)
    assert not bed.intended("memory_program_2", "ValueError", detail + "?", declared=False)
    assert not bed.intended("preset_tv", "KeyError", "'tv'", declared=False)


def _writes(stream: wire_contract.Timeline, rows: dict, name: str) -> list[tuple[int, str]]:
    return [
        (op.at_ms - rows[name]["at_ms"], op.payload.hex())
        for op in stream.operations
        if op.command == name
    ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("app", ["leva_sleep", _FAMILY])
def test_report_keys_layouts_and_renewed_motion(app: str, instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    vectors = _vectors(app)
    captured: set[str] = set()
    layouts: set[tuple[bool, int]] = set()
    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        setup = info["setup"]
        if setup["protocol_variant"] != app:
            continue
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        p1 = _FFF0 in dict(setup["gatt"]["services"])
        motors = setup.get("environment", {}).get("motor_count", 2)
        if "bedding" in sid or sid.endswith(":2"):
            assert motors == setup["entry_data"]["motor_count"] == int(sid[-1])
            layouts.add((p1, motors))
        properties = setup["gatt"]["properties"]
        assert properties[_RX] == ["notify"]
        assert properties[_TX] == (["write"] if motors == 3 else ["write-without-response"])
        assert info["time_controls"] == (["alarm"] if p1 else ["clock", "alarm"])
        assert rows["read_positions"]["status"] == "no_writes"
        assert not info.get("interrupted_writes")
        for op in stream.operations:
            if op.kind == "notify":
                assert op.characteristic == _RX
            else:
                assert op.characteristic == _TX and op.kind is ("write" in properties[_TX])
                assert sum(op.payload) % 256 == 255
                if op.payload[0] in (0xE5, 0xE6):
                    captured.add(op.payload.hex())
        # Both reports number their twelve directional examples and release in this order.
        base = 0 if p1 else 13
        release = vectors[base + 13]
        axes = {
            "back": 1,
            "feet": 3,
            **{2: {"both": 5}, 3: {"head": 7}, 4: {"waist": 9, "lumbar": 11}}[motors],
        }
        assert {name for name in rows if name.startswith("cover:") and name.endswith("_open")} == {
            f"cover:{axis}_open" for axis in axes
        }
        for axis, first in axes.items():
            for direction, offset in (("open", 0), ("close", 1)):
                assert _writes(stream, rows, f"cover:{axis}_{direction}") == [
                    *((ms, vectors[base + first + offset]) for ms in range(0, 1000, 107)),
                    (1100, release),
                ]
        for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = rows[name]
            assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
            held = [(ms, vectors[base + 2]) for ms in range(0, end, 107)]
            assert (row["ended_ms"], row["before_release"]) == (end, len(held))
            # Explicit STOP follows the gesture's own 100 ms cleanup.
            assert _writes(stream, rows, name) == [
                *held,
                (end + 100, release),
                *([(end + 207, release)] if name == "lease:stop" else []),
            ]
        if p1:
            assert _writes(stream, rows, "preset:double_tap") == [
                (100, "e5fe160100000203"),
                (207, release),
            ]
            assert _writes(stream, rows, "button:ore_comfort_massage_start") == [
                (100, "e5fe1610000021d5"),
                (207, "e5fe1610000011e5"),
                (314, "e5fe1611000011e4"),
            ]
            assert _writes(stream, rows, "memory_program_2") == [(100, "e5fe1620000009dd")]
            assert _writes(stream, rows, "lights_on") == [(100, "e5fe1631000001d4")]
            assert rows["lights_toggle"]["intended"] and rows["sync_clock"]["intended"]
        else:
            assert _writes(stream, rows, "lights_toggle") == [(100, "e6fe16000002000003")]
            assert rows["lights_on"]["intended"] and rows["memory_program_1"]["intended"]
            for key, frame in (
                (("memory_recall_1", vectors[32]), ("memory_recall_2", vectors[35]))
                if app == "leva_sleep"
                else (("preset_tv", vectors[35]), ("preset_anti_snore", vectors[36]))
            ):
                assert _writes(stream, rows, key) == [
                    *((ms, frame) for ms in range(0, 1000, 107)),
                    (1100, release),
                ]
        if sid.endswith(":2"):
            fault = rows["fault:link_loss"]
            assert fault["intended"] and fault["elapsed_ms"] == 207
            assert _writes(stream, rows, "fault:link_loss") == [(0, vectors[base + 1])]
            assert stream.device[-2] == [
                fault["at_ms"] + 50,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ]
            assert rows["reconnect:fault:link_loss"]["handles"] == [
                [259 if p1 else 258, _TX],
                [261 if p1 else 260, _RX],
            ]
            assert _writes(stream, rows, "after_reconnect:back") == _writes(
                stream, rows, "back_down"
            )
            assert stream.device[-1][4:] == [stream.device[-3][4], 1]
    assert layouts == {(p1, motors) for p1 in (True, False) for motors in (2, 3, 4)}
    assert captured == {frame for frame in vectors.values() if frame.startswith(("e5", "e6"))}


def _checked(body: bytes) -> str:
    return (body + bytes([255 - sum(body) % 256])).hex()


@pytest.mark.parametrize("instant", [0, 1])
def test_local_alarms_and_publications_follow_the_triggering_request(instant: int) -> None:
    snapshot = wire_store.load(family=_FAMILY)
    for case in snapshot["scenarios"].values():
        info = case["info"]
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        leva = info["setup"]["protocol_variant"] == "leva_sleep"
        p1 = _FFF0 in dict(info["setup"]["gatt"]["services"])
        enabled = "set_alarm:True"
        local = _LOCAL[instant] + timedelta(milliseconds=rows[enabled]["at_ms"])
        if p1:
            dow = local.isoweekday() % 7
            body = (
                b"\xeb\xfe\x16"
                + bytes([local.second, local.minute, local.hour, 45, 6, dow])
                + b"\x93\xff\xff\x08"
            )
            query = local + timedelta(milliseconds=107)
            assert _writes(stream, rows, enabled) == [
                (100, _checked(body)),
                (
                    307,
                    _checked(
                        bytes([0xE2, 0xFE, 0x16, query.second, query.minute, query.hour, dow])
                    ),
                ),
            ]
            reply, action = "e2fe162d060093ffff08", 2
        else:
            for name in ("sync_clock", enabled, "set_alarm:False", "alarm:alternate"):
                at = _LOCAL[instant] + timedelta(milliseconds=rows[name]["at_ms"])
                clock = b"\xe7\x80\x01" + bytes(
                    [at.year - 1900, at.month - 1, at.day, at.hour, at.minute, at.second]
                )
                assert _writes(stream, rows, name)[0] == (100, _checked(clock))
            assert _writes(stream, rows, enabled)[1:] == [
                (
                    207,
                    "ed8003062d93110000000000000000b8"
                    if leva
                    else "ed8003062d930f0000000000000000ba",
                ),
                (414, "e28003009a"),
            ]
            assert _writes(stream, rows, "set_alarm:False")[1:] == [
                (207, "ed80030000000000000000000000008f"),
                (414, "e28003009a"),
            ]
            assert _writes(stream, rows, "alarm:alternate")[1] == (
                207,
                "ed8003062383130000000000000000d0" if leva else "ed8003071e820d0000000000000000db",
            )
            reply, action = (
                ("ed8003062d9311000000000000000000", 17)
                if leva
                else ("ed8003062d930f000000000000000000", 15)
            )
        if not leva:
            # 02:45 has passed on Friday UTC and is still ahead on Thursday in Kathmandu.
            once = _writes(stream, rows, "alarm:once")[0 if p1 else 1][1]
            assert bytes.fromhex(once)[9 if p1 else 5] == (64, 16)[instant]

        seen: list[str] = []
        for index, (ms, trigger, kind, uuid, payload, *_) in enumerate(stream.device, 1):
            if kind == "disconnect":
                continue
            op = stream.operations[trigger - 1]
            assert (ms, uuid) == (op.at_ms + 7, _RX)
            state = {
                key: value for t, n, _, key, value in stream.published if t == ms and n == index
            }
            seen.append(op.command)
            if op.command == enabled:
                assert op.payload[0] == 0xE2 and payload == reply
                assert state["ore_ultramatic_alarm_time"] == "06:45"
                assert state["ore_ultramatic_alarm_repeat"] == -109
                assert state["ore_ultramatic_alarm_action"] == action
            elif op.command == "set_alarm:False":
                assert state["ore_ultramatic_alarm_time"] == (None if p1 else "00:00")
                assert state["ore_ultramatic_alarm_repeat"] == (-1 if p1 else 0)
            elif op.command == "alarm:alternate":
                assert state["ore_ultramatic_alarm_action"] == (3 if p1 else 19 if leva else 13)
            elif op.command == "hold_timer":
                assert op.payload.hex() == "e6fe16000000000005"
                if payload.startswith("f4fe16"):
                    if leva:
                        assert state["ore_ultramatic_massage_intensity"] == 0
                    else:
                        assert not state
                else:
                    assert payload == "000000"
                    assert (
                        state["ore_ultramatic_massage_timer"]
                        == state["ore_ultramatic_massage_intensity"]
                        == 2
                    )
                    if leva:
                        assert state["reported_massage_timer_minutes"] == 20
            elif op.command == "massage_timer_20":
                assert op.payload.hex() == "e5fe1610000031c5"
                assert state["ore_ultramatic_massage_timer"] == 2
            if leva and op.command in (enabled, "set_alarm:False"):
                assert state["alarm_enabled"] is (op.command == enabled)
        assert {enabled, "set_alarm:False", "alarm:alternate"} <= set(seen)
        assert seen.count("massage_timer_20" if p1 else "hold_timer") == (1 if p1 else 2)


def test_replay_rejects_valid_but_stale_alarm_status() -> None:
    snapshot = wire_store.load(family=_FAMILY)
    sid = "ore_ultramatic:P1:2"
    events = snapshot["scenarios"][sid]["info"]["device"]
    alarm = next(event for event in events if event[4] == "e2fe162d060093ffff08")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        alarm[4] = "e2fe161e070082ffff08"  # V081, prior to programming
        assert (
            "published" in runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))[sid]
        )
