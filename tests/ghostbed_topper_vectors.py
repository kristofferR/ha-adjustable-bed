"""Frozen GhostBed - Massage Topper 1.0.3 frames and replies, from the accepted report."""

from datetime import UTC, datetime

from custom_components.adjustable_bed.codec import ghostbed_topper as wire
from custom_components.adjustable_bed.codec.ghostbed_topper import Key, Status

KEYS = {
    Key.OFF: "5198000100010100",
    Key.ON: "5198000100010101",
    Key.PAUSE: "5198000100010102",
    Key.VIBRATION: "5198000100010103",
    Key.HEATING: "5198000100010104",
    Key.STRETCH: "5198000100010105",
    Key.SLEEP: "5198000100010106",
    Key.WAVE: "5198000100010107",
    Key.MEDITATE: "5198000100010108",
    Key.SHOULDER_BACK: "5198000100010109",
    Key.LEGS: "519800010001010a",
    Key.THIGH_LUMBAR: "519800010001010b",
    Key.TIMER: "519800010001010c",
    Key.INTENSITY: "519800010001010d",
}
STATUS = "51980001000000"
START = "5198000100050702010403040001"
FRAMES = (
    (wire.STATUS, STATUS),
    *((wire.key(key), frame) for key, frame in KEYS.items()),
    (wire.start(2, True, 4, 3, 4), START),
    (wire.start(0, False, 7, 1, 6), "5198000100050700000701060001"),
    (wire.clock(datetime(2026, 12, 23, 14, 5, 9, tzinfo=UTC)), "51980001000407ea070c170e0509"),
    (wire.clock(datetime(2027, 1, 1, 0, 0, 59, tzinfo=UTC)), "51980001000407eb07010100003b"),
)
REPLIES = (
    ("5198000100000b0000bc4102010403040001", Status(2, True, 4, 3, 4, False, True, 23.5)),
    ("5198000100010b0000bc4100000201020101", Status(0, False, 2, 1, 2, True, True, 23.5)),
    (START, Status(2, True, 4, 3, 4, False, True)),
    # The clock and history replies hold no settings. Seven bytes hold nothing.
    ("5198000100040101", None),
    ("5198000100020403002100", None),
    ("5198000100030101", None),
    (STATUS, None),
    # Cut off inside the settings, and a temperature that is no number.
    ("5198000100000b0000bc41020104030400", None),
    ("51980001000507020104030400", None),
    ("5198000100000b0000c07f02010403040001", Status(2, True, 4, 3, 4, False, True)),
)
