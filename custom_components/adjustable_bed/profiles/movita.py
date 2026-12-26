"""Layout and wire profile for Movita AI-1000 1.1.0."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, time
from typing import TYPE_CHECKING, Final

from ..codec import keeson as codec
from ..const import KEESON_BASE_NOTIFY_SERVICE_UUID
from ..execution import ExecutionCapabilities
from .keeson import KeesonCommands as K
from .keeson import KeesonProfile, Preset

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

LAYOUTS: Final = {"2": "2 motors", "3": "3 motors", "4": "4 motors"}
MOTORS: Final[dict[str, tuple[int, int]]] = {
    "head": (codec.HEAD_UP, codec.HEAD_DOWN),
    "feet": (codec.FOOT_UP, codec.FOOT_DOWN),
    "back_legs": (codec.HEAD_UP | codec.FOOT_UP, codec.HEAD_DOWN | codec.FOOT_DOWN),
    "tilt": (codec.TILT_UP, codec.TILT_DOWN),
    "lumbar": (codec.LUMBAR_UP, codec.LUMBAR_DOWN),
}
PRESETS: Final[dict[Preset, int]] = {
    "flat": K.PRESET_FLAT,
    "zero_g": K.PRESET_ZERO_G,
    "anti_snore": K.PRESET_ANTI_SNORE,
    "lounge": K.PRESET_LOUNGE,
    "tv": K.PRESET_TV,
}
MEMORY: Final = K.PRESET_MEMORY_4
RESET: Final = K.PRESET_ZERO_G | K.PRESET_FLAT
LIGHT: Final = K.TOGGLE_SAFETY_LIGHTS
MASSAGE_TOGGLE: Final = K.MASSAGE_STEP
MASSAGE_QUERY: Final = bytes.fromhex("e6 fe 16 00 00 00 00 00 05")
MASSAGE_INTENSITIES: Final = {
    1: K.MASSAGE_INTENSITY_1,
    2: K.MASSAGE_INTENSITY_2,
    3: K.MASSAGE_INTENSITY_3,
}
MASSAGE_TIMERS: Final = {10: 0x40, 20: 0x80, 30: 0xC0}
MASSAGE_MODES: Final = {"1": 0x20, "2": 0x40, "3": 0x80, "4": 0xC0}
WAKE_ACTIONS: Final = {"none": 0, "zero_g": 13, "anti_snore": 16, "massage": 9}
REFRESH_MS: Final = 300
SAVE_HOLD_MS: Final = 6000
CLOCK_REPEAT_S: Final = 0.5
ALARM_SETTLE_S: Final = 0.3
ALARM_REPLY_S: Final = 3.0
NOTIFY_RETRY_S: Final = 1.0
NAME_PREFIXES: Final = ("smartbed", "okin")

HELD: Final = {
    **{
        f"{motor}_{direction}": word
        for motor, words in MOTORS.items()
        for direction, word in zip(("up", "down"), words, strict=True)
    },
    **PRESETS,
    "memory_1": MEMORY,
    "light": LIGHT,
}
PROFILE: Final = KeesonProfile(
    key="movita",
    header=0xE6,
    side=0,
    hold=None,
    preset_stop_ms=REFRESH_MS,
    fixed_write=True,
    no_response=True,
    presets=PRESETS,
    lights="toggle",
    massage="none",
)


def for_layout(layout: str) -> KeesonProfile:
    if layout not in LAYOUTS:
        raise ValueError("Choose a Movita motor layout")
    tilt = layout != "2"
    lumbar = layout == "4"
    controls = frozenset(
        name
        for name in HELD
        if (tilt or not name.startswith("tilt_"))
        and (lumbar or not (name.startswith("lumbar_") or name == "memory_1"))
    )
    return replace(
        PROFILE,
        execution=ExecutionCapabilities(hold="stream", hold_controls=controls),
        tilt=tilt,
        lumbar=lumbar,
        memory={1: MEMORY} if lumbar else {},
        memory_slots=1 if lumbar else 0,
    )


def massage_option(word: int, selector: int) -> bytes:
    """The fifth control byte selects a timer or mode on the ordinary K1 frame."""
    return codec.frame(word, header=PROFILE.header, side=selector)


def alarm_days(now: datetime, hour: int, minute: int, weekdays: tuple[int, ...]) -> int:
    """Sunday is bit 0. Without repeat days, select today or tomorrow."""
    if weekdays:
        return 0x80 | sum(1 << ((day + 1) % 7) for day in set(weekdays))
    day = now.isoweekday() + (time(hour, minute) <= now.time())
    return 1 << (day % 7)


def resolve_roles(
    services: BleakGATTServiceCollection,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Resolve both roles by service as well as characteristic UUID."""
    from bleak.exc import BleakError

    transport = codec.TRANSPORTS["base"]
    service = services.get_service(transport.service_uuid)
    write = service.get_characteristic(transport.write_uuid) if service else None
    if write is None or "write-without-response" not in write.properties:
        raise BleakError("Movita requires FFE5/FFE9 write without response")
    service = services.get_service(KEESON_BASE_NOTIFY_SERVICE_UUID)
    notify = service.get_characteristic(transport.notify_uuid) if service else None
    if notify is None or not {"notify", "indicate"}.intersection(notify.properties):
        raise BleakError("Movita requires FFE0/FFE4 notifications or indications")
    return write, notify
