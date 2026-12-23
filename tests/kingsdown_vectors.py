"""Kingsdown SleepSmart 1.0.27 frames, copied from the frozen app report."""

# side, operation or (middle, head and feet), frame
PUMP = (
    ("left", 0x83, "55 04 83 00 00 00 00 03 DF AA"),
    ("right", 0x83, "55 04 83 00 00 00 00 02 DE AA"),
    ("left", 0x69, "55 04 69 00 00 00 00 03 C5 AA"),
    ("right", 0x69, "55 04 69 00 00 00 00 02 C4 AA"),
    ("left", 0x04, "55 04 04 00 00 00 00 03 60 AA"),
    ("right", 0x04, "55 04 04 00 00 00 00 02 5F AA"),
    ("left", (20, 30), "55 04 03 14 1E 00 00 03 91 AA"),
    ("right", (20, 30), "55 04 03 14 1E 00 00 02 90 AA"),
    ("left", (50, 50), "55 04 03 32 32 00 00 03 C3 AA"),
    ("left", (37, 37), "55 04 03 25 25 00 00 03 A9 AA"),
    ("left", (24, 24), "55 04 03 18 18 00 00 03 8F AA"),
    ("left", (10, 10), "55 04 03 0A 0A 00 00 03 73 AA"),
    ("right", (5, 5), "55 04 03 05 05 00 00 02 68 AA"),
    ("right", (50, 50), "55 04 03 32 32 00 00 02 C2 AA"),
)
REVERIE = {
    "head_up": "55 01 54",
    "feet_up": "55 02 57",
    "head_down": "55 03 56",
    "feet_down": "55 04 51",
    "head_stop": "55 FF AA",
    "feet_stop": "55 FF AA",
    "flat": "55 05 50",
    "zero_g": "55 15 40",
    "anti_snore": "55 16 43",
    "memory_1": "55 11 44",
    "memory_2": "55 12 47",
    "memory_3": "55 13 46",
    "memory_4": "55 14 41",
    "save_1": "55 21 74",
    "save_2": "55 22 77",
    "save_3": "55 23 76",
    "save_4": "55 24 71",
    "full_1": "55 41 14",
    "full_2": "55 42 17",
    "full_3": "55 43 16",
    "full_4": "55 44 11",
    "massage_off": "55 35 60",
}
HEAD_MASSAGE = (
    "55 53 00 06", "55 53 01 07", "55 53 02 04", "55 53 03 05", "55 53 04 02", "55 53 05 03",
    "55 53 06 00", "55 53 07 01", "55 53 08 0E", "55 53 09 0F", "55 53 0A 0C",
)
FOOT_MASSAGE = (
    "55 54 00 01", "55 54 01 00", "55 54 02 03", "55 54 03 02", "55 54 04 05", "55 54 05 04",
    "55 54 06 07", "55 54 07 06", "55 54 08 09", "55 54 09 08", "55 54 0A 0B",
)
# Body Motion and Lifted, until the app restarts.
FRAMED_ZEDBED = {
    key: REVERIE[key]
    for key in ("head_up", "head_down", "head_stop", "feet_up", "feet_down", "feet_stop", "flat")
} | {"light_toggle": "55 5B 0E"}
EPITOME = {
    "head_up": "24",
    "head_down": "25",
    "feet_up": "26",
    "feet_down": "27",
    "headrest_up": "3F",
    "headrest_down": "40",
    "head_stop": "6E",
    "feet_stop": "6E",
    "headrest_stop": "6E",
    "flat": "31",
    "zero_g": "45",
    "anti_snore": "46",
    "save_anti_snore": "69",
    "tv": "59",
    "save_tv": "65",
    "memory_1": "2E",
    "save_1": "2B",
    "memory_2": "58",
    "save_2": "64",
    "light_toggle": "3C",
    "massage_head": "4C",
    "massage_foot": "4E",
    "massage_timer": "5F",
    "massage_mode": "48",
}
BASES = {
    "reverie": REVERIE,
    "epitome": EPITOME,
    "body_motion": FRAMED_ZEDBED,
    "lifted": FRAMED_ZEDBED,
}
WRITE = {
    "pump": "0000ffe9-0000-1000-8000-00805f9b34fb",
    "reverie": "6af87926-dc79-412e-a3e0-5f85c2d55de2",
    "epitome": "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "body_motion": "6af87926-dc79-412e-a3e0-5f85c2d55de2",
    "lifted": "6af87926-dc79-412e-a3e0-5f85c2d55de2",
}
# frame, right (middle, ends), left (middle, ends)
PRESSURES = (
    ("55 04 83 14 1E 19 23 01 48 AA", (20, 30), (25, 35)),
    ("55 04 83 00 1E 19 23 03 36 AA", None, (25, 35)),
)
REACHED_LEFT = "55 04 85 00 00 00 00 03 E1 AA"
BUSY_RIGHT = "55 04 88 00 00 00 00 02 E3 AA"
