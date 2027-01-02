"""Massage Mattress 1.0.1. The name's L, R or N marker is just a label."""

from typing import Final

NAME: Final = "Massage_Mat_"
PROGRAMS: Final = {
    1: "Lower body",
    2: "Back",
    3: "Sleep",
    4: "Full body",
    5: "Stretch",
    6: "Wave",
    7: "Support",
    8: "Twist",
}
INTENSITIES: Final = (1, 2, 3)
TIMER_MINUTES: Final = {1: 10, 2: 20, 3: 30}


def has_identity(name: object) -> bool:
    """The app uses this receiver's entire manufacturer record as its stable ID."""
    return isinstance(name, str) and NAME in name
