"""Both clock runs of V1 and V2, including an active Flow during restore."""

from collections import defaultdict

import pytest

from custom_components.adjustable_bed.codec import adaptiq as wire
from scripts import wire_contract, wire_store
from scripts.wire_beds.adaptiq import Mattress


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", ("adaptiq", "adaptiq:restore", "adaptiq:v2", "adaptiq:v2:restore-active"))
def test_adaptiq_two_way(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="adaptiq")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    ops, device, published = wire_contract.timeline(case, snapshot["chars"], instant)
    writes = defaultdict(list)
    subscribed = set()
    assert ops[0].kind == "pair"
    for op in ops[1:]:
        if op.kind == "notify":
            subscribed.add(op.characteristic)
        elif op.kind == "read":
            assert op.characteristic in subscribed | {wire.SERIAL, wire.FIRMWARE}
        else:
            assert op.kind is True
            writes[op.command].append((op.at_ms, op.characteristic, op.payload.hex()))
    restore_active = sid == "adaptiq:v2:restore-active"
    assert len(subscribed) == (20 if restore_active else 22)
    assert len([r for r in device if r[2] == "value"]) == (22 if restore_active else 24)
    start = list(wire.SLOTS.values()) if ":restore" in sid else []
    if sid == "adaptiq:restore":
        start.extend(wire.TARGET)
    assert [r[1] for r in writes["connect"]] == start
    assert bool(writes["switch:adaptiq_detection=on"]) == bool(start)
    assert writes["profile:enable"][0][1:] == (wire.DETECTION, "01")
    for name, frame, count in (
        ("button:adaptiq_firm", "0000803f", 4 if restore_active else 5),
        ("lease:expire", "00000000", 2),
        ("lease:stop", "00000000", 3),
    ):
        first = writes[name][0][0]
        assert writes[name] == [
            (first + i * 100, uuid, frame) for i, uuid in enumerate(wire.TARGET[:count])
        ]
    assert [w[1:] for w in writes["profile:preview"]] == [w[1:] for w in writes["profile:import"]]
    assert writes["repeat:active"][0][1:] == (wire.PLAY, "00")
    assignment = writes["profile:assignments"]
    assert assignment[-2][1:] == (wire.SLOTS["side"], assignment[0][2])
    assert assignment[-1][1:] == (wire.DETECTION, "01")
    removal = writes["profile:remove"]
    assert removal[0][1:] == (wire.DETECTION, "00")
    assert removal[1][1:] == (wire.SLOTS["side"], "00" * 20)
    updates = [(row[3], row[4]) for row in published]
    for key, value in (
        ("relaxation", "gentle_sway"),
        ("remaining", 7),
        ("current_4" if restore_active else "current_5", 1.0),
        ("adjusting", True),
        ("firmware", "1.1.0"),
        ("detection", True),
        ("side_firmness", "0.6, 0.4, 0.8, 0.4, 0.5"),
    ):
        assert (f"adaptiq_{key}", value) in updates
    for mask, bits in ((wire.ERRORS, (0, 2, 5)), (wire.WARNINGS, (1, 8, 10))):
        for i, flag in enumerate(wire.FLAGS[mask]):
            assert (f"adaptiq_{flag}", i in bits) in updates
    assert "SIM-1" not in str(published)
    if ":v2" in sid:
        assert not any(name.startswith("number:adaptiq_zone_5") for name in case["commands"])
        absolute = writes["profile:absolute-edit"]
        sweep_count = 4 if restore_active else 5
        assert absolute[sweep_count + 2][1:] == (wire.TARGET[2], "cdcc4c3f")
        assert absolute[-1][1:] == (wire.TARGET[3], "9a99193f")
    if restore_active:
        assert ("adaptiq_relaxation", "relax") in updates
        mode_events = [(row[2], row[4]) for row in device if row[3] == wire.MODE]
        assert mode_events[:2] == [("value", "00"), ("notify", "03")]
        assert not any(op.characteristic in (wire.CURRENT[4], wire.TARGET[4]) for op in ops)


def test_receiver_rejects_wrong_characteristic_and_width():
    receiver = Mattress(fresh=True)
    for uuid, data in (
        (wire.MODE, b"\x01"),
        (wire.DETECTION, b"\x02"),
        (wire.SLOTS["side"], bytes(4)),
        (wire.INTENSITY, bytes.fromhex("cdcc4c3e")),
    ):
        with pytest.raises(ValueError, match="Unexpected Adaptiq"):
            receiver.respond("write", uuid, data, 0, lambda *_: None)
