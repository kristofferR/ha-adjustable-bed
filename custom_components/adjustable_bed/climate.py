"""Climate entities for Adjustable Bed integration."""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityDescription,
)
from homeassistant.components.climate.const import (
    ClimateEntityFeature,
    ClimateServiceArgument,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback

from .card import CARD_CLIMATE
from .controller_state import AnyStateKey, ControllerState, StateKey, sided
from .entity import AdjustableBedEntity
from .entity_discovery import async_setup_dynamic_entities, reconciles_on_link
from .entity_runtime import EntityRuntime, named_for_side, own_sides
from .entity_sweep import PlatformEntities, records_entities
from .errors import invalid
from .paired_coordinator import entity_runtimes
from .runtime_data import entry_runtime
from .state_keys import (
    FOOTWARMING_HVAC_MODE,
    FOOTWARMING_LEVEL,
    FOOTWARMING_PRESET,
    FOOTWARMING_REMAINING_TIME_MINUTES,
    FOOTWARMING_TIMER_OPTION,
    FOOTWARMING_TOTAL_REMAINING_TIME_MINUTES,
    SLEEP_NUMBER_SIDE,
    THERMAL_BACKEND,
    THERMAL_HVAC_MODE,
    THERMAL_MODE,
    THERMAL_PRESET,
    THERMAL_REMAINING_TIME_MINUTES,
    THERMAL_RESUME_PRESET_COOL,
    THERMAL_RESUME_PRESET_HEAT,
    THERMAL_SUPPORTS_HEATING,
    THERMAL_TIMER_OPTION,
)

if TYPE_CHECKING:
    from .beds.base import BedController
    from .beds.entity_specs import ControllerTemperatureSpec

_LOGGER = logging.getLogger(__name__)

_THERMAL_CLIMATE_PRESETS_BASE: tuple[str, ...] = ("low", "medium", "high")
# `boost` corresponds to Heidi's SPECIAL_HIGH_COOLING ThermalMode and is
# strictly cooling-only (no heating equivalent in the SleepIQ enum). It must
# never be forwarded to the controller while the entity is in HEAT mode.
_THERMAL_CLIMATE_BOOST_PRESET: str = "boost"
_THERMAL_CLIMATE_HEAT_FALLBACK_PRESET: str = "high"


@dataclass(frozen=True, kw_only=True)
class AdjustableBedClimateEntityDescription(ClimateEntityDescription):
    """Describes an Adjustable Bed climate entity."""

    is_supported: Callable[[BedController], bool]
    hvac_state_key: StateKey[str]
    preset_state_key: StateKey[str | None]
    timer_state_key: StateKey[str | None]
    remaining_time_key: StateKey[int]
    total_remaining_time_key: StateKey[int] | None = None
    raw_mode_state_key: AnyStateKey | None = None
    supports_heat: bool
    supports_cool: bool
    turn_on_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    turn_off_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    set_preset_fn: Callable[[BedController, str], Coroutine[Any, Any, None]]
    base_preset_modes: tuple[str, ...]
    side: str | None = None
    supports_heating_state_key: StateKey[bool] | None = None
    backend_state_key: StateKey[str | None] | None = None


SLEEP_NUMBER_THERMAL_CLIMATE_DESCRIPTION = AdjustableBedClimateEntityDescription(
    key="sleep_number_thermal_climate",
    translation_key="sleep_number_thermal_climate",
    icon="mdi:thermometer",
    is_supported=lambda c: c.supports_thermal_climate,
    hvac_state_key=THERMAL_HVAC_MODE,
    preset_state_key=THERMAL_PRESET,
    timer_state_key=THERMAL_TIMER_OPTION,
    remaining_time_key=THERMAL_REMAINING_TIME_MINUTES,
    raw_mode_state_key=THERMAL_MODE,
    supports_heat=True,
    supports_cool=True,
    turn_on_fn=lambda c: c.turn_thermal_on(),
    turn_off_fn=lambda c: c.turn_thermal_off(),
    set_preset_fn=lambda c, preset: c.set_thermal_preset(preset),
    base_preset_modes=_THERMAL_CLIMATE_PRESETS_BASE,
    supports_heating_state_key=THERMAL_SUPPORTS_HEATING,
    backend_state_key=THERMAL_BACKEND,
)

FOOTWARMING_CLIMATE_DESCRIPTION = AdjustableBedClimateEntityDescription(
    key="footwarming_climate",
    translation_key="footwarming_climate",
    icon="mdi:foot-print",
    is_supported=lambda c: c.supports_footwarming_climate,
    hvac_state_key=FOOTWARMING_HVAC_MODE,
    preset_state_key=FOOTWARMING_PRESET,
    timer_state_key=FOOTWARMING_TIMER_OPTION,
    remaining_time_key=FOOTWARMING_REMAINING_TIME_MINUTES,
    total_remaining_time_key=FOOTWARMING_TOTAL_REMAINING_TIME_MINUTES,
    raw_mode_state_key=FOOTWARMING_LEVEL,
    supports_heat=True,
    supports_cool=False,
    turn_on_fn=lambda c: c.turn_footwarming_on(),
    turn_off_fn=lambda c: c.turn_footwarming_off(),
    set_preset_fn=lambda c, preset: c.set_footwarming_preset(preset),
    base_preset_modes=_THERMAL_CLIMATE_PRESETS_BASE,
)


def _build_side_thermal_climate_description(side: str) -> AdjustableBedClimateEntityDescription:
    """Build the side-specific Sleep Number thermal climate description."""
    return AdjustableBedClimateEntityDescription(
        key=f"sleep_number_thermal_climate_{side}",
        translation_key=f"sleep_number_thermal_climate_{side}",
        icon=SLEEP_NUMBER_THERMAL_CLIMATE_DESCRIPTION.icon,
        is_supported=SLEEP_NUMBER_THERMAL_CLIMATE_DESCRIPTION.is_supported,
        hvac_state_key=sided(THERMAL_HVAC_MODE, side),
        preset_state_key=sided(THERMAL_PRESET, side),
        timer_state_key=sided(THERMAL_TIMER_OPTION, side),
        remaining_time_key=sided(THERMAL_REMAINING_TIME_MINUTES, side),
        raw_mode_state_key=sided(THERMAL_MODE, side),
        supports_heat=True,
        supports_cool=True,
        turn_on_fn=lambda c: c.turn_thermal_on_for_side(side),
        turn_off_fn=lambda c: c.turn_thermal_off_for_side(side),
        set_preset_fn=lambda c, preset: c.set_thermal_preset_for_side(side, preset),
        base_preset_modes=_THERMAL_CLIMATE_PRESETS_BASE,
        side=side,
        supports_heating_state_key=sided(THERMAL_SUPPORTS_HEATING, side),
        backend_state_key=sided(THERMAL_BACKEND, side),
    )


def _build_side_footwarming_climate_description(
    side: str,
) -> AdjustableBedClimateEntityDescription:
    """Build the side-specific footwarming climate description."""
    return AdjustableBedClimateEntityDescription(
        key=f"footwarming_climate_{side}",
        translation_key=f"footwarming_climate_{side}",
        icon=FOOTWARMING_CLIMATE_DESCRIPTION.icon,
        is_supported=FOOTWARMING_CLIMATE_DESCRIPTION.is_supported,
        hvac_state_key=sided(FOOTWARMING_HVAC_MODE, side),
        preset_state_key=sided(FOOTWARMING_PRESET, side),
        timer_state_key=sided(FOOTWARMING_TIMER_OPTION, side),
        remaining_time_key=sided(FOOTWARMING_REMAINING_TIME_MINUTES, side),
        total_remaining_time_key=sided(FOOTWARMING_TOTAL_REMAINING_TIME_MINUTES, side),
        raw_mode_state_key=sided(FOOTWARMING_LEVEL, side),
        supports_heat=True,
        supports_cool=False,
        turn_on_fn=lambda c: c.turn_footwarming_on_for_side(side),
        turn_off_fn=lambda c: c.turn_footwarming_off_for_side(side),
        set_preset_fn=lambda c, preset: c.set_footwarming_preset_for_side(side, preset),
        base_preset_modes=_THERMAL_CLIMATE_PRESETS_BASE,
        side=side,
    )


@records_entities(Platform.CLIMATE)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up Adjustable Bed climate entities."""
    for runtime in entity_runtimes(entry_runtime(hass, entry.entry_id)):
        if reconciles_on_link(runtime.capability_controller):
            async_setup_dynamic_entities(
                entry, runtime, async_add_entities, partial(_climate_entities_for, hass, runtime)
            )
        else:
            async_add_entities(_climate_entities_for(hass, runtime))


def _climate_entities_for(
    hass: HomeAssistant, coordinator: EntityRuntime
) -> list[ClimateEntity]:
    """Build climate entities for a single (child or standalone) coordinator."""
    controller = coordinator.capability_controller
    if controller is None:
        return []

    entities: list[ClimateEntity] = [
        AdjustableBedTemperatureClimate(coordinator, spec)
        for spec in controller.controller_temperature_specs
    ]

    thermal_sides = own_sides(coordinator, controller.thermal_climate_sides)
    if thermal_sides:
        entities.extend(
            AdjustableBedClimate(
                coordinator,
                named_for_side(coordinator, _build_side_thermal_climate_description(side), side),
            )
            for side in thermal_sides
        )
    elif SLEEP_NUMBER_THERMAL_CLIMATE_DESCRIPTION.is_supported(controller):
        entities.append(AdjustableBedClimate(coordinator, SLEEP_NUMBER_THERMAL_CLIMATE_DESCRIPTION))

    footwarming_sides = own_sides(coordinator, controller.footwarming_climate_sides)
    if footwarming_sides:
        entities.extend(
            AdjustableBedClimate(
                coordinator,
                named_for_side(coordinator, _build_side_footwarming_climate_description(side), side),
            )
            for side in footwarming_sides
        )
    elif FOOTWARMING_CLIMATE_DESCRIPTION.is_supported(controller):
        entities.append(AdjustableBedClimate(coordinator, FOOTWARMING_CLIMATE_DESCRIPTION))

    return entities


class AdjustableBedClimate(AdjustableBedEntity, ClimateEntity):
    """Climate entity backed by controller-state updates."""

    def _get_thermal_resume_preset(self, hvac_mode: HVACMode) -> str:
        """Return the cached resume preset for the requested HVAC mode."""
        key = (
            THERMAL_RESUME_PRESET_HEAT
            if hvac_mode == HVACMode.HEAT
            else THERMAL_RESUME_PRESET_COOL
        )
        preset = self._coordinator.controller_state.get(
            sided(key, self.entity_description.side)
        )
        if preset:
            return preset
        return "low"

    entity_description: AdjustableBedClimateEntityDescription

    # These entities report no temperatures; ClimateEntity still requires a unit.
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedClimateEntityDescription,
    ) -> None:
        """Initialize the climate entity."""
        super().__init__(coordinator, CARD_CLIMATE)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        self._attr_supported_features = (
            ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        self._unregister_callback: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Register for controller-state updates."""
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_controller_state_update
        )

    async def async_will_remove_from_hass(self) -> None:
        """Clean up when the entity is removed."""
        if self._unregister_callback:
            self._unregister_callback()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        """Write state when the controller publishes climate changes."""
        relevant_keys: set[AnyStateKey] = {
            self.entity_description.hvac_state_key,
            self.entity_description.preset_state_key,
            self.entity_description.timer_state_key,
            self.entity_description.remaining_time_key,
        }
        if self.entity_description.total_remaining_time_key is not None:
            relevant_keys.add(self.entity_description.total_remaining_time_key)
        if self.entity_description.raw_mode_state_key is not None:
            relevant_keys.add(self.entity_description.raw_mode_state_key)
        if self.entity_description.supports_heating_state_key is not None:
            relevant_keys.add(self.entity_description.supports_heating_state_key)
        if self.entity_description.backend_state_key is not None:
            relevant_keys.add(self.entity_description.backend_state_key)
        if relevant_keys & state.keys():
            self.async_write_ha_state()

    @property
    def hvac_modes(self) -> list[HVACMode]:
        """Return the HVAC modes available for this entity's current backend."""
        modes: list[HVACMode] = [HVACMode.OFF]
        if self.entity_description.supports_cool and self._backend_supports_cooling():
            modes.append(HVACMode.COOL)
        if self.entity_description.supports_heat and self._backend_supports_heating():
            modes.append(HVACMode.HEAT)
        return modes

    @property
    def preset_modes(self) -> list[str]:
        """Return available preset modes, expanding boost when valid.

        ``boost`` is only meaningful for the cooling path (Heidi's
        SPECIAL_HIGH_COOLING). It is hidden when the entity is currently in
        HEAT mode so the UI cannot offer impossible combinations.
        """
        presets = list(self.entity_description.base_preset_modes)
        if (
            self.entity_description.key.startswith("sleep_number_thermal_climate")
            and self._backend_supports_heating()
            and self.hvac_mode != HVACMode.HEAT
        ):
            presets.append(_THERMAL_CLIMATE_BOOST_PRESET)
        return presets

    def _backend_supports_heating(self) -> bool:
        """Return True when the backend supports HVAC HEAT."""
        if not self.entity_description.supports_heat:
            return False
        if self.entity_description.supports_heating_state_key is not None:
            return bool(
                self._coordinator.controller_state.get(
                    self.entity_description.supports_heating_state_key
                )
            )
        return True

    def _backend_supports_cooling(self) -> bool:
        """Return True when the backend supports HVAC COOL."""
        return self.entity_description.supports_cool

    @property
    def hvac_mode(self) -> HVACMode:
        """Return the current HVAC mode."""
        mode = self._coordinator.controller_state.get(self.entity_description.hvac_state_key)
        if mode == HVACMode.COOL.value and self._backend_supports_cooling():
            return HVACMode.COOL
        if mode == HVACMode.HEAT.value and self._backend_supports_heating():
            return HVACMode.HEAT
        return HVACMode.OFF

    @property
    def preset_mode(self) -> str | None:
        """Return the current preset mode when active."""
        preset = self._coordinator.controller_state.get(self.entity_description.preset_state_key)
        if self.hvac_mode == HVACMode.OFF:
            return None
        if preset in self.preset_modes:
            return str(preset)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return climate-specific metadata."""
        attrs = self._base_attributes()
        side = self.entity_description.side or self._coordinator.controller_state.get(
            SLEEP_NUMBER_SIDE
        )
        if side is not None:
            attrs["side"] = side
        if self.entity_description.backend_state_key is not None:
            backend = self._coordinator.controller_state.get(
                self.entity_description.backend_state_key
            )
            if backend is not None:
                attrs["backend"] = backend
        timer_option = self._coordinator.controller_state.get(self.entity_description.timer_state_key)
        if timer_option is not None:
            attrs["timer"] = timer_option
        remaining = self._coordinator.controller_state.get(self.entity_description.remaining_time_key)
        if remaining is not None:
            attrs["remaining_time_minutes"] = remaining
        if self.entity_description.total_remaining_time_key is not None:
            total = self._coordinator.controller_state.get(
                self.entity_description.total_remaining_time_key
            )
            if total is not None:
                attrs["total_remaining_time_minutes"] = total
        if self.entity_description.raw_mode_state_key is not None:
            raw_mode = self._coordinator.controller_state.get(
                self.entity_description.raw_mode_state_key
            )
            if raw_mode is not None:
                attrs["raw_mode"] = raw_mode
        return attrs

    async def async_turn_on(self) -> None:
        """Turn the climate entity on."""
        await self._async_call_controller("turn_on", self.entity_description.turn_on_fn)

    async def async_turn_off(self) -> None:
        """Turn the climate entity off."""
        await self._async_call_controller("turn_off", self.entity_description.turn_off_fn)

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set the HVAC mode."""
        if hvac_mode == HVACMode.OFF:
            await self.async_turn_off()
            return
        if hvac_mode not in self.hvac_modes:
            raise ValueError(f"Unsupported HVAC mode for {self.entity_id}: {hvac_mode}")

        if self.entity_description.key.startswith("sleep_number_thermal_climate"):
            # Resume using the last active preset, but routed to the
            # requested hvac_mode so users can flip between heat and cool
            # without having to re-pick a preset. When the entity is
            # currently OFF, ``preset_mode`` intentionally returns None, so
            # we read the controller's per-direction resume cache to
            # preserve whatever preset the user last ran for *that* hvac
            # mode instead of discarding it and defaulting to ``low``.
            # ``boost`` is cooling-only and must never be forwarded into
            # heat, so downgrade to the high preset in that case.
            preset = self.preset_mode
            if preset is None:
                preset = self._get_thermal_resume_preset(hvac_mode)
            if (
                hvac_mode == HVACMode.HEAT
                and preset == _THERMAL_CLIMATE_BOOST_PRESET
            ):
                preset = _THERMAL_CLIMATE_HEAT_FALLBACK_PRESET
            await self._async_call_thermal_preset(preset, hvac_mode)
            return
        await self.async_turn_on()

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set the preset mode."""
        if preset_mode not in self.preset_modes:
            raise ValueError(f"Unsupported preset mode for {self.entity_id}: {preset_mode}")

        if self.entity_description.key.startswith("sleep_number_thermal_climate"):
            current_hvac = self.hvac_mode
            if current_hvac == HVACMode.OFF:
                # Default to the backend's last active HVAC mode (Heidi) or
                # COOL (Frosty). The controller's set_thermal_preset resolves
                # this when hvac_mode is None — but ``boost`` is cooling-only,
                # so force COOL when the user picks it from an off state to
                # avoid an impossible combination if Heidi's last active was
                # heating.
                target: HVACMode | None
                if preset_mode == _THERMAL_CLIMATE_BOOST_PRESET:
                    target = HVACMode.COOL
                else:
                    target = None
            else:
                target = current_hvac
            # Belt-and-braces: never forward boost into a heat-mode call.
            if (
                target == HVACMode.HEAT
                and preset_mode == _THERMAL_CLIMATE_BOOST_PRESET
            ):
                raise ValueError(
                    f"`boost` is a cooling-only preset for {self.entity_id}; "
                    "switch to cool first"
                )
            await self._async_call_thermal_preset(preset_mode, target)
            return

        set_preset_fn = self.entity_description.set_preset_fn
        await self._async_call_controller(
            f"set_preset({preset_mode})", lambda ctrl: set_preset_fn(ctrl, preset_mode)
        )

    async def _async_call_thermal_preset(
        self, preset_mode: str, hvac_mode: HVACMode | None
    ) -> None:
        """Call set_thermal_preset with an optional hvac_mode argument."""
        hvac_value: str | None = hvac_mode.value if hvac_mode is not None else None

        async def _invoke(ctrl: BedController) -> None:
            if self.entity_description.side is not None:
                await ctrl.set_thermal_preset_for_side(
                    self.entity_description.side,
                    preset_mode,
                    hvac_mode=hvac_value,
                )
            else:
                await ctrl.set_thermal_preset(preset_mode, hvac_mode=hvac_value)

        _LOGGER.info(
            "Climate command requested: set_thermal_preset(%s, hvac_mode=%s) on %s",
            preset_mode,
            hvac_value,
            self._coordinator.name,
        )
        await self._coordinator.async_execute_controller_command(_invoke)

    async def _async_call_controller(
        self,
        action: str,
        command_fn: Callable[[BedController], Coroutine[Any, Any, None]],
    ) -> None:
        """Execute one climate command through the controller command lock."""
        _LOGGER.info(
            "Climate command requested: %s %s on %s",
            self.entity_description.key,
            action,
            self._coordinator.name,
        )
        await self._coordinator.async_execute_controller_command(command_fn)


class AdjustableBedTemperatureClimate(AdjustableBedEntity, ClimateEntity):
    """One thermostat zone with reported power and temperatures."""

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT_COOL]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    def __init__(self, coordinator: EntityRuntime, spec: ControllerTemperatureSpec) -> None:
        super().__init__(coordinator, CARD_CLIMATE)
        self._spec = spec
        self._attr_unique_id = coordinator.entity_unique_id(spec.key)
        self._attr_translation_key = spec.key
        self._attr_min_temp = spec.min_temperature
        self._attr_max_temp = spec.max_temperature
        self._attr_target_temperature_step = self._attr_precision = spec.step
        if spec.heating_only:
            self._attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.register_controller_state_callback(self._handle_state_update)
        )

    @property
    def available(self) -> bool:
        controller = self._coordinator.capability_controller
        return super().available and (
            controller is None or self._spec.key not in controller.unavailable_controller_entity_keys
        )

    @callback
    def _handle_state_update(self, state: ControllerState) -> None:
        if state.keys() & {
            self._spec.power_key,
            self._spec.current_temperature_key,
            self._spec.target_temperature_key,
        }:
            self.async_write_ha_state()

    @property
    def hvac_mode(self) -> HVACMode | None:
        powered = self._coordinator.controller_state.get(self._spec.power_key)
        if powered is None:
            return None
        if not powered:
            return HVACMode.OFF
        return HVACMode.HEAT if self._spec.heating_only else HVACMode.HEAT_COOL

    @property
    def native_current_temperature(self) -> float | None:
        return self._coordinator.controller_state.get(self._spec.current_temperature_key)

    @property
    def native_target_temperature(self) -> float | None:
        return self._coordinator.controller_state.get(self._spec.target_temperature_key)

    async def _async_set(self, mode: HVACMode | None, target: float | None) -> None:
        if mode is not None and mode not in self.hvac_modes:
            raise invalid("option_unavailable")
        if mode is not None or target is not None:
            power = mode != HVACMode.OFF if mode is not None else None
            await self._async_send(lambda controller: self._spec.set_fn(controller, power, target))

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self._async_set(hvac_mode, None)

    async def async_set_temperature(self, **kwargs: Any) -> None:
        await self._async_set(
            kwargs.get(ClimateServiceArgument.HVAC_MODE),
            kwargs.get(ClimateServiceArgument.TEMPERATURE),
        )
