"""King Care and BEREX requests and replies: Smartlife's bracketed text.

``codec/smartlife.py`` builds every payload these apps share with it. This module
adds the clock with seconds and the posture, care and flat commands. King Care
also has its own reply patterns and the FE 32 wrapper that some receivers need.
BEREX reads the same replies by position, in ``parse_berex``.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date, datetime
from typing import Final, NamedTuple

from .smartlife import ALARMS as ALARMS
from .smartlife import CALIBRATE, CALIBRATING, Alarm, Request, duration, parse_date
from .smartlife import DATES as DATES
from .smartlife import MEMORIES as MEMORIES
from .smartlife import MODE as MODE
from .smartlife import VERSION as VERSION
from .smartlife import ZONES as ZONES
from .smartlife import TurnStream as TurnStream
from .smartlife import firmness as firmness
from .smartlife import mode as mode
from .smartlife import pressure as pressure
from .smartlife import relaxation as relaxation
from .smartlife import relief as relief
from .smartlife import self_check as self_check
from .smartlife import speed as speed
from .smartlife import turns as turns

SIDES: Final = "LRC"
ZONE_LETTERS: Final = "SWHC"
CARE: Final = {"head": "WC", "back": "WA", "legs": "WB"}
POSTURE: Final = {"head": "SH", "back": "SW", "legs": "SL"}
RELAX_STATES: Final = {"CM": "idle", "AC": "running", "FN": "finishing", "BS": "busy"}
CARE_STATES: Final = {"I": "running", "P": "finishing", "K": "idle", "U": "paused"}
POSTURE_STATES: Final = {
    "U": "raising",
    "D": "lowering",
    "M": "moving",
    "P": "paused",
    "K": "idle",
}


def _text(body: str) -> Request:
    return Request(f"<{body}>".encode("ascii"))


# The same bytes under the names this app shows.
RESET_CELLS: Final = CALIBRATE
RESET_PROGRESS: Final = CALIBRATING
relax_time = duration
BUSY: Final = _text("SG")
DISMISS_ALARM: Final = _text("AE")
# Erases the sleep data stored in the bed. There is no undo.
DELETE_SLEEP_DATA: Final = _text("TTA")


def wrap(payload: bytes) -> bytes:
    """Frame one payload: FE 32, its length plus one as three digits, text, FD."""
    return b"\xfe\x32" + f"{len(payload) + 1:03}".encode("ascii") + payload + b"\xfd"


def unwrap(frame: bytes) -> bytes | None:
    """Read the length digits and return the payload, as the app does."""
    digits = frame[2:5]
    if len(digits) != 3 or not digits.isdigit():
        return None
    end = int(digits) + 4
    return frame[5:end] if 5 <= end <= len(frame) else None


def clock(now: datetime) -> Request:
    """Local time, then the weekday with Monday as 1, then the seconds."""
    return _text(f"ST{now:%y%m%d%H%M}{now.isoweekday()}{now:%S}")


def saved_firmness(side: str, zone: str = "") -> Request:
    return _text(f"U{zone or 'M'}{side}")


def zone_firmness(side: str, zone: str) -> Request:
    return _text(f"C{zone}{side}0")


def relax_speed(side: str) -> Request:
    return _text(f"RX{side}S0")


def care(side: str, part: str, rounds: int | None = None, *, run: bool = True) -> Request:
    """Start or stop a care program, or ask for its state without ``rounds``."""
    if rounds is None:
        return _text(f"{CARE[part]}{side}S")
    if not 0 <= rounds <= 15:
        raise ValueError("Invalid care rounds")
    return _text(f"{CARE[part]}{side}{'C' if run else 'P'}{rounds:X}")


def stop_care(side: str, part: str) -> Request:
    """BEREX stops a care program without repeating its rounds."""
    return _text(f"{CARE[part]}{side}P")


def posture(side: str, part: str, action: str = "query") -> Request:
    letter = {"up": "U", "down": "D", "pause": "P", "query": "S"}[action]
    return _text(f"{POSTURE[part]}{side}{letter}")


def flat(side: str, run: bool | None = None) -> Request:
    return _text(f"SF{side}" + ("S" if run is None else "C" if run else "P"))


def alarm_activity(side: str) -> Request:
    return _text(f"AM{side}S")


def flat_remaining(side: str) -> Request:
    return _text(f"PTR{side}")


def write_alarm(alarm: Alarm) -> Request:
    if not 1 <= alarm.index <= 5:
        raise ValueError("Invalid alarm index")
    return alarm.write()


def delete_alarm(alarm: Alarm) -> Request:
    """Echo the stored time and days with the keep and enabled flags cleared."""
    if not 1 <= alarm.index <= 5:
        raise ValueError("Invalid alarm index")
    return Alarm(alarm.side, alarm.index, False, alarm.at, alarm.days).write(delete=True)


type Reading = int | bool | str | None | Alarm | tuple[int | bool | str | date | None, ...]


class Reply(NamedTuple):
    """One decoded reply. ``op`` is the reply's own letters."""

    op: str
    side: str
    value: Reading


# The app matches these anywhere in one notification, without joining notifications.
_PATTERNS: Final = tuple(
    (op, re.compile(pattern))
    for op, pattern in (
        ("CP", r"<CP([LRC])([1-9])([01])([0-9])?>"),
        ("ZONE", r"<(CS|CW|CH|CC)([LRC])([1-9])?([01])?>"),
        ("CZ", r"<CZ([0-9]{4})([0-9]{4})([0-9]{4})([0-9]{3})>"),
        ("MEM", r"<(UM|US|UW|UH|UC)([LRC])([1-9])>"),
        ("UZ", r"<UZ([1-9]{3})([1-9]{4})([1-9]{4})([1-9]{4})>"),
        ("RR", r"<RR([LRC])(CM|AC|FN|BS)([0-9A])?(.{4})?(.)?>"),
        ("RS", r"<RS([LRC])([0-9]{2})>"),
        ("RX", r"<RX([01])([01])>"),
        ("CARE", r"<(WC|WA|WB)([LR])([IPKU])(.)?(.)?>"),
        ("STR", r"<(SH|SW|SL)([LR])([UDPKM])([0-9])>"),
        ("SF", r"<SF([LR])([IK])([0-9])([0-9])([0-9])>"),
        ("BS", r"<BS([LRC])(EN|DS|OT)>"),
        ("LT", r"<LT([LR])([ED])>"),
        ("IN", r"<(INAC|INCM)([0-5])?>"),
        ("INAE", r"<INAE([0-9])>"),
        ("OS", r"<OS(EN|DS)>"),
        ("PR", r"<PR([LR])([0-9]{3}),([0-9]{3}),([0-9]{3}),([0-9]{3})>"),
        ("PTR", r"<PTR([LR]?)([0-9][0-9][0-9][0-9])>"),
        ("AM", r"<AM([LR])([IKS])([0-5])?>"),
        ("SR", r"<SR(NP|LD|RW)"),
        ("VER", r"<M([1-9A-K])R[0-9]>"),
        ("DS", r"<DS([LRC]?)([0-9]{6})([0-9]{6})"),
        ("AR", r"(<ARS|AR([LRC])([0-9]{2})([01])([0-9]{4})([01]{7})|ARE>|AR[LRC])"),
        ("DG", r"<DG[LR](?:S|E|[0-3][0-9]{14})>"),
    )
)


def _hex(digit: str | None) -> int | None:
    try:
        return int(digit or "", 16)
    except ValueError:
        return None


def _reply(op: str, m: re.Match[str]) -> Iterator[Reply]:
    g = m.groups()
    match op:
        case "CP":
            yield Reply("CP", g[0], (int(g[1]), g[2] == "1", int(g[3]) if g[3] else None))
        case "ZONE":
            busy = None if g[3] is None else g[3] == "1"
            yield Reply(g[0], g[1], (int(g[2]) if g[2] else None, busy))
        case "CZ":
            yield Reply("CZ", "", tuple(map(int, "".join(g))))
        case "MEM":
            yield Reply(g[0], g[1], int(g[2]))
        case "UZ":
            for i, side in enumerate(SIDES):
                yield Reply("UM", side, int(g[0][i]))
                for zone, level in zip(ZONE_LETTERS, g[i + 1], strict=True):
                    yield Reply("U" + zone, side, int(level))
        case "RR":
            yield Reply("RR", g[0], (RELAX_STATES[g[1]], g[3]))
        case "RS":
            minutes = int(g[1])
            yield Reply("RS", g[0], minutes if minutes in (5, 10, 15, 30) else 5)
        case "RX":
            yield Reply("RX", "", (g[0] == "1", g[1] == "1"))
        case "CARE":
            yield Reply(g[0], g[1], (CARE_STATES[g[2]], _hex(g[3]), _hex(g[4])))
        case "STR":
            yield Reply(g[0], g[1], (POSTURE_STATES[g[2]], int(g[3])))
        case "SF":
            running = g[1] == "I"
            if not running:
                # An idle reply carries the three levels in place of the progress.
                for op, level in zip(POSTURE.values(), g[2:], strict=True):
                    yield Reply(op, g[0], (None, int(level)))
            yield Reply("SF", g[0], (running, int("".join(g[2:])) if running else None))
        case "BS":
            yield Reply("BS", g[0], {"EN": "automatic", "DS": "off", "OT": "once"}[g[1]])
        case "LT":
            yield Reply("LT", g[0], g[1] == "E")
        case "IN":
            yield Reply("IN", "", (int(g[1]) if g[1] else None, g[0] == "INAC"))
        case "INAE":
            yield Reply("IN", "", (int(g[0]), None))
        case "OS":
            yield Reply("OS", "", g[0] == "EN")
        case "PR":
            yield Reply("PR", g[0], tuple(min(150, int(column)) for column in g[1:]))
        case "PTR":
            yield Reply("PTR", g[0], int(g[1]))
        case "AM":
            yield Reply("AM", g[0], (g[1] in "IS", int(g[2]) * 20 if g[2] else None))
        case "SR":
            yield Reply("SR", "", g[0] == "RW")
        case "VER":
            yield Reply("VER", "", f"V{g[0]}.0")
        case "DS":
            try:
                dates = parse_date(g[1]), parse_date(g[2])
            except ValueError:
                # Zeros mean an empty store. Never answer other bad dates by erasing it.
                yield Reply("DS", g[0], None)
            else:
                yield Reply("DS", g[0], dates)
        case "AR":
            if g[0] in ("<ARS", "ARE>"):
                yield Reply("AR", "", g[0].strip("<>")[2])
                return
            try:
                alarm = Alarm.parse(f"<{g[0]}>")
            except ValueError:
                # A record that cannot be read must not look like a free slot.
                yield Reply("AR", g[1], None)
            else:
                yield Reply("AR", alarm.side, alarm)
        case "DG":
            yield Reply("DG", m.group()[3], m.group())


def parse(text: str) -> tuple[Reply, ...]:
    """Decode every reply in one notification, in the order the bed sent them."""
    found = [(m.start(), op, m) for op, pattern in _PATTERNS for m in pattern.finditer(text)]
    return tuple(
        reply for _start, op, m in sorted(found, key=lambda hit: hit[0]) for reply in _reply(op, m)
    )


def _side(letter: str) -> str:
    if letter not in SIDES:
        raise ValueError("Unknown side")
    return letter


def _berex(frame: str, combined: bool) -> Iterator[Reply]:
    op = frame[1:3]
    match op:
        case "OS":
            yield Reply(op, "", frame[3:5] == "EN")
        case "CP":
            yield Reply(op, _side(frame[3]), (int(frame[4]) or None, int(frame[5]) > 0, None))
        case "CS" | "CW" | "CH" | "CC":
            yield Reply(op, _side(frame[3]), (int(frame[4]) or None, int(frame[5]) > 0))
        case "CZ":
            digits = tuple(map(int, frame[3:18]))
            for side in "C" if combined else "LR":
                i = SIDES.index(side)
                for zone, level in zip(ZONE_LETTERS, digits[i * 4 :][:4], strict=True):
                    yield Reply("C" + zone, side, (level or None, digits[12 + i] > 0))
        case "UM" | "US" | "UW" | "UH" | "UC":
            yield Reply(op, _side(frame[3]), int(frame[4]) or None)
        case "UZ":
            digits = tuple(map(int, frame[3:18]))
            for side, level in zip(SIDES, digits[:3], strict=True):
                yield Reply("UM", side, level or None)
            for side in "C" if combined else "LR":
                first = 3 + SIDES.index(side) * 4
                for zone, level in zip(ZONE_LETTERS, digits[first:][:4], strict=True):
                    yield Reply("U" + zone, side, level or None)
        case "RR":
            yield Reply(op, _side(frame[3]), (RELAX_STATES.get(frame[4:6], "busy"), None))
        case "RX":
            yield Reply(op, "", (int(frame[3]) == 1, int(frame[4]) == 1))
        case "RS":
            yield Reply(op, _side(frame[3]), int(frame[4:6]))
        case "FV":
            yield Reply("VER", "", ".".join(str(int(digit)) for digit in frame[6:9]))
        case "IN":
            yield Reply(op, "", (None, frame == "<INAC>"))
        case "LT":
            yield Reply(op, _side(frame[3]), frame[4] == "E")
        case "BS":
            setting = {"OT": "once", "EN": "automatic"}.get(frame[4:6], "off")
            yield Reply(op, _side(frame[3]), setting)
        case "PR":
            columns = (min(150, int(frame[i : i + 3])) for i in (4, 8, 12, 16))
            yield Reply(op, _side(frame[3]), tuple(columns))
        case "WC" | "WA" | "WB":
            status = {"I": "running", "P": "finishing"}.get(frame[4], "idle")
            yield Reply(op, _side(frame[3]), (status, None, None))
        case "SH" | "SW" | "SL":
            status = {"U": "raising", "D": "lowering", "P": "finishing"}.get(frame[4], "idle")
            # The level only counts once the part has stopped.
            level = int(frame[5]) if status == "idle" else None
            yield Reply(op, _side(frame[3]), (status, level))
        case "SF" | "SP":
            side = _side(frame[3])
            levels = frame[5:8] if op == "SF" else frame[4:7]
            for part, level in zip(POSTURE.values(), levels, strict=True):
                yield Reply(part, side, (None, int(level)))
            if op == "SF":
                status = {"I": "running", "P": "finishing"}.get(frame[4], "idle")
                yield Reply(op, side, status)
        case "DS":
            try:
                dates = parse_date(frame[4:10]), parse_date(frame[10:16])
            except ValueError:
                yield Reply(op, "", None)
            else:
                yield Reply(op, "", dates)
        case "AR":
            if frame[3] in "SE":
                yield Reply(op, "", frame[3])
                return
            try:
                alarm = Alarm.parse(frame)
            except ValueError:
                # A record that cannot be read must not look like a free slot.
                yield Reply(op, "", None)
            else:
                yield Reply(op, alarm.side, alarm)
        case "DG":
            # Only the letter after the side marks the start and the end.
            yield Reply(op, _side(frame[3]), frame[:5] + ">" if frame[4] in "SE" else frame)


def parse_berex(frame: str, *, combined: bool) -> tuple[Reply, ...]:
    """Decode one whole frame. A damaged one raises ``ValueError``.

    A zone snapshot holds separate and combined levels. Only the ones for the
    mode the bed is in count.
    """
    try:
        return tuple(_berex(frame, combined))
    except IndexError:
        raise ValueError("Short frame") from None
