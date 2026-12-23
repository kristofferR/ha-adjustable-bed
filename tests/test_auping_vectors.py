"""The Auping codec reproduces every frame of Auping Connect 2.4.4 byte for byte."""

import pytest

from custom_components.adjustable_bed.codec import auping as codec
from custom_components.adjustable_bed.profiles import auping as app
from scripts.wire_beds.auping import record
from tests.auping_vectors import LAYOUTS, VECTORS

_SIDES: dict[object, tuple[codec.Side, ...]] = {
    "A": ("left",), "B": ("right",), "AB": ("left", "right"), None: ("left", "right"),
}
_SNORE = {
    "START": codec.ANTI_SNORE, "NUDGE": codec.ANTI_SNORE_NUDGE,
    "LIFT_UP": codec.ANTI_SNORE_LIFT, "LIFT_DOWN": codec.ANTI_SNORE_LOWER,
}


def frames(inputs) -> list[tuple[str, bytes]]:
    kind, sides = inputs["kind"], _SIDES[inputs.get("side")]
    both = len(sides) == 2
    if kind == "alarm":
        seconds = codec.alarm_seconds(inputs["day"], inputs["minutes"], inputs["utc_offset"])
        frame = codec.alarm(seconds + inputs.get("extra", 0))
        return [(codec.ALARM[s], frame if s in sides else codec.ALARM_OFF) for s in codec.SIDES]
    if kind == "alarm_clear":
        return [(codec.ALARM[side], codec.ALARM_OFF) for side in codec.SIDES]
    if kind == "store":
        return [(codec.STORE[side], codec.store(inputs["slot"] + 1, both_sides=both)) for side in sides]
    if kind == "recall":
        frame = codec.recall(inputs["slot"] + 1, both_sides=both)
    elif kind == "snore":
        frame = _SNORE[inputs["command"]]
    elif inputs["direction"] == "STOP":
        frame = codec.STOP
    else:
        motor = inputs.get("motor")
        frame = codec.movement(motor and motor.lower(), up=inputs["direction"] == "UP")
    return [(codec.MOVE[side], frame) for side in sides]


@pytest.mark.parametrize(("action", "inputs", "expected"), VECTORS, ids=[v[0] for v in VECTORS])
def test_every_frame(action, inputs, expected):
    assert [(uuid[:8], frame.hex()) for uuid, frame in frames(inputs)] == list(expected)
    assert all(uuid.endswith("-7570-696e-6743-6f6e6e656374") for uuid, _ in frames(inputs))


@pytest.mark.parametrize(("counts", "expected"), LAYOUTS.items())
def test_layout(counts, expected):
    info = codec.bed_info(record(*counts))
    layout = app.layout(info.bed_type, info.left_motors, info.right_motors)
    two_sided, motors = expected
    assert layout.two_sided is two_sided
    assert layout.motors == {1: ("back",), 2: ("back", "legs"), 3: ("head", "back", "legs")}[motors]
    assert layout.sides == (("left", "right") if two_sided else ("left",))


def test_bed_information():
    data = record(1, 3, 2)
    assert codec.bed_info(data) == codec.BedInfo("SN12345", "1.2.3", 1, 3, 2, 7, 8, "4.5", "6.7")
    # The fields after the motor counts are optional.
    assert codec.bed_info(data[:93]) == codec.BedInfo("SN12345", "1.2.3", 1, 3, 2)
    with pytest.raises(ValueError):
        codec.bed_info(data[:92])


@pytest.mark.parametrize("slot", [0, 4])
def test_there_are_three_presets(slot):
    with pytest.raises(ValueError):
        codec.recall(slot, both_sides=False)
    with pytest.raises(ValueError):
        codec.store(slot, both_sides=True)
