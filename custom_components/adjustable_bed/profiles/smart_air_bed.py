"""Smart Air Bed 1.0.4 platform names, chamber routing and pressure scales."""

from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Final

from ..codec.smart_air_bed import Scale
from ..codec.smart_zone_bed import Channel

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

SERVICE_PARTS: Final = ("ffe0", "49535343")
MAX_AGE: Final = 5.0
POLL: Final = 0.5
WATCHDOG: Final = 4.0
SILENCE: Final = 8.0
RETRY: Final = 0.4
SPACING: Final = 0.3
SAVE_INTERVAL: Final = 0.35
RECOGNITION: Final = 0.5
EXIT_DELAY: Final = 0.2
WRITE_TIMEOUT: Final = 2.0


@dataclass(frozen=True, slots=True)
class Layout:
    channels: tuple[tuple[Channel, ...], ...]

    @property
    def dual(self) -> bool:
        return len(self.channels) == 2

    @property
    def zones(self) -> int:
        return len(self.channels[0])

    @property
    def stride(self) -> int:
        return max(self.channels[0]) + 1


MODELS: Final = {
    **dict.fromkeys(("2312", "2602S", "2608S", "2618S"), Layout(((0,),))),
    **dict.fromkeys(("2608BS", "2618BS"), Layout(((0, 1),))),
    **dict.fromkeys(("2808", "2820"), Layout(((0, 1, 2),))),
    **dict.fromkeys(
        (
            "2602",
            "2606",
            "2608",
            "2618",
            "2618A",
            "2618B",
            "2618BD",
            "2618BL",
            "3605",
            "iZONE",
            "2ZONE",
            "FAP",
        ),
        Layout(((0,), (1,))),
    ),
    "2816B": Layout(((0, 1), (2, 3))),
    **dict.fromkeys(("2816", "7105", "6ZONE"), Layout(((0, 1, 0), (2, 3, 2)))),
}

DEFAULT: Final = Scale(60, 0, 60, 0, 1)
SCALES: Final = {
    "260630": Scale(40, 0, 30, 0, 1),
    **dict.fromkeys(("2608100b", "2618a100b", "2618bd100b", "2816100b"), Scale(60, 0, 100, 0, 5)),
    **dict.fromkeys(("2608bl", "2618bd505", "2618bl505"), Scale(66, 0, 50, 5, 1)),
    **dict.fromkeys(("2618a20", "2618bs40", "2618bs20"), Scale(40, 0, 20, 0, 1)),
    **dict.fromkeys(("2618bd50", "fap"), Scale(66, 0, 50, 0, 1)),
    **dict.fromkeys(("izone", "2zone", "7105", "6zone"), Scale(40, 0, 100, 0, 1)),
}


def model(name: str | None) -> str | None:
    if not isinstance(name, str):
        return None
    return max((p for p in MODELS if name.strip().startswith(p)), key=len, default=None)


def receiver_key(name: str) -> str:
    """Only the recognized portion of the name is needed on saved-ID reconnect."""
    prefix = model(name)
    if not prefix:
        raise ValueError("Unknown Smart Air Bed")
    return name.strip()[: max(len(prefix), len(_scale_prefix(name)))]


def _scale_prefix(name: str) -> str:
    normalized = name.strip().lower()
    return max((p for p in SCALES if normalized.startswith(p)), key=len, default="")


def fallback(name: str) -> Scale:
    return SCALES.get(_scale_prefix(name), DEFAULT)


def visible(
    address: str,
    name: str | None,
    rssi: int | None,
    *,
    saved: str = "",
    strong: set[str] | None = None,
    age: float | None = None,
) -> bool:
    """Home scan membership. A configured pump reconnects by its own address."""
    if age is not None and not 0 <= age <= MAX_AGE:
        return False
    return in_range(address, rssi, saved=saved, strong=strong) and model(name) is not None


def in_range(address: str, rssi: int | None, *, saved: str, strong: set[str] | None) -> bool:
    key = address.lower()
    if saved:
        return key == saved.lower()
    if strong is None:
        strong = set()
    if type(rssi) is int:
        if rssi > -60:
            strong.add(key)
        elif rssi < -80:
            strong.discard(key)
    return key in strong


def observe(info: BluetoothServiceInfoBleak, strong: set[str] | None = None) -> bool:
    """Apply Home scan thresholds to one device from HA's scan cache."""
    seen = getattr(info, "time", None)
    return visible(
        info.address,
        getattr(getattr(info, "device", None), "name", None),
        getattr(info, "rssi", None),
        strong=strong,
        age=monotonic() - seen if isinstance(seen, (float, int)) else None,
    )
