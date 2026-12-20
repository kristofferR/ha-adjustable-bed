"""Smart Air Bed's PV20 extensions and CR/LF response stream."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final, Literal

from .smart_zone_bed import STATUS_QUERY as STATUS_QUERY
from .smart_zone_bed import STOP as STOP
from .smart_zone_bed import Channel, ChannelCommand, SideCommand, channel_frame, side_frame

SCALE_QUERY: Final = b"R>DPRC\n"
_SPACE = "\t\n\v\f\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def pump(channel: Channel, *, deflate: bool = False, fast: bool = False) -> bytes:
    if fast:
        return f"C>FASTFILL>{channel}\n".encode("ascii")
    return channel_frame(ChannelCommand.DEFLATE if deflate else ChannelCommand.FILL, channel)


def recall(side: int, *, whole: bool) -> bytes:
    return side_frame(SideCommand.RECALL, (("C0", "C1") if whole else ("0", "1"))[side])


def save(channel: Channel) -> bytes:
    return f"C>MEM_S>{channel}\n".encode("ascii")


def pressure(channel: Channel, raw: int) -> bytes:
    return f"C>SETP>{channel}>{raw}\n".encode("ascii")


@dataclass(frozen=True, slots=True)
class Scale:
    maximum: int
    minimum: int
    high: int
    low: int
    step: int

    @property
    def increment(self) -> int:
        # HA counts from the minimum, the pump counts from zero.
        return self.step if self.low % self.step == 0 else 1

    def _snap(self, level: int) -> int:
        return min(self.high, max(self.low, level // self.step * self.step))

    def display(self, raw: int) -> int:
        bounded = min(self.maximum, max(raw, self.minimum))
        level = self.low + (bounded - self.minimum) * (self.high - self.low) // (
            self.maximum - self.minimum
        )
        return self._snap(level)

    def target(self, level: int) -> int:
        """The first raw pressure reaching this display level (round upward)."""
        span = self.high - self.low
        if span <= 0 or not self.low <= level <= self.high:
            raise ValueError("Invalid pressure level")
        level = self._snap(level)
        return (
            self.minimum + ((level - self.low) * (self.maximum - self.minimum) + span - 1) // span
        )

    def effective(self, fallback: Scale) -> Scale:
        return Scale(
            self.maximum if self.maximum > 0 else fallback.maximum,
            self.minimum,
            self.high if self.high > 0 else fallback.high,
            self.low,
            self.step,
        )


@dataclass(frozen=True, slots=True)
class Status:
    pressures: tuple[int, ...]
    memory: tuple[int, ...]
    mask: int
    flags: int
    rotating: bool = False


type Reply = Status | Scale | Literal["disabled", "error"]


def _pairs(payload: str, count: int) -> tuple[int, ...]:
    # Split *before* trimming. Signed single digits are valid. Astral characters
    # invalidate the pair they start in, so only the length needs UTF-16 units.
    result = []
    for i in range(0, min(len(payload) - 1, 2 * count), 2):
        pair = payload[i : i + 2].strip(_SPACE)
        if not re.fullmatch("[+-]?[0-9a-fA-F]+", pair):
            break
        result.append(int(pair, 16))
    return tuple(result)


def parse(line: str) -> Reply | None:
    head, _, rest = line.strip(_SPACE).partition(">")
    tag, _, payload = rest.partition(">")
    if head not in ("RET", "RBD"):
        return None
    if tag.upper() == "ERROR":
        return "error"
    if tag.upper() == "DPRC":
        payload = payload.strip(_SPACE)
        if payload.upper() == "NONE":
            return "disabled"
        fields = _pairs(payload, 6)
        if len(payload) != 12 or len(fields) != 6:
            return None
        hi, lo, end, start, code, _ = fields
        if hi <= lo or end < start:
            return "disabled"
        return Scale(hi, lo, end, start, {1: 5, 2: 10}.get(code, 1))

    if not line.startswith(("RET>", "RBD>")):
        return None
    width = 4 if head == "RBD" else 2
    if tag in ("SP", "SP3"):
        offset = 3 if tag == "SP" else 4
        needed = offset + 2 * width
    elif tag == "SP2":
        length = len(payload.encode("utf-16-le")) // 2
        if width == 4:
            offset, needed = 3, 27
        elif 16 <= length <= 20:
            values = _pairs(payload, 5)
            if len(values) < 5:
                return None
            return Status(values[3:4], values[4:5], 0, 0, rotating=True)
        elif 50 <= length <= 54:
            offset, needed = 3, 7
        elif 32 <= length <= 34 or length >= 56:
            offset, needed = 4, 8
        else:
            return None
    else:
        return None
    values = _pairs(payload, needed)
    if len(values) < needed:
        return None
    mask, flags = (0, 0) if tag == "SP2" else values[:2]
    return Status(
        values[offset : offset + width], values[offset + width : offset + 2 * width], mask, flags
    )


class Stream:
    def __init__(self) -> None:
        self._pending = b""

    def feed(self, data: bytes) -> Iterator[Reply]:
        parts = (self._pending + data)[-4096:].replace(b"\r", b"\n").split(b"\n")
        self._pending = parts.pop()
        for part in parts:
            try:
                line = part.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if line and (reply := parse(line)) is not None:
                yield reply
