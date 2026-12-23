"""Ortho-Well and OrthoWell Smart pump lines: one maker, two dialects.

Every line is ASCII and ends with a line feed. There is no checksum.

``DG-`` pumps take ``S``, a chamber letter and a command character, as AHB MyBed's
pump does, and that codec builds the targets. This one adds the characters 2, 3
and 4 and reads the ``EX`` reports by each app's own rule. ``DG+`` pumps take the
PV20 lines Smart Zone Bed and Smart Air Bed already build. Their reports may be
shorter than the ones those apps accept, so only the parser is new.

"left" and "right" are the letters L and R, or channels 0 and 1. What they
stand for on the mattress is up to the app's profile.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Final

from . import ahb_mybed, smart_air_bed, smart_zone_bed
from .ahb_mybed import SIDES as SIDES
from .ahb_mybed import Side as Side

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
# DG+ pumps report here, DG- pumps on the write characteristic.
CHANNEL_NOTIFY: Final = "0000ffe2-0000-1000-8000-00805f9b34fb"

MAXIMUM: Final = 60
_LETTER: Final[dict[Side, str]] = {"left": "L", "right": "R"}
_MAX_LINE: Final = 256

# DG- pumps
END: Final = b"S2\n"


def letter_target(side: Side, value: int) -> bytes:
    return ahb_mybed.set_firmness(side, limited(value))


def letter_stop(side: Side) -> bytes:
    """Stop one chamber. The pump answers with a report, so it is also the query."""
    return f"S{_LETTER[side]}2\n".encode("ascii")


def letter_run(side: Side, *, up: bool) -> bytes:
    """Raise or lower one chamber until its stop."""
    return f"S{_LETTER[side]}{3 if up else 4}\n".encode("ascii")


# DG+ pumps
STATUS: Final = smart_zone_bed.STATUS_QUERY


def channel_target(side: Side, value: int) -> bytes:
    return smart_air_bed.pressure(0 if side == "left" else 1, limited(value))


def channel_query(side: Side) -> bytes:
    return smart_zone_bed.channel_frame(
        smart_zone_bed.ChannelCommand.SELECT, 0 if side == "left" else 1
    )


def limited(value: int) -> int:
    return min(MAXIMUM, max(0, value))


@dataclass(frozen=True, slots=True)
class Report:
    """One report. Ortho-Well leaves out a pressure it cannot read."""

    pressure: dict[Side, int]
    moving: bool


_SIGNED: Final = re.compile(r"[+-]?[0-9]+")
_LETTER_REPORT: Final = re.compile(r"EX[0-9]{16}")
_CHANNEL_REPORT: Final = re.compile(r"RET>SP>([0-9A-Fa-f]{10,})(?:>.*)?")


def parse_zones(notification: bytes) -> Report | None:
    """Ortho-Well: a notification is one report, idle only at full length in state 00."""
    text = notification.decode("ascii", "replace")
    if not text.startswith("EX"):
        return None
    text = text.replace("\n", "")
    pressure: dict[Side, int] = {}
    for side, start in (("left", 5), ("right", 11)):
        field = text[start : start + 3]
        if len(field) == 3 and _SIGNED.fullmatch(field):
            pressure[side] = int(field)
    return Report(pressure, len(text) != 18 or text[16:] != "00")


def parse_letter_line(line: str) -> Report | None:
    """OrthoWell Smart on a DG- pump: sixteen digits, idle when the last is 0."""
    if _LETTER_REPORT.fullmatch(line) is None:
        return None
    return Report({"left": int(line[5:8]), "right": int(line[11:14])}, line[17] != "0")


def parse_channel_line(line: str) -> Report | None:
    """OrthoWell Smart on a DG+ pump: hexadecimal bytes, two of them the pressures."""
    if (match := _CHANNEL_REPORT.fullmatch(line)) is None:
        return None
    _, flags, _, left, right, *_ = bytes.fromhex(match[1][:10])
    return Report({"left": left, "right": right}, flags & 3 != 0)


class LineStream:
    """OrthoWell Smart joins notifications and splits them at line feeds."""

    def __init__(self) -> None:
        self._pending = b""

    def feed(self, chunk: bytes) -> Iterator[str]:
        *lines, self._pending = (self._pending + chunk).split(b"\n")
        self._pending = self._pending[-_MAX_LINE:]
        for line in lines:
            if text := line.decode("ascii", "replace").strip():
                yield text
