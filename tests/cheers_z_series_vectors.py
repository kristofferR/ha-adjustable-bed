"""Frozen frames of 芝华仕智能床Z系 1.0.2 (3): TV1-TV30, by model and control."""

STOP = "24230000000000410d"
PRELUDE = "24238101000080410d"
FLAT = "24235555000000410d"
LIGHT = "242380fa00007a410d"
SHARED = {
    "back_up": "24230002000002410d",
    "back_down": "24230001000001410d",
    "legs_up": "24230008000008410d",
    "legs_down": "24230004000004410d",
    "all_motors_up": "242300aa0000aa410d",
    "all_motors_down": "24230055000055410d",
}
HEAD = {"head_up": "24230020000020410d", "head_down": "24230010000010410d"}
MOTORS = {
    "Z007": {
        "head_up": "24230002000002410d",
        "head_down": "24230001000001410d",
        "feet_up": "24230008000008410d",
        "feet_down": "24230004000004410d",
        "all_motors_up": "2423000a00000a410d",
        "all_motors_down": "24230005000005410d",
    },
    "Z008-A": SHARED,
    "Z008-B": SHARED,
    "Z009-A": {**HEAD, **SHARED},
    "Z009-B": {**HEAD, **SHARED},
}
PRESETS = {
    "preset_zero_g": "2423800d00008d410d",
    "preset_tv": "2423800c00008c410d",
    "preset_anti_snore": "2423800b00008b410d",
}
MASSAGE = {
    "massage_head": "242380fe00007e410d",
    "massage_foot": "242380ff00007f410d",
    "massage_off": "24238100000081410d",
}
RECALL = {1: "24238009000089410d", 2: "2423800a00008a410d"}
SAVE = {1: "2423811a00009b410d", 2: "2423811b00009a410d"}
