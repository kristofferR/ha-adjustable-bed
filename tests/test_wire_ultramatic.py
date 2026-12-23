"""OKIN Ultramatic Smart Bed. Check both A/AB/B records against the frozen app UART routes."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_startup, wire_store
from scripts.wire_beds.ultramatic import Ultramatic

_BED = "ultramatic_smart_bed"
_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = "05020000000000"


def _vectors() -> dict[str, str]:
    directory = Path(__file__).parent / "fixtures" / _BED
    return {
        row["id"]: row["expected_bytes"].replace(" ", "").lower()
        for name, key in (("vectors", "commands"), ("alarm_correction", "cases"))
        for row in json.loads((directory / f"{name}.json").read_text())[key]
    }


@pytest.mark.parametrize("bad", [_SERVICE, _TX, _RX])
async def test_wrong_service_or_roles_prevent_startup(bad: str) -> None:
    scenario, layout = wire_inputs.case(_BED)
    if bad == _SERVICE:
        layout["services"]["6e400004" + _SERVICE[8:]] = layout["services"].pop(_SERVICE)
    else:
        layout["properties"][bad] = ["write"] if bad == _TX else ["read"]
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
    controller = await wire_snapshot._build(scenario, client)
    with pytest.raises(ValueError, match="requires its exact UART"):
        await wire_startup.run(controller, scenario.startup, None, None)
    assert recorder.operations == 0


def test_requires_clock_exact_side_global_release_and_matching_query() -> None:
    bed, notify = Ultramatic(2, bytes.fromhex("ed8003")), Mock()
    vectors = _vectors()

    def send(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        send("00b0")
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup clock"):
        send("00b0")
    with pytest.raises(ValueError, match="weekday"):
        send("070426111703060509")
    send(vectors["clock-tuesday"])
    with pytest.raises(ValueError, match="side"):
        send(vectors["HEADUP-A"])
    send(vectors["HEADUP-B"])
    with pytest.raises(ValueError, match="global release"):
        bed.respond("before", "-", b"", 100, notify)
    with pytest.raises(ValueError, match="global release"):
        send("05020000000002")
    send(_STOP)
    with pytest.raises(ValueError, match="side"):
        send("0705ff022359000103")  # Pre-correction type/selector swap.
    send(vectors["alarm-M1-B"])
    with pytest.raises(ValueError, match="status query"):
        send("00b0")
    notify.assert_not_called()
    send("00c0")
    notify.assert_called_once_with(_RX, bytes.fromhex("ed8003017f010630000102ff0323590001"))


def _captures(instant: int):
    snapshot = wire_store.load(family="ultramatic")
    for sid, case in snapshot["scenarios"].items():
        info = case["info"]
        rows = dict(
            wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
        )
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        setup = info["setup"]
        side = setup["entry_data"]["cb24_bed_selection"]
        label = ("AB", "A", "B")[side]
        assert label == ("AB" if sid == _BED else sid.split(":")[1])
        assert info["time_controls"] == ["clock", "alarm"]
        assert dict(setup["gatt"]["services"]) == {_SERVICE: [_TX, _RX]}
        assert setup["gatt"]["properties"] == {
            _TX: ["write-without-response"],
            _RX: ["indicate" if ":indicate:" in sid else "notify"],
        }
        writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for op in stream.operations:
            if op.kind == "notify":
                assert op.characteristic == _RX
            else:
                assert op.kind is False and op.characteristic == _TX
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        yield sid, side, label, rows, stream, writes


@pytest.mark.parametrize("instant", [0, 1])
def test_ready_explicit_clock_gestures_and_renewed_holds(instant: int) -> None:
    vectors = _vectors()
    for sid, _, label, rows, stream, writes in _captures(instant):
        start = ("070426010205030405", "070426071604021956")[instant]
        sync = ("070426010205030449", "070426071604022040")[instant]
        assert writes["connect"] == [(0, ""), (0, start), (200, "00b0"), (500, "00b0")]
        assert writes["sync_clock"] == [(0, sync), (500, sync)]
        assert writes["button:ultramatic_light"] == [(0, vectors[f"LIGHT-{label}"]), (107, _STOP)]
        assert writes["button:ultramatic_release"] == [(100, _STOP)]
        motions = [
            axis + direction
            for axis in ("HEAD", "FOOT", "HEADTILT", "LUMBAR", "HIPS")
            for direction in ("UP", "DOWN")
        ]
        for key in (*motions, "FLAT", "ZG", "ANTI", "M1", "M2"):
            frame = vectors[f"{key}-{label}"]
            assert writes[f"hold_{key}"] == [
                *((ms, frame) for ms in range(0, 1000, 307)),
                (1100, _STOP),
            ]
        for key, name in (
            ("ZG", "button:ultramatic_save_zg"),
            ("ANTI", "button:ultramatic_save_anti"),
            ("M1", "memory_program_1"),
            ("M2", "memory_program_2"),
            ("reset", "button:ultramatic_reset_memory"),
        ):
            frame = vectors[f"{key}-{label}"]
            assert writes[name] == [*((ms, frame) for ms in range(0, 6000, 307)), (6100, _STOP)]
        up = vectors[f"HEADUP-{label}"]
        for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = rows[name]
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            held = [(ms, up) for ms in range(0, end, 307)]
            assert (row["ended_ms"], row["before_release"]) == (end, len(held))
            assert writes[name] == [
                *held,
                (end + 100, _STOP),
                *([(end + 207, _STOP)] if name == "lease:stop" else []),
            ]
        if sid == _BED:
            fault = rows["fault:link_loss"]
            assert fault["intended"] and fault["elapsed_ms"] == 407
            assert writes["fault:link_loss"] == [(0, up)]
            assert stream.device[-5] == [
                fault["at_ms"] + 50,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ]
            reconnect = "reconnect:fault:link_loss"
            assert rows[reconnect]["handles"] == [[258, _TX], [259, _RX]]
            fresh = ("070426010205030549", "070426071604022140")[instant]
            assert writes[reconnect] == [(0, ""), (0, fresh), (200, "00b0"), (500, "00b0")]
            assert stream.device[-1][4:] == [stream.device[-6][4], 1]


def _submission(frame: str) -> list[tuple[int, str]]:
    return [(0, frame), (300, frame), (500, "00c0"), (600, "00c0"), (700, "00c0")]


@pytest.mark.parametrize("instant", [0, 1])
def test_alarm_permissions_and_corrected_wake_selector_order(instant: int) -> None:
    vectors = _vectors()
    for _, side, _, rows, _, writes in _captures(instant):
        query = "button:ultramatic_query_alarm"
        disable = "ultramatic_alarm_disable"
        assert writes[query] == [(0, "00c0"), (200, "00c0")]
        assert rows[query]["step"] < rows[disable]["step"] < rows["ultramatic_alarm_type_1"]["step"]
        if side == 1:
            assert writes[disable] == _submission("07057f010630000001")
        else:
            # An unequal pair has no combined write permission. B is already off.
            assert rows[disable]["status"] == "no_writes" and not writes[disable]
        for wake in (1, 2, 3):
            assert writes[f"ultramatic_alarm_type_{wake}"] == _submission(
                f"07057f0{wake}063000010{side}"
            )
        if side == 0:
            assert rows[disable]["call"]["data"] == {"expect_unequal": True}
            assert rows["ultramatic_disable_equal"]["call"]["data"] == {"expect_unequal": False}
            assert (
                rows["ultramatic_alarm_type_3"]["step"] < rows["ultramatic_disable_equal"]["step"]
            )
            assert writes["ultramatic_disable_equal"] == _submission("07057f030630000000")
        audit = ("audit001-M1-AB", "audit001-ZG-A", "audit001-vibrate-B")[side]
        assert writes["alarm:corrected"] == _submission(vectors[audit])
        # 02:45 is tomorrow (Saturday) in January and today (Thursday) in July.
        day = ("40", "10")[instant]
        assert writes["alarm:once"] == _submission(f"0705{day}02024500010{side}")


@pytest.mark.parametrize("instant", [0, 1])
def test_two_record_feedback_and_selected_publications(instant: int) -> None:
    vectors = _vectors()
    for sid, side, label, _, stream, writes in _captures(instant):
        for key in (
            "timerSwitch",
            "headStrengthAdd",
            "headStrengthReduce",
            "footStrengthAdd",
            "footStrengthReduce",
            "waveAdd",
            "waveReduce",
            "massageOnOff",
        ):
            name = "massage_toggle" if key == "massageOnOff" else f"button:ultramatic_{key}"
            assert writes[name] == [
                (0, vectors[f"{key}-{label}"]),
                (300, "00b0"),
                (600, "00b0"),
                (900, "00b0"),
            ]
        states: dict[int, dict] = defaultdict(dict)
        for _, index, kind, key, value in stream.published:
            assert kind == "state" and key.startswith("ultramatic_")
            states[index][key.removeprefix("ultramatic_")] = value
        queries = [
            i for i, op in enumerate(stream.operations, 1) if op.payload.hex() in ("00b0", "00c0")
        ]
        assert queries == [e[1] for e in stream.device if e[2] == "notify"]
        header = "a50c0e" if sid.endswith(":a5") else "ed8003"
        for i, (ms, trigger, kind, uuid, data, _) in enumerate(stream.device, 1):
            if kind == "disconnect":
                continue
            op = stream.operations[trigger - 1]
            assert ms == op.at_ms + 7 and uuid == _RX
            state = states[i]
            assert state["ab_standalone"] is False
            if op.payload.hex() == "00b0":
                assert data.startswith("a50b0e") and state["ab_timer"] == 0
                if op.command == "connect":
                    assert data == "a50b0e010258030201000204b001030200"
                    assert (state["a_timer"], state["b_timer"]) == (10, 20)
                elif op.command == "massage_toggle":
                    assert state["a_timer"] == (10 if side == 2 else 0)
                    assert state["b_timer"] == (20 if side == 1 else 0)
                elif op.command == "button:ultramatic_headStrengthAdd":
                    assert state["a_head"] == (2 if side == 2 else 3)
                    assert state["b_head"] == (3 if side == 1 else 4)
                continue
            a, b = "017f0106300001", "02020322450000"
            if op.command != "button:ultramatic_query_alarm":
                name = "alarm:once" if op.command == "after_reconnect:alarm" else op.command
                frame = writes[name][0][1]
                if side != 2:
                    a = "01" + frame[4:16]
                if side != 1:
                    b = "02" + frame[4:16]
                if op.command == "ultramatic_disable_equal":
                    assert data == header + "017f0306300000027f0306300000"
                    assert state["a_enabled"] is state["b_enabled"] is state["ab_enabled"] is False
                prefix = label.lower()
                assert state[f"{prefix}_alarm"] == f"{frame[8:10]}:{frame[10:12]}"
                assert state[f"{prefix}_enabled"] is (frame[14:16] == "01")
                assert state[f"{prefix}_days"] == int(frame[4:6], 16)
                assert state[f"{prefix}_wake_type"] == (
                    "Vibrate" if frame[6:8] == "01" else "Position"
                )
                assert state[f"{prefix}_position"] == (None, 0, 1)[int(frame[6:8]) - 1]
            else:
                assert state["ab_days"] == 255 and state["ab_enabled"] is False
                assert state["a_enabled"] is True and state["b_enabled"] is False
            assert data == header + a + b


def test_replay_rejects_stale_massage_status() -> None:
    snapshot = wire_store.load(family="ultramatic")
    events = snapshot["scenarios"][_BED]["info"]["device"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_BED], require_full=True)) == {}
        events[2][4] = events[0][4]  # Still shows a running timer after turning massage off.
        assert (
            "published"
            in runner.run(wire_snapshot.replay(snapshot, [_BED], require_full=True))[_BED]
        )


def test_legacy_combined_disable_with_no_explicit_expectation() -> None:
    snapshot = wire_store.load(family="ultramatic")
    snapshot["scenarios"][_BED]["commands"]["ultramatic_alarm_disable"]["call"]["data"] = {}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_BED], require_full=True)) == {}
