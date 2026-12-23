"""The LowRider key frame: AB, two constants, one action, BA.

``Key`` names LowRider's own actions. Other apps send the same frame with their
own names for the codes, which their profiles hold.
"""

from enum import IntEnum
from typing import Final

SERVICE_FRAGMENT: Final = "ff02"
WRITE: Final = "0000c002-0000-1000-8000-00805f9b34fb"


class Key(IntEnum):
    HEAD_UP = 0x01
    HEAD_DOWN = 0x02
    FOOT_UP = 0x03
    FOOT_DOWN = 0x04
    FLAT = 0x05
    ANTI_SNORE = 0x07
    ZERO_GRAVITY = 0x08
    LOUNGE = 0x09
    MASSAGE_OFF = 0x0E
    MASSAGE_LOW = 0x11
    MASSAGE_MEDIUM = 0x12
    MASSAGE_HIGH = 0x13
    RELEASE_HEAD_UP = 0xC1
    RELEASE = 0xC2


def frame(key: int) -> bytes:
    return bytes((0xAB, 1, 1, key, 0xBA))
