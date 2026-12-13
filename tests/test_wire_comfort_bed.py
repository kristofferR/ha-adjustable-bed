"""Check ComfortCareBed N1 and W1 against the frozen 1.0.2 vectors."""

import asyncio
from typing import NamedTuple

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds import Route
from scripts.wire_beds.comfort_bed import build
from scripts.wire_inputs import load_inputs


class _Vectors(NamedTuple):
    sid: str
    write: str
    notify: str
    startup: tuple[str, str, str]
    down: str
    stop: str
    zero: str
    sync: str
    altered_stop: str


_N1 = _Vectors(
    "comfort_bed",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
    ("00", "01", "01"), "25", "6e", "00", "bc", "6f",
)
_W1 = _Vectors(
    "comfort_bed:w1",
    "d44bc439-abfd-45a2-b575-925416129600",
    "d44bc439-abfd-45a2-b575-925416129601",
    ("6e02010071", "6e08010178", "6e0a000179"),
    "6e01012595", "6e01016ede", "6e01010070", "6e0101bc2c", "6e01016edf",
)
_REPORTS = ("6e09010078", "6e0e00037f")


@pytest.mark.parametrize("vectors", [_N1, _W1], ids=["n1", "w1"])
def test_receiver_requires_startup_and_same_side_release(vectors: _Vectors) -> None:
    inputs = load_inputs("comfort_bed")
    scenario = inputs.scenarios[vectors.sid]
    assert scenario.layout_id is not None
    layout = inputs.layouts[scenario.layout_id]
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, "renamed", layout, {}))
    assert recipe is not None
    reports: list[tuple[str, str]] = []

    def notify(uuid: str, payload: bytes) -> None:
        reports.append((uuid, payload.hex()))

    def write(frame: str, at: int) -> None:
        assert recipe.bed.respond("write", vectors.write, bytes.fromhex(frame), at, notify) == b""

    with pytest.raises(ValueError, match="GATT operation"):
        write(vectors.startup[0], 0)
    recipe.bed.respond("subscribe", vectors.notify, b"", 0, notify)
    with pytest.raises(ValueError, match="startup frame"):
        write(vectors.startup[1], 100)
    for frame, at in zip(vectors.startup, (100, 1107, 1207), strict=True):
        write(frame, at)
    assert reports == [(vectors.notify, report) for report in _REPORTS]

    write(vectors.down, 1307)
    write(vectors.zero, 1407)
    error = "checksum" if vectors == _W1 else "unknown Comfort Bed command"
    with pytest.raises(ValueError, match=error):
        write(vectors.altered_stop, 1507)
    if vectors == _W1:
        write("6e01006edd", 1507)  # Valid left-side STOP leaves the right side active.
    with pytest.raises(ValueError, match="without STOP"):
        recipe.bed.respond("before", "-", b"", 1607, notify)
    write(vectors.stop, 1607)
    assert recipe.bed.respond("before", "-", b"", 1707, notify) == b""
    assert reports == [(vectors.notify, report) for report in _REPORTS]


@pytest.mark.parametrize("vectors", [_N1, _W1], ids=["n1", "w1"])
@pytest.mark.parametrize("instant", [0, 1])
def test_capture_records_capabilities_and_both_lease_endings(vectors: _Vectors, instant: int) -> None:
    data = wire_store.load(family="comfort_bed")
    case = data["scenarios"][vectors.sid]
    stream = wire_contract.timeline(case, data["chars"], instant)
    commands = case["commands"]

    def writes(name: str) -> list[tuple[int, str]]:
        start = commands[name]["at_ms"]
        return [(op.at_ms - start, op.payload.hex()) for op in stream.operations
                if op.command == name and op.characteristic == vectors.write and op.kind is False]

    assert case["info"]["time_controls"] == []  # Enum86 gates out the clock and alarm controls.
    assert stream.operations[0] == (0, "connect", vectors.notify, "notify", b"")
    assert writes("connect") == list(zip((100, 1107, 1207), vectors.startup, strict=True))
    assert stream.device == [
        [1114, 3, "notify", vectors.notify, _REPORTS[0], 0],
        [1214, 4, "notify", vectors.notify, _REPORTS[1], 0],
    ]
    assert [item for item in stream.published if item[2] == "diagnostic"] == [
        [1114, 1, "diagnostic", "comfort_bed_capability_replies", {"clock_feature": True}],
        [1214, 2, "diagnostic", "comfort_bed_capability_replies", {"clock_feature": True, "light_feature": True}],
    ]
    assert [value for _, seen, kind, key, value in stream.published
            if seen == 2 and kind == "state" and key == "massage_timer"] == [10, 20, 30, None]

    for end, deadline, stops in (("expire", 2000, (2000,)), ("stop", 1375, (1400, 1500))):
        name = f"lease:{end}"
        moves = [(at, vectors.down) for at in range(100, deadline, 100)]
        assert commands[name]["call"]["mode"] == "stream"
        assert commands[name]["ended_ms"] == deadline
        assert commands[name]["before_release"] == len(moves)
        assert writes(name) == moves + [(at, vectors.stop) for at in stops]

    for control in ("reset", "sync", "timer_10", "timer_20", "timer_30"):
        assert writes(f"hold_{control}") == []  # Existing sub-threshold probes.
        assert writes(f"long:{control}") == [(3000, vectors.sync if control == "sync" else vectors.zero)]


def test_replay_detects_altered_capability_reply() -> None:
    data = wire_store.load(family="comfort_bed")
    sid = _W1.sid
    data["scenarios"][sid]["info"]["device"][1][4] = "6e0e00037e"  # Frozen invalid RX vector.
    with asyncio.Runner(debug=False) as runner:
        assert "published" in runner.run(wire.replay(data, [sid], require_full=True))[sid]
