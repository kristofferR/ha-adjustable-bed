"""Taly Sleep addressed records with CRC-16/MODBUS or fixed-width ADD16."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum
from struct import pack, unpack_from
from typing import Final

from .ff_frame import bcd, with_crc

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000ffe3-0000-1000-8000-00805f9b34fb"
NOTIFY: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
BROADCAST: Final = bytes.fromhex("FFFFFFFF")


def weekday_mask(days: Iterable[int]) -> int:
    mask = 0
    for day in days:
        mask |= 2 << day
    return mask


class Family(IntEnum):
    SHORT = 0x01
    SAVED_PRESET = 0x03
    BED = 0x05
    HUB = 0xFD
    TEMPERATURE = 0xFE
    AIRBAG = 0xFF


def addressed(scope: bytes, body: bytes, *, additive: bool = False) -> bytes:
    if len(scope) != 4:
        raise ValueError("Taly address must contain four bytes")
    packet = scope + body
    if additive:
        return packet + (sum(packet) & 0xFFFF).to_bytes(2, "little")
    return with_crc(packet)


def bed_move(scope: bytes, opcode: int, argument: int = 0) -> bytes:
    return addressed(scope, bytes((Family.BED, 0, 0, argument, opcode)))


def bed_query(
    scope: bytes,
    opcode: int,
    data: bytes = b"",
    *,
    length: int = 20,
) -> bytes:
    return addressed(
        scope,
        bytes((Family.SHORT, 0, opcode, length)) + data.ljust(length - 10, b"\0"),
        additive=True,
    )


def record(
    scope: bytes,
    family: Family,
    operation: int,
    opcode: int,
    data: bytes = b"",
) -> bytes:
    return addressed(scope, bytes((family, len(data) + 10, operation, opcode)) + data)


def airbag(scope: bytes, operation: int, opcode: int, data: bytes = b"") -> bytes:
    return record(scope, Family.AIRBAG, operation, opcode, data)


def airbag_pressure(scope: bytes, chamber: int, pressure: float) -> bytes:
    return airbag(scope, 1, 0x17, pack("<HHB", 1 << chamber, int(pressure * 10), 0))


def airbag_pressures(scope: bytes, pressures: tuple[float, ...]) -> bytes:
    data = b"\0" + b"".join(pack("<BH", 1, int(pressure * 10)) for pressure in pressures)
    return airbag(scope, 3, 5, data)


def airbag_jog(scope: bytes, chamber: int, operation: int) -> bytes:
    return airbag(scope, 1, 1, pack("<HB", 1 << chamber, operation))


type Sequence = tuple[tuple[int, int, int], ...]


def airbag_sequence(scope: bytes, steps: Sequence) -> bytes:
    data = b"".join(
        pack("<BHH", chamber + 1, inflate, deflate) for chamber, inflate, deflate in steps
    )
    return airbag(scope, 3, 0, b"\0\x01" + data.ljust(60, b"\0"))


def temperature(opcode: int, data: bytes = b"", *, length: int = 16) -> bytes:
    return record(BROADCAST, Family.TEMPERATURE, 0, opcode, data.ljust(length - 10, b"\0"))


def temperature_alarm(hour: int, minute: int, mode: int, gear: int, slave: int) -> bytes:
    return temperature(2, bytes((0, 0, hour, minute, 0, mode, gear, slave)), length=20)


def temperature_execution(mode: int, gear: int, duration: int, *, boost: bool = False) -> bytes:
    return temperature({0: 6, 1: 4, 2: 5}[mode], bytes((0, boost, gear, duration)))


def clock_fields(now: datetime, *, date_first: bool) -> bytes:
    date = (now.year % 100, now.month, now.day)
    time = (now.hour, now.minute, now.second, now.isoweekday())
    return bytes(map(bcd, (*date, *time) if date_first else (*time, *date)))


def password_check(family: Family, scope: bytes, mac: bytes, pin: bytes) -> bytes:
    if family == Family.BED:
        return bed_query(scope, 0x2B, b"\x0f" + mac + pin)
    if family == Family.TEMPERATURE:
        return temperature(0x0B, b"\0" + mac + pin, length=20)
    return record(scope, family, 2, 6 if family == Family.HUB else 0x11, b"\0" + mac + pin)


@dataclass(frozen=True, slots=True)
class Reply:
    scope: bytes
    family: Family
    operation: int
    opcode: int
    raw: bytes

    def is_kind(self, family: Family, operation: int, *opcodes: int) -> bool:
        return self.family == family and self.operation == operation and self.opcode in opcodes


def notification(data: bytes) -> Reply | None:
    # The APK handles an FFE1 callback as one message and does not check a trailer.
    if len(data) < 8 or data[4] not in Family:
        return None
    family = Family(data[4])
    if family == Family.SHORT:
        operation, opcode = data[5:7]
    elif family == Family.SAVED_PRESET:
        operation, opcode = 0, data[5]
    elif family == Family.BED:
        operation, opcode = data[5], data[7]
    else:
        operation, opcode = data[6:8]
    return Reply(data[:4], family, operation, opcode, data)


def saved_preset(reply: Reply) -> int | None:
    if not reply.is_kind(Family.SAVED_PRESET, 0, 6, 0x12):
        return None
    selector = reply.raw[7]
    if reply.opcode == 0x12:
        if selector >> 4 != 0xA:
            return None
        selector &= 0xF
    return {5: 0, 9: 1, 0xA: 2, 0xB: 3, 0xF: 4}.get(selector)


@dataclass(frozen=True, slots=True)
class BedAlarm:
    kind: str
    enabled: bool = False
    time: str = "00:00"
    weekdays: tuple[int, ...] = ()
    action: int = 0
    massage: bool = False
    ring: bool = False


def bed_alarm(reply: Reply) -> BedAlarm | None:
    data = reply.raw
    if len(data) < 9:
        return None
    if reply.is_kind(Family.SHORT, 0, 3):
        return BedAlarm({0: "standard", 0x10: "speaker", 0x20: "speaker"}.get(data[8], "unknown"))
    if not reply.is_kind(Family.SHORT, 0, 4) or len(data) < 17:
        return None
    kind = {
        0x0F: "standard",
        0x1F: "speaker",
        0x2F: "speaker",
        0xAF: "standard",
        0xA1: "speaker",
        0xA2: "speaker",
    }.get(data[8], "unknown")
    return BedAlarm(
        kind,
        enabled=data[8] in (0x0F, 0x1F, 0x2F),
        time=f"{data[9]:02x}:{data[10]:02x}",
        weekdays=_weekdays(data[12]),
        action=data[14],
        massage=data[15] == 1,
        ring=bool(data[16]),
    )


def _weekdays(mask: int) -> tuple[int, ...]:
    return tuple(day for day in range(7) if mask & (2 << day))


@dataclass(frozen=True, slots=True)
class MassageSettings:
    back: int | None = None
    legs: int | None = None
    frequency: int | None = None
    timer: int | None = None


def bed_massage_settings(reply: Reply) -> MassageSettings | None:
    data = reply.raw
    if reply.is_kind(Family.SHORT, 0, 0x1C) and len(data) >= 13 and data[8] == 4:
        return MassageSettings(*data[9:12], data[12] + 1)
    if reply.family != Family.BED or reply.operation != 0 or len(data) < 9:
        return None
    part, opcode = data[7:9]
    if part == 1 and opcode in (0, 0x1E, 0x1F, 0x20):
        return MassageSettings(back=opcode - 0x1D if opcode else 0)
    if part == 2 and opcode in (0, 0x21, 0x22, 0x23):
        return MassageSettings(legs=opcode - 0x20 if opcode else 0)
    if part == 3 and 0x24 <= opcode <= 0x27:
        return MassageSettings(frequency=opcode - 0x23)
    if part == 0 and 0x16 <= opcode <= 0x18:
        return MassageSettings(timer=opcode - 0x15)
    if part == 0 and opcode == 0x1C:
        return MassageSettings(0, 0, 0, 0)
    return None


def remote_pairing(reply: Reply) -> str | None:
    if reply.family != Family.HUB or len(reply.raw) < 11 or reply.opcode != 5:
        return None
    return {(2, 3): "pairing", (3, 1): "cancelled", (3, 2): "completed"}.get(
        (reply.operation, reply.raw[10])
    )


@dataclass(frozen=True, slots=True)
class SlotReport:
    index: int
    kind: int
    position: int
    scope: bytes
    status: int


def slot_report(reply: Reply) -> SlotReport | None:
    data = reply.raw
    if reply.is_kind(Family.SHORT, 0, 0x27) and len(data) >= 18 and data[8] in (2, 0x12):
        return SlotReport(data[9], data[10] & 15, data[10] >> 4, data[13:17][::-1], data[17])
    return None


def airbag_sequence_reply(reply: Reply) -> Sequence | None:
    if reply.is_kind(Family.AIRBAG, 2, 1):
        start = 9
    elif reply.is_kind(Family.AIRBAG, 3, 0):
        start = 10
    else:
        return None
    if len(reply.raw) < start + 60:
        return None
    rows = (unpack_from("<BHH", reply.raw, start + i * 5) for i in range(12))
    return tuple(
        (chamber - 1, inflate, deflate) for chamber, inflate, deflate in rows if 1 <= chamber <= 12
    )


@dataclass(frozen=True, slots=True)
class AutofitSchedule:
    enabled: bool
    start: str = "00:00"
    end: str = "00:00"
    weekdays: tuple[int, ...] = ()


def airbag_autofit_schedule(reply: Reply) -> AutofitSchedule | None:
    if not (reply.is_kind(Family.AIRBAG, 2, 0x0C) or reply.is_kind(Family.AIRBAG, 3, 0x10)):
        return None
    data = reply.raw
    if len(data) < 10:
        return None
    if data[9] in (0, 0xA1):
        return AutofitSchedule(False)
    if data[9] != 1 or len(data) < 15:
        return None
    return AutofitSchedule(
        True,
        f"{data[10]:02x}:{data[11]:02x}",
        f"{data[12]:02x}:{data[13]:02x}",
        _weekdays(data[14]),
    )


@dataclass(frozen=True, slots=True)
class TemperatureSchedule:
    mode: int
    flags: int
    cold: int
    cold_slave: int
    hot: int
    hot_slave: int
    cold_duration: int
    hot_duration: int

    def encode(self) -> bytes:
        return temperature(
            0x12,
            bytes(
                (
                    0,
                    self.mode,
                    self.flags,
                    self.cold,
                    self.cold_slave,
                    self.hot,
                    self.hot_slave,
                    self.cold_duration,
                    self.hot_duration,
                )
            ),
            length=20,
        )


def temperature_schedule(reply: Reply) -> TemperatureSchedule | None:
    if reply.is_kind(Family.TEMPERATURE, 0, 0x11, 0x12) and len(reply.raw) >= 17:
        fields = reply.raw[9:17]
        return TemperatureSchedule(*fields)
    return None


def temperature_state(reply: Reply) -> int | None:
    if reply.is_kind(Family.TEMPERATURE, 0, 0, 1) and len(reply.raw) >= 17:
        # Info packs alarm flags into the high nibble. The separate state event
        # uses the entire byte, including fault codes such as over-current.
        return reply.raw[9] & 15 if reply.opcode == 0 else reply.raw[9]
    return None


def temperature_execution_reply(reply: Reply) -> tuple[int, int] | None:
    if reply.is_kind(Family.TEMPERATURE, 0, 4, 5, 6) and len(reply.raw) >= 11:
        return {4: 1, 5: 2, 6: 0}[reply.opcode], reply.raw[10]
    return None


@dataclass(frozen=True, slots=True)
class TemperatureHistory:
    mode: int
    cold_gear: int
    cold_duration: int
    hot_gear: int
    hot_duration: int
    subordinate_gear: int


def temperature_history(reply: Reply) -> TemperatureHistory | None:
    if reply.is_kind(Family.TEMPERATURE, 0, 0x0A) and len(reply.raw) >= 15:
        return TemperatureHistory(*reply.raw[9:15])
    return None
