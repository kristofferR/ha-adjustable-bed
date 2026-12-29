"""SUTA Smart Home report literals and stateful wire replay."""

from __future__ import annotations

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import create
from tests.suta_32337_vectors import YOGA_BED_CLICKS

_ASCII_TX = "0000fff2-0000-1000-8000-00805f9b34fb"
_FFE0_TX = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FFE0_RX = "0000ffe2-0000-1000-8000-00805f9b34fb"
_MOON = "suta:SUTA-MOON*"
_TEMP = "suta:SUTA-TEMP*"
_RBHC = "suta:SUTA-RBHC*"
_CURRENT = "suta:32337:"
_STOP = b"AT+CTRL=BOTH STOP\r\n"


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="suta")


def _timeline(snapshot: wire_store.Snapshot, sid: str, instant: int) -> wire_contract.Timeline:
    return wire_contract.timeline(snapshot["scenarios"][sid], snapshot["chars"], instant)


def _writes(trace: wire_contract.Timeline, command: str, tx: str) -> list[wire_contract.Operation]:
    result = [op for op in trace.operations if op.command == command and type(op.kind) is bool]
    assert all(op.kind is True and op.characteristic == tx for op in result)
    return result


@pytest.mark.parametrize("instant", (0, 1))
def test_current_yoga_bed_modes_are_immediate_without_release(snapshot, instant):
    case = snapshot["scenarios"][_CURRENT + "SUTA-YOGABED"]
    trace = _timeline(snapshot, _CURRENT + "SUTA-YOGABED", instant)
    overlay = case["info"]["second"]["commands"] if instant else {}
    for key, literal in YOGA_BED_CLICKS.items():
        phase = f"button:suta_{key}"
        start = overlay.get(phase, case["commands"][phase])["at_ms"]
        assert [(op.at_ms, op.payload) for op in _writes(trace, phase, _FFE0_TX)] == [(start, literal)]


@pytest.mark.parametrize(("instant", "clock"), [(0, b"2601020305"), (1, b"2607160220")])
def test_current_clock_calibration_records_all_three_bursts(snapshot, instant, clock):
    trace = _timeline(snapshot, _CURRENT + "SUTA-A810", instant)
    writes = _writes(trace, "sync_clock", _ASCII_TX)
    assert [op.payload for op in writes] == [b"AT+SD=" + clock + b"\r\n"] * 3 + [
        b"AT+GD\r\n"
    ] * 3 + [b"AT+GA\r\n"] * 3
    assert [op.at_ms - writes[0].at_ms for op in writes] == [0, 200, 400, 1000, 1200, 1400, 2000, 2200, 2400]
    assert any(kind == "diagnostic" and value.get("date") == clock.decode()
               for _, _, kind, _, value in trace.published)


@pytest.mark.parametrize("instant", (0, 1))
def test_current_panel_stop_and_massage_gear(snapshot, instant):
    for name in ("SUTA-A810", "SUTA-F500"):
        sid = _CURRENT + name
        trace = _timeline(snapshot, sid, instant)
        stops = [op for op in _writes(trace, "lease:stop", _ASCII_TX) if op.payload == _STOP]
        assert len(stops) == 2 and stops[1].at_ms - stops[0].at_ms == 200
        gear = [op for op in _writes(trace, "massage:gear", _ASCII_TX) if b" LV" in op.payload]
        assert [op.payload for op in gear] == [
            b"AT+MASS=BOTH HEAD LV10\r\n", b"AT+MASS=BOTH FOOT LV10\r\n",
            b"AT+MASS=BOTH HEAD LV00\r\n", b"AT+MASS=BOTH FOOT LV00\r\n",
        ]
        assert [gear[1].at_ms - gear[0].at_ms, gear[3].at_ms - gear[2].at_ms] == [200, 200]
        explicit = _writes(trace, "button:suta_panel_stop", _ASCII_TX)
        assert [op.payload for op in explicit] == ([_STOP] if name == "SUTA-F500" else [])
    trace = _timeline(snapshot, _CURRENT + "SUTA-F500:without_response", instant)
    assert [(op.kind, op.payload) for op in trace.operations
            if op.command == "button:suta_panel_stop"] == [(False, _STOP)]


@pytest.mark.parametrize("instant", (0, 1))
def test_current_split_release_and_live_recall_bursts(snapshot, instant):
    for model in ("SUTA-200i", "SUTA-300i", "SUTA-400i", "SUTA-B201", "SUTA-U600"):
        trace = _timeline(snapshot, _CURRENT + "paired:" + model, instant)
        movement = _writes(trace, "lease:stop", _ASCII_TX)
        assert [op.payload for op in movement if op.payload == _STOP] == [_STOP]
        # The write already submitted at release may take 7 ms to finish.
        assert 1350 <= movement[-1].at_ms - movement[0].at_ms <= 1350 + snapshot["capture"]["write_ms"]
        recall = _writes(trace, "memory_recall_1", _ASCII_TX)
        assert [op.payload for op in recall] == [b"AT+MODE=BOTH M1\r\n"] * 3
        assert [op.at_ms - recall[0].at_ms for op in recall] == [0, 200, 400]


@pytest.mark.parametrize("instant", (0, 1))
def test_current_fan_restore_replays_the_saved_direction_and_timers(snapshot, instant):
    trace = _timeline(snapshot, _CURRENT + "SUTA-F260:restored", instant)
    writes = _writes(trace, "connect", _ASCII_TX)
    assert [op.payload for op in writes] == [
        b"AT+FUN=MODE UP\r\n", b"AT+FUN=BACK 3\r\n", b"AT+FUN=BACKTIME 005\r\n",
        b"AT+FUN=WAIST 1\r\n", b"AT+FUN=WAISTTIME 092\r\n",
    ] * 3
    assert [op.at_ms for op in writes[::5]] == [200, 400, 600]


@pytest.mark.parametrize("instant", (0, 1))
def test_current_receivers_publish_signed_feedback(snapshot, instant):
    motor = _timeline(snapshot, _CURRENT + "SUTA-RBHC", instant)
    moon = _timeline(snapshot, _CURRENT + "SUTA-MOON", instant)
    temp = _timeline(snapshot, _CURRENT + "SUTA-TEMP", instant)

    def reported(trace, key):
        return [value for _, trigger, kind, name, value in trace.published
                if trigger and kind == "state" and name == key]

    assert set(reported(motor, "suta_second_back_angle")) == {-2}
    assert set(reported(motor, "suta_second_foot_angle")) == {7}
    assert reported(moon, "suta_right_pressure_chart")[0] == {
        "readings": ["low", "11.38"], "back": "11.38",
    }
    chart = reported(moon, "suta_left_pressure_chart")[0]
    assert {zone: chart[zone] for zone in ("back", "waist", "hips", "legs")} == dict.fromkeys(
        ("back", "waist", "hips", "legs"), "low",
    )
    assert reported(moon, "suta_left_airbag_leak") == [3]
    assert reported(moon, "suta_right_airbag_leak") == [-1]
    assert reported(moon, "suta_mattress_temperature")[:2] == [24.3, 25.8]
    assert reported(moon, "suta_temperature_side")[:2] == ["left", "right"]
    assert reported(temp, "suta_left_current_temperature")[:2] == [23, -6]
    assert reported(temp, "suta_low_water")[:2] == [True, False]
    assert reported(temp, "suta_left_circulation")[0] == "low"
    assert reported(temp, "suta_right_circulation")[0] == "high"
    timer = _writes(temp, "select:suta_right_heating_timer=10 h", _FFE0_TX)
    assert [op.payload.hex() for op in timer] == ["5359a1040002020a5f5443"]
    assert "10 h" in reported(temp, "suta_side_2_heating_timer")


@pytest.mark.parametrize(
    ("instant", "clock", "weekday"), [(0, b"2601020305", 5), (1, b"2607160221", 4)]
)
def test_ascii_clock_alarm_readback_and_memory(
    snapshot: wire_store.Snapshot, instant: int, clock: bytes, weekday: int
) -> None:
    trace = _timeline(snapshot, "suta", instant)
    # P1-mode_both_m1 and P1-set_mode_both_m1.
    assert [op.payload for op in _writes(trace, "memory_recall_1", _ASCII_TX)] == [
        b"AT+MODE=BOTH M1\r\n"
    ]
    assert [op.payload for op in _writes(trace, "memory_program_1", _ASCII_TX)] == [
        b"AT+SETMODE=BOTH M1\r\n"
    ] * 2
    assert [op.payload for op in _writes(trace, "sync_clock", _ASCII_TX)] == [
        b"AT+SD=" + clock + b"\r\n"
    ] * 3
    for operation, verb, status in (("enable", b"SA", "01"), ("disable", b"CA", "00")):
        writes = _writes(trace, f"alarm:{operation}", _ASCII_TX)
        assert [op.payload for op in writes] == [
            b"AT+" + verb + b"=" + f"0{weekday}073000\r\n".encode()
        ] * 3 + [b"AT+GA\r\n"] * 3
        assert [op.at_ms - writes[0].at_ms for op in writes] == [0, 107, 214, 321, 428, 535]
        assert any(
            kind == "diagnostic"
            and value.get("alarm")
            == {
                "weekday": weekday,
                "key": "073000" + status,
                "time": "0730",
                "loop": "00",
                "enabled": status,
            }
            and value["alarm_list_complete"] is True
            and value["date"].encode() == clock
            for _, _, kind, _, value in trace.published
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_moon_selects_then_changes_firmness_on_the_same_side(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    case = snapshot["scenarios"][_MOON]
    trace = _timeline(snapshot, _MOON, instant)
    startup = [op for op in trace.operations if op.command == "connect"]
    assert (startup[0].characteristic, startup[0].kind) == (_FFE0_RX, "notify")
    # P2-57, P2-58, P2-59.
    assert [(op.at_ms, op.payload.hex()) for op in _writes(trace, "connect", _FFE0_TX)] == [
        (300, "5359970d00010f605443"),
        (307, "5359970a00010f5d5443"),
        (314, "5359a00100010f5d5443"),
    ]
    literals = Path(__file__).parent / "fixtures" / "suta" / "binary_literals.json"
    frames = {row["prefix"]: row["final_bytes"] for row in json.loads(literals.read_text())}
    for mode in (4, 5, 6, 7, 14):
        for side in (1, 2):
            command = f"moon:adaptive_{mode}_side_{side}"
            accepted = _writes(trace, command, _FFE0_TX)
            for name, value in (("stiff", 1), ("moderate", 2)):
                refused = case["commands"][f"button:suta_adaptive_{mode}_{name}_0{side}0{value}"]
                assert (
                    refused["error"] == "ValueError"
                    and refused["intended"]
                    and not refused.get("writes")
                )
            expected = [frames[f"535997{mode:02x}00020{side}0{level}"] for level in (3, 1, 2)]
            assert [op.payload.hex() for op in accepted] == expected
            triggers = {i for i, op in enumerate(trace.operations, 1) if op.command == command}
            replies = [e for e in trace.device if e[1] in triggers and e[2] == "notify"]
            assert [(e[3], e[4]) for e in replies] == [(_FFE0_RX, frame) for frame in expected]
            times = {e[0] for e in replies}
            assert [
                (state[f"side_{side}_adaptive"], state[f"side_{side}_stiffness"])
                for at, _, kind, key, state in trace.published
                if at in times and kind == "diagnostic" and key == "observations"
            ] == [(mode, 3), (mode, 1), (mode, 2)]
    readback = case["commands"]["moon:automatic_readback"]
    assert any(
        at > readback["at_ms"]
        and kind == "diagnostic"
        and value["side_1_automatic_checked"] is False
        and value["side_2_automatic_checked"] is True
        and value["side_1_temperature"] == 24.3
        and value["side_2_temperature"] == 25.8
        for at, _, kind, _, value in trace.published
    )
    for ending in ("expire", "stop"):
        row = case["commands"][f"lease:{ending}"]
        assert row["call"]["mode"] == "finite_probe" and row["before_release"] == 2
        # P2-1 and P2-2 are two bounded massage selections. No third selection or motor STOP.
        assert [op.payload.hex() for op in _writes(trace, f"lease:{ending}", _FFE0_TX)] == [
            "5359960100020101475443",
            "5359960100020201485443",
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_temp_heating_power_refreshes_both_sides(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    trace = _timeline(snapshot, _TEMP, instant)
    # P2-60, P2-59 and repaired R128-A1 A0/81 response dispatch.
    assert [(op.at_ms, op.payload.hex()) for op in _writes(trace, "connect", _FFE0_TX)] == [
        (300, "5359a10500010f625443"),
        (607, "5359a00100010f5d5443"),
    ]
    assert trace.device[1][3:5] == [_FFE0_RX, "5359a08100041a0b1001075443"]
    power_on = _writes(trace, "switch:suta_heating=on", _FFE0_TX)
    assert [op.payload.hex() for op in power_on] == ["5359a101000101505443", "5359a10500010f625443"]
    states = [
        (at, key, value)
        for at, _, kind, key, value in trace.published
        if kind == "state" and key in ("suta_left_setpoint", "suta_right_setpoint")
    ]
    for side in ("left", "right"):
        assert (power_on[1].at_ms, f"suta_{side}_setpoint", None) in states
        assert (power_on[1].at_ms + 7, f"suta_{side}_setpoint", 30) in states
    (right_setpoint,) = _writes(trace, "number:suta_2_setpoint=40", _FFE0_TX)
    assert right_setpoint.payload.hex() == "5359a103000202287c5443"
    assert (right_setpoint.at_ms + 7, "suta_left_setpoint", 40) in states
    assert (right_setpoint.at_ms + 7, "suta_right_setpoint", 40) in states


@pytest.mark.parametrize("instant", [0, 1])
def test_rbhc_renewal_feedback_stop_deduplication_and_reconnect(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    case = snapshot["scenarios"][_RBHC]
    trace = _timeline(snapshot, _RBHC, instant)
    motion, stop = b"AT+CTRL=BOTH BACK UP\r\n", b"AT+CTRL=BOTH STOP\r\n"
    for ending, deadline, refresh_count in (("expire", 2000, 13), ("stop", 1350, 9)):
        key = f"lease:{ending}"
        writes = _writes(trace, key, _FFE0_TX)
        start = writes[0].at_ms
        assert case["commands"][key]["call"]["renew_after_ms"] == 800
        assert [op.payload for op in writes] == [motion] * refresh_count + [stop, stop]
        # RBHC release is O x2: wait 100 ms on each release submission.
        assert [op.at_ms - start for op in writes[-2:]] == [deadline + 100, deadline + 207]
        positions = [
            value
            for at, _, kind, axis, value in trace.published
            if start < at < start + deadline and kind == "position" and axis == "back"
        ]
        assert positions == sorted(positions) and positions[-1] > positions[0]
    failed = _writes(trace, "fault:link_loss", _FFE0_TX)
    assert [op.payload for op in failed] == [motion]
    assert [event for event in trace.device if event[2] == "disconnect"] == [
        [failed[0].at_ms + 75, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnected = case["commands"]["reconnect:fault:link_loss"]
    assert reconnected["handles"] == [[258, _FFE0_TX], [259, _FFE0_RX]]
    assert _writes(trace, "reconnect:move", _FFE0_TX)[-1].payload == stop
    assert trace.device[-1][3] == _FFE0_RX and trace.device[-1][-1] == 1


def test_negative_name_routes_remain_silent_and_fallback_writes(
    snapshot: wire_store.Snapshot,
) -> None:
    for sid in ("suta:SUTA-DRAW*", "suta:SUTA-DRAWER", "suta:short-name"):
        case = snapshot["scenarios"][sid]
        for instant in (0, 1):
            trace = _timeline(snapshot, sid, instant)
            assert not trace.operations and not trace.device
            assert case["commands"]["connect"]["error"] == "ValueError"
            assert case["commands"]["connect"]["intended"]
    fallback = _timeline(snapshot, "suta:fallback", 0)
    assert _writes(fallback, "back_up", _ASCII_TX)[0].payload == b"AT+CTRL=BOTH BACK UP\r\n"


def test_moon_receiver_rejects_other_endpoints_and_corrupt_frames() -> None:
    scenario, layout = wire_inputs.case(_MOON)
    recipe = create("suta", None, _MOON, layout, scenario.entry_data, family="suta")
    assert recipe is not None
    notify = Mock()
    recipe.bed.respond("subscribe", _FFE0_RX, b"", 0, notify)
    waist = bytes.fromhex("5359960100020101475443")
    with pytest.raises(ValueError, match="Unexpected SUTA write"):
        recipe.bed.respond("write", _FFE0_RX, waist, 1, notify)
    with pytest.raises(ValueError, match="Bad SUTA binary"):
        recipe.bed.respond("write", _FFE0_TX, bytes.fromhex("5359960100020101465443"), 1, notify)
    with pytest.raises(ValueError, match="side 1 or 2"):
        recipe.bed.respond("write", _FFE0_TX, bytes.fromhex("5359960100020301495443"), 1, notify)
    notify.assert_not_called()
    recipe.bed.respond("write", _FFE0_TX, waist, 1, notify)
    notify.assert_called_once_with(_FFE0_RX, waist)


def test_replay_rejects_a_valid_adaptive_report_for_the_wrong_side(
    snapshot: wire_store.Snapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    altered = {**snapshot, "scenarios": {_MOON: deepcopy(snapshot["scenarios"][_MOON])}}
    trace = _timeline(altered, _MOON, 0)
    trigger = next(
        i for i, op in enumerate(trace.operations, 1) if op.command == "moon:adaptive_4_side_1"
    )
    reports = altered["scenarios"][_MOON]["info"]["device"]
    report = next(row for row in reports if row[1] == trigger)
    assert report[4] == "53599704000201034d5443"
    forbidden = Mock(side_effect=AssertionError("replay used capture inputs"))
    monkeypatch.setattr(wire_snapshot, "plan_commands", forbidden)
    monkeypatch.setattr(wire_snapshot, "capture_client", forbidden)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(altered, require_full=True)) == {}
        report[4] = "53599704000202034e5443"
        mismatch = runner.run(wire_snapshot.replay(altered, require_full=True))
        assert _MOON in mismatch
    forbidden.assert_not_called()
