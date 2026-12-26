"""Frozen frames of the Nowsleep remotes, by format and control.

나우슬립 1.0.68, 노바앤슬립 1.0.10, 베드스테이 1.0.4, 모션샵 1.0.5 and 웨일슬립 1.2.34.
"""

RICHMAT_BYTE = {
    "back_up": "24", "back_down": "25", "legs_up": "26", "legs_down": "27",
    "all_motors_up": "29", "all_motors_down": "2a", "stop": "6e",
    "flat": "31", "lounge": "ac", "zero_g": "79",
    "memory_1": "2e", "memory_2": "2f", "save_1": "2b", "save_2": "2c",
}
RICHMAT_FRAME = {
    "back_up": "6e01002493", "back_down": "6e01002594",
    "legs_up": "6e01002695", "legs_down": "6e01002796",
    "all_motors_up": "6e01002998", "all_motors_down": "6e01002a99", "stop": "6e01006edd",
    "flat": "6e010031a0", "lounge": "6e0100ac1b", "zero_g": "6e010079e8",
    "memory_1": "6e01002e9d", "memory_2": "6e01002f9e",
    "save_1": "6e01002b9a", "save_2": "6e01002c9b",
}
CB37_CONFIG = "2a000005810901ffff00002225124b"
CB37_INTERRUPT = "aa0000010200"
WHALE_CB37 = {
    "back_up": "2a000001010401000000", "back_down": "2a000001010402000000",
    "legs_up": "2a000001010404000000", "legs_down": "2a000001010408000000",
    "all_motors_up": "2a000001010405000000", "all_motors_down": "2a00000101040a000000",
    "stop": "2a000001010400000000",
    "flat": "2a000001030109", "lounge": "2a000001030102", "zero_g": "2a000001030101",
    "memory_1": "2a000001030105", "save_1": "aa000001050125",
}
CB37 = {**WHALE_CB37, "memory_2": "2a000001030106"}
WHALE_FFE5 = {
    "back_up": "e6fe16010000000004", "back_down": "e6fe16020000000003",
    "legs_up": "e6fe16040000000001", "legs_down": "e6fe160800000000fd",
    "all_motors_up": "e6fe16050000000000", "all_motors_down": "e6fe160a00000000fb",
    "stop": "e6fe16000000000005",
    "flat": "e6fe160000000800fd", "lounge": "e6fe160020000000e5", "zero_g": "e6fe160010000000f5",
    "memory_1": "e6fe16000001000004",
}
FFE5 = {**WHALE_FFE5, "memory_2": "e6fe16000004000001"}
WHALE_64BIT = {
    "back_up": "08020000000100000000", "back_down": "08020000000200000000",
    "legs_up": "08020000000400000000", "legs_down": "08020000000800000000",
    "all_motors_up": "08020000000500000000", "all_motors_down": "08020000000a00000000",
    "stop": "08020000000000000000",
    "flat": "08020800000000000000", "lounge": "08020000200000000000", "zero_g": "08020000100000000000",
    "memory_1": "08020001000000000000",
}

NORDIC = ("6e400001-b5a3-f393-e0a9-e50e24dcca9e", "6e400002-b5a3-f393-e0a9-e50e24dcca9e")
FFE5_ROLES = ("0000ffe5-0000-1000-8000-00805f9b34fb", "0000ffe9-0000-1000-8000-00805f9b34fb")
RICHMAT_ROLES = (
    NORDIC,
    ("8ebd4f76-da9d-4b5a-a96e-8ebfbeb622e7", "d44bc439-abfd-45a2-b575-925416129600"),
    ("0000fee9-0000-1000-8000-00805f9b34fb", "d44bc439-abfd-45a2-b575-925416129600"),
    ("0000fee9-0000-1000-8000-00805f9b34bb", "d44bc439-abfd-45a2-b575-925416129622"),
    ("0000ffe0-0000-1000-8000-00805f9b34fb", "0000ffe2-0000-1000-8000-00805f9b34fb"),
    ("0000fff0-0000-1000-8000-00805f9b34fb", "0000fff2-0000-1000-8000-00805f9b34fb"),
    ("0000e0ff-3c17-d293-8e48-14fe2e4da212", "00000002-3c17-d293-8e48-14fe2e4da212"),
)
# (service, write) and frames in the order each app tries them, by bed type and setup choice.
ROUTES = {
    ("nowsleep", "richmat"): [
        (roles, RICHMAT_BYTE if roles is NORDIC else RICHMAT_FRAME) for roles in RICHMAT_ROLES
    ],
    ("nowsleep", "okin"): [(NORDIC, CB37), (FFE5_ROLES, FFE5)],
    ("whale_sleep", "smartbed_18"): [(NORDIC, WHALE_CB37), (FFE5_ROLES, WHALE_FFE5)],
    ("whale_sleep", "other"): [(NORDIC, WHALE_64BIT), (FFE5_ROLES, WHALE_FFE5)],
}

SAVE_REPLIES = [
    ("2a0000010500", True), ("2a000001050125", True), ("2a0100010500", False),
    ("2a010001050125", False), ("aa000001050125", True), ("aa010001050125", None),
    ("aa0000010500", None), ("2a000001050126", None), ("2a00000105022500", None),
    ("2a000001030105", None), ("2a00000105", None), ("550000010500", None),
]
