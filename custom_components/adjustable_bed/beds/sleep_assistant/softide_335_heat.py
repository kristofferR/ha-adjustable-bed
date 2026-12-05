"""The two independently controlled heating zones on Softide 3.3.5."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import UnitOfTime

from ...card import CARD_CLIMATE
from ...codec.sleep_assistant import SoftideHeatZone
from ...controller_state import StateKey
from ..entity_specs import (
    ControllerNumberSpec,
    ControllerStateSensorSpec,
    ControllerTemperatureSpec,
)

if TYPE_CHECKING:
    from ..base import BedController

MIN_TEMPERATURE: Final = 25
MAX_TEMPERATURE: Final = 45
MIN_MINUTES: Final = 30
MAX_MINUTES: Final = 480


@dataclass(frozen=True, slots=True)
class Zone:
    power: StateKey[bool | None]
    actual: StateKey[float | None]
    target: StateKey[float | None]
    duration: StateKey[int | None]
    remaining: StateKey[int | None]


ZONES: Final[dict[SoftideHeatZone, Zone]] = {
    name: Zone(
        StateKey(f"softide_335_{name}_heat_power"),
        StateKey(f"softide_335_{name}_heat_actual"),
        StateKey(f"softide_335_{name}_heat_target"),
        StateKey(f"softide_335_{name}_heat_duration"),
        StateKey(f"softide_335_{name}_heat_remaining"),
    )
    for name in ("waist", "foot")
}


def temperature_spec(
    zone: SoftideHeatZone,
    set_fn: Callable[[BedController, bool | None, float | None], Coroutine[Any, Any, None]],
) -> ControllerTemperatureSpec:
    state = ZONES[zone]
    return ControllerTemperatureSpec(
        f"softide_335_{zone}_heat",
        state.power,
        state.actual,
        state.target,
        MIN_TEMPERATURE,
        MAX_TEMPERATURE,
        1,
        set_fn,
        heating_only=True,
    )


def timer_spec(
    zone: SoftideHeatZone,
    set_fn: Callable[[BedController, float], Awaitable[None]],
) -> ControllerNumberSpec:
    key = f"softide_335_{zone}_heat_duration"
    return ControllerNumberSpec(
        key,
        key,
        ZONES[zone].duration,
        MIN_MINUTES,
        MAX_MINUTES,
        MIN_MINUTES,
        set_fn,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        assumed_state=True,
        card=CARD_CLIMATE,
    )


def remaining_spec(zone: SoftideHeatZone) -> ControllerStateSensorSpec:
    key = f"softide_335_{zone}_heat_remaining"
    return ControllerStateSensorSpec(
        key,
        key,
        ZONES[zone].remaining,
        "mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        card=CARD_CLIMATE,
        entity_registry_enabled_default=True,
        entity_category=None,
    )
