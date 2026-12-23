"""Emma Remote Control 1.3.3: the Emma Motion mattress and its two hardware versions."""

from __future__ import annotations

from collections.abc import Container
from dataclasses import dataclass
from typing import Final

from ..codec import emma_motion as wire


@dataclass(frozen=True, slots=True)
class Command:
    characteristic: str
    data: bytes


@dataclass(frozen=True, slots=True)
class Hardware:
    """Where one hardware version takes the commands that differ."""

    name: str
    smart_mode: Command
    reset: Command
    remove_devices: Command


V1: Final = Hardware(
    "V1",
    smart_mode=Command(wire.SMART_MODE_V1, b"\x00"),
    reset=Command(wire.RESET_V1, b"\x00"),
    remove_devices=Command(wire.REMOVE_DEVICES_V1, b"\x00"),
)
V2: Final = Hardware(
    "V2",
    smart_mode=Command(wire.SETUP, b"\x01"),
    reset=Command(wire.SETUP, b"\x55"),
    remove_devices=Command(wire.SETUP, b"\xaa"),
)
_V1_MARKERS: Final = (wire.SMART_MODE_V1, wire.RESET_V1, wire.REMOVE_DEVICES_V1)

# Seconds. The app waits this long before subscribing, and for each write.
SUBSCRIBE_DELAY: Final = 0.8
WRITE_TIMEOUT: Final = 3
# Bounds of this integration; the app has none. A first subscription can pair.
SUBSCRIBE_TIMEOUT: Final = 15
REPORT_TIMEOUT: Final = 5


def hardware(characteristics: Container[str]) -> Hardware:
    """The app tells the versions apart by which characteristics the service has."""
    return V1 if any(uuid in characteristics for uuid in _V1_MARKERS) else V2
