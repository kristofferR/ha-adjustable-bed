"""Frozen frames of INNOVA Sleep System 1.0.3 (3), printed by the app's own frame builder."""

STOP = 0x0000
# opcode, counter and the complete frame: TV01-TV28.
KEYS = [
    (0x0000, 0, "a55a010104000000fa"), (0x1001, 1, "a55a010104100101e8"),
    (0x1002, 2, "a55a010104100202e6"), (0x1003, 3, "a55a010104100303e4"),
    (0x1004, 4, "a55a010104100404e2"), (0x1005, 5, "a55a010104100505e0"),
    (0x1006, 6, "a55a010104100606de"), (0x1007, 7, "a55a010104100707dc"),
    (0x1008, 8, "a55a010104100808da"), (0x1011, 9, "a55a010104101109d0"),
    (0x1012, 10, "a55a01010410120ace"), (0x1013, 11, "a55a01010410130bcc"),
    (0x1018, 12, "a55a01010410180cc6"), (0x1019, 13, "a55a01010410190dc4"),
    (0x101C, 14, "a55a010104101c0ec0"), (0x1020, 15, "a55a01010410200fbb"),
    (0x1022, 16, "a55a010104102210b8"), (0x1024, 17, "a55a010104102411b5"),
    (0x1025, 18, "a55a010104102512b3"), (0x1026, 19, "a55a010104102613b1"),
    (0x1030, 20, "a55a010104103014a6"), (0x8000, 21, "a55a01010480001565"),
    (0x9020, 22, "a55a01010490201634"), (0x9022, 23, "a55a01010490221731"),
    (0x9024, 24, "a55a0101049024182e"), (0x9025, 25, "a55a0101049025192c"),
    (0x0000, 26, "a55a01010400001ae0"), (0x1019, 299, "a55a01010410192ba6"),
]
ALARM_QUERY = "a55a0101046000009a"
ALARM_OFF = "a55a0101086001000000000095"
# hour, minute, repeat, action: TV42-TV44.
ALARMS = [
    ((7, 30, 0xBE, 0x31), "a55a0101086001071ebe310081"),
    ((8, 0, 0x08, 0x05), "a55a0101086001080008050080"),
    ((23, 59, 0xC0, 0x26), "a55a0101086001173bc026005d"),
]
CLOCK = "a55a01010b60027e0c0317001c1f00b2"  # Wednesday 2026-12-23 00:28:31.

# The keys each bed type's screens show, by Home Assistant control.
_BACK = {"back_up": 0x1001, "back_down": 0x1002}
_FEET = {"feet_up": 0x1003, "feet_down": 0x1004}
_TILT = {"head_tilt_up": 0x1005, "head_tilt_down": 0x1006}
_LUMBAR = {"lumbar_up": 0x1007, "lumbar_down": 0x1008}
MOTORS = {
    "M5W": {**_BACK, **_FEET},
    "M7W": {**_TILT, **_BACK, **_LUMBAR, **_FEET},
    "M7V": {**_BACK, **_LUMBAR, **_FEET},
    "M9W": {**_BACK, **_LUMBAR, **_FEET},
    "M9P": {**_TILT, **_BACK, **_FEET},
    "M9I": {"bed_tilt_up": 0x1007, "bed_tilt_down": 0x1008, **_BACK, **_FEET},
    "M9LR": {
        "back_left_up": 0x1001, "back_left_down": 0x1002,
        "back_right_up": 0x1007, "back_right_down": 0x1008, **_FEET,
    },
    "M9RB": {**_BACK, **_FEET},
}
# "+", "-", "30 min" and "60 min". The app never says what they do.
M9RB_PANEL = {0x1005, 0x1007, 0x1006, 0x1008}
FLAT, LIGHT, SETTINGS = 0x1026, 0x1030, 0x8000
RECALL = {1: 0x1020, 2: 0x1024, 3: 0x1025, 4: 0x1022}
SAVE = {1: 0x9020, 2: 0x9024, 3: 0x9025, 4: 0x9022}


def memories(bed: str) -> range:
    return range(1, 5 if bed == "M5W" else 4)


def massage(bed: str) -> dict[str, int]:
    first, second = ("left", "right") if bed == "M9LR" else ("head", "foot")
    return {
        f"massage_{first}_up": 0x1013, f"massage_{first}_down": 0x1019,
        f"massage_{second}_up": 0x1012, f"massage_{second}_down": 0x1018,
        "massage_wave": 0x101C, "massage_off": 0x1011,
    }
