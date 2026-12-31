"""Direct YZM P1 frames with app-specific trailers and status selectors."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

SERVICE: Final = "00003000-0606-0505-0404-030302020101"
WRITE: Final = "00003001-0606-0505-0404-030302020101"
NOTIFY: Final = "00003002-0606-0505-0404-030302020101"
DEFAULT_LIMITS: Final = (20, 18)

type Levels = tuple[int, int, int, int]
ZERO: Final[Levels] = (0, 0, 0, 0)


@dataclass(frozen=True, slots=True)
class Format:
    """The fields each app's P1 writer adds to a command."""

    all_frame_limits: bool
    graphical_lift_limits: bool
    wake_tail: int
    monday_high_bit: bool
    lift_tail: tuple[int, int] = DEFAULT_LIMITS

    def frame(self, body: bytes, limits: tuple[int, int]) -> bytes:
        return body + bytes(limits) if self.all_frame_limits else body

    def lift(
        self, levels: Levels, limits: tuple[int, int] = DEFAULT_LIMITS, *, voice: bool = False,
        tail: tuple[int, int] | None = None,
    ) -> bytes:
        body = b"\xaa\x0a\xc7" + bytes(levels)
        if self.graphical_lift_limits and not voice:
            body += bytes((20, 20))
        return self.frame(body, limits) if self.all_frame_limits else body + bytes(tail or self.lift_tail)

    def firmness(self, levels: Levels, limits: tuple[int, int] = DEFAULT_LIMITS) -> bytes:
        return self.frame(b"\xaa\x08\xc5" + bytes(levels), limits)

    def heat(self, level: int, limits: tuple[int, int] = DEFAULT_LIMITS) -> bytes:
        return self.frame(b"\xaa\x05\xc4" + bytes((level,)), limits)

    def mode(self, code: int, limits: tuple[int, int] = DEFAULT_LIMITS) -> bytes:
        return self.frame(b"\xaa\x0a\xd8" + bytes((code,)) + bytes(6), limits)

    def traction(
        self, right: bool, enabled: bool, limits: tuple[int, int] = DEFAULT_LIMITS
    ) -> bytes:
        value = 20 if enabled else 10
        sides = (0, value) if right else (value, 0)
        return self.frame(b"\x07\x06\x17\x00\x00" + bytes(sides), limits)

    def schedule(
        self, hour: int, minute: int, days: tuple[int, ...],
        limits: tuple[int, int] = DEFAULT_LIMITS, *, air_fill: bool = False, level: int | None = None,
    ) -> bytes:
        mask = sum(1 << (6 - day if self.monday_high_bit else day) for day in set(days))
        header, tail = (b"\xaa\x07\xc8", 0) if air_fill else (b"\xaa\x08\xd1", self.wake_tail)
        if level is not None and not air_fill:
            tail = level
        return self.frame(header + bytes((hour, minute, mask, tail, 0)), limits)


type Snore = tuple[int, int, int]


def snore(left: Snore, right: Snore | None = None) -> bytes:
    """Each side carries a level, sensitivity and big-endian duration in seconds."""
    def encode(settings: Snore) -> bytes:
        level, sensitivity, seconds = settings
        return bytes((level, sensitivity)) + seconds.to_bytes(2, "big")

    return b"\x0b\x0a\x1e" + encode(left) + encode(right or left)


def mode_time(right: bool, start_hour: int, start_minute: int, end_hour: int, end_minute: int) -> bytes:
    times = bytes((start_hour, start_minute, end_hour, end_minute))
    unused = b"\xff" * 4
    return b"\x0b\x0a\x58" + (unused + times if right else times + unused)


@dataclass(frozen=True, slots=True)
class General:
    heat: int
    settings: tuple[int, int]
    current: tuple[int, int]
    heart: int
    breathing: int
    snore: bool
    movement: bool
    minute_movement: bool


@dataclass(frozen=True, slots=True)
class RightSleep:
    heart: int
    breathing: int
    snore: bool
    movement: bool
    minute_movement: bool


@dataclass(frozen=True, slots=True)
class Lift:
    levels: Levels
    mode: int
    wake: tuple[int, int, int]
    air_fill: tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Waist:
    settings: tuple[int, int]
    current: tuple[int, int]
    snore_level: int
    wake_level: int


def parse(data: bytes, *, cisleep: bool) -> General | RightSleep | Lift | Waist | None:
    """Each notification is a complete callback value. Ignore private opaque fields."""
    prefix = data[:4]
    if prefix == b"\xbb\x12\x31\x01" and len(data) >= 17:
        return General(
            data[4], (data[5], data[6]), (data[9], data[10]), data[12], data[13],
            bool(data[14]), bool(data[16]), bool(data[15]),
        )
    if len(data) >= 19:
        if prefix == b"\xbb\x14\x31\x03" or cisleep and prefix == b"\xbb\x14\x31\x02":
            return RightSleep(data[9], data[10], bool(data[11]), bool(data[13]), bool(data[12]))
        if prefix == b"\xbb\x14\x31\x05":
            return Lift(
                (data[4], data[6], data[5], data[7]), data[8],
                (data[14], data[15], data[16]), (data[9], data[10], data[11]),
            )
    if prefix == b"\xbb\x0d\x31\x06" and len(data) >= 12:
        return Waist((data[4], data[5]), (data[8], data[9]), data[10], data[11])
    return None
