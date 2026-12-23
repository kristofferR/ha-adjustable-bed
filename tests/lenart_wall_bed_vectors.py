"""Literals from the frozen Lenart Electric Bed Concept 2.0.0 report.

analysis.json SHA-256
a02a33f023aa148f2fa090733a336f810798aa4b44ef93d6df8100803bea8832
"""

from datetime import UTC, datetime

COMMANDS = {"open": b"\x01", "close": b"\x02", "calibrate": b"\x03", "stop": b"\x04"}
CLOCKS = {
    datetime(2026, 12, 23, 4, 26, 40, 123456, tzinfo=UTC): bytes.fromhex("804d2b6b"),
    datetime(2023, 11, 14, 22, 13, 20, 999999, tzinfo=UTC): bytes.fromhex("00f15365"),
}
VERSIONS = {"6500": 101, "65": 101, "6501": 357, "": None, "6400ff": 100}
CYCLES = {"2a": 42, "ff01": 255, "": None}
_RECORD = "00f15365 00000000" + "00" * 8
# Record, then its time, code, value and the app's label.
EVENTS = {
    f"{_RECORD} 00 000000 00": (1_700_000_000, 0, 0, "00"),
    f"{_RECORD} 04 000000 09": (1_700_000_000, 4, 9, "A1"),
    f"{_RECORD} 0c 000000 07": (1_700_000_000, 12, 7, "E7"),
    f"{_RECORD} 0d 000000 03": (1_700_000_000, 13, 3, "F3"),
    f"{_RECORD} 0e 000000 05": (1_700_000_000, 14, 5, "Px"),
    f"{_RECORD} 12 000000 00": (1_700_000_000, 18, 0, "U18"),
}
