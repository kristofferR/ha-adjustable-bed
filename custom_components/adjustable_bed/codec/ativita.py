"""Ativita text records. One characteristic value is one whole message."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
RENAME: Final = b"&RN"
CONFIG: Final = b"Z1"
DIRECTIONS: Final = ("CC", "CB", "PC", "PB")
DAYS: Final = ("SI", "TE", "QA", "QI", "SE", "SB", "DO")  # Monday first in HA.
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


def motion(bank: str, direction: str = "") -> bytes:
    if bank not in ("M", "ME") or direction and direction not in DIRECTIONS:
        raise ValueError("Invalid motion bank or direction")
    return bank.encode() + b"".join(setting(key, key == direction) for key in DIRECTIONS)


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
    active: dict[str, str] = field(default_factory=dict)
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
            self.active[key] = next((d for d in ("CC", "CB", "PB", "PC") if bits[d] == "1"), "")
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
