"""iCtrl X1 wire literals, selection and callback boundaries."""

import pytest

from custom_components.adjustable_bed.codec import ictrl_x1 as codec
from custom_components.adjustable_bed.profiles.ictrl_x1 import (
    LAYOUTS,
    PRIMARY_KEYS,
    PROFILES,
    select_layout,
)
from tests.ictrl_x1_vectors import (
    B1_ENTRIES,
    B1_MEMORIES,
    B1_WRITES,
    DIRECTIONS,
    K1_MEMORIES,
    K1_WRITES,
    MEMORIES,
    QUERY,
    STOP,
)
from tests.ictrl_x1_vectors import LAYOUTS as CASES


def test_control_literals() -> None:
    assert codec.QUERY.hex() == QUERY
    assert codec.STOP.hex() == STOP
    assert {k: codec.movement(k).hex() for k in codec.DIRECTIONS} == DIRECTIONS
    for position, recall in MEMORIES.values():
        assert codec.target(bytes.fromhex(position)).hex() == recall
    with pytest.raises(ValueError):
        codec.target(bytes(3))


@pytest.mark.parametrize("number", CASES)
def test_entry_and_home(number: int) -> None:
    rx, motors, home = CASES[number]
    layout = select_layout(bytes.fromhex(rx), None)
    assert layout == LAYOUTS[number]
    assert layout.motors == motors
    assert layout.slots == (4 if number < 10 else 0)
    assert (codec.target(layout.home).hex() if layout.home else None) == home


def test_entry_retains_prior_selection_only_for_other_message_types() -> None:
    prior = select_layout(bytes.fromhex("000e00ffffffffff00"), None)
    assert select_layout(bytes.fromhex("0001"), prior) == LAYOUTS[30]
    assert select_layout(bytes.fromhex("000e00ffffff000fff"), LAYOUTS[20]) == LAYOUTS[2]
    assert select_layout(bytes.fromhex("000e00ffff00ff00ff"), None) == LAYOUTS[4]
    for short in (b"", b"\xff", b"\x00\x0e\x00\x00"):
        assert select_layout(short, prior) is None
        assert codec.snapshot(short) is None


@pytest.mark.parametrize("marker,prefix,suffix", [
    ("ff0501aafaffa4", True, True),
    ("ff0501aafaee93", True, False),
    ("ff0501aafaeea8", False, True),
])
def test_completion(marker: str, prefix: bool, suffix: bool) -> None:
    value = bytes.fromhex(marker)
    assert codec.restores_controls(value + bytes(13)) is prefix
    assert codec.restores_controls(bytes(12) + value) is suffix
    assert not codec.restores_controls(bytes(13) + value)
    assert not codec.restores_controls(b"")
    assert codec.restores_controls(b"\x01")


@pytest.mark.parametrize("app,action,expected", [
    *(("ictrl_k1", k, v) for k, v in K1_WRITES.items()),
    *(("ictrl_b1", k, v) for k, v in B1_WRITES.items()),
])
def test_app_command_vectors(app: str, action: str, expected: str) -> None:
    """K1 commands 1–23 and B1 commands 1–24, including each editor entry."""
    b1 = app == "ictrl_b1"
    kind, _, index = action.partition("_")
    if kind in ("entry", "settings", "empty", "edit"):
        frame = codec.QUERY
    elif kind == "stop":
        frame = codec.STOP
    elif kind == "home":
        number = int(index)
        entry = B1_ENTRIES[number] if b1 else CASES[number][0]
        layout = select_layout(bytes.fromhex(entry), None, PROFILES[app])
        assert layout and layout.number == number and layout.home
        frame = codec.target(layout.home)
    elif kind == "recall":
        position, _ = (B1_MEMORIES if b1 else K1_MEMORIES)[int(index)]
        captured = codec.snapshot(bytes.fromhex(("ff0e00" if b1 else "000e00") + position))
        assert captured
        frame = codec.target(captured)
    else:
        frame = codec.movement(PRIMARY_KEYS.get(action, action))
    assert frame.hex() == expected
