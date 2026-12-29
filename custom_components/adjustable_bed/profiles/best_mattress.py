"""The Best Mattress Power Base 2.0.1 picker and its verified receiver menus."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from ..codec.richmat import TRANSPORTS
from ..execution import STREAM_HOLD

type Axis = Literal[
    "back",
    "legs",
    "head_feet",
    "pillow",
    "lumbar",
    "lumbar_pillow",
    "motor_3",
    "all_motors",
    "tilt",
    "motor_4",
    "pillow_2",
]
_AXES: Final[dict[str, Axis]] = {
    "head": "back",
    "foot": "legs",
    "headAndFoot": "head_feet",
    "pillow": "pillow",
    "lumbar": "lumbar",
    "hiAndLoMotor": "lumbar_pillow",
    "lumbar2": "motor_3",
    "allMotor": "all_motors",
    "tilt1": "tilt",
    "tilt2": "motor_4",
    "pillow2": "pillow_2",
}

TRANSPORT_BY_UUID: Final = {
    transport.service_uuid: transport
    for transport in (TRANSPORTS[key] for key in ("n1", "w1", "w2", "w3", "w4", "w5"))
}
EXECUTION: Final = STREAM_HOLD
WRITE_MS: Final = 100
MOTOR_KEYS: Final[dict[Axis, tuple[int, int]]] = {
    "back": (0x24, 0x25),
    "legs": (0x26, 0x27),
    "head_feet": (0x29, 0x2A),
    "pillow": (0x3F, 0x40),
    "lumbar": (0x3F, 0x40),
}
POSITION_AXES: Final[tuple[Axis, ...]] = ("back", "legs", "pillow", "lumbar")
PRESETS: Final = {
    "zero_g": (0x45, 0x66),
    "anti_snore": (0x46, 0x69),
    "tv": (0x58, 0x64),
    "lounge": (0x59, 0x65),
    "memory_1": (0x2E, 0x2B),
    "memory_2": (0x2F, 0x2C),
}
TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}

# Controls on the app's explicit after-sales page.
AFTER_SALES: Final = {
    "control_box_lock": (0x84, False),
    "flat": (0x31, False),
    "head_up": (0x24, True),
    "head_down": (0x25, True),
    "foot_up": (0x26, True),
    "foot_down": (0x27, True),
    "stop_massage": (0x5E, False),
}

# The queue paces actual writes separately from the app's 50 ms producer.
PROBES: Final = (
    ("deviceFunctionItemCheckClock", 0),
    ("deviceFunctionItemCheckLight", 0),
    ("deviceFunctionItemCheckAroma", 0),
    ("deviceFunctionItemCheckMattress", 0),
    ("", 1),  # Lumbar mattress uses the ordinary key builder.
    ("deviceFunctionItemCheckSnore", 0),
    ("deviceFunctionItemCheckSpeech", 0),
    ("deviceFunctionItemCheckDetection", 0),
    ("deviceFunctionItemQueryVersion", 0),
)
VERSION_ONE_PROBES: Final = (
    ("deviceFunctionVersionOneBedCurrentMode", 0),
    *((f"deviceFunctionVersionOneMotor{axis}CurrentAngle", axis) for axis in range(1, 5)),
    ("deviceFunctionVersionOneCurrentMassageMode", 0),
    ("deviceFunctionVersionOneCurrentBedLightStatus", 0),
)
EXIT_LIMIT: Final = "deviceFunctionItemExitLimit"


@dataclass(frozen=True, slots=True)
class Item:
    """One menu item's resolved key, with a save only when the bed effect is identified."""

    name: str
    key: int
    save: int | None
    sustained: bool


type Motors = dict[Axis, tuple[int | None, int | None]]


@dataclass(frozen=True, slots=True)
class Menu:
    normal_axes: Motors
    version_one_axes: Motors
    presets: tuple[Item, ...]
    version_one_presets: tuple[Item, ...]
    massage: tuple[Item, ...]
    version_one_massage: tuple[Item, ...]
    motor_utilities: tuple[Item, ...]
    alarms: tuple[Item, ...]
    version_one_alarms: tuple[Item, ...]
    snore: tuple[Item, ...]
    capabilities: frozenset[str]
    sides: tuple[int, ...]


PICKER: Final = {
    "BFRM": "BM2000 (BFRM)",
    "UTRM": "BM3000 (UTRM)",
    "VSRM": "BM4000 (VSRM)",
    "V0RM": "BM5000 (V0RM)",
    "MQRN": "BM400 (MQRN)",
    "MTRN": "BM500 (MTRN)",
}

ANGLE_LIMITS: Final[dict[str, dict[Axis, int]]] = {
    "CERM": {"back": 58, "legs": 42},
    "ELRM": {"back": 59, "legs": 34},
    "KWRM": {"back": 64, "legs": 43},
    "LPRM": {"back": 64, "legs": 43},
    "AMRN": {"back": 70, "legs": 45, "pillow": 25},
    "7IRM": {"back": 70, "legs": 45, "pillow": 25},
}
GEAR_MODELS: Final = frozenset({"AMRN", "7IRM", "KWRM", "LPRM"})

PRESET_ITEMS: Final = {
    "ZeroGravity": "zero_g",
    "AntiSnoring": "anti_snore",
    "TVPosition": "tv",
    "LoungePosition": "lounge",
    **{f"MemoryPosition{n}": f"memory_{n}" for n in range(1, 6)},
}
ALARM_ITEMS: Final = {
    **PRESET_ITEMS,
    "MotorReset": "flat",
    "AlarmMode1": "wake_mode_1",
    "AlarmMode2": "wake_mode_2",
    "BedLightOn": "light",
    "MassageModeAllOn": "massage",
    "MassageHeadInstensityStrengthen": "head_massage",
    "MassageFootInstensityStrengthen": "foot_massage",
    "BreastfeedingPosition": "breastfeeding",
    "ZeroGravity2": "zero_g_2",
    "ReadingPosition": "reading",
    "YogaPosition": "yoga",
    "RelaxPosition": "leisure",
    "AlarmWake": "wake_up",
    "WakeUp": "wake_up",
    "WakeUpPosition": "wake_up",
    "SleepPosition": "sleep",
    "CoaxingSleepMode": "sleep_aid",
    "DeepSleepPosition": "deep_sleep",
    "HelpGetUpPosition": "get_up",
}


def _load_catalog() -> dict[str, Menu]:
    data = json.loads(Path(__file__).with_name("best_mattress_catalog.json").read_text())
    items = tuple(Item(*values) for values in data["items"])
    menus = []
    for raw_menu in data["menus"]:
        (
            normal,
            version_one,
            presets,
            alternate_presets,
            massage,
            alternate_massage,
            motor,
            alarms,
            alternate_alarms,
            snore,
            capabilities,
            sides,
        ) = raw_menu
        axes = [
            {
                _AXES[axis]: (
                    items[up].key if up is not None else None,
                    items[down].key if down is not None else None,
                )
                for axis, (up, down) in routes.items()
            }
            for routes in (normal, version_one)
        ]
        menus.append(
            Menu(
                axes[0],
                axes[1],
                tuple(items[ref] for ref in presets),
                tuple(items[ref] for ref in alternate_presets),
                tuple(items[ref] for ref in massage),
                tuple(items[ref] for ref in alternate_massage),
                tuple(items[ref] for ref in motor),
                tuple(items[ref] for ref in alarms),
                tuple(items[ref] for ref in alternate_alarms),
                tuple(items[ref] for ref in snore),
                frozenset(capabilities),
                tuple(sides),
            )
        )
    return {code: menus[index] for code, index in data["products"].items()}


MODELS: Final = _load_catalog()
VARIANTS: Final = {
    **PICKER,
    "VORM": "BM5000 saved receiver (VORM)",
    **{
        code: f"Saved model {code.replace('_split_head', ' (split head)')}"
        for code in sorted(MODELS.keys() - PICKER.keys() - {"VORM"})
    },
}

# A case-sensitive substring qualifies the app's scan, but cannot choose a model.
SCAN_KEYWORDS: Final = (
    "QRRM",
    "COOL",
    "MPE_",
    "209A05",
    "208A14",
    "200U",
    "FC200",
    "200I",
    "400I",
    "800I",
    "L&P-",
    "L&P ",
    "Luffabenz",
    *PICKER,
)
