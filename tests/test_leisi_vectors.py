"""The Leisi codec reproduces every frame of 蕾丝智慧睡眠V8 1.0 byte for byte."""

from datetime import time

import pytest

from custom_components.adjustable_bed.codec import leisi as codec
from custom_components.adjustable_bed.profiles import leisi as app
from tests.leisi_vectors import CONTROLS, FRAMES, SERIALS, SNORE, TIMERS


def test_every_key_is_a_frozen_frame():
    built = {
        "stop": codec.STOP,
        "preset_flat": codec.control(app.FLAT),
        "preset_zero_g": codec.control(app.ZERO_GRAVITY),
        "preset_anti_snore": codec.control(app.ANTI_SNORE),
        "light_on": codec.control(app.LIGHT[True]),
        "light_off": codec.control(app.LIGHT[False]),
        **app.MOVEMENTS,
        **{f"leisi_{preset.key}": codec.control(preset.opcode) for preset in app.PRESETS},
        **{f"select_{side}": codec.control(key) for side, key in app.SELECT_SIDE.items()},
        **{
            f"{zone}_massage_{level}": codec.control(key)
            for zone, keys in app.MASSAGE.items() for level, key in enumerate(keys)
        },
    }
    assert {action: frame.hex() for action, frame in built.items()} == FRAMES
    # No two controls send the same frame.
    assert len(set(FRAMES.values())) == len(FRAMES) == len(CONTROLS)


@pytest.mark.parametrize(("action", "now", "at", "enabled", "frame"), TIMERS)
def test_saved_times(action, now, at, enabled, frame):
    built = codec.timer(app.TIMERS[action], time(*now), time(*at), enabled=enabled)
    assert built.hex() == frame


@pytest.mark.parametrize(("start", "end", "enabled", "sensitivity", "grade", "frame"), SNORE)
def test_snore_response(start, end, enabled, sensitivity, grade, frame):
    built = codec.snore_response(
        time(*start), time(*end), enabled=enabled,
        sensitivity=app.SNORE_SENSITIVITY[sensitivity], grade=grade,
    )
    assert built.hex() == frame


@pytest.mark.parametrize(("name", "layout"), SERIALS)
def test_the_serial_number_picks_the_layout(name, layout):
    assert app.layout_from_name(name) == layout
