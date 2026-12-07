"""Verified ordinary faceplates from MLILY 1.0.3 (com.richmat.mily)."""

from dataclasses import dataclass, replace
from typing import Final

from ..beds.catalog_buttons import Kind
from ..execution import STREAM_HOLD
from .mlily_classic_data import (
    ALARMS,
    ALIASES,
    BINDINGS,
    LAYOUT_CODES,
    LONG_PRESS_ONLY,
    SHORTCUT_LAYOUTS,
    ActionData,
)


@dataclass(frozen=True, slots=True)
class Action:
    """A standard resource and its optional P2 old-short override.

    ``raw_only`` is a control with only an old-short byte, which P1 never sends.
    """

    opcode: int
    old: int | None = None
    repeat: bool = False
    raw_only: bool = False

    def payload(self, *, raw: bool) -> bytes:
        return bytes((self.old if raw and self.old is not None else self.opcode,))


@dataclass(frozen=True, slots=True)
class Preset:
    recall: Action
    save: Action | None


@dataclass(frozen=True, slots=True)
class Faceplate:
    back: tuple[Action | None, Action | None]
    legs: tuple[Action | None, Action | None]
    both: tuple[Action | None, Action | None] | None = None
    flat: Action | None = None
    zero_g: Preset | None = None
    anti_snore: Preset | None = None
    tv: Preset | None = None
    lounge: Preset | None = None
    memories: tuple[Preset | None, ...] = ()
    light: Action | None = None
    massage_up: tuple[Action | None, Action | None] | None = None
    massage_down: tuple[Action | None, Action | None] | None = None
    massage_mode: Action | None = None
    massage_off: Action | None = None
    popup: bool = False
    alarm: bool = False
    reset: Action | None = None
    timer: tuple[tuple[int, Action], ...] = ()
    additional: tuple[tuple[str, Action], ...] = ()
    alarm_codes: tuple[int, ...] = ()
    alarm_shortcut: bool = False
    # Additional controls the handset sends only after a long press.
    long_only: frozenset[str] = frozenset()
    execution = STREAM_HOLD

    @property
    def has_massage(self) -> bool:
        return any((self.massage_up, self.massage_down, self.massage_mode, self.massage_off, self.popup, self.timer)) or any(
            key in MASSAGE_KEYS for key, _ in self.additional
        )


# Additional controls that belong to the massage.
MASSAGE_KEYS: Final = frozenset({
    "massage_on", "massage_toggle", "intensity_up", "intensity_down", "head_toggle", "foot_toggle",
    "speed_up", "speed_down", "pulse", "wave", "wave_3", "constant", "intensity_1", "intensity_2",
    "intensity_3", "vibration", "motion_massage_15", "motion_massage_30",
})


# Additional motors, named as their covers show them. A numbered motor keeps its
# number where the faceplate does not name its role.
AXIS_LABELS: Final = {
    "lumbar": "Lumbar", "tilt": "Tilt", "motor_3": "Motor 3", "motor_4": "Motor 4", "motor_5": "Motor 5",
    "motor_6": "Motor 6", "motor_7": "Motor 7", "motors_2_3": "Motors 2 and 3",
    "motors_3_4": "Motors 3 and 4", "motors_3_4_tilt": "Motors 3 and 4 tilt",
}
EXTRA_AXES: Final = tuple(AXIS_LABELS)
# Additional buttons by binding key; ``kind`` None lets the label decide the shape.
EXTRA_LABELS: Final[dict[str, tuple[str, Kind | None]]] = {
    "light_off": ("Turn under-bed light off", None), "massage_on": ("Start massage", None),
    "zero_g_2": ("Second zero gravity position", None), "flat_2": ("Second flat position", Kind.PRESET),
    "reading": ("Reading position", None), "flat_sleep": ("Sleep position", None),
    "recline": ("Recline position", None), "yoga": ("Yoga position", None),
    "relax": ("Relax position", None), "lumbar_position": ("Lumbar position", None),
    "sleep_position": ("Sleep position", None), "unwind": ("Unwind position", None),
    "wake_up": ("Wake position", None), "side_sleeper": ("Side sleeping position", None),
    "position_1": ("Position 1", Kind.PRESET), "position_2": ("Position 2", Kind.PRESET),
    "position_3": ("Position 3", Kind.PRESET), "get_up_assist": ("Get-up assist", Kind.PRESET),
    "wake_up_once": ("Wake up", Kind.PRESET), "head_up_once": ("One-click head up", Kind.PRESET),
    "head_down_once": ("One-click head down", Kind.PRESET), "foot_up_once": ("One-click foot up", Kind.PRESET),
    "foot_down_once": ("One-click foot down", Kind.PRESET),
    "head_foot_up_once": ("One-click head and foot up", Kind.PRESET),
    "head_up_legs_down": ("Raise head and lower legs", Kind.PRESET),
    "legs_up_head_down": ("Raise legs and lower head", Kind.PRESET),
    "synced_operation": ("Synchronize bed movement", Kind.EXTRA),
    "speed_up": ("Increase massage speed", Kind.MASSAGE), "speed_down": ("Decrease massage speed", Kind.MASSAGE),
    "wave": ("Massage wave", Kind.MASSAGE), "wave_3": ("Massage wave 3", Kind.MASSAGE),
    "pulse": ("Pulse massage", Kind.MASSAGE), "constant": ("Constant massage", Kind.MASSAGE),
    "intensity_1": ("Massage intensity 1", Kind.MASSAGE), "intensity_2": ("Massage intensity 2", Kind.MASSAGE),
    "intensity_3": ("Massage intensity 3", Kind.MASSAGE), "vibration": ("Massage vibration", Kind.MASSAGE),
    "motion_massage_15": ("Motion massage 15 minutes", Kind.MASSAGE),
    "motion_massage_30": ("Motion massage 30 minutes", Kind.MASSAGE),
    "aroma": ("Aroma", Kind.EXTRA),
    # The bed's own speaker.
    "speaker_power": ("Toggle speaker", Kind.EXTRA), "play_pause": ("Play or pause music", Kind.EXTRA),
    "previous_track": ("Previous track", Kind.EXTRA), "next_track": ("Next track", Kind.EXTRA),
    "volume_up": ("Speaker volume up", Kind.EXTRA), "volume_down": ("Speaker volume down", Kind.EXTRA),
    "volume": ("Change speaker volume", Kind.EXTRA), "music_off": ("Turn off music", Kind.EXTRA),
    "music_lock": ("Toggle music lock", Kind.EXTRA),
}


# Durations follow the Y6RM popup artwork. Its internal view IDs say 15/30/45.
Y6RM_TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}
# The D1RM and D9RM timer slider stops, as their 2H, 3H and 5H labels show them,
# and each layout's zero stop.
SLIDER_TIMERS: Final = {120: 0x5F, 180: 0x63, 300: 0x61}
SLIDER_OFF: Final = {"D1RM": 0x5E, "D9RM": 0x8B}


_BACK = (Action(0x24, repeat=True), Action(0x25, repeat=True))
_LEGS = (Action(0x26, repeat=True), Action(0x27, repeat=True))
_OLD_BACK = (Action(0x24, 0x34, True), Action(0x25, 0x37, True))
_OLD_LEGS = (Action(0x26, 0x36, True), Action(0x27, 0x41, True))
_OLD_BOTH = (Action(0x29, 0x38, True), Action(0x2A, 0x39, True))
_BOTH = (Action(0x29, repeat=True), Action(0x2A, repeat=True))
_FLAT = Action(0x31)
_ZERO_G = Preset(Action(0x45), Action(0x66))
_ANTI_SNORE = Preset(Action(0x46), Action(0x69))
_TV = Preset(Action(0x58), Action(0x64))
_M1 = Preset(Action(0x2E), Action(0x2B))
_M2 = Preset(Action(0x2F), Action(0x2C))
_M3 = Preset(Action(0x30), Action(0x2D))
_LIGHT = Action(0x3C)
_MASSAGE_UP = (Action(0x4C), Action(0x4E))
_D_FACEPLATE = Faceplate(
    _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
    memories=(_M1, _M2), light=_LIGHT, massage_up=_MASSAGE_UP, massage_off=Action(0x5E),
)

# Static layouts from the app's default XML whose ordinary bindings use
# the shared movement, preset, light and massage gestures.
_STATIC_FACEPLATES: Final[tuple[tuple[str, Faceplate], ...]] = (
    (
        "6CRM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, both=(_OLD_BOTH[0], None), flat=_FLAT,
        ),
    ),
    (
        "6DRM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, both=(_OLD_BOTH[0], None), flat=_FLAT, zero_g=_ZERO_G,
            anti_snore=_ANTI_SNORE,
        ),
    ),
    (
        "6ERM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, light=_LIGHT,
        ),
    ),
    (
        "6FRM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, flat=_FLAT, light=_LIGHT,
        ),
    ),
    (
        "A6RM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, flat=Action(0x31, 0x38),
            zero_g=Preset(Action(0x45, 0x34), Action(0x66)),
        ),
    ),
    (
        "A7RM AZRM VJRM W1RM W4RM Y0RM ZPRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, memories=(_M1,),
        ),
    ),
    (
        "A8RM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, light=_LIGHT,
        ),
    ),
    (
        "AJRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
            massage_up=_MASSAGE_UP, massage_mode=Action(0x48), memories=(_M1, _M2),
        ),
    ),
    (
        "AKRM EYRM SARM UDRM X1RM YDRM ZR40",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
        ),
    ),
    (
        "ATRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1,),
        ),
    ),
    (
        "AVRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, memories=(_M1,),
        ),
    ),
    (
        "B0RM Z0RM ZCRM",
        Faceplate(
            _BACK, _LEGS, both=(_BOTH[0], None), flat=_FLAT,
        ),
    ),
    (
        "B5RM X6RM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, tv=_TV,
        ),
    ),
    (
        "B6RM BQRM M4RM ZR20 ZR30 ZRA1 ZZRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH,
        ),
    ),
    (
        "B7RM IPRM WZRM Z1RM Z7RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT,
        ),
    ),
    (
        "B8TT",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, massage_up=(None, Action(0x4E)),
            massage_down=(None, Action(0x4F)),
        ),
    ),
    (
        "BARM BBRM W8RM WGRM ZQRM ZR00",
        Faceplate(
            _BACK, _LEGS,
        ),
    ),
    (
        "BFRM UCRM X5RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)),
        ),
    ),
    (
        "BKRM",
        Faceplate(
            _BACK, _LEGS, both=(_BOTH[0], None), flat=_FLAT, zero_g=_ZERO_G, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1, _M2),
        ),
    ),
    (
        "BPRM ERRM P9RM T6RM Y5RM YBRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, memories=(_M1, _M2),
        ),
    ),
    (
        "BXRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, light=_LIGHT, memories=(_M1, _M2),
        ),
    ),
    (
        "C1RM XRRM YKRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, memories=(_M1,),
        ),
    ),
    (
        "C3RM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, light=_LIGHT,
            memories=(_M1,),
        ),
    ),
    (
        "C8RM CRRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, memories=(_M1, _M2),
        ),
    ),
    (
        "CERM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            memories=(_M1, _M2),
        ),
    ),
    (
        "CHRM YCRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G,
        ),
    ),
    (
        "CXRM DBRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV, light=_LIGHT,
            memories=(_M1, _M2),
        ),
    ),
    (
        "D8RM ZXRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, light=_LIGHT,
        ),
    ),
    (
        "DGRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
            memories=(None, None, _M3),
        ),
    ),
    (
        "DURM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            memories=(_M1,),
        ),
    ),
    (
        "DVRM I3RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1, _M2),
        ),
    ),
    (
        "EGRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1, _M2),
        ),
    ),
    (
        "EIRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            memories=(_M1, _M2, _M3),
        ),
    ),
    (
        "EJRM",
        Faceplate(
            _BACK, _LEGS, memories=(_M1, _M2),
        ),
    ),
    (
        "EQRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, anti_snore=_ANTI_SNORE, memories=(_M1, _M2),
        ),
    ),
    (
        "FBRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
            memories=(_M1, _M2),
        ),
    ),
    (
        "FSRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV, light=_LIGHT,
            memories=(_M1,),
        ),
    ),
    (
        "FURM U6RM UURM V1RM Y7RM Y9RM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, memories=(_M1,),
        ),
    ),
    (
        "FVRM WRRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, memories=(_M1,),
        ),
    ),
    (
        "FXRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
        ),
    ),
    (
        "FYRM P3RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
        ),
    ),
    (
        "G2RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
            light=_LIGHT,
        ),
    ),
    (
        "G8RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1,),
        ),
    ),
    (
        "GMRM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, both=_OLD_BOTH,
        ),
    ),
    (
        "IQRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1, _M2),
        ),
    ),
    (
        "M7RM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, light=_LIGHT, massage_up=_MASSAGE_UP,
            massage_mode=Action(0x48), massage_off=Action(0x5E), memories=(_M1,),
        ),
    ),
    (
        "MARM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, light=_LIGHT, massage_up=_MASSAGE_UP,
            massage_mode=Action(0x48), massage_off=Action(0x5E),
        ),
    ),
    (
        "T8RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, memories=(_M1, _M2),
        ),
    ),
    (
        "TBRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), light=_LIGHT, massage_up=_MASSAGE_UP,
            massage_mode=Action(0x48), memories=(_M1, _M2),
        ),
    ),
    (
        "TCRM XERM ZURM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), light=_LIGHT, massage_up=_MASSAGE_UP,
            massage_mode=Action(0x48), massage_off=Action(0x5E), memories=(_M1,),
        ),
    ),
    (
        "TLRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, light=_LIGHT,
        ),
    ),
    (
        "UIRM XURM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1, _M2),
        ),
    ),
    (
        "UMRM UQRM ZR12",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), light=_LIGHT, memories=(_M1, _M2),
        ),
    ),
    (
        "UWRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            light=_LIGHT,
        ),
    ),
    (
        "UXRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
            lounge=Preset(Action(0x59), Action(0x65)), memories=(_M1, _M2),
        ),
    ),
    (
        "V3RM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, both=_OLD_BOTH, light=_LIGHT, memories=(_M1,),
        ),
    ),
    (
        "V5RM",
        Faceplate(
            _BACK, _LEGS, both=(_BOTH[0], None), flat=_FLAT, light=_LIGHT,
        ),
    ),
    (
        "VBRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), light=_LIGHT, massage_up=_MASSAGE_UP,
            massage_mode=Action(0x48), massage_off=Action(0x5E), memories=(_M1, _M2),
        ),
    ),
    (
        "VHRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            memories=(_M1,),
        ),
    ),
    (
        "VQRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, massage_up=_MASSAGE_UP,
            massage_down=(Action(0x4D), Action(0x4F)), memories=(_M1,),
        ),
    ),
    (
        "VWRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), light=_LIGHT, massage_up=_MASSAGE_UP,
            massage_mode=Action(0x48), massage_off=Action(0x5E), memories=(_M1, _M2, _M3),
        ),
    ),
    (
        "W5RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, light=_LIGHT,
            massage_up=_MASSAGE_UP, massage_down=(Action(0x4D), Action(0x4F)),
            massage_mode=Action(0x48), memories=(_M1, _M2, _M3),
        ),
    ),
    (
        "W6RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, tv=_TV,
            lounge=Preset(Action(0x59), Action(0x65)), light=_LIGHT, massage_up=_MASSAGE_UP,
            massage_mode=Action(0x48), massage_off=Action(0x5E), memories=(_M1, _M2),
        ),
    ),
    (
        "WPRM",
        Faceplate(
            _BACK, _LEGS, tv=_TV, memories=(_M1, _M2),
        ),
    ),
    (
        "WURM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            light=_LIGHT, massage_up=_MASSAGE_UP, massage_mode=Action(0x48),
            massage_off=Action(0x5E), memories=(_M1, _M2),
        ),
    ),
    (
        "WVRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            light=_LIGHT, memories=(_M1,),
        ),
    ),
    (
        "X2RM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, massage_up=(Action(0x4C), None),
        ),
    ),
    (
        "X8RM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, light=_LIGHT,
            memories=(_M1, _M2),
        ),
    ),
    (
        "XBRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, massage_up=_MASSAGE_UP, memories=(_M1,),
        ),
    ),
    (
        "YXRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, lounge=Preset(Action(0x59), Action(0x65)),
        ),
    ),
    (
        "YYRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            massage_up=_MASSAGE_UP, massage_mode=Action(0x48), massage_off=Action(0x5E),
            memories=(_M1, _M2, _M3),
        ),
    ),
    (
        "ZBRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, zero_g=_ZERO_G, tv=_TV, light=_LIGHT, memories=(_M1, _M2),
        ),
    ),
    (
        "ZDRM",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, tv=_TV,
            memories=(_M1, _M2),
        ),
    ),
    (
        "ZR10",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, tv=_TV, light=_LIGHT,
            memories=(_M1,),
        ),
    ),
    (
        "ZR60",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, light=_LIGHT, memories=(_M1,),
        ),
    ),
    (
        "ZRA2",
        Faceplate(
            _BACK, _LEGS, both=_BOTH, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
            memories=(_M1, _M2, _M3),
        ),
    ),
    (
        "ZYRM",
        Faceplate(
            _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, light=_LIGHT,
            memories=(_M1, _M2),
        ),
    ),
)

_BASE_FACEPLATES: Final = {
    "6BRM": Faceplate(_OLD_BACK, _OLD_LEGS, both=_OLD_BOTH),
    "D1RM": _D_FACEPLATE,
    "D9RM": _D_FACEPLATE,
    "MLRM": Faceplate(
        _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, memories=(_M1,),
        light=_LIGHT, massage_up=_MASSAGE_UP, massage_down=(Action(0x4D), Action(0x4F)),
        massage_mode=Action(0x39), massage_off=Action(0x47),
        reset=Action(0x62),
    ),
    "TWRM": Faceplate(_OLD_BACK, _OLD_LEGS, both=_OLD_BOTH, flat=Action(0x31, 0x32)),
    "Y6RM": Faceplate(
        _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
        memories=(_M1, _M2), light=_LIGHT, massage_up=_MASSAGE_UP, massage_mode=Action(0x48),
        popup=True, alarm=True,
    ),
}

LEGACY_FACEPLATES: Final = {
    **_BASE_FACEPLATES,
    "FNRM": Faceplate(
        _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
        memories=(_M1,), light=_LIGHT, massage_up=_MASSAGE_UP,
        massage_off=Action(0x5E), massage_mode=Action(0x48),
    ),
    **{code: profile for codes, profile in _STATIC_FACEPLATES for code in codes.split()},
}

MUTABLE_GESTURES: Final = {
    "YFRM": frozenset({"memory_1", "memory_2", "flat"}),
    **dict.fromkeys(("YGRM", "BRRM"), frozenset({
        "memory_1", "memory_2", "flat", "tv", "zero_g", "anti_snore",
    })),
}
RELEASE_HOLD_LAYOUTS: Final = (*MUTABLE_GESTURES, "APRM", "AQRM", "C2RM", "C9RM")
P1_SIDE_LAYOUTS: Final = frozenset(["DHRM", "DIRM", "DQRM", "DWRM", "ECRM", "EPRM", "F5RM", "FNRM", "G4RM"])
P1_MODE_LAYOUTS: Final = frozenset(["BTRM", "BURM", "BVRM", "BWRM", "DRRM", "EKRM"])
E3RM_MEMORIES: Final = frozenset(f"memory_{slot}" for slot in range(1, 5))
U3RM_HEAD_LUMBAR: Final = Preset(Action(0x6B), Action(0x6A))
U3RM_ARROWS: Final = ((Action(0x3F, repeat=True), Action(0x40, repeat=True)),
                     (Action(0x41, repeat=True), Action(0x42, repeat=True)),
                     (Action(0x71, repeat=True), Action(0x72, repeat=True)))

_ALARM_CODES = {code: alarms for codes, alarms in ALARMS for code in codes.split()}
# Row keys the Faceplate fields hold; every other key is an additional control.
_FIELD_KEYS: Final = frozenset({
    *(f"{axis}_{direction}" for axis in ("back", "legs", "both", "head", "foot") for direction in ("up", "down")),
    "flat", "light", "massage_mode", "massage_off", "reset",
    *(f"{preset}{save}" for preset in ("zero_g", "anti_snore", "tv", "lounge") for save in ("", "_save")),
    *(f"memory_{slot}{save}" for slot in range(1, 6) for save in ("", "_save")),
})


def _faceplate(code: str, row: dict[str, ActionData]) -> Faceplate:
    actions = {key: Action(*action) for key, action in row.items()}

    def pair(axis: str) -> tuple[Action | None, Action | None]:
        return actions.get(f"{axis}_up"), actions.get(f"{axis}_down")

    def preset(name: str) -> Preset | None:
        recall = actions.get(name)
        return Preset(recall, actions.get(f"{name}_save")) if recall is not None else None

    memories = tuple(preset(f"memory_{slot}") for slot in range(1, 6))
    last_slot = max((i for i, value in enumerate(memories, 1) if value is not None), default=0)
    head_up, head_down = pair("head")
    foot_up, foot_down = pair("foot")
    both = pair("both")
    built = Faceplate(
        pair("back"), pair("legs"), both if any(both) else None,
        flat=actions.get("flat"), zero_g=preset("zero_g"), anti_snore=preset("anti_snore"),
        tv=preset("tv"), lounge=preset("lounge"), memories=memories[:last_slot],
        light=actions.get("light"), massage_up=(head_up, foot_up) if head_up or foot_up else None,
        massage_down=(head_down, foot_down) if head_down or foot_down else None,
        massage_mode=actions.get("massage_mode"), massage_off=actions.get("massage_off"),
        popup=code == "Y6RM", reset=actions.get("reset"),
    )
    if (legacy := LEGACY_FACEPLATES.get(code)) is not None:
        # Keep the previously released controls and their wire values.
        built = replace(
            legacy, zero_g=legacy.zero_g or built.zero_g, anti_snore=legacy.anti_snore or built.anti_snore,
            tv=legacy.tv or built.tv, lounge=legacy.lounge or built.lounge, flat=legacy.flat or built.flat,
            both=legacy.both or built.both, light=legacy.light or built.light, reset=legacy.reset or built.reset,
            memories=legacy.memories or built.memories, massage_mode=legacy.massage_mode or built.massage_mode,
            massage_off=legacy.massage_off or built.massage_off, massage_up=legacy.massage_up or built.massage_up,
            massage_down=legacy.massage_down or built.massage_down,
        )
    # U3RM's second zero gravity key is its head lumbar preset.
    fields = _FIELD_KEYS | {"zero_g_2", "zero_g_2_save"} if code == "U3RM" else _FIELD_KEYS
    return replace(
        built, alarm=bool(_ALARM_CODES.get(code)), alarm_codes=_ALARM_CODES.get(code, ()),
        alarm_shortcut=code in SHORTCUT_LAYOUTS,
        timer=tuple(sorted((int(key[6:]), action) for key, action in actions.items() if key.startswith("timer_"))),
        additional=tuple((key, action) for key, action in actions.items()
                         if key not in fields and not key.startswith("timer_")),
        long_only=LONG_PRESS_ONLY.get(code, frozenset()),
    )


FACEPLATES: Final = {
    **{code: _faceplate(code, values) for codes, values in BINDINGS for code in codes.split()},
    # Head selects the old-short bank, which both links send: the POS arrows, +, - and
    # massage power. Foot sends nothing. The untagged controls use their old-short
    # bytes on P2 only, independently of Head/Foot.
    "GVRM": Faceplate(
        (Action(0x31, repeat=True), Action(0x32, repeat=True)), (None, None),
        flat=Action(0x45, repeat=True, raw_only=True),
        zero_g=Preset(Action(0x44, repeat=True, raw_only=True), None),
        tv=Preset(Action(0x42, repeat=True, raw_only=True), None),
        lounge=Preset(Action(0x43, repeat=True, raw_only=True), None),
        light=Action(0x46, repeat=True, raw_only=True), massage_off=Action(0x47, repeat=True, raw_only=True),
        massage_up=(Action(0x37, repeat=True), None), massage_down=(Action(0x38, repeat=True), None),
        additional=(("head_toggle", Action(0x35, repeat=True)),),
    ),
}
_SEARCH_ALIASES: Final = {"B6RM": "B6RU", "S9RM": "ZR90", "A8RM": "200I", "A0RM": "400I", "A1RM": "800I"}
VARIANTS: Final = {
    code: (f"{code} ({_SEARCH_ALIASES[code]})" if code in _SEARCH_ALIASES else code)
    for code in sorted(FACEPLATES)
}

# Shared names only suggest this app. Apply the exact faceplate resolver after app selection.
DISCOVERY_PREFIXES: Final = (*_BASE_FACEPLATES, *(
    key for key in ALIASES if key not in {"B6RU", "ZR90", "COOL", "L&P-ADJBED", "L&P ADJBED"}
), "QRRM", "209A05", "COOL TOUCH")


def advertised_faceplate(name: str, *, russian: bool = False) -> str | None:
    """Resolve an admitted scan name, leaving chooser and navigation rows to setup."""
    name = name.upper()
    if name.startswith(("209A05", "QRRM", "COOL TOUCH")):
        return None
    for size in (9, 8, 7, 6, 5, 4):
        alias = name[:size]
        if alias in ALIASES and alias not in {"B6RU", "ZR90", "COOL"}:
            return ALIASES[alias] if ALIASES[alias] in FACEPLATES else None
    code = name[:4]
    if code not in LAYOUT_CODES:
        return None
    if russian and code == "OTRM":
        code = "O0RM"
    return code if code in FACEPLATES else None
