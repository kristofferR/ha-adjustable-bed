"""Every direct HEKA 4.0.9 literal, including the individual program steps."""

from datetime import datetime

import pytest

from custom_components.adjustable_bed.codec import aidi
from custom_components.adjustable_bed.codec import heka as wire
from custom_components.adjustable_bed.codec import heka_report as report
from tests.heka_vectors import VECTORS

_FIXED = {
    "stop": "stop",
    "flat": "flat",
    "save": "save_1",
    "recall": "memory_1",
    "sleep": "sleep_aid",
}
_OPS = {
    "version": wire.VERSION,
    "activation": wire.ACTIVATION,
    "modeRead": wire.MODE,
    "startRead": wire.WORK,
    "startWrite": wire.WORK,
    "waistRead": wire.WAIST,
    "waistWrite": wire.WAIST,
    "mode": wire.SCENE,
    "profile": wire.PROFILE,
    "bmi": wire.CHILD,
    "v7": wire.INITIALIZE,
    "columnRead": wire.COLUMN,
    "columnWrite": wire.COLUMN,
    "lumbarWrite": wire.LUMBAR,
    "tempSet": wire.TEMPERATURE,
    "level": wire.LEVEL,
    "levelDone": wire.LEVEL_DONE,
    "emptyCheck": wire.OCCUPANCY,
    "emptyReply": wire.PRESENCE,
    "pumpInfo": wire.PUMP,
    "upload": wire.UPLOAD,
    "lie": wire.POSTURE,
    "stable": wire.STABLE,
    "mismatch": wire.MISMATCH,
    "moving": wire.MOVING,
    "confirm": wire.CONFIRM,
    "exitBed": wire.LEFT_BED,
    "adjust": wire.ADJUSTING,
    "adjustDone": wire.ADJUSTED,
    "lumbarRead": wire.LUMBAR,
    "weights": wire.WEIGHTS,
    "temperature": wire.STATUS,
}
_WRITE = {
    "mode",
    "startWrite",
    "profile",
    "lumbarWrite",
    "columnWrite",
    "waistWrite",
    "emptyReply",
    "levelDone",
    "adjust",
    "adjustDone",
    "moving",
    "stable",
    "mismatch",
    "exitBed",
}


@pytest.mark.parametrize(("name", "args", "expected"), VECTORS)
def test_command(name: str, args: tuple[int, ...], expected: str) -> None:
    if name in _FIXED:
        actual = aidi.fixed(_FIXED[name])
    elif name in ("leg", "back", "frequency"):
        actual = aidi.massage_level("legs" if name == "leg" else name, args[0])
    elif name == "poll":
        actual = aidi.query()
    elif name == "angle":
        actual = aidi.target(args[0], 100, args[1])
    elif name == "massage":
        actual = aidi.massage(*args)
    elif name == "clock":
        actual = report.clock(datetime(*args))
    elif name == "page":
        actual = report.page(args[0])
    elif name in ("readClock", "bounds", "erase", "stream"):
        actual = report.frame({"readClock": 1, "bounds": 3, "erase": 5, "stream": 6}[name], *args)
    else:
        if name in _WRITE:
            args = (1, *args)
        elif name == "startRead":
            args = (0, *args)
        elif name == "tempSet":
            args *= 2
        actual = wire.frame(_OPS[name], *args)
    assert actual.hex() == expected
