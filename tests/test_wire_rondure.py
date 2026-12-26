"""Rondure FFE9 guide and pre-v5 vectors, without a frozen APK report."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.rondure import Rondure, build
from tests.keeson_vectors import FROZEN_FRAMES

_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_A_UP = "e6fe16010000000103"
_A_STOP = "e6fe16000000000104"
_B_STOP = "e6fe16000000000203"


def test_side_selection_and_release_survive_independent_commands() -> None:
    scenario, layout = wire_inputs.case("rondure:side_a")
    route = Route("rondure", scenario.protocol_variant, "arbitrary", layout, {})
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, layout={"services": {_SERVICE: [_RX]}})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Rondure)
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="FFE9"):
        bed.respond("write", _RX, bytes.fromhex(_A_UP), 0, notify)
    with pytest.raises(ValueError, match="invalid e6side"):
        write("e6fe16010000000102")
    with pytest.raises(ValueError, match="Unknown"):
        write("e6fe16030000000101")
    write(_A_UP)
    write(_A_UP)
    for wrong_side in (_B_STOP, "e5fe160000000006"):
        with pytest.raises(ValueError, match="side"):
            write(wrong_side)
    with pytest.raises(ValueError, match="before release"):
        write("e6fe16000002000102")
    with pytest.raises(ValueError, match="without a zero"):
        bed.respond("before", "-", b"", 1375, notify)
    write(_A_STOP)
    bed.respond("before", "-", b"", 1382, notify)
    notify.assert_not_called()

    error = "ServiceValidationError"
    detail = "Contract Test Bed does not support memory presets."
    assert bed.intended("memory_recall_1", error, detail, declared=False)
    assert not bed.intended("memory_recall_1", error, detail, declared=True)
    assert not bed.intended("memory_program_1", error, detail, declared=False)
    assert not bed.intended("memory_recall_1", "ValueError", detail, declared=False)
    assert not bed.intended("memory_recall_1", error, "", declared=False)
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "GATT link lost during write", declared=True
    )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "selector"),
    [
        ("rondure", b""),
        ("rondure:both", b""),
        ("rondure:side_a", b"\x01"),
        ("rondure:side_b", b"\x02"),
    ],
)
def test_all_side_frames_finite_moves_and_rejections(
    sid: str, selector: bytes, instant: int
) -> None:
    snapshot = wire_store.load(family="rondure")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    change = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], change.get("commands", {})))
    assert info["receiver"] == "model" and info["no_lease"] and info["time_controls"] == []
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX, _RX]]]
    assert not change.get("gaps", info.get("gaps"))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert not trace.published
    # Decode the existing literals by side, retaining their original headers and checksums.
    frames = {
        int.from_bytes(frame[3:7], "little"): frame.hex()
        for value in FROZEN_FRAMES["rondure"]
        if (frame := bytes.fromhex(value))[7:-1] == selector
    }
    assert len(frames) == 19
    assert {o.payload.hex() for o in trace.operations} == set(frames.values())
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        assert op.characteristic == _TX and op.kind is False
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    def move(key: int, count: int = 25, end: int = 1375) -> list[tuple[int, str]]:
        return [(i * 57, frames[key]) for i in range(count)] + [(end, frames[0])]

    for axis, alias, up, down in (
        ("back", "head", 1, 2),
        ("legs", "feet", 4, 8),
        ("tilt", "tilt", 0x10, 0x20),
        ("lumbar", "lumbar", 0x40, 0x80),
    ):
        for direction, action, key in (("up", "open", up), ("down", "close", down)):
            for name in {f"{axis}_{direction}", f"{alias}_{direction}", f"cover:{axis}_{action}"}:
                assert writes.pop(name) == move(key)
            assert writes.pop(f"stop:{axis}_{action}") == move(key, 6, 342)
        for name in {f"{axis}_stop", f"{alias}_stop", f"cover:{axis}_stop"}:
            assert writes.pop(name) == [(0, frames[0])]
    for end, count, ms in (("expire", 10, 550), ("stop", 5, 250)):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["mode"] == "finite_probe" and row["call"]["ceiling_ms"] is None
        assert (row["before_release"], row["ended_ms"]) == (count, ms)
        assert writes.pop(name) == move(1, count, ms)
    for name, key in {
        "stop_all": 0,
        "preset_flat": 0x08000000,
        "preset_zero_g": 0x1000,
        "preset_anti_snore": 0x8000,
        "lights_toggle": 0x20000,
        "lights_on": 0x20000,
        "lights_off": 0x20000,
        "massage_toggle": 0x100000,
        "massage_mode_2": 0x200000,
        "massage_mode_3": 0x80000,
        "massage_head_toggle": 0x800,
        "massage_foot_toggle": 0x400,
        "massage_lumbar_toggle": 0x400000,
    }.items():
        assert writes.pop(name) == [(0, frames[key])]
    for name in ("stop_after_flat", "cover_stop_after_flat"):
        assert writes.pop(name) == [
            (0, frames[0x08000000]), (7, frames[1]), (107, frames[1]), (114, frames[0]),
        ]
    assert writes.pop("stop_after_anti_snore") == [
        (0, frames[0x8000]), (7, frames[1]), (107, frames[1]), (114, frames[0]),
    ]
    rejected = {"memory_recall_1", "memory_program_1"}
    for name in rejected:
        row = rows[name]
        assert row["error"] == "ServiceValidationError" and row["writes"] == []
        assert "expect" not in row["call"] and row["call"]["args"] == [1]
    interrupted = change.get("interrupted_writes", info.get("interrupted_writes"))
    if selector == b"\x02":
        rejected.add("fault:link_loss")
        fault = rows["fault:link_loss"]
        start = fault["at_ms"]
        assert trace.device == [
            [start + 117, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        assert (fault["error"], fault["elapsed_ms"]) == ("ConnectionError", 121)
        attempts = writes.pop("fault:link_loss")
        assert attempts == [(i * 57, frames[2]) for i in range(3)]
        third = next(i for i, op in enumerate(trace.operations, 1) if op.at_ms == start + 114)
        assert interrupted == [[third, start + 121]]
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [259, _RX]]
        assert writes.pop("after_reconnect:back_close") == move(2)
        assert writes.pop("after_reconnect:light") == [(0, frames[0x20000])]
    else:
        assert not trace.device and not interrupted
    assert {name for name, row in rows.items() if row.get("intended")} == rejected
    assert not writes


async def test_replay_rejects_a_valid_release_for_the_other_side() -> None:
    snapshot = wire_store.load(family="rondure")
    sid = "rondure:side_a"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    release = snapshot["scenarios"][sid]["commands"]["lease:stop"]["writes"][-1]
    assert release[3] == _A_STOP
    release[3] = _B_STOP
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "command lease:stop write 1" in failures[sid]
