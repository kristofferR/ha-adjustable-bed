"""Ortho Falcon and Ortho Titan app profiles over the Keeson codec."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from ..codec import keeson as codec
from ..codec.keeson import FalconReportMode
from .keeson import ORTHO_FALCON, ORTHO_FALCON_102, ORTHO_TITAN, ORTHO_TITAN_10, KeesonProfile

SCAN_NAME: Final = "OKIN-BLE"
REFRESH_MS: Final = 100
PRESET_LIMIT_MS: Final = 6000
ALARM_DELAY_MS: Final = 100
ALARM_CLEAR_WRITES: Final = 2
MASSAGE_WAKE: Final = 9
ACCESSORIES: Final = {
    "light_toggle": 0x00020000,
    "massage_toggle": 0x00000100,
    "massage_timer_step": 0x00000200,
    "massage_foot_up": 0x00000400,
    "massage_foot_down": 0x01000000,
    "massage_head_up": 0x00000800,
    "massage_head_down": 0x00800000,
    "massage_wave_next": 0x00400000,
    "massage_wave_previous": 0x10000000,
}


@dataclass(frozen=True, slots=True)
class FalconProfile:
    wire: KeesonProfile
    version: str
    report_mode: FalconReportMode
    wave_word: int | None = None

    @property
    def motor_count(self) -> int:
        return 3 if self.wire.lumbar else 2

    @property
    def held_presets(self) -> dict[str, int]:
        return {
            **{label: word for label, word in self.wire.presets.items() if label != "flat"},
            **{f"memory_{slot}": word for slot, word in self.wire.memory.items()},
        }


PROFILES: Final = {
    ORTHO_FALCON.key: FalconProfile(ORTHO_FALCON, "1.0 (1)", FalconReportMode.SPLIT),
    ORTHO_FALCON_102.key: FalconProfile(ORTHO_FALCON_102, "1.0.2 (3)", FalconReportMode.COMPLETE_OR_SPLIT),
    ORTHO_TITAN.key: FalconProfile(
        ORTHO_TITAN, "1.0.2 (4)", FalconReportMode.COMPLETE_OR_SPLIT, wave_word=0x10000000,
    ),
    ORTHO_TITAN_10.key: FalconProfile(
        ORTHO_TITAN_10, "1.0 (1)", FalconReportMode.REPEATED_PREFIX, wave_word=0x10000000,
    ),
}


def alarm_frame(now: datetime, *, enabled: bool, hour: int, minute: int) -> bytes:
    """Set one massage alarm on the next local occurrence, or clear it."""
    if not enabled:
        return codec.alarm_table(3, bytes(4))
    day = (now.isoweekday() + int((now.hour, now.minute) >= (hour, minute))) % 7
    return codec.alarm_table(3, bytes((hour, minute, 1 << day, MASSAGE_WAKE)))
