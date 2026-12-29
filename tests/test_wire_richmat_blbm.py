"""Frozen Richmat frames and the first-service wire captures."""

from collections.abc import Iterator

import pytest

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import richmat_blbm as profile
from scripts import wire_contract, wire_store
from scripts.wire_beds.richmat_blbm import (
    ALARM_OFF,
    ALARM_ON,
    LAYOUT_KEYS,
    MOVEMENT,
    PRESETS,
    STARTUP,
    STOP,
)

_TX = "6e500012-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e500013-b5a3-f393-e0a9-e50e24dcca9e"


@pytest.fixture(scope="module")
def snapshot():
    return wire_store.load(family="richmat_blbm")


def test_existing_codec_reproduces_the_app_frames():
    assert profile.STARTUP.hex() == STARTUP
    assert (profile.ALARM_ON.hex(), profile.ALARM_OFF.hex()) == (ALARM_ON, ALARM_OFF)
    assert codec.command(codec.STOP).hex() == STOP
    assert tuple(frame.hex() for frame in codec.countdown(256, profile.ALARM_QUALIFIER)) == (
        "6e05000073", "6e060185fa",
    )
    assert tuple(frame.hex() for frame in codec.countdown(0, 0)) == ("6e05000073", "6e06000074")
    for layout, model in profile.LAYOUTS.items():
        data = model.profile
        expected = MOVEMENT | PRESETS | LAYOUT_KEYS[layout]
        for name, lookup in (
            ("back_up", "head_up"), ("back_down", "head_down"),
            ("legs_up", "feet_up"), ("legs_down", "feet_down"),
            ("flat", "flat"), ("zero_g", "zero_g"), ("anti_snore", "anti_snore"),
        ):
            assert data.button(lookup).hex() == expected[name]
        for slot, (recall, save) in enumerate(data.memory, 1):
            assert data.frame(recall).hex() == expected[f"recall_{slot}"]
            assert data.frame(save).hex() == expected[f"save_{slot}"]
        for key, _label, code in model.long_press_presets:
            assert data.frame(code).hex() == expected[f"long_{key}"]


def _writes(command) -> Iterator[tuple[int, str]]:
    for offset, uuid, response, frame, repeat, gap in command["writes"]:
        assert uuid == _TX and response is True
        for index in range(repeat):
            yield offset + index * gap, frame


@pytest.mark.parametrize("layout", LAYOUT_KEYS)
def test_full_route_carries_only_the_selected_layout_and_records_feedback(snapshot, layout):
    case = snapshot["scenarios"][f"richmat_classic_apps:blbm:{layout}"]
    wire_store.require_full(case, snapshot)
    info, commands = case["info"], case["commands"]
    assert not info.get("gaps")
    assert commands["connect"]["writes"][-1] == [200, _TX, True, STARTUP, 2, 7]

    for delta in ({}, info["second"]):
        merged = commands | delta.get("commands", {})
        for key, frame in MOVEMENT.items():
            assert list(_writes(merged[key])) == [(0, frame), (100, frame), (200, frame), (207, STOP)]
        assert list(_writes(merged["stop_all"])) == [(0, STOP)]
        for gesture in ("lease:expire", "lease:stop"):
            hold = merged[gesture]
            assert list(_writes(hold)) == [
                (offset, MOVEMENT["back_down"]) for offset in range(0, hold["ended_ms"], 100)
            ] + [(hold["ended_ms"], STOP)]

        for key, frame in (PRESETS | LAYOUT_KEYS[layout]).items():
            if key.startswith("long_"):
                command = f"button:richmat_blbm_{key}"
            elif key.startswith(("recall_", "save_")):
                verb, slot = key.split("_")
                command = f"memory_{'program' if verb == 'save' else verb}_{slot}"
            else:
                command = f"preset_{key}"
            tap = 3000 if key.startswith(("long_", "save_")) else 0
            assert list(_writes(merged[command])) == [(tap, frame), (tap + 100, STOP)]

        assert [
            (offset, frame) for offset, frame in _writes(merged["alarm:on"])
        ] == [(0, "6e053500a8" if delta else "6e0509007c"), (50, "6e060185fa")]
        assert list(_writes(merged["alarm:off"])) == [(0, "6e05000073"), (50, "6e06000074")]
        assert [(row[3], row[4]) for row in wire_contract._stream(info, delta, "device")] == [
            (_RX, ALARM_ON), (_RX, ALARM_OFF),
        ]
        assert [(row[3], row[4]) for row in wire_contract._stream(info, delta, "published")] == [
            ("richmat_blbm_alarm_enabled", True), ("richmat_blbm_alarm_enabled", False),
        ]
