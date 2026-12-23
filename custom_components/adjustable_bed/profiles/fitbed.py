"""FitBed: mattress types, modes, firmness steps and the body profile."""

from __future__ import annotations

from typing import Final

# The app learns the type from its account service. The Bluetooth name suggests it.
# Either half of a double mattress controls both, so FL1 and FR1 need no choice.
TYPES: Final = {
    "single": "Single mattress (name starts with FS1)",
    "double": "Double mattress (name starts with FL1 or FR1)",
}
PREFIXES: Final = {"FS1": "single", "FL1": "double", "FR1": "double"}
SIDES: Final = {"left": 0, "right": 1, "both": 2}

# Mode reports count from 1; 5 is off.
MODES: Final = ("adaptive", "custom", "manual", "flat")
MODE_OFF: Final = 5
SPEEDS: Final = ("slow", "moderate", "fast")
POSTURES: Final = ("back", "left_side", "right_side")

# Low nibble 3 asks for one step, and 0 for the recommended firmness.
MANUAL_STEP: Final = 0x33
MANUAL_SELECT: Final = (0x32, MANUAL_STEP)
CUSTOM_SELECT: Final = (0, 4)
RECOMMENDED: Final = 0x1E
# Key, name, step byte, the zone's shift in the limit byte and its limit value.
STEPS: Final = (
    ("head_down", "Lower head, raise shoulder", 0x00, 2, 1),
    ("head_up", "Raise head, lower shoulder", 0x01, 2, 2),
    ("back_up", "Raise back and waist, lower hip", 0x10, 4, 1),
    ("back_down", "Lower back and waist, raise hip", 0x11, 4, 2),
    ("legs_up", "Increase leg pressure", 0x20, 6, 1),
    ("legs_down", "Decrease leg pressure", 0x21, 6, 2),
)

# Seconds.
MODE_DELAY: Final = 0.2
STEP_DELAY: Final = 0.01
SPEED_WAIT: Final = 1
SPEED_ATTEMPTS: Final = 5
CHECK_WAIT: Final = 1.5
CHECK_ATTEMPTS: Final = 6
VERSION_WAIT: Final = 2
EMPTY_CHECK_WAIT: Final = 130
LOAD_CHECK_WAIT: Final = 130
SENSORS_WAIT: Final = 10
LEVEL_WAIT: Final = 60
CAPTURE_WAIT: Final = 10
ROW_INTERVAL: Final = 0.2
UPLOAD_WAIT: Final = 5
RECORD_WAIT: Final = 5
RECORD_STEP: Final = 3

LEVELS: Final = ("high", "medium", "low")
FEELS: Final = ("firm", "medium", "soft")
# Bit 7 first. The app also lists ankylosing spondylitis, but never sends it.
CONDITIONS: Final = (
    "cervical_spondylosis",
    "left_shoulder_periarthritis",
    "right_shoulder_periarthritis",
    "lumbar_pain",
    "lumbar_muscle_strain",
    "lumbar_disc_herniation",
    "left_rib_pain",
    "right_rib_pain",
)
SHIRTS: Final = ("xxs", "xs", "s", "m", "l", "xl", "xxl", "xxxl", "xxxxl")


def advertised(name: str | None) -> str | None:
    return PREFIXES.get((name or "")[:3])


def pillow(height: str, firmness: str) -> int:
    return LEVELS.index(height) * 3 + FEELS.index(firmness)


def preference(shoulder: str, waist: str, leg: str) -> int:
    """Firm, medium and soft count from 1 here."""
    return sum(
        (FEELS.index(feel) + 1) * weight
        for feel, weight in zip((shoulder, waist, leg), (9, 3, 1), strict=True)
    )


def condition_bits(selected: list[str]) -> int:
    return sum(0x80 >> CONDITIONS.index(name) for name in selected)
