"""Frozen frames of SS-Sleep 1.0.0 (com.sushi.smartbed), by model and app button."""

STOP = "24230000000000410d"
PRELUDE = "24230220000022410d"

_BASE = {
    "head_up": "24230002000002410d",
    "all_motors_up": "2423000a00000a410d",
    "feet_up": "24230008000008410d",
    "head_down": "24230001000001410d",
    "all_motors_down": "24230005000005410d",
    "feet_down": "24230004000004410d",
}
_FLAT = {"flat": "24230055000055410d"}
_POSITIONS = {
    "anti_snore": "24230200000002410d",
    "tv": "24230201000003410d",
    "zero_g": "24230202000000410d",
}
_MASSAGE = {
    "massage_back": "24230226000024410d",
    "massage_legs": "24230227000025410d",
    "massage_off": "2423021900001b410d",
}
_LIGHT = {"light_on": "24230222000020410d", "light_off": "24230221000023410d"}
_PRESET_1 = "24230203000001410d"
_LOCK = {"lock": STOP}

# Every button of every model: 74 in all. The app draws both presets on
# SS200-200M and SS200-202 although they send the same frame.
MODELS = {
    "SS200-200": {**_BASE, **_FLAT, **_LOCK},
    "SS200-200A": {
        **_BASE, **_FLAT, **_POSITIONS, **_LIGHT,
        "preset_1": _PRESET_1, "preset_2": "24230204000006410d",
    },
    "SS200-200M": {
        **_BASE, **_FLAT, **_MASSAGE, **_LIGHT, "preset_1": _PRESET_1, "preset_2": _PRESET_1,
    },
    "SS200-201M": {**_BASE, **_FLAT, **_POSITIONS, **_MASSAGE},
    "SS200-202": {
        **_BASE, **_FLAT, **_POSITIONS, **_MASSAGE, **_LIGHT,
        "preset_1": _PRESET_1, "preset_2": _PRESET_1,
    },
    "SS300-001": {
        "back_up": "24230002000002410d",
        "feet_up": "24230020000020410d",
        "right_back_up": "24230008000008410d",
        "back_down": "24230001000001410d",
        "feet_down": "24230010000010410d",
        "right_back_down": "24230004000004410d",
        **_FLAT, **_LOCK,
    },
}
