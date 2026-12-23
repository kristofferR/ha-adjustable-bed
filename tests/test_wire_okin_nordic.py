"""Legacy Mattress Firm 900 / iFlex handshake, page selection and cleanup."""

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_nordic import IFlex, build
from tests.okin_5a_vectors import FROZEN_FRAMES

SID = "okin_nordic"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
HANDSHAKE = "09050a23050000"
WAKE = "5a0b00a5"
HEAD = "5a0103103000a5"
LUMBAR = "5a0103103006a5"
STOP = "5a010310300fa5"


def test_iflex_requires_acknowledged_nordic_writes() -> None:
    layout = {"services": {SERVICE: [WRITE]}, "properties": {"*": ["write-without-response"]}}
    route = Route(SID, None, "unrelated", layout, {})
    assert build(route) is None
    layout["properties"][WRITE] = ["write"]
    assert build(route) is not None
    assert build(Route("okin_cb35", None, SID, layout, {})) is None
    layout["properties"] = {"*": ["write"], WRITE: []}
    assert build(route) is None
    layout["properties"].clear()
    assert build(route) is not None
    layout["services"] = {"other": [WRITE]}
    assert build(route) is None


def test_iflex_requires_both_setup_delays_and_a_release_before_another_key() -> None:
    bed = IFlex()
    notify = Mock()

    def write(frame: str, at: int) -> None:
        bed.respond("write", WRITE, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="order"):
        write(WAKE, 0)
    write(HANDSHAKE, 7)
    with pytest.raises(ValueError, match="delay"):
        write(WAKE, 106)
    write(WAKE, 114)
    with pytest.raises(ValueError, match="delay"):
        write(LUMBAR, 213)
    with pytest.raises(ValueError, match="unknown iFlex key"):
        write("5a0103103060a5", 221)
    write(LUMBAR, 228)
    with pytest.raises(ValueError, match="before STOP"):
        write("5a0103104060a5", 235)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 235, notify)
    loss = ("fault:link_loss", "ConnectionError", "Not connected to bed")
    assert bed.intended(*loss, declared=True) is None
    write(LUMBAR, 335)
    bed.respond("disconnect", "-", b"", 376, notify)
    assert bed.intended(*loss, declared=True)
    assert bed.intended(*loss, declared=False) is None
    assert bed.intended(*loss[:2], "failed initialization", declared=True) is None
    with pytest.raises(ValueError, match="order"):
        write(LUMBAR, 500)
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_iflex_initializes_once_per_link_and_uses_page_40_only_for_intensity(instant: int) -> None:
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
        "properties": {WRITE: ["write"]},
    }
    writes = defaultdict(list)
    for op in trace.operations:
        assert op.characteristic == WRITE and op.kind is True
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert {op.payload.hex() for op in trace.operations} == FROZEN_FRAMES[SID]
    for name, frame in (("head_up", HEAD), ("after_reconnect:lumbar_up", LUMBAR)):
        assert writes[name] == [
            (0, HANDSHAKE),
            (107, WAKE),
            *((214 + i * 107, frame) for i in range(10)),
            (1184, STOP),
        ]
    for name, frame in (
        ("head_down", "5a0103103001a5"),
        ("legs_up", "5a0103103002a5"),
        ("legs_down", "5a0103103003a5"),
        ("lumbar_up", LUMBAR),
        ("lumbar_down", "5a0103103007a5"),
    ):
        assert writes[name] == [*((i * 107, frame) for i in range(10)), (970, STOP)]
    for name, frame in (
        ("preset_flat", "5a0103103010a5"),
        ("preset_zero_g", "5a0103103013a5"),
        ("preset_anti_snore", "5a0103103016a5"),
        ("preset_incline", "5a0103103018a5"),
        ("preset_lounge", "5a0103103017a5"),
        ("preset_tv", "5a0103103017a5"),
    ):
        assert writes[name] == [*((i * 307, frame) for i in range(100)), (30_400, STOP)]
    assert writes["massage_intensity_up"] == [(0, "5a0103104060a5")]
    assert writes["massage_intensity_down"] == [(0, "5a0103104063a5")]
    assert writes["probe:massage_on"] == [(0, "5a0103103052a5")]
    assert writes["massage_mode_step"] == [(0, "5a0103103059a5")]
    assert writes["massage_toggle"] == [(0, "5a010310305aa5")]
    assert writes["massage_off"] == [(0, "5a010310306fa5")]
    assert writes["lights_toggle"] == [(0, "5a0103103071a5")]
    assert writes["lights_on"] == [(0, "5a0103103073a5")]
    assert writes["lights_off"] == [(at, "5a0103103074a5") for at in (0, 107, 214)]

    for name, deadline, count in (("lease:expire", 450, 5), ("lease:stop", 250, 3)):
        row = commands[name]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
    assert writes["lease:expire"] == [*((i * 107, HEAD) for i in range(5)), (450, STOP)]
    assert writes["lease:stop"] == [(0, HEAD), (107, HEAD), (214, HEAD), (250, STOP), (257, STOP)]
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


def test_replay_detects_wake_in_place_of_the_handshake_on_reconnect() -> None:
    snapshot = wire_store.load(family=SID)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        row = snapshot["scenarios"][SID]["commands"]["after_reconnect:lumbar_up"]
        row["writes"][0][3] = WAKE
        failure = runner.run(wire_snapshot.replay(snapshot, require_full=True))[SID]
        assert "command after_reconnect:lumbar_up write 0" in failure
