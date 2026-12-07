"""LP Control 2.9.0 (``com.leggett.android.universal``) on its Richmat receiver.

LP Control drives three receivers. Gen2 and Okin have their own bed types; this
module holds the third, the Richmat receiver it finds by the ``FEE9`` service,
as a profile over ``codec/richmat.py``. Every command is the classic
``6E 01 00 code sum8`` key on the WiLinke ``d44bc439`` characteristic, the
transport of the L&P MlRM remote.

During setup the app asks which motors the base has, then whether it has
massage and an under-bed light; its four listed products are bundled layouts
of the same motors. Motors repeat every 200 ms while held, and releasing stops
the refresh without a release frame. A memory is saved by repeating its save
key 30 times at that interval.
"""

from __future__ import annotations

from datetime import datetime
from types import MappingProxyType
from typing import Final

from ..codec import richmat as codec
from ..execution import STREAM_HOLD
from .richmat import Button, Recall, RichmatProfile

VARIANT: Final = "lp_control"
LABEL: Final = "LP Control app"
REFRESH_MS: Final = 200
SAVE_REPEATS: Final = 30

# The app's motor choices (``ArticulationViewModel``). Its products are bundled
# layouts: Prodigy PT and Symmetry SP have a pillow, head and foot, S-Cape HF a
# head and foot, and Bas-X HC and MFRM 51 a head.
MOTORS: Final = MappingProxyType(
    {
        "head": ("head",),
        "head_feet": ("head", "feet"),
        "pillow_head_feet": ("pillow", "head", "feet"),
        "head_lumbar_feet": ("head", "lumbar", "feet"),
        "pillow_head_lumbar_feet": ("pillow", "head", "lumbar", "feet"),
        "head1_head2_feet": ("head", "head_2", "feet"),
    }
)
MOTOR_CHOICES: Final = MappingProxyType(
    {
        "head": "Head (Bas-X HC, MFRM 51)",
        "head_feet": "Head and foot (S-Cape HF)",
        "pillow_head_feet": "Pillow, head and foot (Prodigy PT, Symmetry SP)",
        "head_lumbar_feet": "Head, lumbar and foot",
        "pillow_head_lumbar_feet": "Pillow, head, lumbar and foot",
        "head1_head2_feet": "Two heads and a foot",
    }
)
DEFAULT_MOTORS: Final = "pillow_head_feet"

# Each motor's raise and lower key, the low byte of ``0x6E0100xx``. Pillow and
# lumbar are the receiver's motors 1 and 2; the second head is its split head.
_MOTOR_KEYS: Final[dict[str, tuple[Button, Button, int, int]]] = {
    "head": ("head_up", "head_down", 0x24, 0x25),
    "feet": ("feet_up", "feet_down", 0x26, 0x27),
    "pillow": ("pillow_up", "pillow_down", 0x3F, 0x40),
    "lumbar": ("lumbar_up", "lumbar_down", 0x41, 0x42),
}
SECOND_HEAD_UP: Final = 0xD0
SECOND_HEAD_DOWN: Final = 0xD1
# The saved-positions page and the flat button.
_POSITIONS: Final[dict[Button, int]] = {"flat": 0x31, "zero_g": 0x45, "anti_snore": 0x46}
MASSAGE_STOP: Final = 0x47
# The massage page: head and foot intensity, Wave and the off button.
_MASSAGE: Final[dict[Button, int]] = {
    "massage_head_up": 0x4C,
    "massage_head_down": 0x4D,
    "massage_foot_up": 0x4E,
    "massage_foot_down": 0x4F,
    "massage_wave": 0x39,
    "massage_off": MASSAGE_STOP,
}
LIGHT_TOGGLE: Final = 0x3C
MEMORY: Final = ((0x2E, 0x2B), (0x2F, 0x2C))


def motors(choice: str | None) -> tuple[str, ...]:
    """The motors of one choice; an unknown one keeps the app's default."""
    return MOTORS.get(choice or DEFAULT_MOTORS, MOTORS[DEFAULT_MOTORS])


def profile(
    choice: str | None, *, massage: bool, light: bool, enhanced: bool = False
) -> RichmatProfile:
    """The Richmat profile for the motors and pages the user chose.

    An enhanced receiver streams a held position, as the app's home widget does.
    """
    codes: dict[Button, int] = dict(_POSITIONS)
    for motor in motors(choice):
        if keys := _MOTOR_KEYS.get(motor):
            up, down, up_code, down_code = keys
            codes[up], codes[down] = up_code, down_code
    if massage:
        codes |= _MASSAGE
    if light:
        codes["light_toggle"] = LIGHT_TOGGLE
    return RichmatProfile(
        key=VARIANT,
        execution=STREAM_HOLD,
        transports=("w1",),
        codes=MappingProxyType(codes),
        memory=MEMORY,
        stop=None,
        motor_repeat_ms=REFRESH_MS,
        # The app schedules each write without waiting for its acknowledgement.
        pace_from_write_start=True,
        recall=Recall(repeats=ENHANCED_RECALL_REPEATS, repeat_ms=REFRESH_MS) if enhanced else Recall(),
    )


# --- The enhanced receiver -------------------------------------------------
#
# A receiver whose Device Information service has a model number (``2A24``)
# also takes ``6E 20 len function attribute opcode data sum8`` records. Its
# model, ``MYBED-`` and five hex digits, is a bit mask of what the box has.
DEVICE_INFO_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
MODEL_NUMBER: Final = "00002a24-0000-1000-8000-00805f9b34fb"
HEAD_MASSAGE: Final = 0x2000
FOOT_MASSAGE: Final = 0x1000
SONIC_HEAD_MASSAGE: Final = 0x0800
SONIC_FOOT_MASSAGE: Final = 0x0400
UNDER_BED_LIGHT: Final = 0x0100
RGB_LIGHT: Final = 0x0080
SLEEP_METRIC_A: Final = 0x0040
SLEEP_METRIC_B: Final = 0x0020
FRAME7: Final = 0x0001
# An app setup tile is held: the home widget streams it for 3 s at 200 ms.
ENHANCED_RECALL_REPEATS: Final = 15
# The three sleep positions a Frame7 base offers instead of the saved ones.
SLEEP_POSITIONS: Final = ((0x45, 0x00), (0x2E, 0x00), (0x46, 0x00))
ALARM_SLOTS: Final = 7
# Alarm wake actions and the key the box runs.
ALARM_ACTIONS: Final = MappingProxyType(
    {
        "zero_g": 0x45,
        "flat": 0x31,
        "anti_snore": 0x46,
        "tv": 0x58,
        "memory_1": 0x2E,
        "memory_2": 0x2F,
        "memory_3": 0x30,
        "memory_4": 0xB2,
        "massage": 0x5D,
        "light": 0x3C,
    }
)
MASSAGE_MODES: Final = MappingProxyType(
    {"continuous": 0x01, "wave": 0x04, "wave_medium": 0x05, "wave_fast": 0x06}
)
SONIC_LEVELS: Final = MappingProxyType({"off": 0, "low": 1, "medium": 2, "high": 3})
SONIC_FREQUENCIES: Final = MappingProxyType({"28_hz": 0x1C, "40_hz": 0x28})
MASSAGE_ZONES: Final = MappingProxyType({"head": 0x01, "foot": 0x02})
_WRITE: Final = 0x01


def capabilities(model: str | None) -> int:
    """The capability mask of a model number such as ``MYBED-2B9A1``.

    The app reads the five characters after ``MYBED-`` as hex; an ``X`` or
    anything else unreadable means no capabilities.
    """
    digits = (model or "").removeprefix("MYBED-")[:5]
    if "x" in digits.lower():
        return 0
    try:
        return int(digits, 16) if digits else 0
    except ValueError:
        return 0


def _record(function: int, attribute: int, *data: int) -> bytes:
    return codec.record_20_len(function, attribute, _WRITE, data)


def massage_level(zone: str, level: int) -> bytes:
    return _record(0x02, 0x01, MASSAGE_ZONES[zone], level)


def massage_mode(mode: str) -> bytes:
    return _record(0x02, 0x02, 0x00, MASSAGE_MODES[mode])


def sonic_frequency(frequency: str) -> bytes:
    return _record(0x02, 0x04, 0x00, SONIC_FREQUENCIES[frequency])


def sonic_level(level: str) -> bytes:
    return _record(0x02, 0x05, 0x00, SONIC_LEVELS[level])


def massage_switch(on: bool) -> bytes:
    return _record(0x02, 0x06, 0x00, int(on))


# The massage page's Audio tab drives the bed's speaker (function 09).
def speaker_pairing(on: bool) -> bytes:
    """Put the bed's Bluetooth speaker into pairing, or take it out."""
    return _record(0x09, 0x03, 0x00, int(on))


def audio_play(play: bool) -> bytes:
    return _record(0x09, 0x01, 0x00, int(play))


def audio_volume(up: bool) -> bytes:
    return _record(0x09, 0x02, 0x01, int(up))


def audio_track(forward: bool) -> bytes:
    return _record(0x09, 0x05, 0x00, int(forward))


def light_color(red: int, green: int, blue: int) -> bytes:
    return _record(0x04, 0x01, 0x00, red, green, blue)


def motion_light(on: bool) -> bytes:
    return _record(0x04, 0x03, 0x00, int(on))


def bed_detection(on: bool) -> bytes:
    return _record(0x06, 0x02, 0x00, int(on))


def press_and_hold(on: bool) -> bytes:
    return _record(0x0B, 0x01, 0x00, int(on))


def special_memory(on: bool) -> bytes:
    return _record(0x0B, 0x04, 0x00, int(on))


def alarm(slot: int, hour: int, minute: int, action: str, weekdays: tuple[int, ...], *, enabled: bool) -> bytes:
    """One alarm slot: its time, wake key and repeat byte.

    The repeat byte's bit 0 turns the alarm on; Monday is bit 7 down to Sunday
    at bit 1, so a request's day ``i`` (Monday 0) is bit ``7 - i``.
    """
    repeats = int(enabled)
    for day in weekdays:
        repeats |= 1 << (7 - day)
    return _record(0x05, 0x01, slot, 0x00, hour, minute, ALARM_ACTIONS[action], repeats)


def delete_alarm(slot: int) -> bytes:
    return _record(0x05, 0x02, slot)


def set_time(now: datetime) -> bytes:
    """The box's clock: ``08 03`` with the year from 1970 and the local time."""
    return codec.calendar(now, build=codec.record_20_len)
