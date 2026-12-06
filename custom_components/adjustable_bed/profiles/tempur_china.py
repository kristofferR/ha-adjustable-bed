"""Direct Bluetooth controls from Tempur China 2.0.3 (9)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from ..codec import keeson as codec
from ..execution import ExecutionCapabilities

NAME_FRAGMENT: Final = "BASE-I"
CLOCK_STARTUP_DELAY_S: Final = 0.3
FLAT_REPEAT_DELAY_S: Final = 120
MOVES: Final = {
    "back_up": codec.HEAD_UP,
    "back_down": codec.HEAD_DOWN,
    "legs_up": codec.FOOT_UP,
    "legs_down": codec.FOOT_DOWN,
}
EXECUTION: Final = ExecutionCapabilities(hold="stream", hold_controls=frozenset(MOVES))
PRESETS: Final = {
    "flat": (0x08000000, "Flat"),
    "zero_g": (0x00001000, "Zero gravity"),
    "tv": (0x00004000, "TV"),
    "spa": (0x40000000, "Spa"),
    "anti_snore": (0x00008000, "Anti-snore"),
}
MEMORY: Final = 0x00010000
MASSAGE_BUTTONS: Final = {
    "head_massage": (0x00000800, "Head massage"),
    "foot_massage": (0x00000400, "Foot massage"),
    "massage_timer": (0x00000200, "Massage timer"),
}
LIGHT: Final = 0x00020000


def matches_device_name(name: str | None) -> bool:
    """Mirror the Android device-name list filter, a shared candidate hint."""
    return name is not None and NAME_FRAGMENT in name.upper()


def release_frame() -> bytes:
    """Encode the seven-byte neutral emitted when a direction is released."""
    return codec.p2(0, "p2_padded")


# Bed alarms: the app writes its first three alarms as one ED 80 03 table. Each
# record is hour, minute, a day byte and an effect: zero gravity or TV, each
# optionally with foot vibration.
ALARM_SLOTS: Final = 3
ALARM_WAKE_ACTIONS: Final = ("zero_g", "tv")
ALARM_EFFECTS: Final = {
    ("zero_g", False): 0x10,
    ("zero_g", True): 0x12,
    ("tv", False): 0x30,
    ("tv", True): 0x32,
}


@dataclass(frozen=True, slots=True)
class Alarm:
    hour: int
    minute: int
    # Monday is 0. Empty is a one-time alarm.
    weekdays: tuple[int, ...]
    wake_action: str
    vibration: bool

    def record(self) -> bytes:
        """The app's four bytes: its day byte is the repeat flag, then Sunday to Saturday.

        A one-time alarm sends every day with the repeat flag clear.
        """
        days = self.weekdays or range(7)
        # The app's cron numbers days from Sunday (1) to Saturday (7); day N sets bit 7 - N.
        bits = sum(1 << (7 - ((day + 1) % 7 + 1)) for day in set(days))
        flags = (0x80 if self.weekdays else 0) | bits
        return bytes((self.hour, self.minute, flags, ALARM_EFFECTS[(self.wake_action, self.vibration)]))


def alarm_table(alarms: Sequence[Alarm | None]) -> bytes:
    """Encode the whole three-slot table; an empty or disabled slot is four zeros."""
    return codec.alarm_table(3, b"".join(bytes(4) if a is None else a.record() for a in alarms))
