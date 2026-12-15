"""Nectar Adjustable's original unacknowledged, write-only keys."""

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_7byte import Nectar, build
from tests.okin_5a_vectors import FROZEN_FRAMES

SID = "okin_7byte"
SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
HEAD = "5a0103103000a5"
LUMBAR = "5a0103103004a5"
STOP = "5a010310300fa5"


def test_nectar_requires_its_own_service_and_unacknowledged_writer() -> None:
    layout = {"services": {SERVICE: [WRITE]}, "properties": {"*": ["write"]}}
    route = Route(SID, "auto", "unrelated", layout, {})
    assert build(route) is None
    layout["properties"][WRITE] = ["write-without-response"]
    assert build(route) is not None
    assert build(Route("okin_cst", None, SID, layout, {})) is None
    layout["properties"] = {"*": ["write-without-response"], WRITE: []}
    assert build(route) is None
    layout["properties"].clear()
    assert build(route) is not None
    layout["services"] = {"other": [WRITE]}
    assert build(route) is None


def test_only_delivered_legacy_lumbar_pulses_explain_link_loss() -> None:
    bed = Nectar()
    notify = Mock()
    for frame in ("5a0103103006a5", "5a0103103017a5", "5a0103103052a5"):
        with pytest.raises(ValueError, match="unknown Nectar key"):
            bed.respond("write", WRITE, bytes.fromhex(frame), 0, notify)
    loss = ("fault:link_loss", "ConnectionError", "Not connected to bed")
    bed.respond("write", WRITE, bytes.fromhex(LUMBAR), 7, notify)
    with pytest.raises(ValueError, match="before STOP"):
        bed.respond("write", WRITE, bytes.fromhex("5a0103103073a5"), 14, notify)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 14, notify)
    assert bed.intended(*loss, declared=True) is None
    bed.respond("write", WRITE, bytes.fromhex(LUMBAR), 114, notify)
    bed.respond("disconnect", "-", b"", 155, notify)
    assert bed.intended(*loss, declared=True)
    assert bed.intended("lumbar_up", *loss[1:], declared=True) is None
    assert bed.intended(*loss, declared=False) is None
    bed.respond("write", WRITE, bytes.fromhex(HEAD), 220, notify)
    bed.respond("disconnect", "-", b"", 230, notify)
    assert bed.intended(*loss, declared=True) is None
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_nectar_pulses_recall_and_recovery(instant: int) -> None:
    snapshot = wire_store.load(family=SID)
    case = snapshot["scenarios"][SID]
    wire_store.require_full(case)
    info = case["info"]
    delta = info["second"] if instant else {}
    commands = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == [] and not trace.published
    assert info["setup"]["gatt"] == {
        "services": [[SERVICE, [WRITE]]],
        "properties": {WRITE: ["write-without-response"]},
    }
    writes = defaultdict(list)
    for op in trace.operations:
        assert op.characteristic == WRITE and op.kind is False
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert {op.payload.hex() for op in trace.operations} == FROZEN_FRAMES[SID]
    for name, frame in (
        ("head_up", HEAD),
        ("head_down", "5a0103103001a5"),
        ("legs_up", "5a0103103002a5"),
        ("legs_down", "5a0103103003a5"),
        ("lumbar_up", LUMBAR),
        ("lumbar_down", "5a0103103007a5"),
        ("after_reconnect:lumbar_up", LUMBAR),
    ):
        assert writes[name] == [*((i * 107, frame) for i in range(10)), (970, STOP)]
    for name, frame in (
        ("preset_flat", "5a0103103010a5"),
        ("preset_zero_g", "5a0103103013a5"),
        ("preset_anti_snore", "5a0103103016a5"),
        ("preset_tv", "5a0103103011a5"),
        ("preset_lounge", "5a0103103011a5"),
        ("memory_recall_1", "5a010310301aa5"),
        ("memory_recall_2", "5a010310301ba5"),
    ):
        assert writes[name] == [*((i * 307, frame) for i in range(100)), (30_400, STOP)]
    for name in (
        "probe:massage_on",
        "massage_toggle",
        "massage_head_toggle",
        "massage_foot_toggle",
    ):
        assert writes[name] == [(0, "5a0103103058a5")]
    assert writes["massage_mode_step"] == [(0, "5a0103103059a5")]
    assert writes["massage_off"] == [(0, "5a010310305aa5")]
    assert writes["lights_on"] == [(0, "5a0103103073a5")]
    assert writes["lights_off"] == [(0, "5a0103103074a5")]
    assert writes["lights_toggle"] == [(0, "5a0103103071a5")]

    for end, deadline, count in (("expire", 450, 5), ("stop", 250, 3)):
        row = commands[f"lease:{end}"]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        assert writes[f"lease:{end}"] == [
            *((i * 107, HEAD) for i in range(count)),
            (deadline, STOP),
            *([(257, STOP)] if end == "stop" else []),
        ]
    fault = commands["fault:link_loss"]
    assert (fault["error"], fault["detail"]) == ("ConnectionError", "Not connected to bed")
    assert fault["intended"] and fault["elapsed_ms"] == 214
    assert writes["fault:link_loss"] == [(0, LUMBAR), (107, LUMBAR)]
    assert not delta.get("interrupted_writes", info.get("interrupted_writes"))
    assert trace.device == [
        [fault["at_ms"] + 155, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    reconnect = commands["reconnect:fault:link_loss"]
    assert reconnect["handles"] == [[258, WRITE]] and reconnect["status"] == "no_writes"


def test_replay_detects_a_reversed_lumbar_move_after_reconnect() -> None:
    snapshot = wire_store.load(family=SID)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        row = snapshot["scenarios"][SID]["commands"]["after_reconnect:lumbar_up"]
        row["writes"][0][3] = "5a0103103007a5"
        failure = runner.run(wire_snapshot.replay(snapshot, require_full=True))[SID]
        assert "command after_reconnect:lumbar_up write 0" in failure
