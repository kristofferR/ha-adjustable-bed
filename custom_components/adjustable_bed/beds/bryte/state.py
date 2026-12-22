"""Side-specific Bryte feedback. Air pressure and requested firmness have different units."""

from typing import Final

from homeassistant.const import UnitOfPressure, UnitOfTime

from ...codec.bryte import Side
from ...controller_state import StateKey
from ..entity_specs import ControllerStateSensorSpec


class Surface:
    def __init__(self, side: Side) -> None:
        prefix = f"bryte_{side.name.lower()}_"
        self.firmness = StateKey[int | None](prefix + "firmness")
        self.offset = StateKey[str | None](prefix + "offset")
        self.wake = StateKey[bool | None](prefix + "wake")
        self.occupancy = StateKey[str | None](prefix + "occupancy")
        self.motion = StateKey[str | None](prefix + "motion")
        self.remaining = StateKey[int | None](prefix + "remaining")
        self.duration = StateKey[int | None](prefix + "duration")
        self.adjustment = StateKey[str | None](prefix + "adjustment")
        self.estimate = StateKey[int | None](prefix + "estimate")
        self.start = StateKey[int | None](prefix + "start")
        self.end = StateKey[int | None](prefix + "end")
        self.saved = StateKey[bool | None](prefix + "saved")
        self.targets = StateKey[tuple[int, ...] | None](prefix + "targets")
        self.mode = StateKey[str | None](prefix + "climate_mode")
        self.temperature = StateKey[float | None](prefix + "temperature")
        self.pressures = tuple(
            StateKey[float | None](prefix + f"pressure_{i}") for i in range(1, 9)
        )

    def sensors(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(self.occupancy, self.occupancy, self.occupancy, "mdi:bed"),
            ControllerStateSensorSpec(
                self.motion,
                self.motion,
                self.motion,
                "mdi:waves",
                attribute_keys=(self.duration,),
                entity_registry_enabled_default=True,
            ),
            ControllerStateSensorSpec(
                self.remaining,
                self.remaining,
                self.remaining,
                "mdi:timer",
                UnitOfTime.SECONDS,
                entity_registry_enabled_default=True,
            ),
            ControllerStateSensorSpec(
                self.adjustment,
                self.adjustment,
                self.adjustment,
                "mdi:bed",
                attribute_keys=(self.estimate, self.start, self.end, self.saved, self.targets),
                entity_registry_enabled_default=True,
            ),
            ControllerStateSensorSpec(
                self.mode, self.mode, self.mode, "mdi:fan", attribute_keys=(self.temperature,)
            ),
            *(
                ControllerStateSensorSpec(key, key, key, "mdi:gauge", UnitOfPressure.PSI)
                for key in self.pressures
            ),
        )


SURFACES: Final = {side: Surface(side) for side in (Side.LEFT, Side.RIGHT)}
REPORTING: Final = StateKey[bool | None]("bryte_pressure_reporting")
PACKAGE: Final = StateKey[str | None]("bryte_package")
RECOVERY: Final = StateKey[bool | None]("bryte_recovery")
REACHABLE: Final = StateKey[bool | None]("bryte_reachable")
SENSORS: Final = (
    ControllerStateSensorSpec(PACKAGE, PACKAGE, PACKAGE, "mdi:package-variant"),
    ControllerStateSensorSpec(RECOVERY, RECOVERY, RECOVERY, "mdi:restart"),
    ControllerStateSensorSpec(REACHABLE, REACHABLE, REACHABLE, "mdi:cloud-check"),
    *(spec for surface in SURFACES.values() for spec in surface.sensors()),
)
