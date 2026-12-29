"""Frozen W.Silver Products 1.1.23 control and clock examples."""

# Mode-zero frames from the shared key writer and its model-specific listeners.
CONTROLS = {
    "vhrn": {
        "combined_up": "6e01002998",
        "combined_down": "6e01002a99",
        "tv": "6e010058c7",
        "tv_save": "6e010064d3",
        "factory_reset": "6e010062d1",
    },
    "durn": {
        "swing": "6e0100d847",
        "swing_sleep": "6e010076e5",
        "position_1": "6e010045b4",
        "position_2": "6e010058c7",
        "position_3": "6e010059c8",
    },
    "dlrn": {"swing": "6e0100d847", "swing_mode": "6e0100d645"},
    "djrn": {"timing_levelling": "6e0100fe6d"},
    "dkrn": {"timing_levelling": "6e0100fe6d"},
    "elrn": {"head_up": "6e01003dac", "save_head_up": "6e0100f867"},
    "anrn": {"lumbar_intensity": "6e0100e04f"},
    "czrn": {"lumbar_intensity": "6e0100e04f"},
    "d2rn": {"lumbar_intensity": "6e0100e04f"},
    "efrn": {"lumbar_intensity": "6e0100e04f"},
    "f2rn": {
        "motor_5_up": "6e01005bca",
        "motor_5_down": "6e010072e1",
        "motor_6_up": "6e01005ccb",
        "motor_6_down": "6e010074e3",
    },
    "d1rn": {"usb": "6e0100c433"},
    "e2rn": {"usb": "6e0100c433"},
    "enrn": {"usb": "6e0100c433"},
    "d9rn": {
        "anti_snore": "6e010046b5",
        "save_anti_snore": "6e010069d8",
        "memory_1": "6e01002e9d",
        "save_memory_1": "6e01002b9a",
    },
    "darn": {
        "foot_massage": "6e01004ebd",
        "mode": "6e010048b7",
        "all_off": "6e01005ecd",
        "timer_10": "6e01005fce",
        "timer_20": "6e010063d2",
        "timer_30": "6e010061d0",
        "tv": "6e010058c7",
        "save_tv": "6e010064d3",
        "lounge": "6e010059c8",
        "save_lounge": "6e010065d4",
        "memory_1": "6e01002e9d",
        "save_memory_1": "6e01002b9a",
        "memory_2": "6e01002f9e",
        "save_memory_2": "6e01002c9b",
    },
}

INIT_V2 = (
    "6e9a000008",
    "6e9a100018",
    "6e9a300139",
    "6e9aa000a8",
    "6e08010178",
    "6e2008010300009a",
    "6e2008010500009c",
    "6e20080b020000a3",
    "6e20080201000099",
)
CALL_CLOCK = ("6e13162dc4", "6e140cff8d")  # 22:45:12 local, binary values.
END = "6e01006edd"

# The short layouts share the version-2 motor page. Only 4I has the two
# extended massage sliders.
SHORT_LAYOUTS = {
    model: {
        "angle": "6e200a01030101001ebc",
        "sync": "6e20090b02010002a7",
        **({"foot_intensity": "6e20090201010207a4"} if model == "4i" else {}),
    }
    for model in ("2i", "3i", "4i")
}
