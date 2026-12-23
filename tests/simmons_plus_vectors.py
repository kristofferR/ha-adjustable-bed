"""Frozen frames and status parses of SIMMONS+ 1.1.0 (10), ``com.keeson.ximengsi``."""

KEYS = {
    "release": "04020000000000",
    "head_up": "04020000000100",
    "head_down": "04020000000200",
    "foot_up": "04020000000400",
    "foot_down": "04020000000800",
    "flat": "04020800000000",
    "zero_g": "04020000100000",
    "memory": "04020001000000",
    "tv": "04020000400000",
    "reading": "04020000200000",
    "anti_snore": "04020000800000",
    "lull": "04024000000000",
    "soothe": "04028000000000",
    "leg_massage": "04020000040000",
    "massage_mode": "04020400000000",
    "massage_timer": "04020000020000",
    "light": "04020002000000",
}
POLL = "00b0"
SNORE_RESPONSE = "0603000080005a19"
CLOCKS = {
    "2026-12-23T09:05:30": "e780017e0b1709051ecb",
    "2027-01-01T00:00:00": "e780017f000100000017",
}
# Hour, minute, weekdays from Monday (none is once) and effect of each slot.
ALARMS = (
    ((), "ed80030000000000000000000000008f"),
    (((7, 30, (0, 1, 2, 3, 4, 5, 6), "zero_g"),), "ed8003071eff800000000000000000eb"),
    (
        ((7, 30, (0, 1, 2, 3, 4), "head_up"), None, (22, 5, (), "zero_g")),
        "ed8003071ebe900000000016057f8002",
    ),
    (((6, 0, (5, 6), "zero_g"),), "ed80030600c180000000000000000048"),
)
# Massage seconds, mode, leg level, program, elapsed seconds and light.
STATUS = {
    "a50b0002580100020000000001": (600, 1, 1, 0, 0, True),
    "a50b0007080302060000000100000000012c": (1800, 3, 3, 1, 300, False),
    "a50b0002580200050000000201000000003c": (600, 2, 3, 2, 60, True),
    "a50b00000000000000000000000000000000": (0, 0, 0, 0, 0, False),
}
IGNORED_STATUS = ("a50b00025801000200000000", "a50c0002580100020000000001")
