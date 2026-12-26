"""Tempur Curve 1.7 P1 vectors, including the repaired alarm dispatch boundary."""

import json
from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.tempur_curve import TempurCurve, build

_APP = "tempur_curve"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_VECTORS = Path(__file__).parent / "fixtures/keeson_layout_app/vectors.json"
_P1 = {
    item["id"]: item["expected_bytes"]
    for item in json.loads(_VECTORS.read_text())["com-ore-tempur"]["vectors"]
    if item["protocol"] == "P1"
}
_ZERO = _P1["key-release"]
_TIMER = _P1["key-massage_timer"]
_LIMIT = "Each alarm table supports at most 3 enabled records"
_RECONNECT = "reconnect:fault:link_loss"


async def test_remote_selects_each_last_match_across_services() -> None:
    scenario, layout = wire_inputs.case(_APP)
    tx = "0000fff1-0000-1000-8000-00805f9b34fb"
    rx = "0000fff2-0000-1000-8000-00805f9b34fb"
    layout["service_scoped"] = True
    layout["services"].update({tx: [_TX], rx: [_RX]})
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_APP)
    assert case["gatt_services"]["1"] == rx
    assert case["gatt_services"]["2"] == tx
    assert case["published"][0] == [0, 1, "state", "app_timer_status", 0]
    assert case["published"][-1][2:] == ["state", "app_timer_status", 30]


def test_remote_initialization_release_and_alarm_validation() -> None:
    scenario, layout = wire_inputs.case(_APP)
    route = Route(_APP, None, "arbitrary", layout, scenario.entry_data)
    assert build(replace(route, variant="classic")) is None
    assert build(replace(route, entry_data={"product_type": "other"})) is None
    assert build(replace(route, layout={"services": {"only": [_TX]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, TempurCurve)
    bed, notify = recipe.bed, Mock()

    def write(frame: str, at: int = 2007) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_P1["clock-2026"])
    bed.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="too early"):
        write(_P1["clock-2026"], 1999)
    with pytest.raises(ValueError, match="clock initialization"):
        write(_P1["key-head_up"])
    write(_P1["clock-2026"])
    assert bed.clock == datetime(2026, 10, 26, 12, 34, 56)
    with pytest.raises(ValueError, match="checksum"):
        write("e5fe160100000004")
    with pytest.raises(ValueError, match="Unknown"):
        write("e5fe160000000105")  # Classic head up.
    write(_TIMER)
    with pytest.raises(ValueError, match="before release"):
        write(_TIMER)
    with pytest.raises(ValueError, match="before release"):
        write(_P1["key-light"])
    with pytest.raises(ValueError, match="missing release"):
        bed.respond("before", "-", b"", 2300, notify)
    write(_ZERO)
    write(_P1["shutdown"])
    with pytest.raises(ValueError, match="second dismissal"):
        write(_ZERO)
    write(_P1["shutdown"])
    notify.reset_mock()
    with pytest.raises(ValueError, match="alarm record"):
        write("ed8003071e0303000000000000000064")  # Correct checksum but no high day bit.
    write(_P1["alarm-True-3"])
    assert not bed.intended("alarm:weekly_overflow", "ValueError", _LIMIT, declared=True)
    write(_P1["alarm-False-3"])
    assert bed.intended("alarm:weekly_overflow", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:weekly", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:weekly_overflow", "ValueError", "other", declared=True)
    assert not bed.intended("alarm:weekly_overflow", "ValueError", _LIMIT, declared=False)
    write(_P1["alarm-False-0"])
    assert not bed.intended("alarm:delay_overflow", "ValueError", _LIMIT, declared=True)
    notify.assert_not_called()
    bed.respond("disconnect", "-", b"", 3000, notify)
    bed.respond("subscribe", _RX, b"", 3100, notify)
    with pytest.raises(ValueError, match="clock initialization"):
        write(_P1["key-head_up"], 5107)


async def test_unselected_delay_table_can_suppress_weekly_dispatch() -> None:
    # R033-001. Restore four quiet same-day rows, which the normal slot API
    # prevents creating. They are all past when the July session opens.
    scenario, layout = wire_inputs.case(_APP)
    stored = {"alarms": {str(i): [i + 6, 15, [], False, "2026-01-02"] for i in range(2, 6)}}
    case = await wire_snapshot.capture_scenario(
        replace(scenario, restored_state=stored), layout, family=_APP
    )
    blocked = case["commands"]["alarm:weekly"]
    assert (blocked["error"], blocked["detail"], blocked["writes"]) == ("ValueError", _LIMIT, [])
    assert "intended" not in blocked
    admitted = case["second"]["commands"]["alarm:weekly"]
    assert admitted["call"] == blocked["call"]
    assert admitted["writes"] == [[0, _TX, True, "ed8003071e82000000000000000000e8", 1, 0]]


@pytest.mark.parametrize("instant", [0, 1])
def test_p1_remote_controls_lease_and_alarm_order(instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][_APP]
    info = case["info"]
    change = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], change.get("commands", {})))
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not change.get("gaps", info.get("gaps"))
    assert not change.get("interrupted_writes", info.get("interrupted_writes"))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == _RX
        else:
            assert op.characteristic == _TX and op.kind is True
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    for command, clocks in (
        ("connect", ("e780017e000203040709", "e780017e061002133ab4")),
        (_RECONNECT, ("e780017e000203042ee2", "e780017e0610021425c8")),
    ):
        assert writes.pop(command) == [(0, ""), (2000, clocks[instant])]
    assert rows["head_up"]["at_ms"] == 2507
    assert rows[_RECONNECT]["handles"][:2] == [[258, _RX], [259, _TX]]
    assert writes.pop("sync_clock") == [
        (0, ("e780017e0002030414fc", "e780017e061002140be2")[instant])
    ]
    assert writes.pop("fault:link_loss") == [(0, _P1["key-head_down"]), (107, _P1["key-head_down"])]

    def held(name: str, key: str) -> None:
        sequence = writes.pop(name)
        release_at, frame = sequence.pop()
        assert release_at in (1000, 1001) and frame == _ZERO
        assert sequence == [(i * 107, key) for i in range(10)]

    for axis, alias, motor in (("head", "head", "back"), ("foot", "feet", "legs")):
        for direction, action in (("up", "open"), ("down", "close")):
            key = _P1[f"key-{axis}_{direction}"]
            held(f"{alias}_{direction}", key)
            held(f"{motor}_{direction}", key)
            held(f"hold_{axis}_{direction}", key)
            held(f"cover:{motor}_{action}", key)
            assert writes.pop(f"stop:{motor}_{action}") == [
                (0, key),
                (107, key),
                (214, key),
                (300, _ZERO),
                (307, _ZERO),
            ]
        for name in (f"{alias}_stop", f"{motor}_stop", f"cover:{motor}_stop"):
            assert writes.pop(name) == [(0, _ZERO)]
    assert writes.pop("stop_all") == [(0, _ZERO)]
    for key in ("anti_snore_I", "lounge_II", "tv_III", "reset"):
        for prefix in ("hold_", "button:"):
            held(prefix + key, _P1["key-" + key])
    for name, key in (
        ("button:massage_timer", _TIMER),
        ("timer:next", _TIMER),
        ("after_reconnect:timer", _TIMER),
        ("button:massage_foot_add", _P1["key-massage_foot_add"]),
        ("button:massage_head_add", _P1["key-massage_head_add"]),
    ):
        assert writes.pop(name) == [(0, key), (307, _ZERO)]
    for name, vector in (
        ("preset_flat", "key-flat"),
        ("button:zero_g", "key-zero_g"),
        ("button:light", "key-light"),
        ("rename_device", "name-3"),
        ("rename:limit", "name-14"),
        ("rename:accent", "name-1"),
    ):
        assert writes.pop(name) == [(0, _P1[vector])]
    for end, count, tail in (
        ("expire", 19, [(2000, _ZERO)]),
        ("stop", 13, [(1375, _ZERO), (1382, _ZERO)]),
    ):
        name = f"lease:{end}"
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, tail[0][0])
        assert writes.pop(name) == [(i * 107, _P1["key-head_up"]) for i in range(count)] + tail
    for name in ("stop_wake_routine", "button:dismiss_alarm"):
        assert writes.pop(name) == [(0, _P1["shutdown"]), (407, _P1["shutdown"])]
        assert list(rows.values())[rows[name]["step"] + 1]["at_ms"] == rows[name]["at_ms"] + 814

    # The slot moves from weekly to one-time. Weekly clears before the delay table.
    assert writes.pop("alarm:weekly") == [(0, "ed8003071e82000000000000000000e8")]
    delay = ("ed8002050a370000000000000000004a", "ed800205370400000000000000000050")[instant]
    assert writes.pop("alarm:once") == [(0, _P1["alarm-True-0"]), (507, delay)]
    assert writes.pop("alarm:later") == [
        (0, ("ed8002050a3700060a37000000000003", "ed80020537040006370400000000000f")[instant])
    ]
    assert writes.pop("alarm:third_delay") == [
        (0, ("ed8002050a3700060a3700070a3700bb", "ed8002053704000637040007370400cd")[instant])
    ]
    for label, vector in (
        ("monday", "alarm-op-mode1-unselected-delay-boundary"),
        ("monday_sunday", "alarm-True-1"),
        ("quiet", "alarm-True-2"),
        ("third_weekly", "alarm-True-3"),
    ):
        assert writes.pop(f"alarm:{label}") == [(0, _P1[vector])]
    rejected = {"alarm:delay_overflow", "alarm:weekly_overflow"}
    assert {name for name, row in rows.items() if row.get("intended")} == rejected
    for name in rejected:
        row = rows[name]
        assert (row["error"], row["detail"], row["writes"]) == ("ValueError", _LIMIT, [])
    assert writes.pop("stop:after_recall") == [
        (0, _P1["key-flat"]),
        (7, _P1["key-head_up"]),
        (107, _P1["key-head_up"]),
        (114, _ZERO),
    ]
    assert not writes


@pytest.mark.parametrize("instant", [0, 1])
def test_timer_samples_follow_the_request_and_the_current_subscription(instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][_APP]
    change = case["info"]["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], change.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert trace.device[5] == [
        rows["fault:link_loss"]["at_ms"] + 155,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    reports = []
    for at, trigger, kind, uuid, frame, subscription in trace.device:
        if kind == "disconnect":
            continue
        op = trace.operations[trigger - 1]
        assert kind == "notify" and uuid == _RX
        assert op.kind == "notify" or op.payload.hex() == _TIMER
        assert at == op.at_ms + (0 if op.kind == "notify" else 7)
        assert subscription == int(op.command in (_RECONNECT, "after_reconnect:timer"))
        reports.append((op.command, frame))
    assert reports == [
        ("connect", _P1["notify-16-0-255"]),
        ("button:massage_timer", _P1["notify-16-32-3"]),
        ("button:massage_timer", _P1["notify-16-0-1"]),
        ("timer:next", "00" * 14 + "2003000000"),
        ("timer:next", _P1["notify-19-0-2"]),
        (_RECONNECT, _P1["notify-19-0-2"]),
        ("after_reconnect:timer", _P1["notify-20-32-3"]),
    ]
    assert trace.published == [
        [trace.device[i - 1][0], i, "state", "app_timer_status", minutes]
        for i, minutes in ((1, 0), (3, 10), (5, 20), (7, 20), (8, 30))
    ]


async def test_replay_detects_a_changed_timer_on_the_new_link() -> None:
    snapshot = wire_store.load(family=_APP)
    assert await wire_snapshot.replay(snapshot, [_APP], require_full=True) == {}
    event = snapshot["scenarios"][_APP]["info"]["device"][-1]
    assert event[4] == _P1["notify-20-32-3"]
    event[4] = _P1["notify-16-0-1"]
    failures = await wire_snapshot.replay(snapshot, [_APP], require_full=True)
    assert "published at 4" in failures[_APP]
