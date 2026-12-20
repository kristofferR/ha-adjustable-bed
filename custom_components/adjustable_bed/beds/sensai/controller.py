"""Home Assistant controls for one TSC SensAI Mattress receiver."""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING

from homeassistant.const import UnitOfTemperature, UnitOfTime

from ...card import CARD_CLIMATE, CARD_FIRMNESS, CARD_MASSAGE
from ...const import CONF_BLE_DEVICE_NAME
from ...errors import BedNotConnectedError, invalid
from ...profiles import sensai as app
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    ControllerTemperatureSpec,
    sleep_rate_sensor_spec,
)
from . import protocol, state
from .commands import Commands

if TYPE_CHECKING:
    from ..builder import BuildContext


async def build_controller(ctx: BuildContext) -> SensaiController:
    name = ctx.data.get(CONF_BLE_DEVICE_NAME)
    profile = app.identify(name)
    if profile is None or (ctx.client is not None and ctx.live_device_name != name):
        raise BedNotConnectedError("sensai_receiver")
    return SensaiController(ctx, profile)


def _bed(controller: BedController) -> MattressController:
    return require_controller(controller, MattressController)


class MattressController(Commands):
    """Shared entity shapes for the two mattress apps."""

    def __init__(self, ctx: BuildContext, profile: app.Profile) -> None:
        super().__init__(ctx, profile)
        self._reset_state()

    def controller_button_available(self, key: str) -> bool:
        return not key.startswith("sensai_right_preset_") or "right" in self.motor_sides

    def validate_button_press(self, key: str) -> None:
        if not self.controller_button_available(key):
            raise invalid("option_unavailable")

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return tuple(
            f"controller_number_{keys['right']}"
            for keys in state.LEVEL.values()
            if "right" not in self.motor_sides
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(self._buttons())

    def _buttons(self) -> Iterator[ControllerButtonSpec]:
        for side in self.motor_sides:
            for label, preset in app.PRESETS.items():
                button = catalog_button(
                    f"sensai_{side}_preset_{preset}",
                    f"{side.title()} {label.lower()}",
                    lambda c, s=side, p=preset: _bed(c).recall(s, p),
                    kind=Kind.PRESET,
                    requires_live_connection=side == "right",
                )
                if button is not None:
                    yield button
        if self.profile.motors:
            for enabled in (True, False):
                key = "sensai_lock" if enabled else "sensai_unlock"
                yield ControllerButtonSpec(
                    key,
                    "Enable child lock" if enabled else "Disable child lock",
                    lambda c, on=enabled: _bed(c).lock(on),
                    translation_key=key,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    config=True,
                    entity_registry_enabled_default=False,
                )
        # The stroke screen is independent of the Home motor tab and side tabs.
        limits = {
            f"{action} {axis} travel limit": protocol.limit(op, code)
            for axis, code in app.LIMIT_AXES.items()
            for action, op in app.LIMIT_ACTIONS.items()
        }
        limits["Reset all travel limits"] = protocol.RESET_LIMITS
        for label, frame in limits.items():
            button = catalog_button(
                "sensai_" + label.lower().replace(" ", "_"),
                label,
                lambda c, f=frame: _bed(c).write_command(f),
                kind=Kind.EXTRA,
                requires_confirmation=True,
                enforce_confirmation=True,
                config=True,
                enabled=False,
            )
            if button is not None:
                yield button
        for key, name, frame in (
            ("sensai_settings", "Refresh settings", protocol.SETTINGS),
            ("sensai_versions", "Refresh versions", protocol.VERSIONS),
        ):
            yield ControllerButtonSpec(
                key,
                name,
                lambda c, f=frame: _bed(c).write_command(f),
                translation_key=key,
                diagnostic=True,
                cancel_movement=False,
                inspection=True,
            )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(spec for side in self.profile.sides for spec in self._numbers(side))

    def _numbers(self, side: app.Side) -> Iterator[ControllerNumberSpec]:
        if side in self.motor_sides:
            for axis, keys in state.LEVEL.items():
                key = keys[side]
                yield ControllerNumberSpec(
                    key, key, key, *app.MOTOR_LEVEL, lambda c, v, a=axis: _bed(c).motor(side, a, v)
                )
        for zone in self.profile.zones:
            key = state.FIRMNESS[zone][side]
            yield ControllerNumberSpec(
                key,
                key,
                key,
                *app.FIRMNESS,
                lambda c, v, z=zone: _bed(c).firmness([f"{side}_{z}"], v),
                card=CARD_FIRMNESS,
            )
        if self.profile.heat:
            for zone in range(2):
                key = state.HEAT[zone][side]
                yield ControllerNumberSpec(
                    key,
                    key,
                    key,
                    *app.TILE_TEMPERATURE,
                    lambda c, v, z=zone: _bed(c).heat(side, z, False, v),
                    UnitOfTemperature.CELSIUS,
                    card=CARD_CLIMATE,
                )
                key = state.MINUTES[zone][side]
                yield ControllerNumberSpec(
                    key,
                    key,
                    key,
                    *app.TIMER_MINUTES,
                    lambda c, v, z=zone: _bed(c).heat(side, z, True, v),
                    UnitOfTime.MINUTES,
                    card=CARD_CLIMATE,
                )
        if self.profile.vibration:
            key = state.GEAR[side]
            yield ControllerNumberSpec(
                key,
                key,
                key,
                *app.VIBRATION_LEVEL,
                lambda c, v: _bed(c).knead(side, 10, round(v), state.GEAR[side](round(v))),
                card=CARD_MASSAGE,
            )
        if self.profile.pad:
            key = state.PAD_TIMER[side]
            yield ControllerNumberSpec(
                key,
                key,
                key,
                *app.TIMER_MINUTES,
                lambda c, v: _bed(c).pad(side, 0xE3, round(v), state.PAD_TIMER[side](round(v))),
                UnitOfTime.MINUTES,
                card=CARD_CLIMATE,
            )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return tuple(spec for side in self.profile.sides for spec in self._switches(side))

    def _switches(self, side: app.Side) -> Iterator[ControllerSwitchSpec]:
        if self.profile.alarms:
            for slot, keys in enumerate(state.ALARM):
                key = keys[side]
                yield ControllerSwitchSpec(
                    key,
                    key,
                    lambda c, on, i=slot: _bed(c).set_alarm_slot(side, i, on),
                    state_key=state.ENABLED[slot][side],
                    icon="mdi:alarm",
                    cancel_running=False,
                )
        if self.profile.zones:
            for field, key in ((0, state.AUTO[side]), (2, state.SNORE[side])):
                yield ControllerSwitchSpec(
                    key,
                    key,
                    lambda c, on, f=field, k=key: _bed(c).air(side, f, int(on), k(on)),
                    state_key=key,
                    card=CARD_FIRMNESS,
                )
        if self.profile.knead:
            key = state.CALM[side]
            yield ControllerSwitchSpec(
                key,
                key,
                lambda c, on: _bed(c).knead(side, 0, int(on), state.CALM[side](on)),
                state_key=key,
                card=CARD_MASSAGE,
            )
        if self.profile.vibration:
            key = state.VIBRATION[side]
            yield ControllerSwitchSpec(
                key,
                key,
                lambda c, on: _bed(c).knead(side, 8, int(on), state.VIBRATION[side](on)),
                state_key=key,
                card=CARD_MASSAGE,
            )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(spec for side in self.profile.sides for spec in self._selects(side))

    def _selects(self, side: app.Side) -> Iterator[ControllerSelectSpec]:
        key = state.INTENSITY[side]
        yield ControllerSelectSpec(
            key, key, key, app.INTENSITY, lambda c, v: _bed(c).intensity(side, v)
        )
        if self.profile.zones:
            key = state.AIR[side]
            yield ControllerSelectSpec(
                key,
                key,
                key,
                app.AIR_MODES,
                lambda c, v: _bed(c).air(side, 1, app.AIR_MODES.index(v), state.AIR[side](v)),
                card=CARD_FIRMNESS,
            )
        if self.profile.knead:
            key = state.KNEAD[side]
            yield ControllerSelectSpec(
                key,
                key,
                key,
                app.KNEAD_MODES,
                lambda c, v: _bed(c).knead(side, 4, app.KNEAD_MODES.index(v), state.KNEAD[side](v)),
                card=CARD_MASSAGE,
            )
        if self.profile.pad:
            key = state.PAD_MODE[side]
            yield ControllerSelectSpec(
                key,
                key,
                key,
                app.PAD_MODES,
                lambda c, v: _bed(c).pad(
                    side, 0xE2, 1 + app.PAD_MODES.index(v), state.PAD_MODE[side](v)
                ),
                card=CARD_CLIMATE,
            )
            key = state.DIRECTION[side]
            yield ControllerSelectSpec(
                key,
                key,
                key,
                ("heating", "cooling"),
                lambda c, v: _bed(c).pad(side, 0xE5, int(v == "heating"), state.DIRECTION[side](v)),
                card=CARD_CLIMATE,
            )

    @property
    def controller_temperature_specs(self) -> tuple[ControllerTemperatureSpec, ...]:
        return tuple(
            ControllerTemperatureSpec(
                state.POWER[side],
                state.POWER[side],
                state.CURRENT[side],
                state.TARGET[side],
                *app.PAD_TEMPERATURE,
                lambda c, power, target, s=side: _bed(c).pad_climate(s, power, target),
            )
            for side in self.profile.sides
            if self.profile.pad
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if self.profile.pad:
            return tuple(
                ControllerStateBinarySensorSpec(
                    key,
                    key,
                    key,
                    "mdi:water-alert",
                    entity_registry_enabled_default=True,
                )
                for key in state.WATER_ALERT.values()
            )
        keys = [state.LOCK] if self.profile.motors else []
        if self.profile.heat:
            keys.extend(zone[side] for zone in state.HEATING for side in self.profile.sides)
        return tuple(
            ControllerStateBinarySensorSpec(
                key,
                key,
                key,
                "mdi:lock" if key == state.LOCK else "mdi:radiator",
                entity_registry_enabled_default=True,
            )
            for key in keys
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(self._sensors())

    def _sensors(self) -> Iterator[ControllerStateSensorSpec]:
        for key in (state.FIRMWARE, state.BLUETOOTH):
            yield ControllerStateSensorSpec(key, key, key, "mdi:information")
        if self.profile.motors:
            yield ControllerStateSensorSpec(
                state.MOTOR_COUNT, state.MOTOR_COUNT, state.MOTOR_COUNT, "mdi:engine"
            )
        for side in self.profile.sides:
            window = state.WINDOW[side]
            yield ControllerStateSensorSpec(window, window, window, "mdi:sleep")
            if self.profile.alarms:
                for slot in state.ALARM:
                    alarm = slot[side]
                    yield ControllerStateSensorSpec(alarm, alarm, alarm, "mdi:alarm")
            if side in self.motor_sides:
                preset = state.PRESET[side]
                yield ControllerStateSensorSpec(
                    preset, preset, preset, "mdi:bed", entity_registry_enabled_default=True
                )
            for zone in self.profile.zones:
                pressure = state.PRESSURE[zone][side]
                yield ControllerStateSensorSpec(pressure, pressure, pressure, "mdi:gauge")
            if self.profile.rates:
                yield sleep_rate_sensor_spec(
                    "heart_rate", state.HEART[side], state.HEART[side], side
                )
                yield sleep_rate_sensor_spec(
                    "breathing_rate", state.BREATH[side], state.BREATH[side], side
                )


class SensaiController(MattressController):
    """TSC SensAI Mattress 1.9."""
