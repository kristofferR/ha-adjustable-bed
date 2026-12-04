"""AxisDrive Bed Control 3.3.6 layouts over Classic Richmat."""

from collections.abc import Mapping
from typing import Final

from ..const import BED_TYPE_RICHMAT_CLASSIC_APPS, CONF_BED_TYPE, CONF_PROTOCOL_VARIANT

APP: Final = "axisdrive"
NAME: Final = "AxisDrive Bed Control"
LAYOUTS: Final = ("6BRM", "A3RM", "B6RM", "D1RM", "U3RM", "WLRM", "Y4RM", "Y6RM", "YFRM", "YGRM")
MANUAL_ALIASES: Final = {"B6RU": "B6RM"}
LONG_PRESS_TICKS: Final = {"WLRM": 33, "Y4RM": 33}


def is_axisdrive(data: Mapping[str, object]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_RICHMAT_CLASSIC_APPS
        and data.get(CONF_PROTOCOL_VARIANT) == APP
    )
