"""Switch entities for Adjustable Bed integration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .beds.entity_specs import ControllerSwitchSpec
from .beds.octo.runtime import octo_controller
from .card import CARD_LIGHTING, CARD_UTILITY, CardPlacement, CardSection
from .command_scheduler import Delivery, delivered
from .const import DOMAIN, SIDE_BOTH
from .controller_state import ControllerState, StateKey, sided
from .entity import AdjustableBedEntity, PlacedInCard, RenamesInPlace
from .entity_discovery import async_setup_dynamic_entities
from .entity_runtime import EntityRuntime
from .entity_sweep import PlatformEntities, records_entities
from .errors import invalid
from .paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
    SingleAddressPairedCoordinator,
    entity_runtimes,
)
from .runtime_data import entry_runtime
from .state_keys import (
    AUTOMATIC_LIGHT,
    LINAK_AUTOMATIC_DRIVE,
    OCTO_LIGHT_DURATION,
    REMOTE_CONTROL_LOCK,
    SYNCHRO_MODE,
    UNDER_BED_LIGHTS_ON,
)

if TYPE_CHECKING:
    from .beds.base import BedController
    from .beds.octo.controller import OctoController

_LOGGER = logging.getLogger(__name__)

# Disconnects the integration did not make itself: the bed may have changed.
_LINK_LOST_REASONS: Final = frozenset({None, "unexpected", "connect_failed"})


@dataclass(frozen=True, kw_only=True)
class AdjustableBedSwitchEntityDescription(SwitchEntityDescription):
    """Describes a Adjustable Bed switch entity."""

    turn_on_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    turn_off_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    # Controller capability gating the entity, e.g. ``lambda c: c.supports_lights``.
    is_supported: Callable[[BedController], bool] | None = None
    # True if the switch has separate on/off commands (enables state tracking)
    # When False, the switch is treated as toggle-only (no state tracking)
    has_discrete_control: bool = False
    # Optional controller-state key for readback/assumed-state publication.
    state_key: StateKey[bool | None] | None = None
    card: CardPlacement = CARD_UTILITY


SWITCH_DESCRIPTIONS: tuple[AdjustableBedSwitchEntityDescription, ...] = (
    AdjustableBedSwitchEntityDescription(
        key="automatic_light",
        translation_key="automatic_light",
        icon="mdi:lightbulb-auto",
        turn_on_fn=lambda ctrl: ctrl.set_automatic_light(True),
        turn_off_fn=lambda ctrl: ctrl.set_automatic_light(False),
        is_supported=lambda c: c.supports_automatic_light,
        has_discrete_control=True,
        state_key=AUTOMATIC_LIGHT,
    ),
    AdjustableBedSwitchEntityDescription(
        key="under_bed_lights",
        translation_key="under_bed_lights",
        card=CARD_LIGHTING,
        icon="mdi:lightbulb",
        turn_on_fn=lambda ctrl: ctrl.lights_on(),
        turn_off_fn=lambda ctrl: ctrl.lights_off(),
        is_supported=lambda c: c.supports_discrete_light_control,
    ),
    AdjustableBedSwitchEntityDescription(
        key="linak_automatic_drive",
        translation_key="linak_automatic_drive",
        icon="mdi:car-shift-pattern",
        turn_on_fn=lambda ctrl: ctrl.set_automatic_drive(True),
        turn_off_fn=lambda ctrl: ctrl.set_automatic_drive(False),
        is_supported=lambda c: c.supports_automatic_drive,
        entity_registry_enabled_default=False,
        has_discrete_control=True,
        state_key=LINAK_AUTOMATIC_DRIVE,
    ),
    AdjustableBedSwitchEntityDescription(
        key="synchro_mode",
        translation_key="synchro_mode",
        card=CardPlacement(CardSection.MOTORS),
        icon="mdi:link-variant",
        turn_on_fn=lambda ctrl: ctrl.set_synchro(True),
        turn_off_fn=lambda ctrl: ctrl.set_synchro(False),
        is_supported=lambda c: c.supports_synchro,
        entity_registry_enabled_default=False,
        has_discrete_control=True,
        state_key=SYNCHRO_MODE,
    ),
    AdjustableBedSwitchEntityDescription(
        key="remote_control_lock",
        translation_key="remote_control_lock",
        icon="mdi:remote-lock",
        turn_on_fn=lambda ctrl: ctrl.set_remote_control_lock(True),
        turn_off_fn=lambda ctrl: ctrl.set_remote_control_lock(False),
        is_supported=lambda c: c.supports_remote_control_lock,
        has_discrete_control=True,
        state_key=REMOTE_CONTROL_LOCK,
    ),
)


@records_entities(Platform.SWITCH)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up Adjustable Bed switch entities."""
    coordinator = entry_runtime(hass, entry.entry_id)
    for runtime in entity_runtimes(coordinator):
        async_setup_dynamic_entities(
            entry,
            runtime,
            async_add_entities,
            lambda runtime=runtime: _switch_entities_for(hass, runtime),
        )
    if isinstance(coordinator, PairedBedCoordinator):
        async_add_entities(
            PairedBedCombinedControllerSwitch(coordinator, spec)
            for spec in _combined_switch_specs(coordinator)
        )


def _switch_entities_for(hass: HomeAssistant, coordinator: EntityRuntime) -> list[SwitchEntity]:
    """Build switch entities for a single (child or standalone) coordinator."""
    # capability_controller: an offline paired side (e.g. Linak under-bed lights)
    # still gets its switches built from a client-free controller minted from
    # config (see coordinator).
    controller = coordinator.capability_controller
    octo = octo_controller(controller)
    registry = er.async_get(hass)

    if octo is not None and not octo.controller_entity_discovery_complete:
        # Legacy paired Octo snapshots contain capability booleans but no
        # complete record set. Keep previously registered switches available to
        # HA as offline entity rows, while the entity availability gate below
        # prevents writes until live discovery provides authoritative records.
        entities = [
            AdjustableBedSwitch(coordinator, description)
            for description in SWITCH_DESCRIPTIONS
            if registry.async_get_entity_id(
                "switch",
                DOMAIN,
                coordinator.entity_unique_id(description.key),
            )
            is not None
        ]
        if octo.legacy_light_fallback and not any(
            entity.entity_description.key == "under_bed_lights" for entity in entities
        ):
            entities.append(
                AdjustableBedSwitch(
                    coordinator,
                    next(
                        description
                        for description in SWITCH_DESCRIPTIONS
                        if description.key == "under_bed_lights"
                    ),
                )
            )
        return list(entities)

    entities = []
    for description in SWITCH_DESCRIPTIONS:
        if octo is not None and octo.uses_legacy_light_switch and description.key == "under_bed_lights":
            existing = registry.async_get_entity_id(
                "switch",
                DOMAIN,
                coordinator.entity_unique_id(description.key),
            )
            if (
                (existing is not None and octo.supports_lights)
                or octo.legacy_light_fallback
                or (octo.supports_discrete_light_control and not octo.supports_light_color_control)
            ):
                entities.append(AdjustableBedSwitch(coordinator, description))
            # OCTO keeps this legacy switch identity. Color surfaces use the
            # light platform without retiring a user's existing switch row.
            continue
        if description.key == "under_bed_lights":
            # Every other bed's on/off light is a light entity.
            continue
        # Skip switches that require capabilities the controller doesn't have
        if description.is_supported is not None:
            if controller is None:
                continue
            if not description.is_supported(controller):
                continue
        entities.append(AdjustableBedSwitch(coordinator, description))

    if controller is None:
        return list(entities)
    return [
        *entities,
        *(
            AdjustableBedControllerSwitch(coordinator, spec)
            for spec in controller.controller_switch_specs
        ),
    ]


def _reported_switch_state(spec: ControllerSwitchSpec, state: ControllerState) -> bool | None:
    value = state.get(spec.state_key) if spec.state_key is not None else None
    if value is None or type(value) is not type(spec.on_value):
        return None
    return value == spec.on_value


def _combined_switch_specs(coordinator: PairedBedCoordinator) -> tuple[ControllerSwitchSpec, ...]:
    if isinstance(coordinator, SingleAddressPairedCoordinator) or len(coordinator.sides) != 2:
        return ()
    left, right = (child.capability_controller for child in coordinator.children.values())
    if left is None or right is None:
        return ()
    right_specs = right.controller_switch_specs
    return tuple(
        spec for spec in left.controller_switch_specs
        if spec.combine_sides and spec.state_key is not None and spec in right_specs
    )


class PairedBedCombinedControllerSwitch(RenamesInPlace, PlacedInCard, SwitchEntity):
    """One parent switch for compatible on/off controls on separate receivers."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator: PairedBedCoordinator, spec: ControllerSwitchSpec) -> None:
        self._coordinator = coordinator
        self._spec = spec
        self._card = spec.card
        self._attr_assumed_state = spec.assumed_state
        self._attr_translation_key = spec.translation_key
        self._attr_icon = spec.icon
        self._attr_device_info = coordinator.device_info
        self._attr_unique_id = coordinator.entity_unique_id(f"controller_switch_{spec.key}_both")
        self._attr_extra_state_attributes = {"bed_side": SIDE_BOTH}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for child in self._coordinator.children.values():
            self.async_on_remove(child.register_controller_state_callback(self._state_changed))

    @callback
    def _state_changed(self, state: ControllerState) -> None:
        if self._spec.state_key in state:
            self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return self._spec in _combined_switch_specs(self._coordinator)

    @property
    def is_on(self) -> bool | None:
        if not self.available:
            return None
        left, right = (
            _reported_switch_state(self._spec, child.controller_state)
            for child in self._coordinator.children.values()
        )
        return left if left == right else None

    async def _async_set(self, on: bool) -> None:
        if not self.available:
            raise invalid("option_unavailable")

        async def apply(controller: BedController) -> None:
            if self._spec not in controller.controller_switch_specs:
                raise invalid("option_unavailable")
            await self._spec.set_fn(controller, on)

        await self._coordinator.async_execute_controller_command(apply, side=SIDE_BOTH)

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)


class AdjustableBedControllerSwitch(AdjustableBedEntity, SwitchEntity):
    """A declared on/off setting with reported or commanded state."""

    _attr_should_poll = False

    def __init__(self, coordinator: EntityRuntime, spec: ControllerSwitchSpec) -> None:
        super().__init__(coordinator, spec.card)
        self._spec = spec
        self.entity_description = SwitchEntityDescription(
            key=f"controller_switch_{spec.key}",
            translation_key=spec.translation_key,
            icon=spec.icon,
            entity_registry_enabled_default=spec.entity_registry_enabled_default,
            entity_category=spec.entity_category,
        )
        self._attr_unique_id = coordinator.entity_unique_id(self.entity_description.key)
        self._attr_translation_key = spec.translation_key
        if spec.translation_placeholders is not None:
            self._attr_translation_placeholders = dict(spec.translation_placeholders)
        self._attr_assumed_state = spec.assumed_state or spec.state_key is None
        # The last command actually sent, for a switch the bed never reports.
        self._commanded: bool | None = None
        # Local turn-offs, so an earlier turn-on still waiting for the link is dropped.
        self._local_offs = 0
        self._unregister_callbacks: list[Callable[[], None]] = []

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._unregister_callbacks = [
            self._coordinator.register_controller_state_callback(
                self._handle_controller_state_update
            ),
            self._coordinator.register_connection_state_callback(self._handle_connection_state),
        ]

    async def async_will_remove_from_hass(self) -> None:
        for unregister in self._unregister_callbacks:
            unregister()
        self._unregister_callbacks = []
        await super().async_will_remove_from_hass()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        if self._spec.available_fn is not None or (
            self._spec.state_key is not None and self._spec.state_key in state
        ):
            self.async_write_ha_state()

    @callback
    def _handle_connection_state(self, connected: bool) -> None:
        # Without a readback the bed may change while unwatched, so a link that
        # dropped on its own makes the last command unknown rather than stale.
        # The integration's own disconnects (idle, after a command, switching
        # the side of a sequential pair) say nothing about the bed.
        cleared = (
            not connected
            and self._spec.state_key is None
            and self._commanded is not None
            and self._coordinator.last_disconnect_reason in _LINK_LOST_REASONS
        )
        if cleared:
            self._commanded = None
        if cleared or self._spec.available_fn is not None:
            self.async_write_ha_state()

    @property
    def is_on(self) -> bool | None:
        if self._spec.state_key is None:
            return self._commanded
        return _reported_switch_state(self._spec, self._coordinator.controller_state)

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        if self._spec.available_fn is None:
            return True
        controller = self._coordinator.capability_controller
        if controller is None:
            return False
        with self._side_scope():
            return self._spec.available_fn(controller)

    def _current_spec(self) -> ControllerSwitchSpec | None:
        controller = self._coordinator.capability_controller
        specs = controller.controller_switch_specs if controller is not None else ()
        return next((spec for spec in specs if spec.key == self._spec.key), None)

    async def _async_set(self, on: bool) -> None:
        if not on and self._spec.local_off_fn is not None:
            live = self._current_spec()
            if live is None or live.local_off_fn is None:
                raise invalid("option_unavailable")
            live.local_off_fn()
            self._local_offs += 1
            return
        if self._spec.local_set_fn is not None:
            # No frame is sent, so do not take the bed's single BLE link.
            live = self._current_spec()
            if live is None or live.local_set_fn is None:
                raise invalid("option_unavailable")
            live.local_set_fn(on)
            return

        offs = self._local_offs
        captured = None
        if self._spec.capture_set_fn:
            with self._side_scope():
                captured = self._current_spec()
            if captured is None:
                raise invalid("option_unavailable")

        async def apply(ctrl: BedController) -> None:
            if on and offs != self._local_offs:
                return  # Turned off while this waited for the link.
            live = next(
                (spec for spec in ctrl.controller_switch_specs if spec.key == self._spec.key), None
            )
            if live is None:
                raise invalid("option_unavailable")
            # Record it while the link that sent it is still up: a sequential
            # pair releases the side before the command returns.
            def show(delivery: Delivery) -> None:
                if delivery is not Delivery.NONE and self._spec.state_key is None:
                    # A value sent only in part is unknown.
                    self._commanded = on if delivery is Delivery.SENT else None
                    self.async_write_ha_state()

            with delivered(show):
                await (captured or live).set_fn(ctrl, on)

        admission = self._spec.command_admission
        with admission() if admission is not None else nullcontext():
            await self._coordinator.async_execute_controller_command(
                apply, cancel_running=self._spec.cancel_running, resource=self._spec.scheduler_resource
            )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)


class AdjustableBedSwitch(AdjustableBedEntity, SwitchEntity):
    """Switch entity for Adjustable Bed."""

    _attr_should_poll = False

    entity_description: AdjustableBedSwitchEntityDescription

    @property
    def available(self) -> bool:
        """Apply current controller permissions before exposing a setting."""
        controller = self._coordinator.capability_controller
        if self._requires_live_automatic_light and (
            controller is None or not controller.supports_automatic_light
        ):
            return False
        octo = octo_controller(controller)
        if octo is None:
            return super().available
        if self.entity_description.key == "under_bed_lights":
            return (
                super().available
                and octo.normal_controls_available
                and (
                    octo.legacy_light_fallback
                    or octo.controller_entity_discovery_complete
                    and octo.supports_discrete_light_control
                )
            )
        return (
            super().available
            and octo.controller_entity_discovery_complete
            and octo.normal_controls_available
        )

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedSwitchEntityDescription,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, description.card)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        controller = coordinator.capability_controller
        self._requires_live_automatic_light = (
            description.state_key is AUTOMATIC_LIGHT
            and controller is not None and controller.automatic_light_requires_live_state is True
        )
        if description.state_key is None:
            self._attr_is_on = False
        else:
            initial_state = coordinator.controller_state.get(description.state_key)
            self._attr_is_on = initial_state if isinstance(initial_state, bool) else None
            # Linak publishes the state after our own write, but the app does
            # not decode configuration notifications into authoritative
            # automatic-drive state. Start unknown after a reload and mark the
            # commanded value as assumed instead of reporting a false readback.
            self._attr_assumed_state = True
        # Cache discrete control capability at init. Use capability_controller so
        # a switch created for an offline paired side still caches the correct
        # capability (from the client-free controller) instead of defaulting to
        # False; the live controller takes over for actual commands.
        self._supports_discrete_light_control = (
            controller is not None and controller.supports_discrete_light_control
        )
        # Timer handle for auto-off state updates (e.g., Octo lights turn off after 5 min)
        self._auto_off_timer: asyncio.TimerHandle | None = None
        self._octo_light_auto_off_generation = 0
        octo = octo_controller(controller)
        self._octo_light_auto_off_seconds = (
            octo.light_auto_off_seconds
            if octo is not None
            and (octo.controller_entity_discovery_complete or octo.legacy_light_fallback)
            else None
        )
        self._state_unregister_callback: Callable[[], None] | None = None
        self._state_update_generation = 0

    async def async_added_to_hass(self) -> None:
        """Register for controller-state updates when available."""
        await super().async_added_to_hass()
        if self._requires_live_automatic_light:
            self.async_on_remove(
                self._coordinator.register_connection_state_callback(
                    self._handle_setting_connection_update
                )
            )
        if (
            self.entity_description.key != "under_bed_lights"
            and self.entity_description.state_key is None
        ):
            return
        self._state_unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_controller_state_update
        )

    @callback
    def _handle_setting_connection_update(self, _connected: bool) -> None:
        self.async_write_ha_state()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        """Update the switch when the controller publishes light state."""
        if self.entity_description.key == "under_bed_lights" and OCTO_LIGHT_DURATION in state:
            octo = self._current_octo_timer_controller()
            if octo is not None:
                self._schedule_octo_auto_off_timer(octo)
        state_key = self.entity_description.state_key or UNDER_BED_LIGHTS_ON
        side_key = sided(state_key, self._coordinator.controller_side)
        if side_key in state:
            state_key = side_key
        if state_key not in state:
            return
        value = state[state_key]
        # A described setting published as None is unknown, not off.
        self._attr_is_on = (
            None if value is None and self.entity_description.state_key is not None else bool(value)
        )
        self._state_update_generation += 1
        if self.entity_description.key != "under_bed_lights":
            self.async_write_ha_state()
            return
        if self._attr_is_on:
            self._schedule_auto_off_timer()
        else:
            self._cancel_auto_off_timer()
        self.async_write_ha_state()

    def _supports_discrete_control(self) -> bool:
        """Check if controller supports discrete on/off (vs toggle-only)."""
        return self._supports_discrete_light_control or self.entity_description.has_discrete_control

    def _cancel_auto_off_timer(self) -> None:
        """Cancel any pending auto-off timer."""
        self._octo_light_auto_off_generation += 1
        if self._auto_off_timer is not None:
            self._auto_off_timer.cancel()
            self._auto_off_timer = None
            _LOGGER.debug("Cancelled auto-off timer for %s", self.entity_description.key)

    def _current_octo_timer_controller(self) -> OctoController | None:
        """Return this switch's current authoritative or legacy OCTO controller."""
        controller = self._coordinator.controller or self._coordinator.capability_controller
        octo = octo_controller(controller)
        if octo is None or not (
            octo.controller_entity_discovery_complete or octo.legacy_light_fallback
        ):
            return None
        return octo

    def _schedule_octo_auto_off_timer(
        self, octo: OctoController, *, reset_deadline: bool = False
    ) -> None:
        """Preserve the hardware expiry across equivalent OCTO controller handoff."""
        auto_off_seconds = octo.light_auto_off_seconds
        if auto_off_seconds != self._octo_light_auto_off_seconds:
            self._cancel_auto_off_timer()
            self._octo_light_auto_off_seconds = auto_off_seconds
        if auto_off_seconds is None or not self._attr_is_on:
            self._cancel_auto_off_timer()
            return
        if self._auto_off_timer is not None and not reset_deadline:
            return
        if reset_deadline:
            self._cancel_auto_off_timer()

        generation = self._octo_light_auto_off_generation

        def auto_off_callback() -> None:
            """Publish the expected expiry through the current controller."""
            if generation != self._octo_light_auto_off_generation:
                return
            current = self._current_octo_timer_controller()
            if (
                current is None
                or current.light_auto_off_seconds != auto_off_seconds
                or not self._attr_is_on
            ):
                return
            self._auto_off_timer = None
            self._octo_light_auto_off_generation += 1
            self._attr_is_on = False
            current.on_light_auto_off()
            self.async_write_ha_state()

        self._auto_off_timer = self.hass.loop.call_later(auto_off_seconds, auto_off_callback)

    def _schedule_auto_off_timer(self, *, reset_octo_deadline: bool = False) -> None:
        """Follow Octo's hardware light timeout, which switches the light off itself."""
        if self.entity_description.key != "under_bed_lights":
            return
        octo = self._current_octo_timer_controller()
        if octo is not None:
            self._schedule_octo_auto_off_timer(octo, reset_deadline=reset_octo_deadline)

    async def async_will_remove_from_hass(self) -> None:
        """Clean up when entity is removed."""
        if self._state_unregister_callback:
            self._state_unregister_callback()
        self._cancel_auto_off_timer()
        await super().async_will_remove_from_hass()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the switch."""
        _LOGGER.info(
            "Switch turn on: %s (device: %s)",
            self.entity_description.key,
            self._coordinator.name,
        )
        timer_was_running = self._auto_off_timer is not None
        if not await self._async_switch(True, self.entity_description.turn_on_fn):
            return
        if self._supports_discrete_control() and self._attr_is_on:
            self._schedule_auto_off_timer(reset_octo_deadline=timer_was_running)
        _LOGGER.debug("Switch %s turned on successfully", self.entity_description.key)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the switch."""
        _LOGGER.info(
            "Switch turn off: %s (device: %s)",
            self.entity_description.key,
            self._coordinator.name,
        )
        if not await self._async_switch(False, self.entity_description.turn_off_fn):
            return
        _LOGGER.debug("Switch %s turned off successfully", self.entity_description.key)

    async def _async_switch(
        self, on: bool, command: Callable[[BedController], Coroutine[Any, Any, None]]
    ) -> bool:
        """Send one on/off command and show its state; return whether all of it was sent.

        A STOP or a replacing command cancels it quietly: the switch keeps its
        previous state when nothing was sent, and is unknown when only part was.
        """
        if self._requires_live_automatic_light and not self.available:
            raise invalid("option_unavailable")
        state_generation = self._state_update_generation

        async def run(controller: BedController) -> None:
            nonlocal state_generation
            state_generation = self._state_update_generation
            await command(controller)

        try:
            try:
                delivery = await self._async_send(run, cancel_running=False)
            except PairedSideError as err:
                # A sequential pair wraps the side's own error.
                errors = list(err.side_errors.values())
                if errors and all(isinstance(error, NotImplementedError) for error in errors):
                    raise errors[0] from err
                raise
        except NotImplementedError as err:
            feature = self.entity_description.key.replace("_", " ")
            raise invalid(
                "feature_not_supported", device_name=self._coordinator.name, feature=feature
            ) from err
        if delivery is Delivery.NONE:
            _LOGGER.debug("Switch %s command was cancelled", self.entity_description.key)
            return False
        if delivery is Delivery.PARTIAL:
            self._cancel_auto_off_timer()
            self._attr_is_on = None
            self.async_write_ha_state()
            return False
        # Preserve state published during the command, including a changed local side.
        if self._supports_discrete_control() and state_generation == self._state_update_generation:
            if not on:
                # Cancel any pending auto-off timer only after the command was sent.
                # If transport fails, keep the timer so HA can still reflect the
                # hardware-enforced auto-off when it happens.
                self._cancel_auto_off_timer()
            self._attr_is_on = on
            self.async_write_ha_state()
        else:
            _LOGGER.debug(
                "Keeping controller-published or toggle-only state for %s",
                self.entity_description.key,
            )
        return True
