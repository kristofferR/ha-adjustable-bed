"""The single-receiver Stareep R3, S3 and MI 70 app routes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from ..codec import ff_frame, stareep_mi

if TYPE_CHECKING:
    from datetime import datetime

CHOICES: Final = {
    "fi10": "Stareep R3 (FI10)",
    "fi11": "Stareep R3 Pro (FI11)",
    "fi12": "Stareep R3 Plus (FI12)",
    "fi21": "Stareep R3 Ultra (FI21)",
    "fi22": "Stareep R3 XT (FI22)",
    "mi01": "Stareep S3 Air (MI01)",
    "mi10": "Stareep S3 (MI10)",
    "mi20": "Stareep S3 Pro (MI20)",
    "mi21": "Stareep S3 Pro+ (MI21)",
    "mi30": "Stareep S3 Ultra (MI30)",
    "mi70": "Stareep MI 70 (temperature control)",
}
THERMAL_MODEL: Final = "mi70"
# "Stareep R3 Pro (FI11)": the app's product name before the model.
_PRODUCT_NAMES: Final = {
    label.partition(" (")[0].lower(): model for model, label in CHOICES.items()
}
# An S3's 12-character serial number: DE or DF, the model, the region and the bed's width.
# The app also takes one with separators, but that is how Home Assistant names a device
# without a name: by its address.
_SERIAL: Final = re.compile(r"D[EF](E[01679])[08][01345][A-Z0-9]{6}")
_SERIAL_MODELS: Final = {"E0": "mi01", "E1": "mi10", "E6": "mi20", "E7": "mi21", "E9": "mi30"}
# How the names below start. The app writes China or India before a model.
BRAND_PREFIX: Final = "Stareep "
CHINESE_PREFIXES: Final = ("希瑞R3", "希瑞S3", "希瑞 MI")
CODE_PREFIXES: Final = (
    "CNFI", "CNMI", "INFI1", "INFI2", "INMI",
    *(f"{maker}{code}" for maker in ("DE", "DF") for code in _SERIAL_MODELS),
)


def model_from_name(name: str | None) -> str | None:
    """The model a bed's Bluetooth name gives, or None for a name the app does not list.

    The app also takes any two letters before a model, and any other name that starts with DE
    or DF for an S3 Pro. That would claim unrelated devices, such as one called WIFI10.
    """

    def coded(text: str) -> str | None:
        if match := _SERIAL.fullmatch(text.upper()):
            return _SERIAL_MODELS[match[1]]
        return text[2:].lower() if re.fullmatch("(CN|IN)[FM]I[0-9]{2}", text, re.IGNORECASE) else None

    name = (name or "").strip()
    model = _PRODUCT_NAMES.get(re.sub("^希瑞 ?", "stareep ", name.lower())) or coded(name)
    match name.split(" "):
        case [brand, word, _] if model is None and brand.lower() in ("stareep", "希瑞"):
            model = coded(word) or next((code for code in CHOICES if code in word.lower()), None)
    return model if model in CHOICES else None


MI_MOTOR_MODELS: Final = frozenset(
    model for model in CHOICES if model.startswith("mi") and model != THERMAL_MODEL
)
# These also have mattress controls, and work without a motor base.
S3_MODELS: Final = MI_MOTOR_MODELS - {"mi21"}
MI_NIGHT_MODEL: Final = "mi30"
# The app starts at 0% and accepts integer percentages. Use its lowest positive
# step on first power-on.
MI_NIGHT_MIN_ON_LEVEL: Final = 1
FI_EXTRA_MOTORS: Final = frozenset({"fi21", "fi22"})
FI_RATE_MINIMUM_VERSION: Final = {
    model: (1, 6, 14) if model in FI_EXTRA_MOTORS else (4, 0, 12)
    for model in CHOICES if model.startswith("fi")
}
FI_SENSOR_MASSAGE_MODELS: Final = frozenset({"fi11", "fi12", "fi21", "fi22"})
FI_SNORE_MODELS: Final = FI_SENSOR_MASSAGE_MODELS
FI_SNORE_SENSITIVITY_MODELS: Final = FI_SNORE_MODELS - {"fi11"}

TAP_MS: Final = 300
NOTIFY_SETTLE_MS: Final = 200
FI_RELEASE_MS: Final = 200
FI_LIGHT_INTERVAL_MS: Final = 100
FI_SETTING_REFRESH_MS: Final = 200
FI_SENSOR_DIM_MS: Final = 760
FI_SENSOR_OFF_MS: Final = 340
FI_SENSOR_REFRESH_MS: Final = 500
FI_MASSAGE_REFRESH_MS: Final = 1000
FI_SLEEP_MASSAGE_REFRESH_MS: Final = 500
FI_MASSAGE_INTERVAL_MS: Final = 200
FI_MASSAGE_POLL_SECONDS: Final = 3.0
MI_BASE_POLL_SECONDS: Final = 3.0
MI_THERMAL_POLL_SECONDS: Final = 4.0
MI_VALID_REPORT_TIMEOUT: Final = 15.0
FI_STRETCH_INTERVAL_MS: Final = 35_000
FI_STRETCH_PART_MS: Final = 200
FI_SCENE_STEP_MS: Final = 200
FI_BLIND_BOX_STEP_MS: Final = 100
FI_BLIND_BOX_ANGLES: Final = tuple(
    (back, legs) for back in range(5, 61, 5) for legs in range(5, 46, 5)
)
STRETCH_SETTLE_MS: Final = 3_000
MI_STRETCH_INTERVAL_MS: Final = 40_000
STRETCH_CYCLES: Final = 5

# Every kind-05 command here is a literal from CmdFi, reproduced by the
# shared codec. Other kind-05 commands need their own catalog evidence.
FI_MOVEMENT: Final = {
    "back_up": ff_frame.control(0x03),
    "back_down": ff_frame.control(0x04),
    "legs_up": ff_frame.control(0x06),
    "legs_down": ff_frame.control(0x07),
    "head_up": ff_frame.control(0x01),
    "head_down": ff_frame.control(0x02),
    "waist_up": ff_frame.control(0x0D),
    "waist_down": ff_frame.control(0x0E),
}
FI_STOP: Final = ff_frame.control(0x00)
FI_FLAT: Final = ff_frame.control(0x08)
FI_ZERO_G: Final = ff_frame.control(0x09, arg=0x0A)
FI_TV: Final = ff_frame.control(0x05, arg=0x0A)
FI_ANTI_SNORE: Final = ff_frame.control(0x0F, arg=0x0A)
FI_QUICK_SCENES: Final = {
    "cradle_sleep": ("Cradle sleep", ff_frame.control(0x6A)),
    "assist_standing": ("Assist standing", ff_frame.control(0x28)),
    "reading": ("Reading", ff_frame.control(0x48)),
    "waist_care": ("Waist care", ff_frame.control(0x4E)),
}
# 1.0.6 and 1.1.0 ship the same MI module, so both offer these presets.
MI_TV: Final = stareep_mi.recall(stareep_mi.Preset.TV)
MI_SCENES: Final = {
    "reading": ("Reading", stareep_mi.recall(stareep_mi.Preset.READING)),
    "flexible_wake_up": ("Flexible wake-up", stareep_mi.recall(stareep_mi.Preset.FLEXIBLE_WAKE_UP)),
    "relax_after_standing": (
        "Relax after standing", stareep_mi.comfort_mode(stareep_mi.ComfortMode.RELAX_AFTER_STANDING)
    ),
    "edema_relief": ("Edema relief", stareep_mi.comfort_mode(stareep_mi.ComfortMode.EDEMA_RELIEF)),
}
FI_LIGHT_LEVELS: Final = tuple(ff_frame.control(0x23, arg=level) for level in range(11))
FI_LIGHT_ON: Final = ff_frame.control(0x19)
FI_LIGHT_OFF: Final = ff_frame.control(0x4B)
FI_LIGHT_QUERY: Final = ff_frame.control(0x23, group=5, arg=0xFF)
FI_LIGHT_TIMERS: Final = {
    "10 min": FI_LIGHT_ON,
    "8 hours": ff_frame.control(0x1A),
    "10 hours": ff_frame.control(0x1B),
}
MI_LIGHT_TIMERS: Final = {
    "15 min": 15,
    "30 min": 30,
    "1 hour": 60,
    "2 hours": 120,
    "3 hours": 180,
    "4 hours": 240,
    "8 hours": 480,
}
FI_SENSOR_LIGHT: Final = {on: ff_frame.summed(1, 0x39, bytes((0, on))) for on in (False, True)}
FI_SENSOR_LIGHT_QUERY: Final = ff_frame.summed(1, 0x3A, b"\x0f\x00")
FI_MASSAGE_QUERY: Final = ff_frame.summed(1, 0x1C, b"\x04" + bytes(9))
FI_SLEEP_MASSAGE_QUERY: Final = ff_frame.summed(1, 0x1A, b"\x0a" + bytes(9))
FI_SLEEP_MASSAGE_WRITES: Final = {
    on: ff_frame.summed(1, 0x1A, bytes((0x6F, 0, on)) + bytes(7)) for on in (False, True)
}
FI_SLEEP_MASSAGE_REPORTS: Final = {
    ff_frame.summed(1, 0x1A, bytes((0x0A, 0, on)) + bytes(7)): on for on in (False, True)
}
FI_VERSION_QUERY: Final = ff_frame.summed(1, 0xF1, b"\x00")
FI_RATE_QUERY: Final = ff_frame.summed(1, 0x1D, b"\x0a" + bytes(9))
FI_RATE_WRITES: Final = {
    name: ff_frame.summed(1, 0x1D, bytes((0x6F, 0, value)) + bytes(7))
    for value, name in enumerate(("fast", "moderate", "slow"))
}
FI_RATE_READ_SECONDS: Final = 3.0
FI_ALARM_SAVE_MS: Final = 200
FI_ALARM_MODES: Final = {"none": 3, "zero_g": 1}
FI_MASSAGE_TIMERS: Final = {
    minutes: ff_frame.control(code) for minutes, code in ((10, 0x16), (20, 0x17), (30, 0x18))
}
FI_MASSAGE_FORCE: Final = {
    "head": tuple(ff_frame.control(0x4F + level) for level in range(4)),
    "foot": tuple(ff_frame.control(0x53 + level) for level in range(4)),
}
FI_MASSAGE_FREQUENCY: Final = tuple(ff_frame.control(0x57 + level) for level in range(4))
FI_CHILD_LOCK: Final = {
    True: ff_frame.control(0x0C, group=5, arg=0x0C),
    False: ff_frame.control(0x0C, group=5, arg=0x0A),
}
FI_CHILD_LOCK_QUERY: Final = ff_frame.control(0x0C, group=5, arg=0x0F)

SNORE_MODES: Final = {"immediate": 0, "after_sleep": 1, "off": 2}
SNORE_SENSITIVITY: Final = {"low": 0x11, "medium": 0x12, "high": 0x13}
FI_SNORE_QUERY: Final = ff_frame.summed(1, 0x2C, b"\xff\x00\x00\x00\x00\x00\x00")


def fi_snore_settings(mode: str, sensitivity: str | None) -> bytes:
    code = 0x10 if sensitivity is None else SNORE_SENSITIVITY[sensitivity]
    payload = bytes((0, SNORE_MODES[mode], 0, code, 0, 0, 0))
    return ff_frame.summed(1, 0x2C, payload)


def fi_light_level(data: bytes) -> int | None:
    if len(data) >= 9 and data[:7] == bytes.fromhex("FFFFFFFF050001") and data[8] == 0x23:
        return data[7] if data[7] <= 10 else None
    return None


def fi_light_timer(data: bytes) -> str | None:
    if len(data) >= 9 and data[:8] == bytes.fromhex("FFFFFFFF05000600"):
        return next(
            (option for option, frame in FI_LIGHT_TIMERS.items() if frame[8] == data[8]), None
        )
    return None


def fi_sensor_light(data: bytes) -> bool | None:
    if (
        len(data) == 12
        and data[:8] == FI_SENSOR_LIGHT_QUERY[:8]
        and data[9] in (0, 1)
        and ff_frame.with_sum(data[:-2]) == data
    ):
        return data[9] == 1
    return None


def fi_massage_state(data: bytes) -> tuple[int, int, int, int] | None:
    if len(data) != 20 or data[:9] != FI_MASSAGE_QUERY[:9] or ff_frame.with_sum(data[:-2]) != data:
        return None
    back, legs, frequency, timer = data[9:13]
    if back <= 3 and legs <= 3 and frequency <= 3 and timer <= 2:
        return back, legs, frequency + 1, (10, 20, 30)[timer]
    return None


def fi_angle(part: int, target: int) -> bytes:
    """Encode a scene target at the app's standard speed."""
    return ff_frame.summed(1, 0x16, bytes((0x55, part, target)) + bytes(7))


# Each entry pairs a frame with the delay after it, including the final wait.
type FISceneSteps = tuple[tuple[bytes, int], ...]


@dataclass(frozen=True, slots=True)
class FIScene:
    label: str
    angles: tuple[tuple[int, int], ...]
    before: tuple[bytes, ...] = ()
    angle_delay_ms: int = FI_SCENE_STEP_MS

    def steps(self, variant: str) -> FISceneSteps:
        initial = tuple(
            (frame, FI_SCENE_STEP_MS * (2 if index == len(self.before) - 1 else 1))
            for index, frame in enumerate(self.before)
        )
        return initial + tuple(
            (fi_angle(part, angle), self.angle_delay_ms)
            for part, angle in self.angles
            if variant not in ("fi10", "fi11") or part in (2, 3)
        )


def _scene(label: str, back: int, legs: int, waist: int, head: int, *, massage: bool = False) -> FIScene:
    return FIScene(
        label,
        ((2, back), (3, legs), (4, waist), (1, head)),
        (ff_frame.control(0x55), ff_frame.control(0x16)) if massage else (),
    )


# Named as on the app's screen, except "Postpartum rest", which it calls BUBBLE-LE.
FI_SCENES: Final = {
    "remove_class_smell": _scene("Anti-fatigue", 8, 40, 0, 0),
    "relieve_pressure": _scene("Stress relief", 8, 40, 0, 0),
    "post_standing_relax": _scene("Leg care", 8, 20, 0, 0, massage=True),
    "search_beat_spread": _scene("Gaming", 60, 20, 4, 5),
    "watch_short_videos": _scene("Video", 45, 20, 4, 3),
    "leg_lift_relax": _scene("Leg raise", 8, 40, 0, 0),
    "postpartum_recovery": _scene("Postpartum rest", 10, 45, 0, 0),
    "breastfeeding": _scene("Babysitting", 60, 20, 0, 0),
    "prevent_spitting_up": _scene("Anti-spit-up", 8, 5, 0, 0),
    "little_swallow_fly": _scene("Yoga", 40, 40, 0, 0),
    "apply_face_mask": _scene("Face mask", 8, 40, 0, 0),
    "sleep_beauty_sleep": _scene("Beauty sleep", 8, 0, 0, 0),
    "clear_shopping_cart": _scene("Shopping", 45, 15, 4, 5),
    "flexible_help_stand": FIScene(
        "Lifting aid", ((2, 30), (2, 40), (2, 50)),
        (fi_angle(3, 0), fi_angle(4, 0), fi_angle(1, 0)), 60_000,
    ),
    "edema_relief": _scene("Edema relief", 0, 20, 0, 0, massage=True),
    "zero_pressure_sleep": _scene("Zero pressure", 10, 25, 0, 0),
    "focus_study": _scene("Study", 50, 15, 4, 5),
    "post_exercise_relax": _scene("Post-workout", 0, 25, 0, 0),
    "i_am_lucky_king": _scene("Lucky", 52, 20, 4, 5),
    "entertainment_moment": _scene("Chill", 60, 20, 4, 6),
}


def fi_stretch_steps(variant: str) -> tuple[tuple[bytes, ...], ...]:
    """Build the quick action's five raise/flat pairs and supported axes."""
    raise_pair = (fi_angle(2, 40), fi_angle(3, 35))
    flat_pair = (fi_angle(2, 0), fi_angle(3, 0))
    extra_flat = (fi_angle(4, 0), fi_angle(1, 0)) if variant in FI_EXTRA_MOTORS else ()
    first = ((fi_angle(4, 4), fi_angle(1, 0)) if extra_flat else ()) + raise_pair
    return (
        (first, flat_pair)
        + (raise_pair, flat_pair) * (STRETCH_CYCLES - 2)
        + (raise_pair, extra_flat + flat_pair)
    )


def fi_stretch_scene(variant: str) -> FISceneSteps:
    groups = fi_stretch_steps(variant)
    steps: list[tuple[bytes, int]] = []
    for index, group in enumerate(groups):
        steps.extend((frame, FI_STRETCH_PART_MS) for frame in group[:-1])
        pause = FI_STRETCH_INTERVAL_MS if index < len(groups) - 1 else STRETCH_SETTLE_MS
        steps.append((group[-1], pause))
    return tuple(steps)


def fi_firmware_version(data: bytes) -> tuple[int, int, int] | None:
    body = data.removeprefix(ff_frame.HEADER)
    if len(body) >= 12 and body.startswith(b"\x01\x01"):
        return body[9], body[10], body[11]
    return None


def fi_rate_state(data: bytes) -> tuple[str, bool] | None:
    body = data.removeprefix(ff_frame.HEADER)
    if len(body) >= 7 and body[:4] == b"\x01\x00\x1d\x14" and body[4] in (0x0A, 0x6F):
        rate = body[6]
        if rate < len(FI_RATE_WRITES):
            return tuple(FI_RATE_WRITES)[rate], body[4] == 0x0A
    return None


def fi_clock(now: datetime) -> bytes:
    return ff_frame.summed(1, 0x01, bytes((
        now.hour, now.minute, now.second, now.isoweekday(), now.year % 100, now.month, now.day,
    )))


def fi_alarm(
    *, enabled: bool, hour: int, minute: int, weekdays: tuple[int, ...],
    wake_action: str, massage: bool, buzzer: bool,
) -> bytes:
    return ff_frame.summed(1, 0x02, bytes((
        0x01 if enabled else 0xA1, hour, minute, 0,
        sum(1 << (day + 1) for day in weekdays), bool(weekdays),
        FI_ALARM_MODES[wake_action], massage, buzzer,
    )))


def fi_alarm_state(data: bytes) -> tuple[bool, bool] | None:
    body = data.removeprefix(ff_frame.HEADER)
    if len(body) == 15 and body[:4] == b"\x01\x00\x04\x13":
        return body[4] == 0x0F, body[12] == 0x01
    return None


def fi_child_lock(data: bytes) -> bool | None:
    if data.startswith(
        (bytes.fromhex("FFFFFFFF0500060A0C31A4"), bytes.fromhex("FFFFFFFF0500060B0C3034"))
    ):
        return False
    if data.startswith((bytes.fromhex("FFFFFFFF0500060C0C"), FI_CHILD_LOCK[True])):
        return True
    return None


def fi_snore_state(data: bytes) -> tuple[str, str | None] | None:
    if (
        len(data) < 14
        or data[:8] != bytes.fromhex("FFFFFFFF01002C11")
        or data[8] not in (0, 0xFE, 0xFF)
        or ff_frame.with_sum(data[:-2]) != data
    ):
        return None
    mode = next((key for key, value in SNORE_MODES.items() if value == data[9]), "off")
    if data[8] == 0xFE:
        return mode, None
    sensitivity = next((key for key, value in SNORE_SENSITIVITY.items() if value == data[11]), None)
    return mode, sensitivity


def receiver_confirmed(address: object, confirmed: object) -> bool:
    return (
        isinstance(address, str)
        and isinstance(confirmed, str)
        and address.casefold() == confirmed.casefold()
    )
