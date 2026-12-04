"""Ordinary controls and live GATT roles of Vispring Remote 2.1."""

from typing import Final

from ..codec import okin_nframe
from ..const import OKIN_SMART_REMOTE_CSS_SERVICE_UUID

SERVICE: Final = okin_nframe.SERVICE_UUID
KEY_WRITE: Final = okin_nframe.WRITE_UUID
LED_NOTIFY: Final = okin_nframe.STATUS_UUID
PLAIN_SELECTOR: Final = okin_nframe.REVISION_SELECTOR_UUID
CSS_SERVICE: Final = OKIN_SMART_REMOTE_CSS_SERVICE_UUID
CSS_WRITE: Final = okin_nframe.SETTINGS_WRITE_UUID
CSS_NOTIFY: Final = okin_nframe.SETTINGS_NOTIFY_UUID
CSS_REQUEST: Final = okin_nframe.SETTINGS_INIT
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
DIS_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
# The app looks for its internal Range key first, then the standard DIS fields.
DIS_ORDER: Final = (
    "ffffffff-ffff-ffff-ffff-ffffffffffff",
    *(f"0000{value}-0000-1000-8000-00805f9b34fb" for value in (
        "2a29", "2a24", "2a25", "2a27", "2a26", "2a28",
    )),
)

REFRESH_MS: Final = 90
RELEASE_TICKS: Final = 10  # After a timer tick observes the active bitmap.
MOVEMENT: Final = {
    "back_up": 0x01, "back_down": 0x02, "legs_up": 0x04, "legs_down": 0x08,
    "combined_up": 0x55, "combined_down": 0xAA,
}
ACCESSORIES: Final = {
    "socket": ("Press socket button", 0x0200),
    "lock": ("Press lock button", 0x08000000),
    "light": ("Press light button", 0x00020000),
}
