"""BedFlex ``uk.njsn.Sleepmotion`` 1.0 (7), an iPhone app with nine keys.

Every key is the classic ``6E 01 00 code sum8`` frame. A tap sends it once: the app
neither repeats a key nor sends anything when it is let go, and it reads nothing back.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from ..codec.richmat import TRANSPORTS
from .richmat import RichmatProfile

SERVICE_UUID: Final = TRANSPORTS["w1"].service_uuid
"""The app lists every named device that advertises this service."""
WRITE_UUID: Final = TRANSPORTS["w1"].write_uuid

PROFILE: Final = RichmatProfile(
    key="bedflex",
    transports=("w1",),
    codes=MappingProxyType(
        {
            "head_up": 0x24,
            "head_down": 0x25,
            "feet_up": 0x26,
            "feet_down": 0x27,
            "flat": 0x31,
            # The app draws this as zero gravity. Every other app on this codec recalls
            # zero gravity with 45 and saves it with 66.
            "save_zero_g": 0x66,
        }
    ),
    # The app only recalls. It has no key that saves a memory.
    memory=((0x2E, 0x2B), (0x2F, 0x2C), (0x30, 0x2D)),
    stop=None,
)
