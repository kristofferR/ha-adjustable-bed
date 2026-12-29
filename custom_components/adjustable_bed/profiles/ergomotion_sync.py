"""Remote layouts and receiver selection for Ergomotion Sync 1.1."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Final, Literal

from ..codec import ergomotion_sync as wire
from ..codec import keeson
from ..const import (
    BED_TYPE_KEESON,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
    KEESON_VARIANT_ERGOMOTION_SYNC_MANCINI,
)
from ..execution import STREAM_HOLD

DOCK_NAME: Final = "Ergo_dock"
RIO_5_NAME: Final = "KSBT03C"
MANCINI_NAME: Final = "KSBT04C"
SKIN_NAME: Final = "KSBT05C14"
SKIN2_NAME: Final = "KSBT05C15"

POLL_INTERVAL: Final = 1.5
MOVE_DELAY_S: Final = 0.01
REPEAT_MS: Final = 300
GATT_TIMEOUT: Final = 2.0

FLAT: Final = 0x08000000
ZERO_G: Final = 0x1000
LIGHT: Final = 0x20000
HEAD_MASSAGE: Final = 0x800
FOOT_MASSAGE: Final = 0x400
TIMER_KEY: Final = 0x200
MASSAGE_ICONS: Final = (0x80000, 0x100000, 0x200000)
SNORE_LEVELS: Final = ("low", "medium", "high")

_HEAD = (0x01, 0x02)
_FOOT = (0x04, 0x08)
_EXTRA = (0x10, 0x20)
_LUMBAR = (0x40, 0x80)
_CLASSIC_MOTORS = {"back": _HEAD, "legs": _FOOT, "lumbar": _LUMBAR}
_DOCK_MOTORS = {"back": _HEAD, "legs": _EXTRA}
_CLASSIC_MEMORY = (0x10000, 0x2000, 0x4000)
_SKIN_MEMORY = (0x2000, 0x4000, 0x8000)


@dataclass(frozen=True, slots=True)
class Remote:
    label: str
    prefix: str
    motors: Mapping[str, tuple[int, int]]
    memory: tuple[int, ...] = ()
    light: int | None = None
    anti_snore: int | None = None
    massage: bool = False
    massage_icons: bool = False
    feedback: Literal["classic", "skin", "none"] = "none"
    flat_clears_timer: bool = False
    bed_type_flag: bool = False
    poll_count: int = 1
    poll_delay_s: float = 0.2
    memory_names: tuple[str | None, ...] = ()

    execution = STREAM_HOLD

    @property
    def title(self) -> str:
        return f"{self.label} ({self.prefix})"

    def key(self, mask: int, cached_dock: bool) -> bytes:
        if self.feedback == "skin":
            return keeson.p2(mask, "p2_side")
        dock = cached_dock if self.feedback == "classic" else self.prefix == DOCK_NAME
        return wire.dock_key(mask) if dock else keeson.p2(mask)

    def query(self, cached_dock: bool) -> bytes:
        if self.feedback == "skin" and (self.prefix == SKIN_NAME or not cached_dock):
            return keeson.SOMOS_SPLIT_STATUS_QUERY
        if cached_dock or self.feedback == "none":
            return wire.dock_key(0)
        return keeson.STATUS_QUERY


_MANCINI = Remote(
    "Mancini", MANCINI_NAME, {**_CLASSIC_MOTORS, "head": _EXTRA}, _CLASSIC_MEMORY,
    LIGHT, massage=True, feedback="classic", flat_clears_timer=True, bed_type_flag=True,
    memory_names=(None, "Reading", "TV"),
)
_RIO_5 = replace(
    _MANCINI, label="Rio 5.0", prefix=RIO_5_NAME, motors=_CLASSIC_MOTORS,
    anti_snore=0x8000, bed_type_flag=False, poll_count=3, poll_delay_s=0.3,
)
_RIO_6 = replace(
    _MANCINI, label="Rio 6.0", anti_snore=0x8000, bed_type_flag=False, poll_count=3,
)
_RIO_2 = Remote("Rio 2", DOCK_NAME, _DOCK_MOTORS)
_RIO_4 = replace(
    _RIO_2, label="Rio 4", memory=_SKIN_MEMORY, light=LIGHT, massage=True, massage_icons=True,
    memory_names=(None, "Reading", "TV"),
)
_SKIN = replace(
    _RIO_4, label="Skin", prefix=SKIN_NAME, motors={"back": _HEAD, "legs": _FOOT},
    feedback="skin",
)

REMOTES: Final = {
    "rio_5": _RIO_5,
    "mancini": _MANCINI,
    "rio_6": _RIO_6,
    "dock_rio_5": replace(_RIO_5, prefix=DOCK_NAME),
    "dock_rio_6": replace(_RIO_6, prefix=DOCK_NAME),
    "asend": Remote(
        "Asend", DOCK_NAME,
        {"head_extension": _HEAD, "back": _LUMBAR, "bed_height": (0x100, 0x200),
         "seat_extension": _EXTRA},
        (0x40000000, 0x2000, 0x4000), LIGHT, anti_snore=0x40000,
    ),
    "duetto": Remote(
        "Duetto", DOCK_NAME, {"side_a_head": _HEAD, "side_b_head": _FOOT}, light=0x40000,
        bed_type_flag=True,
    ),
    "rio_2": _RIO_2,
    "rio_3": replace(_RIO_2, label="Rio 3", memory=(0x2000,), light=LIGHT),
    "rio_4": _RIO_4,
    "stow": replace(_RIO_2, label="Stow"),
    "adapt": replace(_RIO_2, label="Adapt"),
    "skin": _SKIN,
    "skin2": replace(
        _SKIN, label="Skin2", prefix=SKIN2_NAME,
        motors={"side_a_head": _HEAD, "side_b_head": _FOOT, "both_heads": (0x05, 0x0A),
                "legs": _EXTRA},
        massage_icons=False, flat_clears_timer=True, poll_count=3,
    ),
}
PREFIXES: Final = (RIO_5_NAME, MANCINI_NAME, DOCK_NAME, SKIN_NAME, SKIN2_NAME)


def receiver_prefix(name: object) -> str | None:
    """Match the app's case-sensitive platform Bluetooth name prefixes."""
    if not isinstance(name, str):
        return None
    return next((prefix for prefix in PREFIXES if name.startswith(prefix)), None)


def transport_for_name(live_name: str | None) -> keeson.Transport:
    """Select the GATT roles independently of the saved layout and query format."""
    return wire.DOCK_UART if receiver_prefix(live_name) == DOCK_NAME else keeson.TRANSPORTS["ksbt"]


def route_choices(name: object) -> dict[str, str]:
    """Offer the corresponding remote guide, or all layouts when the name is unknown."""
    prefix = receiver_prefix(name)
    return {key: remote.title for key, remote in REMOTES.items() if prefix in (None, remote.prefix)}


def is_released_dock_mancini(saved: Mapping[str, object], name: object) -> bool:
    """The earlier Keeson Mancini setup can keep its layout on a dock."""
    return (
        saved.get(CONF_BED_TYPE) == BED_TYPE_KEESON
        and saved.get(CONF_PROTOCOL_VARIANT) == KEESON_VARIANT_ERGOMOTION_SYNC_MANCINI
        and receiver_prefix(name) == DOCK_NAME
    )
