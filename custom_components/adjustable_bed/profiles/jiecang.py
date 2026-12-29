"""Profiles over the Jiecang codec.

``LEGACY`` serves the ``jiecang`` bed type. The ``jiecang_app`` bed type selects
one of ``APP_PROFILES``: Comfort Motion 2.2.1, Dreamask (ERGOBALANCE) 1.0.8 and 2.0.0,
Dreamotion 1.0.5 and 1.0.8, and Dream Motion HD 1.0.4, each from its accepted APK Protocol
Audit report. The other profiles here belong to apps with their own bed type.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from ..codec import jiecang as codec
from ..codec.jiecang import BILATERAL, STANDARD, Axis, MassageZone, Preset, TransportKey, Wake
from ..const import JIECANG_APP_LAYOUTS, JIECANG_DREAMOTION_108
from ..execution import NO_EXECUTION_CAPABILITIES, STREAM_HOLD, ExecutionCapabilities

Layout = Literal[
    "standard_2",
    "standard_3_neck",
    "standard_3_lumbar",
    "standard_3_hi_low",
    "standard_3_split_upper",
    "standard_4_legacy",
    "standard_4_bilateral",
    "standard_4_independent_feet",
    "split_series",
    "split_after_bilateral",
]
Schedule = tuple[tuple[int, bytes], ...]
"""Frames at absolute millisecond offsets; equal offsets keep their order."""


@dataclass(frozen=True, kw_only=True)
class Hold:
    """Held movement: refresh one motion frame, then release."""

    repeat_ms: int
    repeats: int | None = None
    """Fixed refresh count; ``None`` follows the entry's motor pulse count."""
    final_frame: bool = False
    """The app sends one more motion frame when a hold ends normally."""
    releases: Schedule
    """Cleanup after the last frame. An explicit stop sends it from offset 0."""


@dataclass(frozen=True, kw_only=True)
class Tap:
    """One-shot action: write, wait, then send the release frame if any."""

    repeats: int = 1
    repeat_ms: int = 100
    release_after_ms: int = 0
    release: bytes | None = None


@dataclass(frozen=True)
class NameRule:
    """Device names the app accepts, as a full-match pattern."""

    pattern: str
    error: str
    encoding: str = "ascii"

    def encode(self, name: str) -> bytes:
        if re.fullmatch(self.pattern, name, re.ASCII) is None:
            raise ValueError(self.error)
        return name.encode(self.encoding)


@dataclass(frozen=True, kw_only=True)
class JiecangProfile:
    key: str
    execution: ExecutionCapabilities = NO_EXECUTION_CAPABILITIES
    """Held and concurrent execution this app is proven to support."""
    layouts: dict[Layout, tuple[Axis, ...]]
    """Selectable physical layouts. Empty: the motor-count layout of the legacy route."""
    transports: tuple[TransportKey, ...]
    """Transports this profile drives, in the app's selection order."""
    hold: Hold
    recall: Tap
    """Presets and memory recall."""
    memory_save: Tap
    memory_slots: int
    memory_payload: bytes
    massage_levels: tuple[int, ...]
    """Wire byte for each user-facing massage level, starting at off."""
    motion_payload: bytes | None = None
    """Payload of every motor frame; ``None`` follows the layout."""
    fixed_rate: bool = False
    """Repeats keep absolute offsets; otherwise each waits its interval after a write."""
    bootstrap: Schedule = ()
    """Queries sent after notifications start."""
    name_rule: NameRule | None = None
    wake_codes: Mapping[codec.StoredWake, int] = field(default_factory=lambda: {**codec.WAKE_CODES})
    """Wake positions the bed's stored alarm accepts."""
    clock_iso_weekday: bool = False
    """The clock numbers Sunday 7. Most of these apps number it 0."""


def _repeat_pairs(*offsets: tuple[int, bytes]) -> Schedule:
    """The apps send each startup query twice, 100 ms apart."""
    return tuple((offset + repeat, command) for offset, command in offsets for repeat in (0, 100))


QUERY_SOFTWARE: Final = codec.query(b"\x40\x00")
QUERY_LIGHT: Final = codec.query(b"\x01\x00")
QUERY_HARDWARE: Final = codec.query(b"\x40")
QUERY_VIBRATION: Final = codec.query(b"\x08")
QUERY_ALARM: Final = codec.query(b"\x10")

APP_LAYOUT_AXES: Final[dict[Layout, tuple[Axis, ...]]] = {
    "standard_2": ("back", "legs", "both"),
    "standard_3_neck": ("back", "legs", "head"),
    "standard_3_lumbar": ("back", "legs", "lumbar"),
    "standard_3_hi_low": ("back", "legs", "bed_height"),
    "standard_3_split_upper": ("back", "legs", "right_back", "both_backs"),
    "standard_4_legacy": ("head", "back", "lumbar", "legs"),
    "standard_4_bilateral": (
        "back",
        "both_backs",
        "right_back",
        "legs",
        "both_legs",
        "right_legs",
    ),
    "split_series": ("back", "legs", "right_back", "both_backs"),
    "split_after_bilateral": ("back", "legs", "right_back", "both_backs"),
}
BILATERAL_LAYOUTS: Final[frozenset[Layout]] = frozenset(
    {"standard_4_bilateral", "standard_4_independent_feet", "split_after_bilateral"}
)


def motor_count(layout: str) -> int:
    """Count physical motors, excluding combined selectors."""
    if layout.startswith("standard_4"):
        return 4
    return 2 if layout == "standard_2" else 3


# Dream Motion HD has neither bilateral layout.
_DREAMHD_LAYOUT_AXES: Final[dict[Layout, tuple[Axis, ...]]] = {
    layout: axes for layout, axes in APP_LAYOUT_AXES.items() if layout not in BILATERAL_LAYOUTS
}

NEOMOTION: Final = JiecangProfile(
    key="neomotion",
    execution=STREAM_HOLD,
    layouts={
        layout: axes for layout, axes in APP_LAYOUT_AXES.items()
        if layout != "split_series"
    },
    transports=("g1", "g3", "g2"),
    hold=Hold(repeat_ms=100, releases=((50, codec.LONG_RELEASE), (150, codec.LONG_RELEASE))),
    recall=Tap(repeat_ms=200, release_after_ms=200, release=codec.LONG_RELEASE),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_repeat_pairs(
        (0, QUERY_SOFTWARE),
        (800, QUERY_LIGHT),
        (1000, codec.query(b"\x50")),
        (1200, QUERY_HARDWARE),
        (1400, QUERY_VIBRATION),
        (1600, QUERY_ALARM),
        (1800, QUERY_SOFTWARE),
    ),
    name_rule=NameRule(r"[0-9A-Za-z]{1,20}", "Use 1 to 20 ASCII letters or digits"),
)
NEOMOTION_TRANSPORT_CHOICES: Final = {
    "auto": "Automatic",
    "g1": "Lierda (FF12)",
    "g3": "Lierda (FE60)",
    "g2": "Shared 8812 endpoint",
}
MOTION_LIGHT_DEFAULT: Final = codec.RGBState(255, 255, 255, 100, 0, False)
NEOMOTION_LIGHT_FALLBACK: Final = codec.light_toggle(BILATERAL)
MOTION_NAME_NOTIFY_MS: Final = 3000
MOTION_RENAME_REPEAT_MS: Final = 500
MOTION_LIGHT_TOGGLE: Final = (200, codec.light_toggle(BILATERAL))
"""Avanti Motion and Dream Motion 2: milliseconds after the light frame, and the toggle."""
MOTION_LIGHT_TIMERS: Final = (0, 60, 120, 180, 240, 300, 600, 900, 1200, 1500, 1800)
NEOMOTION_MOTOR_COUNTS: Final[dict[Layout, int]] = {
    "split_after_bilateral": 4,
    "standard_2": 2,
    "standard_3_neck": 3,
    "standard_3_lumbar": 3,
    "standard_3_hi_low": 3,
    "standard_3_split_upper": 3,
    "standard_4_legacy": 4,
    "standard_4_bilateral": 4,
}

DUROFLEX_STANDARD: Final = "standard_2"
DUROFLEX_LAYOUT_COUNTS: Final[dict[Layout, int]] = {
    "standard_2": 2,
    "standard_3_neck": 3,
    "standard_3_lumbar": 3,
    "standard_3_hi_low": 3,
    "standard_3_split_upper": 3,
    "standard_4_legacy": 4,
    "split_series": 3,
}
DUROFLEX_LAYOUT_CHOICES: Final[dict[str, str]] = {
    **{layout: JIECANG_APP_LAYOUTS[layout] for layout in DUROFLEX_LAYOUT_COUNTS},
    "standard_4_legacy": "Back, legs, neck and lumbar (4 motors)",
    "split_series": "Split series (shared legs)",
}
DUROFLEX_WAVE: Final = JiecangProfile(
    key="duroflex_wave",
    execution=STREAM_HOLD,
    layouts={
        **{
            layout: axes
            for layout, axes in APP_LAYOUT_AXES.items()
            if layout in DUROFLEX_LAYOUT_COUNTS
        },
        DUROFLEX_STANDARD: ("back", "legs"),
    },
    transports=("g1", "g3", "g2"),
    hold=Hold(repeat_ms=100, final_frame=True, releases=((100, codec.SHORT_RELEASE),)),
    recall=Tap(release_after_ms=100, release=codec.SHORT_RELEASE),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=STANDARD,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_repeat_pairs(
        (1000, codec.query(b"\x50")),
        (1200, QUERY_HARDWARE),
        (1400, QUERY_VIBRATION),
        (1600, QUERY_ALARM),
    ),
)
DUROFLEX_NAME_NOTIFY_MS: Final = 3000

LEGACY: Final = JiecangProfile(
    key="legacy",
    layouts={},
    transports=("g3", "g1"),
    hold=Hold(repeat_ms=50, repeats=25, releases=((0, codec.SHORT_RELEASE),)),
    recall=Tap(repeats=3, repeat_ms=100),
    memory_save=Tap(),
    memory_slots=3,
    memory_payload=STANDARD,
    massage_levels=tuple(range(11)),
)
COMFORT_MOTION: Final = JiecangProfile(
    key="comfort_motion",
    # The app lists its axes in this order.
    layouts={
        "standard_2": ("back", "both", "legs"),
        "standard_3_neck": ("head", "back", "legs"),
        "standard_4_legacy": ("head", "back", "lumbar", "legs"),
    },
    transports=("g1", "g2"),
    hold=Hold(repeat_ms=100, releases=((100, codec.SHORT_RELEASE),)),
    recall=Tap(release_after_ms=100, release=codec.SHORT_RELEASE),
    memory_save=Tap(),
    memory_slots=2,
    memory_payload=STANDARD,
    massage_levels=(0, 2, 3, 4),
    bootstrap=(
        (200, codec.query(b"\x01")),
        (300, codec.query(b"\x01")),
        (400, QUERY_HARDWARE),
        (500, QUERY_HARDWARE),
        (600, QUERY_VIBRATION),
        (700, QUERY_VIBRATION),
    ),
    name_rule=NameRule(
        r"[._0-9A-Za-z]{1,18}",
        "Use a name of 1 to 18 characters, using only unaccented letters, digits, dots and underscores",
    ),
)
_DREAM_NAME: Final = NameRule(
    r"[0-9A-Za-z]{1,20}", "Use a name of 1 to 20 characters, using only unaccented letters and digits"
)
_DREAM_BOOTSTRAP: Final = _repeat_pairs(
    (0, QUERY_SOFTWARE),
    (800, QUERY_LIGHT),
    (1000, codec.query(b"\x50")),
    (1200, QUERY_HARDWARE),
    (1400, QUERY_VIBRATION),
    (1600, QUERY_ALARM),
    (1800, QUERY_SOFTWARE),
)
_LONG_DIRECTION_HOLD: Final = Hold(
    repeat_ms=100, releases=((50, codec.LONG_RELEASE), (150, codec.LONG_RELEASE))
)
BEYOSA_LIGHT_TIMEOUTS: Final = (0, 60, 120, 180, 240, 300, 600, 900, 1200, 1500, 1800)
BEYOSA_RELAY_TOGGLE: Final = codec.light_toggle(BILATERAL)
BEYOSA_RELAY_RELEASE_MS: Final = 80
BEYOSA_WAKE_CODES: Final[dict[str, int]] = {**codec.WAKE_CODES, "tv": 5, "memory_3": 9}


@dataclass(frozen=True, slots=True)
class AvantiModel:
    label: str
    layout: Layout
    light: bool = False
    massage: bool = False
    human: bool = False


# Avanti Motion 1.2.9. The direct-address screen has its own controls even
# though it shares picker index zero with LivPosition.
AVANTI_MODELS: Final = {
    "livposition": AvantiModel("LivPosition", "standard_2"),
    "livlt": AvantiModel("Livlt", "standard_2", light=True, massage=True),
    "livwell": AvantiModel("LivWell", "standard_4_legacy", light=True, massage=True, human=True),
    "livposition_head_split": AvantiModel("LivPosition Head Split", "standard_3_split_upper"),
    "livlt_head_split": AvantiModel("Livlt Head Split", "standard_3_split_upper", light=True, massage=True),
    "livposition_split": AvantiModel("LivPosition Head and Foot Split", "standard_4_bilateral"),
    "livlt_split": AvantiModel("Livlt Head and Foot Split", "standard_4_independent_feet", light=True, massage=True),
    "direct": AvantiModel("Direct entry without a model (neck, back, lumbar, legs and massage)", "standard_4_legacy", massage=True),
}
AVANTI_MOTION: Final = JiecangProfile(
    key="avanti_motion",
    execution=STREAM_HOLD,
    layouts={
        "standard_2": ("back", "legs"),
        "standard_3_split_upper": ("back", "both_backs", "right_back", "legs"),
        "standard_4_legacy": ("head", "back", "lumbar", "legs"),
        "standard_4_bilateral": ("back", "both_backs", "right_back", "legs", "both_legs", "right_legs"),
        "standard_4_independent_feet": ("back", "both_backs", "right_back", "legs", "right_legs"),
    },
    transports=("g1", "g3", "g2"),
    hold=Hold(repeat_ms=100, final_frame=True, releases=((100, codec.SHORT_RELEASE),)),
    recall=Tap(),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2, memory_payload=BILATERAL, massage_levels=(0, 2, 3, 4),
    bootstrap=_DREAM_BOOTSTRAP,
    name_rule=_DREAM_NAME,
)
AVANTI_DATA_NOTIFY_MS: Final = 1000
AVANTI_PICKER_DELAY_MS: Final = 100
AVANTI_RESUME: Final = _repeat_pairs((0, QUERY_SOFTWARE), (200, QUERY_LIGHT))


# Vitapur RisePro 1.0.1. The owner answers the app's motor questions; nothing
# on the bed reports the layout. The two-motor screen hides its combined button.
VITAPUR_LAYOUT_CHOICES: Final[dict[Layout, str]] = {
    "standard_2": "2 motors: head and foot",
    "standard_3_neck": "3 motors: neck, head and foot",
    "standard_3_lumbar": "3 motors: head, lumbar and foot",
    "standard_3_hi_low": "3 motors: head, foot and height (Hi Low)",
    "standard_3_split_upper": "3 motors: separate left and right head, one foot (Top Split)",
    "standard_4_legacy": "4 motors, old type: neck, head, lumbar and foot",
    "standard_4_bilateral": "4 motors, new type: separate left and right head and foot",
}
VITAPUR: Final = JiecangProfile(
    key="vitapur_risepro",
    execution=STREAM_HOLD,
    layouts={
        "standard_2": ("back", "legs"),
        "standard_3_neck": ("head", "back", "legs"),
        "standard_3_lumbar": ("back", "lumbar", "legs"),
        "standard_3_hi_low": ("back", "legs", "bed_height"),
        "standard_3_split_upper": ("back", "both_backs", "right_back", "legs"),
        "standard_4_legacy": ("head", "back", "lumbar", "legs"),
        "standard_4_bilateral": ("back", "both_backs", "right_back", "legs", "both_legs", "right_legs"),
    },
    transports=("g1", "g3", "g2"),
    hold=Hold(
        repeat_ms=100,
        final_frame=True,
        releases=((100, codec.SHORT_RELEASE), (800, codec.LONG_RELEASE)),
    ),
    recall=Tap(release_after_ms=800, release=codec.LONG_RELEASE),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_DREAM_BOOTSTRAP,
    name_rule=_DREAM_NAME,
    wake_codes={**codec.WAKE_CODES, "sleep": 7, "wake_up": 8},
)
VITAPUR_DATA_NOTIFY_MS: Final = 1000
# On the four-motor new type the same bytes are one press of the right foot's up and
# down arrows, so that layout has no buttons for them.
VITAPUR_SLEEP: Final = codec.motion("right_legs", True, BILATERAL)
VITAPUR_WAKE_UP: Final = codec.motion("right_legs", False, BILATERAL)
# The four-motor new type releases after a massage level; the other layouts do not.
VITAPUR_DIVIDED_MASSAGE: Final = Tap(release_after_ms=800, release=codec.LONG_RELEASE)
VITAPUR_RESUME: Final = _repeat_pairs((0, QUERY_SOFTWARE), (200, QUERY_LIGHT))


# Dream Motion 2.4.3 (com.dreamotion.app.android.bed), a different app from Dream
# Motion 1.0.5 (DREAMOTION). The owner answers its motor questions.
DREAM_MOTION_LAYOUT_CHOICES: Final[dict[Layout, str]] = {
    "standard_2": "2 motors: head and foot",
    "standard_3_neck": "3 motors: neck, head and foot",
    "standard_3_lumbar": "3 motors: head, lumbar and foot",
    "standard_3_hi_low": "3 motors: head, foot and height (Hi-Low)",
    "standard_3_split_upper": "3 motors: separate left and right head, one foot (Top Split)",
    "standard_4_legacy": "4 motors: neck, head, lumbar and foot",
}
DREAM_MOTION: Final = JiecangProfile(
    key="dream_motion",
    execution=STREAM_HOLD,
    fixed_rate=True,
    layouts={
        "standard_2": ("back", "legs"),
        "standard_3_neck": ("head", "back", "legs"),
        "standard_3_lumbar": ("back", "lumbar", "legs"),
        "standard_3_hi_low": ("back", "legs", "bed_height"),
        "standard_3_split_upper": ("back", "right_back", "both_backs", "legs"),
        "standard_4_legacy": ("head", "back", "lumbar", "legs"),
    },
    transports=("g1", "g3", "g2"),
    hold=Hold(repeat_ms=100, final_frame=True, releases=((100, codec.SHORT_RELEASE),)),
    recall=Tap(),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_DREAM_BOOTSTRAP,
    name_rule=_DREAM_NAME,
)
DREAM_MOTION_DATA_NOTIFY_MS: Final = 1000
DREAM_MOTION_RESUME: Final = _repeat_pairs((0, QUERY_SOFTWARE), (200, QUERY_LIGHT))
DREAM_MOTION_BRIGHTNESS_REPEATS: Final = 2
"""Releasing the brightness slider sends its frame three times, 100 ms apart."""


# Dream Comfort 1.0.0 (com.jiecang.dreamotion.app.android.bed.dotmove). The owner
# answers its motor questions.
DREAM_COMFORT_LAYOUT_CHOICES: Final[dict[Layout, str]] = {
    "standard_2": "2 motors: head and foot",
    "standard_3_neck": "3 motors: neck, head and foot",
    "standard_3_lumbar": "3 motors: head, lumbar and foot",
    "standard_3_hi_low": "3 motors: head, foot and height (Hi Low)",
    "standard_3_split_upper": "3 motors: separate left and right head, one foot (Top Split)",
    "standard_4_legacy": "4 motors, one-piece bed: neck, head, lumbar and foot",
    "standard_4_bilateral": "4 motors, split bed: separate left and right head and foot",
}
DREAM_COMFORT: Final = JiecangProfile(
    key="dream_comfort",
    execution=STREAM_HOLD,
    fixed_rate=True,
    layouts={
        "standard_2": ("back", "legs"),
        "standard_3_neck": ("head", "back", "legs"),
        "standard_3_lumbar": ("back", "lumbar", "legs"),
        "standard_3_hi_low": ("back", "legs", "bed_height"),
        "standard_3_split_upper": ("back", "both_backs", "right_back", "legs"),
        "standard_4_legacy": ("head", "back", "lumbar", "legs"),
        "standard_4_bilateral": ("back", "both_backs", "right_back", "legs", "both_legs", "right_legs"),
    },
    transports=("g1", "g3", "g2"),
    hold=Hold(
        repeat_ms=100,
        final_frame=True,
        releases=((100, codec.SHORT_RELEASE), (800, codec.LONG_RELEASE)),
    ),
    recall=Tap(),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_DREAM_BOOTSTRAP,
    name_rule=_DREAM_NAME,
    clock_iso_weekday=True,
)
DREAM_COMFORT_RECALL: Final = Hold(repeat_ms=200, releases=((0, codec.LONG_RELEASE),))
"""Presets and memories run only while held. A tap in the app sends the release alone."""
DREAM_COMFORT_RECALL_PRESS_MS: Final = 30_000
"""Home Assistant's own limit for one press, long enough for a full travel: the bed never reports arrival."""
DREAM_COMFORT_DATA_NOTIFY_MS: Final = 1000
# The four-motor split bed releases after a massage level; the other layouts do not.
DREAM_COMFORT_DIVIDED_MASSAGE: Final = Tap(release_after_ms=800, release=codec.LONG_RELEASE)
DREAM_COMFORT_RESUME: Final = _repeat_pairs((0, QUERY_SOFTWARE), (200, QUERY_LIGHT))


# Dream Relax 1.0.1 (com.logicdata.app.android.bed.dotmove). The Middle Rail
# takes the two-byte payload; the other two beds take the one-byte one.
DREAM_RELAX: Final = JiecangProfile(
    key="dream_relax",
    execution=STREAM_HOLD,
    layouts={"standard_2": ("back", "legs")},
    transports=("g1", "g3", "g2"),
    hold=Hold(repeat_ms=100, final_frame=True, releases=((100, codec.SHORT_RELEASE),)),
    recall=Tap(),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=STANDARD,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_repeat_pairs((1000, codec.query(b"\x50")), (1200, QUERY_HARDWARE), (1400, QUERY_VIBRATION)),
    name_rule=_DREAM_NAME,
)
DREAM_RELAX_MIDDLE_RAIL: Final = replace(
    DREAM_RELAX,
    key="dream_relax_middle_rail",
    memory_payload=BILATERAL,
    motion_payload=BILATERAL,
    bootstrap=_repeat_pairs((1000, codec.query(b"\x50")), (1200, QUERY_SOFTWARE), (1400, QUERY_VIBRATION)),
)


@dataclass(frozen=True, slots=True)
class DreamRelaxModel:
    label: str
    profile: JiecangProfile
    massage: bool = False
    light: bool = False


DREAM_RELAX_MODELS: Final = {
    "sydney": DreamRelaxModel("Cosmo Sydney Comfort", DREAM_RELAX, light=True),
    "vienna": DreamRelaxModel("Cosmo Vienna Luxe", DREAM_RELAX, massage=True, light=True),
    "middle_rail": DreamRelaxModel("Middle Rail", DREAM_RELAX_MIDDLE_RAIL),
}
DREAM_RELAX_RECALL: Final = Hold(repeat_ms=200, releases=((100, codec.SHORT_RELEASE),))
"""Flat and the memories move the bed only while held. A tap sends nothing."""
DREAM_RELAX_RECALL_PRESS_MS: Final = 5000
"""Home Assistant's own limit for one press: the bed never reports that it has arrived."""
DREAM_RELAX_DATA_NOTIFY_MS: Final = 1000
DREAM_RELAX_CLOCK_MS: Final = (3000, 3100)
DREAM_RELAX_LIGHT_RELEASES: Final[Schedule] = (
    (80, codec.SHORT_RELEASE), (80, codec.LONG_RELEASE), (100, codec.SHORT_RELEASE),
)
DREAM_RELAX_MODE_RELEASES: Final[Schedule] = ((1000, codec.LONG_RELEASE), (1100, codec.SHORT_RELEASE))


@dataclass(frozen=True, slots=True)
class LeaModel:
    label: str
    massage: bool
    light: bool


# Smart Bed LEA 1.2 and Smart Bed 1.2 are one app with different bed types. The
# type only hides the massage page and the light button.
LEA_MODELS: Final = {
    "ecstasy": LeaModel("Ecstasy Bed (with light)", True, True),
    "opulence": LeaModel("Opulence Bed (no light)", True, False),
    "base": LeaModel("Base (no massage or light)", False, False),
    "base_massage": LeaModel("Base + Massage (no light)", True, False),
    "base_massage_lamp": LeaModel("Base + Massage + Night Lamp", True, True),
}
# The app calls this frame "get status". It writes it whenever a finger lifts
# from a movement, preset, memory or light button, and has no stop frame.
LEA_TOUCH_UP: Final = codec.query()
LEA_QUERY_ACTUATORS: Final = codec.query(b"\x01")
LEA_QUERY_TIMER: Final = codec.query(b"\x02")
LEA_LIGHT_TOGGLE: Final = codec.light_toggle(STANDARD)
LEA_MASSAGE_TIMER: Final = codec.frame(0x0E)
LEA_TIMER_QUERY_MS: Final = 100
LEA_STRENGTH_SETTLE_MS: Final = 1000
"""Reported strength is ignored this long after a slider is released."""
LEA_CONNECT_TIMEOUT_S: Final = 8.0
LEA_MASSAGE_PAGE: Final[Schedule] = (
    (0, LEA_QUERY_ACTUATORS), (0, LEA_QUERY_ACTUATORS),
    (50, QUERY_VIBRATION), (150, QUERY_VIBRATION), (250, QUERY_VIBRATION),
    (300, LEA_QUERY_TIMER), (500, LEA_QUERY_TIMER),
)
"""Queries the app sends when its massage page opens."""
SMART_BED_LEA: Final = JiecangProfile(
    key="smart_bed_lea",
    execution=STREAM_HOLD,
    layouts={"standard_2": ("back", "both", "legs")},
    transports=("g1",),
    hold=Hold(repeat_ms=200, releases=((0, LEA_TOUCH_UP),)),
    recall=Tap(),
    memory_save=Tap(release=LEA_TOUCH_UP),
    memory_slots=3,
    memory_payload=STANDARD,
    massage_levels=tuple(range(8)),
    bootstrap=tuple((offset, LEA_QUERY_ACTUATORS) for offset in (0, 100, 200)),
    name_rule=NameRule(
        r"[._0-9A-Za-z]{1,28}",
        "Use a name of 1 to 28 characters, using only unaccented letters, digits, dots and underscores",
    ),
)


DREAMASK: Final = JiecangProfile(
    key="dreamask",
    execution=STREAM_HOLD,
    fixed_rate=True,
    layouts=APP_LAYOUT_AXES,
    transports=("g3", "g1", "g2"),
    hold=_LONG_DIRECTION_HOLD,
    recall=Tap(release_after_ms=800, release=codec.LONG_RELEASE),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_DREAM_BOOTSTRAP,
    name_rule=_DREAM_NAME,
)

DREAMASK_V2: Final = replace(DREAMASK, key="dreamask_v2", transports=("g1", "g3", "g2"))
# The app's saved color, brightness, timer and power preferences before any reply.
DREAMASK_V2_LIGHT_DEFAULT: Final = codec.RGBState(255, 255, 255, 0, 0, False)


def dreamask_layout(parts: int, previous: Layout | None) -> Layout:
    """Derive the actuator layout from the nine hardware flags.

    A split layout retains bilateral shared commands only when the previous
    layout of this same bed used them. The motor command shape stays standard.
    """
    if parts & 0x0F == 0x0F:
        return "split_after_bilateral" if previous in BILATERAL_LAYOUTS else "split_series"
    match parts.bit_count():
        case 0 | 1 | 2:
            return "standard_2"
        case 3:
            for mask, layout in _DREAMASK_THIRD_PART:
                if parts & mask:
                    return layout
            return "standard_3_split_upper"
        case _:
            return "standard_4_bilateral" if parts & 0x0C else "standard_4_legacy"


_DREAMASK_THIRD_PART: Final[tuple[tuple[int, Layout], ...]] = (
    (0x40, "standard_3_neck"), (0x80, "standard_3_lumbar"), (0x100, "standard_3_hi_low"),
)


@dataclass(frozen=True, slots=True)
class BeyosaProfile:
    """Local controls for the owner-selected Beyosa app layout."""

    execution: ExecutionCapabilities
    receivers: Mapping[str, codec.Transport]
    layouts: Mapping[Layout, tuple[Axis, ...]]
    hold: Hold
    bootstrap: Schedule
    preset_release_ms: int
    memory_save: Tap
    massage_levels: tuple[int, ...]
    name_rule: NameRule

    def directions(self, layout: Layout) -> dict[str, bytes]:
        return {
            f"{axis}_{'up' if up else 'down'}": codec.motion(
                axis, up, BILATERAL if layout == "standard_4_bilateral" else STANDARD
            )
            for axis in self.layouts[layout]
            for up in (True, False)
        }

    def preset(self, name: Preset | Literal["tv"], layout: Layout) -> bytes:
        if name == "tv":
            return codec.frame(0x18, BILATERAL)
        payload = BILATERAL if layout == "standard_4_bilateral" or name == "yoga" else STANDARD
        return codec.preset(name, payload)

    def memory(self, slot: int, *, save: bool = False) -> bytes:
        if slot == 3:
            return codec.frame(0x34 if save else 0x35, BILATERAL)
        return codec.memory(slot, save=save, payload=BILATERAL)


BEYOSA: Final = BeyosaProfile(
    execution=STREAM_HOLD,
    receivers={"g1": codec.TRANSPORTS["g1"], "g3": codec.TRANSPORTS["g3"]},
    layouts={layout: axes for layout, axes in APP_LAYOUT_AXES.items() if layout != "split_after_bilateral"},
    hold=_LONG_DIRECTION_HOLD,
    bootstrap=_DREAM_BOOTSTRAP,
    preset_release_ms=800,
    memory_save=Tap(repeats=3, repeat_ms=30),
    massage_levels=(0, 2, 3, 4),
    name_rule=_DREAM_NAME,
)


def beyosa_confirmation_matches(address: object, confirmed: object) -> bool:
    """Require the stock-app receiver address the owner entered during setup."""
    return (
        isinstance(address, str)
        and isinstance(confirmed, str)
        and re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", confirmed.strip()) is not None
        and address.casefold() == confirmed.strip().casefold()
    )


DREAMOTION: Final = JiecangProfile(
    key="dreamotion",
    execution=STREAM_HOLD,
    fixed_rate=True,
    layouts=APP_LAYOUT_AXES,
    transports=("g3", "g1", "g2"),
    hold=Hold(
        repeat_ms=100,
        final_frame=True,
        releases=((100, codec.SHORT_RELEASE), (800, codec.LONG_RELEASE)),
    ),
    recall=Tap(release_after_ms=800, release=codec.LONG_RELEASE),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_DREAM_BOOTSTRAP,
    name_rule=_DREAM_NAME,
)
DREAMOTION_108: Final = JiecangProfile(
    key=JIECANG_DREAMOTION_108,
    execution=STREAM_HOLD,
    fixed_rate=True,
    layouts=APP_LAYOUT_AXES,
    transports=("g1", "g2", "g3"),
    hold=replace(_LONG_DIRECTION_HOLD, repeats=1),
    recall=Tap(release_after_ms=500, release=codec.LONG_RELEASE),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=_DREAM_BOOTSTRAP,
    name_rule=_DREAM_NAME,
)
DREAMOTION_108_LIGHT_REFRESH: Final = _repeat_pairs((0, QUERY_SOFTWARE), (200, QUERY_LIGHT))
DREAMHD: Final = JiecangProfile(
    key="dreamhd",
    execution=STREAM_HOLD,
    fixed_rate=True,
    layouts=_DREAMHD_LAYOUT_AXES,
    transports=("g3", "g1", "g2"),
    hold=Hold(repeat_ms=100, final_frame=True, releases=((100, codec.SHORT_RELEASE),)),
    recall=Tap(release_after_ms=100, release=codec.SHORT_RELEASE),
    memory_save=Tap(repeats=3, repeat_ms=30),
    memory_slots=2,
    memory_payload=STANDARD,
    massage_levels=(0, 2, 3, 4),
    # Dream Motion HD 1.0.4 has no light-status query in its startup burst.
    bootstrap=_repeat_pairs(
        (0, codec.query()),
        (1000, codec.query(b"\x01")),
        (1200, QUERY_HARDWARE),
        (1400, QUERY_VIBRATION),
        (1600, QUERY_ALARM),
        (1800, QUERY_SOFTWARE),
    ),
    name_rule=NameRule(r"[ -~]{1,20}", "Use a name of 1 to 20 characters, using only unaccented letters, digits, spaces and common symbols"),
)
APP_PROFILES: Final[dict[str, JiecangProfile]] = {
    "comfort_motion": COMFORT_MOTION,
    "dreamask": DREAMASK,
    "dreamask_v2": DREAMASK_V2,
    "dreamotion": DREAMOTION,
    JIECANG_DREAMOTION_108: DREAMOTION_108,
    "dreamhd": DREAMHD,
}


def automatic_light_on(profile: JiecangProfile, value: int) -> bool:
    """Dream Motion HD reports automatic light on as non-zero; the other apps as zero."""
    return (value != 0) == (profile is DREAMHD)


def light_toggle_command(profile: JiecangProfile) -> bytes:
    """ERGOBALANCE and Dream Motion toggle with the bilateral payload; other routes with none."""
    return codec.light_toggle(BILATERAL if profile in (DREAMASK, DREAMASK_V2, DREAMOTION, DREAMOTION_108) else b"")


def is_bilateral(layout: Layout) -> bool:
    """Global controls keep bilateral payloads in the explicit mixed layout."""
    return layout in BILATERAL_LAYOUTS


def motion_payload(layout: Layout | None) -> bytes:
    """Only the fully bilateral layout moves motors with the two-byte payload."""
    return BILATERAL if layout in ("standard_4_bilateral", "standard_4_independent_feet") else STANDARD


def motion_command(profile: JiecangProfile, layout: Layout, axis: Axis, up: bool) -> bytes:
    if axis not in profile.layouts.get(layout, ()):
        raise ValueError(f"{axis} is unavailable for {layout}")
    return codec.motion(axis, up, profile.motion_payload or motion_payload(layout))


def memory_command(profile: JiecangProfile, slot: int, *, save: bool = False) -> bytes:
    if not 1 <= slot <= profile.memory_slots:
        raise ValueError(f"memory slot must be between 1 and {profile.memory_slots}")
    return codec.memory(slot, save=save, payload=profile.memory_payload)


def preset_command(layout: Layout | None, preset: Preset) -> bytes:
    bilateral = layout is not None and is_bilateral(layout)
    return codec.preset(preset, BILATERAL if bilateral or preset == "yoga" else STANDARD)


def massage_zones(layout: Layout, profile: JiecangProfile | None = None) -> tuple[MassageZone, ...]:
    if is_bilateral(layout):
        return ("back", "right")
    if layout in ("standard_3_split_upper", "split_series"):
        if profile is DREAMOTION_108:
            return ("back", "right")
        return ("back", "right", "legs")
    return ("back", "legs")


def massage_command(
    profile: JiecangProfile, layout: Layout, zone: MassageZone, level: int
) -> bytes:
    """Encode a user-facing level; the Dream apps map 0..3 to wire 00/02/03/04."""
    if zone not in massage_zones(layout, profile):
        raise ValueError(f"{zone} massage is unavailable for {layout}")
    if not 0 <= level < len(profile.massage_levels):
        raise ValueError(f"massage level must be between 0 and {len(profile.massage_levels) - 1}")
    return codec.massage(zone, profile.massage_levels[level], bilateral=is_bilateral(layout))


def wake_schedule(
    profile: JiecangProfile,
    layout: Layout,
    wake: Wake,
    back_level: int = 0,
    leg_level: int = 0,
    right_level: int | None = None,
) -> Schedule:
    """Return a Dream app's absolute alarm execution offsets, preserving duplicates.

    Alarm massage always uses standard payloads, including on bilateral layouts.
    ERGOBALANCE 2.0 adds a separate Yoga burst to both receiver branches.
    """
    if wake == "yoga" and profile is not DREAMASK_V2:
        raise ValueError("The apps do not execute Yoga wake alarms")
    for level in (back_level, leg_level):
        if not 0 <= level <= 3:
            raise ValueError("alarm massage level must be between 0 and 3")
    dreamhd = profile is DREAMHD
    split = layout in (
        ("standard_3_split_upper", "split_series")
        if dreamhd
        else ("split_series", "split_after_bilateral")
    )
    expected_right = back_level if split else 0
    if right_level is not None and right_level != expected_right:
        raise ValueError("Split alarm right massage must match the back level")
    result: list[tuple[int, bytes]] = []
    zones: list[tuple[int, MassageZone, int]] = [
        (0, "back", back_level),
        (500 if split or dreamhd else 300, "legs", leg_level),
    ]
    if split:
        zones.append((180, "right", back_level))
    for offset, zone, level in zones:
        if level:
            command = codec.massage(zone, profile.massage_levels[level])
            result.extend((offset + delay, command) for delay in (0, 30, 60))
            result.extend((offset + delay, codec.SHORT_RELEASE) for delay in (90, 120, 150))
    if wake in ("memory_1", "memory_2"):
        command = memory_command(profile, int(wake[-1]))
    else:
        command = preset_command(layout, wake)
    if wake == "yoga":
        result.extend(((800, command), (1600, codec.LONG_RELEASE)) * 3)
        return tuple(sorted(result, key=lambda item: item[0]))
    result.extend((offset, command) for offset in (800, 830, 860, 890, 920))
    if not dreamhd and profile is not AVANTI_MOTION:
        release_ms = profile.recall.release_after_ms
        if wake == "memory_2" and not split:
            result.append((800 + release_ms, codec.LONG_RELEASE))
        result.extend((offset + release_ms, codec.LONG_RELEASE) for offset in (890, 920))
    return tuple(sorted(result, key=lambda item: item[0]))


@dataclass(frozen=True)
class A80Model:
    label: str
    layout: Layout
    accessories: bool


A80_MODELS: Final = {
    "classic": A80Model("Drift Classic", "standard_2", False),
    "pro": A80Model("Drift Pro", "standard_2", True),
    "elite": A80Model("Drift Elite", "standard_3_neck", True),
}
A80_ALARM_ACTIONS: Final[tuple[Wake, ...]] = (
    "flat", "anti_snore", "zero_g", "memory_1", "memory_2",
)
A80_ALARM_DELAY_MS: Final = 1000
A80_STOP: Final = codec.frame(0x27, BILATERAL)
A80: Final = JiecangProfile(
    key="progressive_sleep",
    execution=STREAM_HOLD,
    fixed_rate=True,
    layouts={"standard_2": ("back", "legs"), "standard_3_neck": ("back", "legs", "head")},
    transports=("g3", "g1"),
    hold=Hold(repeat_ms=200, releases=((0, A80_STOP),)),
    recall=Tap(),
    memory_save=Tap(),
    memory_slots=2,
    memory_payload=BILATERAL,
    massage_levels=(0, 2, 3, 4),
    bootstrap=((600, QUERY_LIGHT), (600, codec.query(b"\x08\x00"))),
)
