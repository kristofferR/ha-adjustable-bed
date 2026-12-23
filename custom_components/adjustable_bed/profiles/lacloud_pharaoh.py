"""라클라우드 파라오 모션케어 1.10, ``com.bodyfriend.pharaohbed``: BODYFRIEND's LACLOUD Pharaoh bed.

Every key is ``codec/keeson.py``'s little-endian ``E6`` frame with a trailing zero,
but the release leaves that zero out. The app has one remote and saves no position.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from ..codec import keeson as codec
from ..const import KEESON_BASE_NOTIFY_SERVICE_UUID

# The app connects to any bed with this in its name, wherever it stands.
NAME_TOKEN: Final = "OKIN"

TRANSPORT: Final = codec.TRANSPORTS["base"]
NOTIFY_SERVICE: Final = KEESON_BASE_NOTIFY_SERVICE_UUID
REFRESH_MS: Final = 120
STOP: Final = codec.frame(codec.RELEASE, header=0xE6)

MOTORS: Final[dict[str, tuple[int, int]]] = {
    "back": (codec.HEAD_UP, codec.HEAD_DOWN),
    "legs": (codec.FOOT_UP, codec.FOOT_DOWN),
    "head": (codec.TILT_UP, codec.TILT_DOWN),
}
FLAT: Final = 0x08000000
ZERO_G: Final = 0x1000
MEMORY: Final = {1: 0x8000, 2: 0x10000}
# The app's four comfort keys: name, word and number of writes.
COMFORT: Final[dict[str, tuple[str, int, int]]] = {
    "breathing_comfort": ("Breathing comfort", 0x40000, 2),
    "stomach_comfort": ("Stomach comfort", 0x04000000, 1),
    "waist_comfort": ("Waist comfort", 0x2000, 1),
    "leg_comfort": ("Leg comfort", 0x4000, 1),
}
COMFORT_REPEAT_MS: Final = 50

ALARM_QUERY: Final = codec.checked(b"\xe1\x80\x03")
# The app answers each clock and alarm report with this.
END_REPORT: Final = codec.checked(b"\xe1\x80\x00")
ALARM_OFF: Final = codec.alarm_table(codec.ALARM_WEEKLY, b"")
WAKE: Final = {"memory_1": 0x10, "memory_2": 0x11}
_EVERY_DAY: Final = 0xFF


def matches_name(name: object) -> bool:
    """The app's case-sensitive rule."""
    return isinstance(name, str) and NAME_TOKEN in name


def key(word: int) -> bytes:
    return codec.frame(word, header=0xE6, side=0)


def clock(now: datetime) -> bytes:
    """Year minus 1900, then month, day and time as they are."""
    return codec.clock_fields(
        (now.year - 1900, now.month, now.day, now.hour, now.minute, now.second)
    )


def alarm(hour: int, minute: int, wake: str) -> bytes:
    """The one alarm, which rings every day and recalls a saved position."""
    return codec.alarm_table(codec.ALARM_WEEKLY, bytes((hour, minute, _EVERY_DAY, WAKE[wake])))


@dataclass(frozen=True, slots=True)
class Alarm:
    hour: int
    minute: int
    enabled: bool
    wake: str


def is_report(data: bytes) -> bool:
    """Whether the bed reports its clock or alarm, which the app acknowledges."""
    return len(data) > 1 and data[0] in (0xE7, 0xED) and codec.checksum(data[:-1]) == data[-1]


def parse_alarm(data: bytes) -> Alarm | None:
    """Read the stored alarm. The app shows every slot but ``10`` as memory B."""
    if data[:1] != b"\xed" or len(data) < 8 or not is_report(data) or data[4] > 59:
        return None
    return Alarm(
        data[3] % 24, data[4], bool(data[5]),
        "memory_1" if data[6] == WAKE["memory_1"] else "memory_2",
    )
