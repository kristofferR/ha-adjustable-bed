"""Okimat 82417 and 93332 handset literals and independent FFE4 position decoding."""

from collections import defaultdict
from dataclasses import replace
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.okin_uuid import build
from tests.okin_nframe_vectors import FROZEN_FRAMES

_BASIC = "okin_uuid"
_FOUR = "okin_uuid:93332"
_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_POSITION = "0000ffe4-0000-1000-8000-00805f9b34fb"
_STOP = "040200000000"
_UP = "040200000001"
_DOWN = "040200000002"
_FLAT = "0402000000aa"
_RESET_OUT = "040200000055"  # Both September handset tables supplement the pre-v5 census.


def test_handset_selection_optional_feedback_and_required_release() -> None:
    _, layout = wire_inputs.case(_BASIC)
    route = Route(_BASIC, "82417", "arbitrary", layout, {})
    assert build(replace(route, variant="unknown")) is None
    assert build(replace(route, layout={"services": {_POSITION: [_TX]}})) is None
    assert build(replace(route, layout={"services": {_SERVICE: [_TX, _POSITION]}})) is None
    props = {"*": ["read", "notify", "write"], _POSITION: []}
    assert build(replace(route, layout={**layout, "properties": props})) is None
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _POSITION, b"", 0, notify)
    notify.assert_called_once_with(_POSITION, bytes.fromhex("000000401fa00f"))
    with pytest.raises(ValueError, match="82417"):
        bed.respond("write", _TX, bytes.fromhex("040200001000"), 7, notify)
    bed.respond("write", _TX, bytes.fromhex(_UP), 7, notify)
    with pytest.raises(ValueError, match="before STOP"):
        bed.respond("write", _TX, bytes.fromhex("040200020000"), 114, notify)
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 114, notify)
    bed.respond("write", _TX, bytes.fromhex(_UP), 114, notify)
    notify.assert_called_with(_POSITION, bytes.fromhex("000000ab1fa00f"))
    bed.respond("write", _TX, bytes.fromhex(_STOP), 121, notify)
    assert bed.respond("read", _POSITION, b"", 1000, notify).hex() == "000000b21fa00f"

    _, bare = wire_inputs.case(_FOUR)
    other = build(replace(route, variant="93332", layout=bare))
    assert other
    with pytest.raises(ValueError, match="GATT"):
        other.bed.respond("subscribe", _POSITION, b"", 0, notify)
    with pytest.raises(ValueError, match="93332"):
        other.bed.respond("write", _TX, bytes.fromhex("0402100000aa"), 7, notify)
    detail = "Contract Test Bed does not support memory preset 1."
    error = "ServiceValidationError"
    assert bed.intended("memory_recall_1", error, detail, declared=False)
    assert not other.bed.intended("memory_recall_1", error, detail, declared=False)
    assert not bed.intended("memory_recall_1", error, detail, declared=True)
    assert not bed.intended("memory_program_1", error, detail, declared=False)
    assert not bed.intended("memory_recall_1", "ValueError", detail, declared=False)
    assert not bed.intended(
        "fault:link_loss", "ConnectionError", "Not connected to bed", declared=True
    )


def _run(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    snapshot = wire_store.load(family=_BASIC)
    case = snapshot["scenarios"][sid]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    assert info["receiver"] == "model" and info["no_lease"] and not info["time_controls"]
    setup = info["setup"]
    assert setup["cache_feedback"] and setup["environment"]["queue_empty"]
    assert not setup["environment"]["disable_angle_sensing"]
    fault = rows["fault:link_loss"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "Not connected to bed",
        221,
    )
    start = fault["at_ms"]
    assert [row for row in trace.device if row[2] == "disconnect"] == [
        [start + 217, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    third = next(i for i, op in enumerate(trace.operations, 1) if op.at_ms == start + 214)
    assert delta.get("interrupted_writes", info["interrupted_writes"]) == [[third, start + 221]]
    return rows, trace


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_BASIC, _FOUR])
def test_handset_literals_and_finite_releases(sid: str, instant: int) -> None:
    rows, trace = _run(sid, instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        if op.kind in ("notify", "read"):
            assert op.characteristic == _POSITION and sid == _BASIC
        else:
            assert op.kind is True and op.characteristic == _TX
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    frames = {frame for burst in writes.values() for _, frame in burst}
    assert frames - FROZEN_FRAMES["okimat"] == {_RESET_OUT}
    assert len(frames) == (9 if sid == _BASIC else 15)

    def pulses(key: str, count: int, spacing: int = 107) -> list[tuple[int, str]]:
        return [(i * spacing, key) for i in range(count)]

    axes = {"back": (_UP, _DOWN), "legs": ("040200000004", "040200000008")}
    missing = {"preset_zero_g", "preset_anti_snore", "child_lock_toggle"}
    if sid == _FOUR:
        # M1 In and M4 In have the same literal on this four-motor handset.
        axes["head"] = ("040200000010", "040200000020")
        axes["feet"] = ("040200000040", "040200000020")
        for slot, key in ((1, "040200001000"), (2, "040200002000")):
            assert writes.pop(f"memory_recall_{slot}") == pulses(key, 100, 307) + [(30400, _STOP)]
            assert writes.pop(f"memory_program_{slot}") == pulses("040200010000", 10, 207)
        assert writes.pop("sync_positions") == pulses("040200000100", 60) + [(6320, _STOP)]
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX]]
        assert (
            rows["read_positions"]["status"]
            == rows["after_reconnect:read"]["status"]
            == "no_writes"
        )
        assert len(trace.device) == 1 and not trace.published
    else:
        missing.update({"memory_recall_1", "memory_program_1", "sync_positions"})
    for axis, (up, down) in axes.items():
        for key, action in ((up, "open"), (down, "close")):
            assert writes.pop(f"cover:{axis}_{action}") == pulses(key, 10) + [(970, _STOP)]
            assert writes.pop(f"stop:{axis}_{action}") == pulses(key, 3) + [
                (321, _STOP),
                (328, _STOP),
            ]
        assert writes.pop(f"cover:{axis}_stop") == [(0, _STOP)]
    for alias, axis in (
        (("head", "back"), ("feet", "legs")) if sid == _BASIC else (("tilt", "head"),)
    ):
        axes[alias] = axes[axis]
    for axis, (up, down) in axes.items():
        assert writes.pop(f"{axis}_up") == pulses(up, 10) + [(970, _STOP)]
        assert writes.pop(f"{axis}_down") == pulses(down, 10) + [(970, _STOP)]
        assert writes.pop(f"{axis}_stop") == [(0, _STOP)]
    assert writes.pop("stop_all") == [(0, _STOP)]
    assert writes.pop("preset_flat") == pulses(_FLAT, 100, 307) + [(30400, _STOP)]
    reset_in = "0402100000aa" if sid == _BASIC else _FLAT
    for suffix, key in (("in", reset_in), ("out", _RESET_OUT)):
        assert writes.pop(f"button:okin_uuid_reset{suffix}") == pulses(key, 10) + [(970, _STOP)]
    for name in ("lights_toggle", "lights_on", "lights_off"):
        assert writes.pop(name) == [(0, "040200020000")]
    for name in missing:
        assert rows[name]["error"] == "ServiceValidationError" and not rows[name]["writes"]
        assert "expect" not in rows[name]["call"]
    assert {name for name, row in rows.items() if row.get("intended")} == missing | {
        "fault:link_loss"
    }
    for end, count, ms, releases in (("expire", 6, 550, [642]), ("stop", 3, 250, [250, 257])):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["before_release"], row["ended_ms"]) == (count, ms)
        assert writes.pop(name) == pulses(_UP, count) + [(t, _STOP) for t in releases]
    assert writes.pop("fault:link_loss") == pulses(_UP, 3)
    assert writes.pop("after_reconnect:back_close") == pulses(_DOWN, 10) + [(970, _STOP)]
    assert not writes


@pytest.mark.parametrize("instant", [0, 1])
def test_ffe4_tracks_both_axes_on_refresh_and_across_reconnect(instant: int) -> None:
    rows, trace = _run(_BASIC, instant)
    assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [260, _POSITION]]
    subscription = 0
    published = []
    inputs: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
    for n, (at, trigger, kind, uuid, payload, *args) in enumerate(trace.device, 1):
        if kind == "disconnect":
            subscription += 1
            continue
        op = trace.operations[trigger - 1]
        assert uuid == _POSITION and len(payload) == 14
        assert (kind, args) == (("value", []) if op.kind == "read" else ("notify", [subscription]))
        assert at == op.at_ms + (7 if op.kind is True else 0)
        inputs[op.command].append((at - rows[op.command]["at_ms"], op.payload.hex(), payload))
        raw = bytes.fromhex(payload)
        for key, offset, limit, degrees in (("back", 3, 16000, 60), ("legs", 5, 12000, 45)):
            count = int.from_bytes(raw[offset : offset + 2], "little")
            assert count <= limit
            published.append([at, n, "position", key, round(count / limit * degrees, 1)])
    assert trace.published == published
    assert inputs["connect"] == [(0, "", "000000401fa00f")]
    assert inputs["head_up"][0] == (114, _UP, "000000ab1fa00f")
    assert inputs["legs_up"][0] == (114, "040200000004", "000000401f0b10")
    assert inputs["read_positions"] == [(0, "", "00000000000000")]
    for name in ("lease:expire", "lease:stop"):
        first, second = inputs[name][:2]
        assert first[:2] == (114, _UP) and second[:2] == (221, _UP)
        assert first[2] != second[2] and second[0] < rows[name]["ended_ms"]
    assert inputs["lease:expire"][-1] == (649, _STOP, "00000082020000")
    assert inputs["lease:stop"][-1] == (257, _STOP, "0000007c030000")
    assert inputs["fault:link_loss"] == [(114, _UP, "000000e7030000")]
    assert inputs["reconnect:fault:link_loss"] == [(0, "", "0000004e040000")]
    assert inputs["after_reconnect:read"] == [(0, "", inputs["after_reconnect:back_close"][-1][2])]


async def test_replay_rejects_stale_valid_position_during_motion() -> None:
    snapshot = wire_store.load(family=_BASIC)
    assert await wire_snapshot.replay(snapshot, [_BASIC], require_full=True) == {}
    events = snapshot["scenarios"][_BASIC]["info"]["device"]
    assert events[0][4] != events[1][4]
    events[1][4] = events[0][4]
    failures = await wire_snapshot.replay(snapshot, [_BASIC], require_full=True)
    assert "published at 2" in failures[_BASIC]
