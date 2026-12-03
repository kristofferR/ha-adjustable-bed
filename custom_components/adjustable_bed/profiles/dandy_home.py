"""The DANDY HOME 1.0.50 Android app's ordinary controls."""

from dataclasses import dataclass
from typing import Final

from bluetooth_data_tools import parse_advertisement_data

from ..codec.keeson import checksum
from ..execution import ExecutionCapabilities

MOVEMENT: Final = {"back": (0x01, 0x02), "legs": (0x04, 0x08)}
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
ALARM_QUERY_TIMEOUT_S: Final = 3.0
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


def advertises_version_6(name: str | None, raw: bytes) -> bool:
    """Use only the positive OK6 selector, excluding competing dialect hints."""
    packet = parse_advertisement_data((raw,))
    if any(
        value and len(value) == 18 and value.casefold().startswith("smartbed")
        for value in (name, packet.local_name)
    ):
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
        or checksum(data[:-1]) != data[-1]
    ):
        return None
    hour, minute, mask, code = data[3:7]
    if hour >= 24 or minute >= 60:
        return None
    return Version6AlarmStatus(
        f"{hour:02}:{minute:02}" if mask else None,
        mask, code if mask else None, any(data[7:15]),
    )
