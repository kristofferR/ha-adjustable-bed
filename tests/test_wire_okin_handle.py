"""Plain DewertOkin six-byte frames from the guide and pre-v5 literals."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_handle import build
from tests.okin_nframe_vectors import FROZEN_FRAMES

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_STOP = "040200000000"
_UP = "040200000001"
_LIGHT = "040200020000"


def test_plain_writer_rejects_a_missing_release_even_before_a_tap() -> None:
    _, layout = wire_inputs.case("okin_handle")
    route = Route("okin_handle", None, "other-label", layout, {})
    assert build(replace(route, layout={"services": {_TX: [_TX]}})) is None
    props = {"*": ["write"], _TX: []}
    assert build(replace(route, layout={**layout, "properties": props})) is None
    gateway = {"92111420-72ab-4564-62ef-2a881286a6b0": ["92111422-72ab-4564-62ef-2a881286a6b0"]}
    assert build(replace(route, layout={"services": {**layout["services"], **gateway}})) is None
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="plain"):
        write("e5fe160000000105")
    with pytest.raises(ValueError, match="Unknown"):
        write("040200010000")  # No memory programming key.
    for command in (_UP, "040200001000"):
        write(command)
        with pytest.raises(ValueError, match="before STOP"):
            write(_LIGHT)
        with pytest.raises(ValueError, match="without STOP"):
            bed.respond("before", "-", b"", 100, notify)
        write(_STOP)
        bed.respond("before", "-", b"", 101, notify)
    write(_LIGHT)
    with pytest.raises(ValueError, match="single write"):
        write(_LIGHT)
    notify.assert_not_called()
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "Not connected to bed", declared=True
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_dewertokin_keys_releases_and_rebound_writer(instant: int) -> None:
    snapshot = wire_store.load(family="okin_handle")
    case = snapshot["scenarios"]["okin_handle"]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert info["receiver"] == "model" and info["no_lease"] and not info["time_controls"]
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX]]]
    assert not trace.published
    assert {op.payload.hex() for op in trace.operations} == FROZEN_FRAMES["dewertokin"]
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        assert op.characteristic == _TX and op.kind is True
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    def pulses(frame: str, count: int, interval: int = 107) -> list[tuple[int, str]]:
        return [(i * interval, frame) for i in range(count)]

    for axis, alias, up, down in (
        ("back", "head", _UP, "040200000002"),
        ("legs", "feet", "040200000004", "040200000008"),
    ):
        for key, direction, action in ((up, "up", "open"), (down, "down", "close")):
            for name in (f"{axis}_{direction}", f"{alias}_{direction}", f"cover:{axis}_{action}"):
                assert writes.pop(name) == pulses(key, 10) + [(970, _STOP)]
            assert writes.pop(f"stop:{axis}_{action}") == pulses(key, 3) + [
                (321, _STOP),
                (328, _STOP),
            ]
        for name in (f"{axis}_stop", f"{alias}_stop", f"cover:{axis}_stop"):
            assert writes.pop(name) == [(0, _STOP)]
    assert writes.pop("stop_all") == [(0, _STOP)]
    for name, frame in {
        "preset_flat": "040210000000",
        "preset_zero_g": "040200004000",
        "preset_tv": "040200003000",
        "preset_anti_snore": "040200008000",
        "memory_recall_1": "040200001000",
        "memory_recall_2": "040200002000",
    }.items():
        assert writes.pop(name) == pulses(frame, 100, 307) + [(30400, _STOP)]
    for slot in (1, 2):
        assert rows[f"memory_program_{slot}"]["status"] == "no_writes"
    for name, frame in {
        "lights_toggle": _LIGHT,
        "lights_on": _LIGHT,
        "lights_off": _LIGHT,
        "massage_toggle": "040280000000",
        "massage_off": "040200000400",
        "massage_head_toggle": "040200000800",
        "massage_foot_toggle": "040200400000",
        "after_reconnect:light": _LIGHT,
    }.items():
        assert writes.pop(name) == [(0, frame)]

    for end, count, ms, releases in (("expire", 6, 550, [642]), ("stop", 3, 250, [250, 257])):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["before_release"], row["ended_ms"]) == (count, ms)
        assert writes.pop(name) == pulses(_UP, count) + [(t, _STOP) for t in releases]

    fault = rows["fault:link_loss"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "Not connected to bed",
        221,
    )
    assert {name for name, row in rows.items() if row.get("intended")} == {"fault:link_loss"}
    assert writes.pop("fault:link_loss") == pulses(_UP, 3)
    start = fault["at_ms"]
    assert trace.device == [
        [start + 217, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    third = next(i for i, op in enumerate(trace.operations, 1) if op.at_ms == start + 214)
    assert delta.get("interrupted_writes", info["interrupted_writes"]) == [[third, start + 221]]
    assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX]]
    assert writes.pop("after_reconnect:back_close") == pulses("040200000002", 10) + [(970, _STOP)]
    assert not writes


async def test_replay_detects_another_key_in_place_of_release() -> None:
    snapshot = wire_store.load(family="okin_handle")
    assert await wire_snapshot.replay(snapshot, require_full=True) == {}
    runs = snapshot["scenarios"]["okin_handle"]["commands"]["lease:expire"]["writes"]
    assert runs[-1][3] == _STOP
    runs[-1][3] = _UP
    failures = await wire_snapshot.replay(snapshot, require_full=True)
    assert "command lease:expire write 1" in failures["okin_handle"]
