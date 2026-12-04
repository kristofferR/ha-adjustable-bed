"""meise.motion 1.0.3 (com.okin.meise) local model layouts and commands."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from ..codec import keeson, okin_nframe
from ..codec import mline as wire
from ..execution import STREAM_HOLD, ExecutionCapabilities

Axis = Literal["back", "legs", "neck", "lumbar", "bed_height", "tilt"]
MOTOR_REFRESH_MS: Final = 200
PRESET_REFRESH_MS: Final = 300
LIVE_INTERVAL_SECONDS: Final = 0.5
MOVEMENT_WINDOW_SIZE: Final = 24


@dataclass(frozen=True, slots=True)
class Layout:
    name: str
    axes: tuple[Axis, ...]
    memory_slots: int = 2
    tv: bool = False
    six: bool = False


LAYOUTS: Final = {
    "two": Layout("Head and foot", ("back", "legs")),
    "four": Layout("Head, foot, neck and lumbar", ("back", "legs", "neck", "lumbar")),
    "lift": Layout("Head, foot, lift and tilt", ("back", "legs", "bed_height", "tilt"), tv=True),
    "six": Layout(
        "Head, foot, lift, neck, lumbar and tilt",
        ("back", "legs", "bed_height", "neck", "lumbar", "tilt"),
        memory_slots=1,
        tv=True,
        six=True,
    ),
}
LAYOUT_LABELS: Final = {key: layout.name for key, layout in LAYOUTS.items()}

ORDINARY_MOTORS: Final = {
    "back": (0x01, 0x02),
    "legs": (0x04, 0x08),
    "neck": (0x10, 0x20),
    "lumbar": (0x40, 0x80),
}
LIFT: Final = (0x50, 0xA0)
SIX_SLEEP: Final = {"neck": (0xE0000000, 0x60000000), "lumbar": (0xA0000000, 0xC0000000)}
SIX_OTHER: Final = {"neck": (0x20000010, 0x20000020), "lumbar": (0x20000040, 0x20000080)}
PRESETS: Final = {
    "flat": "flatPosition",
    "zero_g": "zeroGravity",
    "anti_snore": "antiSnore",
    "memory_1": "memory5_M1",
    "memory_2": "memory6_M2",
}
TV: Final = 0x4000
SAVE_FLAG: Final = 0x00040000
SAVE_INTERRUPT: Final = 0x03
SAVE_INTERRUPT_MS: Final = 200
SAVE_SELECTION_MS: Final = 1200
SAVE_WORDS: Final = {"memory_1": wire.WORDS["memory5_M1"], "tv": TV, "zero_g": wire.WORDS["zeroGravity"]}
MASSAGE: Final = (
    ("wave", "Cycle massage wave", "waveAdd"),
    ("intensity", "Cycle massage intensity", "meanwhileStrengthAdd"),
    ("timer", "Cycle massage timer", "timerSwitch"),
)
ALARM_MODES: Final = {"zero_g": 1, "anti_snore": 4, "flat": 9, "memory_1": 5, "memory_2": 6, "tv": 3}
ALARM_REPLY_MODES: Final = {
    "okin": {17: "memory_1", 19: "memory_2", 13: "zero_g", 28: "flat", 16: "anti_snore"},
    "smartsainuo": {2: "memory_1", 3: "memory_2", 1: "zero_g", 9: "flat", 4: "anti_snore"},
}
RAW_ALARM_REPLY_MODES: Final = {
    **{wire_mode: action for action, wire_mode in ALARM_MODES.items()},
    8: "massage",
}
SIX_ALARM_CHOICES: Final = ("memory_1", "flat", "tv", "zero_g")
OTHER_ALARM_CHOICES: Final = ("zero_g", "anti_snore", "flat", "memory_1", "memory_2")
POSITIONS: Final = {"head": 1, "elevation": 2}
LEVELS: Final = {"low": 1, "medium": 3, "high": 6}
LEVEL_NAMES: Final = {code: name.title() for name, code in LEVELS.items()}


def admits_name(name: str) -> bool:
    return not name or any(token in name.upper() for token in ("SLEEP", "SMARTBED", "OKIN"))


@dataclass(frozen=True, slots=True)
class Profile:
    layout: Layout
    protocol: wire.Protocol
    execution: ExecutionCapabilities = STREAM_HOLD

    @property
    def release_ms(self) -> int:
        return 300 if self.protocol == "okin" else 100

    @property
    def status_repeat_ms(self) -> int | None:
        return None if self.protocol == "okin" else 1000 if self.protocol == "smartsainuo" else 300

    @property
    def clock_count(self) -> int:
        return 2 if self.protocol == "okin" else 1

    @property
    def alarm_choices(self) -> tuple[str, ...]:
        choices = SIX_ALARM_CHOICES if self.layout.six else OTHER_ALARM_CHOICES
        # The APK's other picker choices map to zero on these two receivers.
        if self.protocol in ("okin", "smartsainuo"):
            return tuple(action for action in choices if action in ("memory_1", "memory_2"))
        return choices

    def motor(self, axis: Axis, up: bool) -> bytes:
        index = 0 if up else 1
        if axis == "bed_height":
            return okin_nframe.frame40(LIFT[index])
        if axis == "tilt":
            axis = "lumbar" if self.protocol == "sleep" else "neck"
        elif self.layout.six and axis in ("neck", "lumbar"):
            words = SIX_SLEEP if self.protocol == "sleep" else SIX_OTHER
            return okin_nframe.frame40(words[axis][index])
        return wire.control_word(ORDINARY_MOTORS[axis][index], self.protocol)

    def preset(self, name: str) -> bytes:
        if name == "tv":
            return okin_nframe.frame40(TV)
        return wire.control(PRESETS[name], self.protocol)

    @staticmethod
    def save(name: str) -> bytes:
        return okin_nframe.frame40(SAVE_WORDS[name] | SAVE_FLAG)

    @property
    def alarm_query(self) -> bytes:
        return wire.AUXILIARY["checkAlarm.P2" if self.protocol == "okin" else "checkAlarm.P1"]

    @property
    def alarm_clear(self) -> bytes:
        return wire.AUXILIARY["closeAlarm.P2" if self.protocol == "okin" else "closeAlarm.P1"]

    def alarm(self, mask: int, action: str, hour: int, minute: int) -> bytes:
        if self.protocol == "okin":
            mode = 17 if action == "memory_1" else 19
            return keeson.alarm_table(3, bytes((mask, mode, hour, minute)))
        if self.protocol == "smartsainuo":
            mode = 2 if action == "memory_1" else 3
            minute = wire.bcd(minute)
        else:
            mode = ALARM_MODES[action]
        return okin_nframe.alarm((mask, mode, hour, minute, 0, 1, 1))

    def alarm_reply_action(self, mode: int) -> str | None:
        return ALARM_REPLY_MODES.get(self.protocol, RAW_ALARM_REPLY_MODES).get(mode)


def alarm_mask(weekdays: tuple[int, ...], occurrence: datetime) -> int:
    if weekdays:
        return 0x80 | sum(1 << ((day + 1) % 7) for day in weekdays)
    return 1 << (occurrence.isoweekday() % 7)
