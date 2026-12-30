"""App profiles derived from the two iOS P1 dispatchers."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from homeassistant.components import bluetooth

from ..bluetooth_transport import advertised_local_name
from ..codec import yzm_p1 as wire
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

MINDCLOUD: Final = "mindcloud"
CISLEEP: Final = "cisleep"
HEAD_LIMIT: Final = "yzm_head_limit"
FOOT_LIMIT: Final = "yzm_foot_limit"
LIMIT_CHOICES: Final = {str(value): str(value) for value in range(10, 31)}


class Layout(StrEnum):
    MIRRORED = "mirrored"
    SHARED_FOOT = "shared_foot"
    SPLIT = "split"


LAYOUTS: Final[dict[str, str]] = {
    Layout.MIRRORED: "One head and foot",
    Layout.SHARED_FOOT: "Independent heads, shared foot",
    Layout.SPLIT: "Split bed",
}

LIFT_SCOPES: Final[Mapping[str, tuple[int, ...]]] = MappingProxyType({
    "all": (0, 1, 2, 3),
    "left": (0, 1),
    "right": (2, 3),
    "head": (0, 2),
    "foot": (1, 3),
    "left_head": (0,),
    "left_foot": (1,),
    "right_head": (2,),
    "right_foot": (3,),
})
FIRMNESS_SCOPES: Final[Mapping[str, tuple[int, ...]]] = MappingProxyType({
    "all": (0, 1, 2, 3),
    "left": (0, 2),
    "right": (1, 3),
    "head_foot": (0, 1),
    "waist": (2, 3),
    "left_head_foot": (0,),
    "right_head_foot": (1,),
    "left_waist": (2,),
    "right_waist": (3,),
})
VOICE_PRESETS: Final[Mapping[str, tuple[int, int]]] = MappingProxyType({
    "sleep": (0, 0), "get_up": (17, 0), "relax": (10, 10), "tv": (20, 10), "reading": (17, 6),
})
SIDE_SCOPED_PRESETS: Final = frozenset(("tv", "reading"))


def rounded_firmness(value: float) -> int:
    return min(100, int((int(value) + 2) / 5) * 5)


def scanner_names(
    hass: HomeAssistant, address: str | None, device_name: str | None = None,
) -> tuple[str | None, ...]:
    """Collect live device, packet local, and advertised names from both HA caches."""
    infos = (
        tuple(
            info
            for connectable in (True, False)
            if (info := bluetooth.async_last_service_info(hass, address, connectable=connectable))
            is not None
        )
        if isinstance(address, str)
        else ()
    )
    return (
        device_name,
        *(advertised_local_name(info) for info in infos),
        *(info.name for info in infos),
    )


def receiver_version(
    hass: HomeAssistant,
    bed_type: str,
    address: str | None,
    *,
    device_name: str | None = None,
) -> int | None:
    """Resolve the verified P1 receiver version across setup, suggestions and runtime."""
    return APPS[bed_type].receiver_version(*scanner_names(hass, address, device_name))


@dataclass(frozen=True, slots=True)
class App:
    key: str
    format: wire.Format
    graphical_presets: Mapping[str, tuple[int, int]]
    reduced_presets: Mapping[str, tuple[int, int]]
    default_layout: Layout
    voice_presets: Mapping[str, tuple[int, int]]
    scoped_firmness_minimum: int
    execution: ExecutionCapabilities = NO_EXECUTION_CAPABILITIES

    @property
    def cisleep(self) -> bool:
        return self.key == CISLEEP

    @property
    def suffix_limits(self) -> bool:
        return self.format.all_frame_limits

    def version(self, name: str | None) -> int | None:
        """Classify only fresh P1 beds. Never carry route state from another receiver."""
        if not name:
            return None
        name = name.upper()
        if name.startswith("YZM"):
            if "_" in name:
                version = name.split("_", 2)[1][:2]
                if len(version) < 2:
                    return 1
                number = re.match(r"\s*[+-]?[0-9]+", version)
                return int(number[0]) if number else 0
            return None if "-" in name else 1
        if not self.cisleep and name.startswith("LF"):
            return 1
        return None

    def blocked_name(self, name: str) -> bool:
        upper = name.upper()
        return (
            upper.startswith(("YZT", "CL", "JR", "SJ", "IT", "XL"))
            or self.cisleep and upper.startswith("LF")
            or upper.startswith("YZM") and "-" in upper and "_" not in upper
        )

    def receiver_version(self, *names: str | None) -> int | None:
        """Qualify the same name evidence in discovery, setup and runtime."""
        if any(name and self.blocked_name(name) for name in names):
            return None
        return next(
            (version for name in names if (version := self.version(name)) is not None), None
        )

    def firmness_indices(self, version: int) -> tuple[int, ...]:
        if self.cisleep:
            return (0, 1, 2, 3) if version == 2 else (0, 1)
        if version in (36, 37, 38, 39):
            return ()
        return (0, 1, 2, 3) if version in (2, 6, 32) else (0, 1)

    def traction(self, version: int) -> bool:
        return version == 3 or not self.cisleep and version == 33


APPS: Final = {
    MINDCLOUD: App(
        MINDCLOUD, wire.Format(True, True, 3, False),
        MappingProxyType({"flat": (0, 0), "tv": (20, 10), "relax": (10, 10)}),
        MappingProxyType({}), Layout.MIRRORED, VOICE_PRESETS, 20,
        ExecutionCapabilities(hold="stream", hold_controls=frozenset(
            f"{axis}_{direction}" for axis in ("head", "foot", "right_head")
            for direction in ("up", "down")
        )),
    ),
    CISLEEP: App(
        CISLEEP, wire.Format(False, False, 20, True),
        MappingProxyType({"flat": (0, 0), "tv": (20, 10), "yoga": (10, 20), "phone": (17, 6), "free": (10, 10)}),
        MappingProxyType({"tv": (10, 5), "yoga": (5, 10), "free": (5, 5)}), Layout.SPLIT,
        MappingProxyType({**VOICE_PRESETS, "tv": (10, 0)}), 15,
    ),
}
ARROW_INTERVAL_MS: Final = 100
FITTING_TIMEOUT: Final = 120
FITTING_STAGES: Final = ((95, 255, 20), (10, 30, 80), (70, 90, 30))
FITTING_TARGETS: Final = (
    ((30, 35), (40, 45), (50, 55), (65, 70)),
    ((40, 40), (50, 55), (55, 60), (70, 75)),
    ((45, 45), (60, 65), (65, 70), (80, 85)),
    ((55, 55), (70, 75), (75, 80), (80, 85)),
    ((60, 60), (75, 80), (80, 85), (80, 85)),
)


MINDCLOUD_MODES: Final = MappingProxyType({
    "off": 0, "anti_snore": 1, "pregnancy": 4,
    "pregnancy_child": 8, "pregnancy_child_anti_snore": 9,
})
PLAIN_MODE_CODES: Final = frozenset(MINDCLOUD_MODES.values())


def fitting_target(weight: float, age: int, alternative: bool, sleep_position: int) -> int:
    """Evaluate the app's local table without storing any of its inputs."""
    weight_band = sum(weight >= threshold for threshold in (40, 60, 70, 80))
    age_band = sum(age >= threshold for threshold in (12, 19, 51))
    return FITTING_TARGETS[weight_band][age_band][int(alternative)] + (0, -15, -10)[sleep_position]
