"""TSI RFP P1 key vectors, explicit layout boundaries and zero-key polling."""

from collections import defaultdict
from dataclasses import replace
from struct import unpack_from
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.tsi_rfp import TsiRfp, build
from tests.tsi_rfp_vectors import TX

_APP = "tsi_rfp"
_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dc4179"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dc4179"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dc4179"
_RECONNECT = "reconnect:fault:link_loss"
_LOST = "The bed is not connected. Check that it is powered on and in range, then try again."
_GATE = "Lower the bed to Flat and end any active routine before starting this one."
_UNAVAILABLE = "This control is unavailable for the TSI RFP receiver."
_KEYS = {name: bytes.fromhex(frame)[4:] for name, *_, frame in TX}
_QUERY = _KEYS["status-follow-up-1"]
_CASES = {
    _APP: (0, True, (2, 3, 4, 5, 6, 7, 8)),
    "tsi_rfp:best_b": (2, False, (2, 3, 4, 5, 6, 7, 8)),
    "tsi_rfp:better_b": (2, True, (2, 3, 4, 5)),
    "tsi_rfp:good_plus_a": (1, False, (2, 4, 5)),
    "tsi_rfp:good": (0, True, (4,)),
}


@pytest.mark.parametrize("role", [_RX, _TX])
async def test_invalid_gatt_blocks_all_traffic(role: str) -> None:
    scenario, layout = wire_inputs.case(_APP)
    layout["properties"][role] = ["notify", "indicate"] if role == _RX else ["read"]
    assert build(Route(_APP, None, "any", layout, scenario.entry_data)) is None
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_APP)
    row = case["commands"]["connect"]
    assert (row["error"], row["detail"], row["writes"]) == (
        "BedNotConnectedError",
        "The TSI RFP receiver must offer its exact Bluetooth service, a writable characteristic and a notification channel.",
        [],
    )
    assert not case["commands"]["head_up"]["writes"]


def test_fixed_peer_fresh_sequence_and_query_only_feedback() -> None:
    scenario, layout = wire_inputs.case(_APP)
    route = Route(_APP, None, "any", layout, scenario.entry_data)
    for name, value in (("receiver", "00:00:00:00:00:00"), ("layout", "unknown"), ("channel", "c")):
        assert (
            build(replace(route, entry_data={**route.entry_data, f"tsi_rfp_{name}": value})) is None
        )
    assert build(replace(route, variant="unknown")) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, TsiRfp)
    bed, notify = recipe.bed, Mock()

    def write(frame: str, at: int = 0) -> None:
        bed.respond_gatt("write", _SERVICE, _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="subscription"):
        write("0801040000000001")
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("subscribe", "other", _RX, b"", 0, notify)
    bed.respond_gatt("subscribe", _SERVICE, _RX, b"", 0, notify)
    for bad in ("0800040000000001", "0801040100000001", "0901040000000001", "0801030000000001"):
        with pytest.raises(ValueError, match="CSN"):
            write(bad)
    with pytest.raises(ValueError, match="layout"):
        write("0801040000800000")  # Only GOOD+ can weaken the head.
    with pytest.raises(ValueError, match="frequency parameter"):
        write("090104000400000065")
    write("0801040000000001")
    with pytest.raises(ValueError, match="CSN"):
        write("0801040000000001")
    with pytest.raises(ValueError, match="cessation"):
        write("0802040000000000")
    bed.respond("before", "-", b"", 100, notify)
    write("0802040004000000", 100)
    with pytest.raises(ValueError, match="missing status"):
        bed.respond("before", "-", b"", 200, notify)
    notify.assert_not_called()
    write("0803040000000000", 200)
    with pytest.raises(ValueError, match="burst continuation"):
        write("0804040000000001", 300)
    write("0804040000000000", 300)
    write("0805040000000000", 400)
    assert notify.call_count == 3
    assert notify.call_args.args[0] == _RX
    assert unpack_from("<hhh", notify.call_args.args[1], 20) == (-2, 0, 0)
    assert not bed.intended("probe:raised_yoga", "ServiceValidationError", _GATE, declared=True)
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", _LOST, declared=True)
    bed.respond("before", "-", b"", 500, notify)
    write("0806040000000020", 507)
    write("0807040000000020", 607)
    bed.respond("disconnect", "-", b"", 655, notify)
    assert bed.intended("fault:link_loss", "BedNotConnectedError", _LOST, declared=True)
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", _LOST, declared=False)
    assert not bed.intended("fault:link_loss", "BedNotConnectedError", "changed", declared=True)
    assert not bed.intended("lumbar_down", "BedNotConnectedError", _LOST, declared=True)
    assert not bed.intended(
        "memory_program_9", "ServiceValidationError", _UNAVAILABLE, declared=False
    )
    assert not bed.intended(
        "memory_program_1", "ServiceValidationError", _UNAVAILABLE, declared=True
    )
    assert not bed.intended(
        "memory_recall_2", "ValueError", "This memory slot is unavailable", declared=True
    )


@pytest.mark.parametrize("sid", _CASES)
@pytest.mark.parametrize("instant", [0, 1])
def test_layout_buttons_bursts_and_cessation(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    info = {**case["info"], **(case["info"]["second"] if instant else {})}
    rows = dict(wire_contract.ordered(case["commands"], info.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model" and not info["time_controls"]
    assert not info.get("gaps") and not info.get("interrupted_writes")
    side, response, slots = _CASES[sid]
    best, massage = 8 in slots, 5 in slots
    writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
    csn = wraps = 0
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == _RX and op.command in ("connect", _RECONNECT)
            csn = 0  # Fresh sender in the replay harness.
        else:
            assert op.characteristic == _TX and op.kind is response
            wraps += int(csn == 255)
            csn = csn % 255 + 1
            body = op.payload[4:]
            assert body in _KEYS.values()
            assert op.payload[:4] == bytes((len(op.payload), csn, 4, side))
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload[4:]))
    assert wraps == 1
    assert writes.pop("connect") == writes.pop(_RECONNECT) == [(0, b"")]
    assert rows[_RECONNECT]["handles"] == [[258, _TX], [259, _RX]]

    def holds(key: str, count: int) -> list[tuple[int, bytes]]:
        return [(i * 100, _KEYS[key]) for i in range(count)]

    def burst(key: str, start: int = 0) -> list[tuple[int, bytes]]:
        return [(start + t, _KEYS[key]) for t in (0, 100, 200)] + [
            (start + t, _QUERY) for t in (207, 307, 407)
        ]

    for axis, alias, cover in (
        ("head", "head", "back"),
        ("foot", "feet", "legs"),
        ("lumbar", "lumbar", "lumbar"),
    ):
        for direction, action in (("up", "open"), ("down", "close")):
            key = f"{axis}-{direction}-1"
            for name in {
                f"hold_{axis}_{direction}",
                f"{alias}_{direction}",
                f"{cover}_{direction}",
                f"cover:{cover}_{action}",
            }:
                assert writes.pop(name) == holds(key, 10)
            assert writes.pop(f"stop:{cover}_{action}") == holds(key, 3)
    assert {name for name, row in rows.items() if row["status"] in ("no_writes", "same")} == {
        "head_stop",
        "feet_stop",
        "back_stop",
        "legs_stop",
        "stop_all",
        "cover:back_stop",
        "cover:legs_stop",
        "cover:lumbar_stop",
    }
    axis = "lumbar" if best else "head"
    for ending, n, end in (("expire", 20, 2000), ("stop", 14, 1375)):
        name = f"lease:{ending}"
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (n, end)
        assert writes.pop(name) == holds(f"{axis}-up-1", n)
    assert writes.pop("fault:link_loss") == holds(f"{axis}-down-1", 2)
    assert rows["fault:link_loss"]["elapsed_ms"] == 200
    assert writes.pop("preset_flat") == burst("flat-1")
    assert writes.pop("preset_zero_g") == burst("zero-g-1")
    assert writes.pop("stop_after_flat") == burst("flat-1") + burst("interrupt-burst-1", 414)
    rejected = {"fault:link_loss": ("BedNotConnectedError", _LOST)}
    for slot in range(1, max(slots) + 1):
        rejected[f"memory_program_{slot}"] = ("ServiceValidationError", _UNAVAILABLE)
        name = f"memory_recall_{slot}"
        if slot not in slots:
            rejected[name] = ("ValueError", "This memory slot is unavailable")
        elif best and slot in (2, 6, 7, 8):
            assert writes.pop(name) == [(0, _KEYS[f"memory-{slot}-picker-1"])]
        else:
            assert writes.pop(name) == burst(
                "memory-2-direct-1" if slot == 2 else f"memory-{slot}-1"
            )
    for name, key, live in (
        ("massage_head_up", "massage-head-1", massage),
        ("massage_foot_up", "massage-foot-1", 3 in slots),
        ("massage_head_down", "good-plus-head-weaken-1", sid == "tsi_rfp:good_plus_a"),
    ):
        if live:
            assert writes.pop(name) == burst(key)
        else:
            rejected[name] = ("ServiceValidationError", _UNAVAILABLE)
    if massage:
        for name, n in (("hold_massage_mode", 10), ("button:tsi_rfp_massage_mode", 1)):
            assert writes.pop(name) == holds("massage-mode-1", n) + [
                ((n - 1) * 100 + t, _QUERY) for t in (7, 107, 207)
            ]
    if best:
        for name, key in (
            ("button:tsi_rfp_restore_frequency", "frequency-restore-1"),
            ("number:tsi_rfp_massage_frequency=10", "frequency-1"),
            ("number:tsi_rfp_massage_frequency=100", "frequency-2"),
        ):
            assert writes.pop(name) == [(1993, _QUERY), *burst(key, 2000)]
    assert writes.pop("button:tsi_rfp_status_refresh") == [(193 if massage else 0, _QUERY)]
    assert writes.pop("after_reconnect:refresh") == [(0, _QUERY)]
    for name in ("button:tsi_rfp_light_toggle", "after_reconnect:toggle"):
        assert writes.pop(name) == burst("light-1")
    yoga = [(1993, _QUERY), *burst("yoga-1", 7000)]
    assert writes.pop("button:tsi_rfp_yoga") == yoga
    sleep_aid = [(1993, _QUERY), *burst("sleep-aid-1", 2000)]
    assert writes.pop("button:tsi_rfp_sleep_aid") == sleep_aid
    assert writes.pop("stop_after_sleep_aid") == sleep_aid + burst("interrupt-burst-1", 2414)
    assert writes.pop("button:tsi_rfp_interrupt_routine") == burst("interrupt-burst-1")
    if sid == "tsi_rfp:best_b":  # BEST gates on head and foot only.
        assert writes.pop("probe:raised_yoga") == yoga
    else:
        assert writes.pop("probe:raised_yoga") == [(1993, _QUERY)]
        rejected["probe:raised_yoga"] = ("ServiceValidationError", _GATE)
    assert not writes
    assert {
        name: (row["error"], row["detail"]) for name, row in rows.items() if row.get("intended")
    } == rejected
    assert {name for name, row in rows.items() if row["status"] == "error"} == rejected.keys()


@pytest.mark.parametrize("sid", _CASES)
@pytest.mark.parametrize("instant", [0, 1])
def test_each_poll_reports_current_light_frequency_and_signed_counters(
    sid: str, instant: int
) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][sid]
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    slots = _CASES[sid][2]
    best, massage = 8 in slots, 5 in slots
    expected = []
    polls = [i for i, op in enumerate(trace.operations, 1) if op.payload[4:] == _QUERY]
    assert [e[1] for e in trace.device if e[2] == "notify"] == polls
    light, frequency, link = False, 35, 0
    for i, (at, trigger, kind, uuid, payload, subscription) in enumerate(trace.device, 1):
        if kind == "disconnect":
            assert at == case["commands"]["fault:link_loss"]["at_ms"] + 155
            link += 1
            if best:
                expected.append([at, i, "state", "tsi_rfp_massage_frequency", None])
            if massage:
                expected.append([at, i, "state", "tsi_rfp_music_massage", None])
            continue
        op = trace.operations[trigger - 1]
        assert at == op.at_ms + 7 and uuid == _RX and subscription == link
        assert kind == "notify" and op.payload[4:] == _QUERY
        if op.command == "button:tsi_rfp_light_toggle":
            light = True
        if op.command == "after_reconnect:toggle":
            light = False
        if op.command.startswith("number:") and trace.operations[trigger - 2].payload[0] == 9:
            frequency = int(op.command.split("=")[1])
        report = bytes.fromhex(payload)
        assert len(report) == 32 and report[0] == 32 and report[4:8] == _QUERY
        assert report[12] == int(light)
        assert report[13] == (frequency if sid == "tsi_rfp:best_b" else 3)
        assert report[-3] == (frequency if sid == _APP else 35)
        raised = link and not op.command.startswith("stop_after_")
        counters = ((0, 0, -64) if best else (-64, 0, 0)) if raised else (0, 0, 0)
        assert unpack_from("<hhh", report, 20) == counters
        if massage:
            expected.append([at, i, "state", "tsi_rfp_music_massage", False])
        if best:
            expected.append([at, i, "state", "tsi_rfp_massage_frequency", frequency])
        expected.append([at, i, "diagnostic", "app_reported_light_bit", light])
        expected.append([at, i, "diagnostic", "raw_counter_magnitudes", list(map(abs, counters))])
    assert link == 1
    assert trace.published == expected


async def test_stale_valid_report_cannot_hide_lost_counter_feedback() -> None:
    snapshot = wire_store.load(family=_APP)
    assert await wire_snapshot.replay(snapshot, [_APP], require_full=True) == {}
    events = snapshot["scenarios"][_APP]["info"]["device"]
    loss = next(i for i, row in enumerate(events) if row[2] == "disconnect")
    stale, fresh = events[loss - 1], events[loss + 1]
    assert stale[4] != fresh[4] and stale[4][:40] == fresh[4][:40]
    fresh[4] = stale[4]
    failures = await wire_snapshot.replay(snapshot, [_APP], require_full=True)
    assert "published" in failures[_APP]
