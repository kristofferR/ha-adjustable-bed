"""PV20 pressure commands and notifications for Smart Zone Bed, Saatva Solaire and Digital Sleep."""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, Literal

STATUS_QUERY: Final = b"R>SP\n"
EXTENDED_QUERY: Final = b"R>SP2\n"
AUTO_FILL: Final = {True: b"SET>AFILL>ON\n", False: b"SET>AFILL>OFF\n"}
STOP: Final = b"C>STOPN\n"
_STATUS_FRAME: Final = re.compile(rb"(RET>SP>[0-9A-F]{14}|RBD>SP>[0-9A-F]{22})\n")
_EXTENDED_RET_FRAME: Final = re.compile(rb"RET>SP2>(?:[0-9A-F]{26}|[0-9A-F]{28}|[0-9A-F]{32})\n")
_DIAGNOSTIC_FRAME: Final = re.compile(rb"(?:RET|RBD)>(ID|MCNT|TIME_SYS)>([ -~]+)\n")
_REPLY_START: Final = re.compile(rb"^(?:RET|RBD)>", re.MULTILINE)
_MAX_FRAME: Final = 96

type Channel = Literal[0, 1, 2, 3]
type SideSelector = Literal["0", "1", "C0", "C1"]


class ChannelCommand(StrEnum):
    FILL = "FILL"
    DEFLATE = "EXCAPE"
    SELECT = "TPCH"


class SideCommand(StrEnum):
    AUTO_FILL = "FILL"
    RECALL = "MEMORY"
    SAVE = "MEM_S"
    RECALL_SECOND = "MEMORY_X2"
    SAVE_SECOND = "MEM_S_X2"


def channel_frame(command: ChannelCommand, channel: Channel) -> bytes:
    return f"C>{command}>{channel}\n".encode("ascii")


def side_frame(command: SideCommand, selector: SideSelector) -> bytes:
    return f"C>{command}>{selector}\n".encode("ascii")


@dataclass(frozen=True, slots=True)
class PressureStatus:
    flags: tuple[int, int]
    maximum: int
    pressures: tuple[int, ...]
    memory: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ExtendedRetStatus:
    ordinary: PressureStatus
    raw_pressures: tuple[int, int]
    adc: tuple[int, int]
    extra_flag: int | None
    second_memory: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class ExtendedRbdStatus:
    ordinary: PressureStatus
    raw_pressures: tuple[int, ...]
    adc: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class UnreadableStatus:
    """An extended RBD reply. The app accepts its header and reads no field from it."""


@dataclass(frozen=True, slots=True)
class PumpId:
    value: str


@dataclass(frozen=True, slots=True)
class MovementCount:
    value: int


@dataclass(frozen=True, slots=True)
class PumpTime:
    value: str


type Reply = PressureStatus | ExtendedRetStatus | PumpId | MovementCount | PumpTime


def _signed(value: int) -> int:
    return value - 256 if value > 127 else value


def parse_status(frame: bytes) -> PressureStatus | None:
    """Accept only one complete ordinary SP frame, with unscaled fields."""
    if _STATUS_FRAME.fullmatch(frame) is None:
        return None
    flags0, flags1, maximum, *values = bytes.fromhex(frame[7:-1].decode("ascii"))
    channels = len(values) // 2
    return PressureStatus(
        (_signed(flags0), _signed(flags1)), maximum, tuple(values[:channels]), tuple(values[channels:]),
    )


def parse_extended_ret(frame: bytes) -> ExtendedRetStatus | None:
    """Decode the three complete RET SP2 layouts observed in the app."""
    if _EXTENDED_RET_FRAME.fullmatch(frame) is None:
        return None
    flags0, flags1, *fields = bytes.fromhex(frame[8:-1].decode("ascii"))
    extra_flag = _signed(fields.pop(0)) if len(fields) > 11 else None
    maximum, left, right, mem_left, mem_right, raw_left, raw_right, *tail = fields
    adc = (int.from_bytes(bytes(tail[:2])), int.from_bytes(bytes(tail[2:4])))
    second_memory = (tail[4], tail[5]) if len(tail) == 6 else None
    return ExtendedRetStatus(
        PressureStatus((_signed(flags0), _signed(flags1)), maximum, (left, right), (mem_left, mem_right)),
        (raw_left, raw_right), adc, extra_flag, second_memory,
    )


def parse_diagnostic(frame: bytes) -> PumpId | MovementCount | PumpTime | None:
    if len(frame) > _MAX_FRAME:
        return None
    match = _DIAGNOSTIC_FRAME.fullmatch(frame)
    if match is None:
        return None
    field, body = match.groups()
    if field == b"ID":
        return PumpId(body.decode("ascii"))
    if not body.isdigit():
        return None
    if field == b"MCNT":
        return MovementCount(int(body))
    if len(body) == 14:
        try:
            clock = datetime.strptime(body.decode("ascii"), "%Y%m%d%H%M%S")
        except ValueError:
            return None
        return PumpTime(clock.isoformat(sep=" "))
    return None


class StatusStream:
    """Reassemble one characteristic's LF-terminated notification chunks."""

    def __init__(self) -> None:
        self._pending = bytearray()
        self._discard = False

    def feed(self, chunk: bytes) -> Reply | None:
        if not chunk:
            return None
        if len(self._pending) + len(chunk) > _MAX_FRAME:
            self._pending.clear()
            self._discard = True
        if not self._discard:
            self._pending.extend(chunk)
        if not chunk.endswith(b"\n"):
            return None
        frame = bytes(self._pending)
        self._pending.clear()
        self._discard = False
        # RBD SP2 checks for LF inside a hex pair. Only RET has a complete
        # extended layout, so a malformed RBD extension cannot update state.
        return parse_status(frame) or parse_extended_ret(frame) or parse_diagnostic(frame)


def _solaire_rbd(body: bytes) -> ExtendedRbdStatus | None:
    # The receiver parser requires LF at offset 22, inside the first ADC
    # pair. It converts that character with the same subtraction as a digit.
    if len(body) < 55 or body[22] != 10:
        return None
    ordinary = parse_status(b"RBD>SP>" + body[:23])
    if ordinary is None or not re.fullmatch(rb"[0-9A-F]{31}", body[23:54]):
        return None
    tail = bytes.fromhex((b"0" + body[23:54]).decode("ascii"))
    words = [int.from_bytes(tail[i:i + 2]) for i in range(0, 16, 2)]
    words[0] += (10 - ord("0")) * 4096
    return ExtendedRbdStatus(ordinary, tuple(words[4:]), tuple(words[:4]))


class SolaireStream:
    """Assemble Solaire notifications and dispatch by style suffix."""

    def __init__(self) -> None:
        self._partial = b""

    def feed(self, chunk: bytes) -> Reply | ExtendedRbdStatus | UnreadableStatus | None:
        if not chunk:
            return None
        text = chunk.partition(b"\0")[0]
        # A new header drops an unfinished reply. The app keeps only the latest
        # unfinished chunk and so loses a reply split into three or more.
        if not text.startswith((b"RET>", b"RBD>")):
            text = self._partial + text
        if not chunk.endswith(b"\n"):
            self._partial = text if len(text) <= _MAX_FRAME else b""
            return None
        frame, self._partial = text, b""
        if len(frame) > _MAX_FRAME or not frame.startswith((b"RET>", b"RBD>")):
            return None
        prefix = frame[:4]
        style, sep, body = frame[4:].partition(b">")
        if not sep:
            return None
        if style.endswith(b"SP"):
            size = 15 if prefix == b"RET>" else 23
            return parse_status(prefix + b"SP>" + body[:size])
        if style.endswith(b"SP2"):
            if prefix == b"RBD>":
                return _solaire_rbd(body) or UnreadableStatus()
            if len(body) == 28 and body[26] == 10:
                body = body[:27]
            return parse_extended_ret(prefix + b"SP2>" + body)
        for suffix in (b"ID", b"MCNT", b"TIME_SYS"):
            if style.endswith(suffix):
                return parse_diagnostic(prefix + suffix + b">" + body)
        return None


class _PumpIdStream:
    """Recognize the APK's reply prefix and the two-byte suffix of its style."""

    _PREFIXES = (b"RET>", b"RBD>")
    _PARTIAL_PREFIXES = frozenset({b"R", b"RE", b"RET", b"RB", b"RBD"})

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._prefix = b""
        self._style_tail: bytes | None = None
        self.in_id = False

    def mask(self, chunk: bytes, output: bytearray) -> None:
        # The APK's byteToString truncates each notification at NUL.
        text = chunk.split(b"\0", 1)[0]
        boundary = True
        for index, value in enumerate(text):
            if value == ord("\n"):
                # The APK only finishes on a chunk-ending LF. An embedded LF
                # can occur inside a style or an ID value.
                if self._style_tail is not None:
                    self._style_tail = (self._style_tail + b"\n")[-2:]
                self._prefix = b""
                boundary = True
                continue
            if self.in_id:
                output[index] = 0
                continue

            char = bytes((value,))
            if boundary and char == b"R":
                prefix = char
            else:
                prefix = self._prefix + char if self._prefix else b""
            self._prefix = prefix if prefix in self._PARTIAL_PREFIXES else b""
            boundary = False
            if prefix in self._PREFIXES:
                self._style_tail = b""
            elif self._style_tail is not None:
                if char == b">":
                    self.in_id = self._style_tail == b"ID"
                    self._style_tail = None
                else:
                    self._style_tail = (self._style_tail + char)[-2:]

        if self.in_id and len(text) < len(chunk):
            # Keep the binary suffix private while the ID is open.
            end = len(chunk) - int(chunk.endswith(b"\n"))
            output[len(text):end] = bytes(end - len(text))
        if chunk.endswith(b"\n"):
            self.reset()


class PumpIdRedactor:
    """Mask ID values before publishing a capture from either notifier."""

    def __init__(self, notifiers: tuple[str, ...]) -> None:
        self._shared = _PumpIdStream()
        self._by_notifier = {uuid: _PumpIdStream() for uuid in notifiers}

    def redact(self, uuid: str, chunk: bytes) -> bytes:
        output = bytearray(chunk)
        # The app assembles replies across both notifiers. Keep each notifier's
        # partial header too, since independent traffic can interrupt it.
        self._shared.mask(chunk, output)
        local = self._by_notifier[uuid]
        local.mask(chunk, output)
        if self._shared.in_id or local.in_id:
            # A recognized ID has one shared end, even when it started and
            # finished on different notifiers.
            self._shared.in_id = True
            for stream in self._by_notifier.values():
                stream.reset()
        # Capture can begin inside an ID, even if a later header in the same
        # chunk already caused the redactor to mask part of that chunk.
        unclassified = chunk if output == chunk else b""
        if output != chunk and (start := _REPLY_START.search(chunk)) is not None:
            unclassified = chunk[:start.start()]
        if _is_unclassified_text(unclassified):
            output[:len(unclassified)] = bytes(
                value if value == ord("\n") else 0 for value in unclassified
            )
        return bytes(output)


def _is_unclassified_text(chunk: bytes) -> bool:
    if _STATUS_FRAME.fullmatch(chunk) or _EXTENDED_RET_FRAME.fullmatch(chunk):
        return False
    if isinstance(parse_diagnostic(chunk), (MovementCount, PumpTime)):
        return False
    try:
        text = chunk.partition(b"\0")[0].decode("utf-8")
    except UnicodeDecodeError:
        return False
    return bool(text.strip()) and all(char.isprintable() or char in "\r\n\t" for char in text)
