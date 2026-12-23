"""Bevmarks S5-V1 and S5-V2 receiver boundaries and recorded traffic, from the frozen frames."""

import json
from collections import defaultdict
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.flexispot import build

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_TX = "0000fff2-0000-1000-8000-00805f9b34fb"
_RX = "0000fff1-0000-1000-8000-00805f9b34fb"
_ROWS = json.loads((Path(__file__).parent / "fixtures/bevmarks_vectors.json").read_text())
_FRAMES = {row["id"]: row["expected_bytes"] for row in _ROWS}
_ROUTE = Route(
    "bevmarks", None, "", {"services": {_SERVICE: [_TX, _RX]}}, {"product_type": "s5_v2"}
)


@pytest.mark.parametrize("layout", ["s5_v1", "s5_v2"])
def test_receiver_accepts_exactly_the_layouts_frames(layout: str) -> None:
    for row in _ROWS:
        recipe = build(replace(_ROUTE, entry_data={"product_type": layout}))
        assert recipe
        recipe.bed.respond("subscribe", _RX, b"", 0, Mock())
        frame = bytes.fromhex(row["expected_bytes"])
        # S5-V2 names slot 3 M2, so S5-V1's Read books frames are its own too.
        known = {r["expected_bytes"] for r in _ROWS if layout in r["layouts"]}
        if row["expected_bytes"] in known:
            recipe.bed.respond("write", _TX, frame, 0, Mock())
        else:
            with pytest.raises(ValueError):
                recipe.bed.respond("write", _TX, frame, 0, Mock())


def test_receiver_rejects_other_routes_bad_crc_and_a_missing_release() -> None:
    assert build(replace(_ROUTE, entry_data={"product_type": "eb632"})) is None
    assert build(replace(_ROUTE, layout={"services": {"other": [_TX, _RX]}})) is None
    recipe = build(_ROUTE)
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    # The app's unused literal covers a shorter range.
    with pytest.raises(ValueError, match="CRC"):
        bed.respond("write", _TX, bytes.fromhex("9b000101" + "00" * 13 + "fca99d"), 0, notify)
    bed.respond("write", _TX, bytes.fromhex(_FRAMES["foot_up"]), 0, notify)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="active motor"):
        bed.respond("write", _TX, bytes.fromhex(_FRAMES["head_stop"]), 0, notify)
    bed.respond("write", _TX, bytes.fromhex(_FRAMES["foot_stop"]), 0, notify)
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["bevmarks", "bevmarks:s5_v1"])
def test_recorded_movement_release_and_massage_feedback(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="flexispot")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case, snapshot)
    delta = case["info"]["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        if op.kind != "notify":
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    assert not writes["connect"] and not writes["reconnect:fault:link_loss"]  # No query or login.
    for axis, part in (("back", "head"), ("feet", "foot")):
        for direction in ("up", "down"):
            *motion, release = writes[f"hold_{axis}_{direction}"]
            assert motion == [(i * 200, _FRAMES[f"{part}_{direction}"]) for i in range(len(motion))]
            # The sixth refresh can coincide with the end of the hold.
            assert len(motion) in (5, 6) and release[0] in (1100, 1107)
            assert release[1] == _FRAMES[f"{part}_stop"]
    for ending, pulses in (("expire", 11), ("stop", 7)):
        held = writes[f"lease:{ending}"]
        assert rows[f"lease:{ending}"]["before_release"] == pulses
        assert held[:pulses] == [(i * 200, _FRAMES["head_up"]) for i in range(pulses)]
        assert held[pulses][1] == _FRAMES["head_stop"]
    assert writes["fault:link_loss"] == [(0, _FRAMES["head_up"])]
    for name, frame in (
        ("preset_flat", "flat"),
        ("preset_zero_g", "recall_zero_g"),
        ("preset_anti_snore", "recall_snore"),
        ("button:save_anti_snore", "save_snore"),
        ("button:restore", "restore"),
    ):
        assert writes[name] == [(0, _FRAMES[frame])]
    published = {(key, value) for _, _, kind, key, value in trace.published if kind == "state"}
    if sid == "bevmarks:s5_v1":
        assert writes["preset_reading"] == [(0, _FRAMES["recall_read"])]
        assert writes["button:save_reading"] == [(0, _FRAMES["save_read"])]
        assert not writes["massage_off"]
        assert {value for _, value in published} == {None}
        return
    for slot in (1, 2, 3):
        assert writes[f"memory_recall_{slot}"] == [(0, _FRAMES[f"recall_m{slot}"])]
        assert writes[f"memory_program_{slot}"] == [(0, _FRAMES[f"save_m{slot}"])]
    for minutes in (0, 10, 30, 59):
        assert writes[f"massage_timer_{minutes}"] == [(0, _FRAMES[f"timer_{minutes}"])]
    for mode in range(4):
        assert writes[f"select:massage_mode=mode_{mode}"] == [(0, _FRAMES[f"mode_{mode}"])]
    for part in ("head", "foot"):
        for direction, sign in (("up", "plus"), ("down", "minus")):
            assert writes[f"button:{part}_massage_{direction}"] == [
                (0, _FRAMES[f"{part}_massage_{sign}"])
            ]
    for state in ("on", "off"):
        assert writes[f"switch:massage={state}"] == [(0, _FRAMES[f"massage_{state}"])]
    assert {
        ("flexispot_massage_power", True), ("flexispot_massage_power", False),
        ("flexispot_upper_massage", 2), ("flexispot_feet_massage", 3), ("massage_timer", 10),
    } <= published
