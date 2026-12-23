"""Easy Rest 1.1.1 (8) E04, E07–E14 including RECHECK, and Dec 5 Q1/Q2."""

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from scripts import wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.easy_rest import build
from scripts.wire_contract import Timeline, ordered, timeline

_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"
_QUIET, _DOT = "easy_rest", "easy_rest:dot:feedback"
_CB37, _ELEVATE = "easy_rest:cb37", "easy_rest:elevate"
_STAR = "easy_rest:cb254202:star"
_CB25 = {"easy_rest:cb254202:default", _STAR, "easy_rest:cb25_star"}
_STAR_READS = {_STAR, "easy_rest:f23_star", "easy_rest:kneading"}
_PROGRESS = _CB25 | _STAR_READS | {"easy_rest:j47"}
_ALARMS = {_QUIET, _DOT, _CB37} | _CB25
_AGAIN = "reconnect:fault:link_loss"
_CONFIG = "2a000005810901ffff00002225124b"
_VERSION = "2a0000058200"
_CB37_ALARM = "2a000003810100"
# Head up, combined up, Flat, STOP. CB37 maps part 3 to the Foot field.
_DEFAULT = ("05020000000100", "05020000000500", "05020800000000", "05020000000000")
_WIRES = {
    **dict.fromkeys({_QUIET, _DOT} | _PROGRESS - _STAR_READS, _DEFAULT),
    **dict.fromkeys(
        _STAR_READS, ("5a0103103000a5", "5a010310300ca5", "5a0103103010a5", "5a010310300fa5")
    ),
    _CB37: ("aa000001010401000000", "aa000001010404000000", "aa000001030109", "aa0000010200"),
    _ELEVATE: ("5a0103103040a5", "5a0103103044a5", "5a0103103046a5", "5a010310300fa5"),
}


def _captures(instant: int) -> Iterator[tuple[str, dict, Timeline]]:
    snapshot = wire_store.load(family="easy_rest")
    assert snapshot["scenarios"].keys() == _WIRES.keys()
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        info = case["info"]
        if sid == _DOT:
            # E04 name-index-eight. The selector follows the mixed-case prefix.
            assert bytes.fromhex(info["setup"]["advertisement_hex"]) == b"\x0b\x09SmArTbEd4X"
        assert info["time_controls"] == (["clock", "alarm"] if sid in _ALARMS else [])
        assert not info.get("interrupted_writes")
        rows = dict(ordered(case["commands"], info["second"]["commands"] if instant else {}))
        yield sid, rows, timeline(case, snapshot["chars"], instant)


def _frames(trace: Timeline, name: str) -> list[str]:
    return [op.payload.hex() for op in trace.operations if op.command == name and op.payload]


def _clock(sid: str, instant: int, ms: int) -> str:
    # Local wall clocks for UTC and Kathmandu. The latter crosses midnight.
    start = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
    time = start + timedelta(milliseconds=ms)
    wall = ("010205", "071004")[instant] + bytes((time.hour, time.minute, time.second)).hex()
    if sid in (_QUIET, _DOT):
        return "07041a" + wall
    if sid == _CB37:
        return "aa00000301081a" + wall + ("00", "05")[instant]
    # CB25 subtracts 2000 twice. Only CB254202 forces Star at revision 150.
    if sid == "easy_rest:cb25_star":
        return "074a" + wall
    return "5a14074a" + wall + "a5"


@pytest.mark.parametrize("instant", (0, 1))
def test_selected_uart_setup_clocks_and_link_loss(instant: int) -> None:
    for sid, rows, trace in _captures(instant):
        for op in trace.operations:
            if op.kind == "notify":
                assert op.characteristic == _RX and op.command in ("connect", _AGAIN)
            elif op.kind == "read":
                assert op.characteristic in (_MAKER, _SOFTWARE) and sid in _PROGRESS
            else:
                assert op.kind is False and op.characteristic == _TX
        for key in ("connect", _AGAIN) if _AGAIN in rows else ("connect",):
            start = rows[key]["at_ms"]
            setup = [(0, _RX, "")]
            if sid in _PROGRESS:
                setup.append((0, _MAKER, ""))
                if sid in _STAR_READS:
                    setup.append((100, _TX, "5a0b00a5"))
                setup.extend(
                    [
                        (107 if sid in _STAR_READS else 0, _SOFTWARE, ""),
                        (200 if sid in _STAR_READS else 100, _TX, _clock(sid, instant, start)),
                    ]
                )
            elif sid == _ELEVATE:
                setup.append((100, _TX, "5a0b00a5"))
            elif sid == _CB37:
                setup.extend(
                    [
                        (100, _TX, _CONFIG),
                        (200, _TX, _clock(sid, instant, start)),
                        (300, _TX, _VERSION),
                    ]
                )
            assert [
                (op.at_ms - start, op.characteristic, op.payload.hex())
                for op in trace.operations
                if op.command == key
            ] == setup
        if sid in _ALARMS:
            assert _frames(trace, "sync_clock") == [
                _clock(sid, instant, rows["sync_clock"]["at_ms"])
            ]
        else:
            assert rows["sync_clock"]["intended"] and not _frames(trace, "sync_clock")
            assert not any(k.startswith("alarm:") for k in rows)
        if sid not in (_DOT, _STAR, _CB37):
            continue
        fault = rows["fault:link_loss"]
        assert [
            (op.at_ms - fault["at_ms"], op.payload.hex())
            for op in trace.operations
            if op.command == "fault:link_loss"
        ] == [(93, _WIRES[sid][0])]
        assert [
            fault["at_ms"] + 155,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in trace.device
        # The latched direct call returns after its wait. It has no further
        # refresh to detect the loss and this return cannot confirm release.
        if sid == _CB37:
            assert (fault["status"], fault["elapsed_ms"]) == ("ok", 1000)
        else:
            assert fault["intended"] and fault["elapsed_ms"] == 193
        assert rows[_AGAIN]["at_ms"] == fault["at_ms"] + fault["elapsed_ms"]
        assert not any(
            fault["at_ms"] + 155 <= op.at_ms < rows[_AGAIN]["at_ms"] for op in trace.operations
        )
        assert rows[_AGAIN]["handles"][:2] == [[258, _TX], [259, _RX]]
        assert (
            _frames(trace, "after_reconnect:foot_down")
            == {
                _DOT: ["05020000000800", "05020000000000"],
                _STAR: ["5a0103103003a5", "5a0103103003a5", "5a010310300fa5"],
                _CB37: ["aa000001010408000000", "aa0000010200"],
            }[sid]
        )


@pytest.mark.parametrize("instant", (0, 1))
def test_renewal_stop_and_moving_progress(instant: int) -> None:
    for sid, rows, trace in _captures(instant):
        key, both, flat, stop = _WIRES[sid]
        assert _frames(trace, "preset_flat") == [flat] * (3 if sid in _PROGRESS else 1) + [stop]
        assert _frames(trace, "hold_head_foot_up") == [both] * (1 if sid == _CB37 else 10) + [stop]
        assert rows["release:before_tick"]["call"]["stop_after_ms"] == 50
        assert [
            (op.at_ms - rows[op.command]["at_ms"], op.payload.hex())
            for op in trace.operations
            if op.command == "release:before_tick"
        ] == [(93, stop)]
        assert any(p[3] == "motor_progress" for p in trace.published) == (sid in _PROGRESS)
        for ending, duration, release in (("expire", 2000, 2093), ("stop", 1375, 1393)):
            command = f"lease:{ending}"
            row = rows[command]
            assert row["call"]["mode"] == ("latched" if sid == _CB37 else "stream")
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1250, 750)
            ticks = [93] if sid == _CB37 else list(range(93, duration, 100))
            assert (row["ended_ms"], row["before_release"]) == (duration, len(ticks))
            assert [
                (op.at_ms - row["at_ms"], op.payload.hex())
                for op in trace.operations
                if op.command == command
            ] == [*((tick, key) for tick in ticks), (release, stop)]
            if sid not in _PROGRESS:
                continue
            moving = []
            for index, (at, trigger, kind, _, frame, *_) in enumerate(trace.device, 1):
                if kind != "notify" or not frame.startswith("a50d"):
                    continue
                op = trace.operations[trigger - 1]
                if op.command != command or op.payload.hex() != key:
                    continue
                assert at == op.at_ms + 7 < row["at_ms"] + duration
                head = int(frame[8:10], 16)
                assert [
                    at,
                    index,
                    "diagnostic",
                    "motor_progress",
                    [head, 37, 0, 12, 0, 0],
                ] in trace.published
                moving.append((at - row["at_ms"], head))
            initial = 22 if ending == "expire" else 42
            assert moving == [
                (100 + i * 200, initial + i * 2) for i in range(10 if ending == "expire" else 7)
            ]


@pytest.mark.parametrize("instant", (0, 1))
def test_preset_light_and_massage_gates(instant: int) -> None:
    for sid, rows, trace in _captures(instant):
        stop = _WIRES[sid][-1]
        if sid in (_QUIET, _DOT):
            for tap, save, frame in (
                ("memory_recall_1", "memory_program_1", "05020001000000"),
                ("preset_reading", "button:easy_rest_save_reading", "05020000200000"),
                ("preset_zero_g", "button:easy_rest_save_zero_g", "05020000100000"),
                ("preset_tv", "button:easy_rest_save_tv", "05020000400000"),
                ("preset_anti_snore", "button:easy_rest_save_anti_snore", "05020000800000"),
            ):
                assert _frames(trace, tap) == [frame, frame, stop]
                assert _frames(trace, save) == [frame] * 55 + [stop]
            toggle = ["05020002000000", "00b0", stop]
            assert _frames(trace, "lights_toggle") == toggle
            if sid == _QUIET:
                for key in ("lights_on", "lights_off"):
                    assert rows[key]["intended"] and _frames(trace, key) == ["00b0", "00c0"]
                assert not any(event[4].startswith("a50b") for event in trace.device)
            else:
                assert rows["lights_on"]["status"] == "no_writes" and not _frames(
                    trace, "lights_on"
                )
                assert (
                    _frames(trace, "lights_off") == _frames(trace, "light:on_after_off") == toggle
                )
            head, timer, tail = "05020000080000", "05020000020000", ["00b0"]
        else:
            for key in (
                "lights_toggle",
                "memory_recall_1",
                "memory_program_1",
                "preset_zero_g",
                "preset_reading",
                "preset_tv",
                "preset_anti_snore",
            ):
                assert rows[key]["intended"] and not _frames(trace, key)
            if sid in (_CB37, _ELEVATE):
                for key in ("massage_head_up", "massage_foot_up", "massage_mode_step"):
                    assert rows[key]["intended"] and not _frames(trace, key)
                if sid == _ELEVATE:
                    assert rows["lumbar_up"]["intended"] and rows["lumbar_down"]["intended"]
                    assert not trace.device
                continue
            if sid in _STAR_READS:
                head, timer, tail = "5a0103103066a5", "5ae00407030000a5", [stop, "5ab000a5"]
            else:
                head, timer, tail = "5a0100000800a5", "05020000020000", [stop, "00b0"]
        assert _frames(trace, "massage_head_up") == [head, *tail]
        assert _frames(trace, "button:easy_rest_massage_timer") == [timer, *tail]


@pytest.mark.parametrize("instant", (0, 1))
def test_timed_alarm_writes_and_correlated_reports(instant: int) -> None:
    for sid, rows, trace in _captures(instant):
        query = {_CB37: _CB37_ALARM, _STAR: "5ac000a5"}.get(sid, "00c0")
        copies = 1 if sid in (_QUIET, _DOT) else 3
        if sid in _ALARMS:
            if sid == _CB37:
                enable, disable = "aa000003020800ff0501061e0000", "aa00000302080000090000000000"
            else:
                trailer = "a5" if sid in _CB25 else "00"
                enable, disable = "0705ff05061e0001" + trailer, "0705ff05061e0000" + trailer
            enabled = rows["alarm:enable"]
            assert enabled["call"]["args"] == [
                {
                    "alarm": {
                        "enabled": True,
                        "hour": 6,
                        "minute": 30,
                        "weekdays": [],
                        "wake_action": "memory_1",
                        "reference_time": "local_start",
                        "record_identity": None,
                    }
                }
            ]
            clock = [] if sid == _CB37 else [_clock(sid, instant, enabled["at_ms"])]
            assert _frames(trace, "alarm:enable") == [*clock, enable] + [query] * copies
            assert _frames(trace, "alarm:disable") == [disable] + [query] * copies
            if sid in (_QUIET, _DOT):
                blank = "070500000000000000" if sid == _QUIET else "07050102061e000000"
                assert _frames(trace, "alarm:disable_initial") == [blank, query]
            if sid == _DOT:
                for key, frame in (
                    ("alarm:zero_g", "0705ff01061e000100"),
                    ("alarm:massage", "0705ff08061e000100"),
                ):
                    assert _frames(trace, key) == [
                        _clock(sid, instant, rows[key]["at_ms"]),
                        frame,
                        query,
                    ]
        reports: dict[str, list[str]] = {}
        for index, (at, trigger, kind, uuid, frame, *subscription) in enumerate(trace.device, 1):
            if kind == "disconnect":
                continue
            op = trace.operations[trigger - 1]
            key = op.command
            if kind == "value":
                assert at == op.at_ms and uuid == op.characteristic
                assert frame == (
                    "313530" if uuid == _SOFTWARE else "53746172" if sid in _STAR_READS else ""
                )
                continue
            assert (kind, at, uuid) == ("notify", op.at_ms + 7, _RX)
            assert subscription == [int(key == _AGAIN or key.startswith("after_reconnect:"))]
            state = {
                field: value
                for t, n, channel, field, value in trace.published
                if (t, n, channel) == (at, index, "state")
            }
            if frame.startswith("a50d"):
                assert sid in _PROGRESS
                continue
            reports.setdefault(key, []).append(frame)
            if frame.startswith("a50b"):
                assert op.payload.hex() == ("5ab000a5" if sid in _STAR_READS else "00b0")
                if key == "lights_toggle":
                    assert frame == "a50b0000025903030800000000010000"
                    assert state == {
                        "under_bed_lights_on": True,
                        "massage_active": True,
                        "massage_timer": 20,
                        "massage_pattern": 3,
                        "massage_head_intensity": 2,
                        "massage_foot_intensity": 4,
                    }
                elif (
                    key in ("lights_off", "light:on_after_off", "after_reconnect:status")
                    and sid == _DOT
                ):
                    assert state["under_bed_lights_on"] is (key != "lights_off")
                elif key == "button:easy_rest_massage_timer":
                    assert state["massage_timer"] == 30
            elif op.payload.hex() == _CONFIG:
                assert frame == "2a000005810003010b020102020000000000000000"
            elif op.payload.hex() == _VERSION:
                assert frame == "2a000005820031353020202020202020202020"
            else:
                assert sid in _ALARMS and op.payload.hex() == query
                if key in ("alarm:enable", "alarm:disable"):
                    on = key == "alarm:enable"
                    if sid == _CB37:
                        assert frame == (
                            "2a000003810900ff0001061e000000"
                            if on
                            else "2a0000038109000000000000000000"
                        )
                    else:
                        assert frame == (
                            "a50c0000ff05061e000100000000000000"
                            if on
                            else "a50c0000ff05061e000000000000000000"
                        )
                    assert state == {
                        "easy_rest_alarm_time": "00:00" if sid == _CB37 and not on else "06:30",
                        "easy_rest_alarm_enabled": on,
                    }
        if sid in _ALARMS:
            assert len(reports["alarm:enable"]) == len(reports["alarm:disable"]) == copies
        if sid == _DOT:
            assert reports["after_reconnect:status"][-1] == reports["alarm:massage"][0]
        if sid == _CB37:
            diag = {k: v for _, _, ch, k, v in trace.published if ch == "diagnostic"}
            assert diag["software_version"] == "150"
            assert diag["configuration_pages"]["1"]["frame"] == reports["connect"][0]


def test_service_and_selector_gates_and_omitted_release() -> None:
    scenario, layout = wire_inputs.case(_STAR)
    route = Route(
        scenario.bed_type,
        None,
        "renamed",
        layout,
        scenario.entry_data,
        {"manufacturer": "STAR Inc.", "revision": "150"},
    )
    assert build(replace(route, bed_type="richmat")) is None
    for name in ("SMARTBED7404", "SMARTBED7405", "SMARTBED", "DOT_BLE_00"):
        assert build(replace(route, entry_data={"ble_device_name": name})) is None
    layout["properties"] = {"*": ["write-without-response", "indicate", "read"], _SOFTWARE: []}
    assert build(route) is None
    del layout["properties"][_SOFTWARE]
    recipe = build(route)
    assert recipe
    reports: list[tuple[str, bytes]] = []

    def receive(action: str, uuid: str, ms: int, frame: str = "") -> bytes:
        return recipe.bed.respond(
            action, uuid, bytes.fromhex(frame), ms, lambda u, b: reports.append((u, b))
        )

    receive("subscribe", _RX, 0)
    assert receive("read", _MAKER, 0) == b"STAR Inc."
    with pytest.raises(ValueError, match="No Easy Rest cb254202 command"):
        receive("write", _TX, 100, "5a0103103000a5")
    receive("write", _TX, 200, "05020000000100")
    with pytest.raises(ValueError, match="expected cadence"):
        receive("write", _TX, 299, "05020000000100")
    receive("write", _TX, 400, "05020000000100")
    assert reports == [
        (_RX, bytes.fromhex("a50d00001900280000000f")),
        (_RX, bytes.fromhex("a50d00001b00280000000f")),
    ]
    with pytest.raises(ValueError, match="without STOP"):
        receive("before", "-", 450)
    with pytest.raises(ValueError, match="before STOP"):
        receive("write", _TX, 450, "00b0")
    receive("write", _TX, 500, "05020000000000")
    receive("before", "-", 600)
    # Revision 150 forces a Star clock despite default motor framing.
    with pytest.raises(ValueError, match="clock weekday"):
        receive("write", _TX, 600, "5a14074a010206030405a5")
    receive("write", _TX, 600, "5a14074a010205030405a5")
    assert (
        recipe.bed.intended("lights_toggle", "ServiceValidationError", "different", declared=True)
        is None
    )


def test_a_new_command_cannot_mask_a_missing_latched_stop() -> None:
    scenario, layout = wire_inputs.case(_CB37)
    recipe = build(Route("easy_rest", None, "renamed", layout, scenario.entry_data))
    assert recipe
    receive = recipe.bed.respond

    def ignore(*_: object) -> None:
        pass

    receive("subscribe", _RX, b"", 0, ignore)
    receive("write", _TX, bytes.fromhex("aa000001010401000000"), 100, ignore)
    with pytest.raises(ValueError, match="before STOP"):
        receive("write", _TX, bytes.fromhex(_CONFIG), 200, ignore)
    with pytest.raises(ValueError, match="without STOP"):
        receive("before", "-", b"", 300, ignore)
    receive("write", _TX, bytes.fromhex("aa0000010200"), 400, ignore)
    receive("before", "-", b"", 500, ignore)


def test_file_only_replay_rejects_an_earlier_valid_progress_report() -> None:
    snapshot = wire_store.load(family="easy_rest")
    case = snapshot["scenarios"][_STAR]
    trace = timeline(case, snapshot["chars"], 0)
    moving = [
        event
        for event in case["info"]["device"]
        if event[4].startswith("a50d") and trace.operations[event[1] - 1].command == "lease:expire"
    ]
    assert moving[0][4] != moving[1][4]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_STAR], require_full=True)) == {}
        moving[1][4] = moving[0][4]
        failures = runner.run(wire_snapshot.replay(snapshot, [_STAR], require_full=True))
    assert failures[_STAR].startswith("published at")
