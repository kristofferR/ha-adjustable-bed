"""Okin N-frame wire codec.

Every command is one frame: ``N 02 <N-byte big-endian command word>``, so a
frame is ``N + 2`` bytes long. Handset command words are bit masks: each set bit
is one held key, and the all-zero word releases every key (STOP). App profiles
may instead carry action words, including a separate preset STOP. Profiles use
32-bit (``04 02``), 40-bit, 48-bit, 64-bit or 96-bit words; the word's width is
profile data, never inferred from a key.

The 96-bit (CST) routes carry two independently routed 32-bit fields and 32
zero bits. The 40-bit routes carry a 32-bit key word followed by one
profile-specific selector byte. Several of
them also send 64-bit ``08 02`` frames for a few lights and massage keys,
two-byte ``00 <code>`` requests, ``04 E0`` setting frames, ``03 F0`` position
targets, a ``07 04`` clock and ``07 05`` or ``08 05`` alarm frames. What a
request or setting means, and how an app derives its clock and alarm fields,
is profile data.

Two transports carry the frame. The plain route writes it to the Okin write
characteristic. RF-Gateway receivers and revision-0 Leggett boxes take the same
32-bit word in an 8-byte envelope, ``E5 FE 16 <word> checksum``, where the
checksum is the inverted low byte of the sum of every earlier byte.

Which words an app sends, with which timing and release, belongs to its profile
(``profiles/okin_nframe.py``), never to this module.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from ..const import (
    LEGGETT_OKIN_NOTIFY_CHAR_UUID,
    LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID,
    OKIMAT_SERVICE_UUID,
    OKIMAT_WRITE_CHAR_UUID,
    OKIN_POSITION_NOTIFY_CHAR_UUID,
    OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID,
    OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
)

SERVICE_UUID: Final = OKIMAT_SERVICE_UUID
WRITE_UUID: Final = OKIMAT_WRITE_CHAR_UUID
# Okimat boxes report head and foot positions here.
POSITION_UUID: Final = OKIN_POSITION_NOTIFY_CHAR_UUID
# Leggett boxes: LED/status notifications, and the characteristic whose
# presence selects the plain (revision-1) frame over the envelope (revision 0).
STATUS_UUID: Final = LEGGETT_OKIN_NOTIFY_CHAR_UUID
REVISION_SELECTOR_UUID: Final = LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID
# Leggett settings channel and the write that opens it after subscribing.
SETTINGS_WRITE_UUID: Final = OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID
SETTINGS_NOTIFY_UUID: Final = OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID
SETTINGS_INIT: Final = b"\x01\x02"

WIDTHS: Final = frozenset({4, 5, 6, 8, 12})
GATEWAY_HEADER: Final = b"\xe5\xfe\x16"


def frame(word: int, width: int = 4) -> bytes:
    """Encode one command word as ``width 02 <word>``."""
    if width not in WIDTHS:
        raise ValueError(f"Unsupported command word width: {width} bytes")
    if isinstance(word, bool) or not isinstance(word, int) or not 0 <= word < 1 << (8 * width):
        raise ValueError(f"Command word must be an unsigned {8 * width}-bit integer")
    return bytes((width, 0x02)) + word.to_bytes(width, "big")


def frame40(key: int, selector: int = 0) -> bytes:
    """Encode a 40-bit frame: the 32-bit key word, then the selector byte."""
    if isinstance(key, bool) or not isinstance(key, int) or not 0 <= key <= 0xFFFFFFFF:
        raise ValueError("Key word must be an unsigned 32-bit integer")
    if not 0 <= selector <= 0xFF:
        raise ValueError("Selector must be one byte")
    return frame(key << 8 | selector, 5)


def frame96(primary: int, secondary: int = 0) -> bytes:
    """Encode a 96-bit CST frame: two 32-bit fields, then 32 zero bits."""
    for value in (primary, secondary):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
            raise ValueError("CST fields must be unsigned 32-bit integers")
    return frame(primary << 64 | secondary << 32, 12)


def request(code: int) -> bytes:
    """Encode a two-byte ``00 <code>`` request."""
    return bytes((0x00, code))


def massage_setting(selector: int, level: int, side: int = 0) -> bytes:
    """Encode Alya's ``03 03 selector level side`` setting record."""
    return bytes((0x03, 0x03, selector, level, side))


def extended(parameter: int, value: int, value2: int = 0) -> bytes:
    """Encode a 6-byte ``04 E0`` setting frame: light, massage level or timer."""
    return bytes((0x04, 0xE0, parameter, value, value2, 0x00))


def position_target(axis: int, target: int) -> bytes:
    """Encode a 5-byte ``03 F0`` position target."""
    return bytes((0x03, 0xF0, axis, target, 0x00))


def record(opcode: int, fields: Sequence[int]) -> bytes:
    """Encode a ``count opcode fields`` setting record of seven or eight field bytes.

    The opcode's meaning is app data: ``04`` is the clock, ``05`` the alarm, and
    ``06`` SIMMONS SmartBed's second alarm slot but Serenity's clock.
    """
    if len(fields) not in (7, 8):
        raise ValueError("A setting record carries seven or eight bytes")
    return bytes((len(fields), opcode, *fields))


def parameter_record(opcode: int, fields: Sequence[int], *, size: int | None = None) -> bytes:
    """Encode a parameter record; some operations declare a different size."""
    if len(fields) > 255:
        raise ValueError("A parameter record carries at most 255 field bytes")
    return bytes((len(fields) if size is None else size, opcode, *fields))


def device_name_record(name: str) -> bytes:
    """RÖWA's UTF-8 name, prefixed by its UTF-16 code-unit count modulo 256."""
    units = len(name.encode("utf-16-le")) // 2
    return bytes((units & 255, 4)) + name.encode("utf-8")


def clock(fields: Sequence[int]) -> bytes:
    """Encode the 9-byte ``07 04`` clock frame from seven date and time bytes.

    Apps differ in how they derive the bytes (year and month bases).
    """
    if len(fields) != 7:
        raise ValueError("The clock frame carries seven date and time bytes")
    return record(0x04, fields)


def unprefixed_clock(fields: Sequence[int]) -> bytes:
    """The CB25 clock carries only a field count before its seven bytes."""
    if len(fields) != 7:
        raise ValueError("A clock frame carries exactly seven fields")
    return bytes((7, *fields))


def alarm(fields: Sequence[int], slot: int = 1, *, reserved: int | None = None) -> bytes:
    """Encode a slot record: opcodes ``05``/``06``/``07`` for slots 1/2/3.

    Supported slots and field meanings belong to the app profile. N32 appends
    a reserved byte outside the counted record; other routes omit it.
    """
    if slot not in (1, 2, 3):
        raise ValueError("Alarm slot must be 1, 2 or 3")
    encoded = record(0x04 + slot, fields)
    return encoded if reserved is None else encoded + bytes((reserved,))


@dataclass(frozen=True, slots=True)
class AlarmReport:
    """Raw fields of an A5 0C/0D/0E slot reply; app normalization is separate."""

    slot: int
    week: int
    mode: int
    hour: int
    minute: int
    enabled: int
    ab: int
    soft: int


def parse_alarm(data: bytes) -> AlarmReport | None:
    """Decode a complete slot reply, rejecting the app's unsafe short frames."""
    if len(data) < 12 or data[0] != 0xA5 or data[1] not in (0x0C, 0x0D, 0x0E):
        return None
    return AlarmReport(data[1] - 11, *data[4:8], *data[9:12])


def word_of(data: bytes) -> int:
    """Return the 32-bit command word of a plain frame."""
    if len(data) != 6 or data[:2] != b"\x04\x02":
        raise ValueError("Expected a 6-byte 32-bit Okin frame")
    return int.from_bytes(data[2:], "big")


def gateway_frame(word: int) -> bytes:
    """Wrap a 32-bit command word in the 8-byte RF-Gateway (revision-0) envelope."""
    body = GATEWAY_HEADER + frame(word)[2:]
    return body + bytes(((~sum(body)) & 0xFF,))


def legacy_handset_feedback(
    data: bytes, flags: int, *, froli: bool, revision_one: bool,
) -> tuple[int, int | None] | None:
    """Apply a Froli or legacy RÖWA notification to the previous LED mask."""
    if len(data) < 4:
        return None
    if revision_one and not froli:
        width, offset, opcode = data[0], 2, data[1]
        if width >= 0x80:
            return None
    else:
        width, offset, opcode = (data[0] & 0x0F) - 1, 3, data[2]
        if froli and len(data) < width + 4:
            return None
    if width < 1 or len(data) < offset + width:
        return None

    payload = data[offset : offset + width]
    if opcode == 0x0B:
        half = width // 2
        if not half:
            return None
        if froli and width % 2:
            payload = payload[1:]
        state, mask = payload[:half], payload[half : half * 2]
        updated = int.from_bytes(state[-8:], "big") & int.from_bytes(mask[-8:], "big")
        if froli:
            return (updated & ~0x200) | (flags & 0x200), None
        return updated, payload[-1] if width % 2 else None

    value = int.from_bytes(payload[-8:], "big")
    if froli and value & 0xFFF == 0xFFF:
        value &= ~0xFFF
    match opcode:
        case 0x06:
            return flags | value, None
        case 0x07 | 0x09:
            return flags & ~value, None
        case 0x08 if width != 6:
            return flags ^ value, None
        case _:
            return flags, None


def legacy_handset_range(data: bytes) -> int | None:
    """Return the legacy RÖWA auxiliary Range value as a signed byte."""
    if len(data) >= 3 and 0 < data[0] < 0x80 and data[1] == 0x03:
        return int.from_bytes(data[2:3], signed=True)
    return None


STOP: Final = frame(0)


def parse_position(data: bytes) -> tuple[int, int] | None:
    """Return raw (head, foot) positions: little-endian at bytes 3-4 and 5-6."""
    if len(data) < 7:
        return None
    return data[3] | (data[4] << 8), data[5] | (data[6] << 8)


def parse_vispring_led(data: bytes, *, plain: bool, previous: int) -> tuple[int, int | None] | None:
    """Apply one Vispring LED update and return its optional unsigned status."""
    if len(data) < 4:
        return None
    offset = 2 if plain else 3
    size = int.from_bytes(data[:1], signed=True) if plain else (data[0] & 0x0F) - 1
    if not 0 <= size <= len(data) - offset:
        return None
    payload = data[offset : offset + size]
    opcode = data[offset - 1]
    # The Java accumulator keeps the low 64 bits as each byte is shifted in.
    mask = int.from_bytes(payload[-8:])
    status = None
    if opcode == 0x06:
        previous |= mask
    elif opcode in (0x07, 0x09):
        previous &= ~mask
    elif opcode == 0x08 and size != 6:
        previous ^= mask
    elif opcode == 0x0B:
        half = size // 2
        previous = int.from_bytes(payload[:half][-8:]) & int.from_bytes(payload[half : 2 * half][-8:])
        status = payload[-1] if size % 2 else None
    return previous, status


def parse_vispring_range(data: bytes) -> int | None:
    """Decode the signed, unitless value from the Vispring CSS Range reply."""
    if len(data) >= 3 and 0 < data[0] < 0x80 and data[1] == 0x03:
        return int.from_bytes(data[2:3], signed=True)
    return None


def parse_status(data: bytes) -> tuple[int, int] | None:
    """Reconstruct the Leggett Prodigy LED mask and signed status byte."""
    if len(data) < 4:
        return None

    size = data[0] & 0x0F
    if len(data) < size + 3:
        return None

    led_mask = 0
    for index in range(min(max(size - 2, 0), 4)):
        led_mask = (led_mask << 8) | data[index + 2]

    status = data[6] if size > 5 else -1
    if status >= 0x80:
        status -= 0x100

    def read_unsigned(offset: int, count: int) -> int:
        return int.from_bytes(data[offset : offset + count], "big")

    opcode = data[2]
    if opcode == 6:
        led_mask |= read_unsigned(3, size)
    elif opcode in (7, 9):
        led_mask &= ~read_unsigned(3, size)
    elif opcode == 8 and size != 6:
        led_mask ^= read_unsigned(3, size)
    elif opcode == 11:
        half = size >> 1
        offset = 3 + (size & 1)
        led_mask = (read_unsigned(offset + half, half) & read_unsigned(offset, half) & ~0x200) | (
            led_mask & 0x200
        )

    return led_mask & 0xFFFFFFFF, status


@dataclass(frozen=True, slots=True)
class SmartRemoteLed:
    """The OKIN smart remote's accumulated LED word and optional status byte."""

    mask: int = 0
    status: int | None = None

    def update(self, data: bytes, *, compact: bool) -> SmartRemoteLed | None:
        """Apply one complete LED record using the link's selected format."""
        if len(data) < 4:
            return None
        offset = 2 if compact else 3
        size = data[0] if compact else (data[0] & 0x0F) - 1
        if not 0 <= size <= min(len(data) - offset, 0x7F):
            return None
        opcode = data[offset - 1]
        payload = data[offset : offset + size]
        if opcode == 0x0B:
            half = size // 2
            mask = int.from_bytes(payload[:half], "big") & int.from_bytes(payload[half : 2 * half], "big")
            return SmartRemoteLed(mask & 0xFFFFFFFFFFFFFFFF, payload[-1] if size % 2 else self.status)
        word = int.from_bytes(payload[-8:], "big")
        if opcode == 0x06:
            return SmartRemoteLed(self.mask | word, self.status)
        if opcode in (0x07, 0x09):
            return SmartRemoteLed(self.mask & ~word, self.status)
        if opcode == 0x08 and size != 6:
            return SmartRemoteLed(self.mask ^ word, self.status)
        return self


def parse_smart_remote_range(data: bytes) -> int | None:
    """Read the Smart Remote's signed CSS Range display byte."""
    if len(data) < 3 or not 1 <= data[0] <= 0x7F or data[1] != 0x03:
        return None
    return int.from_bytes(data[2:3], "big", signed=True)


def smart_remote_name(name: str, *, css: bool) -> bytes:
    """Encode a local Bluetooth name for the selected Smart Remote name role."""
    value = name.encode("utf-8")
    if not 1 <= len(value) <= (18 if css else 20):
        raise ValueError("Bluetooth name length")
    return parameter_record(0x04, value) if css else value


def parse_receipt(data: bytes) -> int | None:
    """Return the status mask of a CU170 ``09 0B`` receipt, which repeats it twice."""
    if len(data) != 20 or data[:2] != b"\x09\x0b" or data[2:6] != data[6:10]:
        return None
    return int.from_bytes(data[2:6], "big")


def parse_bicoflex_feedback(
    data: bytes, mask: int, *, plain: bool,
) -> tuple[int, int | None] | None:
    """Update the BicoFlex key indicators and decode an optional status byte."""
    if len(data) < 4:
        return None
    size, opcode, offset = (data[0], data[1], 2) if plain else ((data[0] & 0x0F) - 1, data[2], 3)
    end = offset + size
    if size < 0 or (plain and size >= 0x80) or end > len(data):
        return None
    body = data[offset:end]
    if opcode == 0x0B:
        half = size // 2
        valid = int.from_bytes(body[:half][-8:], "big")
        active = int.from_bytes(body[half:half * 2][-8:], "big")
        return valid & active, body[-1] if size % 2 else None
    value = int.from_bytes(body[-8:], "big")
    if opcode == 0x06:
        mask |= value
    elif opcode in (0x07, 0x09):
        mask &= ~value
    elif opcode == 0x08 and size != 6:
        mask ^= value
    return mask, None


def parse_bicoflex_range(data: bytes) -> int | None:
    """Decode the auxiliary Range field as the app's signed byte."""
    if len(data) < 3 or not 1 <= data[0] < 0x80 or data[1] != 0x03:
        return None
    return int.from_bytes(data[2:3], "big", signed=True)


def parse_masked_feedback(data: bytes) -> int | None:
    """RÖWA's complete status/validity record; header byte zero is unchecked."""
    if len(data) < 10 or data[1] != 0x0B:
        return None
    return int.from_bytes(data[2:6], "big") & int.from_bytes(data[6:10], "big")


def prefixed_query(fields: Sequence[int], width: int = 8) -> bytes:
    """Encode a short ``width 02`` query whose fields are not a command word."""
    if width not in WIDTHS:
        raise ValueError("Unsupported command word width")
    return bytes((width, 0x02, *fields))


def calendar_record(opcode: int, fields: Sequence[int]) -> bytes:
    """Encode an ``opcode 80 01`` record with six binary calendar fields."""
    if len(fields) != 6:
        raise ValueError("A calendar record carries six fields")
    return bytes((opcode, 0x80, 0x01, *fields))


class MassageTimerParser:
    """Resident's current-chunk FE16 buffering and 09 0B timer selector.

    Matching short frames are rejected instead of reproducing the app's
    RangeError. Buffers are bounded to one chunk and reset by the session owner.
    """

    def __init__(self) -> None:
        self.pending: bytes = b""

    def feed(self, data: bytes) -> int | None:
        if len(data) < 3:
            return None
        assembled = self.pending + data
        if len(data) == 20 and data[1:3] == b"\xfe\x16":
            self.pending = data
            return None
        self.pending = b""
        if len(assembled) >= 11 and assembled[:2] == b"\x09\x0b":
            return assembled[10]
        return None


class SideRecordParser:
    """Two seven-byte side records, with current-chunk FE16 buffering.

    App profiles supply the accepted three-byte headers and interpret records.
    Reject truncated records instead of the source app's out-of-bounds access.
    The connection owner must discard this parser on each session boundary.
    """

    def __init__(self, headers: frozenset[bytes]) -> None:
        self.headers = headers
        self.pending = b""

    def feed(self, data: bytes) -> tuple[bytes, bytes, bytes] | None:
        if len(data) < 3:
            return None
        assembled = self.pending + data
        self.pending = b""
        if len(data) == 20 and data[1:3] == b"\xfe\x16":
            self.pending = data
            return None
        if len(assembled) < 17 or assembled[:3] not in self.headers:
            return None
        return assembled[:3], assembled[3:10], assembled[10:17]


def side_record_timer_bucket(value: int) -> int:
    """Convert the binary timer to a display bucket for two-record status."""
    return (value - 1) // 600 + 1 if 1 <= value <= 1800 else 0


def side_record_fields_match(first: bytes, second: bytes, *, massage: bool) -> bool:
    """Compare side record fields after the caller checks the record IDs."""
    if len(first) != 7 or len(second) != 7:
        return False
    if not massage:
        return first[1:] == second[1:]
    # The low timer byte is compared by bucket. The high byte stays exact.
    return (
        first[1] == second[1]
        and first[3:] == second[3:]
        and side_record_timer_bucket(int.from_bytes(first[1:3], "big"))
        == side_record_timer_bucket(int.from_bytes(second[1:3], "big"))
    )


def schedule_step(slot: int, step: int, delay_ticks: int, command: int, duration: int) -> bytes:
    """Comfort Enhancement 3's decimal-text indices and hexadecimal fields.

    Restrict to the nominal 13-byte domain. 0..99 is a formatter-width bound,
    not a claim about physical schedule capacity. The source can overflow or
    fail on odd widths; HA rejects those inputs before any writes.
    """
    for name, value, maximum in (("slot", slot, 99), ("step", step, 99),
                                  ("delay", delay_ticks, 0xFFFFFFFF),
                                  ("command", command, 0xFFFFFFFF), ("duration", duration, 255)):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
            raise ValueError(f"{name} outside the schedule wire-format domain")
    return bytes.fromhex(f"0b0d{slot:02d}{step:02d}{delay_ticks:08x}{command:08x}{duration:02x}")


def wrapped_setting(record: bytes) -> bytes:
    """Wrap a setting record in Shuda's fixed 05 02 envelope and zero suffix."""
    return b"\x05\x02" + record + b"\x00"


@dataclass(frozen=True, slots=True)
class ShortAlarmReport:
    """The five model fields in the 10-byte Shuda alarm reply."""

    slot: int
    week: int
    mode: int
    hour: int
    minute: int
    enabled: int


def parse_short_alarm(data: bytes) -> ShortAlarmReport | None:
    """Decode the short A5 0C/0D/0E form, which omits N32's tail fields."""
    if len(data) < 10 or data[0] != 0xA5 or data[1] not in (0x0C, 0x0D, 0x0E):
        return None
    week, mode, hour, minute = data[4:8]
    return ShortAlarmReport(data[1] - 0x0B, week, mode, hour, minute, data[9])


@dataclass(frozen=True, slots=True)
class CalmaAlarmReport:
    """The reported fields of the Calma receiver's single alarm slot."""

    repeat: int
    wake: int
    hour: int
    minute: int
    enabled: bool


@dataclass(frozen=True, slots=True)
class CalmaStatusReport:
    """Light and massage fields in the Calma receiver's bed status."""

    light: bool
    timer_bucket: int
    mode: int
    intensity_1: int
    intensity_2: int


def parse_calma_feedback(data: bytes) -> CalmaAlarmReport | CalmaStatusReport | bool | None:
    """Decode one complete Calma notification, with no carry-over between records."""
    if data.startswith(b"\xa5\x0c") and len(data) >= 17:
        return CalmaAlarmReport(
            data[4], data[5] if 1 <= data[5] <= 9 else 0, data[6], data[7], data[9] > 0,
        )
    if data.startswith(b"\xa5\xb0") and len(data) >= 16:
        return bool(data[13] & 1)
    if data.startswith(b"\xa5\x0b") and len(data) >= 16:
        timer = int.from_bytes(data[4:6], "big")
        return CalmaStatusReport(
            bool(data[13] & 1), (timer + 599) // 600 if 0 < timer <= 1800 else 0,
            data[6], data[7] & 1, data[8] & 1,
        )
    return None


@dataclass(frozen=True, slots=True)
class MassageReport:
    """A single-zone-pair A5 0B 0E status, in decoded app units."""

    seconds: int
    mode: int
    head: int
    foot: int


class SingleRecordParser:
    """One massage or alarm record with current-chunk FE16 buffering.

    A saved FE16 prefix cannot match any known header. Track only whether
    the selected list for dispatch carries that prefix.
    """

    def __init__(self) -> None:
        self.pending = False

    def feed(self, data: bytes) -> MassageReport | ShortAlarmReport | None:
        if len(data) < 3:
            return None
        prefixed = self.pending
        self.pending = len(data) == 20 and data[1:3] == b"\xfe\x16"
        if prefixed or self.pending:
            return None
        if data[:3] == b"\xed\x80\x03" and len(data) >= 10:
            week, mode, hour, minute = data[4:8]
            return ShortAlarmReport(1, week, mode, hour, minute, data[9])
        if data[:3] == b"\xa5\x0c\x0e":
            return parse_short_alarm(data)
        if data[:3] == b"\xa5\x0b\x0e" and len(data) >= 9:
            return MassageReport(
                int.from_bytes(data[4:6], "big"), data[6], (data[7] + 1) // 2, (data[8] + 1) // 2
            )
        return None


@dataclass(frozen=True, slots=True)
class FlexStatus:
    mask: int
    status: int | None
    determined: int
    toggled: int


def parse_flex_status(data: bytes, mask: int, *, k1: bool) -> FlexStatus | None:
    """Apply one Flex Remote LED update to the connection's previous mask."""
    if len(data) < 4:
        return None
    offset = 2 if k1 else 3
    size = int.from_bytes(data[:1], signed=True) if k1 else (data[0] & 0x0F) - 1
    if size < 0 or len(data) < offset + size:
        return None

    opcode = data[offset - 1]
    body = data[offset:offset + size]
    word = int.from_bytes(body[-8:], "big")
    status = None
    determined = toggled = 0
    if opcode == 6:
        mask |= word
        determined = word
    elif opcode in (7, 9):
        mask &= ~word
        determined = word
    elif opcode == 8 and size != 6:
        mask ^= word
        toggled = word
    elif opcode == 11:
        half = size // 2
        mask = int.from_bytes(body[max(0, half - 8):half], "big") & int.from_bytes(
            body[max(half, 2 * half - 8):2 * half], "big"
        )
        if size % 2:
            status = body[-1]
        if half:
            determined = 0xFFFFFFFFFFFFFFFF
    return FlexStatus(mask, status, determined, toggled)


def parse_flex_range(data: bytes) -> int | None:
    """Decode CSS selector 03 as the app's signed Range metadata."""
    if len(data) < 3 or not 0 < data[0] < 128 or data[1] != 3:
        return None
    return int.from_bytes(data[2:3], signed=True)
