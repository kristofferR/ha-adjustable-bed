"""Two-way INTEX pump traces at both capture instants."""

from collections import defaultdict

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds.intex import Mattress
from tests.intex_vectors import KEYS, SEQUENCES

_WRITE = "0000fee2-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fee4-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize(
    "sid,screen", (("intex", "Simple"), ("intex:bed", "Bed"), ("intex:medium", "Medium"))
)
def test_all_keys_leases_pressure_and_clock(sid, screen, instant):
    snapshot = wire_store.load(family="intex")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    assert info["receiver"] == "model" and not info.get("gaps")
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes = defaultdict(list)
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == _NOTIFY
            continue
        assert op.characteristic == _WRITE and op.kind == (screen == "Bed")
        writes[op.command].append((op.at_ms - rows[op.command].get("at_ms", 0), op.payload.hex()))

    keys = {(key, held): frame for model, key, held, frame in KEYS if model == screen}
    for (key, held), frame in keys.items():
        command = f"hold_{key}" if held else "stop_all" if key == "stop" else f"button:intex_{key}"
        assert writes[command][0][1] == frame
    held = keys["inflate", True]
    assert writes["lease:expire"] == [(10, held), (1010, held)]
    assert writes["lease:stop"][:2] == writes["lease:expire"]
    assert writes["lease:stop"][-1] == (1485 if screen == "Bed" else 1385, keys["stop", False])
    states = defaultdict(set)
    for _, _, kind, key, value in trace.published:
        if kind == "state":
            states[key].add(value)
    assert {"idle", "inflate (held)", "deflate"} <= states["intex_activity"]
    if screen == "Bed":
        assert writes["stop_all"] == [(t + 10, frame) for t, frame in SEQUENCES[0][-1]]
        assert {"normal", "left", "right"} <= states["intex_pressure_side"]
        assert {6, 7} <= states["intex_right_pressure"]
        assert writes["switch"][1] == (110, keys["stop", False])
        # A switch sends the new target after 3 s. A step first takes 50 ms.
        delayed = (
            ("switch", 3010, "888806f20ca250f6"),
            ("edit:right:down", 3060, "888806f20ca24601"),
            ("edit:right:up", 3060, "888806f20ca250f6"),
            ("switch:left", 3010, "888806f20ca164e3"),
            ("edit:left:down", 3060, "888806f20ca15aed"),
            ("edit:left:up", 3060, "888806f20ca164e3"),
        )
        assert [
            (op.at_ms, op.payload.hex()) for op in trace.operations if op.command == "background"
        ] == [(rows[name]["at_ms"] + delay, frame) for name, delay, frame in delayed]
    else:
        assert [frame for _, frame in writes["stop_all"]] == [keys["stop", False]] * 2
    if screen == "Medium":
        clock = ("888809f588040302012637", "888809f588190216072609")[instant]
        assert writes["sync_clock"] == [(10, clock)]
        assert writes["background"] == [(510, clock)]
        assert {34, 0, 100} <= states["intex_pressure"]
        assert states["intex_target_pressure"] == {0, 100}
        assert writes["hold_stop"] == [(10, keys["stop", True]), (510, keys["stop", True])]


def test_model_rejects_corruption_and_cross_profile_commands():
    pump = Mattress(241)
    frames = []

    def notify(uuid, data):
        frames.append(data.hex())

    pump.respond("subscribe", _NOTIFY, b"", 0, notify)
    for packet in ("888806f1010100f3", "888806f2010100f3"):
        with pytest.raises(ValueError, match="Invalid INTEX envelope"):
            pump.respond("write", _WRITE, bytes.fromhex(packet), 0, notify)
    assert len(frames) == 1
