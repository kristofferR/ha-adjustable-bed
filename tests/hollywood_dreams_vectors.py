"""Dreams by Hollywood 1.0.0: every panel button and settings frame of the accepted report."""

from __future__ import annotations

from typing import NamedTuple

# The report missed the Flat and Zero G buttons of Five, Six, SixZG and E: the app
# builds them as constants (``ImageButton`` with ``$O`` or ``$T`` in the object pool).
EVIDENCE = "A439 clean-room report, 2026-12-23"


class Panel(NamedTuple):
    """The buttons one name shows, each by the letter it sends after ``$``."""

    selector: str  # name characters 8 and 9; a 0 in the second place is any other character
    flag: str  # name character 13
    panel: str
    axes: str  # up and down letters
    fallback: str  # repeats while held; a short press adds three more writes
    held: str  # repeats while held
    tap: str  # one write; Z, a and W save a position


# fmt: off
PANELS = (
    Panel("15", "0", "A", "head=KL foot=MN lumbar=PQ", "ORST", "UV", "ZaA"),
    Panel("15", "H", "A", "head=KL foot=MN lumbar=pq", "ORST", "UV", "ZaA"),
    Panel("A0", "0", "A", "head=KL foot=MN lumbar=PQ", "ORST", "UV", "ZaA"),
    Panel("A0", "H", "A", "head=KL foot=MN lumbar=pq", "ORST", "UV", "ZaA"),
    Panel("35", "0", "D", "head=KL foot=MN neck=PQ", "O", "UV", "ZaACDB"),
    Panel("45", "0", "D", "head=KL foot=MN lumbar=PQ", "O", "UV", "ZaACDB"),
    Panel("85", "0", "D", "head=KL foot=MN tilt=PQ", "O", "UV", "ZaACDB"),
    Panel("C0", "0", "D", "head=KL foot=MN neck=PQ", "O", "UV", "ZaACDB"),
    Panel("41", "0", "Four", "head=KL", "", "ORSTUV", "ZaACDB"),
    Panel("42", "0", "Four", "head=KL foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("43", "0", "Four", "neck=PQ head=KL foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("44", "0", "Four", "neck=PQ head=KL lumbar=pq foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("40", "0", "Four", "head=KL foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("25", "0", "Four", "head=KL lumbar=PQ foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("55", "0", "Four", "neck=PQ head=KL foot=MN tilt=pq", "", "ORSTUV", "ZaACDB"),
    Panel("B0", "0", "Four", "head=KL foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("95", "0", "WR1140", "head=KL foot=MN tilt=PQ", "", "ORSTUV", "ZaACDB"),
    Panel("96", "0", "WR1140", "head=KL foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("97", "0", "WR1140", "neck=PQ head=KL lumbar=pq foot=MN", "", "ORSTUV", "ZaACDB"),
    Panel("98", "0", "WR1140", "head=KL lumbar=pq foot=MN", "", "ORSTUV", "ZaACDB"),
    # Panel Zero's tilt down is the one motor key without a stop frame.
    Panel("00", "0", "Zero", "head=KL foot=MN combined=pq tilt=PQ", "OGHJEFI", "UV", "ZaA"),
    Panel("11", "0", "One", "head=KL", "", "O", ""),
    Panel("12", "0", "One", "head=KL foot=MN", "", "O", ""),
    Panel("13", "0", "One", "neck=PQ head=KL foot=MN", "", "O", ""),
    Panel("10", "0", "One", "neck=PQ head=KL foot=MN", "", "O", ""),
    Panel("Z0", "0", "One", "neck=PQ head=KL foot=MN", "", "O", ""),
    Panel("21", "0", "Two", "head=KL", "", "OUV", "ZaACDB"),
    Panel("22", "0", "Two", "head=KL foot=MN", "", "OUV", "ZaACDB"),
    Panel("23", "0", "Two", "neck=PQ head=KL foot=MN", "", "OUV", "ZaACDB"),
    Panel("20", "0", "Two", "head=KL foot=MN", "", "OUV", "ZaACDB"),
    Panel("31", "0", "Three", "head=KL", "", "ORSTUV", "ZaA"),
    Panel("32", "0", "Three", "head=KL foot=MN", "", "ORSTUV", "ZaA"),
    Panel("33", "0", "Three", "neck=PQ head=KL foot=MN", "", "ORSTUV", "ZaA"),
    Panel("34", "0", "Three", "neck=PQ head=KL lumbar=pq foot=MN", "", "ORSTUV", "ZaA"),
    Panel("30", "0", "Three", "head=KL foot=MN", "", "ORSTUV", "ZaA"),
    Panel("65", "0", "Three", "head=KL lumbar=PQ foot=MN", "", "ORSTUV", "ZaA"),
    Panel("75", "0", "Three", "neck=PQ head=KL lumbar=pq foot=MN", "", "ORSTUV", "ZaA"),
    Panel("50", "0", "Five", "head=KL", "O", "", ""),
    Panel("60", "0", "Six", "head=KL foot=MN", "O", "", ""),
    Panel("70", "0", "Seven", "head=KL foot=MN", "O", "UV", "ZaACDB"),
    Panel("80", "0", "Eight", "head=KL foot=MN", "ORST", "UV", "ZaA"),
    Panel("90", "0", "Nine", "head=KL foot=MN", "", "O", ""),
    Panel("D0", "0", "SixZG", "head=KL foot=MN", "T", "", ""),
    Panel("E0", "0", "E", "head=KL", "O", "R", "WA"),
)
# fmt: on

SYNC_ON = b"$#000120000000003R\r"
SYNC_OFF = b"$#000150000000004R\r"
SYNC_WIRELESS = b"$#330490000000013R\r"
SYNC_WIRED = b"$#330490000100012R\r"
LIGHT_10_MINUTES = b"$#003190001000010R\r"
LIGHT_90_MINUTES = b"$#003190009000002R\r"
LIGHT_OFF = b"$#003190000000011R\r"
ALARM_OFF_0730 = b"$#073000001700002R\r"
ALARM_1_0730 = b"$#073000011800012R\r"
ALARM_2_2205 = b"$#220500021900015R\r"
RED = (b"$#003150012000004R\r", b"$#003160000000004R\r", b"$#003170000000005R\r")
WHITE = (b"$#003150012000004R\r", b"$#003160012000007R\r", b"$#003170012000006R\r")
# Red below 10 and green or blue below 30, on the 0 to 120 scale, are sent as 0.
CUT_OFF = (b"$#003150000000007R\r", b"$#003160000000004R\r", b"$#003170000000005R\r")
MUSIC_VOLUME_11 = b"$#M11\rR\r"
MUSIC_MODES = {
    "vocal": b"$#M11\r$#T10\r$#B05\r$#V05\rR\r",
    "cinema": b"$#M11\r$#T18\r$#B16\r$#V15\rR\r",
    "entertainment": b"$#M11\r$#T15\r$#B19\r$#V17\rR\r",
}


def name(selector: str = "15", *, light: str = "D", page: str = "0", flag: str = "0") -> str:
    """A synthetic Bluetooth name; the app reads only characters 8 to 11 and 13."""
    return f"HHC00000{selector}{light}{page}0{flag}"


def letter(key: str, *, wrapped: bool = False) -> bytes:
    """A button's frame, wrapped where name character 11 is ``M``."""
    return b"$#$" + key.encode() + b"R\r" if wrapped else b"$" + key.encode()
