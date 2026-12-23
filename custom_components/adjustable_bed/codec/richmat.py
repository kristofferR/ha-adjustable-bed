"""Richmat 6E wire codec.

Every frame ends in ``sum8``, the low byte of the sum of the bytes before it.
A command is ``6E 01 side code sum8``; ``code 6E`` is the release (STOP). Other
second bytes select a function: queries, light timer and colour, countdown
alarm. Extended frames carry their own length: ``6E len 20 domain command
operation data sum8``; notifications, Good Vibe Sleep's settings and the Casper
Base and Hush Base apps' records put the length after ``20`` instead. ``6E 40``
notifications carry a two-byte length and end in a CRC-16/XMODEM. Nordic UART
routes usually take the bare command byte; TOP CARE reverses that selection.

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


class PrivateRecordFilter:
    """Identify private fields even when the header or content spans callbacks."""

    def __init__(self) -> None:
        self._prefix = b""
        self._remaining = 0

    def feed(self, data: bytes) -> bool:
        sensitive = self._remaining > 0
        self._remaining = max(0, self._remaining - len(data))
        stream = self._prefix + data
        # Notify selection is property-based. No single UUID identifies this channel.
        self._prefix = b""
        offset = stream.find(b"\x6e")
        while offset >= 0:
            if len(stream) - offset < 5:
                self._prefix = stream[offset:]
                break
            if stream[offset + 1] == 0x20 and stream[offset + 3:offset + 5] in (
                b"\x05\x01", b"\x06\x03"
            ):
                sensitive = True
                self._remaining = max(self._remaining, offset + stream[offset + 2] - len(stream))
            offset = stream.find(b"\x6e", offset + 1)
        return sensitive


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


def extended(*body: int) -> bytes:
    """``6E len body sum8``, where ``len`` counts the whole frame."""
    return frame(BED, len(body) + 3, *body)


def record(domain: int, command_id: int, operation: int, data: Iterable[int]) -> bytes:
    """Extended domain record: ``6E len 20 domain command operation data sum8``."""
    return extended(0x20, domain, command_id, operation, *data)


def record_20_len(domain: int, command_id: int, operation: int, data: Iterable[int]) -> bytes:
    """``6E 20 len domain command operation data sum8``; ``len`` counts the whole frame."""
    body = (domain, command_id, operation, *data)
    return frame(BED, 0x20, len(body) + 4, *body)


Record = Callable[[int, int, int, Iterable[int]], bytes]


def time_sync(
    now: datetime,
    zone: datetime | None = None,
    *,
    build: Record = record,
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


def calendar(now: datetime, *, build: Record = record) -> bytes:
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


def fixed_length_repeat_alarm_list() -> bytes:
    """List repeat alarms on routes that use a fixed 05 byte in alarm requests."""
    return frame(BED, 0x20, 0x05, 0x01, 0x00, 0x00)


def motionflex_repeat_alarm(number: int, auxiliary: int, hour: int, minute: int, preset: int, mask: int) -> bytes:
    """MotionFlex's 13-byte repeat-alarm add/update record."""
    return frame(0xDC, 0x20, 13, 5, 1, 1, number, auxiliary, hour, minute, preset, mask)


def motionflex_delete_alarm(number: int) -> bytes:
    """MotionFlex's eight-byte repeat-alarm delete record."""
    return frame(0xDC, 0x20, 8, 5, 2, 1, number)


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
