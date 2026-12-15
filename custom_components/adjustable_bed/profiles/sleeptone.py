"""Sleeptone S5000 1.0.3. The Bluetooth name selects the transport, not the picture."""

from __future__ import annotations

from datetime import datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, NamedTuple

from ..codec import keeson, okin_nframe
from ..const import (
    BED_TYPE_SLEEPTONE,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from ..execution import STREAM_HOLD
from .okin_nframe import Hold, OkinNFrameProfile

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

PREFIX: Final = "Smartbed"
CHOICES: Final = {
    "box15": "Other Bluetooth name",
    "box24": f"Bluetooth name starts with {PREFIX} (case-sensitive)",
}
TICK_MS: Final = 200
SHORT_HOLD_MS: Final = 600
ALARM_REFRESH_MS: Final = 600
PRESETS: Final = ("zero_g", "flat", "anti_snore", "tv", "lounge")
MASSAGE: Final = ("massage_head", "massage_foot", "massage_wave", "massage_timer")
WAKE: Final = {"memory_1": 17, "memory_2": 19, "massage": 9}
KEYS: Final = MappingProxyType(
    {
        "back_up": 1,
        "back_down": 2,
        "legs_up": 4,
        "legs_down": 8,
        "neck_up": 0x10,
        "neck_down": 0x20,
        "zero_g": 0x1000,
        "flat": 0x08000000,
        "anti_snore": 0x8000,
        "tv": 0x4000,
        "lounge": 0x2000,
        "light_toggle": 0x20000,
        "massage_head": 0x800,
        "massage_foot": 0x400,
        "massage_wave": 0x10000000,
        "massage_timer": 0x200,
        "stop": 0,
    }
)


class Transport(NamedTuple):
    write_service: str
    write: str
    notify_service: str
    notify: str


TRANSPORTS: Final = {
    "box15": Transport(
        keeson.JALON_WRITE_SERVICE,
        keeson.JALON_WRITE,
        keeson.JALON_NOTIFY_SERVICE,
        keeson.JALON_NOTIFY,
    ),
    "box24": Transport(
        NORDIC_UART_SERVICE_UUID,
        NORDIC_UART_WRITE_CHAR_UUID,
        NORDIC_UART_SERVICE_UUID,
        NORDIC_UART_READ_CHAR_UUID,
    ),
}
PROFILES: Final = {
    route: OkinNFrameProfile(
        key=f"sleeptone_{route}",
        name=f"Sleeptone {route.upper()}",
        bed_types=(BED_TYPE_SLEEPTONE,),
        execution=STREAM_HOLD,
        width=4 if route == "box15" else 5,
        write="response",
        envelope="keeson_e6" if route == "box15" else "plain",
        axes=("back", "legs", "neck"),
        keys=KEYS,
        hold=Hold(repeat_ms=TICK_MS, releases=1, release_after_ms=TICK_MS),
    )
    for route in CHOICES
}
ALARM_QUERIES: Final = {"box15": keeson.ALARM_QUERY, "box24": okin_nframe.request(0xC0)}
MASSAGE_QUERY: Final = okin_nframe.request(0xB0)


def route_for_name(name: str | None) -> str | None:
    if not name:
        return None
    return "box24" if name.startswith(PREFIX) else "box15"


def gatt_roles(
    services: BleakGATTServiceCollection, route: str | None
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic] | None:
    """Resolve the chosen pair without falling back to a different service."""
    if not route or route not in TRANSPORTS:
        return None
    expected = TRANSPORTS[route]
    tx = services.get_service(expected.write_service)
    rx = services.get_service(expected.notify_service)
    if tx is None or rx is None:
        return None
    write = tx.get_characteristic(expected.write)
    notify = rx.get_characteristic(expected.notify)
    if (
        write is None
        or "write" not in write.properties
        or notify is None
        or not {"notify", "indicate"}.intersection(notify.properties)
    ):
        return None
    return write, notify


def control(route: str, action: str) -> bytes:
    profile = PROFILES[route]
    word = profile.keys[action]
    if profile.envelope == "keeson_e6":
        return keeson.frame(word, header=0xE6, side=0)
    return okin_nframe.frame40(word)


def clock(route: str, now: datetime) -> bytes:
    time = now.hour, now.minute, now.second
    if route == "box15":
        return keeson.clock_fields((now.year - 1900, now.month, now.day, *time))
    return okin_nframe.clock((now.year - 2000, now.month, now.day, now.isoweekday(), *time))


def alarm(route: str, enabled: bool, hour: int, minute: int, wake: str) -> bytes:
    if enabled:
        marker, mode = 0xFF, WAKE[wake]
    else:
        hour = minute = marker = mode = 0
    if route == "box15":
        return keeson.alarm_table(3, bytes((hour, minute, marker, mode)))
    wire_mode = {0: 6, 17: 5, 19: 6, 9: 8}[mode]
    return okin_nframe.alarm((marker, wire_mode, hour, minute, 0, 1, 1))
