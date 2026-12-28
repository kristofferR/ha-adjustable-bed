"""Frozen frames of Moteck Bed Control 1.0.1 (18), as its report lists them.

``MOTORS`` holds the upper and lower button of each key, per remote. Every other table
holds the frame for Bed 1 and, where only Remote T1 can send it, the one for Bed 2.
"""

from __future__ import annotations

from typing import Final

SETUP: Final = "b0080108000000c1"
STOP: Final = ("b0081000000001c9", "b0081000000002ca")
LIGHT: Final = ("b008c0010200017c", "b008c0010200027d")

MOTORS: Final = {
    "t1": {
        "head": ("b0081001000001ca", "b0081000010001ca"),
        "legs": ("b0081002000001cb", "b0081000020001cb"),
        "head_legs": ("b0081003000001cc", "b0081000030001cc"),
    },
    "t2": {
        "head": ("b0081001000001ca", "b0081000010001ca"),
        "legs": ("b0081002000001cb", "b0081000020001cb"),
        "head_legs": ("b0081003000001cc", "b0081000030001cc"),
    },
    "t3": {
        "head": ("b0081001000001ca", "b0081000010001ca"),
        "legs": ("b0081002000001cb", "b0081000020001cb"),
        "mid_body": ("b0081004000001cd", "b0081000040001cd"),
    },
    "t4": {
        "head": ("b0081001000001ca", "b0081000010001ca"),
        "legs": ("b0081002000001cb", "b0081000020001cb"),
        "bed_height": ("b008100c000001d5", "b00810000c0001d5"),
        "bed_tilt": ("b0081008040001d5", "b0081004080001d5"),
    },
    "t5": {
        "head": ("b0081001000001ca", "b0081000010001ca"),
        "legs": ("b0081002000001cb", "b0081000020001cb"),
        "mid_body": ("b0081004000001cd", "b0081000040001cd"),
        "bed_tilt": ("b0081008000001d1", "b0081000080001d1"),
    },
}
# The same keys of Remote T1 with Bed 2 selected.
MOTORS_BED_2: Final = {
    "head": ("b0081001000002cb", "b0081000010002cb"),
    "legs": ("b0081002000002cc", "b0081000020002cc"),
    "head_legs": ("b0081003000002cd", "b0081000030002cd"),
}
RECALL: Final = {
    "flat": ("b0083000010101eb", "b0083000010102ec"),
    "zero_g": ("b0083001010101ec", "b0083001010102ed"),
    "sleep": ("b0083002010101ed", "b0083002010102ee"),
    "tv": ("b0083003010101ee", "b0083003010102ef"),
    "memory_1": ("b0083004010101ef", "b0083004010102f0"),
    "memory_2": ("b0083005010101f0", "b0083005010102f1"),
}
SAVE: Final = {
    "zero_g": ("b0083001020101ed", "b0083001020102ee"),
    "sleep": ("b0083002020101ee", "b0083002020102ef"),
    "tv": ("b0083003020101ef", "b0083003020102f0"),
    "memory_1": ("b0083004020101f0", "b0083004020102f1"),
    "memory_2": ("b0083005020101f1", "b0083005020102f2"),
}
RESET: Final = {
    "zero_g": ("b0083001000101eb", "b0083001000102ec"),
    "sleep": ("b0083002000101ec", "b0083002000102ed"),
    "tv": ("b0083003000101ed", "b0083003000102ee"),
    "memory_1": ("b0083004000101ee", "b0083004000102ef"),
    "memory_2": ("b0083005000101ef", "b0083005000102f0"),
}
# Remote T1 steps both zones, the others one.
STEPS_T1: Final = {
    "all_up": ("b00840fefe0001f5", "b00840fefe0002f6"),
    "all_down": ("b00840fdfd0001f3", "b00840fdfd0002f4"),
}
STEPS: Final = {
    "head_up": "b00840feff0001f6",
    "head_down": "b00840fdff0001f5",
    "foot_up": "b00840fffe0001f6",
    "foot_down": "b00840fffd0001f5",
}
MASSAGE_OFF: Final = ("b0084000000001f9", "b0084000000002fa")
TIME: Final = {
    10: ("b0084301000001fd", "b0084301000002fe"),
    20: ("b0084302000001fe", "b0084302000002ff"),
    30: ("b0084303000001ff", "b008430300000200"),
}
WAVE: Final = {
    "1": ("b0084201000001fc", "b0084201000002fd"),
    "2": ("b0084202000001fd", "b0084202000002fe"),
    "3": ("b0084203000001fe", "b0084203000002ff"),
}

# Position, massage, level, minutes, light and the frame, which names no side.
ROUTINES: Final = (
    (None, "none", 1, 10, "off", "b00850ffffff0005"),
    ("flat", "none", 1, 10, "off", "b0085000ffff0006"),
    ("zero_g", "none", 1, 10, "off", "b0085001ffff0007"),
    ("sleep", "none", 1, 10, "off", "b0085002ffff0008"),
    ("tv", "none", 1, 10, "off", "b0085003ffff0009"),
    ("memory_1", "none", 1, 10, "off", "b0085004ffff000a"),
    ("memory_2", "none", 1, 10, "off", "b0085005ffff000b"),
    (None, "none", 1, 10, "off", "b00850ffffff0005"),
    (None, "none", 1, 10, "on", "b00850ffffff0106"),
    (None, "none", 1, 10, "toggle", "b00850ffffff0207"),
    (None, "off", 1, 10, "off", "b00850ff00f000f7"),
    (None, "head", 1, 10, "off", "b00850ff011f0027"),
    (None, "head", 1, 20, "off", "b00850ff012f0037"),
    (None, "head", 1, 30, "off", "b00850ff013f0047"),
    (None, "head", 2, 10, "off", "b00850ff021f0028"),
    (None, "head", 2, 20, "off", "b00850ff022f0038"),
    (None, "head", 2, 30, "off", "b00850ff023f0048"),
    (None, "head", 3, 10, "off", "b00850ff031f0029"),
    (None, "head", 3, 20, "off", "b00850ff032f0039"),
    (None, "head", 3, 30, "off", "b00850ff033f0049"),
    (None, "legs", 1, 10, "off", "b00850ff101f0036"),
    (None, "legs", 1, 20, "off", "b00850ff102f0046"),
    (None, "legs", 1, 30, "off", "b00850ff103f0056"),
    (None, "legs", 2, 10, "off", "b00850ff201f0046"),
    (None, "legs", 2, 20, "off", "b00850ff202f0056"),
    (None, "legs", 2, 30, "off", "b00850ff203f0066"),
    (None, "legs", 3, 10, "off", "b00850ff301f0056"),
    (None, "legs", 3, 20, "off", "b00850ff302f0066"),
    (None, "legs", 3, 30, "off", "b00850ff303f0076"),
    (None, "head_and_legs", 1, 10, "off", "b00850ff111f0037"),
    (None, "head_and_legs", 1, 20, "off", "b00850ff112f0047"),
    (None, "head_and_legs", 1, 30, "off", "b00850ff113f0057"),
    (None, "head_and_legs", 2, 10, "off", "b00850ff221f0048"),
    (None, "head_and_legs", 2, 20, "off", "b00850ff222f0058"),
    (None, "head_and_legs", 2, 30, "off", "b00850ff223f0068"),
    (None, "head_and_legs", 3, 10, "off", "b00850ff331f0059"),
    (None, "head_and_legs", 3, 20, "off", "b00850ff332f0069"),
    (None, "head_and_legs", 3, 30, "off", "b00850ff333f0079"),
    (None, "wave", 1, 10, "off", "b00850ffff110017"),
    (None, "wave", 1, 20, "off", "b00850ffff210027"),
    (None, "wave", 1, 30, "off", "b00850ffff310037"),
    (None, "wave", 2, 10, "off", "b00850ffff120018"),
    (None, "wave", 2, 20, "off", "b00850ffff220028"),
    (None, "wave", 2, 30, "off", "b00850ffff320038"),
    (None, "wave", 3, 10, "off", "b00850ffff130019"),
    (None, "wave", 3, 20, "off", "b00850ffff230029"),
    (None, "wave", 3, 30, "off", "b00850ffff330039"),
)

# A notification, then in sync and the running massage: head and legs of Bed 1, then of Bed 2.
REPORTS: Final = (
    ("b0080f0000", (True, (False, False), (False, False))),
    ("b0080f0105", (False, (True, False), (True, False))),
    ("b0080f010a0000d2", (False, (False, True), (False, True))),
    ("b0080f01", None),
    ("b008100105", None),
)
