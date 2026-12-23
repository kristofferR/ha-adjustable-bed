"""纺锤波 frames, replies and the app's firmness scale."""

import pytest

from custom_components.adjustable_bed.codec import fangchuibo as wire
from custom_components.adjustable_bed.profiles import fangchuibo as app
from tests import fangchuibo_vectors as v

STEPS = {
    "softest": lambda _: app.SOFTEST,
    "middle": lambda _: app.MIDDLE,
    "firmest": lambda _: app.FIRMEST,
    "firmer": app.firmer,
    "softer": app.softer,
}


def test_read():
    assert wire.READ_STATE.hex() == v.READ


@pytest.mark.parametrize(("side", "button", "left", "right", "frame"), v.FIRMNESS)
def test_firmness(side, button, left, right, frame):
    step = STEPS[button]
    assert wire.set_points(side, step(left), step(right)).hex() == frame


@pytest.mark.parametrize(("register", "control", "option", "frame"), v.MODES)
def test_modes(register, control, option, frame):
    built = (
        wire.mode(register, wire.Mode[option.upper()])
        if control == "mode"
        else wire.layout(register, single=option == "single")
    )
    assert built.hex() == frame


def test_state():
    state = wire.parse_state(bytes.fromhex(v.STATE))
    assert state == wire.State(wire.Mode(0x1001), 1, 129, 3800, 3900, 3700, 1500)
    assert not state.single
    fixed = wire.parse_state(bytes.fromhex(v.STATE_FIXED))
    assert fixed.single and wire.Mode.FIXED_SINGLE in fixed.mode and wire.Mode.WAKE in fixed.mode


def test_damaged_or_foreign_replies_are_not_state():
    good = bytes.fromhex(v.STATE)
    foreign = [
        wire.with_crc(bytes((2,)) + good[1:-2]),
        wire.with_crc(good[:1] + b"\x04" + good[2:-2]),
        wire.with_crc(good[:2] + b"\x1c" + good[3:-2]),
        good[:-1] + bytes((good[-1] ^ 1,)),
        good[:-1],
        good + b"\0",
        bytes(35),
    ]
    assert all(wire.parse_state(data) is None for data in foreign)


def test_point_key_is_blanked():
    fixed = bytes.fromhex(v.STATE_FIXED)
    shown = wire.without_point_key(fixed)
    assert b"ABCD1234" in fixed and b"ABCD1234" not in shown and len(shown) == len(fixed)
    # Without the flag the bytes are no key, and other frames stay as they are.
    for data in (bytes.fromhex(v.STATE), wire.READ_STATE, b"", b"\x01"):
        assert wire.without_point_key(data) == data


def test_levels():
    assert all(app.level(value) == level for value, level in v.LEVELS)
    assert app.level(0) == -9 and app.level(20000) == 5


def test_every_level_is_a_step_of_the_app():
    """Stepping down from the firmest writes the set-point of every level."""
    values = [app.FIRMEST]
    while values[-1] > app.SOFTEST:
        values.append(app.softer(values[-1]))
    levels = range(app.LEVEL_MAX, app.LEVEL_MIN - 1, -1)
    assert values == [app.set_point(level) for level in levels]
    assert [app.level(value) for value in values] == list(levels)
