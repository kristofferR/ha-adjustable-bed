"""Native Home Assistant controls and state shared by the Luna mattresses."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal

from ...alarm import AlarmCapability
from ...controller_state import StateKey
from ..base import require_controller
from ..entity_specs import (
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from .transport import LunaController

type Side = Literal["left", "right"]
SIDES: Final[tuple[Side, Side]] = ("left", "right")
ZONES: Final = ("neck", "back", "waist", "hip", "legs", "feet")
MODE: Final = {side: StateKey[str | None](f"luna_{side}_mode") for side in SIDES}
SNORE: Final = {side: StateKey[bool | None](f"luna_{side}_snore") for side in SIDES}
OCCUPIED: Final = {side: StateKey[bool | None](f"luna_{side}_presence") for side in SIDES}
HEART_RATE: Final = {side: StateKey[int | None](f"luna_{side}_heart_rate") for side in SIDES}
BREATH_RATE: Final = {side: StateKey[int | None](f"luna_{side}_breathing_rate") for side in SIDES}
FIRMNESS: Final = {
    (side, zone): StateKey[int | None](f"luna_{side}_{name}_firmness")
    for side in SIDES for zone, name in enumerate(ZONES)
}


class LunaMattressController(LunaController):
    """Use one physical receiver with separate left and right properties."""

    modes: Mapping[str, int]
    alarm_slots: int

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            weekdays=True, slots=self.alarm_slots, requires_slot=True,
            mattress_sides=SIDES,
        )

    async def _set_firmness(self, side: Side, zone: int, value: float) -> None:
        raise NotImplementedError

    async def _set_mode(self, side: Side, mode: str) -> None:
        raise NotImplementedError

    async def _set_snore(self, side: Side, enabled: bool) -> None:
        raise NotImplementedError

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                str(key), str(key), key, 10, 100, 1,
                lambda ctrl, value, side=side, zone=zone: require_controller(
                    ctrl, LunaMattressController,
                )._set_firmness(side, zone, value),
            )
            for (side, zone), key in FIRMNESS.items()
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            ControllerSelectSpec(
                str(key), str(key), key, tuple(self.modes),
                lambda ctrl, mode, side=side: require_controller(ctrl, LunaMattressController)._set_mode(side, mode),
            )
            for side, key in MODE.items()
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return tuple(
            ControllerSwitchSpec(
                str(key), str(key),
                lambda ctrl, enabled, side=side: require_controller(ctrl, LunaMattressController)._set_snore(side, enabled),
                state_key=key, icon="mdi:sleep",
            )
            for side, key in SNORE.items()
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            spec for side in SIDES for spec in (
                sleep_rate_sensor_spec("heart_rate", str(HEART_RATE[side]), HEART_RATE[side], side),
                sleep_rate_sensor_spec("breathing_rate", str(BREATH_RATE[side]), BREATH_RATE[side], side),
            )
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            sleep_flag_binary_sensor_spec("bed_presence", str(OCCUPIED[side]), OCCUPIED[side], side)
            for side in SIDES
        )
