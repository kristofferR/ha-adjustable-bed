"""ErgoGuest A142 remote keys and gesture timings."""

from typing import Final

from ..codec.sleep_assistant import aa_key, serial_identity
from .ergosportive import SENSOR_LAYOUTS, SensorLayout

WORDS: Final = {
    "head_up": 0x1,
    "head_down": 0x2,
    "feet_up": 0x4,
    "feet_down": 0x8,
    "zero_g": 0x1000,
    "massage_timer": 0x200,
    "massage_all": 0x100,
    "massage_head_up": 0x800,
    "massage_head_down": 0x800000,
    "massage_foot_up": 0x400,
    "massage_foot_down": 0x1000000,
    "massage_header": 0x800,
    "massage_footer": 0x400,
    "tv": 0x4000,
    "anti_snore": 0x8000,
    "light": 0x20000,
    "flat": 0x8000000,
    "inquiry": 0,
    "release": 0,
}
MOTORS: Final = ("head_up", "head_down", "feet_up", "feet_down")
REFRESH_MS: Final = 100
MOTOR_RELEASE_MS: Final = 300
TOUCH_RELEASE_MS: Final = 500
INQUIRY_MS: Final = (300, 500, 700)
# The identity follows a successful subscription after this pause.
IDENTITY_DELAY_MS: Final = 100


# The app's live sleep page, chosen from the guest account's bed: one sleeper
# (a single bed, or a guest's own side) parses the sensor's single-sleeper
# frames; two sleepers parse each side's frames. They are ErgoSportive's
# NewDSP single and OldDSP double layouts, byte for byte.
SENSORS: Final = {
    "remote_only": "No sleep sensor",
    "new_dsp_single": "One sleeper",
    "old_dsp_double": "Two sleepers",
}


def sensor_layout(key: object) -> SensorLayout:
    return SENSOR_LAYOUTS[key if isinstance(key, str) and key in SENSORS else "remote_only"]


def frame(action: str) -> bytes:
    return aa_key(WORDS[action])


def identity(name: str | None) -> bytes | None:
    """Return the identity frame for a receiver whose Bluetooth name is its bed ID.

    The app scans until a receiver's Bluetooth name equals its bed ID and sends
    the ID's last eight characters, which must be decimal digits. It cannot
    build the frame from any other name, so none gets one here either.
    """
    try:
        return serial_identity((name or "")[-8:])
    except ValueError:
        return None
