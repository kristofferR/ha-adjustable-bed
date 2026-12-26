"""Cool Base V01 command table, icon reports and loss of a live stream."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.coolbase import CoolBase, build

_BT = "-0000-1000-8000-00805f9b34fb"
_TX, _RX = "0000ffe9" + _BT, "0000ffe4" + _BT
_QUERY = "e5fe160000000006"
_LIGHT = "e5fe160000020004"
_MIXED = "00000000000000000000000000400000000000020103000000000000"
_INVALID = "0000000000000000000000000080000000000004ff04000000000000"
_TAPS = {
    "preset_flat": "e5fe1600000008fe",
    "preset_zero_g": "e5fe1600100000f6",
    "preset_tv": "e5fe1600400000c6",
    "preset_anti_snore": "e5fe160080000086",
    "button:coolbase_star": "e5fe160000010005",
    "button:coolbase_head_massage": "e5fe1600080000fe",
    "button:coolbase_foot_massage": "e5fe160004000002",
    "button:coolbase_massage_mode": "e5fe160000000402",
    "button:coolbase_left_fan": "e5fe1600004000c6",
    "button:coolbase_right_fan": "e5fe1600000040c6",
    "button:coolbase_fan_sync": "e5fe160000040002",
    "lights_toggle": _LIGHT,
}


def test_only_live_writer_and_normal_screen_frames_are_accepted() -> None:
    _, layout = wire_inputs.case("coolbase:no_status")
    route = Route("coolbase", None, "arbitrary", layout, {})
    assert build(route) is not None
    layout["properties"][_TX] = ["read"]
    assert build(route) is None
    bed, notify = CoolBase(), Mock()
    data = bytes.fromhex("e5fe160100000005")
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("write", "0000ffe0" + _BT, _TX, data, 0, notify)
    for bad in ("e5fe160100000004", "e5fe160500000001", "e25a424c35"):
        with pytest.raises(ValueError, match="unknown"):
            bed.respond("write", _TX, bytes.fromhex(bad), 0, notify)
    # No subscription gate on motor commands. A later gesture cannot mask a lost query.
    bed.respond("write", _TX, data, 0, notify)
    with pytest.raises(ValueError, match="without"):
        bed.respond("before", "-", b"", 100, notify)
    bed.respond("write", _TX, bytes.fromhex(_QUERY), 101, notify)
    notify.assert_not_called()
    bed.respond("subscribe", _RX, b"", 102, notify)
    bed.respond("write", _TX, bytes.fromhex(_QUERY), 103, notify)
    notify.assert_called_once_with(_RX, bytes.fromhex(_MIXED))
    detail = "Contract Test Bed does not support memory preset 1."
    assert bed.intended("memory_recall_1", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("memory_recall_1", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("memory_program_1", "ServiceValidationError", detail, declared=False)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "response"),
    [
        ("coolbase", False),
        ("coolbase:props_write", True),
        ("coolbase:props_wwr", False),
        ("coolbase:no_status", True),
    ],
)
def test_motion_taps_and_queries(sid: str, response: bool, instant: int) -> None:
    snapshot = wire_store.load(family="coolbase")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    run = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model" and not info["time_controls"]
    assert not info.get("gaps") and not overlay.get(
        "interrupted_writes", info.get("interrupted_writes")
    )
    silent = sid == "coolbase:no_status"
    initially_off = sid == "coolbase:props_write"
    expected = {"memory_recall_1", "memory_program_1", "preset_lounge"}
    if silent:
        expected.update(("lights_on", "lights_off"))
    if sid == "coolbase":
        expected.add("fault:link_loss")
    assert {key for key, row in rows.items() if row.get("intended")} == expected
    for key in ("memory_recall_1", "memory_program_1", "preset_lounge"):
        assert rows[key]["writes"] == []
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    subscriptions = []
    queries = []
    for i, op in enumerate(run.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _RX
            subscriptions.append(op.command)
            continue
        assert op.characteristic == _TX and op.kind is response
        if silent:
            assert overlay.get("gatt_services", info["gatt_services"])[str(i)] == "0000ffe5" + _BT
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        if op.payload.hex() == _QUERY:
            queries.append(i)
    assert subscriptions == (
        ["connect", "reconnect:fault:link_loss"] if sid == "coolbase" else ["connect"]
    )
    for key, frame in {
        "head_up": "e5fe160100000005",
        "head_down": "e5fe160200000004",
        "legs_up": "e5fe160400000002",
        "legs_down": "e5fe1608000000fe",
    }.items():
        assert writes[key] == [(107 * i, frame) for i in range(10)] + [(970, _QUERY)]
    follow_up = [(207 * i, _QUERY) for i in (1, 2, 3)]
    for key, frame in _TAPS.items():
        assert writes[key] == [(0, frame), *follow_up]
    assert writes["async_refresh_diagnostics"] == [(0, _QUERY)]
    assert writes["stop:after_recall"] == [
        (0, _TAPS["preset_flat"]),
        *follow_up,
        (628, "e5fe160100000005"),
        (728, "e5fe160100000005"),
        (735, _QUERY),
    ]
    for end, count, deadline in (("expire", 19, 2000), ("stop", 13, 1375)):
        name = f"lease:{end}"
        row = rows[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, deadline)
        tail = [(deadline, _QUERY)]
        if end == "stop":
            tail.append((deadline + 7, _QUERY))
        assert writes[name] == [(107 * i, "e5fe160200000004") for i in range(count)] + tail

    if silent:
        assert not run.device and not run.published
        assert writes["lights_on"] == writes["lights_off"] == [(0, _QUERY)]
        return
    if initially_off:
        assert rows["lights_on"]["status"] == "no_writes" and not writes["lights_on"]
    assert (
        writes["light:on_after_off" if initially_off else "lights_on"]
        == writes["lights_off"]
        == [(0, _LIGHT), *follow_up]
    )
    assert run.device[0][4] == ("00" * 28 if initially_off else _MIXED)
    if sid == "coolbase:props_wwr":
        assert run.device[1][4] == _INVALID
    assert [event[1] for event in run.device if event[2] == "notify"] == queries
    reports = _check_publications(run)
    if not initially_off:
        assert reports["fan_left_cycle"] == (2, 3, 3, False)
        assert reports["fan_right_cycle"] == (2, 0, 3, False)
        assert reports["fan_sync_cycle"] == (2, 2, 3, False)
    if sid == "coolbase":
        loss = rows["fault:link_loss"]
        assert loss["elapsed_ms"] == 214
        assert writes["fault:link_loss"] == [(0, "e5fe160100000005"), (107, "e5fe160100000005")]
        assert [
            loss["at_ms"] + 155,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in run.device
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [260, _RX]]
        assert writes["after_reconnect:light"] == [
            (0, _QUERY),
            (7, _LIGHT),
            (214, _QUERY),
            (421, _QUERY),
            (628, _QUERY),
        ]
        assert reports["after_reconnect:light"] == (3, 3, 0, True)


def _check_publications(run: wire_contract.Timeline) -> dict[str, tuple[int, int, int, bool]]:
    """Each reply publishes only the four icon fields. The invalid sample retains all four."""
    reports = {}
    published = []
    for index, (at, trigger, kind, uuid, data, sub) in enumerate(run.device, 1):
        if kind == "disconnect":
            continue
        op = run.operations[trigger - 1]
        assert (at, uuid, sub) == (
            op.at_ms + 7,
            _RX,
            sum(step.kind == "notify" for step in run.operations[:trigger]) - 1,
        )
        raw = bytes.fromhex(data if data != _INVALID else _MIXED)
        assert len(raw) == 28
        left, right, mode, on = raw[20], raw[21], raw[19], raw[13] == 64
        reports[op.command] = (left, right, mode, on)
        published.extend(
            [
                [at, index, "state", "coolbase_left_fan_level", left],
                [at, index, "state", "coolbase_right_fan_level", right],
                [at, index, "state", "coolbase_massage_mode", mode],
                [at, index, "state", "under_bed_lights_on", on],
            ]
        )
    assert wire_contract.same_json(run.published, published)
    return reports


def test_replay_detects_stale_light_feedback_before_the_on_request() -> None:
    snapshot = wire_store.load(family="coolbase")
    case = snapshot["scenarios"]["coolbase"]
    run = wire_contract.timeline(case, snapshot["chars"], 0)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, ["coolbase"], require_full=True)) == {}
        # Change only the last report after Toggle. A stale on flag suppresses the next tap.
        event = next(
            row
            for row in reversed(case["info"]["device"])
            if row[0] == case["commands"]["lights_on"]["at_ms"]
        )
        assert run.operations[event[1] - 1].command == "lights_toggle"
        event[4] = _MIXED
        failure = runner.run(wire_snapshot.replay(snapshot, ["coolbase"], require_full=True))
        assert "plan_end_ms" in failure["coolbase"] or "lights_on" in failure["coolbase"]
