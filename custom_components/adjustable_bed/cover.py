"""Cover entities for Adjustable Bed integration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from homeassistant.components.cover import (
    CoverDeviceClass,
    CoverEntity,
    CoverEntityDescription,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .bed_traits import bed_traits
from .beds.entity_specs import ControllerMotorHoldSpec
from .beds.octo.runtime import octo_controller, octo_controls_locked
from .card import motor_card
from .controller_state import AnyStateKey, StateKey
from .coordinator import AdjustableBedCoordinator
from .entity import AdjustableBedEntity, hold_lease_attributes
from .entity_discovery import async_setup_dynamic_entities
from .entity_runtime import EntityRuntime
from .entity_sweep import PlatformEntities, records_entities
from .errors import rejected
from .paired_coordinator import entity_runtimes
from .pairing import is_bed_control_6_2
from .position_estimate import track_motor_command, track_stream_member
from .runtime_data import entry_runtime

if TYPE_CHECKING:
    from .beds.base import BedController
    from .beds.entity_specs import ControllerMotorHoldSpec, MotorControlSpec

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class AdjustableBedCoverEntityDescription(CoverEntityDescription):
    """Describes a Adjustable Bed cover entity."""

    open_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    close_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    stop_fn: Callable[[BedController], Coroutine[Any, Any, None]]
    min_motors: int = 2
    # Key to look up in coordinator.position_data (defaults to key if not set)
    position_key: str | None = None
    # Maximum angle for percentage calculation (default 68 degrees)
    max_angle: float = 68
    scheduler_resource: str | None = None
    hold: ControllerMotorHoldSpec | None = None
    stop_scope: Literal["motor", "side"] | None = None
    available_fn: Callable[[BedController], bool] | None = None
    requires_live_connection: bool = False
    reconnect_direction_state: StateKey[bool] | None = None
    stop_only_state: AnyStateKey | None = None
    motion_state: StateKey[str | None] | None = None
    closed_state: StateKey[bool | None] | None = None
    reports_position: bool = False
    name_placeholders: Mapping[str, str] | None = None
    opens_only: bool = False
    single_press: bool = False


# Note: For Linak beds:
# - 2 motors: back and legs
# - 3 motors: back, legs, head
# - 4 motors: back, legs, head, feet
COVER_DESCRIPTIONS: tuple[AdjustableBedCoverEntityDescription, ...] = (
    AdjustableBedCoverEntityDescription(
        key="tv_lift",
        translation_key="tv_lift",
        icon="mdi:television-classic",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_back_up(),
        close_fn=lambda ctrl: ctrl.move_back_down(),
        stop_fn=lambda ctrl: ctrl.move_back_stop(),
        min_motors=1,
    ),
    AdjustableBedCoverEntityDescription(
        key="back",
        translation_key="back",
        icon="mdi:human-handsup",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_back_up(),
        close_fn=lambda ctrl: ctrl.move_back_down(),
        stop_fn=lambda ctrl: ctrl.move_back_stop(),
        min_motors=2,
    ),
    AdjustableBedCoverEntityDescription(
        key="legs",
        translation_key="legs",
        icon="mdi:human-handsdown",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_legs_up(),
        close_fn=lambda ctrl: ctrl.move_legs_down(),
        stop_fn=lambda ctrl: ctrl.move_legs_stop(),
        min_motors=2,
        max_angle=45,
    ),
    AdjustableBedCoverEntityDescription(
        key="head",
        translation_key="head",
        icon="mdi:head",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_head_up(),
        close_fn=lambda ctrl: ctrl.move_head_down(),
        stop_fn=lambda ctrl: ctrl.move_head_stop(),
        min_motors=3,
    ),
    AdjustableBedCoverEntityDescription(
        key="feet",
        translation_key="feet",
        icon="mdi:foot-print",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_feet_up(),
        close_fn=lambda ctrl: ctrl.move_feet_down(),
        stop_fn=lambda ctrl: ctrl.move_feet_stop(),
        min_motors=4,
        max_angle=45,
    ),
    AdjustableBedCoverEntityDescription(
        key="lumbar",
        translation_key="lumbar",
        icon="mdi:lumbar-vertebrae",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_lumbar_up(),
        close_fn=lambda ctrl: ctrl.move_lumbar_down(),
        stop_fn=lambda ctrl: ctrl.move_lumbar_stop(),
        min_motors=2,  # Lumbar is independent of motor count
        max_angle=30,
    ),
    AdjustableBedCoverEntityDescription(
        key="pillow",
        translation_key="pillow",
        icon="mdi:pillow",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_pillow_up(),
        close_fn=lambda ctrl: ctrl.move_pillow_down(),
        stop_fn=lambda ctrl: ctrl.move_pillow_stop(),
        min_motors=2,  # Pillow is independent of motor count
    ),
    AdjustableBedCoverEntityDescription(
        key="neck",
        translation_key="neck",
        icon="mdi:head-outline",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_neck_up(),
        close_fn=lambda ctrl: ctrl.move_neck_down(),
        stop_fn=lambda ctrl: ctrl.move_neck_stop(),
        min_motors=2,  # Neck is independent of motor count
        max_angle=30,
    ),
    AdjustableBedCoverEntityDescription(
        key="tilt",
        translation_key="tilt",
        icon="mdi:angle-acute",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_tilt_up(),
        close_fn=lambda ctrl: ctrl.move_tilt_down(),
        stop_fn=lambda ctrl: ctrl.move_tilt_stop(),
        min_motors=2,  # Tilt is independent of motor count
        max_angle=45,
    ),
    AdjustableBedCoverEntityDescription(
        key="hip",
        translation_key="hip",
        icon="mdi:human",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_hip_up(),
        close_fn=lambda ctrl: ctrl.move_hip_down(),
        stop_fn=lambda ctrl: ctrl.move_hip_stop(),
        min_motors=2,  # Hip is independent of motor count
        max_angle=45,
    ),
    AdjustableBedCoverEntityDescription(
        key="bed_height",
        translation_key="bed_height",
        icon="mdi:arrow-up-down",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_bed_height_up(),
        close_fn=lambda ctrl: ctrl.move_bed_height_down(),
        stop_fn=lambda ctrl: ctrl.move_bed_height_stop(),
        min_motors=2,  # Bed height is independent of motor count
    ),
    AdjustableBedCoverEntityDescription(
        key="stair",
        translation_key="stair",
        icon="mdi:stairs",
        device_class=CoverDeviceClass.DAMPER,
        open_fn=lambda ctrl: ctrl.move_back_up(),
        close_fn=lambda ctrl: ctrl.move_back_down(),
        stop_fn=lambda ctrl: ctrl.move_back_stop(),
        min_motors=1,
    ),
)


@records_entities(Platform.COVER)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up Adjustable Bed cover entities."""
    coordinator = entry_runtime(hass, entry.entry_id)
    for runtime in entity_runtimes(coordinator):
        discover = async_setup_dynamic_entities(
            entry,
            runtime,
            async_add_entities,
            lambda runtime=runtime: _cover_entities_for(hass, runtime),
        )
        if is_bed_control_6_2(runtime.entry.data):
            from .beds.linak.support import watch_support_capabilities

            watch_support_capabilities(hass, entry, runtime, discover)


def _cover_entities_for(
    hass: HomeAssistant, coordinator: EntityRuntime
) -> list[AdjustableBedCover]:
    """Build the motor cover entities for a single (child or standalone) coordinator."""
    # capability_controller, not controller: a paired side that is offline at
    # setup still exposes its covers (built from a client-free controller minted
    # from config), with byte-identical unique_ids, so they survive reconnect
    # without a reload.
    controller = coordinator.capability_controller

    if controller is None:
        _LOGGER.warning("Skipping motor covers for %s - controller not available", coordinator.name)
        return []

    octo = octo_controller(controller)
    if (
        octo is not None
        and not octo.controller_entity_discovery_complete
        and not octo._motor_control_surface_ready
    ):
        return []

    # Skip motor cover entities if bed doesn't support motor control.
    if not controller.supports_motor_control:
        _LOGGER.debug(
            "Skipping motor covers for %s - bed only supports presets",
            coordinator.name,
        )
        return []

    # Skip motor cover entities if bed uses discrete motor control (buttons instead)
    if controller.has_discrete_motor_control:
        _LOGGER.debug(
            "Skipping motor covers for %s - bed uses discrete motor control (buttons instead)",
            coordinator.name,
        )
        return []

    return [
        AdjustableBedCover(coordinator, _build_cover_description(spec))
        for spec in controller.shown_motor_control_specs
        if not spec.combined_only
    ]


_COVER_TEMPLATES: dict[str, AdjustableBedCoverEntityDescription] = {
    description.key: description for description in COVER_DESCRIPTIONS
}
# Beds name the feet motor "Foot" as often as "Feet".
_COVER_TEMPLATES["foot"] = _COVER_TEMPLATES["feet"]
_COVER_TEMPLATES["lumbar_2"] = _COVER_TEMPLATES["lumbar"]


def _cover_template(spec: MotorControlSpec) -> AdjustableBedCoverEntityDescription | None:
    """The template whose icon matches the motor the user sees.

    The translation key names what the user sees ("keeson_back" is "Back"), so it
    decides first, also by a trailing motor name ("foot_end_tilt" is a tilt)
    unless another motor name comes right before it ("back_legs" is two motors
    and gets the generic icon). The internal key decides only when the
    translation key names no known motor.
    """
    parts = spec.translation_key.split("_")
    for start in range(len(parts)):
        template = _COVER_TEMPLATES.get("_".join(parts[start:]))
        if template is not None:
            if start and parts[start - 1] in _COVER_TEMPLATES:
                break
            return template
    return _COVER_TEMPLATES.get(spec.key)


def _build_cover_description(
    spec: MotorControlSpec,
) -> AdjustableBedCoverEntityDescription:
    """Build a cover description from the controller-provided motor spec.

    Travel limits come from the spec, so per-frame limits belong on the
    controller's motor_max_angles rather than as a bed-type check here.
    """
    template = _cover_template(spec)

    return AdjustableBedCoverEntityDescription(
        key=spec.key,
        translation_key=spec.translation_key,
        icon=spec.icon or (template.icon if template is not None else "mdi:bed-outline"),
        device_class=(template.device_class if template is not None else CoverDeviceClass.DAMPER),
        open_fn=spec.open_fn,
        close_fn=spec.close_fn,
        stop_fn=spec.stop_fn,
        position_key=spec.position_key,
        max_angle=spec.max_angle,
        scheduler_resource=spec.scheduler_resource,
        hold=spec.hold,
        stop_scope=spec.stop_scope,
        available_fn=spec.available_fn,
        requires_live_connection=spec.requires_live_connection,
        reconnect_direction_state=spec.reconnect_direction_state,
        stop_only_state=spec.stop_only_state,
        motion_state=spec.motion_state,
        closed_state=spec.closed_state,
        reports_position=spec.reports_position,
        name_placeholders=spec.translation_placeholders,
        opens_only=spec.opens_only,
        single_press=spec.single_press,
        entity_registry_enabled_default=spec.entity_registry_enabled_default,
    )


class AdjustableBedCover(AdjustableBedEntity, CoverEntity):
    """Cover entity for Adjustable Bed motor control."""

    entity_description: AdjustableBedCoverEntityDescription
    _attr_supported_features = (
        CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
    )

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedCoverEntityDescription,
    ) -> None:
        """Initialize the cover."""
        translation_key = description.translation_key or description.key
        placeholders = description.name_placeholders
        controller = coordinator.capability_controller
        withdrawable = controller is not None and ("cover", description.key) in controller.live_withdrawal_entity_keys
        super().__init__(
            coordinator, motor_card(
                translation_key if placeholders is None else description.key,
                requires_live_entity=withdrawable,
            )
        )
        self.entity_description = description
        self.capability_layout = description.opens_only
        if placeholders is not None:
            self._attr_translation_placeholders = dict(placeholders)
        self._attr_translation_key = translation_key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        self._is_moving = False
        self._move_direction: str | None = None
        self._movement_generation: int = 0  # Track active movement to handle cancellation

    async def async_added_to_hass(self) -> None:
        """Refresh availability when the negotiated motor route changes."""
        await super().async_added_to_hass()
        controller = self._coordinator.capability_controller
        if self.entity_description.reports_position:
            self.async_on_remove(
                self._coordinator.register_position_callback(lambda _: self.async_write_ha_state())
            )
        if self.entity_description.requires_live_connection or self.entity_description.available_fn:
            self.async_on_remove(
                self._coordinator.register_connection_state_callback(
                    lambda _connected: self.async_write_ha_state()
                )
            )
        if (
            self.entity_description.available_fn is not None
            or self.entity_description.stop_only_state is not None
            or self.entity_description.motion_state is not None
            or self.entity_description.closed_state is not None
            or self.entity_description.reconnect_direction_state is not None
            or octo_controller(controller) is not None
        ):
            self.async_on_remove(
                self._coordinator.register_controller_state_callback(
                    lambda _state: self.async_write_ha_state()
                )
            )

    @property
    def _directions_available(self) -> bool:
        if (available_fn := self.entity_description.available_fn) is not None:
            controller = self._coordinator.capability_controller
            if controller is None or not available_fn(controller):
                return False
        if not self.entity_description.requires_live_connection:
            return True
        if self._coordinator.is_connected:
            controller = self._coordinator.capability_controller
            return controller is not None and controller.supports_held_control
        reconnect_state = self.entity_description.reconnect_direction_state
        return (
            reconnect_state is not None
            and self._coordinator.last_disconnect_reason in (None, "idle_timeout", "connect_failed")
            and not self._stop_available_without_directions
            and self._coordinator.controller_state.get(reconnect_state) is not False
        )

    @property
    def _stop_available_without_directions(self) -> bool:
        stop_only_state = self.entity_description.stop_only_state
        return (
            stop_only_state is not None
            and self._coordinator.controller_state.get(stop_only_state) is not None
        )

    @property
    def available(self) -> bool:
        """Expose directions in standby and STOP during unresolved cleanup."""
        return (
            super().available
            and not octo_controls_locked(self._coordinator.capability_controller)
            and (self._directions_available or self._stop_available_without_directions)
        )

    @property
    def supported_features(self) -> CoverEntityFeature | None:
        """Turn off direction features when only STOP is usable."""
        if self.entity_description.stop_only_state is not None and not self._directions_available:
            return CoverEntityFeature.STOP
        if self.entity_description.opens_only:
            return CoverEntityFeature.OPEN | CoverEntityFeature.STOP
        return self._attr_supported_features

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose bounded hold metadata to the existing card/service path."""
        attributes = dict(getattr(self, "_attr_extra_state_attributes", None) or {})
        hold = self.entity_description.hold
        if self.entity_description.requires_live_connection and (
            not self._coordinator.is_connected or not self._directions_available or not self.available
        ):
            if self.available:
                attributes["held_stop_scope"] = self._stop_scope
            return attributes
        controllers = [self._coordinator.capability_controller]
        lease = hold_lease_attributes(
            controllers,
            self.entity_description.key,
            control=hold.up_control if hold is not None else None,
        )
        if hold is None or lease == hold_lease_attributes(
            controllers, self.entity_description.key, control=hold.down_control
        ):
            attributes.update(lease)
        if hold is not None:
            if any(
                controller is not None and controller.static_traits.scoped_hold_release is True
                for controller in controllers
            ):
                attributes["hold_scoped_release"] = True
            if not hold.timed_move:
                attributes["timed_move"] = False
            attributes.update(
                held_control_up=hold.up_control,
                held_control_down=hold.down_control,
                hold_start_delay_ms=hold.start_delay_ms,
                hold_release_delay_ms=hold.release_delay_ms,
                held_stop_scope=hold.stop_scope,
            )
            if hold.release_button_key is not None:
                attributes["hold_release_button_key"] = hold.release_button_key
        elif self.entity_description.stop_scope is not None:
            attributes["held_stop_scope"] = self.entity_description.stop_scope
        if self.entity_description.single_press:
            attributes["single_press"] = True
        return attributes

    @property
    def _stop_scope(self) -> Literal["motor", "side"]:
        """What this cover's STOP halts: its own motor, or every motor on the side."""
        hold = self.entity_description.hold
        if hold is not None:
            return hold.stop_scope
        return self.entity_description.stop_scope or "motor"

    @property
    def _position_key(self) -> str:
        """Return the key to look up in position_data."""
        return self.entity_description.position_key or self.entity_description.key

    @property
    def _motor_resource(self) -> str:
        """Return the scheduler resource for this physical position axis."""
        return self.entity_description.scheduler_resource or f"motor:{self._position_key}"

    @property
    def is_closed(self) -> bool | None:
        """Return if the cover is closed (flat position)."""
        if (closed := self.entity_description.closed_state) is not None:
            return self._coordinator.controller_state.get(closed)
        if self._coordinator.disable_angle_sensing:
            return None
        # We don't have position feedback for all motor types
        # Return None to indicate unknown state
        angle = self._coordinator.position_data.get(self._position_key)
        if angle is not None:
            # Use 1-degree tolerance for sensor noise/precision issues
            return angle < 1.0
        return None

    @property
    def is_opening(self) -> bool:
        """Return if the cover is opening."""
        return self._moves("opening")

    @property
    def is_closing(self) -> bool:
        """Return if the cover is closing."""
        return self._moves("closing")

    def _moves(self, motion: str) -> bool:
        """Whether this entity, or the bed's own report, has the motor moving this way."""
        if self._is_moving:
            return self._move_direction == ("open" if motion == "opening" else "close")
        reported = self.entity_description.motion_state
        return reported is not None and self._coordinator.controller_state.get(reported) == motion

    @property
    def current_cover_position(self) -> int | None:
        """Return current position of cover."""
        if self._coordinator.disable_angle_sensing:
            return None
        # Get position from position data if available
        position = self._coordinator.position_data.get(self._position_key)
        if position is None:
            return None

        # Check if bed type reports percentage directly (e.g., Keeson/Ergomotion)
        # Use bed_type constant check instead of controller to handle disconnected state
        if bed_traits(self._coordinator.bed_type).percentage_positions:
            # Position is already 0-100 percentage
            return min(100, max(0, int(position)))

        # Convert angle to percentage (0-100) using the description's max_angle
        max_angle = self.entity_description.max_angle
        return max(0, min(100, int((position / max_angle) * 100)))

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open the cover (raise the motor)."""
        await self._async_start_movement("open")

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close the cover (lower the motor)."""
        await self._async_start_movement("close")

    async def async_stop_cover(self, **kwargs: Any) -> None:
        """Stop the cover."""
        await self._async_stop_movement()

    async def _async_start_movement(self, direction: str) -> None:
        """Start moving the cover."""
        if not self._directions_available:
            return
        controller = self._coordinator.capability_controller
        if controller is not None and not controller.command_start_allowed((self._motor_resource,)):
            return
        _LOGGER.info(
            "Cover movement: %s %s (device: %s)",
            self.entity_description.key,
            direction,
            self._coordinator.name,
        )

        # Increment generation to track this specific movement
        self._movement_generation += 1
        current_generation = self._movement_generation

        self._is_moving = True
        self._move_direction = direction
        self.async_write_ha_state()

        try:
            _LOGGER.debug(
                "Starting %s movement for %s",
                direction,
                self.entity_description.key,
            )
            hold = self.entity_description.hold
            if hold is not None and hold.press_hold_ms is not None:
                control = hold.up_control if direction == "open" else hold.down_control
                duration_ms = hold.press_hold_ms

                async def held(controller: BedController) -> None:
                    await controller.hold_control(control, duration_ms)

                # Only the hold is timed; its start and release delays are not travel.
                tracked_hold = track_motor_command(
                    self.hass,
                    self.entity_description.key,
                    "up" if direction == "open" else "down",
                    held,
                )

                async def bounded_movement(controller: BedController) -> None:
                    controller.validate_hold_control(control, duration_ms)
                    if hold.press_is_native:
                        await tracked_hold(controller)
                        return
                    await controller.prepare_for_movement()
                    if hold.start_delay_ms:
                        await asyncio.sleep(hold.start_delay_ms / 1000)
                    await tracked_hold(controller)
                    if hold.release_delay_ms:
                        await asyncio.sleep(hold.release_delay_ms / 1000)

                await self._coordinator.async_execute_controller_command(
                    bounded_movement,
                    resource=self._motor_resource,
                )
            elif not await self._async_press_in_stream("up" if direction == "open" else "down"):
                movement = track_motor_command(
                    self.hass,
                    self.entity_description.key,
                    "up" if direction == "open" else "down",
                    self.entity_description.open_fn
                    if direction == "open"
                    else self.entity_description.close_fn,
                )

                async def prepared_movement(controller: BedController) -> None:
                    await controller.prepare_for_movement()
                    await movement(controller)

                await self._coordinator.async_execute_controller_command(
                    prepared_movement,
                    resource=self._motor_resource,
                )
            _LOGGER.debug(
                "Movement command sent for %s %s",
                self.entity_description.key,
                direction,
            )
        finally:
            # Only clear state if no newer movement has started
            if self._movement_generation == current_generation:
                self._is_moving = False
                self._move_direction = None
                self.async_write_ha_state()

    async def _async_press_in_stream(self, direction: str) -> bool:
        """Move this motor alongside the ones already moving, where the bed can.

        Returns False when the press must run as its own serial command.
        """
        coordinator = self._coordinator
        # Paired beds stay serial: a side has no stream of its own.
        if not isinstance(coordinator, AdjustableBedCoordinator):
            return False
        controller = coordinator.capability_controller
        if (
            controller is None
            or (press_ms := controller.stream_press_ms) is None
            or self._motor_resource not in (coordinator.stream_resources() or ())
        ):
            return False
        motor = self.entity_description.key
        try:
            # Refuse here: a member that fails in the stream ends every motor in it.
            controller.validate_timed_movement(motor, direction, press_ms)
        except ValueError as err:
            raise rejected(err) from err
        tracker = track_stream_member(self.hass, controller, motor, direction)
        await coordinator.async_execute_stream_member(
            motor=motor,
            resource=self._motor_resource,
            action=direction,
            duration_s=press_ms / 1000,
            on_wire=tracker.started if tracker is not None else None,
            on_left=tracker.finished if tracker is not None else None,
        )
        return True

    async def _async_stop_movement(self) -> None:
        """Stop the cover movement."""
        _LOGGER.info(
            "Cover stop: %s (device: %s)",
            self.entity_description.key,
            self._coordinator.name,
        )

        # Capture generation at stop start to avoid clearing state from a newer movement
        # that started after this stop was called (rapid stop→move sequence)
        stop_generation = self._movement_generation

        # A Stop never waits behind another motor's command (#516). A motor
        # streaming with others ends alone, its cleanup in the streamer;
        # otherwise the STOP pre-empts the motion holding the writer, on a
        # standalone bed or one side of a pair. A side-wide declared Stop ends
        # every motor's work, the stream too.
        motor_scoped = self._stop_scope == "motor"
        try:
            await self._coordinator.async_stop_motor(
                self.entity_description.stop_fn,
                self._motor_resource if motor_scoped else "motor:*",
                stream_member=motor_scoped,
            )
        finally:
            # Only clear state if no newer movement has started since stop was called
            if self._movement_generation == stop_generation:
                self._is_moving = False
                self._move_direction = None
                self.async_write_ha_state()
