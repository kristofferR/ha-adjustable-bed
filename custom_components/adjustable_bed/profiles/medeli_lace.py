"""App routes for 58 5A receivers. Advertisement names do not select a motor layout."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..codec.medeli_lace import Group, LaceBuffer, MedeliBuffer
from ..const import BED_TYPE_LACE_SMART_BED, BED_TYPE_MEDELI
from ..execution import STREAM_HOLD, ExecutionCapabilities

REFRESH: Final = 0.1
ECHO_TIMEOUT: Final = 0.3
QUERY_TIMEOUT: Final = 3.0
VERSION_WRITES: Final = 3
CLOCK_WRITES: Final = 3
HEARTBEAT: Final = 3.0
MOVEMENT_RESUME: Final = 1.0
ACTION_RESUME: Final = 0.5
MODE_SETTLE: Final = 1.2
REPORT_START: Final = 2.0
REPORT_INTERVAL: Final = 10.0

MOTORS: Final = {
    "back": (0x01, 0x02),
    "legs": (0x05, 0x06),
    "lumbar": (0x09, 0x0A),
}
LIGHT: Final = {True: 0x28, False: 0x29}
LEG_LEVELS: Final = (0x27, 0x24, 0x25, 0x26)
BACK_LEVELS: Final = (0x23, 0x20, 0x21, 0x22)
SENSITIVITY: Final = {"low": 0, "medium": 1, "high": 2}


@dataclass(frozen=True, slots=True)
class Preset:
    name: str
    label: str
    key: int


_PRESETS: Final = (
    Preset("flat", "Flat", 0x12),
    Preset("zero_g", "Zero gravity", 0x0F),
    Preset("anti_snore", "Anti-snore", 0x15),
    Preset("tv", "Movie", 0x11),
    Preset("beauty", "Beauty mode", 0x32),
    Preset("soothing_sleep", "Soothing sleep", 0x18),
    Preset("waist_relaxation", "Waist and abdomen relaxation", 0x33),
    Preset("sleep_aid", "Sleep aid", 0x31),
    Preset("meditation", "Meditation and relaxation", 0x34),
    Preset("deep_sleep", "Deep sleep", 0x35),
    Preset("after_drinking", "After-drinking comfort", 0x1A),
    Preset("yoga", "Yoga", 0x19),
    Preset("knee_support", "Knee support", 0x36),
    Preset("immersive_viewing", "Immersive viewing", 0x37),
    Preset("pregnancy_comfort", "Pregnancy comfort", 0x1B),
    Preset("light_reading", "Light reading", 0x38),
    Preset("recovery", "Recovery position", 0x39),
    Preset("gaming", "Gaming and leisure", 0x14),
    Preset("nursing", "Nursing", 0x16),
    Preset("study", "Study and work", 0x3A),
    Preset("extended_reading", "Extended reading", 0x3B),
)

_LACE_CUE_PRESETS: Final = (
    Preset("lumbar_out", "Lumbar extension", 0x0E),
    Preset("reading", "Reading", 0x10),
    Preset("gentle_wake", "Gentle wake position", 0x13),
    Preset("cradle", "Cradle mode", 0x17),
    Preset("memory_1_mode", "Memory 1 mode", 0x1D),
    Preset("memory_2_mode", "Memory 2 mode", 0x1F),
)


@dataclass(frozen=True, slots=True)
class Profile:
    label: str
    aliases: tuple[str, ...]
    buffer: type[MedeliBuffer] | type[LaceBuffer]
    notify_attempts: int
    key_attempts: int
    status_minimum: int
    snore_minimum: int
    forced_queries: frozenset[Group]
    retry_unconfirmed_keys: bool = False
    continue_after_motion_write_error: bool = False
    medeli_mode_selection: bool = False
    light_updates_on_echo: bool = False
    leg_massage_power_flag: bool = False
    runtime_motor_query: bool = False
    top_level_only: bool = True
    cue_presets: tuple[Preset, ...] = ()
    execution: ExecutionCapabilities = STREAM_HOLD

    @property
    def presets(self) -> tuple[Preset, ...]:
        return _PRESETS + self.cue_presets

    def matches(self, name: str | None) -> bool:
        if name is None:
            return False
        normalized = name.lower().replace(" ", "").replace("-", "")
        return any(alias in normalized for alias in self.aliases)

    def motor_count(self, reported: int | None) -> int:
        # The Lace UI opens its third-motor screen for any non-2 reply, but
        # other counts do not establish that a third physical motor is present.
        return 3 if reported == 3 else 2


MEDELI: Final = Profile(
    label="Medeli Smart Bed (美得丽智能床)",
    aliases=("mdl2m", "mdl3m", "mdl2mtw", "aithinker"),
    buffer=MedeliBuffer,
    notify_attempts=2,
    key_attempts=3,
    status_minimum=2,
    snore_minimum=1,
    forced_queries=frozenset({Group.STATUS, Group.VERSION}),
    retry_unconfirmed_keys=True,
    continue_after_motion_write_error=True,
    medeli_mode_selection=True,
    light_updates_on_echo=True,
    top_level_only=False,
)
LACE: Final = Profile(
    label="Lace Smart Bed (蕾丝智能床)",
    aliases=("ls2m", "ls3m", "ls3mtw", "aithinker"),
    buffer=LaceBuffer,
    notify_attempts=1,
    key_attempts=3,
    status_minimum=12,
    snore_minimum=108,
    forced_queries=frozenset({Group.STATUS, Group.VERSION, Group.MOTORS, Group.SNORE_HISTORY}),
    runtime_motor_query=True,
    leg_massage_power_flag=True,
    cue_presets=_LACE_CUE_PRESETS,
)
PROFILES: Final = {BED_TYPE_MEDELI: MEDELI, BED_TYPE_LACE_SMART_BED: LACE}
