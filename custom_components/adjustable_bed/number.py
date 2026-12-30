"""Number entities for Adjustable Bed integration."""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, replace
from functools import partial
from math import isclose, isfinite
from typing import TYPE_CHECKING, Any

from homeassistant.components.number import (
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback

from .bed_traits import bed_type_has_position_feedback
from .beds.entity_specs import ControllerNumberSpec, PositionNumberSpec
from .beds.octo.runtime import octo_controls_locked
from .card import (
    CARD_CLIMATE,
    CARD_FIRMNESS,
    CARD_LIGHT_LEVEL,
    CARD_MASSAGE,
    CardPlacement,
    motor_card,
)
from .const import (
    CONF_BED_TYPE,
    CONF_HAS_MASSAGE,
    CONF_PROTOCOL_VARIANT,
    SIDE_BOTH,
)
from .controller_state import ControllerState, StateKey, sided
from .entity import AdjustableBedEntity, PlacedInCard, RenamesInPlace
from .entity_discovery import async_setup_dynamic_entities
from .entity_runtime import EntityRuntime, controller_side_scope, named_for_side, own_sides
from .entity_sweep import PlatformEntities, records_entities
from .errors import invalid
from .paired_coordinator import (
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
    entity_runtimes,
)
from .position_estimate_entities import async_setup_estimate_numbers
from .runtime_data import entry_runtime
from .state_keys import (
    FAN_LEVEL,
    LIGHT_LEVEL,
    SLEEP_NUMBER,
    SLEEP_NUMBER_SIDE,
    massage_intensity,
    massage_state_side,
)

if TYPE_CHECKING:
    from .beds.base import BedController

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class AdjustableBedNumberEntityDescription(NumberEntityDescription):
    """Describes an Adjustable Bed number entity for position control."""

    position_key: str
    move_up_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    move_down_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    move_stop_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    max_angle: float
    # The motor (its cover's translation key) the slider sits with in the card.
    motor: str
    min_motors: int = 2


# Note: For most beds (Linak, Okimat, Reverie):
# - 2 motors: back and legs
# - 3 motors: back, legs, head
# - 4 motors: back, legs, head, feet
#
# For Keeson/Ergomotion:
# - The motors map to head/feet instead of back/legs
# - Position data comes as "back"/"legs" keys though
NUMBER_DESCRIPTIONS: tuple[AdjustableBedNumberEntityDescription, ...] = (
    AdjustableBedNumberEntityDescription(
        key="back_position",
        translation_key="back_position",
        icon="mdi:human-handsup",
        native_min_value=0,
        native_max_value=68,
        native_step=1,
        native_unit_of_measurement="°",
        mode=NumberMode.SLIDER,
        position_key="back",
        motor="back",
        move_up_fn=lambda ctrl: ctrl.move_back_up(),
        move_down_fn=lambda ctrl: ctrl.move_back_down(),
        move_stop_fn=lambda ctrl: ctrl.move_back_stop(),
        max_angle=68.0,
        min_motors=2,
    ),
    AdjustableBedNumberEntityDescription(
        key="legs_position",
        translation_key="legs_position",
        icon="mdi:human-handsdown",
        native_min_value=0,
        native_max_value=45,
        native_step=1,
        native_unit_of_measurement="°",
        mode=NumberMode.SLIDER,
        position_key="legs",
        motor="legs",
        move_up_fn=lambda ctrl: ctrl.move_legs_up(),
        move_down_fn=lambda ctrl: ctrl.move_legs_down(),
        move_stop_fn=lambda ctrl: ctrl.move_legs_stop(),
        max_angle=45.0,
        min_motors=2,
    ),
    AdjustableBedNumberEntityDescription(
        key="head_position",
        translation_key="head_position",
        icon="mdi:head",
        native_min_value=0,
        native_max_value=68,
        native_step=1,
        native_unit_of_measurement="°",
        mode=NumberMode.SLIDER,
        position_key="head",
        motor="head",
        move_up_fn=lambda ctrl: ctrl.move_head_up(),
        move_down_fn=lambda ctrl: ctrl.move_head_down(),
        move_stop_fn=lambda ctrl: ctrl.move_head_stop(),
        max_angle=68.0,
        min_motors=3,
    ),
    AdjustableBedNumberEntityDescription(
        key="feet_position",
        translation_key="feet_position",
        icon="mdi:foot-print",
        native_min_value=0,
        native_max_value=45,
        native_step=1,
        native_unit_of_measurement="°",
        mode=NumberMode.SLIDER,
        position_key="feet",
        motor="feet",
        move_up_fn=lambda ctrl: ctrl.move_feet_up(),
        move_down_fn=lambda ctrl: ctrl.move_feet_down(),
        move_stop_fn=lambda ctrl: ctrl.move_feet_stop(),
        max_angle=45.0,
        min_motors=4,
    ),
)


@dataclass(frozen=True, kw_only=True)
class AdjustableBedMassageNumberEntityDescription(NumberEntityDescription):
    """Describes an Adjustable Bed massage intensity number entity."""

    massage_zone: str  # "head", "foot", "wave"


@dataclass(frozen=True, kw_only=True)
class AdjustableBedSideStateNumberEntityDescription(NumberEntityDescription):
    """Describes a side-specific number entity backed by controller state."""

    state_key: StateKey[int]
    set_fn: Callable[[BedController, str, int], Coroutine[Any, Any, None]]
    side: str


MASSAGE_NUMBER_DESCRIPTIONS: tuple[AdjustableBedMassageNumberEntityDescription, ...] = (
    AdjustableBedMassageNumberEntityDescription(
        key="massage_intensity",
        translation_key="massage_intensity",
        icon="mdi:vibrate",
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        mode=NumberMode.SLIDER,
        massage_zone="all",
    ),
    AdjustableBedMassageNumberEntityDescription(
        key="massage_head_intensity",
        translation_key="massage_head_intensity",
        icon="mdi:vibrate",
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        mode=NumberMode.SLIDER,
        massage_zone="head",
    ),
    AdjustableBedMassageNumberEntityDescription(
        key="massage_foot_intensity",
        translation_key="massage_foot_intensity",
        icon="mdi:vibrate",
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        mode=NumberMode.SLIDER,
        massage_zone="foot",
    ),
    AdjustableBedMassageNumberEntityDescription(
        key="massage_left_intensity",
        translation_key="massage_left_intensity",
        icon="mdi:vibrate",
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        mode=NumberMode.SLIDER,
        massage_zone="left",
    ),
    AdjustableBedMassageNumberEntityDescription(
        key="massage_right_intensity",
        translation_key="massage_right_intensity",
        icon="mdi:vibrate",
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        mode=NumberMode.SLIDER,
        massage_zone="right",
    ),
    AdjustableBedMassageNumberEntityDescription(
        key="massage_wave_intensity",
        translation_key="massage_wave_intensity",
        icon="mdi:vibrate",
        native_min_value=0,
        native_max_value=10,
        native_step=1,
        mode=NumberMode.SLIDER,
        massage_zone="wave",
    ),
)


@dataclass(frozen=True, kw_only=True)
class AdjustableBedLevelNumberEntityDescription(NumberEntityDescription):
    """Describes a level slider backed by controller state."""

    state_key: StateKey[int | None]
    set_fn: Callable[[BedController, int], Coroutine[Any, Any, None]]
    card: CardPlacement


LIGHT_LEVEL_DESCRIPTION = AdjustableBedLevelNumberEntityDescription(
    key="light_level",
    translation_key="light_level",
    icon="mdi:brightness-6",
    native_min_value=0,
    native_max_value=10,
    native_step=1,
    mode=NumberMode.SLIDER,
    state_key=LIGHT_LEVEL,
    set_fn=lambda ctrl, level: ctrl.set_light_level(level),
    card=CARD_LIGHT_LEVEL,
)

FAN_LEVEL_DESCRIPTION = AdjustableBedLevelNumberEntityDescription(
    key="fan_level",
    translation_key="fan_level",
    icon="mdi:fan",
    native_min_value=0,
    native_max_value=10,
    native_step=1,
    mode=NumberMode.SLIDER,
    state_key=FAN_LEVEL,
    set_fn=lambda ctrl, level: ctrl.set_fan_level(level),
    card=CARD_CLIMATE,
)

SLEEP_NUMBER_SETTING_DESCRIPTION = NumberEntityDescription(
    key="sleep_number_setting",
    translation_key="sleep_number_setting",
    icon="mdi:bed-queen",
    native_min_value=5,
    native_max_value=100,
    native_step=5,
    mode=NumberMode.SLIDER,
)

SLEEP_NUMBER_SETTING_LEFT_DESCRIPTION = AdjustableBedSideStateNumberEntityDescription(
    key="sleep_number_setting_left",
    translation_key="sleep_number_setting_left",
    icon="mdi:bed-queen-outline",
    native_min_value=5,
    native_max_value=100,
    native_step=5,
    mode=NumberMode.SLIDER,
    state_key=sided(SLEEP_NUMBER, "left"),
    set_fn=lambda c, side, value: c.set_sleep_number_setting_for_side(side, value),
    side="left",
)

SLEEP_NUMBER_SETTING_RIGHT_DESCRIPTION = AdjustableBedSideStateNumberEntityDescription(
    key="sleep_number_setting_right",
    translation_key="sleep_number_setting_right",
    icon="mdi:bed-queen-outline",
    native_min_value=5,
    native_max_value=100,
    native_step=5,
    mode=NumberMode.SLIDER,
    state_key=sided(SLEEP_NUMBER, "right"),
    set_fn=lambda c, side, value: c.set_sleep_number_setting_for_side(side, value),
    side="right",
)


def _build_position_description(
    spec: PositionNumberSpec,
) -> AdjustableBedNumberEntityDescription:
    """Render a controller-declared position slider as an entity description.

    Everything bed-specific (axis set, scale, unit, calibration) is already
    resolved in the spec, so this only adapts it to Home Assistant's shape.
    """
    return AdjustableBedNumberEntityDescription(
        key=spec.key,
        translation_key=spec.translation_key,
        icon=spec.icon,
        native_min_value=0,
        native_max_value=spec.native_max_value,
        native_step=spec.native_step,
        native_unit_of_measurement=spec.native_unit_of_measurement,
        mode=NumberMode.SLIDER,
        position_key=spec.position_key,
        move_up_fn=spec.open_fn,
        move_down_fn=spec.close_fn,
        move_stop_fn=spec.stop_fn,
        max_angle=spec.native_max_value,
        motor=spec.motor,
        min_motors=1,
    )


@records_entities(Platform.NUMBER)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up Adjustable Bed number entities."""
    coordinator = entry_runtime(hass, entry.entry_id)
    # Opt-in travel-time estimates and saved positions (#601).
    async_setup_estimate_numbers(hass, entry, async_add_entities)
    for runtime in entity_runtimes(coordinator):
        async_setup_dynamic_entities(
            entry, runtime, async_add_entities, partial(_number_entities_for, hass, runtime)
        )
    if isinstance(coordinator, PairedBedCoordinator):
        # Combined sliders on the parent device drive both sides to one target.
        # They read the raw children's positions and seek via the parent (side=both).
        paired_entities = _combined_position_entities_for(
            coordinator, list(coordinator.children.values())
        )
        paired_entities += _combined_massage_entities_for(coordinator)
        if paired_entities:
            async_add_entities(paired_entities)


def _massage_descriptions(
    controller: BedController,
) -> list[AdjustableBedMassageNumberEntityDescription]:
    """The controller's massage strength sliders, with its own range."""
    if not controller.supports_massage_intensity_control:
        return []
    return [
        replace(
            description,
            native_min_value=controller.massage_intensity_min(description.massage_zone),
            native_max_value=controller.massage_intensity_max,
            native_step=1,
        )
        for description in MASSAGE_NUMBER_DESCRIPTIONS
        if description.massage_zone in controller.massage_intensity_zones
    ]


def _number_entities_for(hass: HomeAssistant, coordinator: EntityRuntime) -> list[NumberEntity]:
    """Build number entities for a single (child or standalone) coordinator."""
    entry = coordinator.entry  # ChildEntryView for a paired child; real entry otherwise
    bed_type = entry.data.get(CONF_BED_TYPE)
    has_massage = entry.data.get(CONF_HAS_MASSAGE, False)
    # capability_controller: an offline paired side still gets its number entities
    # built from a client-free controller minted from config (see coordinator).
    controller = coordinator.capability_controller
    if controller is not None and controller.auto_enable_massage:
        has_massage = True

    entities: list[NumberEntity] = []

    # Set up position number entities (only for beds with position feedback)
    if not coordinator.disable_angle_sensing:
        specs = _position_number_specs(coordinator)
        if specs:
            entities.extend(
                AdjustableBedPositionNumber(coordinator, _build_position_description(spec))
                for spec in specs
            )
        elif controller is None:
            # The layout comes from the controller, so a bed that is disconnected
            # at setup gets no sliders until the entry reloads. Say so plainly
            # rather than blaming the bed type.
            _LOGGER.warning(
                "No controller available for %s, skipping position number entities; "
                "reload the entry once the bed reconnects",
                coordinator.name,
            )
        else:
            _LOGGER.debug(
                "Bed type %s (variant=%s) does not support position feedback, skipping position number entities",
                bed_type,
                entry.data.get(CONF_PROTOCOL_VARIANT),
            )

    # Set up massage intensity number entities (only for beds with direct intensity control)
    if controller is not None and (
        has_massage
        or controller.always_offers_massage_intensity and not coordinator.disable_angle_sensing
    ):
        entities.extend(
            AdjustableBedMassageNumber(coordinator, description)
            for description in _massage_descriptions(controller)
        )

    # Set up light level number entity (only for beds that support it)
    if controller is not None and controller.supports_light_level_control:
        max_level = controller.light_level_max
        _LOGGER.debug(
            "Setting up light level number for %s (max: %d)",
            coordinator.name,
            max_level,
        )
        entities.append(
            AdjustableBedLevelNumber(
                coordinator,
                replace(
                    LIGHT_LEVEL_DESCRIPTION,
                    native_min_value=controller.light_level_min,
                    native_max_value=max_level,
                    native_step=controller.light_level_step,
                ),
            )
        )

    if controller is not None and controller.supports_fan_level_control:
        entities.append(
            AdjustableBedLevelNumber(
                coordinator,
                replace(FAN_LEVEL_DESCRIPTION, native_max_value=controller.fan_level_max),
            )
        )

    sleep_number_sides = (
        own_sides(coordinator, controller.sleep_number_setting_sides) if controller else ()
    )
    if controller is not None and sleep_number_sides:
        _LOGGER.debug(
            "Setting up side-specific Sleep Number controls for %s (sides: %s)",
            coordinator.name,
            sleep_number_sides,
        )
        for side_description in (
            SLEEP_NUMBER_SETTING_LEFT_DESCRIPTION,
            SLEEP_NUMBER_SETTING_RIGHT_DESCRIPTION,
        ):
            if side_description.side not in sleep_number_sides:
                continue
            entities.append(
                AdjustableBedSideStateNumber(
                    coordinator,
                    replace(
                        named_for_side(coordinator, side_description, side_description.side),
                        native_min_value=controller.sleep_number_setting_min,
                        native_max_value=controller.sleep_number_setting_max,
                        native_step=controller.sleep_number_setting_step,
                    ),
                )
            )
    elif controller is not None and controller.supports_sleep_number_setting:
        _LOGGER.debug("Setting up Sleep Number setting control for %s", coordinator.name)
        entities.append(
            AdjustableBedSleepNumberSettingNumber(
                coordinator,
                NumberEntityDescription(
                    key=SLEEP_NUMBER_SETTING_DESCRIPTION.key,
                    translation_key=SLEEP_NUMBER_SETTING_DESCRIPTION.translation_key,
                    icon=SLEEP_NUMBER_SETTING_DESCRIPTION.icon,
                    native_min_value=controller.sleep_number_setting_min,
                    native_max_value=controller.sleep_number_setting_max,
                    native_step=controller.sleep_number_setting_step,
                    mode=SLEEP_NUMBER_SETTING_DESCRIPTION.mode,
                ),
            )
        )

    if controller is not None:
        specs = _controller_number_specs_for_entities(controller)
        entities.extend(AdjustableBedControllerNumber(coordinator, spec) for spec in specs)

    return entities


def _controller_number_specs_for_entities(
    controller: BedController,
) -> tuple[ControllerNumberSpec, ...]:
    """Keep a controller-owned generic level setter off the duplicate entity list."""
    specs = controller.controller_number_specs
    if not controller.supports_light_level_control:
        return specs
    generic_level_key = LIGHT_LEVEL_DESCRIPTION.key
    return tuple(spec for spec in specs if spec.key != generic_level_key)


def _valid_controller_number_value(spec: ControllerNumberSpec, value: float) -> bool:
    """Accept finite values on the declared numeric grid without changing them."""
    if isinstance(value, bool) or not isfinite(value):
        return False
    if not spec.native_min_value <= value <= spec.native_max_value:
        return False
    if not isfinite(spec.native_step) or spec.native_step <= 0:
        return False
    steps = (value - spec.native_min_value) / spec.native_step
    return isfinite(steps) and isclose(steps, round(steps), rel_tol=0, abs_tol=1e-8)


class AdjustableBedControllerNumber(AdjustableBedEntity, NumberEntity):
    """A declared product value, unknown until the controller publishes state."""

    _attr_should_poll = False

    def __init__(self, coordinator: EntityRuntime, spec: ControllerNumberSpec) -> None:
        super().__init__(coordinator, spec.card)
        self._spec = spec
        self._spec_present = True
        self._attr_assumed_state = spec.assumed_state
        self.entity_description = NumberEntityDescription(
            key=f"controller_number_{spec.key}",
            translation_key=spec.translation_key,
            native_min_value=spec.native_min_value,
            native_max_value=spec.native_max_value,
            native_step=spec.native_step,
            native_unit_of_measurement=spec.native_unit_of_measurement,
            # A slider for a usable range; a box past 256 steps (a 16-bit height).
            mode=NumberMode.AUTO,
            entity_category=spec.entity_category,
            entity_registry_enabled_default=spec.entity_registry_enabled_default,
        )
        self._attr_unique_id = coordinator.entity_unique_id(self.entity_description.key)
        self._attr_translation_key = spec.translation_key
        self._attr_translation_placeholders = spec.translation_placeholders or {}
        self._unregister_callback: Callable[[], None] | None = None

    @property
    def available(self) -> bool:
        """Respect Octo's PIN gate for live settings."""
        controller = self._coordinator.capability_controller
        return (
            super().available
            and not octo_controls_locked(controller)
            and (
                controller is None
                or self.entity_description.key not in controller.unavailable_controller_entity_keys
            )
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_controller_state_update
        )

    async def async_will_remove_from_hass(self) -> None:
        if self._unregister_callback is not None:
            self._unregister_callback()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        controller = self._coordinator.capability_controller
        changed = self._spec.state_key in state
        if controller is not None and controller.has_dynamic_controller_entities:
            with self._side_scope():
                live = next(
                    (spec for spec in controller.controller_number_specs if spec.key == self._spec.key), None
                )
            if self._spec_present != (live is not None):
                self._spec_present = live is not None
                changed = True
            if live is not None:
                if self._spec.native_min_value != live.native_min_value:
                    self._attr_native_min_value = live.native_min_value
                    changed = True
                if self._spec.native_step != live.native_step:
                    self._attr_native_step = live.native_step
                    changed = True
                if self._spec.native_max_value != live.native_max_value:
                    self._attr_native_max_value = live.native_max_value
                    changed = True
                self._spec = live
        if changed:
            self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        value = self._coordinator.controller_state.get(self._spec.state_key)
        if isinstance(value, (int, float)) and _valid_controller_number_value(self._spec, value):
            return float(value)
        return None

    async def async_set_native_value(self, value: float) -> None:
        if not _valid_controller_number_value(self._spec, value):
            raise invalid("value_out_of_range", min=self._spec.native_min_value, max=self._spec.native_max_value, step=self._spec.native_step)

        target = self._spec.target_identity

        async def set_value(ctrl: BedController) -> None:
            live = next(
                (spec for spec in ctrl.controller_number_specs if spec.key == self._spec.key), None
            )
            if live is None or live.target_identity != target or not _valid_controller_number_value(live, value):
                raise invalid("option_unavailable")
            await live.set_fn(ctrl, value)

        await self._coordinator.async_execute_controller_command(
            set_value, cancel_running=self._spec.cancel_running, resource=self._spec.scheduler_resource
        )


def _position_number_specs(
    coordinator: EntityRuntime,
) -> tuple[PositionNumberSpec, ...]:
    """Return the position sliders one bed (or paired side) can seek, else ().

    The controller owns the layout: which axes exist, whether they are scaled in
    degrees or percent, and which position_data key each one reads. See
    BedController.position_number_specs.
    """
    with controller_side_scope(coordinator):
        return _bound_position_number_specs(coordinator)


def _bound_position_number_specs(coordinator: EntityRuntime) -> tuple[PositionNumberSpec, ...]:
    controller = coordinator.capability_controller
    if coordinator.disable_angle_sensing or controller is None:
        return ()
    entry = coordinator.entry
    has_position_feedback = bed_type_has_position_feedback(
        entry.data.get(CONF_BED_TYPE), entry.data.get(CONF_PROTOCOL_VARIANT)
    )
    if not (has_position_feedback or controller.supports_direct_position_control):
        return ()
    return tuple(controller.position_number_specs)


def _combined_position_entities_for(
    coordinator: PairedBedCoordinator,
    children: Sequence[EntityRuntime],
) -> list[NumberEntity]:
    """Build the parent device's 'both sides' position sliders.

    Only axes EVERY side can seek are exposed. A side without a capability
    source is unknown, not absent, so no combined slider is built until both
    sides are known (same rule as the combined buttons).
    """
    # A side kept by its own entry leaves nothing to combine.
    if len(children) < 2 or any(child.capability_controller is None for child in children):
        return []
    specs_per_side = [_position_number_specs(child) for child in children]
    specs_by_side = [{spec.key: spec for spec in specs} for specs in specs_per_side]
    common = set.intersection(*(set(specs) for specs in specs_by_side))
    entities: list[NumberEntity] = []
    for spec in specs_per_side[0]:
        if spec.key not in common:
            continue
        matching_specs = [side_specs[spec.key] for side_specs in specs_by_side]
        if any(
            candidate.position_key != spec.position_key
            or candidate.native_unit_of_measurement != spec.native_unit_of_measurement
            for candidate in matching_specs[1:]
        ):
            continue
        reconciled = replace(
            spec,
            native_max_value=min(candidate.native_max_value for candidate in matching_specs),
        )
        entities.append(
            PairedBedCombinedPositionNumber(coordinator, _build_position_description(reconciled))
        )
    return entities


def _combined_massage_entities_for(coordinator: PairedBedCoordinator) -> list[NumberEntity]:
    """Build the parent's strength sliders for beds that were released with them."""
    children = list(coordinator.children.values())
    controllers = [child.capability_controller for child in children]
    if len(children) < 2 or any(child.disable_angle_sensing for child in children) or not all(
        controller is not None and controller.always_offers_massage_intensity
        for controller in controllers
    ):
        return []
    sides = [_massage_descriptions(controller) for controller in controllers if controller]
    return [
        PairedBedCombinedMassageNumber(coordinator, description)
        for description in sides[0]
        if all(description in side for side in sides[1:])
    ]


class AdjustableBedPositionNumber(AdjustableBedEntity, NumberEntity):
    """Number entity for Adjustable Bed position control."""

    entity_description: AdjustableBedNumberEntityDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedNumberEntityDescription,
    ) -> None:
        """Initialize the number entity."""
        super().__init__(coordinator, motor_card(description.motor))
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        self._unregister_callback: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Run when entity is added to hass."""
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_position_callback(
            self._handle_position_update
        )

    async def async_will_remove_from_hass(self) -> None:
        """Run when entity is removed from hass."""
        if self._unregister_callback:
            self._unregister_callback()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_position_update(self, _position_data: dict[str, float]) -> None:
        """Handle position data update."""
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the current position (angle in degrees, or percentage for Keeson/Ergomotion)."""
        position = self._coordinator.position_data.get(self.entity_description.position_key)
        if position is None:
            return None

        # Return position clamped to valid range
        # For standard beds: angle (0 to max_angle degrees)
        # For Keeson/Ergomotion: percentage (0-100, max_angle is set to 100)
        max_angle = self.entity_description.max_angle
        return min(max_angle, max(0.0, float(position)))

    async def async_set_native_value(self, value: float) -> None:
        """Set the position by seeking to the target angle (or percentage for Keeson/Ergomotion)."""
        unit = self.entity_description.native_unit_of_measurement or "°"
        _LOGGER.info(
            "Position set requested: %s to %.1f%s (device: %s)",
            self.entity_description.key,
            value,
            unit,
            self._coordinator.name,
        )

        await self._coordinator.async_seek_position(
            position_key=self.entity_description.position_key,
            target_angle=value,
            move_up_fn=self.entity_description.move_up_fn,
            move_down_fn=self.entity_description.move_down_fn,
            move_stop_fn=self.entity_description.move_stop_fn,
        )


class PairedBedCombinedPositionNumber(RenamesInPlace, PlacedInCard, NumberEntity):
    """A 'both sides' position slider on the paired parent device.

    Reports the mean of the sides' positions, so the slider sits between them
    while they differ, and nothing while a side has not reported. Setting it seeks both sides to the same target through
    the parent (side=both), which takes the pair command lock.
    """

    _attr_has_entity_name = True
    entity_description: AdjustableBedNumberEntityDescription

    def __init__(
        self,
        coordinator: PairedBedCoordinator,
        description: AdjustableBedNumberEntityDescription,
    ) -> None:
        """Initialize the combined position slider."""
        self._coordinator = coordinator
        self.entity_description = description
        self._attr_unique_id = coordinator.entity_unique_id(f"{description.key}_both")
        self._attr_device_info = coordinator.device_info
        self._attr_translation_key = description.translation_key or description.key
        self._card = motor_card(description.motor)
        if isinstance(coordinator, SingleAddressPairedCoordinator):
            self._attr_extra_state_attributes = {"bed_side": SIDE_BOTH}
        self._unregister_callbacks: list[Callable[[], None]] = []

    @property
    def available(self) -> bool:
        """Always available (the bed reconnects on demand)."""
        return True

    async def async_added_to_hass(self) -> None:
        """Follow position updates from every side."""
        await super().async_added_to_hass()
        self._unregister_callbacks = [
            child.register_position_callback(self._handle_position_update)
            for child in self._coordinator.children.values()
        ]

    async def async_will_remove_from_hass(self) -> None:
        """Stop following position updates."""
        for unregister in self._unregister_callbacks:
            unregister()
        self._unregister_callbacks = []
        await super().async_will_remove_from_hass()

    @callback
    def _handle_position_update(self, _position_data: dict[str, float]) -> None:
        """Handle a position update from either side."""
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the mean position, unknown until every side reports one.

        One side's angle is not the whole bed's.
        """
        max_angle = self.entity_description.max_angle
        position_key = self.entity_description.position_key
        positions: list[float] = []
        for child in self._coordinator.children.values():
            if (position := child.position_data.get(position_key)) is None:
                return None
            positions.append(min(max_angle, max(0.0, float(position))))
        if not positions:
            return None
        return sum(positions) / len(positions)

    async def async_set_native_value(self, value: float) -> None:
        """Seek both sides to the target position."""
        description = self.entity_description
        _LOGGER.info(
            "Combined position set requested: %s to %.1f%s (paired bed: %s)",
            description.key,
            value,
            description.native_unit_of_measurement or "°",
            self._coordinator.name,
        )
        await self._coordinator.async_seek_position(
            position_key=description.position_key,
            target_angle=value,
            move_up_fn=description.move_up_fn,
            move_down_fn=description.move_down_fn,
            move_stop_fn=description.move_stop_fn,
            side=SIDE_BOTH,
        )


def _massage_strength(
    coordinator: EntityRuntime, zone: str, minimum: float | None
) -> float | None:
    """The strength the bed or side last published for a zone."""
    key = sided(
        massage_intensity(zone),
        massage_state_side(
            coordinator.bed_type, coordinator.entity_side,
            controller_side=coordinator.controller_side,
        ),
    )
    state = coordinator.controller_state
    if key not in state:
        # A connected bed that tracks no level for this zone shows zero,
        # unless zero is not a level the zone has.
        return None if coordinator.controller is None or (minimum or 0) > 0 else 0.0
    value = state[key]
    return None if value is None else float(value)


class PairedBedCombinedMassageNumber(RenamesInPlace, PlacedInCard, NumberEntity):
    """A 'both sides' massage strength slider on the paired parent device."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    entity_description: AdjustableBedMassageNumberEntityDescription

    def __init__(
        self,
        coordinator: PairedBedCoordinator,
        description: AdjustableBedMassageNumberEntityDescription,
    ) -> None:
        """Initialize the combined strength slider."""
        self._coordinator = coordinator
        self.entity_description = description
        self._attr_unique_id = coordinator.entity_unique_id(f"{description.key}_both")
        self._attr_device_info = coordinator.device_info
        self._attr_translation_key = description.translation_key or description.key
        self._card = CARD_MASSAGE
        if isinstance(coordinator, SingleAddressPairedCoordinator):
            self._attr_extra_state_attributes = {"bed_side": SIDE_BOTH}

    async def async_added_to_hass(self) -> None:
        """Follow the strength of every side."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.register_connection_state_callback(self._handle_state)
        )
        for child in self._coordinator.children.values():
            self.async_on_remove(child.register_controller_state_callback(self._handle_state))

    @callback
    def _handle_state(self, _state: ControllerState | bool) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the mean strength, unknown until every side has one."""
        zone, minimum = self.entity_description.massage_zone, self.native_min_value
        levels = [
            _massage_strength(child, zone, minimum) for child in self._coordinator.children.values()
        ]
        known = [level for level in levels if level is not None]
        return sum(known) / len(known) if known and len(known) == len(levels) else None

    async def async_set_native_value(self, value: float) -> None:
        """Set both sides to the same strength."""
        zone = self.entity_description.massage_zone
        await self._coordinator.async_execute_controller_command(
            lambda controller: controller.set_massage_intensity(zone, round(value)), side=SIDE_BOTH
        )


class AdjustableBedMassageNumber(AdjustableBedEntity, NumberEntity):
    """Number entity for Adjustable Bed massage intensity control."""

    _attr_should_poll = False
    entity_description: AdjustableBedMassageNumberEntityDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedMassageNumberEntityDescription,
    ) -> None:
        """Initialize the massage number entity."""
        super().__init__(coordinator, CARD_MASSAGE)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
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

    @property
    def available(self) -> bool:
        zone = self.entity_description.massage_zone
        controller = self._coordinator.capability_controller
        zone_available = controller is None or controller.massage_intensity_available(zone)
        return super().available and zone_available

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the zone's last published intensity."""
        return _massage_strength(
            self._coordinator, self.entity_description.massage_zone, self.native_min_value
        )

    async def async_set_native_value(self, value: float) -> None:
        """Set the massage intensity level."""
        zone = self.entity_description.massage_zone
        level = round(value)

        _LOGGER.info(
            "Massage intensity set requested: %s zone to level %d (device: %s)",
            zone,
            level,
            self._coordinator.name,
        )

        async def _set_intensity(ctrl: BedController) -> None:
            await ctrl.set_massage_intensity(zone, level)

        await self._coordinator.async_execute_controller_command(_set_intensity)


class AdjustableBedLevelNumber(AdjustableBedEntity, NumberEntity):
    """Level slider (light, fan) whose value the controller publishes as state."""

    _attr_should_poll = False
    entity_description: AdjustableBedLevelNumberEntityDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedLevelNumberEntityDescription,
    ) -> None:
        """Initialize the level number entity."""
        super().__init__(coordinator, description.card)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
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
        """Write state when the controller publishes this level."""
        if self.entity_description.state_key in state:
            self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the current level when the controller tracks it."""
        level = self._coordinator.controller_state.get(self.entity_description.state_key)
        if not isinstance(level, (str, int, float)):
            return None
        return float(level)

    async def async_set_native_value(self, value: float) -> None:
        """Set the level."""
        if (
            self.entity_description.key == "light_level"
            and self.native_min_value > 0
            and not _valid_positive_light_level(
                value,
                self.native_min_value,
                self.native_max_value,
            )
        ):
            raise invalid("value_out_of_range", min=self.native_min_value, max=self.native_max_value, step=1)
        level = round(value)

        _LOGGER.info(
            "%s set requested: level %d (device: %s)",
            self.entity_description.key,
            level,
            self._coordinator.name,
        )

        async def _set_level(ctrl: BedController) -> None:
            if (
                self.entity_description.key == "light_level"
                and ctrl.light_level_min > 0
                and not _valid_positive_light_level(
                    value, ctrl.light_level_min, ctrl.light_level_max
                )
            ):
                raise invalid("value_out_of_range", min=ctrl.light_level_min, max=ctrl.light_level_max, step=1)
            number_spec = next(
                (
                    spec
                    for spec in ctrl.controller_number_specs
                    if spec.key == self.entity_description.key
                ),
                None,
            )
            if number_spec is not None:
                if not _valid_controller_number_value(number_spec, value):
                    raise invalid("value_out_of_range", min=number_spec.native_min_value, max=number_spec.native_max_value, step=number_spec.native_step)
                await number_spec.set_fn(ctrl, value)
                return
            await self.entity_description.set_fn(ctrl, level)

        await self._coordinator.async_execute_controller_command(_set_level)


def _valid_positive_light_level(value: float, minimum: float, maximum: float) -> bool:
    """A positive slider keeps off separate and does not round into another command."""
    return (
        not isinstance(value, bool)
        and isfinite(value)
        and minimum <= value <= maximum
        and value == round(value)
    )


class AdjustableBedSleepNumberSettingNumber(AdjustableBedEntity, NumberEntity):
    """Number entity for Sleep Number firmness setting control."""

    entity_description: NumberEntityDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: NumberEntityDescription,
    ) -> None:
        """Initialize the Sleep Number setting entity."""
        super().__init__(coordinator, CARD_FIRMNESS)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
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
        """Write state when the controller publishes Sleep Number changes."""
        if SLEEP_NUMBER in state:
            self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the current Sleep Number setting."""
        value = self._coordinator.controller_state.get(SLEEP_NUMBER)
        if not isinstance(value, (str, int, float)):
            return None
        return float(value)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return side metadata for the configured Sleep Number setting."""
        attrs = self._base_attributes()
        side = self._coordinator.controller_state.get(SLEEP_NUMBER_SIDE)
        if side is not None:
            attrs["side"] = side
        return attrs

    async def async_set_native_value(self, value: float) -> None:
        """Set the Sleep Number setting."""
        setting = round(value)

        _LOGGER.info(
            "Sleep Number setting requested: %d (device: %s)",
            setting,
            self._coordinator.name,
        )

        async def _set_sleep_number(ctrl: BedController) -> None:
            await ctrl.set_sleep_number_setting(setting)

        await self._coordinator.async_execute_controller_command(_set_sleep_number)


class AdjustableBedSideStateNumber(AdjustableBedEntity, NumberEntity):
    """Number entity backed by a side-specific controller-state value."""

    entity_description: AdjustableBedSideStateNumberEntityDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedSideStateNumberEntityDescription,
    ) -> None:
        """Initialize the side-specific number entity."""
        super().__init__(coordinator, CARD_FIRMNESS)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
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
    def native_value(self) -> float | None:
        """Return the current side-specific value."""
        value = self._coordinator.controller_state.get(self.entity_description.state_key)
        if not isinstance(value, (str, int, float)):
            return None
        return float(value)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the side served by this number entity."""
        return {**self._base_attributes(), "side": self.entity_description.side}

    async def async_set_native_value(self, value: float) -> None:
        """Set the side-specific value through the controller."""
        setting = round(value)

        async def _set_value(ctrl: BedController) -> None:
            await self.entity_description.set_fn(ctrl, self.entity_description.side, setting)

        await self._coordinator.async_execute_controller_command(_set_value)
