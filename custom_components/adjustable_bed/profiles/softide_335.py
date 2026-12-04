"""The SFD1 remote in Softide 3.3.5 (com.sfd.smartbedpro)."""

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


@dataclass(frozen=True, slots=True)
class Route:
    label: str
    service: str
    write: str
    notify: str


ROUTES: Final = {
    "sfd1_p1": Route(
        "SFD1 (44), standard Bluetooth name",
        "d973f2e0-b19e-11e2-9e96-0800200c9a66",
        "d973f2e2-b19e-11e2-9e96-0800200c9a66",
        "d973f2e1-b19e-11e2-9e96-0800200c9a66",
    ),
    "sfd1_p2": Route(
        "SFD1 (44), Bluetooth name containing 14S or 20S",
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
