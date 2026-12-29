"""DANDY HOME motion and alarm profiles."""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from bluetooth_data_tools import parse_advertisement_data

from ..codec import keeson, okin_nframe, xiaobao
from ..execution import ExecutionCapabilities

if TYPE_CHECKING:
    from datetime import datetime

    from ..alarm import AlarmRequest

# The bed has two heads side by side, "back" on the app's left and "head" on its right.
MOVEMENT: Final = {"back": (0x01, 0x02), "legs": (0x04, 0x08), "head": (0x40, 0x80)}
BOTH_HEADS_UP: Final = MOVEMENT["back"][0] | MOVEMENT["head"][0]
PRESETS: Final = {
    "flat": 0x08000000,
    "zero_g": 0x1000,
    "snooze": 0x8000,
    "memory_1": 0x2000,
    "memory_2": 0x00040000,
    "memory_3": 0x00010000,
}
STOP: Final = 0
REFRESH_S: Final = 0.300
STOP_OFFSETS_S: Final = (0.0, 0.060, 0.150)
RECALL_MAX_S: Final = 1.500
RECALL_WRITES: Final = 3
SAVE_MAX_S: Final = 5.6
SAVE_WRITES: Final = 19
ALARM_QUERY_TIMEOUT_S: Final = 3.0
ALARM_RETRY_GAP_S: Final = 0.3
ALARM_RADIO_POLL_S: Final = 0.02
ALARM_RADIO_POLLS: Final = 100
ALARM_DEADLINE_S: Final = 5
EXECUTION: Final = ExecutionCapabilities(
    hold="stream", concurrent=frozenset(f"motor:{axis}" for axis in MOVEMENT)
)


def confirmed_address(address: object, confirmed: object) -> bool:
    """Keep the owner's confirmation attached to the selected receiver."""
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmed, str)
        and address.casefold() == confirmed.casefold()
    )


def _name_units(name: str) -> int:
    """Match Android String.length() on the original receiver name."""
    return len(name.encode("utf-16-le", errors="surrogatepass")) // 2


def _is_smartbed(name: str) -> bool:
    return name.casefold().startswith("smartbed") and _name_units(name) == 18


def advertises_version_6(name: str | None, raw: bytes) -> bool:
    """Use only the positive OK6 selector, excluding competing dialect hints."""
    packet = parse_advertisement_data((raw,))
    if any(value and _is_smartbed(value) for value in (name, packet.local_name)):
        return False

    # Check each manufacturer field so a later field cannot mask a conflict.
    found = False
    offset = 0
    while offset < len(raw):
        length = raw[offset]
        end = offset + 1 + length
        if end > len(raw):
            return False
        if length >= 3 and raw[offset + 1] == 0xFF:
            manufacturer = raw[offset + 2:end]
            if manufacturer[:2] == b"\x59\x00":
                return False
            if manufacturer[:2] == b"\x4f\x4b":
                if not manufacturer.startswith(b"\x4f\x4b\x36"):
                    return False
                found = True
        offset = end
    return found


@dataclass(frozen=True, slots=True)
class Version6AlarmStatus:
    """The first alarm and presence of data in the remaining table bytes."""

    time: str | None
    day_mask: int
    position_code: int | None
    secondary_data_present: bool


def parse_version_6_alarm(data: bytes) -> Version6AlarmStatus | None:
    if (
        len(data) != 16
        or not data.startswith(b"\xed\x80\x03")
        or keeson.checksum(data[:-1]) != data[-1]
    ):
        return None
    hour, minute, mask, code = data[3:7]
    if hour >= 24 or minute >= 60:
        return None
    return Version6AlarmStatus(
        f"{hour:02}:{minute:02}" if mask else None,
        mask, code if mask else None, any(data[7:15]),
    )


class AlarmDialect(StrEnum):
    VERSION_6 = "version_6"
    BOX_INFO = "box_info"
    LEGACY = "legacy"


V6, BOX, LEGACY = AlarmDialect
type AlarmSelection = tuple[tuple[AlarmDialect, ...], AlarmDialect | None, bool]
ALARM_QUERIES: Final = {
    V6: keeson.ALARM_QUERY, BOX: xiaobao.BOX_ALARM_QUERY, LEGACY: okin_nframe.request(0xC0),
}
ALARM_SETTLE_S: Final = {V6: 2.7, BOX: 1.0, LEGACY: 0.3}
ALARM_POSITIONS: Final = {
    "zero_g": 1, "memory_1": 2, "anti_snore": 4, "memory_3": 5, "memory_2": 6, "flat": 9,
}
V6_POSITIONS: Final = {1: 13, 2: 14, 4: 16, 5: 17, 6: 19, 9: 28}


def alarm_candidates(
    name: str | None, raw: bytes,
) -> AlarmSelection:
    """Return the app's probe order and its stronger automatic-clock hint."""
    info = parse_advertisement_data((raw,))
    manufacturer = b""
    for company in (0x59, 0x4B4F):
        if company in info.manufacturer_data:
            manufacturer = company.to_bytes(2, "little") + info.manufacturer_data[company]
            break
    name = info.local_name or name or ""
    if manufacturer.startswith(b"\x59\x00AB"):
        return (), None, True
    is_dot = manufacturer.startswith(b"\x59\x00DOT")
    accepted_dot = is_dot and len(manufacturer) >= 7 and (
        (0 <= manufacturer[5] <= 15 and manufacturer[5] != 1 and manufacturer[6] & 0xF in (1, 2, 4))
        or (_name_units(name) == 17 and manufacturer[5:7] == b"\x00\x00")
    )
    clock_hint = V6 if manufacturer.startswith(b"OK6") else LEGACY if accepted_dot else None
    if _is_smartbed(name):
        return (BOX, V6, LEGACY), clock_hint, bool(manufacturer)
    if accepted_dot:
        return (LEGACY, V6, BOX), LEGACY, True
    if is_dot or (manufacturer.startswith(b"OK") and len(manufacturer) >= 3 and manufacturer[2] in b"012345789"):
        return (), None, True
    return (V6, BOX, LEGACY), clock_hint, bool(manufacturer)


def alarm_clock(dialect: AlarmDialect, now: datetime) -> bytes:
    """Encode the receiver's local clock fields."""
    if not 2000 <= now.year <= 2099:
        raise ValueError("DANDY HOME clock year must be in 2000–2099")
    if dialect is V6:
        return keeson.clock(now)
    fields = ((now.year - 2000) & 0xFF, now.month, now.day, now.isoweekday() % 7,
              now.hour, now.minute, now.second)
    return xiaobao.box_alarm_record(1, fields) if dialect is BOX else okin_nframe.clock(fields)


def alarm_wake_position(dialect: AlarmDialect, status: Version6AlarmStatus) -> str | None:
    """Name a recognized preset without normalizing away an unknown wire byte."""
    if status.time is None:
        return None
    for name, code in ALARM_POSITIONS.items():
        if status.position_code == (V6_POSITIONS[code] if dialect is V6 else code):
            return name
    return "unknown"


def alarm_target(dialect: AlarmDialect, alarm: AlarmRequest) -> Version6AlarmStatus:
    """Build the receiver's table state without changing its empty-slot representation."""
    if not alarm.enabled:
        return Version6AlarmStatus(None, 0, None, False)
    days = (
        0x80 | sum(1 << ((day + 1) % 7) for day in alarm.weekdays)
        if alarm.weekdays else 1 << (alarm.occurrence().isoweekday() % 7)
    )
    position = ALARM_POSITIONS[alarm.wake_action]
    if dialect is V6:
        position = V6_POSITIONS[position]
    return Version6AlarmStatus(f"{alarm.hour:02}:{alarm.minute:02}", days, position, False)


def alarm_frame(dialect: AlarmDialect, target: Version6AlarmStatus) -> bytes:
    """Encode the app's one-slot update or empty table."""
    hour, minute = map(int, (target.time or "00:00").split(":"))
    days, position, enabled = target.day_mask, target.position_code or 0, int(target.time is not None)
    if dialect is V6:
        return keeson.alarm_table(3, bytes((hour, minute, days, position)))
    if dialect is BOX:
        return xiaobao.box_alarm_record(2, (1, days, position, enabled, hour, minute, 0))
    return okin_nframe.alarm((days, position, hour, minute, 0, enabled, 0))


def parse_alarm(dialect: AlarmDialect, data: bytes) -> Version6AlarmStatus | None:
    """Decode a reply from the dialect solicited on the active link."""
    if dialect is V6:
        return parse_version_6_alarm(data)
    if dialect is BOX:
        if len(data) < 13 or not data.startswith(b"\x2a\x00\x00\x03\x81") or data[6] != 1:
            return None
        days, position, enabled, hour, minute = data[7:12]
        other = False
    else:
        if (
            len(data) not in (10, 17) or not data.startswith(b"\xa5\x0c") or data[3] != 0
            or (len(data) == 17 and data[2] != 14)
        ):
            return None
        days, position, hour, minute = data[4:8]
        enabled = data[9]
        other = any(data[10:])
    if hour >= 24 or minute >= 60 or enabled not in (0, 1):
        return None
    return Version6AlarmStatus(
        f"{hour:02}:{minute:02}" if enabled else None,
        days if enabled else 0, position if enabled else None, other,
    )
