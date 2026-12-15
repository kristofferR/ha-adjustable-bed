"""OKIN motion Bed 1.1 (com.ore.cowayandroid), fixed three-motor remote."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final

from ..alarm import WEEKDAYS
from ..codec import keeson as codec
from ..execution import ExecutionCapabilities
from .keeson import KeesonProfile, Release, encode

MOVES: Final = {
    "back_up": codec.HEAD_UP,
    "back_down": codec.HEAD_DOWN,
    "legs_up": codec.FOOT_UP,
    "legs_down": codec.FOOT_DOWN,
    "head_up": codec.TILT_UP,
    "head_down": codec.TILT_DOWN,
}
REFRESH_MS: Final = 100
SAVE_MS: Final = 7000
ALARM_DELAY_MS: Final = 120
ALARM_WRITES: Final = 2
PROFILE: Final = KeesonProfile(
    key="okin_coway", header=0xE6, side=0, fixed_write=True,
    execution=ExecutionCapabilities(hold="stream", hold_controls=frozenset(MOVES)),
    hold=(1, REFRESH_MS), refresh_ms=REFRESH_MS,
    release=Release(steps=((0, 0), (0, 0))),
    presets={"flat": 0x08000000, "zero_g": 0x1000, "tv": 0x4000},
    memory={1: 0x10000, 2: 0x40000}, memory_slots=2,
    lights=None, massage="none", lumbar=False,
)
PRESETS: Final = {
    "flat": (PROFILE.presets["flat"], "Flat"),
    "zero_g": (PROFILE.presets["zero_g"], "Zero gravity"),
    "tv": (PROFILE.presets["tv"], "Watching"),
}
HELD: Final = {
    **{key: word for key, (word, _) in PRESETS.items() if key != "flat"},
    **{f"memory_{slot}": word for slot, word in PROFILE.memory.items()},
}
WAKE: Final = {
    "none": 0, "tv": 15, "memory_1": 16, "head_up": 19, "foot_up": 27, "memory_2": 17, "zero_g": 13,
}
DAYS: Final = tuple(day[:3] for day in (WEEKDAYS[-1], *WEEKDAYS[:-1]))
QUERY: Final = codec.checked(b"\xe1\x80\x03")
END_REPORT: Final = codec.checked(b"\xe1\x80\x00")
DISABLE: Final = codec.alarm_table(3, bytes(4))


def remote(word: int) -> bytes:
    """The trailing zero is the app's default control model, independent of the layout."""
    return encode(PROFILE, word)


def alarm_frame(
    hour: int, minute: int, days: tuple[str, ...], wake: str, now: datetime,
) -> bytes:
    """Only named days contribute bits, even with numeric days saved by alarm readback."""
    if days:
        week = 0x80 | sum(1 << i for i, name in enumerate(DAYS) if name in days)
    else:
        tomorrow = (hour, minute) <= (now.hour, now.minute)
        week = 1 << ((now.isoweekday() + tomorrow) % 7)
    return codec.alarm_table(3, bytes((hour, minute, week, WAKE[wake])))


@dataclass(frozen=True, slots=True)
class Alarm:
    hour: int
    minute: int
    enabled: bool
    stored_days: tuple[str, ...]
    wake: str | None


def parse_alarm(data: bytes) -> Alarm | None:
    """Only direct 16-byte reports qualify. Every reassembled fragment starts with F4."""
    if len(data) != 16 or not data.startswith(b"\xed\x80\x03"):
        return None
    hour, minute, week, mode = data[3:7]
    stored = tuple(str(i + 1) for i in range(7) if week & 0x80 and week & (1 << i))
    wake = next((name for name, code in WAKE.items() if code and code == mode), None)
    return Alarm(min(hour, 23), min(minute, 59), bool(week), stored, wake)
