"""Smart Zone Bed receivers and the layouts shared by Saatva Solaire and Digital Sleep."""

from dataclasses import dataclass
from typing import Final

from ..codec.smart_zone_bed import Channel, SideSelector, SolaireStream, StatusStream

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


SOLAIRE_PREFIX: Final = "FAP"


@dataclass(frozen=True, slots=True)
class PumpProfile:
    notifiers: tuple[str, ...]
    stream: type[StatusStream] | type[SolaireStream]
    receiver_error: str
    gatt_error: str
    min_characteristics: int = 0
    subscribe_retry: float | None = None


SMART_ZONE: Final = PumpProfile(
    NOTIFIERS, StatusStream, "smart_zone_bed_receiver", "smart_zone_bed_gatt",
)
SOLAIRE: Final = PumpProfile(
    (WRITE,), SolaireStream, "solaire_receiver", "solaire_gatt",
    min_characteristics=4, subscribe_retry=0.1,
)


@dataclass(frozen=True, slots=True)
class SolaireLayout:
    label: str
    zones: tuple[Zone, ...]


_SINGLE = (Zone("single", "Mattress", 0),)
_DUAL = (Zone("side_1", "Side 1", 1), Zone("side_2", "Side 2", 0))
SOLAIRE_LAYOUTS: Final = {
    "single_full": SolaireLayout("Single · Full", _SINGLE),
    "single_twin_xl": SolaireLayout("Single · Twin XL", _SINGLE),
    "single_twin": SolaireLayout("Single · Twin", _SINGLE),
    "single_queen": SolaireLayout("Single · Queen", _SINGLE),
    "dual_cking": SolaireLayout("Dual · CKing", _DUAL),
    "dual_king": SolaireLayout("Dual · King", _DUAL),
    "dual_queen": SolaireLayout("Dual · Queen", _DUAL),
}


def solaire_name(name: str | None) -> bool:
    return isinstance(name, str) and name.startswith(SOLAIRE_PREFIX) and len(name) > len(SOLAIRE_PREFIX)


def is_receiver_name(name: str | None) -> bool:
    return solaire_name(name) or any(model.accepts_name(name) for model in MODELS.values())
