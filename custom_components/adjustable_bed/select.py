"""Select entities for Adjustable Bed integration."""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback

from .beds.entity_specs import ControllerSelectSpec
from .beds.octo.runtime import octo_controls_locked
from .card import CARD_CLIMATE, CARD_LIGHTING, CARD_MASSAGE_TIMER, CardPlacement
from .controller_state import ControllerState, StateKey, sided
from .entity import AdjustableBedEntity
from .entity_discovery import async_setup_dynamic_entities
from .entity_runtime import EntityRuntime, named_for_side, own_sides
from .entity_sweep import PlatformEntities, records_entities
from .errors import invalid
from .paired_coordinator import entity_runtimes
from .runtime_data import entry_runtime
from .state_keys import (
    FOOTWARMING_TIMER_OPTION,
    FOUNDATION_PRESET,
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    THERMAL_TIMER_OPTION,
    massage_state_side,
)

if TYPE_CHECKING:
    from .beds.base import BedController
    from .beds.richmat.key_names import KeyNames

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class AdjustableBedControllerStateSelectDescription(SelectEntityDescription):
    """Describes a controller-state-backed select entity."""

    is_supported: Callable[[BedController], bool]
    options_fn: Callable[[BedController], list[str]]
    state_key: StateKey[str | None]
    select_fn: Callable[[BedController, str], Coroutine[Any, Any, None]]
    card: CardPlacement
    # Whether the controller currently offers the setting, once it was created.
    available_fn: Callable[[BedController], bool] | None = None


@dataclass(frozen=True, kw_only=True)
class AdjustableBedSideStateSelectDescription(SelectEntityDescription):
    """Describes a side-specific select entity backed by controller state."""

    state_key: StateKey[str | None]
    select_fn: Callable[[BedController, str, str], Coroutine[Any, Any, None]]
    side: str


MASSAGE_TIMER_DESCRIPTION = SelectEntityDescription(
    key="massage_timer",
    translation_key="massage_timer",
    icon="mdi:timer",
)

# The same select on a remote whose timer keys run its fans.
FAN_TIMER_DESCRIPTION = replace(
    MASSAGE_TIMER_DESCRIPTION, translation_key="fan_timer", icon="mdi:fan-clock"
)

LIGHT_TIMER_DESCRIPTION = AdjustableBedControllerStateSelectDescription(
    key="light_timer",
    translation_key="light_timer",
    icon="mdi:timer-outline",
    is_supported=lambda c: c.supports_light_timer,
    options_fn=lambda c: c.light_timer_options,
    state_key=LIGHT_TIMER_OPTION,
    select_fn=lambda c, option: c.set_light_timer(option),
    card=CARD_LIGHTING,
)

THERMAL_TIMER_DESCRIPTION = AdjustableBedControllerStateSelectDescription(
    key="thermal_timer",
    translation_key="thermal_timer",
    icon="mdi:thermometer-lines",
    is_supported=lambda c: c.supports_thermal_climate,
    options_fn=lambda c: c.thermal_timer_options,
    state_key=THERMAL_TIMER_OPTION,
    select_fn=lambda c, option: c.set_thermal_timer(option),
    card=CARD_CLIMATE,
)

FOOTWARMING_TIMER_DESCRIPTION = AdjustableBedControllerStateSelectDescription(
    key="footwarming_timer",
    translation_key="footwarming_timer",
    icon="mdi:shoe-print",
    is_supported=lambda c: c.supports_footwarming_climate,
    options_fn=lambda c: c.footwarming_timer_options,
    state_key=FOOTWARMING_TIMER_OPTION,
    select_fn=lambda c, option: c.set_footwarming_timer(option),
    card=CARD_CLIMATE,
)

THERMAL_TIMER_LEFT_DESCRIPTION = AdjustableBedSideStateSelectDescription(
    key="thermal_timer_left",
    translation_key="thermal_timer_left",
    icon="mdi:thermometer-lines",
    state_key=sided(THERMAL_TIMER_OPTION, "left"),
    select_fn=lambda c, side, option: c.set_thermal_timer_for_side(side, option),
    side="left",
)

THERMAL_TIMER_RIGHT_DESCRIPTION = AdjustableBedSideStateSelectDescription(
    key="thermal_timer_right",
    translation_key="thermal_timer_right",
    icon="mdi:thermometer-lines",
    state_key=sided(THERMAL_TIMER_OPTION, "right"),
    select_fn=lambda c, side, option: c.set_thermal_timer_for_side(side, option),
    side="right",
)

FOOTWARMING_TIMER_LEFT_DESCRIPTION = AdjustableBedSideStateSelectDescription(
    key="footwarming_timer_left",
    translation_key="footwarming_timer_left",
    icon="mdi:shoe-print",
    state_key=sided(FOOTWARMING_TIMER_OPTION, "left"),
    select_fn=lambda c, side, option: c.set_footwarming_timer_for_side(side, option),
    side="left",
)

FOOTWARMING_TIMER_RIGHT_DESCRIPTION = AdjustableBedSideStateSelectDescription(
    key="footwarming_timer_right",
    translation_key="footwarming_timer_right",
    icon="mdi:shoe-print",
    state_key=sided(FOOTWARMING_TIMER_OPTION, "right"),
    select_fn=lambda c, side, option: c.set_footwarming_timer_for_side(side, option),
    side="right",
)

FOUNDATION_PRESET_LEFT_DESCRIPTION = AdjustableBedSideStateSelectDescription(
    key="foundation_preset_left",
    translation_key="foundation_preset_left",
    icon="mdi:bed-double-outline",
    state_key=sided(FOUNDATION_PRESET, "left"),
    select_fn=lambda c, side, option: c.set_foundation_preset_for_side(side, option),
    side="left",
)

FOUNDATION_PRESET_RIGHT_DESCRIPTION = AdjustableBedSideStateSelectDescription(
    key="foundation_preset_right",
    translation_key="foundation_preset_right",
    icon="mdi:bed-double-outline",
    state_key=sided(FOUNDATION_PRESET, "right"),
    select_fn=lambda c, side, option: c.set_foundation_preset_for_side(side, option),
    side="right",
)


@records_entities(Platform.SELECT)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up Adjustable Bed select entities."""
    coordinator = entry_runtime(hass, entry.entry_id)
    for runtime in entity_runtimes(coordinator):
        async_setup_dynamic_entities(
            entry,
            runtime,
            async_add_entities,
            partial(_select_entities_for, hass, runtime),
        )


def _select_entities_for(hass: HomeAssistant, coordinator: EntityRuntime) -> list[SelectEntity]:
    """Build select entities for a single (child or standalone) coordinator."""
    has_massage = coordinator.has_massage
    controller = coordinator.capability_controller
    if controller is not None and controller.auto_enable_massage:
        has_massage = True

    entities: list[SelectEntity] = []

    # Set up massage timer select (only for beds with massage and timer support)
    if has_massage and controller is not None and controller.supports_massage_timer:
        timer_options = controller.massage_timer_options
        names = controller.key_names
        if timer_options:
            _LOGGER.debug(
                "Setting up massage timer select for %s (options: %s)",
                coordinator.name,
                timer_options,
            )
            entities.append(
                AdjustableBedMassageTimerSelect(
                    coordinator,
                    FAN_TIMER_DESCRIPTION if names and names.fans else MASSAGE_TIMER_DESCRIPTION,
                    timer_options,
                    has_off=controller.massage_timer_can_turn_off,
                    distinguishes_unknown=controller.massage_timer_distinguishes_unknown,
                    names=names,
                )
            )

    if controller is not None:
        if LIGHT_TIMER_DESCRIPTION.is_supported(controller):
            timer_options = LIGHT_TIMER_DESCRIPTION.options_fn(controller)
            if timer_options:
                _LOGGER.debug(
                    "Setting up %s select for %s (options: %s)",
                    LIGHT_TIMER_DESCRIPTION.key,
                    coordinator.name,
                    timer_options,
                )
                entities.append(
                    AdjustableBedControllerStateSelect(
                        coordinator,
                        replace(
                            LIGHT_TIMER_DESCRIPTION,
                            available_fn=controller.light_timer_available_fn,
                        ),
                        timer_options,
                    )
                )

        thermal_timer_options = list(
            THERMAL_TIMER_DESCRIPTION.options_fn(controller)
        )
        thermal_sides = own_sides(coordinator, controller.thermal_climate_sides)
        if thermal_sides and thermal_timer_options:
            _LOGGER.debug(
                "Setting up side-specific thermal timer selects for %s (sides: %s, options: %s)",
                coordinator.name,
                thermal_sides,
                thermal_timer_options,
            )
            for side_description in (
                THERMAL_TIMER_LEFT_DESCRIPTION,
                THERMAL_TIMER_RIGHT_DESCRIPTION,
            ):
                if side_description.side not in thermal_sides:
                    continue
                entities.append(
                    AdjustableBedSideStateSelect(
                        coordinator,
                        named_for_side(coordinator, side_description, side_description.side),
                        thermal_timer_options,
                    )
                )
        elif THERMAL_TIMER_DESCRIPTION.is_supported(controller):
            if thermal_timer_options:
                _LOGGER.debug(
                    "Setting up %s select for %s (options: %s)",
                    THERMAL_TIMER_DESCRIPTION.key,
                    coordinator.name,
                    thermal_timer_options,
                )
                entities.append(
                    AdjustableBedControllerStateSelect(
                        coordinator,
                        THERMAL_TIMER_DESCRIPTION,
                        thermal_timer_options,
                    )
                )

        footwarming_timer_options = list(
            FOOTWARMING_TIMER_DESCRIPTION.options_fn(controller)
        )
        footwarming_sides = own_sides(coordinator, controller.footwarming_climate_sides)
        if footwarming_sides and footwarming_timer_options:
            _LOGGER.debug(
                "Setting up side-specific footwarming timer selects for %s (sides: %s, options: %s)",
                coordinator.name,
                footwarming_sides,
                footwarming_timer_options,
            )
            for side_description in (
                FOOTWARMING_TIMER_LEFT_DESCRIPTION,
                FOOTWARMING_TIMER_RIGHT_DESCRIPTION,
            ):
                if side_description.side not in footwarming_sides:
                    continue
                entities.append(
                    AdjustableBedSideStateSelect(
                        coordinator,
                        named_for_side(coordinator, side_description, side_description.side),
                        footwarming_timer_options,
                    )
                )
        elif FOOTWARMING_TIMER_DESCRIPTION.is_supported(controller):
            if footwarming_timer_options:
                _LOGGER.debug(
                    "Setting up %s select for %s (options: %s)",
                    FOOTWARMING_TIMER_DESCRIPTION.key,
                    coordinator.name,
                    footwarming_timer_options,
                )
                entities.append(
                    AdjustableBedControllerStateSelect(
                        coordinator,
                        FOOTWARMING_TIMER_DESCRIPTION,
                        footwarming_timer_options,
                    )
                )

    foundation_preset_sides = (
        own_sides(coordinator, controller.foundation_preset_sides) if controller else ()
    )
    foundation_preset_options = controller.foundation_preset_options if controller else []
    if foundation_preset_sides and foundation_preset_options:
        _LOGGER.debug(
            "Setting up side-specific foundation preset selects for %s (sides: %s, options: %s)",
            coordinator.name,
            foundation_preset_sides,
            foundation_preset_options,
        )
        for side_description in (
            FOUNDATION_PRESET_LEFT_DESCRIPTION,
            FOUNDATION_PRESET_RIGHT_DESCRIPTION,
        ):
            if side_description.side not in foundation_preset_sides:
                continue
            entities.append(
                AdjustableBedSideStateSelect(
                    coordinator,
                    named_for_side(coordinator, side_description, side_description.side),
                    foundation_preset_options,
                )
            )

    if controller is not None:
        specs = controller.controller_select_specs
        entities.extend(AdjustableBedControllerSelect(coordinator, spec) for spec in specs)

    return entities


class AdjustableBedControllerSelect(AdjustableBedEntity, SelectEntity):
    """A declared product option, unknown until the controller publishes state."""

    _attr_should_poll = False

    def __init__(self, coordinator: EntityRuntime, spec: ControllerSelectSpec) -> None:
        super().__init__(coordinator, spec.card)
        self._spec = spec
        self.entity_description = SelectEntityDescription(
            key=f"controller_select_{spec.key}",
            translation_key=spec.translation_key,
            entity_category=spec.entity_category,
            entity_registry_enabled_default=spec.entity_registry_enabled_default,
        )
        self._attr_unique_id = coordinator.entity_unique_id(self.entity_description.key)
        self._attr_translation_key = spec.translation_key
        self._attr_options = list(spec.options)
        self._unregister_callbacks: list[Callable[[], None]] = []

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._unregister_callbacks = [
            self._coordinator.register_controller_state_callback(self._handle_controller_state_update),
            self._coordinator.register_connection_state_callback(
                lambda _connected: self.async_write_ha_state()
            ),
        ]

    async def async_will_remove_from_hass(self) -> None:
        for unregister in self._unregister_callbacks:
            unregister()
        self._unregister_callbacks.clear()
        await super().async_will_remove_from_hass()

    def _live_spec(self) -> ControllerSelectSpec | None:
        with self._side_scope():
            controller = self._coordinator.capability_controller
            specs = controller.controller_select_specs if controller is not None else ()
            return next((spec for spec in specs if spec.key == self._spec.key), None)

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        spec = self._live_spec() or self._spec
        options = list(spec.options)
        if spec.state_key in state or options != self._attr_options or spec.available_fn:
            self._attr_options = options
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        available_fn = self._spec.available_fn
        if available_fn is None:
            return super().available
        with self._side_scope():
            controller = self._coordinator.capability_controller
        return super().available and (controller is None or available_fn(controller))

    @property
    def options(self) -> list[str]:
        # Reconnects retain the entity, but can replace its controller's choices.
        return list((self._live_spec() or self._spec).options)

    @property
    def current_option(self) -> str | None:
        spec = self._live_spec() or self._spec
        value = self._coordinator.controller_state.get(spec.state_key)
        return value if value in spec.options else None

    async def async_select_option(self, option: str) -> None:
        live = self._live_spec()
        if live is None or option not in live.options:
            raise invalid("option_unavailable")
        if live.local_select_fn is not None:
            # Local choices use the current controller without acquiring a link.
            with self._side_scope():
                live.local_select_fn(option)
            return

        async def select(ctrl: BedController) -> None:
            current = next(
                (spec for spec in ctrl.controller_select_specs if spec.key == self._spec.key), None
            )
            if current is None or option not in current.options:
                raise invalid("option_unavailable")
            await current.select_fn(ctrl, option)

        await self._coordinator.async_execute_controller_command(
            select, cancel_running=live.cancel_running, resource=live.scheduler_resource
        )


class AdjustableBedMassageTimerSelect(AdjustableBedEntity, SelectEntity):
    """Select entity for Adjustable Bed massage timer."""

    # Controller state callbacks write the state; there is nothing to poll.
    _attr_should_poll = False

    entity_description: SelectEntityDescription
    # The times the remote prints, by the minutes the app calls them; 0 is its off key.
    _printed: Mapping[int, int] = {}

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: SelectEntityDescription,
        timer_options: list[int],
        *,
        has_off: bool = True,
        distinguishes_unknown: bool = False,
        names: KeyNames | None = None,
    ) -> None:
        """Initialize the massage timer select entity."""
        super().__init__(coordinator, CARD_CLIMATE if names and names.fans else CARD_MASSAGE_TIMER)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        controller = coordinator.capability_controller
        self._attr_assumed_state = bool(controller and controller.massage_timer_is_assumed)
        self._has_off = has_off
        self._distinguishes_unknown = distinguishes_unknown
        self._names = names
        self._offer(timer_options)
        self._unregister_callback: Callable[[], None] | None = None

    def _offer(self, timer_options: list[int]) -> None:
        self._timer_options = timer_options
        self._printed = self._names.printed_minutes(timer_options) if self._names else {}
        # The durations, after "Off" when the bed has an off command.
        self._attr_options = (["Off"] if self._has_off else []) + [
            self._option(m) for m in timer_options
        ]

    def _option(self, minutes: int | str | None) -> str:
        """The option for a timer: the time the remote prints on its key."""
        printed = self._printed.get(minutes) if isinstance(minutes, int) else None
        return "Off" if printed == 0 else f"{printed or minutes} min"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_controller_state_update
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._unregister_callback:
            self._unregister_callback()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        # A bed can name its product during the first command, and with it its timers.
        controller = self._coordinator.capability_controller
        if controller is not None and (
            (options := controller.massage_timer_options) not in ([], self._timer_options)
        ):
            self._offer(options)
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        controller = self._coordinator.capability_controller
        return super().available and (
            controller is None or self.entity_description.key not in controller.unavailable_controller_entity_keys
        )

    @property
    def current_option(self) -> str | None:
        """Return the last published timer, unknown until the controller publishes one."""
        side = massage_state_side(
            self._coordinator.bed_type, self._coordinator.entity_side,
            controller_side=self._coordinator.controller_side,
        )
        key = sided(MASSAGE_TIMER_MINUTES, side)
        state = self._coordinator.controller_state
        if side is None and (own := self._coordinator.controller_side) is not None:
            # A controller shared by both sides may publish each side's timer.
            scoped = sided(MASSAGE_TIMER_MINUTES, own)
            if scoped in state:
                key = scoped
        if key not in state:
            # Nothing sent or reported yet.
            return None
        minutes = state[key]
        if minutes is None and self._distinguishes_unknown:
            return None
        formatted = self._option(minutes)
        if formatted in self._attr_options:
            return formatted
        return "Off" if self._has_off and minutes in (None, 0) else None

    async def async_select_option(self, option: str) -> None:
        """Set the massage timer duration."""
        if option not in self._attr_options:
            raise invalid("option_unavailable")

        _LOGGER.info(
            "Massage timer set requested: %s (device: %s)",
            option,
            self._coordinator.name,
        )

        minutes = next((m for m in self._timer_options if self._option(m) == option), 0)

        async def _set_timer(ctrl: BedController) -> None:
            await ctrl.set_massage_timer(minutes)

        await self._coordinator.async_execute_controller_command(_set_timer)


class AdjustableBedControllerStateSelect(AdjustableBedEntity, SelectEntity):
    """Select entity backed by controller state updates."""

    _attr_should_poll = False

    entity_description: AdjustableBedControllerStateSelectDescription

    @property
    def available(self) -> bool:
        """Respect Octo's PIN gate and the controller's own gate for live settings."""
        with self._side_scope():
            controller = self._coordinator.capability_controller
            available_fn = self.entity_description.available_fn
            return (
                super().available
                and not octo_controls_locked(controller)
                and (available_fn is None or controller is not None and available_fn(controller))
            )

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedControllerStateSelectDescription,
        timer_options: list[str],
    ) -> None:
        """Initialize the controller-state-backed select entity."""
        super().__init__(coordinator, description.card)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        self._timer_options = timer_options

        # Use options directly from controller (already formatted)
        self._attr_options = timer_options
        self._unregister_callback: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Run when entity is added to hass."""
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_controller_state_update
        )

    async def async_will_remove_from_hass(self) -> None:
        """Run when entity is removed from hass."""
        if self._unregister_callback:
            self._unregister_callback()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        """Write state when the controller publishes updated select state."""
        # A gated setting's availability can change with any published state.
        if self.entity_description.state_key in state or self.entity_description.available_fn:
            self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        """Return the current timer setting when the controller tracks it."""
        option = self._coordinator.controller_state.get(self.entity_description.state_key)
        return option if option in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        """Set the controller-backed option."""
        if option not in self._attr_options:
            raise invalid("option_unavailable")

        _LOGGER.info(
            "%s set requested: %s (device: %s)",
            self.entity_description.key,
            option,
            self._coordinator.name,
        )

        async def _set_timer(ctrl: BedController) -> None:
            await self.entity_description.select_fn(ctrl, option)

        await self._coordinator.async_execute_controller_command(_set_timer)


class AdjustableBedSideStateSelect(AdjustableBedEntity, SelectEntity):
    """Select entity backed by a side-specific controller-state value."""

    entity_description: AdjustableBedSideStateSelectDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedSideStateSelectDescription,
        options: list[str],
    ) -> None:
        """Initialize the side-specific select entity."""
        super().__init__(coordinator, CARD_CLIMATE)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        self._attr_options = options
        self._unregister_callback: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Register for controller-state updates."""
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_controller_state_update
        )

    async def async_will_remove_from_hass(self) -> None:
        """Clean up the callback."""
        if self._unregister_callback:
            self._unregister_callback()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        """Refresh when the tracked controller-state key changes."""
        if self.entity_description.state_key in state:
            self.async_write_ha_state()

    @property
    def current_option(self) -> str | None:
        """Return the current side-specific option."""
        option = self._coordinator.controller_state.get(self.entity_description.state_key)
        return option if option in self._attr_options else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the side this preset selector targets."""
        return {**self._base_attributes(), "side": self.entity_description.side}

    async def async_select_option(self, option: str) -> None:
        """Set the side-specific option through the controller."""
        if option not in self._attr_options:
            raise invalid("option_unavailable")

        async def _set_option(ctrl: BedController) -> None:
            await self.entity_description.select_fn(ctrl, self.entity_description.side, option)

        await self._coordinator.async_execute_controller_command(_set_option)
