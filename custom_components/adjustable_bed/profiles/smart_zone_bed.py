"""The three explicitly selected Smart Zone Bed receiver models."""

from dataclasses import dataclass
from typing import Final

from ..codec.smart_zone_bed import Channel, SideSelector

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
NOTIFIERS: Final = ("0000ffe2-0000-1000-8000-00805f9b34fb", WRITE)
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
POLL_INTERVAL: Final = 0.4


@dataclass(frozen=True, slots=True)
class Zone:
    key: str
    label: str
    channel: Channel


@dataclass(frozen=True, slots=True)
class Model:
    name: str
    zones: tuple[Zone, ...]
    side_selectors: tuple[SideSelector, SideSelector]

    def memory_target_channel(self, selection: int) -> Channel:
        """Return the one chamber whose memory target the app displays."""
        if len(self.zones) == 2:
            return 0 if selection & 1 else 1
        # FragmentZone6Adj gates by side first, then shows head/foot if
        # either head/foot flag is set. The opposite side shows live pressure.
        head_and_foot = bool(selection & 0x05)
        if selection & 0x03:
            return 0 if head_and_foot else 1
        return 2 if head_and_foot else 3

    def accepts_name(self, name: str | None) -> bool:
        return isinstance(name, str) and name.startswith(self.name)


MODELS: Final = {
    "2ZONE": Model("2ZONE", (Zone("left", "Left", 0), Zone("right", "Right", 1)), ("0", "1")),
    "iZONE": Model(
        "iZONE", (Zone("left_lumbar", "Left lumbar", 0), Zone("right_lumbar", "Right lumbar", 1)),
        ("0", "1"),
    ),
    "6ZONE": Model(
        "6ZONE",
        (
            Zone("left_head_feet", "Left head and foot", 0),
            Zone("left_lumbar", "Left lumbar", 1),
            Zone("right_head_feet", "Right head and foot", 2),
            Zone("right_lumbar", "Right lumbar", 3),
        ),
        ("C0", "C1"),
    ),
}


def is_receiver_name(name: str | None) -> bool:
    return any(model.accepts_name(name) for model in MODELS.values())
