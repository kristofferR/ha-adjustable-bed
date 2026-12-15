"""Single-actuator stair controls and the inherited probes outside that surface."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_rf_eco_bt import build
from tests.okin_nframe_vectors import FROZEN_FRAMES

_STAIR = "okin_rf_eco_bt"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_CSS = "90311625-25fa-3346-12ef-3cfb7a2556ac"
_OUT = "040200000001"
_IN = "040200000002"


def test_stair_refresh_rejects_zero_wrong_direction_and_wrong_endpoint() -> None:
    _, layout = wire_inputs.case(_STAIR)
    route = Route(_STAIR, None, "arbitrary", layout, {})
    assert build(replace(route, bed_type="okin_uuid")) is None
    assert build(replace(route, layout={"services": {_CSS: [_TX]}})) is None
    props = {"*": ["write"], _TX: []}
    assert build(replace(route, layout={**layout, "properties": props})) is None
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()

    def write(frame: str, ms: int, target: str = _TX) -> None:
        bed.respond("write", target, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="only stair"):
        write(_OUT, 0, _CSS)
    write(_OUT, 7)
    with pytest.raises(ValueError, match="100 ms"):
        write(_OUT, 106)
    write(_OUT, 114)
    with pytest.raises(ValueError, match="same stair"):
        write(_IN, 221)
    with pytest.raises(ValueError, match="fabricated STOP"):
        write("040200000000", 221)
    bed.respond("before", "-", b"", 221, notify)
    write(_IN, 228)
    notify.assert_not_called()
    reject = bed.intended
    detail = "Contract Test Bed does not support the Zero G preset."
    assert reject("preset_zero_g", "ServiceValidationError", detail, declared=False)
    assert not reject("preset_zero_g", "ServiceValidationError", detail, declared=True)
    assert not reject("preset_anti_snore", "ServiceValidationError", detail, declared=False)
    assert not reject("preset_zero_g", "ValueError", detail, declared=False)
    assert not reject(
        "fault:link_loss", "ConnectionError", "GATT link lost during write", declared=True
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_stair_release_is_silence_and_reconnect_does_not_restart_motion(instant: int) -> None:
    snapshot = wire_store.load(family=_STAIR)
    case = snapshot["scenarios"][_STAIR]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert info["receiver"] == "model" and info["no_lease"] and not info["time_controls"]
    assert info["setup"]["environment"]["motor_count"] == 1
    assert not trace.published
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        assert op.kind is True and op.characteristic == _TX
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    # The historical probes bypass capability admission. No stair action sends their bytes.
    for name in ("lights_toggle", "lights_on", "lights_off"):
        assert "expect" not in rows[name]["call"]
        assert writes.pop(name) == [(0, "040200020000")]
    assert {frame for burst in writes.values() for _, frame in burst} == FROZEN_FRAMES[_STAIR]

    def burst(frame: str, count: int) -> list[tuple[int, str]]:
        return [(i * 107, frame) for i in range(count)]

    for name, direction, key in (("open", "up", _OUT), ("close", "down", _IN)):
        assert writes.pop(f"cover:stair_{name}") == burst(key, 10)
        assert writes.pop(f"back_{direction}") == burst(key, 10)
        assert writes.pop(f"stop:stair_{name}") == burst(key, 3)
    for name in ("stop_all", "back_stop", "cover:stair_stop", "read_positions"):
        assert rows[name]["status"] == "no_writes"
    for end, count, ms in (("expire", 6, 550), ("stop", 3, 250)):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["mode"] == "finite_probe"
        assert row["call"]["move"] == {"entity": "cover", "key": "stair", "action": "open"}
        assert (row["before_release"], row["ended_ms"]) == (count, ms)
        assert writes.pop(name) == burst(_OUT, count)
    unavailable = {"preset_zero_g", "preset_anti_snore", "child_lock_toggle", "sync_positions"}
    for name in unavailable:
        assert rows[name]["error"] == "ServiceValidationError" and not rows[name]["writes"]
        assert "expect" not in rows[name]["call"]
    assert {name for name, row in rows.items() if row.get("intended")} == unavailable | {
        "fault:link_loss"
    }
    fault = rows["fault:link_loss"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "GATT link lost during write",
        221,
    )
    assert writes.pop("fault:link_loss") == burst(_OUT, 3)
    start = fault["at_ms"]
    assert trace.device == [
        [start + 217, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    third = next(i for i, op in enumerate(trace.operations, 1) if op.at_ms == start + 214)
    assert delta.get("interrupted_writes", info["interrupted_writes"]) == [[third, start + 221]]
    reconnect = rows["reconnect:fault:link_loss"]
    assert reconnect["status"] == "no_writes" and reconnect["handles"] == [[258, _TX], [260, _CSS]]
    assert writes.pop("after_reconnect:stair_close") == burst(_IN, 10)
    assert not writes


async def test_replay_detects_reversed_stair_direction() -> None:
    snapshot = wire_store.load(family=_STAIR)
    assert await wire_snapshot.replay(snapshot, require_full=True) == {}
    run = snapshot["scenarios"][_STAIR]["commands"]["lease:stop"]["writes"][0]
    assert run[3] == _OUT
    run[3] = _IN
    failures = await wire_snapshot.replay(snapshot, require_full=True)
    assert "command lease:stop write 0" in failures[_STAIR]
