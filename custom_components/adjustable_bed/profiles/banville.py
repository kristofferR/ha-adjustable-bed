"""BANVILLE's independent receiver and bed layout selection."""

from dataclasses import dataclass
from typing import Final

from ..codec.banville import Driver

REFRESH_MS: Final = 200
RELEASE_MS: Final = 100
QUERY_DELAY_MS: Final = 300
MASSAGE_QUERY_DELAY_MS: Final = 200
PRESET_HOLD_MS: Final = 3_000

# Index of each direction pair in the wire table. Layout 5 uses a single BLE
# link; the app's left, right and combined controls are all keys on that link.
_LAYOUTS: Final = {
    2: (("head", 1), ("feet", 3)),
    3: (("head", 1), ("feet", 3), ("tilt", 7)),
    4: (("head", 1), ("feet", 3), ("tilt", 7), ("lumbar", 9)),
    5: (
        ("left_head", 1), ("right_head", 3), ("both_heads", 5),
        ("right_tilt", 7), ("left_tilt", 9), ("both_tilts", 13), ("feet", 11),
    ),
}
PREFIXES: Final[dict[Driver, str]] = {"p2": "smartbedd", "p1": "smartbed"}


@dataclass(frozen=True, slots=True)
class Profile:
    driver: Driver
    motors: int
    axes: tuple[tuple[str, int], ...]

    @property
    def has_accessories(self) -> bool:
        return self.motors in (3, 4)


DRIVERS: Final[tuple[Driver, ...]] = ("p1", "p2")
PROFILES: Final = {
    f"{driver}_{count}": Profile(driver, count, axes)
    for driver in DRIVERS for count, axes in _LAYOUTS.items()
}
CHOICES: Final = {
    key: f"{PREFIXES[profile.driver]} · {profile.motors} motors"
    for key, profile in PROFILES.items()
}


def driver_from_name(name: str | None) -> Driver | None:
    if name:
        normalized = name.lower()
        return next((driver for driver, prefix in PREFIXES.items() if normalized.startswith(prefix)), None)
    return None
