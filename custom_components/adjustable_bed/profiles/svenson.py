"""Ordinary handset layouts in SVEN & SON 2.0.1 (com.richmat.svenson)."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Final, Literal

from ..beds.catalog_buttons import Kind
from ..codec import richmat as codec
from ..const import BED_TYPE_RICHMAT_CLASSIC_APPS
from ..execution import STREAM_HOLD
from . import svenson_catalog as catalog
from .richmat import CLASSIC_TRANSPORTS, Button, RichmatProfile

APP: Final = "svenson"
NAME: Final = "SVEN & SON (older)"
STARTUP_MS: Final = 300
TAP_RELEASE_MS: Final = 150
HELD_RELEASE_MS: Final = 50
SAVE_MS: Final = 3000
SLOW_SAVE_MS: Final = 5000
INITIALIZE: Final = codec.frame(0x6E, 2, 1, 0)
END: Final = 0x6E
LIGHT_TOGGLE: Final = 0x3C
DEFAULT_TICK_MS: Final = 150

# Only aliases reachable through the ordinary scan and connected-name paths.
ALIASES: Final = {
    "200IV2": "A8RM",
    "200I": "A8RM",
    "FC200": "A8RM",
    "208A14": "A8RM",
    "400I": "A0RM",
    "200U&I": "A0RM",
    "800I": "A1RM",
    "MPE_HJ001": "ZRA2",
    "MPE_HJ010": "ZRA2",
    "MPE_HJ011": "ZRA2",
    "MPE_HJ012": "ZRA2",
    "MPE_HJ002": "TWRM",
    "MPE_HJ003": "WPRM",
    "MPE_HJ005": "WPRM",
    "MPE_HJ006": "BNRM",
    "MPE_HJ008": "BLRM",
}
PICKERS: Final = {
    "ZRS0": ("B8TT", "B9TT"),
    "ZRS1": ("ZRI0", "I4RM", "I5RM", "D7RM"),
    "ZRS2": ("ZR00", "ZR01"),
    "ZRS3": ("APRM", "AQRM"),
}
RECEIVER_SERVICES: Final = frozenset(
    codec.TRANSPORTS[key].service_uuid for key in CLASSIC_TRANSPORTS
)


def is_route(bed_type: str | None, variant: str | None) -> bool:
    return bed_type == BED_TYPE_RICHMAT_CLASSIC_APPS and variant == APP


type Axis = tuple[str, int, int]
type Preset = tuple[int, int | None]
type MassageControl = tuple[str, str, int]


@dataclass(frozen=True, slots=True)
class Extra:
    """A handset control the layout fields do not cover.

    Each wire has its own operand; None where the app's button sends nothing on it.
    ``kind`` None lets the label decide the entity shape.
    """

    key: str
    label: str
    kind: Kind | None
    gesture: catalog.Gesture
    framed: int | None
    raw: int | None
    press_ms: int = SAVE_MS


@dataclass(frozen=True, kw_only=True, slots=True)
class Layout:
    back: tuple[int, int] | None = (0x24, 0x25)
    axes: tuple[Axis, ...] = ()
    flat: int | None = None
    light: bool = False
    zero_g: Preset | None = None
    anti_snore: Preset | None = None
    lounge: Preset | None = None
    tv: Preset | None = None
    # Slot order follows the handset, including holes.
    memory: tuple[Preset | None, ...] = ()
    combined_raise: int | None = None
    held_recall: tuple[int, ...] = ()
    separate_save: bool = False
    armed_save: bool = False
    massage: tuple[MassageControl, ...] = ()
    massage_power: tuple[int, int] | None = None
    timers: bool = False
    timer_codes: tuple[tuple[int, int], ...] = ()
    immediate_saves: tuple[int, ...] = ()
    # Saves whose app long press lasts five seconds instead of three.
    slow_saves: frozenset[int] = frozenset()
    raw_overrides: tuple[tuple[int, int], ...] = ()
    modes: int = 1
    # How the app sends its synchronized-movement on/off keys, if it has them.
    sync: Literal["tap", "long_only"] | None = None
    # Recalls the app holds while its Press and hold mode is selected.
    hold_mode_recalls: frozenset[int] = frozenset()
    extras: tuple[Extra, ...] = ()

    @property
    def motors(self) -> tuple[Axis, ...]:
        return self.axes if self.back is None else (("back", *self.back), *self.axes)

    def profile(self) -> RichmatProfile:
        axes = {key: (up, down) for key, up, down in self.motors}
        codes: dict[Button, int] = {}
        if self.back is not None:
            codes["head_up"], codes["head_down"] = self.back
        if "legs" in axes:
            codes["feet_up"], codes["feet_down"] = axes["legs"]
        if "head_feet" in axes:
            codes["head_feet_up"], codes["head_feet_down"] = axes["head_feet"]
        if self.flat is not None:
            codes["flat"] = self.flat
        if self.light:
            codes["light_toggle"] = LIGHT_TOGGLE
        for preset, recall, save in (
            (self.zero_g, "zero_g", "save_zero_g"),
            (self.anti_snore, "anti_snore", "save_anti_snore"),
            (self.lounge, "lounge", "save_lounge"),
        ):
            if preset is not None:
                codes[recall] = preset[0]
                if preset[1] is not None:
                    codes[save] = preset[1]
        if self.tv:
            codes["tv"] = self.tv[0]
        return RichmatProfile(
            key=APP,
            execution=STREAM_HOLD,
            transports=CLASSIC_TRANSPORTS,
            codes=codes,
            stop=END,
            motor_repeat_ms=DEFAULT_TICK_MS,
        )


_LEGS: Final[Axis] = ("legs", 0x26, 0x27)
_BOTH: Final[Axis] = ("head_feet", 0x29, 0x2A)
_THIRD: Final[Axis] = ("motor_3", 0x3F, 0x40)
_FOURTH: Final[Axis] = ("motor_4", 0x41, 0x42)
_TILT: Final[Axis] = ("tilt", 0x3F, 0x40)
_ZG: Final = (0x45, 0x66)
_SNORE: Final = (0x46, 0x69)
_TV: Final = (0x58, 0x64)
_LOUNGE: Final = (0x59, 0x65)
_MEM: Final = ((0x2E, 0x2B), (0x2F, 0x2C), (0x30, 0x2D), (0xB2, 0xB3))
_LEGACY: Final = (
    (0x24, 0x34),
    (0x25, 0x37),
    (0x26, 0x36),
    (0x27, 0x41),
    (0x29, 0x38),
    (0x2A, 0x39),
)
_HEAD_UP: Final[MassageControl] = ("massage_head_up", "Increase head massage", 0x4C)
_HEAD_DOWN: Final[MassageControl] = ("massage_head_down", "Decrease head massage", 0x4D)
_FOOT_UP: Final[MassageControl] = ("massage_foot_up", "Increase foot massage", 0x4E)
_FOOT_DOWN: Final[MassageControl] = ("massage_foot_down", "Decrease foot massage", 0x4F)
_MODE: Final[MassageControl] = ("massage_mode_step", "Change massage mode", 0x48)
_WAVE: Final[MassageControl] = ("massage_wave", "Massage wave", 0x39)
_OFF: Final[MassageControl] = ("massage_off", "Turn off massage", 0x47)
_ALL_OFF: Final[MassageControl] = ("massage_off", "Turn off massage", 0x5E)
_STEPS: Final = (_HEAD_UP, _FOOT_UP, _MODE)
_WAVE_PANEL: Final = (_HEAD_UP, _HEAD_DOWN, _FOOT_UP, _FOOT_DOWN, _WAVE, _OFF)
GVRM_LAYOUT: Final = Layout(
    back=(0x31, 0x32),
    extras=(
        Extra("svenson_head_massage_up", "Increase head massage", None, "hold", 0x37, 0x37),
        Extra("svenson_head_massage_down", "Decrease head massage", None, "hold", 0x38, 0x38),
        Extra("svenson_head_massage_toggle", "Toggle head massage", None, "hold", 0x35, 0x35),
        Extra("svenson_gvrm_tv", "TV", None, "hold", None, 0x42),
        Extra("svenson_gvrm_lounge", "Lounge", None, "hold", None, 0x43),
        Extra("svenson_gvrm_zero_gravity", "Zero gravity", None, "hold", None, 0x44),
        Extra("svenson_gvrm_flat", "Flat", None, "hold", None, 0x45),
        Extra("svenson_gvrm_bed_light", "Toggle bed light", None, "hold", None, 0x46),
        Extra("svenson_gvrm_massage_off", "Massage off", None, "hold", None, 0x47),
    ),
)
MASSAGE_TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}
APRM_MASSAGE_TIMERS: Final = {15: 0x5F, 30: 0x63}
RESET_LAYOUTS: Final = frozenset({"B9TT", "D7RM", "I4RM", "I5RM", "ZRI0", "DHRM", "DIRM"})

# Layout-specific exceptions matter. BNRM's Flat-labelled button carries 2F,
# WPRM's three preset labels repurpose the M1/M2/TV pairs, and GGRM reverses
# the third motor's artwork identifiers and binds its Off-looking control to the timer.
HAND_TUNED_LAYOUTS: Final[Mapping[str, Layout]] = {
    "6BRM": Layout(axes=(_LEGS, _BOTH), raw_overrides=_LEGACY),
    "A0RM": Layout(
        axes=(_LEGS, _THIRD),
        flat=0x31,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        memory=_MEM[:3],
        massage=(*_STEPS, _ALL_OFF),
    ),
    "A1RM": Layout(
        axes=(_LEGS, _THIRD, _FOURTH),
        flat=0x31,
        light=True,
        zero_g=_ZG,
        memory=_MEM[:2],
        massage=(*_STEPS, _ALL_OFF),
    ),
    "A8RM": Layout(axes=(_LEGS,), flat=0x31, light=True, zero_g=_ZG),
    "APRM": Layout(
        axes=(_LEGS,),
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        memory=_MEM[:2],
        held_recall=(0x45, 0x46, 0x58, 0x2E, 0x2F),
        separate_save=True,
        massage=(*_STEPS, _HEAD_DOWN, _FOOT_DOWN),
        massage_power=(0x5D, 0x47),
    ),
    "AQRM": Layout(
        axes=(_LEGS,),
        flat=0x31,
        light=True,
        memory=_MEM[:2],
        held_recall=(0x31, 0x2E, 0x2F),
        separate_save=True,
    ),
    "B8TT": Layout(axes=(_LEGS,), flat=0x31, zero_g=_ZG, massage=(_FOOT_UP, _FOOT_DOWN)),
    "B9TT": Layout(
        axes=(_LEGS,),
        flat=0x31,
        zero_g=_ZG,
        memory=_MEM[:1],
        massage=(_FOOT_UP, _FOOT_DOWN),
        massage_power=(0x5D, 0x47),
    ),
    "BLRM": Layout(
        axes=(_LEGS, _TILT),
        flat=0x31,
        light=True,
        zero_g=_ZG,
        lounge=_LOUNGE,
        tv=_TV,
        memory=_MEM[:1],
        massage=(*_STEPS, ("massage_off", "Turn off massage", 0x5F)),
        timers=True,
    ),
    "BNRM": Layout(
        axes=(_LEGS, _BOTH),
        flat=0x2F,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        memory=(_MEM[0], None, _MEM[2]),
        massage=(*_STEPS, _ALL_OFF),
        timers=True,
    ),
    "D7RM": Layout(
        axes=(_LEGS,),
        combined_raise=0x29,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:1],
        massage=_WAVE_PANEL,
    ),
    "E3RM": Layout(
        axes=(_LEGS, _BOTH, ("tilt", 0x5B, 0x5C)),
        light=True,
        memory=_MEM,
        held_recall=(0x2E, 0x2F, 0x30, 0xB2),
        armed_save=True,
        sync="tap",
    ),
    "GGRM": Layout(
        axes=(_LEGS, _THIRD, _FOURTH),
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:1],
        massage=(*_STEPS, ("massage_off", "Turn off massage", 0x5F)),
        timers=True,
    ),
    "I4RM": Layout(
        axes=(_LEGS, _THIRD),
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:1],
        massage=_WAVE_PANEL,
    ),
    "I5RM": Layout(
        axes=(_LEGS, _THIRD, _FOURTH),
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:2],
        massage=_WAVE_PANEL,
    ),
    "TWRM": Layout(axes=(_LEGS, _BOTH), flat=0x31, raw_overrides=(*_LEGACY, (0x31, 0x32))),
    "WPRM": Layout(axes=(_LEGS,), zero_g=_MEM[1], lounge=_MEM[0], memory=(_TV,)),
    "ZR00": Layout(axes=(_LEGS,)),
    "ZR01": Layout(),
    "ZRA2": Layout(axes=(_LEGS, _BOTH), flat=0x31, zero_g=_ZG, anti_snore=_SNORE, memory=_MEM[:3]),
    "ZRI0": Layout(
        axes=(_LEGS, _TILT),
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:1],
        massage=_WAVE_PANEL,
    ),
    "BTRM": Layout(
        axes=(_LEGS,),
        modes=3,
        flat=0x31,
        memory=_MEM[:1],
    ),
    "BURM": Layout(
        axes=(_LEGS, _BOTH),
        modes=3,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        tv=_TV,
        lounge=_LOUNGE,
        memory=_MEM[:2],
        massage=(_HEAD_UP, _FOOT_UP, _MODE, ("massage_off", "Turn off massage", 0x5F),),
        timers=True,
    ),
    "BVRM": Layout(
        axes=(_LEGS,),
        modes=3,
        flat=0x31,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        memory=_MEM[:2],
        massage=(("massage_toggle", "Toggle massage", 0x5D),),
    ),
    "BWRM": Layout(
        axes=(_LEGS,),
        modes=3,
        flat=0x31,
        memory=_MEM[:1],
    ),
    "DHRM": Layout(
        axes=(_LEGS, _BOTH),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        memory=_MEM[:2],
        massage=(_HEAD_UP, _FOOT_UP, _MODE, _ALL_OFF,),
        timers=True,
    ),
    "DIRM": Layout(
        axes=(_LEGS, _BOTH),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        memory=_MEM[:2],
        massage=(_HEAD_UP, _HEAD_DOWN, _MODE, ("massage_off", "Turn off massage", 0x5F),),
        timers=True,
    ),
    "DQRM": Layout(
        axes=(_LEGS,),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        memory=_MEM[:1],
    ),
    "DRRM": Layout(
        axes=(_LEGS,),
        modes=3,
        flat=0x31,
        zero_g=_ZG,
        memory=_MEM[:1],
    ),
    "DWRM": Layout(
        axes=(_LEGS,),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        lounge=_LOUNGE,
        memory=_MEM[:2],
        massage=(_HEAD_UP, _FOOT_UP, _MODE, _ALL_OFF,),
        timers=True,
    ),
    "ECRM": Layout(
        axes=(_LEGS,),
        modes=2,
        flat=0x31,
        zero_g=_ZG,
        anti_snore=_SNORE,
        lounge=_LOUNGE,
        memory=_MEM[:2],
    ),
    "EKRM": Layout(
        axes=(_LEGS,),
        modes=3,
        flat=0x31,
    ),
    "EPRM": Layout(
        axes=(_LEGS,),
        modes=2,
        flat=0x31,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:1],
    ),
    "F5RM": Layout(
        axes=(_LEGS, _BOTH),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:2],
        massage=(_HEAD_UP, _FOOT_UP, _MODE, _ALL_OFF,),
        timers=True,
    ),
    "FNRM": Layout(
        axes=(_LEGS,),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:1],
        massage=(_HEAD_UP, _FOOT_UP, _MODE, _ALL_OFF, ("massage_vibration", "Massage vibration", 0xD6),),
        timers=True,
    ),
    "G4RM": Layout(
        axes=(_LEGS,),
        modes=2,
        flat=0x31,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:1],
    ),
    "GHRM": Layout(
        axes=(_LEGS, _BOTH),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        memory=_MEM[:2],
        massage=(_HEAD_UP, _FOOT_UP, _MODE, _ALL_OFF,),
        timers=True,
    ),
    "GSRM": Layout(
        axes=(_LEGS, _BOTH),
        modes=2,
        flat=0x31,
        light=True,
        zero_g=_ZG,
        anti_snore=_SNORE,
        tv=_TV,
        lounge=_LOUNGE,
        memory=_MEM[:1],
        massage=(_HEAD_UP, _FOOT_UP, _MODE, _ALL_OFF,),
        timers=True,
    ),
}


def _catalog_layout(code: str) -> Layout:
    motors, flat, presets, light, massage_codes, timers, repeat, saves_now, raw = (
        catalog.PANELS[catalog.LAYOUT_PANEL[code]]
    )
    zero_g, anti_snore, lounge, tv, *memory = presets
    massage_power = None
    off_key = next((key for key in ("massage_off", "massage_all_off") if key in massage_codes), None)
    if "massage_on" in massage_codes and off_key is not None:
        massage_power = (
            catalog.MASSAGE_CONTROLS["massage_on"][2],
            catalog.MASSAGE_CONTROLS[off_key][2],
        )
        massage_codes = tuple(key for key in massage_codes if key not in ("massage_on", off_key))
    return Layout(
        back=next(((up, down) for axis, up, down in motors if axis == "back"), None),
        axes=tuple(axis for axis in motors if axis[0] != "back"),
        flat=flat,
        zero_g=zero_g,
        anti_snore=anti_snore,
        lounge=lounge,
        tv=tv,
        memory=tuple(memory),
        light=light,
        massage=tuple(catalog.MASSAGE_CONTROLS[key] for key in massage_codes),
        massage_power=massage_power,
        timer_codes=timers,
        held_recall=repeat,
        immediate_saves=saves_now,
        slow_saves=catalog.SLOW_SAVES.get(code, frozenset()),
        raw_overrides=raw,
        modes=catalog.NUMBERED_MODES.get(code, 1),
        combined_raise=0x29 if code in catalog.COMBINED_RAISE else None,
        sync="long_only" if code in catalog.LONG_PRESS_SYNC else None,
        hold_mode_recalls=catalog.HOLD_MODE_RECALLS.get(code, frozenset()),
    )


def _extra(row: catalog.Extra) -> Extra:
    key, label, kind, gesture, framed, raw = row[:6]
    return Extra(key, label, Kind(kind), gesture, framed, raw, *row[6:])


def _layout(code: str) -> Layout:
    if code == "GVRM":
        return GVRM_LAYOUT
    layout = HAND_TUNED_LAYOUTS.get(code) or _catalog_layout(code)
    if extras := catalog.EXTRAS.get(code):
        layout = replace(layout, extras=tuple(map(_extra, extras)))
    return layout


LAYOUTS: Final[Mapping[str, Layout]] = {code: _layout(code) for code in sorted(catalog.LAYOUT_PANEL)}
# Shared classic services already discover the other handset prefixes. Keep the
# distinct name hints for the previous routes and for the named aliases.
SCAN_PREFIXES: Final = (*ALIASES, *PICKERS, *HAND_TUNED_LAYOUTS, "209A05", "COOL TOUCH", "QRRM")
ALARM_LAYOUTS: Final = catalog.ALARM_LAYOUTS
DIRECT_ALARM_LAYOUTS: Final = frozenset({"BCRM", "O0RM", "OTRM", "P1RM"})
ALARM_OPERANDS: Final = catalog.ALARM_OPERANDS
ALARM_COMBINATIONS: Final = {
    0x58: (0x77, 0x7A, 0x7D),
    0x46: (0x78, 0x7B, 0x7E),
    0x45: (0x79, 0x7C, 0x7F),
    0x59: (0xAC, 0xAD, 0xAE),
    0x2E: (0x81, 0x82, 0x83),
    0x2F: (0xA6, 0xA7, 0xA8),
    0x30: (0xA9, 0xAA, 0xAB),
}


def supports_reset(layout: str) -> bool:
    if layout in HAND_TUNED_LAYOUTS:
        return layout in RESET_LAYOUTS
    return layout in catalog.RESET_LAYOUTS


def layouts_for_name(name: str | None) -> tuple[str, ...]:
    """Return supported final choices after the ordinary app's scan gate."""
    upper = (name or "").upper()
    if len(upper.strip()) < 4:
        return ()
    code = upper[:4]
    if code not in LAYOUTS and code not in PICKERS and not upper.startswith(SCAN_PREFIXES):
        return ()
    for width in range(9, 3, -1):
        if layout := ALIASES.get(upper[:width]):
            return (layout,)
    if "209A05" in upper or upper.startswith(("COOL TOUCH", "QRRM")):
        return tuple(LAYOUTS)
    if code == "OTRM":
        return ("OTRM", "O0RM")
    return PICKERS.get(code, (code,) if code in LAYOUTS else ())


def interval_ms(name: str | None, *, raw: bool) -> int:
    upper = (name or "").upper()
    if upper.startswith(("TWRM", "MLRM")):
        return 110
    if raw and upper.startswith("6BRM"):
        return 170
    return DEFAULT_TICK_MS
