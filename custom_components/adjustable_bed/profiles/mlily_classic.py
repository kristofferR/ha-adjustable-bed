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
    both: tuple[Action, Action] | None = None
    flat: Action | None = None
    zero_g: Preset | None = None
    anti_snore: Preset | None = None
    memories: tuple[Preset, ...] = ()
    light: Action | None = None
    massage_up: tuple[Action, Action] | None = None
    massage_down: tuple[Action, Action] | None = None
    massage_mode: Action | None = None
    massage_off: Action | None = None
    popup: bool = False
    alarm: bool = False
    execution = STREAM_HOLD


_BACK = (Action(0x24), Action(0x25))
_LEGS = (Action(0x26), Action(0x27))
_OLD_BACK = (Action(0x24, 0x34), Action(0x25, 0x37))
_OLD_LEGS = (Action(0x26, 0x36), Action(0x27, 0x41))
_OLD_BOTH = (Action(0x29, 0x38), Action(0x2A, 0x39))
_FLAT = Action(0x31)
_ZERO_G = Preset(Action(0x45), Action(0x66))
_ANTI_SNORE = Preset(Action(0x46), Action(0x69))
_M1 = Preset(Action(0x2E), Action(0x2B))
_M2 = Preset(Action(0x2F), Action(0x2C))
_LIGHT = Action(0x3C)
_MASSAGE_UP = (Action(0x4C), Action(0x4E))
_D_FACEPLATE = Faceplate(
    _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
    memories=(_M1, _M2), light=_LIGHT, massage_up=_MASSAGE_UP, massage_off=Action(0x5E),
)

FACEPLATES: Final = {
    "6BRM": Faceplate(_OLD_BACK, _OLD_LEGS, both=_OLD_BOTH),
    "D1RM": _D_FACEPLATE,
    "D9RM": _D_FACEPLATE,
    "MLRM": Faceplate(
        _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE, memories=(_M1,),
        light=_LIGHT, massage_up=_MASSAGE_UP, massage_down=(Action(0x4D), Action(0x4F)),
        massage_mode=Action(0x39), massage_off=Action(0x47),
    ),
    "TWRM": Faceplate(_OLD_BACK, _OLD_LEGS, both=_OLD_BOTH, flat=Action(0x31, 0x32)),
    "Y6RM": Faceplate(
        _BACK, _LEGS, flat=_FLAT, zero_g=_ZERO_G, anti_snore=_ANTI_SNORE,
        memories=(_M1, _M2), light=_LIGHT, massage_up=_MASSAGE_UP, massage_mode=Action(0x48),
        popup=True, alarm=True,
    ),
}

VARIANTS: Final = {code: code for code in FACEPLATES}
DISCOVERY_PREFIXES: Final = (*FACEPLATES, "MPE_HJ002")
