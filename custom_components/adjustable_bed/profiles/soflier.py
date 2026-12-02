"""Direct BLE profile for the Soflier 1.2.3 app (build 23)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from bluetooth_data_tools import parse_advertisement_data
from homeassistant.components import bluetooth

from ..bluetooth_freshness import async_check_advertisement
from ..codec import keeson as codec
from ..const import KEESON_BASE_NOTIFY_CHAR_UUID, KEESON_BASE_WRITE_CHAR_UUID
from ..execution import ExecutionCapabilities

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

NAME_PREFIXES: Final = ("base-", "smb-")
REFRESH_MS: Final = 100
TAP_MS: Final = 100
CLOCK_SETTLE_S: Final = 0.5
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
    "wake": (0x40000000, "Wake"),
    "anti_snore": (0x00008000, "Nursing / Snore"),
    "reading": (0x00002000, "Reading"),
    "tv": (0x00004000, "Movie / TV"),
    "little_swallow": (0x00010000, "Little swallow"),
}


def require_candidate(hass: HomeAssistant, address: str) -> None:
    """Require a recent, connectable advertisement carrying a stock-app name."""
    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    raw = getattr(info, "raw", None)
    # BlueZ can carry an old local name forward on a fresh RSSI-only update.
    name = parse_advertisement_data((raw,)).local_name if isinstance(raw, bytes) else None
    if (
        info is None
        or not info.connectable
        or info.address.upper() != address.upper()
        or not async_check_advertisement(hass, address, connectable_only=True).is_fresh
        or not (name or "").lower().startswith(NAME_PREFIXES)
    ):
        raise BleakError("Soflier requires a fresh Bluetooth name starting with base- or smb-")


def require_peer(client: BleakClient, address: str) -> None:
    """Check the connected peer before accepting its roles or clearing its cache."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BleakError("Soflier could not verify the connected Bluetooth address")


@dataclass(frozen=True, slots=True)
class Roles:
    writer: BleakGATTCharacteristic
    receiver: BleakGATTCharacteristic
    response: bool


def resolve_roles(client: BleakClient, address: str) -> Roles:
    """Resolve exact roles from a fresh table, regardless of their parent services."""
    require_peer(client, address)
    writers = []
    receivers = []
    for service in client.services:
        for characteristic in service.characteristics:
            uuid = characteristic.uuid.lower()
            if uuid == KEESON_BASE_WRITE_CHAR_UUID:
                writers.append(characteristic)
            elif uuid == KEESON_BASE_NOTIFY_CHAR_UUID:
                receivers.append(characteristic)
    if len(writers) != 1 or len(receivers) != 1:
        raise BleakError("Soflier requires exactly one FFE9 writer and one FFE4 receiver")
    writer = writers[0]
    with_response = "write" in writer.properties
    without_response = "write-without-response" in writer.properties
    if with_response == without_response:
        raise BleakError("Soflier requires one unambiguous FFE9 write mode")
    return Roles(writer, receivers[0], with_response)
