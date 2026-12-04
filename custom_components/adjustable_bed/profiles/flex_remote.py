"""DewertOkin Flex Remote 2.1 (19), shared key map for K0 and K1."""

from typing import Final

from ..codec import okin_nframe
from ..const import OKIN_SMART_REMOTE_CSS_SERVICE_UUID
from ..execution import ExecutionCapabilities

KEY_SERVICE: Final = okin_nframe.SERVICE_UUID
KEY_WRITE: Final = okin_nframe.WRITE_UUID
KEY_NOTIFY: Final = okin_nframe.STATUS_UUID
K1_MARKER: Final = okin_nframe.REVISION_SELECTOR_UUID
CSS_SERVICE: Final = OKIN_SMART_REMOTE_CSS_SERVICE_UUID
CSS_WRITE: Final = okin_nframe.SETTINGS_WRITE_UUID
CSS_NOTIFY: Final = okin_nframe.SETTINGS_NOTIFY_UUID
CSS_RANGE_REQUEST: Final = okin_nframe.SETTINGS_INIT
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"

REFRESH_MS: Final = 90
RELEASE_TICKS: Final = 10
MOVEMENT: Final = {
    "back_up": 0x01,
    "back_down": 0x02,
    "legs_up": 0x04,
    "legs_down": 0x08,
    "combined_up": 0x55,
    "combined_down": 0xAA,
}
CONCURRENT_MOTORS: Final = frozenset({"back", "legs"})
CONCURRENT_CONTROLS: Final = frozenset(
    key for key in MOVEMENT if key.partition("_")[0] in CONCURRENT_MOTORS
)
EXECUTION: Final = ExecutionCapabilities(
    hold="stream", concurrent=frozenset(f"motor:{motor}" for motor in CONCURRENT_MOTORS),
)
ACCESSORIES: Final = {
    "outlet": 0x00000200,
    "lock": 0x08000000,
    "light": 0x00020000,
}
INFO_ROLES: Final = {
    f"0000{short}-0000-1000-8000-00805f9b34fb": role
    for short, role in (
        ("2a29", "manufacturer"), ("2a24", "model"), ("2a25", "serial"),
        ("2a27", "hardware"), ("2a26", "firmware"), ("2a28", "software"),
    )
}
INDICATORS: Final = {"lock": 0x04000000, "outlet": 0x00000200, "light": 0x00020000}


def key_frame(mask: int, *, k1: bool) -> bytes:
    """Encode the held mask or zero release using the live link's mode."""
    return okin_nframe.frame(mask) if k1 else okin_nframe.gateway_frame(mask)
