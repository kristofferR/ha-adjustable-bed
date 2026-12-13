"""DAUPHIN's two routes: report vectors, stateful replies and file-only replay."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_beds, wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.dauphin import RX, TX, Dauphin

# Literals from the frozen report's command tables and vectors, not the integration.
P1 = {
    "m1up": "05020000000100", "m2down": "05020000000800", "m3up": "05020000001000",
    "flat": "05020800000000", "m1m5": "05020001000000", "stop": "05020000000000",
    "timeUp": "05020000020000", "waveUp": "05021000000000", "strengHeadUp": "05020000080000",
    "strengFootUp": "05020000040000", "lightTurnOnOff": "05020002000000",
}
P2 = {
    "m1up": "aa000001010401000000", "m3down": "aa000001010420000000", "stop": "aa000001010400000000",
    "zero": "aa000001030101", "save_m2m6": "aa000001050126", "save_tv": "aa000001050123",
}
CLOCKS = {
    "p1": ("07047e0b010113172a", "070483000506173b3a"),
    "p2": ("aa00000301081a0c010213172a01", "aa00000301081f010507173b3afb"),
}
# E09 driver's wire order, including the switch value. The report table
# instead lists the UI argument order (see the two call sites in the model).
ALARMS = {
    "p1": ("0705ff08062d00010101", "07050000000000000000"),
    "p2": ("aa000003020801ff0801062d0001", "aa00000302080100000000000000"),
}
MFP_1 = "2a000005810901ffff00002225124b"


class Bed:
    """A connected receiver past its startup, collecting replies."""

    def __init__(self, route: str, product: str = "confort") -> None:
        self.model = Dauphin(route, product)
        self.replies: list[bytes] = []
        self.now = 0
        self.model.respond("subscribe", RX, b"", 0, self.notify)
        if route == "p2":
            self.send(MFP_1)
            self.send(MFP_1[:13] + "2" + MFP_1[14:])
        self.now = 300
        self.send(CLOCKS[route][0])

    def notify(self, uuid: str, frame: bytes) -> None:
        assert uuid == RX
        self.replies.append(frame)

    def send(self, frame: str, after_ms: int = 0) -> bytes | None:
        self.now += after_ms
        count = len(self.replies)
        self.model.respond("write", TX, bytes.fromhex(frame), self.now, self.notify)
        return self.replies[-1] if len(self.replies) > count else None


def _p2_massage(reply: bytes) -> dict[str, int]:
    """The report's P2 massage parser rules."""
    def level(n: int) -> int:
        return n // 3 + 1 if n else 0

    def timer(raw: bytes) -> int:
        count = int.from_bytes(raw, "little")
        return (count - 1) // 600 + 1 if count > 1 else 0

    return {"head": level(reply[7] & 15), "foot": level(reply[10] & 15),
            "mode": max(reply[7] >> 4, reply[10] >> 4), "timer": max(timer(reply[8:10]), timer(reply[11:13]))}


def _p1_massage(reply: bytes) -> dict[str, int]:
    """The report's P1 a5 0b massage parser rules."""
    def level(n: int) -> int:
        return n % 3 + n // 3 + int(n > 1)

    count = int.from_bytes(reply[4:6], "little")
    return {"head": level(reply[7] & 15), "foot": level(reply[8]), "mode": reply[6] if count else 0,
            "timer": count // 600 + 1 if count else 0}


def test_initial_replies_are_the_report_rx_vectors() -> None:
    p1 = Bed("p1")
    assert p1.send("00c0") == bytes.fromhex("a50c0000ff05072d000101")
    status = p1.send("00b0")
    assert status is not None and len(status) == 19 and status[14:17] == bytes.fromhex("8a9b06")
    p2 = Bed("p2")
    assert p2.replies[0] == bytes.fromhex("2a000005810e01000000000001")  # page advance
    assert p2.send("2a000003810101") == bytes.fromhex("2a000003810101ff0501072d01")
    assert p2.send("2a0000048100") == bytes.fromhex("2a00000481060000281020ff")
    assert p2.send("2a0000078100") == bytes.fromhex("2a0000078109330055000077")


@pytest.mark.parametrize("route", ["p1", "p2"])
def test_report_clock_and_alarm_vectors_drive_the_alarm_reply(route: str) -> None:
    bed = Bed(route)
    bed.send(CLOCKS[route][1])
    query = "00c0" if route == "p1" else "2a000003810101"
    setup, close = ALARMS[route]
    bed.send(setup)
    reply = bed.send(query)
    assert reply is not None
    if route == "p1":
        assert reply == bytes.fromhex("a50c0000ff08062d000101")
    else:
        assert reply[7:12] == bytes.fromhex("ff0801062d")
    bed.send(close)
    reply = bed.send(query)
    assert reply is not None and reply[9] == 0  # open flag on both routes


def test_massage_replies_follow_previous_writes() -> None:
    p2 = Bed("p2")
    for code in ("51", "55", "44", "4a"):  # head 2, foot 2, mode 3, timer 2
        p2.send("aa0000020101" + code, 200)
    reply = p2.send("2a000002810103")
    assert reply is not None
    assert _p2_massage(reply) == {"head": 2, "foot": 2, "mode": 3, "timer": 2}
    p2.send("aa000002010153")  # head 4 and foot 0 share one byte
    reply = p2.send("2a000002810103")
    assert reply is not None and _p2_massage(reply)["head"] == 2
    p1 = Bed("p1")
    for key in ("timeUp", "timeUp", "waveUp", "strengHeadUp", "strengFootUp", "strengFootUp"):
        p1.send(P1[key])
    reply = p1.send("00b0")
    assert reply is not None
    assert _p1_massage(reply) == {"head": 1, "foot": 2, "mode": 1, "timer": 2}


def test_light_toggle_reuses_the_reported_state() -> None:
    bed = Bed("p2")
    assert bed.send("2a0000048100") == bytes.fromhex("2a00000481060000281020ff")
    bed.send("aa00000401060001281020ff")
    assert bed.send("2a0000048100") == bytes.fromhex("2a00000481060001281020ff")
    with pytest.raises(ValueError, match="reuse"):
        bed.send("aa000004010602003c5080c4")


@pytest.mark.parametrize(
    ("route", "frames", "match"),
    [
        ("p1", ["05020000004000"], "not offered"),  # lumbar on CONFORT
        ("p2", ["aa000001010440000000"], "not offered"),
        ("p1", [P1["m1up"], P1["m1up"]], "faster than 200"),
        ("p1", ["0705062dff0800010101"], "invalid alarm"),  # UI order
        ("p2", ["aa000003020801062d01ff080001"], "invalid alarm"),
        ("p1", ["0705ff08062d0001010a"], "invalid alarm"),  # soft is a flag
        ("p2", ["aa000003020801ff0801062d000a"], "invalid alarm"),
        ("p2", ["aa000002010158"], "massage step"),
        ("p2", ["aa000001050129"], "save callback"),  # flat has none
        ("p2", ["aa00000301081a0c010313172a01"], "inconsistent clock"),  # wrong weekday
    ],
)
def test_altered_commands_are_rejected(route: str, frames: list[str], match: str) -> None:
    bed = Bed(route)
    with pytest.raises(ValueError, match=match):
        for frame in frames:
            bed.send(frame)


def test_startup_order_is_enforced() -> None:
    bed = Dauphin("p2", "confort")
    with pytest.raises(ValueError, match="after the RX subscription"):
        bed.respond("write", TX, bytes.fromhex(MFP_1), 0, Mock())
    bed.respond("subscribe", RX, b"", 0, Mock())
    with pytest.raises(ValueError, match="MFP page 1"):
        bed.respond("write", TX, bytes.fromhex(P2["stop"]), 0, Mock())
    bed.respond("write", TX, bytes.fromhex(MFP_1), 0, Mock())
    with pytest.raises(ValueError, match="300 ms"):
        bed.respond("write", TX, bytes.fromhex(CLOCKS["p2"][0]), 299, Mock())


def test_report_motion_and_preset_frames_decode() -> None:
    for route, table in (("p1", P1), ("p2", P2)):
        bed = Bed(route)
        for name, frame in table.items():
            bed.send(frame, 200)
            assert bed.model.log[-1][1] == name


def test_product_selection_uses_entry_data_even_if_the_scenario_is_renamed() -> None:
    recipe = wire_beds.create("dauphin", "p1", "renamed", {}, {"product_type": "fjora"})
    assert recipe is not None and "probe:alarm_massage" not in recipe.extra
    recipe.bed.respond("subscribe", RX, b"", 0, Mock())
    with pytest.raises(ValueError, match="not offered"):
        recipe.bed.respond("write", TX, bytes.fromhex(P1["m3up"]), 300, Mock())
    assert wire_beds.create("dauphin", "p1", "dauphin", {}, {"product_type": "unknown"}) is None


@pytest.mark.parametrize(("sid", "route", "query"), [
    ("dauphin", "p1", "00c0"), ("dauphin:p2", "p2", "2a000003810101"),
])
def test_alarm_wire_order_and_delayed_readback(sid: str, route: str, query: str) -> None:
    data = wire_store.load(family="dauphin")
    setup, close = ALARMS[route]
    for instant in (0, 1):
        trace = wire_contract.timeline(data["scenarios"][sid], data["chars"], instant)
        for action, expected in (
            ("massage", setup), ("memory_1", setup.replace("ff08", "ff05")),
            ("memory_2", setup.replace("ff08", "ff06")), ("off", close),
        ):
            write, readback = [op for op in trace.operations if op.command == f"probe:alarm_{action}"]
            assert write.payload.hex() == expected
            assert readback.payload.hex() == query and readback.at_ms - write.at_ms == 300
        times = [value for _, _, _, key, value in trace.published if key == "dauphin_alarm_time"]
        assert times[-4:] == ["06:45", "06:45", "06:45", None]


def test_snapshot_uses_report_write_type_and_release() -> None:
    scenarios = wire_store.load(family="dauphin")["scenarios"]
    for sid, route in (("dauphin", "p1"), ("dauphin:p2", "p2")):
        commands = scenarios[sid]["commands"]
        writes = [w for row in commands.values() for w in row.get("writes", []) if w[1] == "6e400002"]
        assert writes and all(w[2] is False for w in writes)
        stop = P1["stop"] if route == "p1" else P2["stop"]
        for end in ("expire", "stop"):
            lease = commands[f"lease:{end}"]["writes"]
            assert lease[0][3] == (P1["m1up"] if route == "p1" else P2["m1up"]) and lease[0][5] == 200
            if end == "expire":
                assert lease[0][4] == 10 and lease[1][0] == 2000
            assert lease[-1][3:] == [stop, 2, 100]
        recall = commands["preset_zero_g"]["writes"]
        if route == "p2":
            assert recall == [[0, "6e400002", False, P2["zero"], 1, 0]]
        else:
            assert recall[-1][3:] == [stop, 2, 100]


def test_file_only_replay_detects_a_changed_reply(monkeypatch) -> None:
    snapshot = wire_store.load(family="dauphin")
    forbidden = Mock(side_effect=AssertionError("used capture code"))
    monkeypatch.setattr(wire, "plan_commands", forbidden)
    monkeypatch.setattr(wire, "capture_client", forbidden)
    sid = "dauphin:p2"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, require_full=True)) == {}
        device = snapshot["scenarios"][sid]["info"]["device"]
        light = next(row for row in device if row[4] == "2a00000481060001281020ff")
        light[4] = "2a00000481060000281020ff"
        failure = runner.run(wire.replay(snapshot, [sid], require_full=True))[sid]
        assert "published" in failure
    forbidden.assert_not_called()
