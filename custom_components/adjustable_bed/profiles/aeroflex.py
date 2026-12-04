"""The Aeroflex 1.1.0 app's selected-receiver Richmat RAW route."""

from collections.abc import Mapping
from typing import Final

from ..const import CONF_AEROFLEX_CONFIRMED_ADDRESS, CONF_PRODUCT_TYPE, CONF_SIDE, PAIR_SIDES
from ..execution import ExecutionCapabilities
from ..validators import is_valid_mac_address
from .richmat import RichmatProfile

SCAN_NAME: Final = "6BR"
REFRESH_MS: Final = 70
HOLD_MS: Final = 18_000
MAX_REFRESHES: Final = (HOLD_MS + REFRESH_MS - 1) // REFRESH_MS
# The app tests the countdown at each tick, then cancels one tick after the last dispatch.
HOLD_CEILING_MS: Final = (MAX_REFRESHES + 1) * REFRESH_MS

LAYOUTS: Final = {
    "single": "Single",
    "left": "Double, left receiver",
    "right": "Double, right receiver",
}

AEROFLEX: Final = RichmatProfile(
    key="aeroflex",
    execution=ExecutionCapabilities(hold="stream", max_hold_ms=HOLD_CEILING_MS),
    transports=("n1",),
    framing="nordic",
    codes={
        "head_up": 0x34,
        "head_down": 0x37,
        "feet_up": 0x36,
        "feet_down": 0x41,
        "head_feet_up": 0x38,
        "head_feet_down": 0x39,
    },
    stop=None,
    pace_from_write_start=True,
    motor_repeat_ms=REFRESH_MS,
)


def confirmed_address(data: Mapping[str, object], address: object) -> bool:
    """Require the owner to confirm the exact Bluetooth peer they selected."""
    answer = data.get(CONF_AEROFLEX_CONFIRMED_ADDRESS)
    return (
        isinstance(address, str)
        and is_valid_mac_address(address)
        and isinstance(answer, str)
        and answer.strip().upper() == address.upper()
    )


def layout_choices(data: Mapping[str, object]) -> Mapping[str, str]:
    """Keep a paired receiver's layout bound to its assigned side."""
    side = data.get(CONF_SIDE)
    if isinstance(side, str) and side in PAIR_SIDES:
        return {side: LAYOUTS[side]}
    return LAYOUTS


def valid_layout(data: Mapping[str, object]) -> bool:
    layout = data.get(CONF_PRODUCT_TYPE)
    return isinstance(layout, str) and layout in layout_choices(data)
