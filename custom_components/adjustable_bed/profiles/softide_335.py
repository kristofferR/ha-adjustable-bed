"""The explicit remote layouts in Softide 3.3.5 (com.sfd.smartbedpro)."""

from dataclasses import dataclass
from typing import Final

from ..codec.sleep_assistant import aa_key
from ..execution import STREAM_HOLD
from . import softide

REFRESH_MS: Final = 300
EXECUTION: Final = STREAM_HOLD
RELEASE_OFFSETS_MS: Final = (200, 800)
RELEASE: Final = aa_key(0)
MOVEMENT: Final = {
    "back_up": aa_key(1),
    "back_down": aa_key(2),
    "legs_up": aa_key(4),
    "legs_down": aa_key(8),
}
PRESETS: Final = {"Flat": aa_key(134217728), "Zero gravity": aa_key(4096)}
DEFAULT_MODEL: Final = "44"
MODEL_LAYOUTS: Final = {
    "Binny": (63, 206, 410),
    "Dormitory": (72,),
    "Double Star": (43,),
    "IQ3": (48,),
    "Olympics": (79,),
    "Peak": (54,),
    "R314": (45, 47),
    "R4160": (39,),
    "R500": (46,),
    "R639": (40,),
    "S100": (58, 68, 69, 80, 202, 203, 209, 406, 407, 409),
    "S300": (59, 61, 70, 74, 76, 77, 204, 400, 401, 405, 408),
    "S300Y": (60, 62, 71, 78, 205, 402, 413),
    "S500": (200, 403),
    "S500Y": (201, 404),
    "S700": (64, 65, 66, 67, 207, 208, 411, 412),
    "SFD": (38,),
    "SFD1": (44,),
    "SFD2": (41,),
    "S Teener": (210, 414),
}
MODEL_CHOICES: Final = {
    str(model): f"{layout} ({model})"
    for layout, models in MODEL_LAYOUTS.items()
    for model in models
}
# These layouts bind alternate actuator keys whose physical targets are unresolved.
PRESET_ONLY_MODELS: Final = frozenset(
    str(model) for layout in ("Double Star", "S300Y", "S500Y") for model in MODEL_LAYOUTS[layout]
)


@dataclass(frozen=True, slots=True)
class Route:
    label: str
    service: str
    write: str
    notify: str


ROUTES: Final = {
    "sfd1_p1": Route(
        "Standard Bluetooth name",
        "d973f2e0-b19e-11e2-9e96-0800200c9a66",
        "d973f2e2-b19e-11e2-9e96-0800200c9a66",
        "d973f2e1-b19e-11e2-9e96-0800200c9a66",
    ),
    "sfd1_p2": Route(
        "Bluetooth name containing 14S or 20S",
        softide.SERVICE,
        softide.WRITE,
        softide.NOTIFY,
    ),
}
CHOICES: Final = {key: route.label for key, route in ROUTES.items()}


def route_for_name(name: object) -> str | None:
    """Select the app's GATT roles from its exact selected receiver name."""
    if not isinstance(name, str) or not name.strip():
        return None
    return "sfd1_p2" if "14S" in name or "20S" in name else "sfd1_p1"
