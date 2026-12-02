"""SHUS 1.0.1 guest route and manually selected app layouts."""

from enum import StrEnum
from typing import Final

from ..codec.shus import Mode


class Layout(StrEnum):
    HEAT = "shus_heat"
    ONE = "shus_one"
    TWO = "shus_two"
    THREE = "shus_three"

    @property
    def sectional(self) -> bool:
        return self in (Layout.TWO, Layout.THREE)


LAYOUTS: Final = {
    Layout.HEAT: "Heat and settings only",
    Layout.ONE: "ONE (left and right firmness)",
    Layout.TWO: "TWO (body and waist firmness)",
    Layout.THREE: "THREE (body firmness and traction)",
}

MODES: Final = {
    "off": Mode.OFF,
    "anti_snore": Mode.ANTI_SNORE,
    "child": Mode.CHILD,
    "pregnancy": Mode.PREGNANCY,
}

HEAT_LEVELS: Final = range(6)
BODY_LEVELS: Final = range(5, 101, 5)
WAIST_LEVELS: Final = range(5, 161, 5)
TRACTION_START: Final = 160
TRACTION_END: Final = (5, 10)

CLOCK_DELAY: Final = 1.0
HEARTBEAT_START: Final = 0.01
HEARTBEAT_INTERVAL: Final = 5.0
FEEDBACK_WAIT: Final = 5.0
FEEDBACK_MAX_AGE: Final = 10.0
WRITE_TIMEOUT: Final = 4.0

GAUGE_TARGETS: Final = range(30, 86, 5)
GAUGE_INTERVAL: Final = 1.0
GAUGE_TICKS: Final = 130
GAUGE_START: Final = 100
GAUGE_STAGES: Final = ((98, 127, 20), (20, 25, 80), (80, 85, 30), (30, 35, None))
