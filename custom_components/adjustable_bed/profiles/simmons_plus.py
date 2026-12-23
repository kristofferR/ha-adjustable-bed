"""SIMMONS+ and SIMMONS HK: Keeson boxes sold by Simmons in China and Hong Kong.

Every key is ``codec/keeson.py``'s ``p2_padded`` frame, but on the FFE5 and FFE0
services instead of the Nordic one.

SIMMONS+ 1.1.0 (10), ``com.keeson.ximengsi``, picks the remote from the account's
region and the Bluetooth name: ``KSBT01C`` is the basic remote and ``KSBT05C`` the
full one, while a Hong Kong account gets the full remote whatever the name is.

SIMMONS HK 1.1.1 (11), ``com.keeson.ximengsi_hk``, sends the same frames to the same
names and reads the same status. It always shows the full remote and only its timing
differs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from ..codec import keeson as codec
from ..const import KEESON_BASE_NOTIFY_SERVICE_UUID, SIMMONS_PLUS_VARIANT_HK
from ..execution import ExecutionCapabilities

NAME_BASIC: Final = "KSBT01C"
NAME_FULL: Final = "KSBT05C"
NAME_PREFIXES: Final = (NAME_BASIC, NAME_FULL)

TRANSPORT: Final = codec.TRANSPORTS["base"]
NOTIFY_SERVICE: Final = KEESON_BASE_NOTIFY_SERVICE_UUID
STATUS_POLL_S: Final = 1.0

# The app sends the zero key when the finger lifts, so this is only a short tap.
TAP_S: Final = 0.1

MOTORS: Final[dict[str, tuple[int, int]]] = {
    "back": (codec.HEAD_UP, codec.HEAD_DOWN),
    "legs": (codec.FOOT_UP, codec.FOOT_DOWN),
}
# SIMMONS+ can hold head and foot together. Each held button repeats its own key,
# never a combined word, and letting go of either one stops both.
EXECUTION: Final = ExecutionCapabilities(
    hold="stream", concurrent=frozenset(f"motor:{motor}" for motor in MOTORS)
)

FLAT: Final = 0x08000000
ZERO_G: Final = 0x1000
MEMORY: Final = 0x10000
TV: Final = 0x4000
READING: Final = 0x2000
ANTI_SNORE: Final = 0x8000
LIGHT: Final = 0x20000
# Pressing a running program's key again stops it.
PROGRAMS: Final[dict[str, tuple[str, int]]] = {
    "lull": ("Lull program", 0x40000000),
    "soothe": ("Post-exercise program", 0x80000000),
}
MASSAGE: Final[dict[str, tuple[str, int]]] = {
    "leg_massage": ("Cycle leg massage level", 0x400),
    "massage_mode": ("Cycle massage mode", 0x04000000),
    "massage_timer": ("Cycle massage timer", 0x200),
}

# Status bytes 5 and 11, and each program's length and phase starts in seconds.
MASSAGE_MODES: Final = {1: "fascia_wave", 2: "microcirculation_wave", 3: "rhythmic_wave"}
PROGRAM_CODES: Final = {1: "lull", 2: "soothe"}
PROGRAM_PHASES: Final[dict[str, tuple[int, tuple[int, ...]]]] = {
    "lull": (885, (0, 120, 480)),
    "soothe": (595, (0, 180, 480)),
}

ALARM_SLOTS: Final = 3
# The app's two effects: lift to Zero G, or lift the head to 15 degrees. The app
# adds foot vibration to the second one's label for some beds; the bytes are the same.
ALARM_EFFECTS: Final = {"zero_g": 0x80, "head_up": 0x90}
_EVERY_DAY: Final = 0x7F
_REPEAT: Final = 0x80


@dataclass(frozen=True, slots=True)
class Remote:
    """One remote screen of an app, with the app's timing."""

    label: str
    full: bool
    execution: ExecutionCapabilities = EXECUTION
    refresh_ms: int = 100
    # Zero keys sent when a motor is let go. Any other key's release is one.
    motor_releases: int = 2
    # The shortest time between the starts of two writes.
    write_gap_ms: int = 0
    # Subscribe and send ``00 B0`` on every bed, also where the app reads no status.
    polls_every_name: bool = False


BASIC: Final = "basic"
FULL: Final = "full"
REMOTES: Final[dict[str, Remote]] = {
    BASIC: Remote("Basic remote (head, foot, Flat and Zero G)", full=False),
    FULL: Remote("Full remote (also presets, programs, massage and light)", full=True),
}
# One write queue, and a second held motor takes over from the first. The app sends
# ``00 B0`` whatever the name is and does not say what it is for.
SIMMONS_HK: Final = Remote(
    "SIMMONS HK",
    full=True,
    execution=ExecutionCapabilities(hold="stream"),
    refresh_ms=200,
    motor_releases=1,
    write_gap_ms=100,
    polls_every_name=True,
)


def app_name(name: object) -> str | None:
    """The Bluetooth name if the apps list it; the match is case-sensitive."""
    if isinstance(name, str) and len(name) > 6 and name.startswith(NAME_PREFIXES):
        return name
    return None


def remote_for_name(name: object) -> str:
    """The remote SIMMONS+ opens for this name outside Hong Kong."""
    return FULL if isinstance(name, str) and name.startswith(NAME_FULL) else BASIC


def selected_remote(variant: str | None, product: str | None, name: object) -> Remote | None:
    """The saved app's remote; SIMMONS+ without an answer goes by the name."""
    if variant == SIMMONS_PLUS_VARIANT_HK:
        return SIMMONS_HK
    return REMOTES.get(product or remote_for_name(name))


def reports_status(name: object) -> bool:
    """Both apps read status only from beds with the full remote's name."""
    return isinstance(name, str) and name.startswith(NAME_FULL)


def alarm_record(hour: int, minute: int, weekdays: Sequence[int], effect: str) -> bytes:
    """One alarm slot; ``weekdays`` counts from Monday, and none means once.

    The app keeps Sunday in bit 0 and sets every day on a one-time alarm.
    """
    days = _REPEAT | sum(1 << (day + 1) % 7 for day in set(weekdays)) if weekdays else _EVERY_DAY
    return bytes((hour, minute, days, ALARM_EFFECTS[effect]))


def alarms(records: Sequence[bytes | None]) -> bytes:
    """The whole alarm table. A slot without an alarm is four zero bytes."""
    return codec.alarm_table(codec.ALARM_WEEKLY, b"".join(record or bytes(4) for record in records))
