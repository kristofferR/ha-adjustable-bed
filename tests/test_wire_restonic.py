"""Independently check the Restonic 1.0.1 arm64 report's wire literals."""

from collections import Counter, defaultdict
from dataclasses import dataclass

import pytest

from scripts import wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.restonic import Restonic, build
from scripts.wire_contract import timeline


@dataclass(frozen=True)
class Wire:
    writer: str
    notifier: str
    response: bool
    down: str
    stop: str
    memory: str


# E-GATT and CMD-headDown, CMD-stop, CMD-m1 in frozen_frames.json.
_ROUTES = {
    "box15": Wire(
        "0000ffe9-0000-1000-8000-00805f9b34fb",
        "0000ffe4-0000-1000-8000-00805f9b34fb",
        True,
        "e6fe16020000000003",
        "e6fe16000000000005",
        "e6fe16000001000004",
    ),
    "box1220": Wire(
        "00001001-0000-1000-8000-00805f9b34fb",
        "00001002-0000-1000-8000-00805f9b34fb",
        False,
        "a55add00002002",
        "a55adf00002000",
        "a55a7b00002064",
    ),
    "box24": Wire(
        "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
        "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
        True,
        "05020000000200",
        "05020000000000",
        "05020001000000",
    ),
}


def test_receiver_rejects_wrong_layout_frame_refresh_and_release() -> None:
    wire = _ROUTES["box1220"]
    recipe = build(
        Route(
            "restonic",
            "box1220",
            "arbitrary label",
            {"services": {"00001000-0000-1000-8000-00805f9b34fb": [wire.writer, wire.notifier]}},
            {"product_type": "lombar"},
        )
    )
    assert recipe is not None and isinstance(bed := recipe.bed, Restonic)

    def notify(uuid: str, payload: bytes) -> None:
        pytest.fail(f"unexpected BOX1220 report on {uuid}: {payload.hex()}")

    def write(hex_frame: str, at_ms: int) -> None:
        bed.respond("write", wire.writer, bytes.fromhex(hex_frame), at_ms, notify)

    with pytest.raises(ValueError, match="Unexpected Restonic write"):
        write(wire.down, 0)
    bed.respond("subscribe", wire.notifier, b"", 0, notify)
    with pytest.raises(ValueError, match="unavailable on this route"):
        write("a55a7c00002063", 0)  # Correct anti frame, available on Prime only.
    with pytest.raises(ValueError, match="unavailable on this route"):
        write("a55adc00002002", 0)  # Modified checksum on head down.
    write(wire.down, 0)
    with pytest.raises(ValueError, match="200 ms refresh"):
        write(wire.down, 199)
    write(wire.down, 200)
    assert bed.active == {"headDown"}
    with pytest.raises(ValueError, match="left incomplete"):
        bed.respond("before", "-", b"", 220, notify)
    write(wire.stop, 250)
    assert not bed.active
    with pytest.raises(ValueError, match="second STOP"):
        write(wire.memory, 300)
    with pytest.raises(ValueError, match="release cadence"):
        write(wire.stop, 449)
    write(wire.stop, 450)
    bed.respond("before", "-", b"", 457, notify)

    write("05020000001000", 457)  # BOX1220 fallback for lumbar up.
    assert bed.active == {"lumbarUp"}


def test_all_routes_have_renewed_holds_exact_stop_and_memory_dispositions() -> None:
    snapshot = wire_store.load(family="restonic")
    cases = snapshot["scenarios"]
    routes = Counter()
    for case in cases.values():
        info, commands = case["info"], case["commands"]
        branch = info["setup"]["protocol_variant"]
        product = info["setup"]["entry_data"]["product_type"]
        routes[branch, product] += 1
        wire = _ROUTES[branch]
        assert info["receiver"] == "model" and not info.get("gaps")
        assert info["time_controls"] == []
        assert info["second"] == {"instant": 1, "commands": {}}
        for instant in (0, 1):
            captured = timeline(case, snapshot["chars"], instant)
            connect, *writes = captured.operations
            assert (connect.command, connect.characteristic, connect.kind) == (
                "connect",
                wire.notifier,
                "notify",
            )
            assert all(
                (op.characteristic, op.kind) == (wire.writer, wire.response) for op in writes
            )

            frames: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
            for op in writes:
                frames[op.command].append(
                    (op.at_ms - commands[op.command]["at_ms"], op.payload.hex())
                )
            assert frames["stop_all"] == [(0, wire.stop), (200, wire.stop)]
            for name, end_ms, extra_stop in (
                ("lease:expire", 2000, []),
                ("lease:stop", 1475, [1682, 1882]),
            ):
                row = commands[name]
                call = row["call"]
                assert call["move"]["action"] == "timed_move"
                assert (call["duration_ms"], call["renew_after_ms"]) == (1250, 750)
                active = [(t, wire.down) for t in range(0, end_ms, 200)]
                stops = [(t, wire.stop) for t in (end_ms, end_ms + 200, *extra_stop)]
                assert frames[name] == active + sorted(stops)
                assert (row["ended_ms"], row["before_release"]) == (end_ms, len(active))
                assert active[-1][0] > call["duration_ms"]
            programmed = commands["memory_program_1"]
            assert programmed["intended"] == "E-UI: the app exposes no memory programming command."
            assert not frames["memory_program_1"]
            for name in ("memory_recall_1", "recall_memory_1"):
                if product == "infinity":
                    mode = "tap" if name == "memory_recall_1" else "hold"
                    assert (
                        commands[name]["intended"] == f"E-UI: Infinity has no M1 control to {mode}."
                    )
                    assert not frames[name]
                else:
                    recalled = frames[name]
                    assert commands[name]["status"] == "ok" and "intended" not in commands[name]
                    assert recalled[0] == (0, wire.memory)
                    assert all(frame == wire.memory for _, frame in recalled[:-2])
                    assert recalled[-2:] == [
                        (recalled[-2][0], wire.stop),
                        (recalled[-2][0] + 200, wire.stop),
                    ]
    assert routes == {
        (branch, product): 1 for branch in _ROUTES for product in ("prime", "lombar", "infinity")
    }


def test_synthetic_reports_exercise_fragments_and_corrected_box24_parser() -> None:
    cases = wire_store.load(family="restonic")["scenarios"]
    box15 = cases["restonic:box15:infinity"]["info"]
    assert [event[4] for event in box15["device"]][-2:] == [
        "f4fe160000000000000000",
        "030600000000000021001e00",
    ]
    assert [event[:4] for event in box15["published"]] == [
        [0, index, "diagnostic", "received"] for index in range(1, 5)
    ]
    p15 = [event[4] for event in box15["published"]]
    assert p15[0] == {"2b": 1, "33": 2, "3b": 4, "43": 3}
    assert p15[1] == p15[2]  # A saved fragment publishes no new decoded fields.
    assert p15[3] == {**p15[0], "b": 1, "13": 2, "1b": 3, "23": 30}
    box24 = cases["restonic:box24:infinity"]["info"]
    assert [event[4] for event in box24["device"]][-2:] == [
        "a50b0e002100030306",
        "a50b0e002f00030306",
    ]
    p24 = [event[4] for event in box24["published"]]
    assert p24[0] == {"2b": 2, "33": 3, "3b": 17, "43": 1}
    assert p24[1] == {**p24[0], "b": 0, "13": 2, "1b": 3, "23": 2}
    assert p24[2] == {**p24[1], "b": 7}  # E-P24's corrected integer division.
    box1220 = cases["restonic:box1220:infinity"]["info"]
    assert box1220["device"] == box1220["published"] == []
