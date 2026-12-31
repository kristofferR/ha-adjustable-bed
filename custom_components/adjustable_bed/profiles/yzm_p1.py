"""iPhone app dispatchers for direct YZM orders and LDFY's alternate receivers."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

from homeassistant.components import bluetooth

from ..bluetooth_transport import advertised_local_name
from ..codec import ai_zhimian
from ..codec import yzm_p1 as wire
from ..execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

MINDCLOUD: Final = "mindcloud"
CISLEEP: Final = "cisleep"
YUNZHIMIAN: Final = "yunzhimian"
LDFY: Final = "ldfy"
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
LDFY_LAYOUTS: Final = {key: label for key, label in LAYOUTS.items() if key != Layout.SPLIT}


@dataclass(frozen=True, slots=True)
class Endpoint:
    services: tuple[str, ...]
    write: str
    notify: str


P1: Final = Endpoint((wire.SERVICE,), wire.WRITE, wire.NOTIFY)
ECBED: Final = Endpoint(
    ("6e403601-b5a3-f393-e0a9-e50e24dcca9e",),
    "6e403602-b5a3-f393-e0a9-e50e24dcca9e", "6e403603-b5a3-f393-e0a9-e50e24dcca9e",
)
OKIN: Final = Endpoint(
    ("0000ffe0-0000-1000-8000-00805f9b34fb", "0000ffe5-0000-1000-8000-00805f9b34fb"),
    "0000ffe9-0000-1000-8000-00805f9b34fb", "0000ffe4-0000-1000-8000-00805f9b34fb",
)
INDEXED_DELAY: Final = 0.1


@dataclass(frozen=True, slots=True)
class Receiver:
    endpoint: Endpoint = P1
    version: int = 1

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
SCREEN_PRESETS: Final = MappingProxyType({
    "gold": (5, 0), "leg_relax": (0, 20), "flat": (0, 0),
    "reading": (20, 20), "relax": (10, 20), "get_up": (20, 0),
})
YUN_PRESETS: Final = MappingProxyType({
    "gold": (5, 0), "leg_relax": (0, 20), "relax": (10, 10), "tv": (20, 10),
    "reading": (20, 10), "get_up": (15, 3), "sleep": (0, 0),
})
LDFY_PRESETS: Final = MappingProxyType({
    **SCREEN_PRESETS, "sleep": (0, 0), "tv": (20, 10), "anti_snore": (6, 0),
})
YUN_LONG_TAIL: Final = frozenset(("gold", "leg_relax", "relax"))
WAKE_LEVELS: Final = {"wake_low": 3, "wake_medium": 5, "wake_high": 7}
SNORE_LEVELS: Final = (3, 5, 7)
SNORE_SECONDS: Final = (*range(60, 541, 60), *range(600, 3001, 600), *range(3600, 28801, 3600))


def rounded_firmness(value: float) -> int:
    return min(100, int((int(value) + 2) / 5) * 5)


def receiver(
    hass: HomeAssistant, bed_type: str, address: str | None, *, device_name: str | None = None,
    manufacturer_data: Mapping[int, bytes] | None = None,
) -> Receiver | None:
    """Use both HA scanner caches for setup, reconfiguration and live control."""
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
    if bed_type == YUNZHIMIAN and any(
        protected_record(info.manufacturer_data) for info in infos
    ):
        return None
    names = (
        device_name,
        *(advertised_local_name(info) for info in infos),
        *(info.name for info in infos),
    )
    return APPS[bed_type].receiver(*names, manufacturer_data=manufacturer_data)


def protected_record(records: Mapping[int, bytes] | None) -> bool:
    """Any one of the three manufacturer formats rules out Yunzhimian's direct path."""
    return any(ai_zhimian.matches(company, payload) for company, payload in (records or {}).items())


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
    def mindcloud(self) -> bool:
        return self.key == MINDCLOUD

    @property
    def ldfy(self) -> bool:
        return self.key == LDFY

    @property
    def yunzhimian(self) -> bool:
        return self.key == YUNZHIMIAN

    @property
    def snapshots(self) -> bool:
        return self.ldfy or self.yunzhimian

    @property
    def suffix_limits(self) -> bool:
        return self.format.all_frame_limits

    def version(self, name: str | None) -> int | None:
        """Classify only fresh P1 beds. Never carry route state from another receiver."""
        if not name:
            return None
        name = name.upper()
        if name.startswith("YZM") or self.ldfy and name.startswith(("LF", "Z012")):
            if "_" in name:
                version = name.split("_", 2)[1][:2]
                if len(version) < 2:
                    return 1
                number = re.match(r"\s*[+-]?[0-9]+", version)
                return int(number[0]) if number else 0
            return None if "-" in name else 1
        if self.mindcloud and name.startswith("LF"):
            return 1
        return None

    def blocked_name(self, name: str) -> bool:
        upper = name.upper()
        return (
            upper.startswith(("YZT", "CL", "JR", "SJ", "IT", "XL"))
            or self.cisleep and upper.startswith("LF")
            or upper.startswith("YZM") and "-" in upper and "_" not in upper
        )

    def receiver(
        self, *names: str | None, manufacturer_data: Mapping[int, bytes] | None = None,
    ) -> Receiver | None:
        """Qualify the same name evidence in discovery, setup and runtime."""
        if self.yunzhimian:
            # Only the fresh model's fallback selects P1. Every recognized prefix
            # is a different device type or uses a protected writer.
            if protected_record(manufacturer_data) or any(
                name and name.upper().startswith((
                    "YZM", "YST", "YQAB4C", "SLFC", "XG0", "CL", "IT", "JR", "SJ", "XL", "YSF",
                )) for name in names
            ):
                return None
            return Receiver() if any(
                name and name.strip() and not re.fullmatch(r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}", name)
                for name in names
            ) else None
        if any(name and self.blocked_name(name) for name in names):
            return None
        found: Receiver | None = None
        for name in names:
            if not name:
                continue
            upper = name.upper()
            if self.ldfy and upper.startswith("ECBED"):
                candidate = Receiver(ECBED, 3)
            elif self.ldfy and upper.startswith("OKIN"):
                candidate = Receiver(OKIN, 4)
            elif self.ldfy and upper.startswith(("LF", "Z012")) and "-" in name and "_" not in name:
                return None
            elif (version := self.version(name)) is not None:
                candidate = Receiver(P1, version)
            else:
                continue
            if found and found.endpoint != candidate.endpoint:
                return None
            found = found or candidate
        return found

    def firmness_indices(self, version: int) -> tuple[int, ...]:
        if self.ldfy:
            return ()
        if self.yunzhimian:
            return (0, 1)
        if self.cisleep:
            return (0, 1, 2, 3) if version == 2 else (0, 1)
        if version in (36, 37, 38, 39):
            return ()
        return (0, 1, 2, 3) if version in (2, 6, 32) else (0, 1)

    def traction(self, version: int) -> bool:
        return self.mindcloud and version in (3, 33) or self.cisleep and version == 3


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
    YUNZHIMIAN: App(
        YUNZHIMIAN, wire.Format(False, False, 0, False),
        SCREEN_PRESETS, MappingProxyType({}), Layout.MIRRORED, YUN_PRESETS, 15,
    ),
    LDFY: App(
        LDFY, wire.Format(False, False, 3, False, (20, 20)),
        SCREEN_PRESETS, MappingProxyType({}), Layout.MIRRORED, LDFY_PRESETS, 15,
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
