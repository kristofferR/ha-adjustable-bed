"""Smartlife family angle-bracket ASCII requests and streamed replies."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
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


def mobile_delete(index: int) -> Request:
    if not 1 <= index <= 19:
        raise ValueError("Invalid alarm index")
    return Alarm("L", index, False, time(1, 1), (3,)).write(delete=True)


def coverage_for(side: str, period: str) -> Request:
    if side not in ("L", "R") or period not in ("D", "M", "Y"):
        raise ValueError("Invalid range")
    return _request("DC" + side + period, "DS" + side + period)


def coverage(month: bool) -> Request:
    return coverage_for("L", "M" if month else "D")


def summary_for(side: str, stamp: int) -> Request:
    text = str(stamp)
    if side not in ("L", "R") or len(text) not in (4, 6, 8) or not text.isdecimal():
        raise ValueError("Invalid date")
    key = side + text[2:].ljust(6, "0")
    return _request("DG" + key, "DR" + key)


def summary(side: str, day: date, month: bool) -> Request:
    return summary_for(side, int(day.strftime("%Y%m" if month else "%Y%m%d")))


def today(side: str) -> Request:
    return _request("QG" + side, "QR" + side)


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
    """Consume fragments through '>'. Discard overlong records whole."""

    def __init__(self, *, preserve_spaces: bool = False) -> None:
        self.preserve_spaces = preserve_spaces
        self.damaged = False
        self.buffer = bytearray()

    def feed(self, chunk: bytes) -> Iterator[str]:
        for byte in chunk:
            if byte == 62:
                raw = bytes(self.buffer)
                self.buffer.clear()
                if not raw.startswith(b"<") or not raw.isascii() or len(raw) > 64:
                    self.damaged = True
                    continue
                if b"<" in raw[1:]:
                    self.damaged = True
                yield raw.decode("ascii") + ">"
            elif (self.preserve_spaces or byte != 32) and len(self.buffer) <= 64:
                self.buffer.append(byte)


# Sleep, schedules and Wi-Fi names in replies.
_PRIVATE: Final = re.compile(rb"<(?:QR|D[GRS]|A[RL]|LT|WL|SSC)")


class PrivateText:
    """Spot private replies on any characteristic, also when split over notifications."""

    def __init__(self) -> None:
        self._open = b""

    def feed(self, chunk: bytes) -> bool:
        text = self._open + chunk
        start = text.rfind(b"<")
        self._open = text[start:][:64] if start > text.rfind(b">") else b""
        return _PRIVATE.search(text) is not None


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


def mobile_signal(request: Request) -> str:
    """The mobile worker waits for a signal, without comparing sides or dates."""
    data = request.data
    if data.startswith(b"<RX"):
        return "AK" if data.endswith(b"ED>") else "RR"
    if data.startswith(b"<RT"):
        return "RS" if data.endswith(b"G0>") else "AK"
    if data == CALIBRATING.data:
        return "IN"
    return {
        b"CT": "CP",
        b"VG": "FVVER",
        b"LG": "LT",
        b"BR": "BS",
        b"AG": "AR",
        b"DC": "DS",
        b"DG": "DR",
        b"QG": "QR",
    }.get(data[1:3], "AK")


class MobileReply(NamedTuple):
    signal: str
    side: str
    value: Reading | Alarm | None


def _decimal(text: str) -> int:
    if not re.fullmatch(r"[+-]?[0-9]+", text.strip()):
        return 0
    n = int(text)
    return n if -(1 << 31) <= n < (1 << 31) else 0


def _first_key(today: date, unit: str, n: int) -> int:
    if unit == "D":
        return int((today - timedelta(days=max(0, n))).strftime("%Y%m%d"))
    shift = 1 - n if n else 0
    if unit == "M":
        y, m = divmod(today.year * 12 + today.month - 1 + shift, 12)
        return y * 100 + m + 1
    return today.year + shift if unit == "Y" else 0


def complete_mobile_alarm(raw: str) -> bool:
    """The app displays partial masks. A destructive write needs the full row."""
    body = raw.partition("\0")[0].translate(str.maketrans("", "", "<> "))
    return re.fullmatch(r"A[RL][LR][0-9]{2}[01][0-9]{11}", body) is not None


def parse_mobile(raw: str, today: date) -> MobileReply | None:
    """Dispatch on the original bytes. Only text handlers stop at NUL."""
    if not raw.startswith("<"):
        return None
    op = raw[1:3]
    if raw.startswith("<FVVER") and len(raw) >= 9:
        return MobileReply("FVVER", "", ".".join(raw[6:9]))
    if op == "AK":
        return MobileReply(op, "", True)
    side = "L" if raw[3:4] == "L" else "R"
    if op == "CP" and len(raw) >= 6:
        return MobileReply(op, side, (_decimal(raw[4]), raw[5] == "1"))
    if op == "RR":
        status = {"CM": "completed", "AC": "activating", "FN": "finishing", "BS": "busy"}
        return MobileReply(op, side, status.get(raw[4:6]))
    text = raw.partition("\0")[0]
    if op == "BS":
        return MobileReply(op, side, 2 if text[4:6] == "EN" else 0)
    if op == "IN":
        return MobileReply(op, "", text[3:5] == "AC")
    if op == "RS":
        return MobileReply(op, side, _decimal(text[4:6]))
    if op == "QR":
        fields = [_decimal(v) for v in re.split("[<>,QRL]", text) if v]
        if len(fields) == 4:
            return MobileReply(op, "", (fields[0], fields[3], fields[2], fields[1]))
    body = text.replace("<", "").replace(">", "")
    if op in ("AR", "AL"):
        body = body.replace(" ", "")
        if "<" in raw[1:]:
            # A missing terminator may have swallowed an occupied slot.
            return MobileReply("AR", "", None)
        if body in ("ARS", "ALS", "ARE", "ALE"):
            return MobileReply("AR", "", body[2])
        # Never let a malformed slot or side authorize an edit on another sleeper.
        if not re.fullmatch(r"A[RL][LR][0-9]{7}.*", body):
            return MobileReply("AR", "", None)
        index = int(body[3:5])
        if not 1 <= index <= 19:
            return MobileReply("AR", "", None)
        try:
            at = parse_time(body[6:10])
        except ValueError:
            return MobileReply("AR", "", None)
        days = tuple(i for i, d in enumerate(body[10:17]) if _decimal(d))
        alarm = Alarm(body[2], index, body[5] != "0", at, days)
        return MobileReply("AR", alarm.side, alarm)
    side = "L" if body[2:3] == "L" else "R"
    if op == "LT":
        return MobileReply(op, side, time(_decimal(body[3:5]), _decimal(body[5:7])))
    if op == "DS" and len(body) == 6:
        return MobileReply(op, side, _first_key(today, body[3], _decimal(body[4:6])))
    if op == "DR" and len(body) == 17:
        stamp = _decimal("20" + body[3:9])
        key = stamp // 10000 if stamp % 10000 == 0 else stamp // 100 if stamp % 100 == 0 else stamp
        values = tuple(
            100 if body[i : i + 2] == "FL" else _decimal(body[i : i + 2]) for i in (9, 11, 13, 15)
        )
        return MobileReply(op, side, (key, *values))
    if op == "PR" and len(body) == 18:
        return MobileReply(op, side, tuple(_decimal(body[i : i + 3]) for i in (3, 7, 11, 15)))
    return None
