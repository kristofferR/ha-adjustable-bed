"""Snore Monitor BED P1 gestures, status replies and single/triple alarm schedules."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.onlysnore import Receiver, build

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITER = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_READER = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_HARDWARE = "00002a27-0000-1000-8000-00805f9b34fb"
_TRIPLE = "onlysnore:triple"
_VECTORS = {
    row["id"]: bytes.fromhex(row["expected_bytes"]).hex()
    for row in json.loads((Path(__file__).parent / "fixtures/onlysnore/commands.json").read_text())
}
_UP = _VECTORS["head_up"]
_STOP = _VECTORS["stop"]


def test_bed_service_and_characteristic_properties() -> None:
    scenario, layout = wire_inputs.case(_TRIPLE)
    route = Route("onlysnore", None, "any", layout, scenario.entry_data)
    assert build(route) is not None  # Indications are sufficient.
    assert build(Route("onlysnore", "p2", _TRIPLE, layout, scenario.entry_data)) is None
    assert build(Route("onlysnore", None, _TRIPLE, layout, {"product_type": "wifi"})) is None
    props = layout["properties"]
    props[_WRITER] = ["write"]
    assert build(route) is None
    props["*"] = ["write-without-response", "notify"]
    props[_WRITER] = []
    assert build(route) is None
    del props[_WRITER]
    assert build(route) is not None
    props[_READER] = []
    assert build(route) is None
    del layout["properties"]
    assert build(route) is not None
    layout["services"]["other"] = layout["services"].pop(_SERVICE)
    assert build(route) is None


def test_gestures_cannot_hide_a_missing_or_wrong_release() -> None:
    bed, notify = Receiver({}), Mock()

    def write(frame: str, at: int = 0) -> None:
        bed.respond("write", _WRITER, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_UP)
    bed.respond("subscribe", _READER, b"", 0, notify)
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("write", "other", _WRITER, bytes.fromhex(_UP), 0, notify)
    for bad in (_UP[:-2], "050208000000000f", "0502000000030000", "07057f05080f00010001", "00d0"):
        with pytest.raises(ValueError):
            write(bad)
    write(_VECTORS["memory_1"])
    with pytest.raises(ValueError, match="while held"):
        write(_VECTORS["memory_1_program"], 5499)
    write(_VECTORS["memory_1_program"], 5500)
    for bad in (_STOP, _UP, "00b0"):
        with pytest.raises(ValueError, match="while held"):
            write(bad, 5600)
    with pytest.raises(ValueError, match="Missing"):
        bed.respond("before", "-", b"", 5600, notify)
    write(_VECTORS["stop_program"], 5600)
    write("020b0203010000", 5700)
    with pytest.raises(ValueError, match="while held"):
        write(_STOP, 5800)
    write("020b0001", 5800)
    write("00b0", 5900)
    notify.assert_called_once_with(
        _READER, bytes.fromhex("a50b000000000100010000000000000001000000")
    )
    assert not bed.intended(
        "massage_toggle", "ValueError", "Refresh BED state before toggling massage", declared=False
    )
    assert not bed.intended("alarm:slot_3", "AlarmError", "different rejection", declared=True)


@pytest.fixture(params=[("onlysnore", 0), ("onlysnore", 1), (_TRIPLE, 0), (_TRIPLE, 1)])
def capture(request):
    sid, instant = request.param
    snapshot = wire_store.load(family="onlysnore")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    assert info["setup"]["entry_data"] == {"product_type": "single"}
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert info["time_controls"] == ["clock", "alarm"]
    assert not info.get("gaps") and all(p[2] == "state" for p in run.published)
    assert {k for k, r in rows.items() if r.get("intended")} == (
        {"fault:link_loss"} if sid == _TRIPLE else {"massage_toggle", "alarm:slot_3"}
    )
    interrupted = {i for i, _ in overlay.get("interrupted_writes", info["interrupted_writes"])}
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for i, op in enumerate(run.operations, 1):
        if op.kind in ("notify", "read"):
            continue
        assert op.kind is False and op.characteristic == _WRITER
        if i not in interrupted:
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    return sid == _TRIPLE, instant, rows, run, writes


def test_motors_save_threshold_and_both_lease_endings(capture) -> None:
    triple, _, rows, run, writes = capture
    axes = {"back": "head", "legs": "foot", "head": "headrest", "lumbar": "lumbar", "hips": "hips"}
    for key, axis in axes.items():
        for gesture, direction in (("open", "up"), ("close", "down")):
            frame = _VECTORS[f"{axis}_{direction}"]
            assert writes[f"cover:{key}_{gesture}"] == [(157 * i, frame) for i in range(10)] + [
                (1600, _STOP)
            ]
    for name in ("reading", "tv", "zero_gravity", "anti_snore_preset", "memory_1", "memory_2"):
        key = (
            f"memory_program_{name[-1]}"
            if name.startswith("memory")
            else f"button:onlysnore_save_{name}"
        )
        assert writes[key] == [(0, _VECTORS[name + "_program"]), (250, _VECTORS["stop_program"])]
    assert writes["lights_toggle"] == [(0, _VECTORS["light"]), (107, _STOP)]
    assert rows["read_positions"]["status"] == "no_writes"
    assert writes["stop:back_open"] == [(0, _UP), (157, _UP), (400, _STOP), (507, _STOP)]
    assert writes["hold_preset_memory_1"] == [(157 * i, _VECTORS["memory_1"]) for i in range(7)] + [
        (1100, _STOP)
    ]
    for end, count, deadline in (("expire", 13, 2000), ("stop", 9, 1375)):
        name = f"lease:{end}"
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, deadline)
        expected = [(i * 157, _UP) for i in range(count)] + [(deadline + 100, _STOP)]
        if end == "stop":  # The explicit STOP runs in its own command context.
            expected.append((deadline + 207, _STOP))
        assert writes[name] == expected
    if triple:
        assert writes["hold:save_memory_1"] == [
            (i * 157, "0502000100000000") for i in range(36)
        ] + [(5652, "050200010000000f"), (5850, "050200000000000f")]
        assert writes["fault:link_loss"] == [(0, _UP), (157, _UP)]
        start = rows["fault:link_loss"]["at_ms"]
        assert [event for event in run.device if event[2] == "disconnect"] == [
            [start + 230, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        reconnect = rows["reconnect:fault:link_loss"]
        assert reconnect["at_ms"] == start + 414
        assert reconnect["handles"][:2] == [[258, _WRITER], [259, _READER]]


def _feedback(run: wire_contract.Timeline, triple: bool) -> dict:
    """Join query, reply and state by operation and device-event ordinals."""
    reports = defaultdict(list)
    subscription = 0
    for n, (at, trigger, kind, uuid, payload, *rest) in enumerate(run.device, 1):
        state = {
            key.removeprefix("onlysnore_"): val
            for t, i, _, key, val in run.published
            if (t, i) == (at, n)
        }
        if kind == "disconnect":
            assert state["alarm_count"] is None and state["massage"] is None
            subscription += 1
            continue
        op = run.operations[trigger - 1]
        if kind == "value":
            assert triple and op.kind == "read"
            assert (payload, state) == {
                _FIRMWARE: ("312e32", {"firmware": "1.2"}),
                _HARDWARE: ("424544", {"hardware": "BED"}),
            }[uuid]
            continue
        assert (kind, at, uuid, rest) == ("notify", op.at_ms + 7, _READER, [subscription])
        query = op.payload.hex()
        assert (
            payload[:4]
            == {"00a0": "a50a", "00b0": "a50b", "00c0": "a50c", "00d0": "a50d", "00e0": "a50e"}[
                query
            ]
        )
        reports[op.command].append((payload, state))
        if query == "00a0":
            assert payload == ("a50a08000000000003" if triple else "a50a08000000000001")
            assert state["alarm_count"] == (3 if triple else 1)
    return reports


def test_setup_and_status_driven_controls(capture) -> None:
    triple, instant, rows, run, writes = capture
    reports = _feedback(run, triple)
    hooks = [("notify", _READER)] + ([("read", _FIRMWARE), ("read", _HARDWARE)] if triple else [])
    assert [
        (op.kind, op.characteristic) for op in run.operations if isinstance(op.kind, str)
    ] == hooks * (2 if triple else 1)
    assert writes["connect"] == [
        (100, ("07047e000204030405", "07047e061003021338")[instant]),
        (407, "00b0"),
        (514, "00a0"),
    ]
    clock = (
        ("07047e000204030433", "07047e06100302142a")
        if triple
        else ("07047e000204030435", "07047e06100302142c")
    )
    assert writes["sync_clock"] == [(0, clock[instant])]
    if triple:
        assert reports["connect"][0] == (
            "a50b000059020304060000000000000107000006",
            {"privacy": "on", "detection": "on", "intervention": "7", "massage": True},
        )
        assert writes["reconnect:fault:link_loss"] == [
            (100, ("07047e00020403052a", "07047e061003021521")[instant]),
            (407, "00b0"),
            (514, "00a0"),
        ]
    else:
        assert rows["massage_toggle"]["error"] == "ValueError"
        assert writes["massage_toggle"] == [(0, "00b0")] and not reports["massage_toggle"]
        assert len(reports["connect"]) == 1
    for option, key, on in (("on", "massage_all", True), ("off", "massage_stop_all", False)):
        name = f"switch:onlysnore_massage={option}"
        frame = _VECTORS[key]
        assert writes[name] == [(0, frame), (7, frame), (114, _STOP), (321, "00b0"), (378, "00b0")]
        assert [s["massage"] for _, s in reports[name]] == [on, on]
        for setting, prefix in (("privacy", "01b2"), ("detection", "01b5")):
            name = f"switch:onlysnore_{setting}={option}"
            frame = prefix + ("01" if on else "00")
            assert writes[name] == (
                [(0, frame), (307, "00b0")]
                if setting == "privacy"
                else [(0, frame), (107, frame), (414, "00b0")]
            )
            assert reports[name][0][1][setting] == option
    toggle = "massage_toggle" if triple else "massage:retry"
    setting = "off" if triple else "on"
    assert writes[toggle] == writes[f"switch:onlysnore_massage={setting}"]
    assert [s["massage"] for _, s in reports[toggle]] == [not triple] * 2
    for key, action in (
        ("massage_mode_step", "massage_wave_next"),
        ("button:onlysnore_massage_timer_next", "massage_timer_next"),
        ("button:onlysnore_massage_head_strength_next", "massage_head_strength_next"),
        ("button:onlysnore_massage_foot_strength_next", "massage_foot_strength_next"),
    ):
        assert writes[key] == [(0, _VECTORS[action]), (107, _STOP), (314, "00b0")]
    assert writes["select:onlysnore_intervention=off"] == [(0, "020b0000010000"), (307, "00b0")]
    assert reports["select:onlysnore_intervention=off"][0][1]["intervention"] == "off"
    for level in (1, 3, 6):
        name = f"select:onlysnore_intervention={level}"
        assert writes[name] == [(0, f"020b010{level}010000"), (307, "00b0")]
        assert reports[name][0][1]["intervention"] == str(level)
        assert writes[f"button:onlysnore_demo_{level}"] == [
            (0, f"020b020{level}010000"),
            (1000, "020b0001"),
        ]


def test_alarm_slots_local_week_and_readback(capture) -> None:
    triple, instant, _, run, writes = capture
    reports = _feedback(run, triple)
    refresh = [(0, "00a0"), (307, "00b0"), (514, "00c0")]
    if triple:
        refresh += [(721, "00d0"), (928, "00e0")]
        assert writes["after_reconnect:refresh"] == refresh
        assert writes["alarm:soft"] == [(0, _VECTORS["alarm3_0"]), (307, "00c0")]
        assert reports["alarm:soft"][0][1]["alarm_1_soft"] is True
        assert writes["alarm:slot_3"] == [(0, "07077f05071e00010000"), (307, "00e0")]
        assert writes["alarm:off"] == [(0, _VECTORS["alarm3_2"]), (307, "00e0")]
        assert reports["alarm:off"][0][1]["alarm_3_enabled"] is False
    else:
        for index, code in enumerate((1, 9, 5, 6, 8)):
            name = f"alarm:action_{index}"
            assert writes[name] == [(0, _VECTORS[f"alarm_type_{index}"]), (307, "00c0")]
            assert reports[name][0][1]["alarm_1_action"] == code
        assert not writes["alarm:slot_3"]
        assert writes["alarm:off"] == [(0, _VECTORS["alarm_close"]), (307, "00c0")]
        assert reports["alarm:off"][0][1]["alarm_1_enabled"] is False
    assert writes["button:onlysnore_refresh"] == refresh
    unset = reports["button:onlysnore_refresh"][2]
    assert unset[0] == "a50c080000000000000100" and unset[1]["alarm_1_enabled"] is False
    assert writes["alarm:repeat"] == [
        (0, "07054101071e00010000" if triple else "07054101071e000101"),
        (307, "00c0"),
    ]
    # Friday after 02:45 advances to Saturday. Thursday in Kathmandu is still before 02:45.
    week = ("40", "10")[instant]
    frame = f"0706{week}01022d00010000" if triple else f"0705{week}01022d000101"
    assert writes["alarm:once"] == [(0, frame), (307, "00d0" if triple else "00c0")]
    slot = "alarm_2" if triple else "alarm_1"
    expected = {
        f"{slot}_action": 1,
        f"{slot}_time": "02:45",
        f"{slot}_week": int(week, 16),
        f"{slot}_enabled": True,
    }
    if triple:
        expected["alarm_2_soft"] = False
        # A001 applies the local week calculation even to a triple disable.
        assert writes["alarm:close_once"] == [(0, f"0705{week}01022d00000000"), (307, "00c0")]
        assert reports["alarm:close_once"][0][1]["alarm_1_enabled"] is False
        assert reports["after_reconnect:refresh"][3] == reports["alarm:once"][0]
    reply = "a50d" if triple else "a50c"
    assert reports["alarm:once"] == [(f"{reply}0800{week}01022d000100", expected)]


def test_only_complete_enabled_alarm_calls_count_as_time_coverage() -> None:
    case = wire_store.load(family="onlysnore")["scenarios"]["onlysnore"]
    row = case["commands"]["alarm:once"]
    args = row["call"]["kwargs"]
    assert set(args) == {"slot", "enabled", "hour", "minute", "week", "type_index", "soft"}
    probe = {"info": {"time_controls": ["alarm"], "second": {}}, "commands": {"set": row}}
    assert not wire_contract.missing_time_controls(probe)
    for key in (*args, None):
        row["call"]["kwargs"] = (
            {k: v for k, v in args.items() if k != key} if key else {**args, "enabled": False}
        )
        assert wire_contract.missing_time_controls(probe) == {"alarm"}


def test_replay_rejects_a_stale_status_that_reverses_the_toggle() -> None:
    snapshot = wire_store.load(family="onlysnore")
    case = snapshot["scenarios"]["onlysnore"]
    run = wire_contract.timeline(case, snapshot["chars"], 0)
    updates = {run.operations[event[1] - 1].command: event for event in case["info"]["device"]}
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, ["onlysnore"], require_full=True)) == {}
        updates["switch:onlysnore_detection=off"][4] = updates["switch:onlysnore_massage=on"][4]
        failure = runner.run(wire_snapshot.replay(snapshot, ["onlysnore"], require_full=True))
        assert "massage:retry write 0" in failure["onlysnore"]
