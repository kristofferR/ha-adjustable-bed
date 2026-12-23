"""Kingsdown SleepSmart 1.0.27: its mattress pump, Reverie base and three ZedBed bases."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from ..codec import air_pedic as air
from ..codec import personal_comfort as pc
from ..codec import richmat
from ..execution import STREAM_HOLD, ExecutionCapabilities
from . import air_pedic

ROUTES: Final = {
    "pump": "SleepSmart mattress pump",
    "reverie": "Reverie base",
    "epitome": "ZedBed Epitome base",
    "body_motion": "ZedBed Body Motion base",
    "lifted": "ZedBed Lifted base",
}
BASES: Final = frozenset(ROUTES) - {"pump"}

PUMP_NAME: Final = "anm-"
REVERIE_NAME: Final = "reverie"
ZEDBED_NAME: Final = "u3rm"

MIN_FIRMNESS: Final = 5
MAX_FIRMNESS: Final = 50
# The Color Zone page sets both zones of a side to one level.
FIRMNESS_PRESETS: Final = {"plush": 10, "plush_medium": 24, "medium": 37, "firm": 50}


def route(name: str) -> str | None:
    """The device a name identifies. A ZedBed name leaves three models to choose from."""
    lowered = name.lower()
    if lowered.startswith(PUMP_NAME):
        return "pump"
    return "reverie" if lowered.startswith(REVERIE_NAME) else None


@dataclass(frozen=True, slots=True, kw_only=True)
class Profile(air_pedic.Profile):
    codes: Mapping[str, int]
    # A ZedBed screen repeats a held direction. The Reverie screen sends it once.
    repeat_ms: int | None = None

    @property
    def axes(self) -> tuple[str, ...]:
        return tuple(axis for axis in ("head", "feet", "headrest") if f"{axis}_up" in self.codes)

    @property
    def shared_stop(self) -> bool:
        return True

    def frame(self, action: str, level: int = 0) -> tuple[str, bytes]:
        code = self.codes[action]
        if self.write == _ZEDBED.write_uuid:
            return self.write, richmat.encode("nordic", code)
        return air_pedic.base_frame(air_pedic.PROFILES["reverie"], action, level)


_ZEDBED: Final = richmat.TRANSPORTS["n1"]
_EPITOME: Final = {
    "head_up": 0x24,
    "head_down": 0x25,
    "feet_up": 0x26,
    "feet_down": 0x27,
    # The up button reads Headrest and the down button reads Lumbar.
    "headrest_up": 0x3F,
    "headrest_down": 0x40,
    **dict.fromkeys(("head_stop", "feet_stop", "headrest_stop"), richmat.STOP),
    "flat": 0x31,
    "zero_g": 0x45,
    "anti_snore": 0x46,
    "tv": 0x59,
    "memory_1": 0x2E,
    "memory_2": 0x58,
    "save_anti_snore": 0x69,
    "save_tv": 0x65,
    "save_1": 0x2B,
    "save_2": 0x64,
    "light_toggle": 0x3C,
    "massage_head": 0x4C,
    "massage_foot": 0x4E,
    "massage_timer": 0x5F,
    "massage_mode": 0x48,
}
_REVERIE: Final = {
    action: code
    for action, code in air_pedic.XOR.items()
    if action not in ("light_toggle", "resume_1", "resume_2")
}
# Until the app restarts, these two ZedBed screens send the Reverie frames. Their
# head and feet (Body Motion) and headrest (Lifted) buttons send opcode 0 in both
# directions, which moves nothing, so they are left out.
_FRAMED_ZEDBED: Final = {
    action: air_pedic.XOR[action]
    for action in (
        *(f"{axis}_{step}" for axis in ("head", "feet") for step in ("up", "down", "stop")),
        "flat",
        "light_toggle",
    )
}

PUMP: Final = air_pedic.Profile(
    "pump",
    pc.bluetooth_uuid("ffe5"),
    air.ANM_WRITE,
    ((pc.bluetooth_uuid("ffe5"), air.ANM_NOTIFY),),
)
PROFILES: Final[dict[str, Profile]] = {
    "reverie": Profile(
        "reverie",
        pc.V1_SERVICE,
        pc.V1_WRITE,
        (),
        ExecutionCapabilities(hold="latched"),
        codes=_REVERIE,
    ),
    "epitome": Profile(
        "epitome",
        _ZEDBED.service_uuid,
        _ZEDBED.write_uuid,
        (),
        STREAM_HOLD,
        codes=_EPITOME,
        repeat_ms=500,
    ),
    **{
        key: Profile(
            key,
            pc.V1_SERVICE,
            pc.V1_WRITE,
            (),
            STREAM_HOLD,
            codes=_FRAMED_ZEDBED,
            repeat_ms=500,
        )
        for key in ("body_motion", "lifted")
    },
}
