"""Richmat 6E wire codec.

Every frame ends in ``sum8``, the low byte of the sum of the bytes before it.
A command is ``6E 01 side code sum8``; ``code 6E`` is the release (STOP). Other
second bytes select a function: queries, light timer and colour, countdown
alarm. Extended frames carry their own length: ``6E len 20 domain command
operation data sum8``; notifications, Good Vibe Sleep's settings and the Casper
Base and Hush Base apps' records put the length after ``20`` instead. ``6E 40``
notifications carry a two-byte length and end in a CRC-16/XMODEM. Nordic UART
routes take the bare command byte in every app that has both formats.

Legacy Richmat routes also frame the command behind a ``55`` or ``AA`` header,
and the RGB-strip remotes use ``04 len cmd 01 00 payload 00 00 sum8``. Which
transport, framing, codes and timing a bed uses belongs to its profile
(``profiles/richmat.py``), never to this module.
"""

from __future__ import annotations

import binascii
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from ..const import (
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
    RICHMAT_WILINKE_CHAR_UUIDS,
    RICHMAT_WILINKE_SERVICE_UUIDS,
)

TransportKey = Literal["n1", "w0", "w1", "w2", "w3", "w4", "w5"]
Framing = Literal["wilinke", "nordic", "prefix55", "prefixaa"]


@dataclass(frozen=True)
class Transport:
    """GATT roles of one transport. ``single`` transports take bare command bytes."""

    service_uuid: str
    write_uuid: str
    notify_uuid: str
    single: bool = False


_WILINKE_KEYS: Final[tuple[TransportKey, ...]] = ("w0", "w1", "w2", "w3", "w4", "w5")
TRANSPORTS: Final[dict[TransportKey, Transport]] = {
    "n1": Transport(
        NORDIC_UART_SERVICE_UUID, NORDIC_UART_WRITE_CHAR_UUID, NORDIC_UART_READ_CHAR_UUID, True
    ),
    **{
        key: Transport(service, *RICHMAT_WILINKE_CHAR_UUIDS[index])
        for index, (key, service) in enumerate(
            zip(_WILINKE_KEYS, RICHMAT_WILINKE_SERVICE_UUIDS, strict=True)
        )
    },
}

BED: Final = 0x6E
MATTRESS: Final = 0x5E
STOP: Final = 0x6E
COMPAT_STOP: Final = 0x5E
"""``^``: the stop some WiLinke remotes need instead of ``6E``."""
_HEADERS: Final[dict[Framing, int]] = {"wilinke": BED, "prefix55": 0x55, "prefixaa": 0xAA}


def frame(*values: int) -> bytes:
    """Append ``sum8``, then keep the low byte of every value, as the apps do."""
    return bytes(value & 0xFF for value in (*values, sum(values)))


def is_valid(data: bytes) -> bool:
    """Whether the last byte is the ``sum8`` of the others."""
    return len(data) >= 2 and sum(data[:-1]) & 0xFF == data[-1]


def is_valid_crc(data: bytes) -> bool:
    """Whether a ``6E 40`` frame ends in the big-endian CRC-16/XMODEM of the others."""
    return len(data) > 2 and binascii.crc_hqx(data[:-2], 0) == int.from_bytes(data[-2:], "big")


def _starts_with_valid_bed_record(data: bytes) -> bool:
    return (
        len(data) >= 4
        and data[:2] == b"\x6e\x20"
        and 4 <= (size := data[2]) <= len(data)
        and is_valid(data[:size])
    )


def _extended_record_size(first: int, second: int) -> int:
    return second if first == 0x20 else first if second == 0x20 else 0


_GENESIS_TEST_REPLY: Final = b"\x6e\x21\x00\x02"
_GENESIS_TEST_REPLY_SIZE: Final = 8


def _genesis_reply_prefix(data: bytes) -> bool:
    """The Genesis decoder restarts at every bed header."""
    return bool(data) and _GENESIS_TEST_REPLY.startswith(data[:4]) and BED not in data[1:]


def _bed_record_size(data: bytes) -> int:
    # The countdown's 16-bit minute value can put 20 in byte two of a short record.
    if len(data) < 3 or data[1] in (5, 6) or 0x20 not in data[1:3]:
        return 5
    size = _extended_record_size(data[1], data[2])
    return size if size >= 7 else 0


def _validated_record_size(data: bytes) -> int:
    """Return the size of the checksum-valid record at the start of a buffer."""
    if len(data) < 5 or data[0] != BED:
        return 0
    if (
        len(data) >= _GENESIS_TEST_REPLY_SIZE
        and _genesis_reply_prefix(data[:_GENESIS_TEST_REPLY_SIZE])
        and is_valid(data[:_GENESIS_TEST_REPLY_SIZE])
    ):
        return _GENESIS_TEST_REPLY_SIZE
    size = _bed_record_size(data)
    return size if 0 < size <= len(data) and is_valid(data[:size]) else 0


def _partial_record(data: bytes) -> bool:
    """Whether bytes at an established boundary could start an incomplete record."""
    return data[:1] == b"\x6e" and (
        len(data) < _bed_record_size(data)
        or (len(data) < _GENESIS_TEST_REPLY_SIZE and _genesis_reply_prefix(data))
    )


def _unvalidated_tail(data: bytes) -> bytes:
    """Skip complete records from a known boundary, leaving any unverified tail."""
    while size := _validated_record_size(data):
        data = data[size:]
    return data


_ALARM_BODY_SIZES: Final = (9, 7)


def _alarm_body_limit(data: bytes) -> int:
    """Check the known fields of a possibly incomplete alarm list body."""
    if (
        not 1 <= data[0] <= 7
        or (len(data) > 1 and data[1] not in (0, 1, 2))
        or (len(data) > 2 and data[2] > 23)
        or (len(data) > 3 and data[3] > 59)
    ):
        return 0
    extended = (len(data) < 2 or data[1] == 1) and (len(data) < 5 or data[4] == 0)
    return 9 if extended else 7


def _alarm_body_size(data: bytes, limit: int) -> int:
    """Validate the opening body against the missing reply header and its boundary."""
    for size in _ALARM_BODY_SIZES:
        if size <= min(len(data), limit):
            # Swapping length and 20 in the two header orders leaves sum8 equal.
            header = bytes((BED, size + 6, 0x20, 5, 1, 2))
            if is_valid(header + data[:size]):
                tail = _unvalidated_tail(data[size:])
                if not tail or _partial_record(tail):
                    return size
    return 0


def _alarm_command(data: bytes, size: int) -> bool:
    """Recognize countdown and clock writes that contain private fields."""
    if size == 5 and len(data) >= 3:
        return data[1] == 6 or (data[1] == 5 and (len(data) == 3 or data[3] == 0))
    return len(data) >= 6 and (size, data[3:6]) in (
        (12, b"\x08\x02\x01"), (13, b"\x08\x03\x01"),
    )


class PrivateRecordFilter:
    """Identify private fields even when the header or content spans callbacks."""

    def __init__(
        self,
        *,
        hide_unknown_fragments: bool = False,
        command_readback: bool = False,
        check_initial_alarm_body: bool = False,
        check_alarm_commands: bool = False,
    ) -> None:
        self._prefix = b""
        self._remaining = 0
        self._hide_unknown_fragments = hide_unknown_fragments
        self._command_readback = command_readback
        self._check_initial_alarm_body = check_initial_alarm_body
        self._alarm_body_prefix = b""
        self._check_alarm_commands = check_alarm_commands
        self._frame_prefix = b""
        self._genesis_fragments: tuple[bytes, ...] = ()

    def assemble_genesis(self, data: bytes) -> tuple[bytes, ...]:
        """Hold a split component-test reply until it can pass the normal privacy filter."""
        if not self._hide_unknown_fragments or not data:
            return (data,)
        previous = self._genesis_fragments
        self._genesis_fragments = ()
        if self._frame_prefix:
            size = _validated_record_size(self._frame_prefix + data)
            consumed = size - len(self._frame_prefix)
            if consumed > 0:
                return (*previous, data[:consumed], *self._buffer_genesis_tail(data[consumed:]))
        if not previous:
            if self._remaining or self._prefix or self._frame_prefix:
                return (data,)
            return self._buffer_genesis_tail(data)
        fragments = (*previous, data)
        candidate = b"".join(fragments)
        if size := _validated_record_size(candidate):
            if size == _GENESIS_TEST_REPLY_SIZE and _genesis_reply_prefix(candidate[:size]):
                return (candidate[:size], *self._buffer_genesis_tail(candidate[size:]))
            # A lone 6E can also start ordinary public feedback before the report.
            consumed = size - (len(candidate) - len(data))
            return (*previous, data[:consumed], *self._buffer_genesis_tail(candidate[size:]))
        if _partial_record(candidate) and not _validated_record_size(data):
            self._genesis_fragments = fragments
            return ()
        # An invalid or interrupted candidate still goes through ordinary redaction.
        return (*previous, *self._buffer_genesis_tail(data))

    def _buffer_genesis_tail(self, data: bytes) -> tuple[bytes, ...]:
        tail = _unvalidated_tail(data)
        if len(tail) < _GENESIS_TEST_REPLY_SIZE and _genesis_reply_prefix(tail):
            self._genesis_fragments = (tail,)
            data = data[: len(data) - len(tail)]
        return (data,) if data else ()

    def feed(self, data: bytes, *, fragmented: bool = True) -> bool:
        # A raw subscription may start after the first private record's header.
        initial_alarm = False
        if data and (self._check_initial_alarm_body or self._alarm_body_prefix):
            data, initial_alarm = self._consume_opening_alarm_body(data, fragmented=fragmented)
        sensitive = initial_alarm or self._remaining > 0
        if self._check_alarm_commands or self._hide_unknown_fragments:
            sensitive = self._advance_record_boundary(data, fragmented=fragmented) or sensitive
        self._remaining = max(0, self._remaining - len(data))
        stream = self._prefix + data
        # Notify selection is property-based. No single UUID identifies this channel.
        self._prefix = b""
        offset = stream.find(b"\x6e")
        while offset >= 0:
            if len(stream) - offset < 5:
                self._prefix = stream[offset:]
                break
            if stream[offset:offset + 5] in (b"\x6e\x07\x01\x01\x77", b"\x6e\x07\x01\x02\x78"):
                sensitive = True
            first, second = stream[offset + 1:offset + 3]
            if self._command_readback and first in (5, 6) and is_valid(stream[offset:offset + 5]):
                sensitive = True
            size = _extended_record_size(first, second)
            fields = stream[offset + 3:offset + 5]
            if size >= 7 and (
                fields in (b"\x05\x01", b"\x06\x03")
                or (self._command_readback and fields[0] == 8)
            ):
                sensitive = True
                self._remaining = max(self._remaining, offset + size - len(stream))
            offset = stream.find(b"\x6e", offset + 1)
        return sensitive or self._hide_unknown_fragments and bool(_unvalidated_tail(data))

    def _consume_opening_alarm_body(self, data: bytes, *, fragmented: bool) -> tuple[bytes, bool]:
        """Mask possible opening alarm fragments and resume at a checked record boundary."""
        self._check_initial_alarm_body = False
        previous = self._alarm_body_prefix
        self._alarm_body_prefix = b""
        candidate = previous + data
        limit = _alarm_body_limit(candidate)
        if fragmented and len(candidate) < limit and not _validated_record_size(data):
            # Seven bytes can pass sum8 while still being a prefix of the nine-byte body.
            self._alarm_body_prefix = candidate
            return b"", True
        if size := _alarm_body_size(candidate, limit):
            return candidate[size:], size > len(previous)
        # An interrupted candidate stays private unless this callback starts a verified record.
        return data, bool(previous) and not _validated_record_size(data)

    def _advance_record_boundary(self, data: bytes, *, fragmented: bool) -> bool:
        """Continue a candidate record and recognize sensitive commands at frame boundaries."""
        sensitive = False
        if fragmented and self._frame_prefix:
            continued = self._frame_prefix + data
            size = _bed_record_size(self._frame_prefix)
            if self._check_alarm_commands and size in (12, 13) and _alarm_command(self._frame_prefix, size):
                # Clock fields can look like a complete short record on their own.
                sensitive = True
                data = continued if len(continued) < size else continued[size:]
            elif _validated_record_size(continued) or (
                _partial_record(continued) and not _validated_record_size(data)
            ):
                data = continued
        while size := _validated_record_size(data):
            sensitive = _alarm_command(data[:size], size) or sensitive
            data = data[size:]
        self._frame_prefix = data if fragmented and _partial_record(data) else b""
        return self._check_alarm_commands and (
            sensitive or (bool(self._frame_prefix) and _alarm_command(data, _bed_record_size(data)))
        )


def _short_checked_payload(record: bytes) -> bool:
    """An incomplete checked payload aborts XP dispatch after earlier replies."""
    size = len(record)
    if record[1] == 0x40:
        if size >= 8 or not is_valid_crc(record) or record[4] != 1:
            return False
        return size < 7 or (record[6] in (2, 3) and record[5] in (1, 2, 3, 4, 5))
    if not is_valid(record):
        return False
    if record[1] == 0x21:
        return size < 6 and record[3] == 0x0F
    if size < 6:
        return True
    group, command, operation = record[3:6]
    if (group, command) == (5, 1):
        return size < 12
    if operation not in (2, 3):
        return False
    return (
        (group == 6 and command == 3 and size < 8)
        or (group == 6 and command == 5 and size == 8)
        or (group == 11 and command in (1, 2, 4) and size < 8)
    )


class NextHeaderBuffer:
    """Passive receive envelope used by Flexx Motion's ordinary dispatcher.

    Common records end at the next header or the current notification's end;
    they have no general checksum check and are NOT fixed-length reassembled.
    ``20`` records use byte 2 as total length and require sum8. Desk (``21``)
    and firmware (``40``) records are consumed without exposing their payloads.
    Garvee disables this extra framing and passes those prefixes as common records.
    TOP CARE also treats the whole remainder as a single common record.

    Impossible lengths discard pending input by default. Thrive Sleep and
    TOP CARE scan for the next header after a short positive ``20`` length.
    TOP CARE also checks a new notification boundary when a fragment fails.
    A truncated ``40`` header waits safely for byte 3. The caller owns the
    profile's residual-data expiry timer and calls expire.
    """

    def __init__(
        self,
        *,
        length_prefixed_non_bed: bool = True,
        resync_short_bed_records: bool = False,
        split_common_at_header: bool = True,
        recover_at_notification_boundary: bool = False,
        strict_batch: bool = False,
    ) -> None:
        self.pending = bytearray()
        self._length_prefixed_non_bed = length_prefixed_non_bed
        self._resync_short_bed_records = resync_short_bed_records
        self._split_common_at_header = split_common_at_header
        self._recover_at_notification_boundary = recover_at_notification_boundary
        self._strict_batch = strict_batch

    def feed(self, data: bytes) -> list[bytes]:
        """Return only common and checksum-valid bed records, without state decoding."""
        if (
            self._recover_at_notification_boundary
            and self.pending
            and _starts_with_valid_bed_record(data)
            and not _starts_with_valid_bed_record(bytes(self.pending) + data)
        ):
            # A complete frame at a callback boundary can replace a damaged fragment.
            self.pending.clear()
        self.pending.extend(data)
        records: list[bytes] = []
        aborted = False
        while len(self.pending) >= 3:
            try:
                start = self.pending.index(BED)
            except ValueError:
                self.pending.clear()
                break
            del self.pending[:start]
            if len(self.pending) < 3:
                break
            kind = self.pending[1]
            non_bed = self._length_prefixed_non_bed and kind in (0x21, 0x40)
            if non_bed and kind == 0x40:
                if len(self.pending) < 4:
                    if self._strict_batch:
                        return []
                    break
                size = int.from_bytes(self.pending[2:4], "big")
                minimum = 6  # Header, type, two length bytes, two CRC bytes.
            elif kind == 0x20 or non_bed:
                size = self.pending[2]
                minimum = 4  # Header, type, length, checksum.
            else:
                next_header = self.pending.find(BED, 1) if self._split_common_at_header else -1
                size = len(self.pending) if next_header == -1 else next_header
                minimum = 1
            if size < minimum:
                # +XP BASE extracts a whole batch before dispatch. A positive
                # short record still advances, but a stalled batch emits nothing.
                if self._strict_batch:
                    if not size:
                        self.pending.clear()
                        return []
                    del self.pending[:size]
                    continue
                if self._resync_short_bed_records and kind == 0x20 and size > 0:
                    del self.pending[:size]
                    continue
                self.pending.clear()
                break
            if len(self.pending) < size:
                break
            record = bytes(self.pending[:size])
            del self.pending[:size]
            if self._strict_batch and (non_bed or kind == 0x20) and _short_checked_payload(record):
                # Extraction finishes before dispatch. Consume the rest of this
                # batch without accepting a later capability or acknowledgement.
                aborted = True
            if not aborted and not non_bed and (kind != 0x20 or is_valid(record)):
                records.append(record)
        return records

    def expire(self) -> None:
        """Discard residual input on expiry, disconnect or subscription replacement."""
        self.pending.clear()


def decode_motor_travel(record: bytes) -> tuple[int, float] | None:
    """Return the reported motor type and travel in inches from a validated record."""
    if (
        len(record) < 11
        or record[:2] != b"\x6e\x20"
        or record[3:5] != b"\x01\x02"
        or record[5] not in (2, 3)
    ):
        return None
    return record[9], int.from_bytes(record[7:9], "big") / 10


def command(code: int, side: int = 0, *, header: int = BED) -> bytes:
    """``6E 01 side code sum8``: every motor, preset, light and massage button."""
    return frame(header, 0x01, side, code)


def encode(framing: Framing, code: int) -> bytes:
    """A command in one route's framing; Nordic routes send the bare code."""
    if framing == "nordic":
        return bytes((code & 0xFF,))
    return command(code, header=_HEADERS[framing])


# Function selectors: (header, function, argument) replacing ``6E 01 side``.
FUNCTION_PREFIXES: Final[dict[str, tuple[int, int, int]]] = {
    "deviceFunctionItemExitLimit": (BED, 0x02, 0x01),
    "deviceFunctionItemCheckClock": (BED, 0x08, 0x01),
    "deviceFunctionItemCheckLight": (BED, 0x0A, 0x00),
    "deviceFunctionItemCheckMusic": (BED, 0x15, 0x01),
    "deviceFunctionItemCheckAroma": (BED, 0x1A, 0x00),
    "deviceFunctionItemCheckMattress": (MATTRESS, 0x1A, 0x00),
    "deviceFunctionItemCheckSnore": (BED, 0x21, 0x00),
    "deviceFunctionItemCheckSpeech": (BED, 0x22, 0x00),
    "deviceFunctionItemCheckDetection": (BED, 0x9A, 0xC0),
    "deviceFunctionItemSendStartDetection": (BED, 0x88, 0xC2),
    "deviceFunctionItemQueryVersion": (BED, 0x9A, 0x00),
    "deviceFunctionVersionOneBedCurrentMode": (BED, 0x9A, 0x10),
    "deviceFunctionVersionOneMotor1CurrentAngle": (BED, 0x9A, 0x30),
    "deviceFunctionVersionOneMotor2CurrentAngle": (BED, 0x9A, 0x30),
    "deviceFunctionVersionOneMotor3CurrentAngle": (BED, 0x9A, 0x30),
    "deviceFunctionVersionOneMotor4CurrentAngle": (BED, 0x9A, 0x30),
    "deviceFunctionVersionOneCurrentMassageMode": (BED, 0x9A, 0xA0),
    "deviceFunctionVersionOneCurrentBedLightStatus": (BED, 0x9A, 0xB0),
}


def function(code: int, side: int = 0, *, action: str = "", single: bool = False) -> bytes:
    """A catalog action: its function selector, or a side-scoped command."""
    if single:
        return bytes((code & 0xFF,))
    return frame(*FUNCTION_PREFIXES.get(action, (BED, 0x01, side)), code)


def record_20_len(domain: int, command_id: int, operation: int, data: Iterable[int]) -> bytes:
    """Extended domain record: ``6E 20 len domain command operation data sum8``.

    The app inserts ``len``, which counts the whole frame, at list index 2.
    """
    body = (domain, command_id, operation, *data)
    return frame(BED, 0x20, len(body) + 4, *body)


def record_len_20(domain: int, command_id: int, operation: int, data: Iterable[int]) -> bytes:
    """Extended domain record with total length preceding the 20 selector."""
    body = (domain, command_id, operation, *data)
    return frame(BED, len(body) + 4, 0x20, *body)


Record = Callable[[int, int, int, Iterable[int]], bytes]


def time_sync(
    now: datetime,
    zone: datetime | None = None,
    *,
    build: Record = record_20_len,
    first_hex: bool = False,
) -> tuple[bytes, bytes]:
    """Unix seconds and whole-hour zone, then the local calendar, as ``build`` records.

    The zone comes from ``zone`` when the app samples the clock twice.
    Majestic Home slices the first eight padded hexadecimal epoch digits.
    """
    offset = (zone or now).utcoffset()
    if now.utcoffset() is None or offset is None:
        raise ValueError("Time synchronization requires aware datetimes")
    epoch = int(now.timestamp())
    seconds = bytes.fromhex(f"{epoch:08x}"[:8]) if first_hex else epoch.to_bytes(4, "big")
    return (
        build(8, 2, 1, (*seconds, int(offset.total_seconds() / 3600))),
        calendar(now, build=build),
    )


def calendar(now: datetime, *, build: Record = record_20_len) -> bytes:
    """The local calendar record: ``08 03 01 year-1970 month day hour minute second``."""
    return build(8, 3, 1, (now.year - 1970, now.month, now.day, now.hour, now.minute, now.second))


def light_timer(high: int, low: int) -> bytes:
    """``6E 0B high low sum8``. Each app chooses its own always-on value."""
    return frame(BED, 0x0B, high, low)


def rgb(red: int, green: int, blue: int) -> bytes:
    """Two frames in one write: ``6E 0C FF R sum8 6E 0D G B sum8``."""
    return b"".join(rgb_records(red, green, blue))


def rgb_records(red: int, green: int, blue: int) -> tuple[bytes, bytes]:
    """The legacy RGB records for apps that queue each channel group separately."""
    return frame(BED, 0x0C, 0xFF, red), frame(BED, 0x0D, green, blue)


def local_group(name: str | None) -> bytes:
    """The ASCII receiver group command, sent on W3's FFE2; None leaves the group."""
    if name is None:
        return b"AT+REBIND\r\n"
    if len(name) != 4 or not all(32 <= ord(c) < 127 for c in name):
        raise ValueError("A group requires four printable ASCII characters")
    return b"AT+GROUP" + name.encode("ascii") + b"\r\n"


def countdown(minutes: int, action: int, slot: int = 0) -> tuple[bytes, bytes]:
    """Countdown alarm: ``6E 05 low slot`` then ``6E 06 high action``; zero cancels."""
    return frame(BED, 0x05, minutes, slot), frame(BED, 0x06, minutes >> 8, action)


def signed_countdown(minutes: int, action: int) -> tuple[bytes, bytes]:
    """Dart divides restored delays toward zero before masking the high byte."""
    return countdown(int(minutes / 256) << 8 | minutes & 0xFF, action)


def strip(command_id: int, payload: bytes) -> bytes:
    """RGB-strip frame: ``04 len command 01 00 payload 00 00 sum8``."""
    body = (0x04, len(payload) + 8, command_id, 0x01, 0x00, *payload, 0x00, 0x00)
    return frame(*body)


def packed_motor(number: int, angle: int) -> bytes:
    """Richmat 4.2.0's minimum-width strings, sliced to the first sixteen bits."""
    bits = "0011" + format(number, "02b") + "0" + format(angle, "09b")
    return frame(BED, 0x88, int(bits[:8], 2), int(bits[8:16], 2))


def packed_massage(first: int, second: int) -> bytes:
    """Two current intensities, not a zone and gear; there is no third field."""
    bits = "1010000000" + format(second, "03b") + format(first, "03b")
    return frame(BED, 0x88, int(bits[:8], 2), int(bits[8:16], 2))
