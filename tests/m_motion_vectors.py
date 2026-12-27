"""Frozen frames of M-Motion Bed 1.0.1 (1), rebuilt from the app's own frame builders."""

STOP, SET, FLAT, LIGHT = 0x0000, 0x8000, 0x1026, 0x1030
# opcode, counter and the complete frame: C01-C32, then S01-S04.
KEYS = [
    (0x1001, 0, "a55a010104100100e9"), (0x1002, 0, "a55a010104100200e8"),
    (0x1003, 0, "a55a010104100300e7"), (0x1004, 0, "a55a010104100400e6"),
    (0x1005, 0, "a55a010104100500e5"), (0x1006, 0, "a55a010104100600e4"),
    (0x1007, 0, "a55a010104100700e3"), (0x1008, 0, "a55a010104100800e2"),
    (0x100B, 0, "a55a010104100b00df"), (0x100C, 0, "a55a010104100c00de"),
    (0x1011, 0, "a55a010104101100d9"), (0x1012, 0, "a55a010104101200d8"),
    (0x1013, 0, "a55a010104101300d7"), (0x1018, 0, "a55a010104101800d2"),
    (0x1019, 0, "a55a010104101900d1"), (0x101C, 0, "a55a010104101c00ce"),
    (0x1020, 0, "a55a010104102000ca"), (0x1021, 0, "a55a010104102100c9"),
    (0x1022, 0, "a55a010104102200c8"), (0x1023, 0, "a55a010104102300c7"),
    (0x1024, 0, "a55a010104102400c6"), (0x1025, 0, "a55a010104102500c5"),
    (0x1026, 0, "a55a010104102600c4"), (0x1030, 0, "a55a010104103000ba"),
    (0x8000, 0, "a55a0101048000007a"), (0x9020, 0, "a55a0101049020004a"),
    (0x9021, 0, "a55a01010490210049"), (0x9022, 0, "a55a01010490220048"),
    (0x9023, 0, "a55a01010490230047"), (0x9024, 0, "a55a01010490240046"),
    (0x9025, 0, "a55a01010490250045"), (0x0000, 0, "a55a010104000000fa"),
    (0x1001, 1, "a55a010104100101e8"), (0x1001, 255, "a55a0101041001ffea"),
    (0x1001, 256, "a55a010104100100e9"), (0x0000, 1, "a55a010104000001f9"),
]
ALARM_QUERY = "a55a0101046000009a"  # A01
SUNDAY_CLOCK = "a55a01010b60027e0c001b15050901c8"  # A02, 2026-12-27 21:05:09, counter 1.
SATURDAY_CLOCK = "a55a01010b60027e0c061a15050901c3"  # A03, 2026-12-26 21:05:09, counter 1.
# hour, minute, days, action: A04, A05, A06 and A08.
ALARMS = [
    ((7, 30, 0xBE, 0x11), "a55a0101086001071ebe1100a1"),  # Monday to Friday, ZG, head massage.
    ((7, 30, 0x02, 0x35), "a55a0101086001071e02350039"),  # Once, set on Sunday: M1, both massages.
    ((22, 0, 0x01, 0x00), "a55a010108600116000100007e"),  # Once, nothing chosen.
    ((0, 0, 0, 0), "a55a0101086001000000000095"),  # Off.
]
# A07: the app's one-time alarm for 07:30 set on Saturday 21:05. It names no day.
SATURDAY_DEFECT = "a55a0101086001071e800000f0"

_BACK = {"back_up": 0x1001, "back_down": 0x1002}
_FEET = {"feet_up": 0x1003, "feet_down": 0x1004}
_HEAD = {"head_tilt_up": 0x1005, "head_tilt_down": 0x1006}
MOTORS = {
    "1": _BACK,
    "2": {**_BACK, **_FEET, "back_feet_up": 0x100B, "back_feet_down": 0x100C},
    "3": {**_HEAD, **_BACK, **_FEET},
    "4": {**_HEAD, **_BACK, "waist_up": 0x1007, "waist_down": 0x1008, **_FEET},
}
# Every page has the same six stored positions: recall, save and alarm number.
POSITIONS = {
    "memory_1": (0x1024, 0x9024, 5), "memory_2": (0x1025, 0x9025, 6),
    "memory_3": (0x1021, 0x9021, 2), "zero_g": (0x1020, 0x9020, 1),
    "tv": (0x1022, 0x9022, 3), "anti_snore": (0x1023, 0x9023, 4),
}
MASSAGE = {
    "massage_head_up": 0x1013, "massage_head_down": 0x1019,
    "massage_foot_up": 0x1012, "massage_foot_down": 0x1018,
    "massage_mode": 0x101C, "massage_off": 0x1011,
}
