"""Literals from the frozen Sleep Smarter 1.0.00 (com.reidea.ormatek) report.

analysis.json SHA-256
35adc3e46422bca1b3c0acddff6529400a1ae837566b47cec97857a84e75cdd3
"""

from datetime import datetime


def _frame(head: str, checksum: str) -> bytes:
    """A frozen row: tag and arguments, zeros up to byte 18, then its checksum."""
    return bytes.fromhex(head).ljust(19, b"\0") + bytes.fromhex(checksum)


FRAMES = {
    "head_up": _frame("4154434250 01 00", "6b"),
    "head_down": _frame("4154434250 ff 00", "69"),
    "feet_up": _frame("4154434250 00 01", "6b"),
    "feet_down": _frame("4154434250 00 ff", "69"),
    "stop": _frame("4154434250 00 00", "6a"),
    "cancel": _frame("4154434248 00", "62"),
    "zero_g": _frame("4154434248 01", "63"),
    "flat": _frame("4154434248 02", "64"),
    "quiet_sleep": _frame("4154434248 03", "65"),
    "tv": _frame("4154434248 04", "66"),
    "favorite": _frame("415443424d 41", "a8"),
    "store": _frame("4154434253 41", "ae"),
    "light_off": _frame("415443424c 00", "66"),
    "light_on": _frame("415443424c 01", "67"),
    "massage_off": _frame("4154434247 00", "61"),
    "massage_on": _frame("4154434247 01", "62"),
    "timer_10": _frame("415443424754 01", "b6"),
    "timer_20": _frame("415443424754 02", "b7"),
    "timer_30": _frame("415443424754 03", "b8"),
    "wave_0": _frame("415443424757 00", "b8"),
    "wave_1": _frame("415443424757 01", "b9"),
    "wave_2": _frame("415443424757 02", "ba"),
    "wave_3": _frame("415443424757 03", "bb"),
    "head_0": _frame("415443424748 00", "a9"),
    "head_1": _frame("415443424748 01", "aa"),
    "head_2": _frame("415443424748 02", "ab"),
    "head_3": _frame("415443424748 03", "ac"),
    "feet_0": _frame("415443424746 00", "a7"),
    "feet_1": _frame("415443424746 01", "a8"),
    "feet_2": _frame("415443424746 02", "a9"),
    "feet_3": _frame("415443424746 03", "aa"),
}
CLOCKS = {
    datetime(2026, 12, 23, 7, 5, 9): _frame("41544344 1a 0c 17 07 05 09", "6e"),
    # The report's second row clamps second 60, which Python's clock never shows.
    datetime(2018, 1, 2, 23, 59, 59): _frame("41544344 12 01 02 17 3b 3b", "be"),
}
