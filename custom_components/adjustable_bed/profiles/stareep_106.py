"""Additional controls from Stareep 1.0.6 (com.dreames.yuexsleep)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from ..codec import ff_frame, stareep_mi
from ..const import STAREEP_APP_PROFILE_106 as VERSION_106
from . import stareep

GLOBAL: Final = "global"
APP_CHOICES: Final = {
    GLOBAL: "Stareep 1.1.0",
    VERSION_106: "Stareep 1.0.6",
}
FI_QUERY_GAP_MS: Final = 100
MI_QUERY_DELAY_MS: Final = 1000
FI_SCENE_INTERVAL_MS: Final = 200

FI_TV: Final = ff_frame.control(0x05, arg=0x0A)
FI_ANTI_SNORE: Final = ff_frame.control(0x0F, arg=0x0A)
FI_SETTINGS: Final = {
    "query_version": ("Request receiver version", ff_frame.summed(1, 0xF1, b"\x00")),
    "query_child_lock": ("Request child lock status", stareep.FI_CHILD_LOCK_QUERY),
}

FI_QUICK_SCENES: Final = {
    "cradle_sleep": ("Cradle sleep", ff_frame.control(0x6A)),
    "assist_standing": ("Assist standing", ff_frame.control(0x28)),
    "reading": ("Reading", ff_frame.control(0x48)),
    "waist_care": ("Waist care", ff_frame.control(0x4E)),
}
MI_TV: Final = stareep_mi.recall(stareep_mi.Preset.TV)
MI_SCENES: Final = {
    "reading": ("Reading", stareep_mi.recall(stareep_mi.Preset.READING)),
    "flexible_wake_up": ("Flexible wake-up", stareep_mi.recall(stareep_mi.Preset.FLEXIBLE_WAKE_UP)),
    "relax_after_standing": (
        "Relax after standing", stareep_mi.comfort_mode(stareep_mi.ComfortMode.RELAX_AFTER_STANDING)
    ),
    "edema_relief": ("Edema relief", stareep_mi.comfort_mode(stareep_mi.ComfortMode.EDEMA_RELIEF)),
}


@dataclass(frozen=True, slots=True)
class FiScene:
    """Back, leg, waist and head targets in the app’s command order."""

    label: str
    targets: tuple[int, int, int, int]


FI_ANGLE_SCENES: Final = {
    # Relieve pressure, leg lift, face mask and Remove class smell use the same targets.
    "leg_elevation": FiScene("Leg elevation", (8, 40, 0, 0)),
    "upright_relaxation": FiScene("Upright relaxation", (60, 20, 4, 5)),
    "short_videos": FiScene("Watch short videos", (45, 20, 4, 3)),
    "postpartum_recovery": FiScene("Leg elevation with slight recline", (10, 45, 0, 0)),
    "breastfeeding": FiScene("Upright recline", (60, 20, 0, 0)),
    "prevent_spitting_up": FiScene("Low recline", (8, 5, 0, 0)),
    "raised_back_and_legs": FiScene("Raise back and legs", (40, 40, 0, 0)),
    "slight_back_raise": FiScene("Slight back raise", (8, 0, 0, 0)),
    "shopping": FiScene("Shopping", (45, 15, 4, 5)),
    "zero_pressure_sleep": FiScene("Zero pressure sleep", (10, 25, 0, 0)),
    "study": FiScene("Study", (50, 15, 4, 5)),
    "post_exercise": FiScene("Relax after exercise", (0, 25, 0, 0)),
    "supported_sitting": FiScene("Supported sitting", (52, 20, 4, 5)),
    "entertainment": FiScene("Entertainment", (60, 20, 4, 6)),
}


def fi_angle_scene(variant: str, scene: FiScene) -> tuple[bytes, ...]:
    parts = (2, 3) if variant in ("fi10", "fi11") else (2, 3, 4, 1)
    return tuple(
        stareep.fi_angle(part, scene.targets[index]) for index, part in enumerate(parts)
    )
