"""KingKoil Smartlife angle-bracket ASCII requests and streamed replies."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Final, NamedTuple


class Request(NamedTuple):
    data: bytes
    prefix: str = ""


def _request(body: str, reply: str = "") -> Request:
    return Request(f"<{body}>".encode("ascii"), "<" + reply if reply else "")


VERSION: Final = _request("VG", "FV")
MODE: Final = _request("OM", "OS")
ZONES: Final = _request("CZ", "CZ")
MEMORIES: Final = _request("UZ", "UZ")
CALIBRATE: Final = _request("INST")
CALIBRATING: Final = _request("ING0", "IN")
SPEED: Final = _request("RXLS0", "RX")
ALARMS: Final = _request("AG")
DATES: Final = _request("DSL", "DSL")


def clock(now: datetime) -> Request:
    return _request(f"ST{now:%y%m%d%H%M}{now.isoweekday() % 7 + 1}", "AK")


def mode(combined: bool) -> Request:
    return _request("OMEN" if combined else "OMDS", "AK")


def firmness(side: str, level: int = 0, *, zone: str = "", save: bool = False) -> Request:
    if level == 0 and not zone and not save:
        return _request(f"CT{side}0", f"CP{side}")
    if not 1 <= level <= 9:
        raise ValueError("Invalid firmness")
    if save:
        return _request(f"U{zone or 'M'}{side}{level}")
    return _request(f"C{zone or 'T'}{side}{level}", f"C{zone}" if zone else "")


def pressure(side: str) -> Request:
    return _request("PD" + side, "PR" + side)


def relaxation(side: str, active: bool | None = None) -> Request:
    if active is None:
        return _request(f"RX{side}G0", "RR" + side)
    return _request(f"RX{side}" + ("ST" if active else "ED"))


def speed(side: str, fast: bool) -> Request:
    return _request(f"RX{side}" + ("SP" if fast else "SC"), "RX")


def duration(side: str, minutes: int | None = None) -> Request:
    if minutes is None:
        return _request(f"RT{side}G0", "RS" + side)
    return _request(f"RT{side}{minutes:02}")


def relief(side: str, setting: int | None = None) -> Request:
    if setting is None:
        return _request("BR" + side, "BS" + side)
    return _request("BP" + side + ("DS", "OT", "EN")[setting])


def self_check(side: str, setting: time | bool | None = None) -> Request:
    if setting is None:
        return _request("LG" + side, "LT" + side)
    if isinstance(setting, time):
        return _request(f"LS{side}EN{setting:%H%M}")
    return _request("LG" + side + ("E" if setting else "D"))


@dataclass(frozen=True, slots=True)
class Alarm:
    side: str
    index: int
    enabled: bool
    at: time
    days: tuple[int, ...]

    def write(self, *, delete: bool = False) -> Request:
        if not 1 <= self.index <= 99:
            raise ValueError("Invalid alarm index")
        days = "".join("1" if day in self.days else "0" for day in range(7))
        return _request(
            f"AS{self.side}{self.index:02}{int(not delete)}{int(self.enabled)}{self.at:%H%M}{days}"
        )

    @classmethod
    def parse(cls, frame: str) -> Alarm:
        if not re.fullmatch(r"<AR[LRC][0-9]{2}[01][0-9]{4}[01]{7}>", frame) or frame[4:6] == "00":
            raise ValueError("Invalid alarm record")
        return cls(
            frame[3],
            int(frame[4:6]),
            frame[6] == "1",
            parse_time(frame[7:11]),
            tuple(i for i, flag in enumerate(frame[11:18]) if flag == "1"),
        )


def coverage(month: bool) -> Request:
    period = "M" if month else "D"
    return _request("DCL" + period, "DSL" + period)


def summary(side: str, day: date, month: bool) -> Request:
    key = side + day.strftime("%y%m00" if month else "%y%m%d")
    return _request("DG" + key, "DR" + key)


def turns(side: str, start: date, end: date) -> Request:
    return _request(f"DG{side}{start:%y%m%d}{end:%y%m%d}")


def first_date(now: datetime, month: bool, count: int) -> date:
    if not month:
        return datetime.fromtimestamp(now.timestamp() - count * 86400, now.tzinfo).date()
    # The app applies signed division to a one-based month before Dart normalizes it.
    m = now.month + (1 - count if count else 0)
    year = now.year + int(m / 12)
    if m <= 0:
        year -= 1
        m = m % 12 + 12
    carry, month0 = divmod(m - 1, 12)
    return date(year + carry, month0 + 1, 1)


def parse_time(value: str) -> time:
    if len(value) != 4 or not value.isdecimal():
        raise ValueError("Invalid time")
    return time(int(value[:2]), int(value[2:]))


def parse_date(value: str, *, summary: bool = False) -> date:
    if len(value) != 6 or not value.isdecimal():
        raise ValueError("Invalid date")
    return date(
        2000 + int(value[:2]), int(value[2:4]) or int(summary), int(value[4:]) or int(summary)
    )


class Stream:
    """Consume space-stripped fragments through '>'. Discard overlong records whole."""

    def __init__(self) -> None:
        self.buffer = bytearray()

    def feed(self, chunk: bytes) -> Iterator[str]:
        for byte in chunk:
            if byte == 62:
                raw = bytes(self.buffer)
                self.buffer.clear()
                if raw.startswith(b"<") and raw.isascii() and len(raw) <= 64:
                    yield raw.decode("ascii") + ">"
            elif byte != 32 and len(self.buffer) <= 64:
                self.buffer.append(byte)


@dataclass(slots=True)
class TurnStream:
    """Collect one requested side, keeping incomplete days distinct from totals."""

    side: str
    start: date
    end: date
    records: dict[date, list[int]] = field(default_factory=dict)
    complete: set[date] = field(default_factory=set)
    started: bool = False
    day: date | None = None
    part: int = -1

    def feed(self, frame: str) -> bool:
        if not frame.startswith(f"<DG{self.side}"):
            return False
        if frame[4:] == "S>":
            self.started = True
            self.records.clear()
            self.complete.clear()
            self.day = None
            self.part = -1
        elif self.started and frame[4:] == "E>":
            self.started = False
            return True
        elif self.started:
            if not re.fullmatch(r"<DG[LR][0-3][0-9]{14}>", frame):
                if self.day is not None and self.day not in self.complete:
                    self.records.pop(self.day, None)
                self.day = None
                return False
            part = int(frame[4])
            if part == 0:
                if self.day is not None and frame[5:11] == self.day.strftime("%y%m%d"):
                    return False
                self.day = None
                day = parse_date(frame[5:11])
                if not self.start <= day <= self.end:
                    return False
                self.day = day
                self.records[day] = []
                self.complete.discard(day)
            elif self.day is None or part <= self.part:
                # Parts are contiguous, so we have every index through self.part.
                return False
            elif part != self.part + 1:
                self.day = None
                return False
            self.part = part
            samples = self.records[self.day]
            for i in range(11 if part == 0 else 5, 19, 2):
                if len(samples) < 24:
                    samples.append(int(frame[i : i + 2]))
            if part == 3:
                self.complete.add(self.day)
        return False


@dataclass(frozen=True, slots=True)
class Summary:
    day: date
    quality: int
    deep: int
    light: int
    toss: int


type Reading = int | bool | str | tuple[int, ...] | tuple[date, date] | Summary | time


def parse(frame: str, *, cow: bool, matched: bool) -> Reading | None:
    """Decode a complete frame, leaving routing and link state to the caller."""
    if frame.startswith("<AK") and matched:
        return True
    if re.fullmatch(r"<FV.{3}.{3}.{3}.{3}>", frame):
        return ".".join(frame[6:9]) + " / " + ".".join(frame[12:15])
    if re.fullmatch(r"<C[PSWHC][LRC][0-9]{2}>", frame):
        return int(frame[4]), int(frame[5])
    if re.fullmatch(r"<CZ[0-9]{15}>", frame) or (matched and re.fullmatch(r"<UZ[0-9]{15}>", frame)):
        return tuple(map(int, frame[3:-1]))
    if re.fullmatch(r"<PR[LR][0-9]{3}(.[0-9]{3}){3}>", frame):
        return tuple(min(150, int(frame[i : i + 3])) for i in (4, 8, 12, 16))
    if re.fullmatch(r"<IN..>", frame):
        return frame[3:5] == "AC"
    if re.fullmatch(r"<RR[LRC]..>", frame):
        return {"CM": "completed", "AC": "activating", "FN": "finishing"}.get(frame[4:6], "busy")
    if re.fullmatch(r"<RS[LRC][0-9]{2}>", frame):
        return int(frame[4:6])
    if matched and re.fullmatch(r"<RX[LR][0-9]>", frame):
        return frame[4] != "0"
    if matched and re.fullmatch(r"<OS(EN|DS)>", frame):
        return frame[3:5] == "EN"
    if re.fullmatch(r"<BS[LRC]..>", frame):
        return 2 if frame[4:6] == "EN" else int(cow and matched and frame[4:6] == "OT")
    if cow and re.fullmatch(r"<LT[LR][ED]>", frame):
        return frame[4] == "E"
    if not cow and re.fullmatch(r"<LT[LR][0-9]{4}>", frame):
        return parse_time(frame[4:8])
    if not cow and re.fullmatch(r"<DR[LR][0-9]{6}(FL|[0-9]{2}){4}>", frame):
        values = [
            100 if frame[i : i + 2] == "FL" else int(frame[i : i + 2]) for i in range(10, 18, 2)
        ]
        return Summary(parse_date(frame[4:10], summary=True), *values)
    if not cow and re.fullmatch(r"<DSL[DM][0-9]{2}>", frame):
        return int(frame[5:7])
    if cow and matched and re.fullmatch(r"<DSL[0-9]{12}>", frame):
        return parse_date(frame[4:10]), parse_date(frame[10:16])
    return None
