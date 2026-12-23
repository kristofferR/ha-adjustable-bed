"""Ativita text records. One characteristic value is one whole message."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
RENAME: Final = b"&RN"
CONFIG: Final = b"Z1"
DIRECTIONS: Final = ("CC", "CB", "PC", "PB")
DAYS: Final = ("SI", "TE", "QA", "QI", "SE", "SB", "DO")  # Monday first in HA.
ENGLISH_DAYS: Final = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")  # Only ever sent.
POINTS: Final = {"S": (0, 1, 2, 3), "$": (0, 2, 3), "s": (0, 3)}


def low_bytes(text: str) -> bytes:
    """The bridge keeps the low byte of each UTF-16 code unit."""
    return text.encode("utf-16le", "surrogatepass")[::2]


def rename(name: str) -> bytes:
    return RENAME + low_bytes(name) + b"\r"


def clock(now: datetime) -> bytes:
    return f"WT{now:%H%M%S}{now.isoweekday() % 7 + 1}".encode()


def setting(key: str, value: int) -> bytes:
    return f"{key}{int(value)}".encode()


def motion(bank: str, *directions: str, absent: Collection[str] = ()) -> bytes:
    """Run ``directions`` and clear the rest. ``absent`` slots repeat the bed's N."""
    if bank not in ("M", "ME") or not {"", *DIRECTIONS}.issuperset(directions):
        raise ValueError("Invalid motion bank or direction")
    if any(set(pair).issubset(directions) for pair in (DIRECTIONS[:2], DIRECTIONS[2:])):
        raise ValueError("Opposite directions")
    return bank.encode() + b"".join(
        key.encode() + b"N" if key in absent else setting(key, key in directions)
        for key in DIRECTIONS
    )


def points(layout: str, active: set[int]) -> bytes:
    bits = [int(i in active and i in POINTS[layout]) for i in range(4)]
    return f"E{layout}{bits[0]}L{bits[1]}C{bits[2]}P{bits[3]}".encode()


def alarm(time: str, *, enable: bool) -> bytes:
    return b"G" + time.encode("ascii") + (b"WG1" if enable else b"")


def _number(text: str) -> int | None:
    """Like parseInt, accept a numeric prefix. Invalid values stay unknown."""
    # ECMAScript whitespace in the one-byte alphabet. A radix prefix commits to hex.
    match = re.match(r"[\t-\r \xa0]*[+-]?(?:0[xX][0-9a-fA-F]+|(?!0[xX])[0-9]+)", text)
    if not match:
        return None
    return int(match[0], 16 if "x" in match[0].lower() else 10)


@dataclass(slots=True)
class Status:
    """The last settings and capability flags on one subscription."""

    hidden: set[str] = field(default_factory=set)
    enabled: dict[str, bool] = field(default_factory=dict)
    values: dict[str, int | None] = field(default_factory=dict)
    running: dict[str, tuple[str, ...]] = field(default_factory=dict)
    directions: dict[str, tuple[str, ...]] = field(default_factory=dict)
    selected: set[int] = field(default_factory=set)
    layout: str = "S"
    limit: str = ""
    unit: str = "H"
    infinite: bool = False
    message: bool = False
    reported_h: bool = False
    send_power: bool = True
    packages: bool = False
    rename: bool = False
    alarm_time: str = ""
    days: set[int] = field(default_factory=set)
    # Only Ativitá Lite reports these: the alarm's repeat flag and the end of a status.
    repeat: bool | None = None
    complete: bool = False

    def _visible(self, key: str, visible: bool) -> bool:
        if visible:
            self.hidden.discard(key)
        else:
            self.hidden.add(key)
        return visible

    def receive(self, data: bytes) -> str | None:
        """Apply one notification and return the affected setting, if known."""
        text = data.decode("latin1")
        key, value = text[:1], text[1:]
        if not key:
            return None
        if key == "W":
            if value.startswith("M"):
                self.message = True
            elif value and value[0] in "VBLOGUQ":
                self.enabled[value[0]] = value[1:2] == "1"
            else:
                return None
            return text[:2]
        if key == "M":
            if value == "N":
                self.hidden.add(key)
                return key
            if value.startswith("E"):
                key, value = "ME", value[1:]
            self.hidden.discard(key)
            bits = dict(zip(DIRECTIONS, (value[i : i + 1] for i in (2, 5, 8, 11)), strict=True))
            self.directions[key] = tuple(d for d in DIRECTIONS if bits[d] != "N")
            self.running[key] = tuple(d for d in ("CC", "CB", "PB", "PC") if bits[d] == "1")[:1]
        elif key == "E":
            self.layout = value[:1] if value[:1] in POINTS else "S"
            self.selected = {i for i in POINTS[self.layout] if value[1 + 2 * i : 2 + 2 * i] == "1"}
        elif key == "N":
            if self._visible(key, not value.startswith("N")):
                self.values[key] = int(not value.startswith("0"))
                self.infinite |= "I" in value
        elif key == "Y":
            self.hidden.add("LField")
        elif key == "G":
            self.alarm_time = value
            self.days.clear()
        elif key == "R" and value[:2] in DAYS:
            day = DAYS.index(value[:2])
            (self.days.add if value[2:3] == "1" else self.days.discard)(day)
        elif key == "@":
            if self._visible("@U", value[1:2] != "N"):
                self.values["@U"] = _number(value[1:2])
            return "@U"
        elif key == "#" and value[:2] in ("P1", "PN"):
            self.packages = value[1] == "1"
        elif data.startswith(RENAME):
            self.rename = True
        elif key in "VIHTJFBDCLOPUKQ":
            if not self._visible(key, key == "Q" or value != "N") or key == "K":
                return key
            if key == "V" and value not in ("1", "2"):
                return key
            if key in "HTFDO" and value == "0":
                return key
            if key == "L" and value == "0":
                self.enabled["L"] = False
                return "WL"
            if key == "H":
                self.reported_h = True
            if key == "D":
                self.send_power = False
            if key in "BL":
                marker = next((c for c in ("YX" if key == "B" else "HM") if c in value), "")
                if key == "B":
                    self.limit = marker
                elif marker:
                    self.unit = marker
                if marker:
                    value = value[:-1]
            n = _number(value)
            self.values[key] = 1 if key in "IB" and n == 0 else n
        else:
            return None
        return key


# The rows Ativitá Lite shows only after their report, by the letter that reports them.
_LITE_ROWS: Final = {
    **{key: (key,) for key in "BCDGHIMOPUV"},
    "F": ("F", "FField"),
    "J": ("JField",),
    "L": ("L",),
    "N": ("NField",),
    "Y": ("LField",),
}
# Its screens start empty. The rows it never shows stay hidden.
LITE_UNREPORTED: Final = frozenset(
    {"E", "K", "T", "@U", "WM", "Infinite", *(row for rows in _LITE_ROWS.values() for row in rows)}
)


class LiteStatus(Status):
    """Ativitá Lite reads the same letters under older rules.

    Every N hides its own row, Y can show the Quântica timer again, an alarm
    time keeps its weekdays, and head and legs run at the same time.
    """

    __slots__ = ()

    def receive(self, data: bytes) -> str | None:
        text = data.decode("latin1")
        key, value = text[:1], text[1:]
        if key == "Z":
            self.complete = True
            return key
        if key == "W":
            return super().receive(data) if value[:1] in tuple("BGLOUV") else None
        if key == "E":
            if value[:1] not in POINTS:
                return None
            self.hidden.discard("E")
            return super().receive(data)
        if key == "R":
            if value[:2] != "RE":
                return super().receive(data)
            self.repeat = value[2:3] == "1"
            return "RRE"
        if key not in _LITE_ROWS or key == "M" and value[:1] == "E":
            return None
        shown = value[:1] != "N"
        for row in _LITE_ROWS[key]:
            self._visible(row, shown)
        if not shown:
            return key
        # Two digits at most. A leading zero reads as zero.
        n = _number(value[:2]) if value[:1] != "0" or key in "CJPU" else 0
        if key == "M":
            if value[:1] != "0":  # M0 shows the page and changes no arrow.
                super().receive(data)
                self.running[key] = tuple(
                    d for d, bit in zip(DIRECTIONS, value[2::3], strict=False) if bit == "1"
                )
        elif key == "G":
            self.alarm_time = value[:4]
        elif key == "N":
            self.values[key] = int(value[:1] != "0")
        elif key == "L":
            self.hidden.discard("LField")
            if n:
                self.values[key] = n
        elif key == "Y":
            if value[:1] != "1":
                self.values["L"] = n
        elif key in "BI":
            self.values[key] = n or 1
        elif key in "CJPU" or n and key in "DFHO":
            self.values[key] = n
            self.reported_h |= key == "H"
        return "L" if key == "Y" else key
