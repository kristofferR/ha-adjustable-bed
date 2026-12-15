"""Independent Adaptiq Sleep 1.2.0 destinations and little-endian values."""

import json
from pathlib import Path

import pytest

from custom_components.adjustable_bed.codec import adaptiq as wire
from custom_components.adjustable_bed.profiles import adaptiq as app

ROOT = Path(__file__).parent / "fixtures/adaptiq"
VECTORS = json.loads((ROOT / "vectors.json").read_text())


@pytest.mark.parametrize(("args", "uuid", "payload"), VECTORS)
def test_gatt_value(args, uuid, payload):
    value = args["value"]
    match args["kind"]:
        case "cell":
            actual = wire.target(args["selector"], value)
        case "profile":
            actual = wire.slot(args["selector"].lower(), tuple(value))
        case "mode":
            label = {
                "NONE": "off",
                "CALM_BREATHING": "breathing_2",
                "BALANCED_BREATHING": "breathing_1",
                "RELAX": "relax",
                "ROCKING": "gentle_sway",
            }[value]
            actual = wire.play(app.MODES.index(label), args["current"])
        case "minutes":
            actual = wire.duration(value)
        case "detect":
            actual = wire.detection(value)
        case "intensity":
            actual = wire.intensity(value)
        case _:
            pytest.fail("Missing vector handler")
    assert (actual.uuid, actual.data.hex()) == (uuid, payload)


def test_binary_feedback_boundaries():
    assert wire.read(wire.MODE, b"\xff") == -1
    assert wire.read(wire.RESULT, b"\xfe") == -2
    assert wire.read(wire.PLAY, b"\x01") is None
    assert wire.read(wire.DETECTION, b"\x01") is True
    assert wire.read(wire.ACTIVE, b"\x02") is False
    assert wire.read(wire.ERRORS, b"\xff" * 8) == -1
    assert wire.read(wire.WARNINGS, b"\xff" * 7) is None
    assert wire.read(wire.SERIAL, b" A\xe9\0trailer") == "Aé"
    assert wire.read(wire.FIRMWARE, b" 1+0.0+0\0abc") == "1.0"
    assert wire.read(wire.TARGET[0], bytes.fromhex("0000803f00")) == 1.0
    assert wire.read(wire.TARGET[0], bytes.fromhex("0000807f")) is None
    assert wire.read(wire.SLOTS["side"], bytes(19)) == (0.0,) * 5
    assert wire.read(wire.SLOTS["side"], bytes(21)) == (0.0,) * 5


def test_weight_and_posture_calculations():
    assert app.Position(app.base_levels("hourglass", 50), "side").levels == (0.3, 0, 0.8, 0.3, 0.3)
    assert app.Position(app.base_levels("oval", 69), "belly").levels == (0.4, 0.4, 0.8, 0.8, 0.3)
    assert app.Position(app.base_levels("square", 70), "back").levels == (0.6, 0.6, 0.6, 0.6, 0.5)
    assert app.Position(app.base_levels("v_type", 100), "back").levels == (0.8, 0.6, 0.7, 0.8, 0.8)
    assert app.Position(app.base_levels("a_type", 80), "side", 1, (0, -9, 0, 0, 8)).levels == (
        0.6,
        0,
        1,
        0.7,
        1,
    )
    assert app.base_levels("undefined", 2147483647) == (5,) * 5
    assert app.snap(0.25, app.INTENSITIES) == 0
    assert app.snap(0.75, app.INTENSITIES) == 0.5
