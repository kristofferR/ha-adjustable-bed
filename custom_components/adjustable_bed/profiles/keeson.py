"""Profiles over the Keeson codec.

Each ``keeson`` protocol variant is a profile here, and so are the routes a
device name or service resolves inside a variant (KSBT03C, Purple Premium Plus,
Sleep Harmony base-i5, the Adjustable Lite KSBT03C remote, and the BetterLiving
and CB1322 auto-detected tables). The keeson_layout_app
app bed types (Tempur Curve, Q-Plus, Serta MP Remote and the other
``APP_LAYOUTS`` apps) are ``AppProfile`` layouts, driven by ``beds/keeson/layout_app.py``;
Ergomotion 4.0 is one too, with its product catalog in ``beds/ergomotion4/profiles.py``.

App profiles take their words and timing from their accepted APK Protocol Audit
reports; the other routes keep the frames and timing of the pre-v5 controller.
Timing is per profile and never shared.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Final, Literal

from ..alarm_table import AlarmTableScheduleSpec
from ..codec import keeson as codec
from ..codec.keeson import ByteOrder, Carrier, Side, TransportKey
from ..const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_NOTIFY_SERVICE_UUID,
    KEESON_BASE_SERVICE_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
    KEESON_VARIANT_ERGOMOTION_SYNC_MANCINI,
    KEESON_VARIANT_ERGOMOTION_SYNC_RIO_6,
)
from ..execution import NO_EXECUTION_CAPABILITIES, STREAM_HOLD, ExecutionCapabilities
from . import betterliving2 as betterliving2_app
from . import comfortbase as comfortbase_app

Preset = Literal["flat", "zero_g", "lounge", "reading", "tv", "anti_snore"]
Massage = Literal["step", "absolute", "zone_steps", "zone_keys", "zone_keys_only", "none"]
"""``zone_steps``: head and foot + and - with the timer; ``zone_keys``: one key each for
all zones, head, foot and the timer."""
Lights = Literal["toggle", "discrete"]
Step = tuple[int, int | bytes]
"""Wait in ms after the previous write, then a word (in the profile's carrier) or literal frame."""


PRESET_NAMES: Final[Mapping[str, str]] = {
    "flat": "Flat",
    "zero_g": "Zero G",
    "lounge": "Lounge",
    "reading": "Reading",
    "tv": "TV",
    "anti_snore": "Anti-snore",
}


class KeesonCommands:
    """Keeson base key words. Presets and memory differ per app; see each profile."""

    PRESET_FLAT = 0x8000000
    PRESET_ZERO_G = 0x1000
    PRESET_MEMORY_1 = 0x2000  # KSBT "Read", Lounge
    PRESET_MEMORY_2 = 0x4000  # KSBT "TV"
    PRESET_MEMORY_3 = 0x8000  # KSBT anti-snore
    PRESET_MEMORY_4 = 0x10000  # KSBT "M"
    PRESET_LOUNGE = PRESET_MEMORY_1
    PRESET_TV = PRESET_MEMORY_2
    PRESET_ANTI_SNORE = PRESET_MEMORY_3

    MOTOR_HEAD_UP = codec.HEAD_UP
    MOTOR_HEAD_DOWN = codec.HEAD_DOWN
    MOTOR_FEET_UP = codec.FOOT_UP
    MOTOR_FEET_DOWN = codec.FOOT_DOWN
    MOTOR_TILT_UP = codec.TILT_UP
    MOTOR_TILT_DOWN = codec.TILT_DOWN
    MOTOR_LUMBAR_UP = codec.LUMBAR_UP
    MOTOR_LUMBAR_DOWN = codec.LUMBAR_DOWN

    MASSAGE_HEAD_UP = 0x800
    MASSAGE_HEAD_DOWN = 0x800000
    MASSAGE_FOOT_UP = 0x400
    MASSAGE_FOOT_DOWN = 0x1000000
    MASSAGE_STEP = 0x100
    MASSAGE_TIMER_STEP = 0x200
    # BaseI4/I5 wave and intensity keys, confirmed on GlideAway ComfortBase Odessa.
    MASSAGE_WAVE_STEP = 0x10000000
    MASSAGE_WAVE_PREVIOUS = 0x4000000
    MASSAGE_INTENSITY_1 = 0x80000
    MASSAGE_INTENSITY_2 = 0x100000
    MASSAGE_INTENSITY_3 = 0x200000
    # Sleep Harmony all-zone massage stop.
    MASSAGE_ALL_STOP = 0x2000000

    TOGGLE_SAFETY_LIGHTS = 0x20000
    TOGGLE_LIGHTS = TOGGLE_SAFETY_LIGHTS


class SinoCommands:
    """Sino (Dynasty, BetterLiving) words: discrete lights, absolute massage levels."""

    LIGHT_ON = 0x31000001
    LIGHT_OFF = 0x31000000
    MASSAGE_HEAD_INTENSITY_BASE = 0x10000010  # + level 0..10
    MASSAGE_FOOT_INTENSITY_BASE = 0x11000010  # + level 0..10
    MASSAGE_HEAD_WAVE_BASE = 0x10000020  # + pattern 1..10


@dataclass(frozen=True, kw_only=True)
class Release:
    """Cleanup after a hold, an explicit stop or (with ``after_tap``) a one-shot action."""

    steps: tuple[Step, ...] = ((0, codec.RELEASE),)
    on_stop: bool = True
    """An explicit stop sends the steps without their waits; otherwise it sends nothing."""
    after_tap: bool = False
    guarded: bool = False
    """Touch-up release: STOP ends the wait early and cancellation cannot suppress the write."""


@dataclass(frozen=True, kw_only=True)
class MemorySave:
    words: Mapping[int, int]
    repeats: int = 1
    repeat_ms: int = 100
    wait_first: bool = False
    """Wait before every write instead of between writes."""
    release: bool = False


_EMPTY: Final[Mapping[int, int]] = MappingProxyType({})


@dataclass(frozen=True, kw_only=True)
class KeesonProfile:
    key: str
    execution: ExecutionCapabilities = NO_EXECUTION_CAPABILITIES
    """Held and concurrent execution this app is proven to support."""
    carrier: Carrier = "k1"
    header: int = 0xE5
    order: ByteOrder = "little"
    side: int | None = None
    """Side byte of the nine-byte K1 frame."""
    single_side: bool = False
    """Left/Right side frames (``codec.side_frame``) are proven for this route."""
    split_sides: Mapping[str, int] = MappingProxyType({})
    """Selector bytes of an A/B split-bed choice; a side sends the nine-byte E6 frame.

    The A/B labels are the app's own and establish no Left/Right orientation.
    """
    transport: TransportKey = "base"
    notify: TransportKey = "base"
    fixed_write: bool = False
    """The app writes only to the transport's write role, with no fallback search."""
    no_response: bool = False
    """Android's default write type: without response when the characteristic offers it."""
    hold: tuple[int, int] | None
    """App hold cadence (writes, interval ms) for the stored default; ``None`` keeps it."""
    three_motor_hold: tuple[int, int] | None = None
    refresh_ms: int | None = None
    """Fixed held-key refresh interval of an app controller, whatever the configured cadence."""
    release: Release = Release()
    preset_stop_ms: int | None = None
    """App motor refresh interval for stopping a self-running preset with a tap."""
    tap_wait_ms: int = 0
    """The app sleeps this long before every one-shot write."""
    presets: Mapping[Preset, int] = MappingProxyType({})
    """Words the preset actions send."""
    unlisted_presets: frozenset[Preset] = frozenset()
    """Presets the actions send but no entity exposes."""
    memory: Mapping[int, int] = _EMPTY
    """Recall words by slot."""
    memory_slots: int = 0
    memory_save: MemorySave | None = None
    lights: Lights | None = "toggle"
    lights_listed: bool = True
    massage: Massage = "step"
    massage_off: int | None = None
    massage_off_release: bool = True
    """Whether the massage-off write is followed by the profile's tap release."""
    wave_controls: bool = False
    tilt: bool = True
    lumbar: bool = True
    keeson_motor_names: bool = True
    """Head, tilt and feet motors are labelled back, head and legs."""
    position_feedback: bool = False
    status_poll_ms: int | None = None
    status_timer: bool = False
    status_reply_bytes: int | None = None
    """The only status reply length the app reads; None reads any over 12 bytes."""
    held_controls: Mapping[str, tuple[int, bool]] = MappingProxyType({})
    """App controls by name: (word, refreshed while held)."""
    motion_light: bool = False
    """Purple Premium Plus motion-detection light and its duration, offered once
    the firmware reply reports at least ``MOTION_LIGHT_MIN_VERSION``."""


K = KeesonCommands
_BASE_PRESETS: Final[Mapping[Preset, int]] = {"flat": K.PRESET_FLAT, "zero_g": K.PRESET_ZERO_G}
_KSBT_PRESETS: Final[Mapping[Preset, int]] = {
    **_BASE_PRESETS,
    "lounge": K.PRESET_LOUNGE,
    "tv": K.PRESET_TV,
    "anti_snore": K.PRESET_ANTI_SNORE,
}
_TV_UNLISTED: Final[Mapping[Preset, int]] = {**_BASE_PRESETS, "tv": K.PRESET_TV}
_GENERIC_MEMORY: Final[Mapping[int, int]] = {
    1: K.PRESET_MEMORY_1,
    2: K.PRESET_MEMORY_2,
    3: K.PRESET_MEMORY_3,
    4: K.PRESET_MEMORY_4,
}
_KSBT_MEMORY: Final[Mapping[int, int]] = {
    1: K.PRESET_MEMORY_1,
    2: K.PRESET_MEMORY_2,
    3: K.PRESET_MEMORY_4,
}

# Ergomotion 4.0 3.7 (com.sfd.hump) proves the P1 Left/Right frames that BASE and
# ERGOMOTION send for a split base on one address; the auto-detected tables do not.
BASE: Final = KeesonProfile(
    key="base",
    single_side=True,
    hold=(3, 400),
    preset_stop_ms=400,
    presets={**_BASE_PRESETS},
    memory=_GENERIC_MEMORY,
    memory_slots=4,
    wave_controls=True,
)
ERGOMOTION: Final = KeesonProfile(
    key="ergomotion",
    execution=STREAM_HOLD,
    single_side=True,
    hold=(10, 100),
    presets=_KSBT_PRESETS,
    memory=_GENERIC_MEMORY,
    memory_slots=4,
    position_feedback=True,
)
OKIN: Final = KeesonProfile(
    key="okin",
    header=0xE6,
    hold=(10, 100),
    three_motor_hold=(5, 200),
    presets=_TV_UNLISTED,
    unlisted_presets=frozenset({"tv"}),
    memory=_GENERIC_MEMORY,
    memory_slots=4,
)
# BetterLiving CB1322 boxes (com.betterliving.bed): OKIN frames with their own memory words.
_CB1322_MEMORY: Final[Mapping[int, int]] = {1: 0x10000, 2: 0x40000}
CB1322: Final = replace(
    OKIN,
    key="cb1322",
    memory=_CB1322_MEMORY,
    memory_slots=2,
    memory_save=MemorySave(words=_CB1322_MEMORY, repeats=30, repeat_ms=100),
)
SINO: Final = KeesonProfile(
    key="sino",
    order="big",
    hold=(10, 100),
    three_motor_hold=(5, 200),
    presets=_TV_UNLISTED,
    unlisted_presets=frozenset({"tv"}),
    memory=_GENERIC_MEMORY,
    memory_slots=4,
    lights="discrete",
    massage="absolute",
    keeson_motor_names=False,
)
# BetterLiving BED_DEFAULT (com.betterliving.bed) presets on the Sino frame.
BETTERLIVING: Final = replace(
    SINO,
    key="betterliving",
    presets={
        "flat": 0x01000002,
        "zero_g": 0x01000001,
        "anti_snore": 0x01000004,
        "tv": K.PRESET_TV,
    },
    memory={1: 0x01000008, 2: 0x01000009},
    memory_slots=2,
    memory_save=MemorySave(words={1: 0x20000008, 2: 0x20000009}),
)
JSON: Final = KeesonProfile(
    key="json",
    carrier="json",
    transport="json",
    notify="json",
    hold=(10, 100),
    presets=_KSBT_PRESETS,
    memory=_GENERIC_MEMORY,
    memory_slots=4,
    keeson_motor_names=False,
)
# Direct P2 remotes stop by ending the refresh; the SFD apps then poll status three times.
KSBT: Final = KeesonProfile(
    key="ksbt",
    execution=STREAM_HOLD,
    carrier="p2",
    transport="ksbt",
    hold=(10, 100),
    release=Release(steps=((300, codec.STATUS_QUERY),) * 3, on_stop=False),
    presets=_KSBT_PRESETS,
    memory=_KSBT_MEMORY,
    memory_slots=3,
)
# Ergomotion Sync: KSBT03C boxes have no tilt motor and no release write.
KSBT03C: Final = replace(
    KSBT,
    key="ksbt03c",
    execution=STREAM_HOLD,
    hold=(4, 300),
    release=Release(steps=()),
    no_response=True,
    tilt=False,
)
KSBT_CR: Final = KeesonProfile(
    key="ksbt_cr",
    carrier="p2_side",
    transport="ksbt",
    hold=(4, 300),
    presets=_KSBT_PRESETS,
    memory=_GENERIC_MEMORY,
    memory_slots=2,
)
KSBT04C: Final = KeesonProfile(
    key="ksbt04c",
    carrier="p2_checked",
    transport="ksbt",
    hold=(4, 300),
    presets=_KSBT_PRESETS,
    memory=_KSBT_MEMORY,
    memory_slots=3,
    lights=None,
)
# Ergomotion Sync 1.0.5 (cn.com.mancini), Mancini and Rio 6.0 remotes A/C.
# The shared KSBT04C name does not distinguish this from the checksum profile.
ERGOMOTION_SYNC_MANCINI: Final = replace(
    KSBT03C,
    key=KEESON_VARIANT_ERGOMOTION_SYNC_MANCINI,
    preset_stop_ms=300,
    tilt=True,
    fixed_write=True,
    presets=_BASE_PRESETS,
    memory={1: K.PRESET_MEMORY_4, 2: K.PRESET_MEMORY_1, 3: K.PRESET_MEMORY_2},
    massage="zone_keys_only",
)
ERGOMOTION_SYNC_RIO_6: Final = replace(
    ERGOMOTION_SYNC_MANCINI,
    key=KEESON_VARIANT_ERGOMOTION_SYNC_RIO_6,
    presets={**_BASE_PRESETS, "anti_snore": K.PRESET_ANTI_SNORE},
)
# Sleep Harmony (com.keeson.ssbaudio) labels Reading/TV/Snore as M1/M2/M3.
SLEEP_HARMONY: Final = replace(
    KSBT04C,
    key="sleep_harmony",
    preset_stop_ms=300,
    release=Release(steps=((200, codec.RELEASE),), after_tap=True),
    memory={1: K.PRESET_MEMORY_1, 2: K.PRESET_MEMORY_2, 3: K.PRESET_MEMORY_3},
    massage_off=K.MASSAGE_ALL_STOP,
)
SLEEP_HARMONY_BASE_I5: Final = replace(
    SLEEP_HARMONY, key="sleep_harmony_base_i5", carrier="k1", header=0xE6, side=0, transport="base"
)
_PURPLE_RELEASE: Final = Release(steps=((0, codec.p2(codec.RELEASE, "p2_padded")),))
_PURPLE_MEMORY: Final[Mapping[int, int]] = {1: K.PRESET_MEMORY_4, 2: K.PRESET_MEMORY_2}
_PURPLE_SAVE: Final = MemorySave(words=_PURPLE_MEMORY, repeats=26, repeat_ms=200, wait_first=True)
PURPLE: Final = KeesonProfile(
    key="purple",
    preset_stop_ms=100,
    hold=(10, 100),
    release=_PURPLE_RELEASE,
    presets={**_BASE_PRESETS, "lounge": K.PRESET_LOUNGE, "anti_snore": K.PRESET_ANTI_SNORE},
    memory=_PURPLE_MEMORY,
    memory_slots=2,
    memory_save=replace(_PURPLE_SAVE, release=True),
    lights_listed=False,
)
_PURPLE_PLUS_MEMORY: Final[Mapping[int, int]] = {
    1: K.PRESET_MEMORY_4,
    2: K.PRESET_MEMORY_1,
    3: K.PRESET_MEMORY_2,
}
PURPLE_PLUS: Final = replace(
    PURPLE,
    key="purple_plus",
    carrier="p2_padded",
    transport="ksbt",
    presets={**_BASE_PRESETS, "anti_snore": K.PRESET_ANTI_SNORE},
    memory=_PURPLE_PLUS_MEMORY,
    memory_slots=3,
    memory_save=replace(_PURPLE_SAVE, words=_PURPLE_PLUS_MEMORY, release=True),
    lights_listed=True,
    notify="ksbt",
    # The massage page's Stop writes the Sleep Harmony all-zone stop word, alone.
    massage_off=K.MASSAGE_ALL_STOP,
    massage_off_release=False,
    motion_light=True,
)

# The explicit Smart Base app layouts use the traced v26 routes. Keep the
# legacy automatic layout's movement, accessory keys and saved entry behavior.
PURPLE_PREMIUM: Final = replace(
    PURPLE,
    key="purple_premium",
    fixed_write=True,
    preset_stop_ms=None,
    execution=STREAM_HOLD,
    tilt=False,
    lumbar=False,
    lights=None,
    massage="none",
    memory_save=_PURPLE_SAVE,
)
PURPLE_PREMIUM_PLUS: Final = replace(
    PURPLE_PLUS,
    key="purple_premium_plus",
    fixed_write=True,
    preset_stop_ms=None,
    execution=STREAM_HOLD,
    massage="none",
    memory_save=replace(_PURPLE_SAVE, words=_PURPLE_PLUS_MEMORY),
)
# The app hides the motion light below this firmware version (``A5 0C`` offset 11).
MOTION_LIGHT_MIN_VERSION: Final = 121
# Its duration row needs a hardware version above 111 (SettingFragment).
MOTION_LIGHT_TIMER_MIN_VERSION: Final = 112
# The duration picker offers 0.5 to 10 minutes in half-minute steps.
MOTION_LIGHT_HALF_MINUTES: Final = range(1, 21)
# Adjustable Lite 1.0.2 (com.keeson.adjustablelite): MI/MII/MIII labels; release only
# cancels the 300 ms refresh; both remotes poll 00 B0 every 500 ms.
ADJUSTABLE_LITE: Final = KeesonProfile(
    key="adjustable_lite",
    preset_stop_ms=300,
    execution=STREAM_HOLD,
    carrier="p2",
    transport="ksbt",
    notify="ksbt",
    fixed_write=True,
    no_response=True,
    hold=(4, 300),
    release=Release(steps=()),
    presets={**_BASE_PRESETS},
    memory={1: K.PRESET_MEMORY_4, 2: K.PRESET_MEMORY_1, 3: K.PRESET_MEMORY_2},
    memory_slots=3,
    massage="none",
    tilt=False,
    lumbar=False,
    status_poll_ms=500,
)
ADJUSTABLE_LITE_KSBT03C: Final = replace(
    ADJUSTABLE_LITE,
    key="adjustable_lite_ksbt03c",
    execution=STREAM_HOLD,
    presets={**_BASE_PRESETS, "anti_snore": K.PRESET_ANTI_SNORE},
    massage="zone_steps",
    status_timer=True,
)
# Member's Mark Base Remote 1.0.9 (com.sfd.mm): its MMKDT remote style drives KSBT03C
# boxes. Back, legs and head tilt, no lumbar; I and II recall memory. Holds refresh
# every 400 ms and release only ends the refresh; a separate 00 B0 poll runs every
# 400 ms while connected and lights the 10/20/30 timer from 16-byte replies.
MMKDT: Final = KeesonProfile(
    key="mmkdt",
    preset_stop_ms=400,
    execution=STREAM_HOLD,
    carrier="p2",
    transport="ksbt",
    notify="ksbt",
    fixed_write=True,
    no_response=True,
    hold=(3, 400),
    release=Release(steps=()),
    presets={**_BASE_PRESETS, "anti_snore": K.PRESET_ANTI_SNORE},
    memory={1: K.PRESET_MEMORY_1, 2: K.PRESET_MEMORY_2},
    memory_slots=2,
    lights=None,
    massage="zone_keys",
    lumbar=False,
    status_poll_ms=400,
    status_timer=True,
    status_reply_bytes=16,
)
# JD Jingzao 3.0.6 (20): both Bluetooth layouts bind the same four motor
# gestures and five presets. Plus massage and the status query are separate.
JD_JINGZAO_NORMAL: Final = "103"
JD_JINGZAO_PLUS: Final = "104"
JD_JINGZAO_LAYOUTS: Final[Mapping[str, str]] = MappingProxyType({
    JD_JINGZAO_NORMAL: "Normal (好眠系列2.0)",
    JD_JINGZAO_PLUS: "Plus (优享系列2.0)",
})


def jd_jingzao_layout_for_name(name: str | None) -> str | None:
    """Resolve the two Bluetooth names the JD Jingzao setup scanner accepts."""
    prefix = (name or "").upper()
    if prefix.startswith("KSBT01C0"):
        return JD_JINGZAO_NORMAL
    if prefix.startswith("KSBT03CA"):
        return JD_JINGZAO_PLUS
    return None


JD_JINGZAO_STRETCH: Final = 0x00040000
JD_JINGZAO_STRETCH_S: Final = 600.0
JD_JINGZAO_PLUS_MASSAGE: Final = (
    ("massage_head_cycle", "Cycle head massage level", K.MASSAGE_HEAD_UP),
    ("massage_foot_cycle", "Cycle foot massage level", K.MASSAGE_FOOT_UP),
    ("massage_timer_cycle", "Cycle massage timer", K.MASSAGE_TIMER_STEP),
)
JD_JINGZAO_STATUS_POLL_MS: Final = 1000
JD_JINGZAO: Final = KeesonProfile(
    key="jd_jingzao",
    execution=STREAM_HOLD,
    carrier="p2_padded",
    transport="ksbt",
    notify="ksbt",
    fixed_write=True,
    hold=(1, 100),
    refresh_ms=100,
    preset_stop_ms=100,
    release=Release(guarded=True),
    presets={**_BASE_PRESETS, "anti_snore": K.PRESET_ANTI_SNORE, "tv": K.PRESET_TV},
    held_controls=MappingProxyType({
        "head_up": (K.MOTOR_HEAD_UP, True),
        "head_down": (K.MOTOR_HEAD_DOWN, True),
        "feet_up": (K.MOTOR_FEET_UP, True),
        "feet_down": (K.MOTOR_FEET_DOWN, True),
    }),
    lights=None,
    massage="none",
    tilt=False,
    lumbar=False,
)
# Restonic BT Remote 1.2.0 (com.keeson.restonicBT): holds refresh every 100 ms; touch-up
# writes one zero frame 100 ms later. Remote A holds Zero G; remote B taps it, and adds
# the combined back glyphs, the bulb and ZZZ (whose effect the app does not prove).
_RESTONIC_COMMON: Final[dict[str, tuple[int, bool]]] = {
    "head_up": (K.MOTOR_HEAD_UP, True),
    "head_down": (K.MOTOR_HEAD_DOWN, True),
    "feet_up": (K.MOTOR_FEET_UP, True),
    "feet_down": (K.MOTOR_FEET_DOWN, True),
    "flat": (K.PRESET_FLAT, False),
}
RESTONIC_A_CONTROLS: Final[Mapping[str, tuple[int, bool]]] = MappingProxyType(
    {**_RESTONIC_COMMON, "zero_g": (K.PRESET_ZERO_G, True)}
)
RESTONIC_B_CONTROLS: Final[Mapping[str, tuple[int, bool]]] = MappingProxyType(
    {
        **_RESTONIC_COMMON,
        "back_legs_up": (K.MOTOR_HEAD_UP | K.MOTOR_FEET_UP, True),
        "back_legs_down": (K.MOTOR_HEAD_DOWN | K.MOTOR_FEET_DOWN, True),
        "zero_g": (K.PRESET_ZERO_G, False),
        "light": (K.TOGGLE_SAFETY_LIGHTS, False),
        "zzz": (K.PRESET_ANTI_SNORE, False),
    }
)
RESTONIC_A: Final = KeesonProfile(
    key="restonic_a",
    preset_stop_ms=100,
    execution=STREAM_HOLD,
    fixed_write=True,
    no_response=True,
    hold=(10, 100),
    release=Release(steps=((100, codec.RELEASE),), after_tap=True, guarded=True),
    presets={**_BASE_PRESETS},
    lights=None,
    massage="none",
    tilt=False,
    lumbar=False,
    held_controls=RESTONIC_A_CONTROLS,
)
RESTONIC_B: Final = replace(
    RESTONIC_A,
    key="restonic_b",
    execution=STREAM_HOLD,
    lights="toggle",
    held_controls=RESTONIC_B_CONTROLS,
)
# INNOVA 2.0 (com.ore.sfm): holds every 100 ms, touch-up zero key 100 ms later, and
# sendSingleMessage sleeps 100 ms before every one-shot write. Keys live in beds/innova.py.
INNOVA: Final = KeesonProfile(
    key="innova",
    execution=STREAM_HOLD,
    fixed_write=True,
    hold=(10, 100),
    refresh_ms=100,
    release=Release(steps=((100, codec.RELEASE),), guarded=True),
    tap_wait_ms=100,
    presets={**_BASE_PRESETS},
    # Memory A/B stream while held.
    memory={1: K.PRESET_MEMORY_1, 2: K.PRESET_MEMORY_2},
    memory_slots=2,
)
# Okin apps (beds/keeson/okin_apps.py): big-endian E5 frames, holds every 100 ms.
SIMON_LI: Final = KeesonProfile(
    key="simon_li",
    execution=STREAM_HOLD,
    order="big",
    fixed_write=True,
    hold=None,
    refresh_ms=100,
    release=Release(steps=((10, codec.RELEASE),), guarded=True),
)
OKIN_SEATING: Final = KeesonProfile(
    key="okin_seating",
    execution=STREAM_HOLD,
    order="big",
    fixed_write=True,
    hold=None,
    refresh_ms=100,
    release=Release(steps=((10, codec.RELEASE),), guarded=True),
)
HEAL_EVERY_NIGHT: Final = KeesonProfile(
    key="heal_every_night",
    execution=STREAM_HOLD,
    order="big",
    fixed_write=True,
    hold=None,
    refresh_ms=100,
    release=Release(steps=((100, codec.RELEASE),), guarded=True),
)
# ORE comfort-bed apps (beds/ore_comfort_bed.py). Each accepted report independently
# proves the same frames and timing: holds every 100 ms after each write, and a
# 100 ms sleep before every one-shot write, the zero word included.
_ORE: Final = KeesonProfile(
    key="ore",
    order="big",
    fixed_write=True,
    hold=None,
    refresh_ms=100,
    release=Release(steps=((100, codec.RELEASE),)),
    tap_wait_ms=100,
)
COMFORTFURNITURE: Final = replace(_ORE, key="comfortfurniture", execution=STREAM_HOLD)
OKIN_COMFORT_BED: Final = replace(_ORE, key="okin_comfort_bed", execution=STREAM_HOLD)
ORE_ULTRAMATIC: Final = replace(_ORE, key="ore_ultramatic", execution=STREAM_HOLD)
LEVA_SLEEP: Final = replace(_ORE, key="leva_sleep", execution=STREAM_HOLD)
AMERICANSTAR: Final = replace(_ORE, key="americanstar", execution=STREAM_HOLD)
AVANTI_BASES: Final = replace(_ORE, key="avanti_bases", execution=STREAM_HOLD)
BEDSENSE_BASES: Final = replace(_ORE, key="bedsense_bases", execution=STREAM_HOLD)
DYNASTY_BASES: Final = replace(_ORE, key="dynasty_bases", execution=STREAM_HOLD)
MAXCOIL_UNA: Final = replace(_ORE, key="maxcoil_una", execution=STREAM_HOLD)
SIALIY: Final = replace(_ORE, key="sialiy", execution=STREAM_HOLD)
# 芝华仕 1.0 (1): single writes go out at once, and a release is two zero words and a
# third 100 ms later.
CHEERS_REMOTE: Final = replace(
    _ORE, key="cheers_remote", execution=STREAM_HOLD, tap_wait_ms=0,
    release=Release(steps=((0, codec.RELEASE), (0, codec.RELEASE), (100, codec.RELEASE))),
)
# Bed types whose controllers keep their key tables, sessions and timing, over the
# nine-byte E6 frame. Only the frame is profile data here.
_E6: Final = KeesonProfile(key="e6", header=0xE6, side=0, hold=None)
GLIDEAWAY_MOTION: Final = replace(_E6, key="glideaway_motion", execution=STREAM_HOLD)
MALOUF_LEGACY_OKIN: Final = replace(_E6, key="malouf_legacy_okin", execution=STREAM_HOLD)
SLEEPYS_BOX15: Final = replace(_E6, key="sleepys_box15")
SCOTT_LIVING: Final = replace(
    _E6, key="scott_living", side=1, execution=STREAM_HOLD,
    release=Release(steps=(), on_stop=False),
)
# AdjustaMattress 1.6.0: model P1 sends E6 frames, P2 big-endian E5 frames.
ADJUSTAMATTRESS: Final = replace(_E6, key="adjustamattress", execution=STREAM_HOLD)
ADJUSTAMATTRESS_P2: Final = KeesonProfile(
    key="adjustamattress_p2", execution=STREAM_HOLD, order="big", hold=None
)
# Split-bed A/B selection of the Rondure app: Both is the E5 frame.
_AB_SIDES: Final[Mapping[str, int]] = MappingProxyType({"side_a": 0x01, "side_b": 0x02})
RONDURE: Final = KeesonProfile(key="rondure", hold=None, split_sides=_AB_SIDES)
# com.keeson.coolbase 1.0.0
COOLBASE: Final = KeesonProfile(key="coolbase", execution=STREAM_HOLD, hold=None)
# BF and Cherish (beds/bf_cherish/controller.py), Comfort Enhancements: big-endian E5 frames.
BF: Final = KeesonProfile(key="bf", execution=STREAM_HOLD, order="big", hold=None)
CHERISH: Final = KeesonProfile(key="cherish", execution=STREAM_HOLD, order="big", hold=None)
OKIMATTMOTION_REFRESH_MS: Final = 100
OKIMATTMOTION: Final = KeesonProfile(
    key="okimattmotion", execution=STREAM_HOLD, order="big", fixed_write=True,
    hold=(10, OKIMATTMOTION_REFRESH_MS), refresh_ms=OKIMATTMOTION_REFRESH_MS,
    release=Release(steps=((0, codec.RELEASE), (0, codec.RELEASE))),
)
COMFORT_ENHANCEMENTS: Final = KeesonProfile(
    key="comfort_enhancements", execution=STREAM_HOLD, order="big", hold=None
)
# com.ore.yorkfeng.comfortbaseble2 1.1.2 (6). Product layouts live
# in comfortbase.py; neither product nor Memory A/B is a wire-side selector.
COMFORTBASE: Final = KeesonProfile(
    key="comfortbase", execution=STREAM_HOLD, header=0xE6, side=0,
    hold=(10, comfortbase_app.REFRESH_MS), refresh_ms=comfortbase_app.REFRESH_MS, fixed_write=True,
    preset_stop_ms=comfortbase_app.REFRESH_MS,
    release=Release(guarded=True),
    presets=comfortbase_app.PRESETS,
    memory=comfortbase_app.MEMORY, memory_slots=2,
    memory_save=MemorySave(words=comfortbase_app.MEMORY),
    massage="none", tilt=False, lumbar=False,
)

# OkinComfortBed II 2.0.2 (9). Each variant is independently frozen.
JALON_13: Final = KeesonProfile(
    key="jalon_13", execution=STREAM_HOLD, header=0xE6, side=0,
    release=Release(steps=((0, 0), (300, 0))),
    fixed_write=True, hold=(10, 300), refresh_ms=300, preset_stop_ms=300,
    presets={"flat": 0x08000000, "zero_g": 0x1000, "lounge": 0x2000,
             "tv": 0x4000, "anti_snore": 0x8000},
    memory={1: 0x10000, 2: 0x40000}, memory_slots=2,
    memory_save=MemorySave(words={1: 0x10000, 2: 0x40000}, repeats=20, repeat_ms=300),
    massage="none", keeson_motor_names=False,
)
JALON_15: Final = replace(JALON_13, key="jalon_15", execution=STREAM_HOLD, no_response=True)
JALON_24: Final = replace(
    JALON_13, key="jalon_24", execution=STREAM_HOLD, carrier="p2_side", transport="ksbt", notify="ksbt",
    no_response=True,
)

# com.ore.jalon.neworebeding_android 1.4 (4): model byte 0, never a side selector.
JALON_BED: Final = KeesonProfile(
    key="jalon_bed", header=0xE6, side=0, fixed_write=True,
    execution=STREAM_HOLD, hold=(10, 100), refresh_ms=100,
    release=Release(steps=((0, 0), (0, 0), (0, 0))),
    presets={"flat": 0x08000000, "zero_g": 0x1000, "lounge": 0x2000,
             "tv": 0x4000, "anti_snore": 0x8000},
    memory={1: 0x10000, 2: 0x40000}, memory_slots=2,
)

# Ortho Falcon 1.0 (1). The trailing zero is a fixed model byte.
ORTHO_FALCON: Final = KeesonProfile(
    key="ortho_falcon", header=0xE6, side=0, fixed_write=True,
    execution=STREAM_HOLD, hold=(10, 100), refresh_ms=100,
    release=Release(steps=((0, codec.RELEASE), (0, codec.RELEASE))),
    presets={"flat": 0x08000000, "zero_g": 0x1000, "reading": 0x2000, "anti_snore": 0x8000},
    memory={1: 0x10000, 2: 0x40000}, memory_slots=2,
    massage="zone_steps", tilt=False, keeson_motor_names=False,
)

# Ortho Falcon 1.0.2 (3) maps its two memory buttons to different words.
ORTHO_FALCON_102: Final = replace(
    ORTHO_FALCON, key="ortho_falcon_102", memory={1: 0x4000, 2: 0x10000},
)

# Ortho Titan 1.0.2 (4) shares the newer memory words and uses two axes.
ORTHO_TITAN: Final = replace(
    ORTHO_FALCON_102, key="ortho_titan", lumbar=False,
)

# Ortho Titan 1.0 (1), com.ore.jalon.otromattresss2motor, has its own slot words.
ORTHO_TITAN_10: Final = replace(
    ORTHO_TITAN, key="ortho_titan_10", memory={1: 0x10000, 2: 0x40000},
)

# アシステック, com.okin.yamada 1.0.1 (6). All 35 frozen
# literals match Keeson / Okin N-frame encoders. The fifth control byte is
# always zero, not a proven side selector. No lounge or second memory exists.
YAMADA_P1: Final = KeesonProfile(
    key="yamada_p1", execution=STREAM_HOLD, header=0xE6, side=0,
    fixed_write=True, hold=(4, 300), refresh_ms=300,
    release=Release(steps=((100, 0), (300, 0)), after_tap=True),
    presets={"flat": 0x08000000, "zero_g": 0x1000, "tv": 0x4000, "anti_snore": 0x8000},
    memory={1: 0x2000}, memory_slots=1,
    memory_save=MemorySave(words={1: 0x2000}),
    massage="none", tilt=False, lumbar=False, keeson_motor_names=False,
)
YAMADA_P2: Final = replace(YAMADA_P1, key="yamada_p2", carrier="p2_side", execution=STREAM_HOLD)

BETTERLIVING2: Final = {
    f"{wire.lower()}_{layout}": KeesonProfile(
        key=f"betterliving2_{wire.lower()}_{layout}",
        execution=ExecutionCapabilities(hold="stream", hold_controls=frozenset({
            "back_up", "back_down", "feet_up", "feet_down", "combined_up", "combined_down",
        })), header=0xE5 if wire == "P1" else 0xE6,
        order="big" if wire == "P1" else "little", side=0 if wire == "P2" else None,
        carrier="p2_side" if wire == "P3" else "k1",
        transport="ksbt" if wire == "P3" else "base",
        notify="ksbt" if wire == "P3" else "base", fixed_write=True,
        hold=(10, screen.refresh_ms), refresh_ms=screen.refresh_ms,
        release=Release(steps=((0, 0), (100, 0))),
        presets={"flat": betterliving2_app.PRESETS[wire]["flat"],
                 "zero_g": betterliving2_app.PRESETS[wire]["zero_g"]},
        memory={1: betterliving2_app.PRESETS[wire]["memory_1"],
                2: betterliving2_app.PRESETS[wire]["memory_2"]}, memory_slots=2,
        memory_save=MemorySave(words={1: betterliving2_app.PROGRAM[wire]["memory_1"],
                                     2: betterliving2_app.PROGRAM[wire]["memory_2"]}),
        lights="discrete" if wire == "P1" else "toggle",
        massage="none", tilt=False, lumbar=False,
    )
    for wire in ("P1", "P2", "P3") for layout, screen in betterliving2_app.LAYOUTS.items()
}

PROFILES: Final[dict[str, KeesonProfile]] = {
    profile.key: profile
    for profile in (
        JALON_13,
        JALON_15,
        JALON_24,
        BASE,
        ERGOMOTION,
        OKIN,
        CB1322,
        SINO,
        BETTERLIVING,
        JSON,
        KSBT,
        KSBT03C,
        KSBT_CR,
        KSBT04C,
        ERGOMOTION_SYNC_MANCINI,
        ERGOMOTION_SYNC_RIO_6,
        SLEEP_HARMONY,
        SLEEP_HARMONY_BASE_I5,
        PURPLE,
        PURPLE_PLUS,
        PURPLE_PREMIUM,
        PURPLE_PREMIUM_PLUS,
        ADJUSTABLE_LITE,
        ADJUSTABLE_LITE_KSBT03C,
        MMKDT,
        JD_JINGZAO,
        RESTONIC_A,
        RESTONIC_B,
        INNOVA,
        SIMON_LI,
        OKIN_SEATING,
        HEAL_EVERY_NIGHT,
        OKIN_COMFORT_BED,
        COMFORTFURNITURE,
        ORE_ULTRAMATIC,
        LEVA_SLEEP,
        AMERICANSTAR,
        AVANTI_BASES,
        BEDSENSE_BASES,
        DYNASTY_BASES,
        MAXCOIL_UNA,
        SIALIY,
        CHEERS_REMOTE,
        GLIDEAWAY_MOTION,
        MALOUF_LEGACY_OKIN,
        SLEEPYS_BOX15,
        SCOTT_LIVING,
        ADJUSTAMATTRESS,
        ADJUSTAMATTRESS_P2,
        RONDURE,
        COOLBASE,
        BF,
        CHERISH,
        OKIMATTMOTION,
        COMFORT_ENHANCEMENTS,
        COMFORTBASE,
        ORTHO_FALCON,
        ORTHO_FALCON_102,
        ORTHO_TITAN,
        ORTHO_TITAN_10,
        JALON_BED,
        YAMADA_P1,
        YAMADA_P2,
        *BETTERLIVING2.values(),
    )
}


# Keeson layout apps (beds/keeson/layout_app.py): the Tempur Curve, Q-Plus, Serta MP Remote,
# Omazz, Ergomotion, ROW Control, Ergo Slim, TEMPUR AU, Lotus Slimflex III and Emmas Remote apps,
# chosen by hand with a layout. Each accepted report proves its own key table; repeated masks are
# separate package receipts, not inferred family equivalence.


# These remotes save the current position over a favorite whose key is held for five
# seconds (Serta Motion Perfect III manual, "To program"). The apps hold exactly
# these keys and only tap Flat and Zero G. A recall ends well before that; one frame
# is enough to start it.
RECALL_LIMIT_MS: Final = 3500


@dataclass(frozen=True, slots=True)
class AppAction:
    key: str
    name: str
    mask: int
    mode: Literal["held", "single", "double", "pulse", "held_zeros", "tap_zeros"]
    status_queries_ms: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class AppRoles:
    """The (service, characteristic) pairs of an app that looks in one service for each.

    Only the write one is required; every reply channel found is read.
    """

    write: tuple[str, str]
    status: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class AppProfile:
    """One Keeson layout app layout over the K1 frame (P2 for Q-Plus MX)."""

    key: str
    """The app's bed type; it names the frozen vectors and the app's caller rules."""
    execution: ExecutionCapabilities = NO_EXECUTION_CAPABILITIES
    """Held and concurrent execution this app is proven to support."""
    app: str
    layout: str
    actions: tuple[AppAction, ...]
    alarm: AlarmTableScheduleSpec | None
    tap_preset_stop: bool = False
    recall_limit_ms: int = RECALL_LIMIT_MS
    p2_keys: frozenset[int] | None = None
    """Keys the layout's private P2 builder accepts; any other key is sent as zero."""
    rename_units: int = 14
    """UTF-16 units the rename caller accepts; 0 when the app has no name writer."""
    clock: bool = True
    clock_init_delay_ms: int | None = None
    shutdown_count: int = 0
    shutdown_delay_ms: int = 400
    shutdown_label: str = "Dismiss wake vibration"
    subscription_required: bool = True
    """False when the keys work without notifications: a refused subscription leaves them working."""
    subscribe_all_matches: bool = False
    prefer_unacknowledged_writes: bool = False
    roles: AppRoles | None = None
    """None: the last match in any service, and both characteristics are required."""
    release_waits_ms: tuple[int, ...] = (0,)
    """The wait before each zero frame of a release."""
    rename_utf8: bool = False
    """The rename caller sends the whole UTF-8 name as typed; its frame holds 15 bytes."""


APP_LAYOUTS: Final[dict[str, tuple[str, ...]]] = {
    "tempur_curve": ("standard",),
    "qplus_app": ("H", "M1", "M2", "M3", "MX"),
    "serta_mp_remote": ("standard",),
    "omazz_adjusto_iii": ("RemoteB",),
    "ergomotion_app": ("B1", "B2", "C1", "D1"),
    "row_control": ("Elevate", "Lifestyle", "Curve", "Lifestyle Plus", "Zero-G Box"),
    "ergo_slim": ("A", "B", "C"),
    "tempur_au": ("B1", "B2", "C1", "D1", "E1"),
    "lotus_slimflex": ("standard",),
    "emmas_remote": ("standard",),
    "members_mark": ("H", "M1", "M2", "M3"),
}
DEFAULT_LAYOUTS: Final[dict[str, str]] = {
    "tempur_curve": "standard",
    "qplus_app": "M2",
    "serta_mp_remote": "standard",
    "omazz_adjusto_iii": "RemoteB",
    "ergomotion_app": "B2",
    "row_control": "Elevate",
    "ergo_slim": "A",
    "tempur_au": "B2",
    "lotus_slimflex": "standard",
    "emmas_remote": "standard",
    "members_mark": "M2",
}
APP_NAMES: Final[dict[str, str]] = {
    "tempur_curve": "Tempur Curve",
    "qplus_app": "Q-Plus Adjustable Remote",
    "serta_mp_remote": "Serta MP Remote",
    "omazz_adjusto_iii": "Omazz Adjusto III",
    "ergomotion_app": "Ergomotion",
    "row_control": "ROW Control",
    "ergo_slim": "Ergo Slim",
    "tempur_au": "TEMPUR AU",
    "lotus_slimflex": "Lotus Slimflex III",
    "emmas_remote": "Emmas Remote",
    "members_mark": "Member's Mark Base Remote",
}
# Emmas Remote reads its timer from both channels with one parser.
_EMMAS_ROLES: Final = AppRoles(
    write=(KEESON_BASE_SERVICE_UUID, KEESON_BASE_WRITE_CHAR_UUID),
    status=(
        (KEESON_BASE_NOTIFY_SERVICE_UUID, KEESON_BASE_NOTIFY_CHAR_UUID),
        ("0000ff90-0000-1000-8000-00805f9b34fb", "0000ff91-0000-1000-8000-00805f9b34fb"),
    ),
)

# MX massage posts +500/+800 ms queries, then a +300/+600/+900 ms group after
# a 300 ms pause. Store both groups on one timeline.
MX_SINGLE_QUERIES_MS: Final = (500, 800)
_MX_MASSAGE_QUERIES_MS: Final = (500, 600, 800, 900, 1200)


_MEMBERS_MARK_COMMON: Final = (
    AppAction("head_up", "Head up", 0x01, "held"),
    AppAction("head_down", "Head down", 0x02, "held"),
    AppAction("foot_up", "Foot up", 0x04, "held"),
    AppAction("foot_down", "Foot down", 0x08, "held"),
    AppAction("flat", "Flat", 0x08000000, "single"),
    AppAction("zero_g", "Zero G", 0x1000, "single"),
)
_MEMBERS_MARK_ZONES: Final = (
    AppAction("head_massage", "Head massage", 0x0800, "single"),
    AppAction("foot_massage", "Foot massage", 0x0400, "single"),
)
_MEMBERS_MARK_TILT: Final = (
    AppAction("tilt_up", "Head tilt up", 0x10, "held"),
    AppAction("tilt_down", "Head tilt down", 0x20, "held"),
)
_MEMBERS_MARK_H_M1: Final = (
    *_MEMBERS_MARK_COMMON,
    *_MEMBERS_MARK_ZONES,
    AppAction("massage_off", "Massage off", 0x0100, "single"),
    AppAction("lumbar_massage", "Lumbar massage", 0x00400000, "single"),
    AppAction("light", "Light", 0x00020000, "single"),
    AppAction("position_i", "Position I", 0x8000, "held"),
    AppAction("position_ii", "Position II", 0x2000, "held"),
    AppAction("position_iii", "Position III", 0x4000, "held"),
)

_ACTIONS: Final[dict[tuple[str, str], tuple[AppAction, ...]]] = {
    ("members_mark", "H"): (
        *_MEMBERS_MARK_H_M1,
        *_MEMBERS_MARK_TILT,
        AppAction("lumbar_up", "Lumbar up", 0x40, "held"),
        AppAction("lumbar_down", "Lumbar down", 0x80, "held"),
        AppAction("pattern_1", "Massage pattern 1", 0x00100000, "single"),
        AppAction("pattern_2", "Massage pattern 2", 0x00200000, "single"),
        AppAction("pattern_3", "Massage pattern 3", 0x00080000, "single"),
    ),
    ("members_mark", "M1"): _MEMBERS_MARK_H_M1,
    ("members_mark", "M2"): (
        *_MEMBERS_MARK_COMMON,
        *_MEMBERS_MARK_TILT,
        *_MEMBERS_MARK_ZONES,
        AppAction("massage_all", "Massage all", 0x0100, "single"),
        AppAction("anti_snore", "Anti-snore", 0x8000, "single"),
        AppAction("position_i", "Position I", 0x4000, "held"),
        AppAction("position_ii", "Position II", 0x2000, "held"),
    ),
    ("members_mark", "M3"): (
        *_MEMBERS_MARK_COMMON,
        AppAction("massage_wave", "Massage wave", 0x0100, "single"),
        AppAction("memory", "Memory", 0x2000, "held"),
    ),
    ("tempur_curve", "standard"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("massage_timer", "Massage Timer", 0x200, "pulse"),
        AppAction("massage_foot_add", "Massage Foot Add", 0x400, "pulse"),
        AppAction("massage_head_add", "Massage Head Add", 0x800, "pulse"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("tv_III", "Tv Iii", 0x4000, "held"),
        AppAction("anti_snore_I", "Anti Snore I", 0x8000, "held"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
        AppAction("lounge_II", "Lounge Ii", 0x2000, "held"),
    ),
    ("omazz_adjusto_iii", "RemoteB"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("demonstration", "Demonstration", 0x40000000, "held"),
        AppAction("TV", "Tv", 0x4000, "held"),
        AppAction("music", "Music", 0x10000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("zg", "Zg", 0x1000, "single"),
        AppAction("ubb", "Ubb", 0x20000, "single"),
        AppAction("massage_head", "Massage Head", 0x800, "pulse"),
        AppAction("massage_timer", "Massage Timer", 0x200, "pulse"),
        AppAction("massage_foot", "Massage Foot", 0x400, "pulse"),
        AppAction("massage_all", "Massage All", 0x100, "pulse"),
    ),
    ("ergomotion_app", "B1"): (
        AppAction("head_up", "HeadUp", 0x1, "held"),
        AppAction("head_down", "HeadDown", 0x2, "held"),
        AppAction("foot_up", "FootUp", 0x4, "held"),
        AppAction("foot_down", "FootDown", 0x8, "held"),
        AppAction("flat", "Flat", 0x8000000, "tap_zeros"),
        AppAction("timer", "Timer", 0x200, "tap_zeros"),
        AppAction("zg", "Zg", 0x1000, "tap_zeros"),
        AppAction("masheadadd", "MasHeadAdd", 0x800, "tap_zeros"),
        AppAction("masfootadd", "MasFootAdd", 0x400, "tap_zeros"),
        AppAction("reset", "Reset", 0x8001000, "held_zeros"),
        AppAction("level", "Level", 0x100, "tap_zeros"),
        AppAction("lounge", "Lounge", 0x2000, "held_zeros"),
        AppAction("tv", "Tv", 0x4000, "held_zeros"),
    ),
    ("ergomotion_app", "B2"): (
        AppAction("head_up", "HeadUp", 0x1, "held"),
        AppAction("head_down", "HeadDown", 0x2, "held"),
        AppAction("foot_up", "FootUp", 0x4, "held"),
        AppAction("foot_down", "FootDown", 0x8, "held"),
        AppAction("flat", "Flat", 0x8000000, "tap_zeros"),
        AppAction("timer", "Timer", 0x200, "tap_zeros"),
        AppAction("zg", "Zg", 0x1000, "tap_zeros"),
        AppAction("masheadadd", "MasHeadAdd", 0x800, "tap_zeros"),
        AppAction("masfootadd", "MasFootAdd", 0x400, "tap_zeros"),
        AppAction("reset", "Reset", 0x8001000, "held_zeros"),
        AppAction("level1", "Level1", 0x80000, "tap_zeros"),
        AppAction("level2", "Level2", 0x100000, "tap_zeros"),
        AppAction("level3", "Level3", 0x200000, "tap_zeros"),
    ),
    ("ergomotion_app", "C1"): (
        AppAction("head_up", "HeadUp", 0x1, "held"),
        AppAction("head_down", "HeadDown", 0x2, "held"),
        AppAction("foot_up", "FootUp", 0x4, "held"),
        AppAction("foot_down", "FootDown", 0x8, "held"),
        AppAction("flat", "Flat", 0x8000000, "tap_zeros"),
        AppAction("timer", "Timer", 0x200, "tap_zeros"),
        AppAction("zg", "Zg", 0x1000, "tap_zeros"),
        AppAction("masheadadd", "MasHeadAdd", 0x800, "tap_zeros"),
        AppAction("masfootadd", "MasFootAdd", 0x400, "tap_zeros"),
        AppAction("reset", "Reset", 0x8001000, "held_zeros"),
        AppAction("level", "Level", 0x100, "tap_zeros"),
        AppAction("lounge", "Lounge", 0x2000, "held_zeros"),
        AppAction("tv", "Tv", 0x4000, "held_zeros"),
        AppAction("light", "Light", 0x20000, "tap_zeros"),
        AppAction("masfootmin", "MasFootMin", 0x1000000, "tap_zeros"),
        AppAction("masheadmin", "MasHeadMin", 0x800000, "tap_zeros"),
    ),
    ("ergomotion_app", "D1"): (
        AppAction("head_up", "HeadUp", 0x1, "held"),
        AppAction("head_down", "HeadDown", 0x2, "held"),
        AppAction("foot_up", "FootUp", 0x4, "held"),
        AppAction("foot_down", "FootDown", 0x8, "held"),
        AppAction("flat", "Flat", 0x8000000, "tap_zeros"),
        AppAction("timer", "Timer", 0x200, "tap_zeros"),
        AppAction("zg", "Zg", 0x1000, "tap_zeros"),
        AppAction("masheadadd", "MasHeadAdd", 0x800, "tap_zeros"),
        AppAction("masfootadd", "MasFootAdd", 0x400, "tap_zeros"),
        AppAction("reset", "Reset", 0x8001000, "held_zeros"),
        AppAction("level", "Level", 0x100, "tap_zeros"),
        AppAction("lounge", "Lounge", 0x2000, "held_zeros"),
        AppAction("tv", "Tv", 0x4000, "held_zeros"),
        AppAction("light", "Light", 0x20000, "tap_zeros"),
        AppAction("masfootmin", "MasFootMin", 0x1000000, "tap_zeros"),
        AppAction("masheadmin", "MasHeadMin", 0x800000, "tap_zeros"),
        AppAction("tiltup", "TiltUp", 0x10, "held_zeros"),
        AppAction("tiltdown", "TiltDown", 0x20, "held_zeros"),
        AppAction("lumbarup", "LumbarUp", 0x40, "held_zeros"),
        AppAction("lumbardown", "LumbarDown", 0x80, "held_zeros"),
    ),
    ("ergo_slim", "A"): (
        AppAction("reset", "Reset", 0x8001000, "held"),
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("massage_head_min", "Massage Head Min", 0x800000, "pulse"),
        AppAction("massage_foot_min", "Massage Foot Min", 0x1000000, "pulse"),
        AppAction("level", "Level", 0x2000000, "single"),
        AppAction("zero_gravity", "Zero Gravity", 0x1000, "single"),
        AppAction("flat", "Flat", 0x8000000, "pulse"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("light", "Light", 0x20000, "single"),
    ),
    ("ergo_slim", "B"): (
        AppAction("massage_head", "Massage Head", 0x800, "pulse"),
        AppAction("massage_timer", "Massage Timer", 0x200, "pulse"),
        AppAction("massage_foot", "Massage Foot", 0x400, "pulse"),
        AppAction("ubb", "Ubb", 0x20000, "single"),
        AppAction("massage_all", "Massage All", 0x100, "pulse"),
        AppAction("music", "Music", 0x10000, "held"),
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("flat", "Flat", 0x8000000, "pulse"),
        AppAction("anti_snore", "Anti Snore", 0x8000, "held"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("zero_gravity", "Zero Gravity", 0x1000, "single"),
    ),
    ("ergo_slim", "C"): (
        AppAction("massage_head", "Massage Head", 0x800, "pulse"),
        AppAction("massage_timer", "Massage Timer", 0x200, "pulse"),
        AppAction("massage_foot", "Massage Foot", 0x400, "pulse"),
        AppAction("m3_out", "M3 Out", 0x10, "held"),
        AppAction("ubb", "Ubb", 0x20000, "single"),
        AppAction("m3_in", "M3 In", 0x20, "held"),
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("zero_gravity", "Zero Gravity", 0x1000, "single"),
        AppAction("memory_4", "Memory 4", 0x8000, "held"),
        AppAction("memory_2", "Memory 2", 0x2000, "held"),
        AppAction("memory_3", "Memory 3", 0x4000, "held"),
        AppAction("flat", "Flat", 0x8000000, "pulse"),
    ),
    ("tempur_au", "B1"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("level", "Level", 0x100, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_foot_add", "Massage Foot Add", 0x400, "pulse"),
        AppAction("massage_head_add", "Massage Head Add", 0x800, "pulse"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
    ),
    ("tempur_au", "B2"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_foot_add", "Massage Foot Add", 0x400, "pulse"),
        AppAction("massage_head_add", "Massage Head Add", 0x800, "pulse"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("memory_level_1", "Memory Level 1", 0x80000, "single"),
        AppAction("memory_level_2", "Memory Level 2", 0x100000, "single"),
        AppAction("memory_level_3", "Memory Level 3", 0x200000, "single"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
    ),
    ("tempur_au", "C1"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("level", "Level", 0x100, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_foot_add", "Massage Foot Add", 0x400, "pulse"),
        AppAction("massage_head_add", "Massage Head Add", 0x800, "pulse"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("massage_head_decrease", "Massage Head Decrease", 0x800000, "pulse"),
        AppAction("massage_foot_decrease", "Massage Foot Decrease", 0x1000000, "pulse"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
    ),
    ("tempur_au", "D1"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("tilt_up", "Tilt Up", 0x10, "held"),
        AppAction("tilt_down", "Tilt Down", 0x20, "held"),
        AppAction("lumbar_up", "Lumbar Up", 0x40, "held"),
        AppAction("lumbar_down", "Lumbar Down", 0x80, "held"),
        AppAction("level", "Level", 0x100, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_foot_add", "Massage Foot Add", 0x400, "pulse"),
        AppAction("massage_head_add", "Massage Head Add", 0x800, "pulse"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("massage_head_decrease", "Massage Head Decrease", 0x800000, "pulse"),
        AppAction("massage_foot_decrease", "Massage Foot Decrease", 0x1000000, "pulse"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
    ),
    ("tempur_au", "E1"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("lumbar_up", "Lumbar Up", 0x40, "held"),
        AppAction("lumbar_down", "Lumbar Down", 0x80, "held"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_foot_add", "Massage Foot Add", 0x400, "pulse"),
        AppAction("massage_head_add", "Massage Head Add", 0x800, "pulse"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("anti_snooze", "Anti Snooze", 0x8000, "single"),
        AppAction("music", "Music", 0x10000, "single"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
    ),
    ("row_control", "Elevate"): (
        AppAction("reset", "Reset", 0x08001000, "held"),
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("anti_snore", "Anti Snore", 0x8000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_head", "Massage Head", 0x800, "pulse"),
        AppAction("massage_foot", "Massage Foot", 0x400, "pulse"),
    ),
    ("row_control", "Lifestyle"): (
        AppAction("reset", "Reset", 0x08001000, "held"),
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("anti_snore", "Anti Snore", 0x8000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_head", "Massage Head", 0x800, "pulse"),
        AppAction("massage_foot", "Massage Foot", 0x400, "pulse"),
    ),
    ("row_control", "Curve"): (
        AppAction("reset", "Reset", 0x08001000, "held"),
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("anti_snore", "Anti Snore", 0x8000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_head", "Massage Head", 0x800, "pulse"),
        AppAction("massage_foot", "Massage Foot", 0x400, "pulse"),
    ),
    ("row_control", "Lifestyle Plus"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("anti_snore", "Anti Snore", 0x8000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("lounge", "Lounge", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_head", "Massage Head", 0x800, "pulse"),
        AppAction("massage_foot", "Massage Foot", 0x400, "pulse"),
    ),
    ("row_control", "Zero-G Box"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("anti_snore", "Anti Snore", 0x8000, "held"),
        AppAction("tv", "Tv", 0x4000, "held"),
        AppAction("lounge", "Lounge", 0x10000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("timer", "Timer", 0x200, "pulse"),
        AppAction("massage_head", "Massage Head", 0x50, "held"),
        AppAction("massage_foot", "Massage Foot", 0xA0, "held"),
    ),
    ("qplus_app", "H"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("tilt_up", "Tilt Up", 0x10, "held"),
        AppAction("tilt_down", "Tilt Down", 0x20, "held"),
        AppAction("lumbar_up", "Lumbar Up", 0x40, "held"),
        AppAction("lumbar_down", "Lumbar Down", 0x80, "held"),
        AppAction("level", "Level", 0x100, "single"),
        AppAction("zero_g", "Zero_G", 0x1000, "single"),
        AppAction("read", "Read", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
        AppAction("massage_head", "Massage Head", 0x800, "single"),
        AppAction("massage_foot", "Massage Foot", 0x400, "single"),
        AppAction("music", "Music", 0x4000, "held"),
        AppAction("tv", "TV", 0x8000, "held"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("lumbar_massage", "Lumbar Massage", 0x400000, "single"),
        AppAction("massage_mode_3", "Massage Mode 3", 0x80000, "single"),
        AppAction("massage_mode_1", "Massage Mode 1", 0x100000, "single"),
        AppAction("massage_mode_2", "Massage Mode 2", 0x200000, "single"),
    ),
    ("qplus_app", "M1"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("level", "Level", 0x100, "single"),
        AppAction("zero_g", "Zero_G", 0x1000, "single"),
        AppAction("read", "Read", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
        AppAction("massage_head", "Massage Head", 0x800, "single"),
        AppAction("massage_foot", "Massage Foot", 0x400, "single"),
        AppAction("music", "Music", 0x4000, "held"),
        AppAction("tv", "TV", 0x8000, "held"),
        AppAction("light", "Light", 0x20000, "single"),
        AppAction("lumbar_massage", "Lumbar Massage", 0x400000, "single"),
    ),
    ("qplus_app", "M2"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("tilt_up", "Tilt Up", 0x10, "held"),
        AppAction("tilt_down", "Tilt Down", 0x20, "held"),
        AppAction("level", "Level", 0x100, "single"),
        AppAction("zero_g", "Zero_G", 0x1000, "single"),
        AppAction("read", "Read", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
        AppAction("massage_head", "Massage Head", 0x800, "single"),
        AppAction("massage_foot", "Massage Foot", 0x400, "single"),
        AppAction("tv", "TV", 0x4000, "held"),
        AppAction("anti_snore", "Anti-snore", 0x8000, "single"),
    ),
    ("qplus_app", "M3"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("level", "Level", 0x100, "single"),
        AppAction("zero_g", "Zero_G", 0x1000, "single"),
        AppAction("read", "Read", 0x2000, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("reset", "Reset", 0x8001000, "held"),
    ),
    ("qplus_app", "MX"): (
        AppAction("head_up", "Head Up", 0x1, "held"),
        AppAction("head_down", "Head Down", 0x2, "held"),
        AppAction("foot_up", "Foot Up", 0x4, "held"),
        AppAction("foot_down", "Foot Down", 0x8, "held"),
        AppAction("tilt_up", "Tilt Up", 0x10, "held"),
        AppAction("tilt_down", "Tilt Down", 0x20, "held"),
        AppAction("anti_snore", "Anti-snore", 0x8000, "held"),
        AppAction("mx_memory1", "MX Memory 1", 0x10000, "held"),
        AppAction("zero_g", "Zero_G", 0x1000, "single"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("light", "Light", 0x4000, "single"),
        AppAction("massage_head", "Massage head", 0x800, "single", _MX_MASSAGE_QUERIES_MS),
        AppAction("massage_foot", "Massage foot", 0x400, "single", _MX_MASSAGE_QUERIES_MS),
        AppAction("massage_timer", "Massage timer", 0x200, "single", _MX_MASSAGE_QUERIES_MS),
    ),
    ("serta_mp_remote", "standard"): (
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("foot_down", "Foot down", 0x8, "held"),
        AppAction("foot_up", "Foot up", 0x4, "held"),
        AppAction("head_down", "Head down", 0x2, "held"),
        AppAction("head_up", "Head up", 0x1, "held"),
        AppAction("level", "Massage pattern icon (btnLevel)", 0x100, "single"),
        AppAction("lounge", "Lounge preset icon", 0x2000, "held"),
        AppAction("lumbardown", "Lumbar down (unlabeled touch area)", 0x80, "held"),
        AppAction("lumbarup", "Lumbar up (unlabeled touch area)", 0x40, "held"),
        AppAction("m4", "Preset M4 icon (distinct from local memory slot 4)", 0x8000, "single"),
        AppAction("masfootadd", "Foot massage increase", 0x400, "single"),
        AppAction("masfootmin", "Foot massage decrease", 0x1000000, "single"),
        AppAction("masheadadd", "Head massage increase", 0x800, "single"),
        AppAction("masheadmin", "Head massage decrease", 0x800000, "single"),
        AppAction("reset", "RESET-labeled remote action", 0x8001000, "held"),
        AppAction("tiltdown", "Tilt down (unlabeled touch area)", 0x20, "held"),
        AppAction("tiltup", "Tilt up (unlabeled touch area)", 0x10, "held"),
        AppAction("timer", "Massage TIMER / ALL OFF", 0x200, "single"),
        AppAction("tv", "TV preset icon", 0x4000, "held"),
        AppAction("zg", "ZERO-G preset", 0x1000, "single"),
    ),
    # com.sfd.LotusRemote 1.0 (5): the taps send no zero frame.
    ("lotus_slimflex", "standard"): (
        AppAction("head_up", "Head up", 0x1, "held"),
        AppAction("head_down", "Head down", 0x2, "held"),
        AppAction("foot_up", "Foot up", 0x4, "held"),
        AppAction("foot_down", "Foot down", 0x8, "held"),
        AppAction("flat", "Flat", 0x8000000, "single"),
        AppAction("zero_g", "Zero G", 0x1000, "single"),
        AppAction("position_i", "I", 0x8000, "held"),
        AppAction("position_ii", "II", 0x2000, "held"),
        AppAction("position_iii", "III", 0x4000, "held"),
        AppAction("memory", "M", 0x10000, "held"),
        AppAction("ubb", "Light bulb", 0x20000, "single"),
        AppAction("massage_head", "Head massage", 0x800, "single"),
        AppAction("massage_foot", "Foot massage", 0x400, "single"),
        AppAction("massage_all", "Massage all", 0x100, "single"),
        AppAction("massage_timer", "Massage timer", 0x200, "single"),
    ),
    # com.sfd.emmas 1.0.1 (1) for iPhone: Flat goes out twice and sends no zero frame.
    ("emmas_remote", "standard"): (
        AppAction("head_up", "Head up", 0x1, "held"),
        AppAction("head_down", "Head down", 0x2, "held"),
        AppAction("foot_up", "Foot up", 0x4, "held"),
        AppAction("foot_down", "Foot down", 0x8, "held"),
        AppAction("flat", "Flat", 0x8000000, "double"),
    ),
}
# Q-Plus MX's sparse P2 builder.
_MX_KEYS: Final = frozenset(
    {
        *(1 << bit for bit in range(6)),
        0x100,
        0x200,
        0x400,
        0x800,
        0x1000,
        0x2000,
        0x4000,
        0x8000,
        0x10000,
        0x20000,
        0x800000,
        0x1000000,
        0x2000000,
        0x4000000,
        0x8000000,
        0x40000000,
    }
)


# Ergomotion 4.0 (com.sfd.hump 3.7). Its product catalog
# (``beds/ergomotion4/profiles.py``) supplies the actions, so the layout only names
# the selected product's style.
ERGOMOTION_4: Final = "ergomotion_4"


def ergomotion_4_profile(style: str) -> AppProfile:
    """The Ergomotion 4.0 app profile for one catalog product style."""
    return AppProfile(
        key=ERGOMOTION_4,
        execution=STREAM_HOLD,
        app="Ergomotion 4.0",
        layout=style,
        actions=(),
        alarm=AlarmTableScheduleSpec(128, 3),
        # C381: the app's one-key shutdown repeats four times, 200 ms apart.
        shutdown_count=4,
        shutdown_delay_ms=200,
    )


def app_profile(app: str, layout: str | None = None) -> AppProfile:
    """Validate a manual app/layout choice without advertisement inference."""
    layout = layout or DEFAULT_LAYOUTS[app]
    if layout not in APP_LAYOUTS[app]:
        raise ValueError(f"Unknown {APP_NAMES[app]} layout: {layout}")
    if app == "members_mark":
        return AppProfile(
            key=app,
            execution=STREAM_HOLD,
            app=APP_NAMES[app],
            layout=layout,
            actions=_ACTIONS[app, layout],
            alarm=AlarmTableScheduleSpec(
                0,
                0,
                wake_actions=(("zero_g", 0x10), ("lounge", 0x20), ("tv", 0x30)),
                order_by_time=True,
                pause_after_both=False,
            ),
            clock_init_delay_ms=2000,
            # A short recall keeps these keys out of unknown long-press behavior.
            recall_limit_ms=300,
            shutdown_count=4,
            shutdown_delay_ms=200,
            shutdown_label="Dismiss wake alarm",
            subscription_required=False,
            subscribe_all_matches=True,
            prefer_unacknowledged_writes=True,
        )
    alarm = (
        None
        if app in ("serta_mp_remote", "lotus_slimflex", "emmas_remote")
        else AlarmTableScheduleSpec(
            0 if app in ("omazz_adjusto_iii", "ergomotion_app") else 128,
            16 if app == "qplus_app" else 3,
            order_by_time=app == "qplus_app",
        )
    )
    return AppProfile(
        key=app,
        execution=STREAM_HOLD,
        app=APP_NAMES[app],
        layout=layout,
        actions=_ACTIONS[app, layout],
        alarm=alarm,
        tap_preset_stop=True,
        p2_keys=_MX_KEYS if (app, layout) == ("qplus_app", "MX") else None,
        rename_units=0
        if app == "omazz_adjusto_iii"
        else 15
        if app in ("row_control", "ergomotion_app", "emmas_remote")
        else 14,
        rename_utf8=app == "emmas_remote",
        clock=app not in ("serta_mp_remote", "qplus_app", "lotus_slimflex", "emmas_remote"),
        clock_init_delay_ms=2000
        if app in ("tempur_curve", "row_control", "tempur_au")
        else 0
        if app == "ergo_slim"
        else None,
        shutdown_count=4
        if app in ("qplus_app", "ergo_slim")
        else 2
        if app in ("tempur_curve", "row_control", "tempur_au")
        else 0,
        shutdown_delay_ms=200 if app in ("qplus_app", "ergo_slim") else 400,
        subscription_required=app not in ("lotus_slimflex", "emmas_remote"),
        subscribe_all_matches=app == "qplus_app",
        roles=_EMMAS_ROLES if app == "emmas_remote" else None,
        release_waits_ms=(100, 100) if app == "emmas_remote" else (0,),
    )


def is_ksbt03c_name(name: str | None) -> bool:
    """KSBT03C boxes (for example Ergomotion RIO 5.0); KSBT03CR is a different box."""
    normalized = (name or "").strip().lower()
    return normalized.startswith("ksbt03c") and not normalized.startswith("ksbt03cr")


def resolve(
    variant: str,
    device_name: str | None,
    *,
    ksbt_service: bool = False,
    betterliving: bool = False,
    cb1322: bool = False,
) -> KeesonProfile:
    """Return the profile a variant selects for this device name and GATT layout."""
    name = (device_name or "").strip().lower()
    if variant == "ksbt" and is_ksbt03c_name(device_name):
        return KSBT03C
    if variant == "sleep_harmony" and name.startswith("base-i5."):
        return SLEEP_HARMONY_BASE_I5
    if variant == "purple" and (name.startswith("ksbt04c") or ksbt_service):
        return PURPLE_PLUS
    # Adjustable Lite shows its KSBT03C remote on this case-sensitive token.
    if variant == "adjustable_lite" and "KSBT03C" in (device_name or ""):
        return ADJUSTABLE_LITE_KSBT03C
    if variant == "sino" and betterliving:
        return BETTERLIVING
    if variant == "okin" and cb1322:
        return CB1322
    return PROFILES.get(variant, BASE)


def encode(
    profile: KeesonProfile, word: int, device_id: str = "unknown", *, side: Side | None = None
) -> bytes:
    """Encode one word in the profile's carrier; JSON zero words release (``ctrm`` 0).

    ``side`` selects one half of a split base and needs a ``single_side`` profile.
    """
    if side is not None:
        if not profile.single_side:
            raise ValueError("This Keeson profile has no proven single-side frame")
        return codec.side_frame(word, side)
    if profile.carrier == "k1":
        return codec.frame(word, header=profile.header, order=profile.order, side=profile.side)
    if profile.carrier == "json":
        return codec.json_command(word, device_id, ctrm=int(word != 0), km=1, keykt=0)
    return codec.p2(word, profile.carrier)
