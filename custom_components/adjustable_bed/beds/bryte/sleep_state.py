"""Side-specific state of a first-generation Bryte mattress."""

from typing import Final

from homeassistant.const import UnitOfTime

from ...card import CARD_CLIMATE
from ...codec.bryte import Side
from ...controller_state import StateKey
from ...profiles.bryte_sleep import Setting
from ..entity_specs import ControllerStateSensorSpec
from .state import RECOVERY, SURFACES


class SleepSurface:
    def __init__(self, side: Side) -> None:
        prefix = f"bryte_{side.name.lower()}_"
        shared = SURFACES[side]
        self.side = side
        self.firmness = shared.firmness
        self.occupancy = shared.occupancy
        self.pressures = shared.pressures
        self.motion = shared.motion
        self.remaining = shared.remaining
        self.duration = shared.duration
        self.wake_assist = shared.wake
        self.contour = StateKey[str | None](prefix + "contour")
        self.wave = StateKey[str | None](prefix + "wave")
        self.temperature = StateKey[str | None](prefix + "bed_temperature")
        self.boost = StateKey[str | None](prefix + "overnight_adjustment")
        self.program = StateKey[str | None](prefix + "temperature_program")
        self.program_remaining = StateKey[int | None](prefix + "temperature_remaining")
        self.before_bed = StateKey[str | None](prefix + "before_bed")
        self.overnight_level = StateKey[str | None](prefix + "overnight_level")
        self.switches: dict[int, StateKey[bool | None]] = {
            Setting.PRIVACY: StateKey[bool | None](prefix + "sleep_tracking"),
            Setting.SLEEP_ASSIST: StateKey[bool | None](prefix + "sleep_assist"),
            Setting.WAKE_ASSIST: self.wake_assist,
            Setting.OVERNIGHT: StateKey[bool | None](prefix + "overnight"),
            Setting.WAKE_WARMING: StateKey[bool | None](prefix + "wake_warming"),
            Setting.WAKE_WAVE: StateKey[bool | None](prefix + "wake_wave"),
        }

    def sensors(self) -> tuple[ControllerStateSensorSpec, ...]:
        def timer(key: StateKey[int | None], icon: str) -> ControllerStateSensorSpec:
            return ControllerStateSensorSpec(
                key, key, key, icon, UnitOfTime.SECONDS, entity_registry_enabled_default=True
            )

        occupancy, *pressures = (
            spec
            for spec in SURFACES[self.side].sensors()
            if spec.state_key == self.occupancy or spec.state_key in self.pressures
        )
        return (
            occupancy,
            ControllerStateSensorSpec(
                self.motion,
                self.motion,
                self.motion,
                "mdi:waves",
                attribute_keys=(self.duration,),
                entity_registry_enabled_default=True,
            ),
            timer(self.remaining, "mdi:timer"),
            ControllerStateSensorSpec(
                self.program,
                self.program,
                self.program,
                "mdi:thermostat",
                entity_registry_enabled_default=True,
                card=CARD_CLIMATE,
            ),
            timer(self.program_remaining, "mdi:timer"),
            *pressures,
        )


SLEEP: Final = {side: SleepSurface(side) for side in (Side.LEFT, Side.RIGHT)}
CHECK: Final = StateKey[str | None]("bryte_bed_check")
CHECK_PROBLEMS: Final = StateKey[list[str] | None]("problems")
CHECK_COUNT: Final = StateKey[int | None]("tests")
SENSORS: Final = (
    ControllerStateSensorSpec(RECOVERY, RECOVERY, RECOVERY, "mdi:restart"),
    ControllerStateSensorSpec(
        CHECK, CHECK, CHECK, "mdi:clipboard-check", attribute_keys=(CHECK_PROBLEMS, CHECK_COUNT)
    ),
    *(spec for surface in SLEEP.values() for spec in surface.sensors()),
)
