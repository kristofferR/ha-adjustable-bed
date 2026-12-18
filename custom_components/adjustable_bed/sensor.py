"""Sensor entities for Adjustable Bed integration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, Platform, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .bed_traits import bed_traits
from .card import CARD_HIDDEN, motor_card
from .const import (
    BED_TYPE_LINAK,
    BED_TYPE_OKIN_UUID,
    CONF_BED_TYPE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PROTOCOL_VARIANT,
    DEFAULT_MOTOR_COUNT,
)
from .controller_state import ControllerState, StateKey
from .entity import AdjustableBedEntity
from .entity_discovery import async_setup_dynamic_entities
from .entity_runtime import EntityRuntime
from .entity_sweep import PlatformEntities, records_entities
from .paired_coordinator import entity_runtimes
from .position_estimate_entities import async_setup_estimate_sensors
from .runtime_data import entry_runtime
from .state_keys import MASSAGE_TIMER_MINUTES, massage_intensity

if TYPE_CHECKING:
    from .beds.entity_specs import ControllerStateSensorSpec

_LOGGER = logging.getLogger(__name__)

# Unit constant for angle measurements
UNIT_DEGREES = "°"
_COUNTDOWN_TICK_SECONDS: Final = 60.0
_POST_ACTION_REFRESH_DEBOUNCE_SECONDS: Final = 0.5
_INITIAL_SENSOR_POLL_DELAY: Final = 4.0


@dataclass(frozen=True, kw_only=True)
class AdjustableBedSensorEntityDescription(SensorEntityDescription):
    """Describes a Adjustable Bed sensor entity."""

    position_key: str
    min_motors: int = 2


SENSOR_DESCRIPTIONS: tuple[AdjustableBedSensorEntityDescription, ...] = (
    AdjustableBedSensorEntityDescription(
        key="back_angle",
        translation_key="back_angle",
        icon="mdi:angle-acute",
        native_unit_of_measurement=UNIT_DEGREES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        position_key="back",
        min_motors=2,
    ),
    AdjustableBedSensorEntityDescription(
        key="legs_angle",
        translation_key="legs_angle",
        icon="mdi:angle-acute",
        native_unit_of_measurement=UNIT_DEGREES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        position_key="legs",
        min_motors=2,
    ),
    AdjustableBedSensorEntityDescription(
        key="head_angle",
        translation_key="head_angle",
        icon="mdi:angle-acute",
        native_unit_of_measurement=UNIT_DEGREES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        position_key="head",
        min_motors=3,
    ),
    AdjustableBedSensorEntityDescription(
        key="feet_angle",
        translation_key="feet_angle",
        icon="mdi:angle-acute",
        native_unit_of_measurement=UNIT_DEGREES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        position_key="feet",
        min_motors=4,
    ),
)


@dataclass(frozen=True, kw_only=True)
class AdjustableBedMassageSensorEntityDescription(SensorEntityDescription):
    """Describes a massage state sensor entity."""

    state_key: StateKey[int | None] | StateKey[int | str | None]


MASSAGE_SENSOR_DESCRIPTIONS: tuple[AdjustableBedMassageSensorEntityDescription, ...] = (
    AdjustableBedMassageSensorEntityDescription(
        key="massage_head_level",
        translation_key="massage_head_level",
        icon="mdi:vibrate",
        state_class=SensorStateClass.MEASUREMENT,
        state_key=massage_intensity("head"),
    ),
    AdjustableBedMassageSensorEntityDescription(
        key="massage_foot_level",
        translation_key="massage_foot_level",
        icon="mdi:vibrate",
        state_class=SensorStateClass.MEASUREMENT,
        state_key=massage_intensity("foot"),
    ),
    AdjustableBedMassageSensorEntityDescription(
        key="massage_timer_mode",
        translation_key="massage_timer_mode",
        icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        state_key=MASSAGE_TIMER_MINUTES,
    ),
)


@records_entities(Platform.SENSOR)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up Adjustable Bed sensor entities."""
    coordinator = entry_runtime(hass, entry.entry_id)
    # Opt-in travel-time estimates and saved positions (#601).
    async_setup_estimate_sensors(hass, entry, async_add_entities)
    for runtime in entity_runtimes(coordinator):
        async_setup_dynamic_entities(
            entry, runtime, async_add_entities, partial(_sensor_entities_for, hass, runtime)
        )


def _sensor_entities_for(
    hass: HomeAssistant, coordinator: EntityRuntime
) -> list[SensorEntity]:
    """Build sensor entities for a single (child or standalone) coordinator."""
    entry = coordinator.entry  # ChildEntryView for a paired child; real entry otherwise
    motor_count = entry.data.get(CONF_MOTOR_COUNT, DEFAULT_MOTOR_COUNT)
    bed_type = entry.data.get(CONF_BED_TYPE)
    protocol_variant = entry.data.get(CONF_PROTOCOL_VARIANT)
    has_massage = entry.data.get(CONF_HAS_MASSAGE, False)
    # capability_controller: an offline paired side still gets its sensors built
    # from a client-free controller minted from config (see coordinator).
    controller = coordinator.capability_controller
    # An Okin UUID receiver without the position characteristic reports nothing.
    has_angle_feedback = (
        bed_traits(bed_type, protocol_variant).angle_sensors
        and (
            bed_type != BED_TYPE_OKIN_UUID
            or controller is None
            or controller.supports_position_feedback
        )
    ) or (controller is not None and controller.reports_angles)
    if controller is not None and controller.auto_enable_massage:
        has_massage = True
    position_number_keys = (
        {spec.position_key for spec in controller.position_number_specs}
        if controller is not None
        else set()
    )

    entities: list[SensorEntity] = []

    # Set up angle sensors only when both the protocol and configuration support it.
    if not coordinator.disable_angle_sensing:
        if bed_type == BED_TYPE_LINAK:
            _LOGGER.debug("Skipping duplicate Linak angle sensors")
        elif not has_angle_feedback:
            _LOGGER.debug("Skipping angle sensors for %s - no angle feedback", bed_type)
        else:
            for description in SENSOR_DESCRIPTIONS:
                if description.position_key in position_number_keys:
                    continue
                if motor_count >= description.min_motors:
                    entities.append(AdjustableBedAngleSensor(coordinator, description))
    else:
        _LOGGER.debug("Angle sensing disabled, skipping angle sensor creation")

    # Set up massage state sensors (only for beds with massage and state feedback)
    # Keeson/Ergomotion beds have state feedback via BLE notifications
    if has_massage and controller is not None:
        if controller.reports_massage_state:
            _LOGGER.debug(
                "Setting up massage state sensors for %s (variant: %s)",
                coordinator.name,
                protocol_variant,
            )
            for massage_desc in MASSAGE_SENSOR_DESCRIPTIONS:
                entities.append(AdjustableBedMassageSensor(coordinator, massage_desc))

    if controller is not None:
        specs = controller.controller_state_sensor_specs
        entities.extend(
            AdjustableBedControllerStateSensor(coordinator, spec) for spec in specs
        )

    return entities


class AdjustableBedAngleSensor(AdjustableBedEntity, SensorEntity):
    """Sensor entity for Adjustable Bed angle measurements."""

    entity_description: AdjustableBedSensorEntityDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, motor_card(description.position_key))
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
    def _handle_position_update(self, position_data: dict[str, float]) -> None:
        """Handle position data update.

        The position_data parameter is provided by the callback interface but not
        used here since we read from the coordinator's position_data in native_value.
        """
        # position_data is intentionally unused - we read from coordinator in native_value
        del position_data  # Mark as intentionally unused
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the sensor value."""
        return self._coordinator.position_data.get(self.entity_description.position_key)


class AdjustableBedMassageSensor(AdjustableBedEntity, SensorEntity):
    """Sensor entity for Adjustable Bed massage state feedback."""

    entity_description: AdjustableBedMassageSensorEntityDescription

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedMassageSensorEntityDescription,
    ) -> None:
        """Initialize the massage sensor."""
        super().__init__(coordinator, CARD_HIDDEN)
        self.entity_description = description
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        self._unregister_callback: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Run when entity is added to hass."""
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_state_update
        )

    async def async_will_remove_from_hass(self) -> None:
        """Run when entity is removed from hass."""
        if self._unregister_callback:
            self._unregister_callback()
        await super().async_will_remove_from_hass()

    @callback
    def _handle_state_update(self, _state: ControllerState) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> str | int | None:
        """Return the value the controller last published."""
        key = self.entity_description.state_key
        state = self._coordinator.controller_state
        if key != MASSAGE_TIMER_MINUTES:
            # Like the massage number, a connected bed with no report yet shows zero.
            if key not in state:
                return None if self._coordinator.controller is None else 0
            value = state[key]
            return value if isinstance(value, (str, int)) else None
        value = state.get(key)
        # Minutes; 0 while no timer runs.
        return value if isinstance(value, int) else None


class AdjustableBedControllerStateSensor(AdjustableBedEntity, SensorEntity):
    """Diagnostic sensor backed by typed controller-published state."""

    def __init__(
        self,
        coordinator: EntityRuntime,
        spec: ControllerStateSensorSpec,
    ) -> None:
        """Initialize a controller-state sensor."""
        super().__init__(coordinator, spec.card)
        self._spec = spec
        self._attr_unique_id = coordinator.entity_unique_id(spec.key)
        self._attr_translation_key = spec.translation_key
        self._attr_icon = spec.icon
        self._attr_entity_category = spec.entity_category
        self._attr_entity_registry_enabled_default = spec.entity_registry_enabled_default
        self._attr_native_unit_of_measurement = spec.native_unit_of_measurement
        self._attr_suggested_display_precision = spec.suggested_display_precision
        self._attr_device_class = spec.device_class
        self._attr_state_class = spec.state_class or (
            SensorStateClass.MEASUREMENT if spec.native_unit_of_measurement is not None else None
        )
        self._retention_seconds: float | None = (
            float(spec.retention_seconds)
            if spec.retention_seconds is not None and spec.retention_seconds > 0
            else None
        )
        self._poll_interval: float | None = (
            float(spec.poll_interval_seconds)
            if spec.poll_interval_seconds is not None and spec.poll_interval_seconds > 0
            else None
        )
        self._countdown_bucket_minutes: int | None = (
            spec.countdown_bucket_minutes
            if spec.countdown_bucket_minutes is not None and spec.countdown_bucket_minutes > 0
            else None
        )
        self._refresh_trigger_key = spec.refresh_trigger_key
        self._retained_value: str | int | float | datetime | None = None
        self._reported_bucket: int | None = None
        self._countdown_value: int | None = None
        self._last_fresh_report_at: float | None = None
        self._retention_timer: asyncio.TimerHandle | None = None
        self._countdown_timer: asyncio.TimerHandle | None = None
        self._refresh_timer: asyncio.TimerHandle | None = None
        self._refresh_task: asyncio.Task[None] | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._seen_refresh_trigger: object = (
            coordinator.controller_state.get(spec.refresh_trigger_key)
            if spec.refresh_trigger_key is not None
            else None
        )
        self._unregister_callback: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Subscribe to controller-state changes."""
        await super().async_added_to_hass()
        self._unregister_callback = self._coordinator.register_controller_state_callback(
            self._handle_controller_state_update
        )
        if self._poll_interval is not None:
            self._poll_task = self.hass.async_create_background_task(
                self._async_sensor_poll_loop(),
                name=f"adjustable_bed_sensor_poll_{self._coordinator.address}_{self._spec.key}",
            )

    async def async_will_remove_from_hass(self) -> None:
        """Unsubscribe from controller-state changes."""
        poll_task, self._poll_task = self._poll_task, None
        if poll_task is not None:
            poll_task.cancel()
        self._cancel_retention_timer()
        self._cancel_countdown_timer()
        self._cancel_refresh_timer()
        refresh_task, self._refresh_task = self._refresh_task, None
        if refresh_task is not None:
            refresh_task.cancel()
        if self._unregister_callback is not None:
            self._unregister_callback()
            self._unregister_callback = None
        await super().async_will_remove_from_hass()

    def _cancel_retention_timer(self) -> None:
        if self._retention_timer is not None:
            self._retention_timer.cancel()
            self._retention_timer = None

    def _cancel_countdown_timer(self) -> None:
        if self._countdown_timer is not None:
            self._countdown_timer.cancel()
            self._countdown_timer = None

    def _cancel_refresh_timer(self) -> None:
        if self._refresh_timer is not None:
            self._refresh_timer.cancel()
            self._refresh_timer = None

    def _countdown_floor(self) -> int:
        assert self._reported_bucket is not None
        assert self._countdown_bucket_minutes is not None
        return max(1, self._reported_bucket - self._countdown_bucket_minutes + 1)

    def _arm_retention_timer(self) -> None:
        self._cancel_retention_timer()
        if self._retention_seconds is None:
            return
        hass = getattr(self, "hass", None)
        if hass is None:
            return

        def expire() -> None:
            self._retention_timer = None
            if self._coordinator.controller is not None:
                live = self._coordinator.controller_state.get(self._spec.state_key)
                if isinstance(live, (str, int, float, datetime)) and not isinstance(live, bool):
                    self._arm_retention_timer()
                    return
            self._cancel_countdown_timer()
            if self._retained_value is not None or self._countdown_value is not None:
                self._retained_value = None
                self._reported_bucket = None
                self._countdown_value = None
                self.async_write_ha_state()

        self._retention_timer = hass.loop.call_later(self._retention_seconds, expire)

    def _arm_countdown_timer(self) -> None:
        self._cancel_countdown_timer()
        if (
            self._countdown_bucket_minutes is None
            or self._reported_bucket is None
            or self._reported_bucket <= 0
            or self._countdown_value is None
        ):
            return
        if self._countdown_value <= self._countdown_floor():
            return
        hass = getattr(self, "hass", None)
        if hass is None:
            return

        def tick() -> None:
            self._countdown_timer = None
            if self._reported_bucket is None or self._countdown_value is None:
                return
            floor = self._countdown_floor()
            if self._countdown_value > floor:
                self._countdown_value -= 1
                self._retained_value = self._countdown_value
                self.async_write_ha_state()
                if self._countdown_value > floor:
                    self._arm_countdown_timer()

        self._countdown_timer = hass.loop.call_later(_COUNTDOWN_TICK_SECONDS, tick)

    def _schedule_post_action_refresh(self) -> None:
        self._cancel_refresh_timer()
        hass = getattr(self, "hass", None)
        if hass is None:
            return

        def launch() -> None:
            self._refresh_timer = None
            if self._refresh_task is not None and not self._refresh_task.done():
                return
            self._refresh_task = hass.async_create_background_task(
                self._async_run_post_action_refresh(),
                name=f"adjustable_bed_sensor_refresh_{self._coordinator.address}_{self._spec.key}",
            )

        self._refresh_timer = hass.loop.call_later(_POST_ACTION_REFRESH_DEBOUNCE_SECONDS, launch)

    async def _async_run_post_action_refresh(self) -> None:
        """Run one debounced, preemptible telemetry poll after a massage action."""
        try:
            await self._coordinator.async_execute_controller_query(
                lambda ctrl: ctrl.async_poll_light_state(),
                cancel_running=False,
                skip_disconnect=False,
                preemptible=True,
            )
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            _LOGGER.debug("Post-action sensor refresh preempted for %s", self._coordinator.address)
        except (HomeAssistantError, BleakError, ConnectionError, TimeoutError, RuntimeError) as err:
            _LOGGER.debug(
                "Post-action sensor refresh skipped for %s: %s",
                self._coordinator.address,
                err,
            )
        finally:
            if self._refresh_task is asyncio.current_task():
                self._refresh_task = None

    def _loop_time(self) -> float | None:
        hass = getattr(self, "hass", None)
        return hass.loop.time() if hass is not None else None

    async def _async_sensor_poll_loop(self) -> None:
        """Fallback periodic poll when no other entity refreshed telemetry recently."""
        assert self._poll_interval is not None
        delay = _INITIAL_SENSOR_POLL_DELAY
        try:
            while True:
                await asyncio.sleep(delay)
                delay = self._poll_interval
                await self._async_poll_sensor_once()
        except asyncio.CancelledError:
            raise
        finally:
            if self._poll_task is asyncio.current_task():
                self._poll_task = None

    async def _async_poll_sensor_once(self) -> None:
        """Poll telemetry only if no fresh report arrived within the poll interval."""
        if self._poll_interval is None or self._coordinator.is_connecting:
            return
        now = self._loop_time()
        if (
            now is not None
            and self._last_fresh_report_at is not None
            and (now - self._last_fresh_report_at) < self._poll_interval
        ):
            return
        already_connected = self._coordinator.is_connected
        try:
            await self._coordinator.async_execute_controller_query(
                lambda ctrl: ctrl.async_poll_light_state(),
                cancel_running=False,
                skip_disconnect=already_connected,
                preemptible=True,
                preserve_idle_deadline=already_connected,
            )
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise
            _LOGGER.debug("Background sensor poll preempted for %s", self._coordinator.address)
            return
        except (HomeAssistantError, BleakError, ConnectionError, TimeoutError, RuntimeError) as err:
            _LOGGER.debug("Background sensor poll skipped for %s: %s", self._coordinator.address, err)
            return
        live = self._coordinator.controller_state.get(self._spec.state_key)
        if isinstance(live, (str, int, float, datetime)) and not isinstance(live, bool):
            self._last_fresh_report_at = self._loop_time()
            if self._retention_seconds is not None:
                self._arm_retention_timer()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        """Refresh when this sensor or one of its attributes changed."""
        if self._refresh_trigger_key is not None and self._refresh_trigger_key in state:
            trigger = state[self._refresh_trigger_key]
            if type(trigger) is int and trigger != self._seen_refresh_trigger:
                self._seen_refresh_trigger = trigger
                self._schedule_post_action_refresh()
        watched = {self._spec.state_key, *self._spec.attribute_keys}
        if not watched.intersection(state):
            return
        if self._spec.state_key in state and (
            self._retention_seconds is not None or self._countdown_bucket_minutes is not None
        ):
            raw = state[self._spec.state_key]
            value: str | int | float | datetime | None = (
                raw if isinstance(raw, (str, int, float, datetime)) and not isinstance(raw, bool) else None
            )
            if value is None:
                if self._retention_timer is not None and self._retained_value is not None:
                    if not set(self._spec.attribute_keys).intersection(state):
                        return
                else:
                    self._cancel_retention_timer()
                    self._cancel_countdown_timer()
                    self._retained_value = None
                    self._reported_bucket = None
                    self._countdown_value = None
            else:
                self._last_fresh_report_at = self._loop_time()
                if self._retention_seconds is not None:
                    self._arm_retention_timer()
                if self._countdown_bucket_minutes is not None and type(value) is int:
                    if value <= 0:
                        self._reported_bucket = 0
                        self._countdown_value = 0
                        self._retained_value = 0
                        self._cancel_countdown_timer()
                    elif value != self._reported_bucket:
                        self._reported_bucket = value
                        self._countdown_value = value
                        self._retained_value = value
                        self._arm_countdown_timer()
                    elif self._countdown_timer is None:
                        self._arm_countdown_timer()
                else:
                    self._retained_value = value
        self.async_write_ha_state()

    @property
    def native_value(self) -> str | int | float | datetime | None:
        """Return the latest controller-published value."""
        if self._countdown_value is not None:
            return self._countdown_value
        if self._retained_value is not None:
            return self._retained_value
        value = self._coordinator.controller_state.get(self._spec.state_key)
        return value if isinstance(value, (str, int, float, datetime)) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the parser metadata selected by the controller spec."""
        state = self._coordinator.controller_state
        return {
            **self._base_attributes(),
            **{key: state[key] for key in self._spec.attribute_keys if key in state},
        }
