"""Easy Rest 1.1.1 CB24 Dot selection and position controls."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from bluetooth_data_tools import parse_advertisement_data

from ..codec import okin_nframe as codec

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

TICK_MS: Final = 100
# A bounded Home Assistant tap spans more than one sender tick.
TAP_MS: Final = 200
STOP: Final = 0
FLAT: Final = 0x08000000
STATUS_QUERIES: Final = (codec.request(0xB0), codec.request(0xC0))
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


def clock_frame(now: datetime) -> bytes:
    """Encode the app's local date and time, with Sunday numbered zero."""
    return codec.clock((
        (now.year - 2000) & 0xFF, now.month, now.day, now.isoweekday() % 7,
        now.hour, now.minute, now.second,
    ))


def status_fields(data: bytes) -> dict[str, object]:
    """Decode a complete CB24 Dot notification for diagnostics."""
    if len(data) >= 17 and data.startswith(b"\xa5\x0c"):
        return {"alarm": {
            "repeat_mask": data[4], "wake_code": data[5], "hour": data[6],
            "minute": data[7], "second": data[8], "enabled": data[9] > 0,
        }}
    if len(data) < 16 or data[:2] not in (b"\xa5\xb0", b"\xa5\x0b"):
        return {}
    status: dict[str, object] = {"under_bed_light_on": bool(data[13] & 1)}
    if data[1] == 0x0B:
        timer = int.from_bytes(data[4:6], "big")
        bucket = (timer + 599) // 600 if 0 < timer <= 1800 else 0
        status["massage"] = {
            "timer_index": bucket, "working": bool(bucket), "mode": data[6],
            "head_intensity": (data[7] + 1) // 2, "foot_intensity": (data[8] + 1) // 2,
        }
    return status
