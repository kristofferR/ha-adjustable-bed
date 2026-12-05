"""Verified ordinary faceplates from MLILY 1.0.3 (com.richmat.mily)."""

from dataclasses import dataclass
from typing import Final

from ..execution import STREAM_HOLD


@dataclass(frozen=True, slots=True)
class Action:
    """A standard resource and its optional P2 old-short override."""

    opcode: int
    old: int | None = None

    def payload(self, *, raw: bool) -> bytes:
        return bytes((self.old if raw and self.old is not None else self.opcode,))


@dataclass(frozen=True, slots=True)
class Preset:
    recall: Action
    save: Action


@dataclass(frozen=True, slots=True)
class Faceplate:
    back: tuple[Action, Action]
    legs: tuple[Action, Action]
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
    execution = STREAM_HOLD

    @property
    def has_massage(self) -> bool:
        return any((self.massage_up, self.massage_down, self.massage_mode, self.massage_off, self.popup))


# Durations follow the Y6RM popup artwork. Its internal view IDs say 15/30/45.
Y6RM_TIMERS: Final = {10: 0x5F, 20: 0x63, 30: 0x61}


_BACK = (Action(0x24), Action(0x25))
_LEGS = (Action(0x26), Action(0x27))
_OLD_BACK = (Action(0x24, 0x34), Action(0x25, 0x37))
_OLD_LEGS = (Action(0x26, 0x36), Action(0x27, 0x41))
_OLD_BOTH = (Action(0x29, 0x38), Action(0x2A, 0x39))
_BOTH = (Action(0x29), Action(0x2A))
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
            _OLD_BACK, _OLD_LEGS, both=(Action(0x29, 0x38), None), flat=_FLAT,
        ),
    ),
    (
        "6DRM",
        Faceplate(
            _OLD_BACK, _OLD_LEGS, both=(Action(0x29, 0x38), None), flat=_FLAT, zero_g=_ZERO_G,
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
            _BACK, _LEGS, both=(Action(0x29), None), flat=_FLAT,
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
            _BACK, _LEGS, both=(Action(0x29), None), flat=_FLAT, zero_g=_ZERO_G, tv=_TV,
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
            _BACK, _LEGS, both=(Action(0x29), None), flat=_FLAT, light=_LIGHT,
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

# Shared model names are setup choices. Keep discovery scoped to the original hints.
DISCOVERY_PREFIXES: Final = (*_BASE_FACEPLATES, "MPE_HJ002")
FACEPLATES: Final = {
    **_BASE_FACEPLATES,
    "FNRM": Faceplate(
        _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
        memories=(_M1,), light=_LIGHT, massage_up=_MASSAGE_UP,
        massage_off=Action(0x5E), massage_mode=Action(0x48),
    ),
    **{code: profile for codes, profile in _STATIC_FACEPLATES for code in codes.split()},
}
VARIANTS: Final = {code: code for code in sorted(FACEPLATES)}
