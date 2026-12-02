"""Easy Rest 1.1.1 CB24 Dot selection and position controls."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from bluetooth_data_tools import parse_advertisement_data

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

TICK_MS: Final = 100
# A bounded Home Assistant tap spans more than one sender tick.
TAP_MS: Final = 200
STOP: Final = 0
FLAT: Final = 0x08000000
MOVEMENT: Final = MappingProxyType({
    "head_up": 0x01,
    "head_down": 0x02,
    "foot_up": 0x04,
    "foot_down": 0x08,
    "head_foot_up": 0x05,
    "head_foot_down": 0x0A,
})
_PREFIX: Final = "smartbed"
_DOT_SELECTORS: Final = (b"DOT\x00\x00", b"DOT\x00\x01", b"DOT\x00\x02", b"DOT\x00\x04", b"DOT\x00\x31")


def _is_cb37(suffix: str) -> bool:
    """The bedding classifier checks CB37 before considering CB24 Dot."""
    return (
        (suffix.startswith("7") and not suffix.startswith(("7404", "7405")))
        or suffix.startswith(("94", "a2", "e4"))
        or (suffix[:1] in {"b", "c", "d"} and suffix[1:2] in {"1", "2", "4", "6"})
    )


def is_p1(local_name: str | None, manufacturer_data: Mapping[int, bytes]) -> bool:
    """Classify a packet's local name and manufacturer values as CB24 Dot."""
    if not local_name:
        return False
    name = local_name.lower()
    if not name.startswith(_PREFIX):
        return False
    suffix = name[len(_PREFIX):]
    if _is_cb37(suffix):
        return False
    # Each recognized manufacturer selector chooses the same controller.
    return any(
        selector in value
        for value in manufacturer_data.values()
        for selector in _DOT_SELECTORS
    ) or suffix[:1] in {"0", "1", "2", "4", "5", "8"}


def advertises_p1(info: BluetoothServiceInfoBleak) -> bool:
    """Classify a raw advertisement carrying the observed local name."""
    raw = getattr(info, "raw", None)
    if not isinstance(raw, bytes):
        return False
    packet = parse_advertisement_data((raw,))
    return is_p1(packet.local_name, packet.manufacturer_data)
