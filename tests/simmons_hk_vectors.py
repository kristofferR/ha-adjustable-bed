"""Frozen frames, status parses and hold of SIMMONS HK 1.1.1 (11), ``com.keeson.ximengsi_hk``."""

KEYS = {
    "head_up": "04020000000100",
    "head_down": "04020000000200",
    "foot_up": "04020000000400",
    "foot_down": "04020000000800",
    "release": "04020000000000",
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
    "2026-12-23T14:05:09": "e780017e0b170e0509db",
    "2027-01-01T00:00:00": "e780017f000100000017",
}
# Hour, minute, weekdays from Monday (none is once) and effect of each slot.
ALARMS = (
    ((), "ed80030000000000000000000000008f"),
    (((7, 30, (), "zero_g"),), "ed8003071e7f8000000000000000006b"),
    (((6, 45, (0, 1, 2, 3, 4), "head_up"),), "ed8003062dbe9000000000000000000e"),
    (
        ((7, 30, (), "zero_g"), None, (6, 45, (0, 1, 2, 3, 4), "head_up")),
        "ed8003071e7f8000000000062dbe90ea",
    ),
)
# Massage seconds, mode, leg level, program, elapsed seconds and light.
STATUS = {
    "a50b0000000000000000000000": (0, 0, 0, 0, 0, False),
    "a50b0004af0200030000000001": (1199, 2, 2, 0, 0, True),
    "a50b000257010506000000010000000001e0": (599, 1, 3, 1, 480, False),
    "a50b00070803000100000002000000" + "0000b4": (1800, 3, 1, 2, 180, False),
}
IGNORED_STATUS = ("a50c" + "00" * 11, "a50b" + "00" * 10)
# Head up held for 700 ms: milliseconds from the first frame, which the app sends
# 100 ms after the finger goes down.
HOLD_700 = [(0, "head_up"), (200, "head_up"), (400, "head_up"), (600, "release")]
