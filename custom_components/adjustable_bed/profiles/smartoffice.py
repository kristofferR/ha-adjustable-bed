"""Setup and command profiles for the OKIN SmartOffice office furniture."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Final

from ..codec import okin_5a, okin_cb37
from ..codec import smartoffice_desk as desk
from ..codec import smartoffice_tv as tv
from ..const import (
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from . import easy_rest

TICK_MS: Final = 100
TAP_MS: Final = 350
CB37_CONFIG_RETRY_SECONDS: Final = 12.0
DESK_GATT: Final = (
    "00001000-0000-1000-8000-00805f9b34fb",
    "00001001-0000-1000-8000-00805f9b34fb",
    "00001002-0000-1000-8000-00805f9b34fb",
)
UART_GATT: Final = (
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
    NORDIC_UART_READ_CHAR_UUID,
)


def gatt(variant: str) -> tuple[str, str, str]:
    return DESK_GATT if variant == "dot_desk" else UART_GATT


@dataclass(frozen=True, slots=True)
class OfficeModel:
    label: str
    prefix: str
    desk: bool = False
    rotates: bool = False


OFFICE_MODELS: Final = {
    "dot_desk": OfficeModel("DotDesk standing desk", "ble#", desk=True),
    "desk_bt": OfficeModel("DeskBt standing desk", "desk_bt_", desk=True),
    "topsky": OfficeModel("TopSky TV mount", "topskytv", rotates=True),
    "topsky_73p": OfficeModel("TopSky 73P TV mount", "topsky-73p"),
    "dot_tv": OfficeModel("Dot TV mount", "dottv", rotates=True),
}
SHARED: Final = "shared"
MOTOR_COUNTS: Final = {
    **{key: 2 if model.rotates else 1 for key, model in OFFICE_MODELS.items()},
    SHARED: 1,
}
CHOICES: Final = {
    **{key: f"OKIN SmartOffice app ({model.label})" for key, model in OFFICE_MODELS.items()},
    SHARED: "OKIN SmartOffice app (shared Bluetooth receiver setup)",
}


def receiver_name(local: str | None, cached: str | None) -> str:
    """Use the full cached name for an absent or shortened local name."""
    if local and (not cached or not cached.lower().startswith(local.lower())):
        return local
    return cached or ""


def office_model(name: str) -> str | None:
    return next(
        (key for key, model in OFFICE_MODELS.items() if name.lower().startswith(model.prefix)), None
    )


class SharedSetup(StrEnum):
    CB24 = "cb24"
    CB25 = "cb25"
    F23 = "f23"
    CB37 = "cb37"
    ELEVATE = "elevate"
    DOTBASE = "dotbase"
    NOTIFY_ONLY = "notify_only"


_SEATING: Final = ("as_ble", "flx_audio", "flx_rush", "kuka", "sofa-okin", "yoga_5", "yoga")
_NOTIFY_ONLY: Final = ("dot_ble_00", "dot_ble_01", "dot_ble_02", "dot_ble_03", "palliser")


def shared_setup(name: str, manufacturer_data: dict[int, bytes]) -> SharedSetup | None:
    """Select a proven shared setup from a matching local target's advertisement."""
    if name.lower().startswith(_SEATING):
        return SharedSetup.DOTBASE
    if name.lower().startswith(_NOTIFY_ONLY):
        return SharedSetup.NOTIFY_ONLY
    match easy_rest.identify(name, manufacturer_data):
        case easy_rest.Receiver.DOT:
            return SharedSetup.CB24
        case easy_rest.Receiver.CB25_STAR | easy_rest.Receiver.CB254202:
            return SharedSetup.CB25
        case easy_rest.Receiver.F23 | easy_rest.Receiver.J47 | easy_rest.Receiver.KNEADING:
            return SharedSetup.F23
        case easy_rest.Receiver.CB37:
            return SharedSetup.CB37
        case easy_rest.Receiver.ELEVATE:
            return SharedSetup.ELEVATE
    return None


def receiver_name_needs_complete_field(name: str) -> bool:
    """Require a complete name where appending characters can change the setup route."""
    if easy_rest.smartbed_name_needs_complete_field(name):
        return True
    name = name.upper()
    if not name.startswith(easy_rest.STAR_PREFIX):
        return False
    setup = shared_setup(name, {})
    return any(
        prefix.startswith(name) and shared_setup(prefix, {}) != setup
        for prefixes, _ in easy_rest.STAR_RECEIVERS for prefix in prefixes
    )


def clock_frame(route: SharedSetup, now: datetime) -> bytes:
    """Encode local wall time using the selected receiver's clock format."""
    fields = (now.month, now.day, now.isoweekday(), now.hour, now.minute, now.second)
    if route is SharedSetup.CB37:
        hours = int((now.utcoffset() or timedelta()) / timedelta(hours=1))
        return okin_cb37.clock(((now.year - 2000) & 0xFF, *fields), hours)
    # The F23-family setup subtracts 2000 at both the call site and builder.
    return okin_5a.clock(((now.year - 4000) & 0xFF, *fields))


DESK_START: Final = (desk.frame(0x1000),) * 2
DESK_MOVE: Final = {"height": (desk.frame(0x1010), desk.frame(0x1020))}
DESK_STOP: Final = desk.frame(0x1040)
DESK_RESET: Final = (desk.frame(0x1050),)
DESK_RECALL: Final = {slot: (desk.frame(0x1030 + slot),) for slot in (1, 2, 3)}
DESK_SAVE: Final = {slot: (desk.frame(0x1060 + slot),) for slot in (1, 2, 3)}
DESK_UNITS: Final = {"cm": (desk.frame(0x1081),), "inch": (desk.frame(0x1082),)}

TV_MOVE: Final = {
    "tilt": (tv.frame(0x10), tv.frame(0x11)),
    "rotation": (tv.frame(0x13), tv.frame(0x12)),
}
TV_STOP: Final = tv.frame(0x40)
TV_CALIBRATE: Final = tv.frame(0x18)
TV_END_CALIBRATION: Final = tv.frame(0x19)
TV_MODE: Final = (tv.frame(0x14),) * 6 + (TV_STOP,) * 2
TV_HOME: Final = (TV_STOP,) * 2 + (TV_END_CALIBRATION,) * 2
TV_RECALL: Final = {1: (tv.frame(0x17),) * 2}
TV_RECALL_RELEASES: Final = 2
TV_SAVE: Final = {1: (tv.frame(0x16),) * 2 + (TV_STOP,) * 2}
