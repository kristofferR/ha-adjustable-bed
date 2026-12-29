"""LP Control (``com.leggett.android.universal``) on its Richmat receiver.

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

from dataclasses import dataclass
from datetime import datetime
from struct import pack, unpack
from types import MappingProxyType
from typing import Final, Literal

from ..codec import richmat as codec
from ..execution import STREAM_HOLD
from .richmat import Button, RichmatProfile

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
LEGACY_MASSAGE_TOGGLES: Final = {"head": 0x32, "foot": 0x33}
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
MEMORY: Final = ((0x2E, 0x2B), (0x2F, 0x2C), (0x30, 0x2D))


def motors(choice: str | None) -> tuple[str, ...]:
    """The motors of one choice; an unknown one keeps the app's default."""
    return MOTORS.get(choice or DEFAULT_MOTORS, MOTORS[DEFAULT_MOTORS])


def profile(choice: str | None, *, massage: bool, light: bool, enhanced: bool = False) -> RichmatProfile:
    """The Richmat keys, using the setup answers on a model-less receiver."""
    codes: dict[Button, int] = dict(_POSITIONS)
    for motor in _MOTOR_KEYS if enhanced else motors(choice):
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
    )


# --- The enhanced receiver -------------------------------------------------
#
# A receiver whose Device Information service has a model number (``2A24``)
# also takes ``6E 20 len function attribute opcode data sum8`` records. Its
# model, ``MYBED-`` and five hex digits, is a bit mask of what the box has.
DEVICE_INFO_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
MODEL_NUMBER: Final = "00002a24-0000-1000-8000-00805f9b34fb"
MOTOR_CAPABILITIES: Final = {
    "head": 0x80000 | 0x08000,
    "feet": 0x40000,
    "pillow": 0x10000,
    "lumbar": 0x20000,
    "head_2": 0x04000,
}
HEAD_MASSAGE: Final = 0x2000
FOOT_MASSAGE: Final = 0x1000
SONIC_HEAD_MASSAGE: Final = 0x0800
SONIC_FOOT_MASSAGE: Final = 0x0400
UNDER_BED_LIGHT: Final = 0x0100
RGB_LIGHT: Final = 0x0080
SLEEP_METRIC_A: Final = 0x0040
SLEEP_METRIC_B: Final = 0x0020
# The model's Frame7 bit; the app goes by the box's reported Frame7 state
# (0B 03), and this decides the Sleep positions only until a first report.
FRAME7: Final = 0x0001
SPEAKER: Final = 0x00200
PRESET_REFRESH_MS: Final = 300
PRESET_TAP_MS: Final = 5000
ALL_MASSAGE_GAP_S: Final = 1.250
# The three sleep positions a base reporting Frame7 offers instead of the saved ones.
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
SLEEP_ALARM_ACTIONS: Final = {"sleep_1": 0x45, "sleep_2": 0x2E, "sleep_3": 0x46}
MASSAGE_MODES: Final = MappingProxyType(
    {"continuous": 0x01, "wave": 0x04, "wave_medium": 0x05, "wave_fast": 0x06}
)
SONIC_LEVELS: Final = MappingProxyType({"off": 0, "low": 1, "medium": 2, "high": 3})
SONIC_FREQUENCIES: Final = MappingProxyType({"28_hz": 0x1C, "40_hz": 0x28})
MASSAGE_ZONES: Final = MappingProxyType({"head": 0x01, "foot": 0x02})
_WRITE: Final = 0x01


def capabilities(model: str | None) -> int | None:
    """The capability mask of a model number such as ``MYBED-2B9A1``.

    A complete zero mask is distinct from a missing or unreadable model.
    """
    if model is None or not model.startswith("MYBED-"):
        return None
    digits = model[6:11]
    if len(digits) != 5 or any(digit not in "0123456789abcdefABCDEF" for digit in digits):
        return None
    return int(digits, 16)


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


def premultiplied_rgb(rgb: tuple[int, int, int], alpha: int) -> tuple[int, int, int]:
    """Use the receiver app's float32 alpha multiplication and truncation."""
    factor = unpack("f", pack("f", alpha / 255))[0]
    red, green, blue = (int(unpack("f", pack("f", value * factor))[0]) for value in rgb)
    return red, green, blue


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
    actions = ALARM_ACTIONS | SLEEP_ALARM_ACTIONS
    return _record(0x05, 0x01, slot, 0x00, hour, minute, actions[action], repeats)


def delete_alarm(slot: int) -> bytes:
    return _record(0x05, 0x02, slot)


def set_time(now: datetime) -> bytes:
    """The box's clock: ``08 03`` with the year from 1970 and the local time."""
    return codec.calendar(now, build=codec.record_20_len)


# --- The enhanced receiver's state ------------------------------------------
#
# Once connected, the app subscribes to the receiver's RX characteristic and
# sends its state reads 200 ms apart, the first after a 200 ms wait. The box
# answers each with reply records and reports changes on its own; one
# notification can carry several records.
RX: Final = codec.TRANSPORTS["w1"].notify_uuid
READ_INTERVAL_MS: Final = 200
_READ: Final = 0x00


def _read(function: int, attribute: int, *data: int) -> bytes:
    return codec.record_20_len(function, attribute, _READ, data)


# The app's refresh, in its order: massage (read again for the sonic
# frequency), audio, light, alarms, sleep metrics, press and hold, memory mode
# and Frame7.
FRAME7_READ: Final = _read(0x0B, 0x03, 0x00)
STATE_READS: Final = (
    _read(0x02, 0x00, 0x00),
    _read(0x02, 0x00, 0x00),
    _read(0x09, 0x00, 0x00),
    _read(0x04, 0x00, 0x00),
    _read(0x05, 0x01, 0x00),
    _read(0x06, 0x00, 0x00),
    _read(0x0B, 0x01, 0x00),
    _read(0x0B, 0x00, 0x00),
    FRAME7_READ,
)
ALARM_READ: Final = STATE_READS[4]

type Setting = Literal[
    "audio_playing", "speaker_pairing", "motion_light", "bed_detection", "anti_snore",
    "press_and_hold", "special_memory", "frame7",
]


@dataclass(frozen=True, slots=True)
class MassageLevel:
    zone: str
    level: int


@dataclass(frozen=True, slots=True)
class MassageMode:
    mode: str


@dataclass(frozen=True, slots=True)
class SonicLevel:
    level: str


@dataclass(frozen=True, slots=True)
class SonicFrequency:
    """None is a frequency the app shows as unknown."""

    frequency: str | None


@dataclass(frozen=True, slots=True)
class SettingState:
    setting: Setting
    on: bool


@dataclass(frozen=True, slots=True)
class LightColor:
    rgb: tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class AlarmSlot:
    """One stored alarm; ``action`` is None for a key outside ``ALARM_ACTIONS``."""

    slot: int
    hour: int
    minute: int
    action: str | None
    weekdays: tuple[int, ...]
    enabled: bool


@dataclass(frozen=True, slots=True)
class AlarmDeleted:
    slot: int


type Report = (
    MassageLevel | MassageMode | SonicLevel | SonicFrequency | SettingState | LightColor
    | AlarmSlot | AlarmDeleted
)

_MASSAGE_ZONE_BY_CODE: Final = {code: zone for zone, code in MASSAGE_ZONES.items()}
_MASSAGE_MODE_BY_CODE: Final = {code: mode for mode, code in MASSAGE_MODES.items()}
_SONIC_LEVEL_BY_CODE: Final = {code: level for level, code in SONIC_LEVELS.items()}
_SONIC_FREQUENCY_BY_CODE: Final = {code: freq for freq, code in SONIC_FREQUENCIES.items()}
_ALARM_ACTION_BY_CODE: Final = {code: action for action, code in ALARM_ACTIONS.items()}
_FRAME7_ALARM_BY_CODE: Final = _ALARM_ACTION_BY_CODE | {
    code: action for action, code in SLEEP_ALARM_ACTIONS.items()
}
# Settings whose record carries 1 for on; any other value reads as off.
_SWITCHES: Final[dict[tuple[int, int], Setting]] = {
    (0x04, 0x03): "motion_light",
    (0x06, 0x01): "anti_snore",
    (0x06, 0x02): "bed_detection",
    (0x0B, 0x01): "press_and_hold",
}
# Settings the app takes only from a 0 or a 1.
_STRICT_SWITCHES: Final[dict[tuple[int, int], Setting]] = {
    (0x09, 0x01): "audio_playing",
    (0x09, 0x03): "speaker_pairing",
    (0x0B, 0x03): "frame7",
    (0x0B, 0x04): "special_memory",
}
# Press and hold is also read from its read and report opcodes, never a write.
_PRESS_AND_HOLD_OPCODES: Final = frozenset({0x00, 0x02, 0x03})


def records(data: bytes) -> list[bytes]:
    """Split one notification into ``6E 20 len`` records, as the app's decoders do.

    The length byte counts the whole record; the first malformed one, or a
    remainder of five bytes or fewer, ends the notification. The app checks no
    checksum.
    """
    found: list[bytes] = []
    while len(data) > 5 and data[:2] == b"\x6e\x20" and 0 < data[2] <= len(data):
        found.append(data[: data[2]])
        data = data[data[2] :]
    return found


def _massage_level(zone_code: int, level: int) -> MassageLevel | None:
    zone = _MASSAGE_ZONE_BY_CODE.get(zone_code)
    # The app shows any level beyond high as off.
    return None if zone is None else MassageLevel(zone, level if level <= 3 else 0)


def _decode(record: bytes, *, frame7: bool) -> list[Report]:
    """What one record reports. The app matches its function and attribute only."""
    size = len(record)
    if size < 8:
        return []
    key = (record[3], record[4])
    value = record[7] if size > 8 else None
    if key == (0x02, 0x01) and value is not None:
        pairs = ((record[6], value), *(((record[8], record[9]),) if size > 10 else ()))
        return [level for pair in pairs if (level := _massage_level(*pair)) is not None]
    if key == (0x02, 0x02) and size > 8 and (mode := _MASSAGE_MODE_BY_CODE.get(record[7])):
        return [MassageMode(mode)]
    if key == (0x02, 0x04) and value is not None:
        return [SonicFrequency(_SONIC_FREQUENCY_BY_CODE.get(value))]
    if key == (0x02, 0x05) and value is not None:
        return [SonicLevel(_SONIC_LEVEL_BY_CODE.get(value, "off"))]
    if key == (0x04, 0x01) and size > 10:
        return [LightColor((record[7], record[8], record[9]))]
    if key == (0x05, 0x01) and size > 12:
        repeats = record[11]
        actions = _FRAME7_ALARM_BY_CODE if frame7 else _ALARM_ACTION_BY_CODE
        return [
            AlarmSlot(
                slot=record[6],
                hour=record[8],
                minute=record[9],
                action=actions.get(record[10]),
                weekdays=tuple(day for day in range(7) if repeats & 1 << (7 - day)),
                enabled=bool(repeats & 1),
            )
        ]
    if key == (0x05, 0x02) and size > 6:
        return [AlarmDeleted(record[6])]
    if key == (0x0B, 0x01) and (size < 9 or record[5] not in _PRESS_AND_HOLD_OPCODES):
        return []
    if (setting := _SWITCHES.get(key)) and value is not None:
        return [SettingState(setting, value == 1)]
    if (setting := _STRICT_SWITCHES.get(key)) and value in (0, 1):
        # Memory mode needs a byte after its value, as the app's decoder does.
        if setting != "special_memory" or size > 8:
            return [SettingState(setting, value == 1)]
    return []


_REPORT_ORDER: Final = {
    key: index
    for index, key in enumerate((
        (0x02, 0x01), (0x02, 0x02), (0x02, 0x04), (0x02, 0x05),
        (0x09, 0x03), (0x09, 0x01), (0x04, 0x01), (0x04, 0x03),
        (0x05, 0x01), (0x05, 0x02), (0x06, 0x01), (0x06, 0x02),
        (0x0B, 0x01), (0x0B, 0x04), (0x0B, 0x03),
    ))
}


def decode(data: bytes, *, frame7: bool = False) -> list[Report]:
    """Decode groups in receiver-state order, using Frame7 from callback entry."""
    ordered = sorted(
        (record for record in records(data) if len(record) >= 8),
        key=lambda record: _REPORT_ORDER.get((record[3], record[4]), len(_REPORT_ORDER)),
    )
    return [report for record in ordered for report in _decode(record, frame7=frame7)]
