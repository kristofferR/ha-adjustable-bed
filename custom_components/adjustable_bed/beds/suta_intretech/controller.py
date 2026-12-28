"""Controller for SUTA (Intretech) framed (`0xAF`/`0xBF`) and legacy 5-byte beds."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import EntityCategory, UnitOfLength
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...alarm import AlarmCapability, AlarmRequest
from ...app_session import app_session
from ...card import (
    CARD_CONTROLLED_SIDE,
    CARD_HIDDEN,
    CARD_MASSAGE,
    CardRole,
    memory_card,
    motor_card,
)
from ...codec import suta_intretech as wire
from ...command_scheduler import (
    CommandContext,
    Delivery,
    command_frames_not_counted,
    current_command_context,
    delivered,
    note_frame_skipped,
)
from ...const import (
    BED_TYPE_SUTA_INTRETECH,
    CONF_BLE_DEVICE_NAME,
    CONF_PAIR_MODE,
    CONF_SUTA_INTRETECH_PIN,
    PAIR_MODE_SINGLE_ADDRESS,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from ...controller_state import StateKey, StateUpdate, sided, sided_updates
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...position_seek import PositionSeekPolicy
from ...profiles import suta_intretech as app
from ...state_keys import (
    AUTOMATIC_LIGHT,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import massage_button, save_button, unique_buttons
from ..entity_specs import (
    POSITION_UNIT_DEGREES,
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
    massage_timer_sensor_spec,
)
from ..lifecycle import CapabilitySnapshotPolicy, ControllerSession
from ..running_position import BOTH_SIDES, SIDES, RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext

_WRITE_PROPERTIES: Final = frozenset(("write", "write-without-response"))
_NOTIFY_PROPERTIES: Final = frozenset(("notify", "indicate"))
_WRITE_TIMEOUT: Final = 5.0
_DEFAULT_HOLD_MS: Final = 300
_ALARM_LIST_SETTLE_S: Final = 0.25
_FRAME_SIDES: Final = {
    wire.LEGACY_BED_LEFT: 0,
    wire.LEGACY_BED_RIGHT: 1,
    wire.BED_LEFT: 0,
    wire.BED_RIGHT: 1,
}
_POSITION_KEYS: Final = (wire.KEY_ZEROG, wire.KEY_FLAT, wire.KEY_M1, wire.KEY_M2, wire.KEY_MEMORY)
_LEGACY_POSITION_KEYS: Final = (
    wire.LEGACY_KEY_ZEROG, wire.LEGACY_KEY_FLAT, wire.LEGACY_KEY_M1, wire.LEGACY_KEY_M2,
)

# Controller-owned typed state keys
CONTROLLED_SIDE: Final = StateKey[str | None]("suta_intretech_controlled_side")
BED_COUNT: Final = StateKey[int | None]("suta_intretech_bed_count")
FIRMWARE_VERSION: Final = StateKey[str | None]("suta_intretech_firmware_version")
LUMBAR_EXTENSION: Final = StateKey[float | None]("suta_intretech_lumbar_extension")
LEGACY_TIMER_MINUTES: Final = StateKey[int | None]("suta_intretech_legacy_massage_timer")

DIAG_LEFT_CONTROL_BOX: Final = StateKey[bool | None]("suta_intretech_left_control_box_problem")
DIAG_LEFT_REMOTE: Final = StateKey[bool | None]("suta_intretech_left_remote_problem")
DIAG_LEFT_HEAD: Final = StateKey[bool | None]("suta_intretech_left_head_actuator_problem")
DIAG_LEFT_LUMBAR: Final = StateKey[bool | None]("suta_intretech_left_lumbar_actuator_problem")
DIAG_LEFT_BACK: Final = StateKey[bool | None]("suta_intretech_left_back_actuator_problem")
DIAG_LEFT_FOOT: Final = StateKey[bool | None]("suta_intretech_left_foot_actuator_problem")

DIAG_RIGHT_CONTROL_BOX: Final = StateKey[bool | None]("suta_intretech_right_control_box_problem")
DIAG_RIGHT_REMOTE: Final = StateKey[bool | None]("suta_intretech_right_remote_problem")
DIAG_RIGHT_HEAD: Final = StateKey[bool | None]("suta_intretech_right_head_actuator_problem")
DIAG_RIGHT_LUMBAR: Final = StateKey[bool | None]("suta_intretech_right_lumbar_actuator_problem")
DIAG_RIGHT_BACK: Final = StateKey[bool | None]("suta_intretech_right_back_actuator_problem")
DIAG_RIGHT_FOOT: Final = StateKey[bool | None]("suta_intretech_right_foot_actuator_problem")

_INTRETECH_MOTOR_KEYS: Final[dict[str, int]] = {
    "head_up": wire.KEY_HEAD_UP,
    "head_down": wire.KEY_HEAD_DOWN,
    "back_up": wire.KEY_BACK_UP,
    "back_down": wire.KEY_BACK_DOWN,
    "lumbar_up": wire.KEY_WAIST_UP,
    "lumbar_down": wire.KEY_WAIST_DOWN,
    "legs_up": wire.KEY_FOOT_UP,
    "legs_down": wire.KEY_FOOT_DOWN,
}
_LEGACY_MOTOR_KEYS: Final[dict[str, int]] = {
    "head_up": wire.LEGACY_KEY_HEAD_UP,
    "head_down": wire.LEGACY_KEY_HEAD_DOWN,
    "back_up": wire.LEGACY_KEY_BACK_UP,
    "back_down": wire.LEGACY_KEY_BACK_DOWN,
    "lumbar_up": wire.LEGACY_KEY_WAIST_UP,
    "lumbar_down": wire.LEGACY_KEY_WAIST_DOWN,
    "legs_up": wire.LEGACY_KEY_FOOT_UP,
    "legs_down": wire.LEGACY_KEY_FOOT_DOWN,
}
_AXIS_DEFAULT_INTRETECH_KEY: Final[dict[str, int]] = {
    "head": wire.KEY_HEAD_UP,
    "back": wire.KEY_BACK_UP,
    "lumbar": wire.KEY_WAIST_UP,
    "legs": wire.KEY_FOOT_UP,
}
_AXIS_MAX_ANGLES: Final[dict[str, float]] = {
    "head": wire.HEAD_ANGLE_MAX,
    "back": wire.BACK_ANGLE_MAX,
    "lumbar": wire.WAIST_LENGTH_MAX_CM,
    "legs": wire.FOOT_ANGLE_MAX,
}
_POS_ID_TO_WAKE_ACTION: Final[dict[int, str]] = {
    wire.ALARM_POS_ZEROG: "zero_g",
    wire.ALARM_POS_FLAT: "flat",
    wire.ALARM_POS_M1: "memory_1",
    wire.ALARM_POS_M2: "memory_2",
    wire.ALARM_POS_BACK_FOOT: "all_up",
    wire.ALARM_POS_MEMORY: "memory_1",
}


class _SutaIntretechSeekPolicy(PositionSeekPolicy):
    """Require a confirmed post-submit 0x54 reply for every Intretech seek sample."""

    cached_position_feedback_max_age: float = 0.0
    requires_confirmed_position_read: bool = True


@dataclass(slots=True)
class _Selection:
    side: str = SIDE_BOTH


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    response: bool
    ready: bool = False
    pkg_idx: int = 0
    last_write_time: float = 0.0
    active_key: int | None = None
    active_bed: int | None = None
    last_axis_key: dict[str, int] = field(default_factory=dict)
    cleanup_context: CommandContext | None = None
    sensor_queried: bool = False
    version_event: asyncio.Event = field(default_factory=asyncio.Event)
    pin_verify_waiter: asyncio.Future[bool] | None = None
    pin_modify_waiter: asyncio.Future[bool] | None = None
    rename_waiter: asyncio.Future[bool] | None = None
    alarm_ack_waiter: tuple[int, int, asyncio.Future[wire.AlarmAck]] | None = None
    pending_alarm_acks: dict[int, int] = field(default_factory=dict)
    tainted_alarm_beds: set[int] = field(default_factory=set)
    sensor_waiter: asyncio.Future[bool] | None = None
    status_waiter: asyncio.Future[wire.ElectronicStatusReport] | None = None
    position_waiter: tuple[int, asyncio.Future[wire.PositionReport]] | None = None
    pending_position_queries: dict[int, int] = field(default_factory=dict)
    tainted_seek_beds: set[int] = field(default_factory=set)


def _roles(client: BleakClient) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic, bool]:
    if not client.is_connected or client.services is None:
        raise BedNotConnectedError("suta_intretech_gatt")
    service = next((svc for svc in client.services if svc.uuid.lower() == wire.SERVICE_UUID), None)
    if service is None:
        raise BedNotConnectedError("suta_intretech_gatt")
    writer = service.get_characteristic(wire.WRITE_CHAR_UUID)
    notifier = service.get_characteristic(wire.NOTIFY_CHAR_UUID)
    if (
        writer is None
        or notifier is None
        or not _WRITE_PROPERTIES.intersection(writer.properties)
        or not _NOTIFY_PROPERTIES.intersection(notifier.properties)
    ):
        raise BedNotConnectedError("suta_intretech_gatt")
    # The app sets no write type, so Android writes without a response where it can. Asking
    # for the response tells us when a key did not arrive.
    return writer, notifier, "write" in writer.properties


async def build_controller(ctx: BuildContext) -> BedController:
    """Build a SUTA (Intretech) controller for the configured address and model."""
    intretech = app.is_intretech_mac(ctx.coordinator.address)
    stored_name = ctx.data.get(CONF_BLE_DEVICE_NAME)
    ble_name = (
        ctx.advertisement_local_name
        or ctx.advertisement_name
        or (stored_name if isinstance(stored_name, str) else None)
        or ctx.live_device_name
    )
    layout = app.resolve_layout(ctx.variant, ble_name, intretech=intretech)
    pin = app.effective_pin(ctx.data.get(CONF_SUTA_INTRETECH_PIN))
    return SutaIntretechController(
        ctx.coordinator,
        layout=layout,
        intretech=intretech,
        pin=pin,
        capability_snapshot=ctx.stored_capabilities(BED_TYPE_SUTA_INTRETECH),
    )


async def _run_massage_timer(controller: BedController) -> None:
    await require_controller(controller, SutaIntretechController).massage_timer_step()


async def _run_massage_intensity(controller: BedController, level: str) -> None:
    await require_controller(controller, SutaIntretechController).set_500i_massage_intensity(level)


async def _run_save_zero_g(controller: BedController) -> None:
    await require_controller(controller, SutaIntretechController).program_zero_g()


async def _run_save_zero_g_confirmed(controller: BedController) -> None:
    await require_controller(controller, SutaIntretechController).program_zero_g_confirmed()


async def _run_refresh_diagnostics(controller: BedController) -> None:
    await require_controller(controller, SutaIntretechController).refresh_electronic_diagnostics()


async def _run_select_side(controller: BedController, option: str) -> None:
    await require_controller(controller, SutaIntretechController).select_controlled_side(option)


class SutaIntretechController(RunningPosition):
    """Controller for SUTA (Intretech) framed and legacy 5-byte beds."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        layout: app.ModelLayout,
        intretech: bool,
        pin: str = app.DEFAULT_PIN,
        capability_snapshot: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.layout = layout
        self._intretech = intretech
        self._pin = pin
        self._link: _Link | None = None
        self._session: ControllerSession | None = None
        self._selection = app_session(
            coordinator.hass,
            coordinator.address,
            ("suta_intretech_selection", layout.key),
            _Selection,
        )

        saved = capability_snapshot or {}
        saved_count = saved.get("bed_count")
        self._bed_count: int | None = (
            saved_count if intretech and isinstance(saved_count, int) and saved_count in (1, 2) else None
        )
        saved_minor = saved.get("fw_minor")
        self._fw_minor: int | None = (
            saved_minor if intretech and isinstance(saved_minor, int) and not isinstance(saved_minor, bool) else None
        )
        self._fw_version: str | None = None
        self._side_positions: dict[str, dict[str, float]] = {SIDE_LEFT: {}, SIDE_RIGHT: {}}
        self._side_lumbar: dict[str, float | None] = {SIDE_LEFT: None, SIDE_RIGHT: None}
        self._side_light_on: dict[str, bool | None] = {SIDE_LEFT: None, SIDE_RIGHT: None}
        self._side_massage: dict[str, tuple[int, int] | None] = {SIDE_LEFT: None, SIDE_RIGHT: None}
        self._light_sensor_on: bool | None = None
        self._alarms: dict[tuple[int, int], wire.AlarmRecord] = {}
        self._electronic_status: wire.ElectronicStatusReport | None = None
        self._position_max_times: dict[str, int] | None = None
        self._legacy_timer_armed = False

        if self._intretech and self._bed_count == 1:
            self._selection.side = SIDE_LEFT
        self.forward_controller_state_updates(CONTROLLED_SIDE(self._selection.side))

    # ------------------------------------------------------------------
    # Capabilities & metadata
    # ------------------------------------------------------------------

    @property
    def is_intretech(self) -> bool:
        """Whether this bed uses the MAC-selected ``A4:0D:BC`` framed protocol."""
        return self._intretech

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE_CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return self._intretech

    @property
    def supports_single_address_pairing(self) -> bool:
        return not self._intretech or self._bed_count == 2

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return self._intretech

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        if not self._intretech:
            return None
        return CapabilitySnapshotPolicy(deferred_reload=True, reconcile_on_persistent_link=True)

    def capability_snapshot(self) -> dict[str, Any] | None:
        if not self._intretech:
            return None
        snapshot: dict[str, Any] = {}
        if self._bed_count in (1, 2):
            snapshot["bed_count"] = self._bed_count
        if self._fw_minor is not None:
            snapshot["fw_minor"] = self._fw_minor
        return snapshot or None

    @property
    def supports_position_feedback(self) -> bool:
        return self._intretech

    @property
    def position_seek_policy(self) -> PositionSeekPolicy:
        return _SutaIntretechSeekPolicy(self)

    @property
    def reports_angles(self) -> bool:
        # Intretech exposes its exact angle axes through position_number_specs;
        # Legacy reports no position data at all.
        return False

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        if not self._intretech:
            return ()
        specs: list[PositionNumberSpec] = [
            build_position_number_spec("back", max_value=wire.BACK_ANGLE_MAX, unit=POSITION_UNIT_DEGREES),
            build_position_number_spec("legs", max_value=wire.FOOT_ANGLE_MAX, unit=POSITION_UNIT_DEGREES),
        ]
        if "head" in self.layout.motors:
            specs.insert(
                0,
                build_position_number_spec(
                    "head", max_value=wire.HEAD_ANGLE_MAX, unit=POSITION_UNIT_DEGREES
                ),
            )
        return tuple(specs)

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self.layout.motors

    @property
    def supports_stop_all(self) -> bool:
        # Legacy has a dedicated global release/stop frame (01 <bed> 000000).
        # Intretech releases each moving motor with is_action=False for that motor key;
        # KEY_UP (0x16) is unused in the app.
        return not self._intretech

    @property
    def supports_preset_flat(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return self.layout.memory_slots > 0

    @property
    def memory_slot_count(self) -> int:
        return self.layout.memory_slots

    @property
    def supports_memory_programming(self) -> bool:
        return self.layout.memory_slots > 0

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.layout.memory_slots + 1))

    @property
    def supports_massage(self) -> bool:
        return self.layout.has_massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.layout.has_massage

    @property
    def reports_massage_state(self) -> bool:
        return self._intretech and self.layout.has_massage

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self.layout.has_massage

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self.layout.has_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.layout.has_massage and not self.layout.uses_500i_massage

    @property
    def supports_lights(self) -> bool:
        return self._intretech and self.layout.has_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.layout.has_light

    @property
    def supports_light_state_feedback(self) -> bool:
        return self._intretech and self.layout.has_light

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return not self._intretech and self.layout.has_light

    @property
    def reads_light_state_on_connect(self) -> bool:
        return self._intretech and self.layout.has_light

    @property
    def supports_automatic_light(self) -> bool:
        return (
            self._intretech
            and self.layout.supports_light_sensor_gate
            and self._fw_minor is not None
            and self._fw_minor >= 22
        )

    @property
    def supports_clock_sync(self) -> bool:
        return self._intretech

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._intretech:
            return None
        return AlarmCapability(
            wake_actions=self.layout.alarm_wake_actions,
            weekdays=True,
            slots=3,
            first_slot=1,
            massage_levels=3 if self.layout.has_massage else 0,
            writes_disabled_schedule=True,
            time_to_turn_off=True,
        )

    @property
    def supports_device_rename(self) -> bool:
        return self._intretech

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"{axis}_{direction}"
            for axis in self.layout.motors
            for direction in ("up", "down")
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        stop_scope = "motor" if self._intretech else "side"
        specs: list[MotorControlSpec] = []
        for axis in self.layout.motors:
            up, down = f"{axis}_up", f"{axis}_down"
            specs.append(
                MotorControlSpec(
                    axis,
                    axis,
                    partial(_move_motor, control=up),
                    partial(_move_motor, control=down),
                    partial(_stop_motor, axis=axis),
                    position_key=axis if axis != "lumbar" else None,
                    max_angle=_AXIS_MAX_ANGLES[axis],
                    hold=ControllerMotorHoldSpec(
                        up, down, stop_scope=stop_scope, press_hold_ms=None
                    ),
                    timed_move_fn=partial(_timed_move_motor, up=up, down=down),
                )
            )
        return tuple(specs)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec | None] = []
        for slot in range(1, self.layout.memory_slots + 1):
            buttons.append(
                ControllerButtonSpec(
                    f"program_memory_{slot}",
                    f"Save memory {slot}",
                    lambda ctrl, s=slot: ctrl.program_memory(s),
                    translation_key=f"program_memory_{slot}",
                    confirmed_press_fn=lambda ctrl, s=slot: ctrl.program_memory_confirmed(s),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    combine_sides=False,
                    card=memory_card(slot, save=True),
                )
            )
        buttons.append(
            save_button(
                "suta_intretech_save_zero_g",
                "Save zero gravity",
                _run_save_zero_g,
                confirmed_press_fn=_run_save_zero_g_confirmed,
                enforce_confirmation=True,
                combine_sides=False,
            )
        )
        if self.layout.has_massage:
            buttons.append(
                massage_button(
                    "suta_intretech_massage_timer",
                    "Cycle massage timer",
                    _run_massage_timer,
                )
            )
            if self.layout.uses_500i_massage:
                buttons.extend(
                    (
                        massage_button(
                            "suta_intretech_massage_intensity_low",
                            "Low massage intensity",
                            partial(_run_massage_intensity, level="low"),
                        ),
                        massage_button(
                            "suta_intretech_massage_intensity_medium",
                            "Medium massage intensity",
                            partial(_run_massage_intensity, level="medium"),
                        ),
                        massage_button(
                            "suta_intretech_massage_intensity_high",
                            "High massage intensity",
                            partial(_run_massage_intensity, level="high"),
                        ),
                    )
                )
        if self._intretech:
            buttons.append(
                ControllerButtonSpec(
                    "suta_intretech_refresh_diagnostics",
                    "Refresh electronic diagnostics",
                    _run_refresh_diagnostics,
                    icon="mdi:stethoscope",
                    translation_key="suta_intretech_refresh_diagnostics",
                    cancel_movement=False,
                    inspection=True,
                    diagnostic=True,
                    entity_registry_enabled_default=False,
                    combine_sides=False,
                    card=CARD_HIDDEN,
                )
            )
        return unique_buttons(buttons)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self.command_side is not None:
            return ()
        if self._intretech and self._bed_count != 2:
            return ()
        if self._intretech:
            return (
                ControllerSelectSpec(
                    "suta_intretech_controlled_side",
                    "suta_intretech_controlled_side",
                    CONTROLLED_SIDE,
                    (SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT),
                    _run_select_side,
                    cancel_running=False,
                    card=CARD_CONTROLLED_SIDE,
                ),
            )
        return (
            ControllerSelectSpec(
                "suta_intretech_controlled_side",
                "suta_intretech_controlled_side",
                CONTROLLED_SIDE,
                (SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT),
                _run_select_side,
                local_select_fn=self._select_side_local,
                cancel_running=False,
                card=CARD_CONTROLLED_SIDE,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs: list[ControllerStateSensorSpec] = []
        if self._intretech:
            if "lumbar" in self.layout.motors:
                specs.append(
                    ControllerStateSensorSpec(
                        "suta_intretech_lumbar_extension",
                        "suta_intretech_lumbar_extension",
                        LUMBAR_EXTENSION,
                        "mdi:lumbar-vertebrae",
                        native_unit_of_measurement=UnitOfLength.CENTIMETERS,
                        entity_registry_enabled_default=True,
                        suggested_display_precision=1,
                        card=motor_card("lumbar", CardRole.POSITION),
                        entity_category=None,
                        device_class=SensorDeviceClass.DISTANCE,
                    )
                )
            specs.extend(
                (
                    ControllerStateSensorSpec(
                        "suta_intretech_firmware_version",
                        "suta_intretech_firmware_version",
                        FIRMWARE_VERSION,
                        "mdi:chip",
                        entity_registry_enabled_default=False,
                        card=CARD_HIDDEN,
                        entity_category=EntityCategory.DIAGNOSTIC,
                    ),
                    ControllerStateSensorSpec(
                        "suta_intretech_bed_count",
                        "suta_intretech_bed_count",
                        BED_COUNT,
                        "mdi:bed-double",
                        entity_registry_enabled_default=False,
                        card=CARD_HIDDEN,
                        entity_category=EntityCategory.DIAGNOSTIC,
                    ),
                )
            )
        elif self.layout.has_massage:
            specs.append(
                massage_timer_sensor_spec(
                    "suta_intretech_massage_timer",
                    "suta_intretech_massage_timer",
                    LEGACY_TIMER_MINUTES,
                    card=CARD_MASSAGE,
                )
            )
        return tuple(specs)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self._intretech:
            return ()
        specs: list[ControllerStateBinarySensorSpec] = [
            self._diag_spec("suta_intretech_left_control_box", DIAG_LEFT_CONTROL_BOX),
            self._diag_spec("suta_intretech_left_remote", DIAG_LEFT_REMOTE),
            self._diag_spec("suta_intretech_left_back_actuator", DIAG_LEFT_BACK),
            self._diag_spec("suta_intretech_left_foot_actuator", DIAG_LEFT_FOOT),
        ]
        if self.layout.diagnostic_has_head:
            specs.append(self._diag_spec("suta_intretech_left_head_actuator", DIAG_LEFT_HEAD))
        if self.layout.diagnostic_has_lumbar:
            specs.append(self._diag_spec("suta_intretech_left_lumbar_actuator", DIAG_LEFT_LUMBAR))
        if self._bed_count == 2:
            specs.extend(
                (
                    self._diag_spec("suta_intretech_right_control_box", DIAG_RIGHT_CONTROL_BOX),
                    self._diag_spec("suta_intretech_right_remote", DIAG_RIGHT_REMOTE),
                    self._diag_spec("suta_intretech_right_back_actuator", DIAG_RIGHT_BACK),
                    self._diag_spec("suta_intretech_right_foot_actuator", DIAG_RIGHT_FOOT),
                )
            )
            if self.layout.diagnostic_has_head:
                specs.append(
                    self._diag_spec("suta_intretech_right_head_actuator", DIAG_RIGHT_HEAD)
                )
            if self.layout.diagnostic_has_lumbar:
                specs.append(
                    self._diag_spec("suta_intretech_right_lumbar_actuator", DIAG_RIGHT_LUMBAR)
                )
        return tuple(specs)

    @staticmethod
    def _diag_spec(key: str, state_key: StateKey[bool | None]) -> ControllerStateBinarySensorSpec:
        return ControllerStateBinarySensorSpec(
            key,
            key,
            state_key,
            None,
            entity_registry_enabled_default=False,
            card=CARD_HIDDEN,
            device_class=BinarySensorDeviceClass.PROBLEM,
            entity_category=EntityCategory.DIAGNOSTIC,
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {
            "protocol": "intretech_framed" if self._intretech else "legacy_5byte",
            "model_layout": self.layout.key,
            "pin_configured": self._pin != app.DEFAULT_PIN,
            "bed_count": self._bed_count,
            "controlled_side": self._effective_side(),
            "firmware_version": self._fw_version,
            "light_sensor_supported": self.supports_automatic_light,
            "light_sensor_enabled": self._light_sensor_on,
            "stored_alarm_count": len(self._alarms),
            "position_max_times": self._position_max_times,
        }

    # ------------------------------------------------------------------
    # Privacy & side helpers
    # ------------------------------------------------------------------

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        # Redact PIN verify/modify (0x44/0x32, 0x44/0x30) and user-typed rename (0x44/0x31).
        if len(command) >= 4 and command[0] == wire.TX_HEAD and command[3] == wire.CMD_MODIFY:
            return None
        return super()._format_command_trace_payload(command)

    def _effective_side(self) -> str:
        if self.command_side in (SIDE_LEFT, SIDE_RIGHT, SIDE_BOTH):
            side = self.command_side
        else:
            side = self._selection.side
        if self._intretech and self._bed_count != 2:
            return SIDE_LEFT
        return side

    def _intretech_bed(self, side: str | None = None) -> int:
        if side is not None:
            if side not in wire.SIDE_TO_INTRETECH_BED:
                raise self.not_supported(side)
            if self._bed_count != 2 and side in (SIDE_RIGHT, SIDE_BOTH):
                raise self.not_supported("split dual-bed side control")
            return wire.SIDE_TO_INTRETECH_BED[side]
        if self.command_side in (SIDE_RIGHT, SIDE_BOTH) and self._bed_count != 2:
            raise self.not_supported("split dual-bed side control")
        if self.command_side is None and self._selection.side == SIDE_RIGHT and self._bed_count != 2:
            raise self.not_supported("split dual-bed side control")
        chosen = self._effective_side()
        if self._bed_count != 2:
            return wire.BED_LEFT
        return wire.SIDE_TO_INTRETECH_BED.get(chosen, wire.BED_LEFT)

    def standalone_seek_sides(self) -> tuple[str, ...] | None:
        if (
            self._intretech
            and self._bed_count == 2
            and not self._is_single_address_paired()
            and self.command_side is None
            and self._selection.side == SIDE_BOTH
        ):
            return (SIDE_LEFT, SIDE_RIGHT)
        return None

    def _legacy_bed(self) -> int:
        return wire.SIDE_TO_LEGACY_BED.get(self._effective_side(), wire.LEGACY_BED_BOTH)

    def _pressed(self, frame: bytes) -> tuple[int, int] | None:
        """The bed side and key of a pressed key's frame."""
        if self._intretech:
            if len(frame) == 9 and frame[0] == wire.TX_HEAD and frame[3] == wire.CMD_APP and frame[7]:
                return frame[6], frame[4]
        elif len(frame) == 5 and frame[0] == wire.LEGACY_HEAD:
            return frame[1], int.from_bytes(frame[2:], "big")
        return None

    def _starts_position(self, frame: bytes) -> bool:
        pressed = self._pressed(frame)
        keys = _POSITION_KEYS if self._intretech else _LEGACY_POSITION_KEYS
        return pressed is not None and pressed[1] in keys

    def _supersedes_position(self, frame: bytes) -> bool:
        pressed = self._pressed(frame)
        keys = _INTRETECH_MOTOR_KEYS if self._intretech else _LEGACY_MOTOR_KEYS
        return pressed is not None and pressed[1] in keys.values()

    def _frame_side(self, frame: bytes) -> int:
        pressed = self._pressed(frame)
        return BOTH_SIDES if pressed is None else _FRAME_SIDES.get(pressed[0], BOTH_SIDES)

    def _scoped_side(self) -> int:
        side = self._effective_side()
        return SIDES.index(side) if side in SIDES else BOTH_SIDES

    @property
    def _stops_both_sides(self) -> bool:
        return self._scoped_side() == BOTH_SIDES

    def _is_single_address_paired(self) -> bool:
        return self._coordinator.entry.data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS

    def _standalone_display_side(self) -> str:
        if self._intretech and self._bed_count != 2:
            return SIDE_LEFT
        return SIDE_RIGHT if self._selection.side == SIDE_RIGHT else SIDE_LEFT

    def _standalone_light_state(self) -> bool | None:
        if self._intretech and self._bed_count != 2:
            return self._side_light_on[SIDE_LEFT]
        if self._selection.side == SIDE_LEFT:
            return self._side_light_on[SIDE_LEFT]
        if self._selection.side == SIDE_RIGHT:
            return self._side_light_on[SIDE_RIGHT]
        left, right = self._side_light_on[SIDE_LEFT], self._side_light_on[SIDE_RIGHT]
        if left is not None and right is not None:
            return left or right
        return left if left is not None else right

    def _sync_standalone_selected_side(self) -> None:
        if not self._intretech or self._is_single_address_paired():
            return
        target_side = self._standalone_display_side()
        cached = self._side_positions[target_side]
        expected_axes = tuple(spec.position_key for spec in self.position_number_specs)
        if cached and self._notify_callback is not None and not self._coordinator.disable_angle_sensing:
            for axis, angle in cached.items():
                self._notify_callback(axis, angle)
        elif expected_axes:
            self._coordinator.clear_position_feedback(expected_axes)
        updates: list[StateUpdate] = []
        if "lumbar" in self.layout.motors:
            updates.append(LUMBAR_EXTENSION(self._side_lumbar[target_side]))
        if self.layout.has_massage:
            shake = self._side_massage[target_side]
            updates.append(massage_intensity("head")(shake[0] if shake is not None else None))
            updates.append(massage_intensity("foot")(shake[1] if shake is not None else None))
        if self.layout.has_light:
            updates.append(UNDER_BED_LIGHTS_ON(self._standalone_light_state()))
        if updates:
            self.forward_controller_state_updates(*updates)

    def _select_side_local(self, option: str) -> None:
        if option not in (SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT):
            raise invalid("option_unavailable")
        self._selection.side = option
        self.forward_controller_state_updates(CONTROLLED_SIDE(option))

    async def select_controlled_side(self, option: str) -> None:
        if option not in (SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT):
            raise invalid("option_unavailable")
        if self._intretech and self._bed_count != 2 and option != SIDE_LEFT:
            raise invalid("option_unavailable")
        self._selection.side = option
        self.forward_controller_state_updates(CONTROLLED_SIDE(option))
        self._sync_standalone_selected_side()
        if self._intretech and self._link is not None and self._link.ready:
            await self._query_position(
                self._live(), self._intretech_bed(), track=False, await_reply=True
            )

    # ------------------------------------------------------------------
    # Link lifecycle & startup handshake
    # ------------------------------------------------------------------

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _live(self, link: _Link | None = None) -> _Link:
        active = self._link if link is None else link
        if active is None or not active.ready or not self._current(active):
            note_frame_skipped()
            raise BedNotConnectedError
        return active

    def _next_package_index(self, link: _Link) -> int:
        idx = link.pkg_idx
        link.pkg_idx = wire.next_package_index(idx)
        return idx

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        async with self.ble_lock:
            if self._link is not None and self._current(self._link):
                return
            client = self.client
            if client is None:
                raise BedNotConnectedError
            writer, notifier, response = _roles(client)
            link = _Link(
                client=client,
                generation=self._coordinator.connection_generation,
                writer=writer,
                notifier=notifier,
                response=response,
            )
            self._link = link

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if not self._current(link) or sender.uuid.lower() != notifier.uuid.lower():
                    return
                self._handle_notification(link, notifier.uuid, bytes(data))

            try:
                await client.start_notify(notifier, receive)
                if not self._current(link):
                    raise BedNotConnectedError
                if not self._intretech:
                    link.ready = True
            except BaseException:
                if self._link is link:
                    self._link = None
                raise

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        await session.async_start_notify()
        if not self._intretech:
            return
        link = self._link
        if link is None or not self._current(link):
            raise BedNotConnectedError

        # Match BleActivity.java: wait 500 ms before sending the saved 6-digit PIN.
        await asyncio.sleep(app.SAVED_PIN_DELAY_S)
        if not self._current(link):
            raise BedNotConnectedError

        loop = asyncio.get_running_loop()
        verify_fut: asyncio.Future[bool] = loop.create_future()

        def arm_verify() -> None:
            link.pin_verify_waiter = verify_fut

        try:
            frame = wire.pin_frame(
                wire.SUBCMD_TEST_PIN, self._pin, package_index=self._next_package_index(link)
            )
            await self._write_frame(
                link, frame, asyncio.Event(), track=False, allow_unready=True, on_submit=arm_verify
            )
            async with asyncio.timeout(app.ACK_TIMEOUT_S):
                accepted = await verify_fut
        except TimeoutError as err:
            raise BedNotConnectedError("suta_intretech_pin_timeout") from err
        finally:
            if link.pin_verify_waiter is verify_fut:
                link.pin_verify_waiter = None
        if not accepted:
            raise BedNotConnectedError("suta_intretech_pin_rejected")

        before_snapshot = self.capability_snapshot()
        await self._run_intretech_startup_queries(link)
        if not self._current(link):
            raise BedNotConnectedError
        link.ready = True
        if self.capability_snapshot() != before_snapshot:
            session.persist_capability_snapshot()

    async def _run_intretech_startup_queries(self, link: _Link) -> None:
        """Run the staggered startup queries from ``MainActivity.getBedInfo``."""
        cancel = asyncio.Event()
        await asyncio.sleep(app.INIT_BED_COUNT_DELAY_S)
        if not self._current(link):
            return
        await self._write_frame(
            link,
            wire.query_frame(
                wire.SUBCMD_GET_BED_COUNT,
                bed=wire.BED_LEFT,
                package_index=self._next_package_index(link),
            ),
            cancel,
            track=False,
            allow_unready=True,
        )

        await asyncio.sleep(app.INIT_POSITION_DELAY_S)
        if not self._current(link):
            return
        await self._query_position(
            link,
            self._intretech_bed(),
            track=False,
            await_reply=False,
            allow_unready=True,
            cancel=cancel,
        )

        await asyncio.sleep(app.INIT_BED_COUNT_RETRY_DELAY_S)
        if not self._current(link):
            return
        if self._bed_count is None:
            await self._write_frame(
                link,
                wire.query_frame(
                    wire.SUBCMD_GET_BED_COUNT,
                    bed=wire.BED_LEFT,
                    package_index=self._next_package_index(link),
                ),
                cancel,
                track=False,
                allow_unready=True,
            )

        await asyncio.sleep(app.INIT_SYNC_TIME_DELAY_S)
        if not self._current(link):
            return
        await self._send_sync_time(link, cancel, track=False, allow_unready=True)

        await asyncio.sleep(app.INIT_VERSION_DELAY_S)
        if not self._current(link):
            return
        await self._write_frame(
            link,
            wire.query_frame(
                wire.SUBCMD_GET_BED_VERSION,
                bed=wire.BED_LEFT,
                package_index=self._next_package_index(link),
            ),
            cancel,
            track=False,
            allow_unready=True,
        )

        with suppress(TimeoutError):
            async with asyncio.timeout(0.3):
                await link.version_event.wait()

        if (
            self._current(link)
            and self.layout.supports_light_sensor_gate
            and self._fw_minor is not None
            and self._fw_minor >= 22
            and not link.sensor_queried
        ):
            link.sensor_queried = True
            await self._write_frame(
                link,
                wire.query_frame(
                    wire.SUBCMD_GET_SENSOR_STATUS,
                    bed=wire.BED_LEFT,
                    package_index=self._next_package_index(link),
                ),
                cancel,
                track=False,
                allow_unready=True,
            )

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            if link is not None and self._current(link):
                self.on_disconnect()
                with suppress(Exception):
                    await link.client.stop_notify(link.notifier)
        self._notify_callback = None

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        self._session = None
        self._legacy_timer_armed = False
        if link is None:
            return
        for waiter in (
            link.pin_verify_waiter,
            link.pin_modify_waiter,
            link.rename_waiter,
            link.alarm_ack_waiter[2] if link.alarm_ack_waiter is not None else None,
            link.sensor_waiter,
            link.status_waiter,
            link.position_waiter[1] if link.position_waiter is not None else None,
        ):
            if waiter is not None and not waiter.done():
                waiter.set_exception(BedNotConnectedError())
        self._side_positions = {SIDE_LEFT: {}, SIDE_RIGHT: {}}
        self._side_lumbar = {SIDE_LEFT: None, SIDE_RIGHT: None}
        self._side_light_on = {SIDE_LEFT: None, SIDE_RIGHT: None}
        self._side_massage = {SIDE_LEFT: None, SIDE_RIGHT: None}
        self._light_sensor_on = None
        self._electronic_status = None
        self._position_max_times = None
        updates: list[StateUpdate] = [
            UNDER_BED_LIGHTS_ON(None),
            sided(UNDER_BED_LIGHTS_ON, SIDE_LEFT)(None),
            sided(UNDER_BED_LIGHTS_ON, SIDE_RIGHT)(None),
            AUTOMATIC_LIGHT(None),
            LUMBAR_EXTENSION(None),
            sided(LUMBAR_EXTENSION, SIDE_LEFT)(None),
            sided(LUMBAR_EXTENSION, SIDE_RIGHT)(None),
            MASSAGE_TIMER_MINUTES(None),
            LEGACY_TIMER_MINUTES(None),
            massage_intensity("head")(None),
            sided(massage_intensity("head"), SIDE_LEFT)(None),
            sided(massage_intensity("head"), SIDE_RIGHT)(None),
            massage_intensity("foot")(None),
            sided(massage_intensity("foot"), SIDE_LEFT)(None),
            sided(massage_intensity("foot"), SIDE_RIGHT)(None),
            DIAG_LEFT_CONTROL_BOX(None),
            DIAG_LEFT_REMOTE(None),
            DIAG_LEFT_HEAD(None),
            DIAG_LEFT_LUMBAR(None),
            DIAG_LEFT_BACK(None),
            DIAG_LEFT_FOOT(None),
            DIAG_RIGHT_CONTROL_BOX(None),
            DIAG_RIGHT_REMOTE(None),
            DIAG_RIGHT_HEAD(None),
            DIAG_RIGHT_LUMBAR(None),
            DIAG_RIGHT_BACK(None),
            DIAG_RIGHT_FOOT(None),
        ]
        self.forward_controller_state_updates(*updates)

    # ------------------------------------------------------------------
    # RX notification dispatcher
    # ------------------------------------------------------------------

    def _handle_notification(self, link: _Link, char_uuid: str, payload: bytes) -> None:
        self.forward_raw_notification(char_uuid, payload)
        if not self._intretech:
            legacy = wire.parse_legacy_notification(payload)
            if legacy is not None and self._legacy_timer_armed:
                self._legacy_timer_armed = False
                if legacy.minutes is not None:
                    self.forward_controller_state_updates(LEGACY_TIMER_MINUTES(legacy.minutes))
            return

        msg = wire.parse_intretech_notification(payload)
        if msg is None:
            return
        if isinstance(msg, wire.VerifyPinResult):
            if link.pin_verify_waiter is not None and not link.pin_verify_waiter.done():
                link.pin_verify_waiter.set_result(msg.success)
        elif isinstance(msg, wire.ModifyPinResult):
            if link.pin_modify_waiter is not None and not link.pin_modify_waiter.done():
                link.pin_modify_waiter.set_result(msg.success)
        elif isinstance(msg, wire.RenameResult):
            if link.rename_waiter is not None and not link.rename_waiter.done():
                link.rename_waiter.set_result(msg.success)
        elif isinstance(msg, wire.BedCountReport):
            if msg.count in (1, 2):
                changed = self._bed_count != msg.count
                self._bed_count = msg.count
                if msg.count == 1:
                    self._selection.side = SIDE_LEFT
                self.forward_controller_state_updates(
                    BED_COUNT(msg.count),
                    CONTROLLED_SIDE(self._selection.side),
                )
                if changed and link.ready and self._session is not None:
                    self._session.persist_capability_snapshot(reconcile=True)
        elif isinstance(msg, wire.PositionReport):
            self._apply_position_report(msg)
            if link.pending_position_queries.get(msg.bed, 0) > 0:
                link.pending_position_queries[msg.bed] -= 1
            if link.position_waiter is not None:
                expected_bed, waiter = link.position_waiter
                if msg.bed == expected_bed and not waiter.done():
                    waiter.set_result(msg)
        elif isinstance(msg, wire.TimerReport):
            if msg.minutes is not None:
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(msg.minutes))
        elif isinstance(msg, wire.VersionReport):
            changed = self._fw_minor != msg.minor
            self._fw_minor = msg.minor
            self._fw_version = msg.version_string
            self.forward_controller_state_updates(FIRMWARE_VERSION(msg.version_string))
            link.version_event.set()
            if changed and link.ready and self._session is not None:
                self._session.persist_capability_snapshot(reconcile=True)
        elif isinstance(msg, wire.LightSensorReport):
            self._light_sensor_on = msg.enabled
            self.forward_controller_state_updates(AUTOMATIC_LIGHT(msg.enabled))
            if link.sensor_waiter is not None and not link.sensor_waiter.done():
                link.sensor_waiter.set_result(msg.enabled)
        elif isinstance(msg, wire.AlarmRecord):
            key = (msg.bed, msg.clock_id)
            if msg.clock_type == wire.ALARM_TYPE_DELETE:
                self._alarms.pop(key, None)
            else:
                self._alarms[key] = msg
        elif isinstance(msg, wire.AlarmAck):
            if link.alarm_ack_waiter is not None:
                expected_bed, expected_clock_id, waiter = link.alarm_ack_waiter
                if (
                    msg.bed == expected_bed
                    and msg.clock_id in (expected_clock_id, -1)
                    and not waiter.done()
                ):
                    if link.pending_alarm_acks.get(msg.bed, 0) > 0:
                        link.pending_alarm_acks[msg.bed] -= 1
                    waiter.set_result(msg)
            elif link.pending_alarm_acks.get(msg.bed, 0) > 0:
                link.pending_alarm_acks[msg.bed] -= 1
        elif isinstance(msg, wire.ElectronicStatusReport):
            self._electronic_status = msg
            self.forward_controller_state_updates(
                DIAG_LEFT_CONTROL_BOX(not msg.left.control_box_ok),
                DIAG_LEFT_REMOTE(not msg.left.remote_ok),
                DIAG_LEFT_HEAD(not msg.left.head_actuator_ok),
                DIAG_LEFT_LUMBAR(not msg.left.lumbar_actuator_ok),
                DIAG_LEFT_BACK(not msg.left.back_actuator_ok),
                DIAG_LEFT_FOOT(not msg.left.foot_actuator_ok),
                DIAG_RIGHT_CONTROL_BOX(not msg.right.control_box_ok),
                DIAG_RIGHT_REMOTE(not msg.right.remote_ok),
                DIAG_RIGHT_HEAD(not msg.right.head_actuator_ok),
                DIAG_RIGHT_LUMBAR(not msg.right.lumbar_actuator_ok),
                DIAG_RIGHT_BACK(not msg.right.back_actuator_ok),
                DIAG_RIGHT_FOOT(not msg.right.foot_actuator_ok),
            )
            if link.status_waiter is not None and not link.status_waiter.done():
                link.status_waiter.set_result(msg)

    def _report_angles(self, msg: wire.PositionReport) -> dict[str, float]:
        angles: dict[str, float] = {
            "back": round(msg.back_angle, 1),
            "legs": round(abs(msg.foot_angle), 1),
        }
        if "head" in self.layout.motors:
            angles["head"] = round(msg.head_angle, 1)
        return angles

    def _apply_position_report(self, msg: wire.PositionReport) -> None:
        report_side = wire.INTRETECH_BED_TO_SIDE.get(msg.bed)
        if report_side not in (SIDE_LEFT, SIDE_RIGHT):
            return
        self._position_max_times = {
            "head": msg.head_max_time,
            "foot": msg.foot_max_time,
            "waist": msg.waist_max_time,
            "back": msg.back_max_time,
        }
        angles = self._report_angles(msg)
        self._side_positions[report_side] = angles

        paired = self._is_single_address_paired()
        matches_standalone = not paired and report_side == self._standalone_display_side()
        if self._notify_callback is not None and not self._coordinator.disable_angle_sensing:
            for axis, angle in angles.items():
                self._notify_callback(f"{report_side}_{axis}", angle)
            if matches_standalone:
                for axis, angle in angles.items():
                    self._notify_callback(axis, angle)

        updates: list[StateUpdate] = []
        if "lumbar" in self.layout.motors:
            lumbar = round(msg.waist_length_cm, 1)
            self._side_lumbar[report_side] = lumbar
            updates.extend(
                sided_updates(LUMBAR_EXTENSION, report_side, lumbar, unsided=matches_standalone)
            )
        if self.layout.has_massage:
            self._side_massage[report_side] = (msg.head_shake_state, msg.foot_shake_state)
            updates.extend(
                sided_updates(
                    massage_intensity("head"),
                    report_side,
                    msg.head_shake_state,
                    unsided=matches_standalone,
                )
            )
            updates.extend(
                sided_updates(
                    massage_intensity("foot"),
                    report_side,
                    msg.foot_shake_state,
                    unsided=matches_standalone,
                )
            )
        if self.layout.has_light:
            self._side_light_on[report_side] = msg.light_on
            updates.append(sided(UNDER_BED_LIGHTS_ON, report_side)(msg.light_on))
            if not paired:
                updates.append(UNDER_BED_LIGHTS_ON(self._standalone_light_state()))
        if updates:
            self.forward_controller_state_updates(*updates)

    # ------------------------------------------------------------------
    # Low-level paced & chunked TX
    # ------------------------------------------------------------------

    async def _pace(self, link: _Link, cancel: asyncio.Event, *, cancellable_wait: bool) -> bool:
        """Enforce the app's 120 ms minimum inter-frame spacing; returns True if cancelled."""
        loop = asyncio.get_running_loop()
        remaining = (app.MIN_INTER_FRAME_MS / 1000.0) - (loop.time() - link.last_write_time)
        if remaining <= 0:
            return False
        if not cancellable_wait:
            await asyncio.sleep(remaining)
            return False
        if cancel.is_set():
            return True
        try:
            async with asyncio.timeout(remaining):
                await cancel.wait()
        except TimeoutError:
            return False
        return True

    async def _write_frame(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
        cancellable_pace: bool = True,
        allow_unready: bool = False,
        on_submit: Callable[[], None] | None = None,
        key_at_write: Callable[[], bytes] | None = None,
    ) -> None:
        def check_link() -> None:
            if allow_unready:
                if not self._current(link):
                    note_frame_skipped()
                    raise BedNotConnectedError
            else:
                self._live(link)

        check_link()
        if await self._pace(link, cancel, cancellable_wait=cancellable_pace):
            note_frame_skipped()
            return
        check_link()
        chunks = wire.chunk_mtu20(frame)
        assert key_at_write is None or len(chunks) == 1
        for index, chunk in enumerate(chunks):
            await self._write_gatt_with_retry(
                link.writer.uuid,
                chunk,
                repeat_count=1,
                repeat_delay_ms=0,
                cancel_event=cancel,
                response=link.response,
                characteristic=link.writer,
                expected_client=link.client,
                before_write=check_link,
                command_factory=key_at_write,
                settle_write=True,
                write_timeout=_WRITE_TIMEOUT,
                on_submit=on_submit if index == 0 else None,
                track_command_write=track,
            )
        link.last_write_time = asyncio.get_running_loop().time()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 120,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        cancel = cancel_event or self._coordinator.cancel_command
        for index in range(repeat_count):
            if cancel.is_set():
                note_frame_skipped()
                return
            await self._write_frame(link, command, cancel, track=True)
            if index + 1 < repeat_count and repeat_delay_ms > 0:
                if await self._wait_ms(cancel, repeat_delay_ms):
                    return

    @staticmethod
    async def _wait_ms(cancel: asyncio.Event, ms: float) -> bool:
        if ms <= 0:
            return cancel.is_set()
        if cancel.is_set():
            return True
        try:
            async with asyncio.timeout(ms / 1000.0):
                await cancel.wait()
        except TimeoutError:
            return False
        return True

    # ------------------------------------------------------------------
    # Key & motor execution
    # ------------------------------------------------------------------

    def on_gesture_release(self) -> bool | None:
        return True

    async def _send_intretech_key(
        self,
        key: int,
        *,
        is_action: bool = True,
        bed: int | None = None,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        cancellable_pace: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        link = self._live()
        target_bed = self._intretech_bed() if bed is None else bed
        frame = wire.key_frame(
            key,
            bed=target_bed,
            is_action=is_action,
            package_index=self._next_package_index(link),
        )
        await self._write_frame(
            link,
            frame,
            cancel or self._coordinator.cancel_command,
            track=track,
            cancellable_pace=cancellable_pace,
            on_submit=on_submit,
        )

    async def _press_legacy_button(self, key_code: int) -> None:
        """Send one legacy button press followed by its mandatory zero release frame."""
        link = self._live()
        cancel = self._coordinator.cancel_command
        bed = self._legacy_bed()
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if not submitted:
                return
            await self._write_frame(
                link,
                wire.legacy_frame(wire.LEGACY_KEY_STOP, bed=bed),
                asyncio.Event(),
                track=False,
                cancellable_pace=False,
            )

        async with self.releasing(release):
            await self._write_frame(
                link,
                wire.legacy_frame(key_code, bed=bed),
                cancel,
                track=True,
                on_submit=mark_submitted,
            )

    async def _move_control(self, control: str, duration_ms: int | None = None) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        axis = control.rsplit("_", 1)[0]
        link = self._live()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        if self._intretech:
            key = _INTRETECH_MOTOR_KEYS[control]
            bed = self._intretech_bed()

            def mark_intretech_submitted() -> None:
                nonlocal submitted
                submitted = True
                link.active_key = key
                link.active_bed = bed
                link.last_axis_key[axis] = key

            async def release_intretech() -> None:
                if not submitted:
                    return
                await self._send_intretech_key(
                    key,
                    is_action=False,
                    bed=bed,
                    cancel=asyncio.Event(),
                    track=False,
                    cancellable_pace=False,
                )
                if link.active_key == key and link.active_bed == bed:
                    link.active_key = None
                    link.active_bed = None
                if context is not None:
                    context.cleanup_stop_sent = True
                    link.cleanup_context = context

            async with self.releasing(release_intretech):
                await self._send_intretech_key(
                    key,
                    is_action=True,
                    bed=bed,
                    cancel=cancel,
                    track=True,
                    on_submit=mark_intretech_submitted,
                )
                if submitted:
                    hold_ms = max(
                        app.MIN_INTER_FRAME_MS,
                        self.leased_hold_ms(self._default_hold_ms(duration_ms)),
                    )
                    await self._wait_ms(cancel, hold_ms)
            return

        legacy_key = _LEGACY_MOTOR_KEYS[control]
        legacy_bed = self._legacy_bed()

        async def release_legacy() -> None:
            if not submitted:
                return
            await self._write_frame(
                link,
                wire.legacy_frame(wire.LEGACY_KEY_STOP, bed=legacy_bed),
                asyncio.Event(),
                track=False,
                cancellable_pace=False,
            )
            if context is not None:
                context.cleanup_stop_sent = True
                link.cleanup_context = context

        async with self.releasing(release_legacy):
            await self._write_frame(
                link,
                wire.legacy_frame(legacy_key, bed=legacy_bed),
                cancel,
                track=True,
                on_submit=mark_submitted,
            )
            if submitted:
                hold_ms = max(
                    app.MIN_INTER_FRAME_MS,
                    self.leased_hold_ms(self._default_hold_ms(duration_ms)),
                )
                await self._wait_ms(cancel, hold_ms)

    def _default_hold_ms(self, duration_ms: int | None) -> int:
        if duration_ms is not None:
            return duration_ms
        count, delay_ms = self.motor_pulse_settings()
        return max(app.MIN_INTER_FRAME_MS, count * delay_ms if count > 0 and delay_ms > 0 else _DEFAULT_HOLD_MS)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        await self._move_control(control, duration_ms)

    async def _stop_axis(self, axis: str) -> None:
        if axis not in self.layout.motors:
            raise self.not_supported(axis)
        if self._position_may_run:
            await self.stop_all()
            return
        link = self._live()
        context = current_command_context()
        if context is not None and any(
            owner.cleanup_stop_sent for owner in context.preempted_contexts
        ):
            note_frame_skipped()
            return
        if not self._intretech:
            await self._write_frame(
                link,
                wire.legacy_frame(wire.LEGACY_KEY_STOP, bed=self._legacy_bed()),
                asyncio.Event(),
                track=True,
                cancellable_pace=False,
            )
            return
        key = link.last_axis_key.get(axis, _AXIS_DEFAULT_INTRETECH_KEY[axis])
        bed = link.active_bed if link.active_key == key and link.active_bed is not None else self._intretech_bed()
        await self._send_intretech_key(
            key,
            is_action=False,
            bed=bed,
            cancel=asyncio.Event(),
            track=True,
            cancellable_pace=False,
        )
        if link.active_key == key and link.active_bed == bed:
            link.active_key = None
            link.active_bed = None

    async def _stop_position(self, link: _Link) -> None:
        """Tap Back up. The app lets go of a position key at once and the bed goes on."""
        bed: int | None = None

        def sent() -> None:
            link.last_write_time = asyncio.get_running_loop().time()

        async def back_up(press: bool) -> None:
            index = self._next_package_index(link) if self._intretech else 0

            def key() -> bytes:
                nonlocal bed
                # One side may finish while Both waits. Release the actual destination.
                if press or bed is None:
                    side = None
                    if self._stops_both_sides and len(running := self._running_sides) == 1:
                        side = SIDES[min(running)]
                    with self.side_scope(side):
                        bed = self._intretech_bed() if self._intretech else self._legacy_bed()
                if self._intretech:
                    return wire.key_frame(wire.KEY_BACK_UP, bed=bed, is_action=press, package_index=index)
                return wire.legacy_frame(wire.LEGACY_KEY_BACK_UP if press else wire.LEGACY_KEY_STOP, bed=bed)

            await self._write_frame(
                link, key(), asyncio.Event(), cancellable_pace=False,
                on_submit=sent if press else None,
                key_at_write=key if press and self._stops_both_sides else None,
            )

        # A legacy side selection can change locally while this Stop waits for BLE.
        with self.side_scope(None if self._intretech else self._effective_side()):
            await self._press_then_stop(
                lambda: back_up(True), lambda: back_up(False), interval_s=app.MIN_INTER_FRAME_MS / 1000,
            )

    async def stop_all(self) -> None:
        link = self._live()
        if self._position_may_run:
            await self._stop_position(link)
            return
        context = current_command_context()
        if context is not None and any(
            owner.cleanup_stop_sent for owner in context.preempted_contexts
        ):
            note_frame_skipped()
            return
        if not self._intretech:
            await self._write_frame(
                link,
                wire.legacy_frame(wire.LEGACY_KEY_STOP, bed=self._legacy_bed()),
                asyncio.Event(),
                track=True,
                cancellable_pace=False,
            )
            return
        if link.active_key is None:
            note_frame_skipped()
            return
        key = link.active_key
        bed = link.active_bed if link.active_bed is not None else self._intretech_bed()
        await self._send_intretech_key(
            key,
            is_action=False,
            bed=bed,
            cancel=asyncio.Event(),
            track=True,
            cancellable_pace=False,
        )
        if link.active_key == key and link.active_bed == bed:
            link.active_key = None
            link.active_bed = None

    # Standard BedController abstract motor methods
    async def move_head_up(self) -> None:
        await self._move_control("head_up")

    async def move_head_down(self) -> None:
        await self._move_control("head_down")

    async def move_head_stop(self) -> None:
        await self._stop_axis("head")

    async def move_back_up(self) -> None:
        await self._move_control("back_up")

    async def move_back_down(self) -> None:
        await self._move_control("back_down")

    async def move_back_stop(self) -> None:
        await self._stop_axis("back")

    async def move_lumbar_up(self) -> None:
        await self._move_control("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._move_control("lumbar_down")

    async def move_lumbar_stop(self) -> None:
        await self._stop_axis("lumbar")

    async def move_legs_up(self) -> None:
        await self._move_control("legs_up")

    async def move_legs_down(self) -> None:
        await self._move_control("legs_down")

    async def move_legs_stop(self) -> None:
        await self._stop_axis("legs")

    async def move_feet_up(self) -> None:
        await self._move_control("legs_up")

    async def move_feet_down(self) -> None:
        await self._move_control("legs_down")

    async def move_feet_stop(self) -> None:
        await self._stop_axis("legs")

    # ------------------------------------------------------------------
    # Presets, memory & confirmed saves
    # ------------------------------------------------------------------

    async def preset_flat(self) -> None:
        if self._intretech:
            await self._send_intretech_key(wire.KEY_FLAT)
            await self.follow_autonomous_move()
        else:
            await self._press_legacy_button(wire.LEGACY_KEY_FLAT)

    async def preset_zero_g(self) -> None:
        if self._intretech:
            await self._send_intretech_key(wire.KEY_ZEROG)
            await self.follow_autonomous_move()
        else:
            await self._press_legacy_button(wire.LEGACY_KEY_ZEROG)

    async def program_zero_g(self) -> None:
        raise invalid("button_confirmation_required")

    async def program_zero_g_confirmed(self) -> None:
        if self._intretech:
            await self._send_intretech_key(wire.KEY_SAVE_ZEROG)
        else:
            await self._press_legacy_button(wire.LEGACY_KEY_SAVE_ZEROG)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.layout.memory_slots:
            raise self.not_supported(f"memory preset {memory_num}")
        if self._intretech:
            if self.layout.uses_500i_memory:
                key = wire.KEY_MEMORY
            else:
                key = wire.KEY_M1 if memory_num == 1 else wire.KEY_M2
            await self._send_intretech_key(key)
            await self.follow_autonomous_move()
        else:
            legacy_key = wire.LEGACY_KEY_M1 if memory_num == 1 else wire.LEGACY_KEY_M2
            await self._press_legacy_button(legacy_key)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.layout.memory_slots:
            raise self.not_supported(f"memory preset {memory_num}")
        if self._intretech:
            if self.layout.uses_500i_memory:
                key = wire.KEY_SAVE_MEMORY
            else:
                key = wire.KEY_SAVE_M1 if memory_num == 1 else wire.KEY_SAVE_M2
            await self._send_intretech_key(key)
        else:
            legacy_key = wire.LEGACY_KEY_SAVE_M1 if memory_num == 1 else wire.LEGACY_KEY_SAVE_M2
            await self._press_legacy_button(legacy_key)

    # ------------------------------------------------------------------
    # Massage & lighting
    # ------------------------------------------------------------------

    async def massage_head_toggle(self) -> None:
        if not self.layout.has_massage:
            raise self.not_supported("head massage")
        if self._intretech:
            key = wire.KEY_HEAD_SHAKE_SWITCH if self.layout.uses_500i_massage else wire.KEY_HEAD_SHAKE
            await self._send_intretech_key(key)
        else:
            await self._press_legacy_button(wire.LEGACY_KEY_HEAD_SHAKE)

    async def massage_foot_toggle(self) -> None:
        if not self.layout.has_massage:
            raise self.not_supported("foot massage")
        if self._intretech:
            key = wire.KEY_FOOT_SHAKE_SWITCH if self.layout.uses_500i_massage else wire.KEY_FOOT_SHAKE
            await self._send_intretech_key(key)
        else:
            await self._press_legacy_button(wire.LEGACY_KEY_FOOT_SHAKE)

    async def massage_mode_step(self) -> None:
        if not self.layout.has_massage or self.layout.uses_500i_massage:
            raise self.not_supported("massage mode")
        if self._intretech:
            await self._send_intretech_key(wire.KEY_MASSAGE)
        else:
            await self._press_legacy_button(wire.LEGACY_KEY_MASSAGE_TWO)

    async def set_500i_massage_intensity(self, level: str) -> None:
        if not self.layout.uses_500i_massage:
            raise self.not_supported("massage intensity preset")
        if self._intretech:
            keys = {
                "low": wire.KEY_INTENSITY_LOW,
                "medium": wire.KEY_INTENSITY_MEDIUM,
                "high": wire.KEY_INTENSITY_HIGH,
            }
            if level not in keys:
                raise self.not_supported(f"massage intensity {level}")
            await self._send_intretech_key(keys[level])
        else:
            legacy_keys = {
                "low": wire.LEGACY_KEY_MASSAGE_ONE,
                "medium": wire.LEGACY_KEY_MASSAGE_TWO,
                "high": wire.LEGACY_KEY_MASSAGE_THREE,
            }
            if level not in legacy_keys:
                raise self.not_supported(f"massage intensity {level}")
            await self._press_legacy_button(legacy_keys[level])

    async def massage_timer_step(self) -> None:
        if not self.layout.has_massage:
            raise self.not_supported("massage timer")
        if self._intretech:
            await self._send_intretech_key(wire.KEY_TIMER)
        else:
            self._legacy_timer_armed = True
            await self._press_legacy_button(wire.LEGACY_KEY_TIMER)

    async def _ensure_side_light_state(self, side: str) -> bool:
        if self._side_light_on[side] is not None:
            return True
        wire_bed = wire.SIDE_TO_INTRETECH_BED[side]
        with command_frames_not_counted():
            await self._query_position(self._live(), wire_bed, track=False, await_reply=True)
        return self._side_light_on[side] is not None and not self._coordinator.cancel_command.is_set()

    async def _toggle_light_to(self, on: bool) -> None:
        if not (self.supports_light_state_feedback and self.supports_light_toggle_control):
            raise NotImplementedError("Light control not supported on this bed")
        target_bed = self._intretech_bed()
        sides: tuple[str, ...] = (
            (SIDE_LEFT, SIDE_RIGHT)
            if target_bed == wire.BED_BOTH
            else (wire.INTRETECH_BED_TO_SIDE[target_bed],)
        )
        for side in sides:
            if not await self._ensure_side_light_state(side):
                if self._coordinator.cancel_command.is_set():
                    return
                raise invalid("light_state_unknown")

        to_toggle = tuple(side for side in sides if self._side_light_on[side] is not on)
        if not to_toggle:
            return

        send_bed = (
            wire.BED_BOTH
            if len(to_toggle) == 2
            else wire.SIDE_TO_INTRETECH_BED[to_toggle[0]]
        )
        paired = self._is_single_address_paired()
        updates: list[StateUpdate] = [
            sided(UNDER_BED_LIGHTS_ON, side)(on) for side in to_toggle
        ]
        if not paired:
            updates.append(UNDER_BED_LIGHTS_ON(on))

        def record(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                for side in to_toggle:
                    self._side_light_on[side] = on

        with self.sent_state(*updates), delivered(record):
            await self._send_intretech_key(wire.KEY_LIGHT, bed=send_bed)

    async def lights_toggle(self) -> None:
        if not self.layout.has_light:
            raise self.not_supported("under-bed light")
        if self._intretech:
            await self._send_intretech_key(wire.KEY_LIGHT)
        else:
            await self._press_legacy_button(wire.LEGACY_KEY_LIGHT)

    async def set_automatic_light(self, enabled: bool) -> None:
        if not self.supports_automatic_light:
            raise self.not_supported("automatic light")
        link = self._live()
        cancel = self._coordinator.cancel_command
        frame = wire.set_sensor_frame(enabled, package_index=self._next_package_index(link))

        def update(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and self._current(link):
                self._light_sensor_on = enabled
                self.forward_controller_state_updates(AUTOMATIC_LIGHT(enabled))

        with delivered(update):
            await self._write_frame(link, frame, cancel, track=True)

    # ------------------------------------------------------------------
    # Queries, diagnostics & position reads
    # ------------------------------------------------------------------

    async def _query_position(
        self,
        link: _Link,
        bed: int,
        *,
        track: bool = False,
        await_reply: bool = False,
        allow_unready: bool = False,
        cancel: asyncio.Event | None = None,
    ) -> wire.PositionReport | None:
        expected_bed = wire.BED_LEFT if bed == wire.BED_BOTH else bed
        frame = wire.query_frame(
            wire.SUBCMD_GET_BED_POSITION,
            bed=expected_bed,
            package_index=self._next_package_index(link),
        )
        cancel_event = self._coordinator.cancel_command if cancel is None else cancel

        def note_position_query_submitted() -> None:
            in_flight = link.pending_position_queries.get(expected_bed, 0)
            if in_flight > 0:
                # Overlapping queries for one side cannot be matched back to
                # their 0x54 replies because notifications omit packageIndex.
                link.tainted_seek_beds.add(expected_bed)
            link.pending_position_queries[expected_bed] = in_flight + 1

        if not await_reply:
            await self._write_frame(
                link,
                frame,
                cancel_event,
                track=track,
                allow_unready=allow_unready,
                on_submit=note_position_query_submitted,
            )
            return None

        loop = asyncio.get_running_loop()
        pos_fut: asyncio.Future[wire.PositionReport] = loop.create_future()
        submitted = False
        replied = False

        def arm_position() -> None:
            nonlocal submitted
            submitted = True
            note_position_query_submitted()
            link.position_waiter = (expected_bed, pos_fut)

        try:
            await self._write_frame(
                link,
                frame,
                cancel_event,
                track=track,
                allow_unready=allow_unready,
                on_submit=arm_position,
            )
            if not submitted or cancel_event.is_set():
                return None

            async def _wait() -> wire.PositionReport:
                return await pos_fut

            async with asyncio.timeout(app.ACK_TIMEOUT_S):
                report = await cancellable(_wait(), cancel_event)
            replied = True
            return report
        except TimeoutError:
            return None
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            return None
        finally:
            if submitted and not replied:
                link.tainted_seek_beds.add(expected_bed)
            if link.position_waiter is not None and link.position_waiter[1] is pos_fut:
                link.position_waiter = None

    async def async_read_confirmed_position(self, position_key: str) -> float | None:
        if not self._intretech or self._link is None or not self._link.ready:
            return None
        axis = position_key
        target_bed: int | None = None
        for prefix, wire_bed in (
            (f"{SIDE_LEFT}_", wire.BED_LEFT),
            (f"{SIDE_RIGHT}_", wire.BED_RIGHT),
        ):
            if position_key.startswith(prefix):
                axis = position_key.removeprefix(prefix)
                target_bed = wire_bed
                break
        if target_bed == wire.BED_RIGHT and self._bed_count != 2:
            return None
        if target_bed is None:
            if self._bed_count != 2 and self.command_side in (SIDE_RIGHT, SIDE_BOTH):
                return None
            target_bed = self._intretech_bed()
        expected_bed = wire.BED_LEFT if target_bed == wire.BED_BOTH else target_bed
        link = self._live()
        if (
            expected_bed in link.tainted_seek_beds
            or link.pending_position_queries.get(expected_bed, 0) > 0
        ):
            # A prior submitted query for this side never received a matched
            # reply on this BLE connection; require a fresh connection before
            # trusting another same-side sample for seeking.
            link.tainted_seek_beds.add(expected_bed)
            return None
        report = await self._query_position(
            link, expected_bed, track=False, await_reply=True
        )
        if report is None:
            return None
        return self._report_angles(report).get(axis)

    async def read_positions(self, motor_count: int = 2) -> None:
        del motor_count
        if not self._intretech or self._link is None or not self._link.ready:
            return
        if self._bed_count != 2 and self.command_side in (SIDE_RIGHT, SIDE_BOTH):
            return
        await self._query_position(
            self._live(), self._intretech_bed(), track=False, await_reply=True
        )

    async def async_refresh_diagnostics(self) -> None:
        if not self._intretech or self._link is None or not self._link.ready:
            return
        if self._bed_count != 2 and self.command_side in (SIDE_RIGHT, SIDE_BOTH):
            return
        await self._query_position(
            self._live(), self._intretech_bed(), track=False, await_reply=True
        )

    async def refresh_electronic_diagnostics(self) -> wire.ElectronicStatusReport | None:
        if not self._intretech:
            raise self.not_supported("electronic diagnostics")
        link = self._live()
        loop = asyncio.get_running_loop()
        status_fut: asyncio.Future[wire.ElectronicStatusReport] = loop.create_future()
        submitted = False

        def arm_status() -> None:
            nonlocal submitted
            submitted = True
            link.status_waiter = status_fut

        try:
            frame = wire.query_frame(
                wire.SUBCMD_GET_BED_STATUS,
                bed=wire.BED_LEFT,
                package_index=self._next_package_index(link),
            )
            await self._write_frame(
                link, frame, self._coordinator.cancel_command, track=True, on_submit=arm_status
            )
            if not submitted:
                return None
            async with asyncio.timeout(app.ACK_TIMEOUT_S):
                return await status_fut
        except TimeoutError:
            return None
        finally:
            if link.status_waiter is status_fut:
                link.status_waiter = None

    # ------------------------------------------------------------------
    # Clock sync, alarms, rename & PIN change
    # ------------------------------------------------------------------

    async def _send_sync_time(
        self,
        link: _Link,
        cancel: asyncio.Event,
        *,
        track: bool,
        allow_unready: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        now = dt_util.now()
        frame = wire.sync_time_frame(
            year=now.year,
            month=now.month,
            day=now.day,
            weekday_mon1_sun7=now.isoweekday(),
            hour=now.hour,
            minute=now.minute,
            second=now.second,
            package_index=self._next_package_index(link),
        )
        await self._write_frame(
            link,
            frame,
            cancel,
            track=track,
            allow_unready=allow_unready,
            on_submit=on_submit,
        )

    async def sync_clock(self) -> None:
        if not self._intretech:
            raise self.not_supported("clock synchronization")
        await self._send_sync_time(self._live(), self._coordinator.cancel_command, track=True)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        capability = self.alarm_capability
        if capability is None or alarm.wake_action not in capability.wake_actions:
            raise self.not_supported("wake alarm")
        pos_map = (
            app.ALARM_500I_ACTION_TO_POS_ID
            if self.layout.uses_500i_memory
            else app.ALARM_ACTION_TO_POS_ID
        )
        position_id = pos_map[alarm.wake_action]
        clock_id = alarm.slot - 1
        bed = self._intretech_bed()
        week_mask = wire.encode_weekdays_mask(alarm.weekdays)
        shake_mask = wire.encode_alarm_shake_mask(
            alarm.head_massage_level if self.layout.has_massage else 0,
            alarm.foot_massage_level if self.layout.has_massage else 0,
        )
        if not alarm.enabled:
            clock_type = wire.ALARM_TYPE_COMPLETED
        elif alarm.weekdays:
            clock_type = wire.ALARM_TYPE_REPEAT
        else:
            clock_type = wire.ALARM_TYPE_ONCE

        link = self._live()
        ack = await self._write_alarm_and_wait(
            link,
            bed=bed,
            clock_id=clock_id,
            minute=alarm.minute,
            hour=alarm.hour,
            week_mask=week_mask,
            position_id=position_id,
            shake_mask=shake_mask,
            clock_type=clock_type,
        )
        if not ack.success:
            raise invalid("suta_intretech_alarm_rejected")
        self._alarms[(bed, clock_id)] = wire.AlarmRecord(
            bed=bed,
            clock_id=clock_id,
            minute=alarm.minute,
            hour=alarm.hour,
            week_mask=week_mask,
            position_id=position_id,
            shake_mask=shake_mask,
            clock_type=clock_type,
        )

    async def delete_alarm(self, slot: int, *, side: str | None = None) -> None:
        if not self._intretech:
            raise self.not_supported("wake alarm")
        if slot not in (1, 2, 3):
            raise invalid("suta_intretech_alarm_slot_invalid")
        clock_id = slot - 1
        bed = self._intretech_bed(side)
        existing = self._alarms.get((bed, clock_id))
        link = self._live()
        ack = await self._write_alarm_and_wait(
            link,
            bed=bed,
            clock_id=clock_id,
            minute=existing.minute if existing else 0,
            hour=existing.hour if existing else 0,
            week_mask=existing.week_mask if existing else 0,
            position_id=existing.position_id if existing else wire.ALARM_POS_ZEROG,
            shake_mask=existing.shake_mask if existing else wire.encode_alarm_shake_mask(0, 0),
            clock_type=wire.ALARM_TYPE_DELETE,
        )
        if not ack.success:
            raise invalid("suta_intretech_alarm_rejected")
        self._alarms.pop((bed, clock_id), None)

    async def list_alarms(self, *, refresh: bool = True) -> list[JsonObjectType]:
        if not self._intretech:
            raise self.not_supported("wake alarm")
        if refresh:
            link = self._live()
            cancel = self._coordinator.cancel_command
            submitted = False

            def clear_on_submit() -> None:
                nonlocal submitted
                submitted = True
                self._alarms.clear()

            await self._send_sync_time(
                link, cancel, track=False, on_submit=clear_on_submit
            )
            if not submitted or cancel.is_set():
                raise invalid("action_stopped")
            try:
                await cancellable(asyncio.sleep(_ALARM_LIST_SETTLE_S), cancel)
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise
                raise invalid("action_stopped") from None
            if not self._current(link):
                raise BedNotConnectedError
        rows: list[JsonObjectType] = []
        for (_bed, _clock_id), record in sorted(self._alarms.items()):
            back_lvl, foot_lvl = wire.decode_alarm_shake_mask(record.shake_mask)
            rows.append(
                {
                    "side": wire.INTRETECH_BED_TO_SIDE.get(record.bed, "unknown"),
                    "slot": record.clock_id + 1,
                    "enabled": record.enabled,
                    "hour": record.hour,
                    "minute": record.minute,
                    "weekdays": list(wire.decode_weekdays_mask(record.week_mask)),
                    "wake_action": _POS_ID_TO_WAKE_ACTION.get(record.position_id, "unknown"),
                    "head_massage_level": back_lvl,
                    "foot_massage_level": foot_lvl,
                    "repeat": record.clock_type == wire.ALARM_TYPE_REPEAT,
                }
            )
        return rows

    async def _write_alarm_and_wait(
        self,
        link: _Link,
        *,
        bed: int,
        clock_id: int,
        minute: int,
        hour: int,
        week_mask: int,
        position_id: int,
        shake_mask: int,
        clock_type: int,
    ) -> wire.AlarmAck:
        if bed in link.tainted_alarm_beds or link.pending_alarm_acks.get(bed, 0) > 0:
            link.tainted_alarm_beds.add(bed)
            raise BedNotConnectedError("suta_intretech_alarm_ambiguous")

        loop = asyncio.get_running_loop()
        ack_fut: asyncio.Future[wire.AlarmAck] = loop.create_future()
        submitted = False
        replied = False

        def arm_alarm_ack() -> None:
            nonlocal submitted
            submitted = True
            in_flight = link.pending_alarm_acks.get(bed, 0)
            if in_flight > 0:
                link.tainted_alarm_beds.add(bed)
            link.pending_alarm_acks[bed] = in_flight + 1
            link.alarm_ack_waiter = (bed, clock_id, ack_fut)

        try:
            frame = wire.alarm_frame(
                bed=bed,
                clock_id=clock_id,
                minute=minute,
                hour=hour,
                week_mask=week_mask,
                position_id=position_id,
                shake_mask=shake_mask,
                clock_type=clock_type,
                package_index=self._next_package_index(link),
            )
            await self._write_frame(
                link, frame, self._coordinator.cancel_command, track=True, on_submit=arm_alarm_ack
            )
            if not submitted:
                raise invalid("action_stopped")

            async def _wait() -> wire.AlarmAck:
                return await ack_fut

            async with asyncio.timeout(app.ACK_TIMEOUT_S):
                ack = await cancellable(_wait(), self._coordinator.cancel_command)
            replied = True
            return ack
        except TimeoutError as err:
            raise BedNotConnectedError("suta_intretech_alarm_timeout") from err
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                raise
            raise invalid("action_stopped") from None
        finally:
            if submitted and not replied:
                link.tainted_alarm_beds.add(bed)
            if link.alarm_ack_waiter is not None and link.alarm_ack_waiter[2] is ack_fut:
                link.alarm_ack_waiter = None

    def validate_device_rename(self, name: str) -> None:
        if not name or len(name) > 6 or not name.isascii() or not name.isalnum():
            raise invalid("suta_intretech_name_invalid")

    async def rename_device(self, name: str) -> None:
        if not self._intretech:
            raise self.not_supported("Bluetooth name")
        self.validate_device_rename(name)
        link = self._live()
        loop = asyncio.get_running_loop()
        rename_fut: asyncio.Future[bool] = loop.create_future()
        submitted = False

        def arm_rename() -> None:
            nonlocal submitted
            submitted = True
            link.rename_waiter = rename_fut

        try:
            frame = wire.rename_frame(name, package_index=self._next_package_index(link))
            await self._write_frame(
                link, frame, self._coordinator.cancel_command, track=True, on_submit=arm_rename
            )
            if not submitted:
                raise invalid("action_stopped")
            async with asyncio.timeout(app.ACK_TIMEOUT_S):
                accepted = await rename_fut
        except TimeoutError as err:
            raise BedNotConnectedError("suta_intretech_rename_timeout") from err
        finally:
            if link.rename_waiter is rename_fut:
                link.rename_waiter = None
        if not accepted:
            raise invalid("suta_intretech_rename_rejected")

    async def change_pin(
        self,
        new_pin: str,
        *,
        on_accepted: Callable[[], None] | None = None,
    ) -> None:
        if not self._intretech:
            raise self.not_supported("PIN change")
        if len(new_pin) != 6 or not new_pin.isascii() or not new_pin.isdecimal():
            raise invalid("suta_intretech_pin_invalid")
        link = self._live()
        loop = asyncio.get_running_loop()
        modify_fut: asyncio.Future[bool] = loop.create_future()
        submitted = False

        def arm_modify() -> None:
            nonlocal submitted
            submitted = True
            link.pin_modify_waiter = modify_fut

        try:
            frame = wire.pin_frame(
                wire.SUBCMD_MODIFY_PIN, new_pin, package_index=self._next_package_index(link)
            )
            await self._write_frame(
                link, frame, self._coordinator.cancel_command, track=True, on_submit=arm_modify
            )
            if not submitted:
                raise invalid("action_stopped")
            async with asyncio.timeout(app.ACK_TIMEOUT_S):
                accepted = await modify_fut
        except TimeoutError as err:
            raise BedNotConnectedError("suta_intretech_pin_change_timeout") from err
        finally:
            if link.pin_modify_waiter is modify_fut:
                link.pin_modify_waiter = None
        if not accepted:
            raise invalid("suta_intretech_pin_change_rejected")

        # Update local PIN and persist immediately once the receiver confirms
        # 0x44/0x30 so a disconnect during 0x66/0x44 cannot leave the saved PIN stale.
        self._pin = new_pin
        if on_accepted is not None:
            on_accepted()

        # Match BleActivity.java: send 0x66/0x44 reset BLE ACK so the firmware applies the new PIN.
        ack_frame = wire.reset_ble_ack_frame(package_index=self._next_package_index(link))
        await self._write_frame(link, ack_frame, asyncio.Event(), track=False, cancellable_pace=False)


async def _move_motor(controller: BedController, *, control: str) -> None:
    await require_controller(controller, SutaIntretechController)._move_control(control)


async def _stop_motor(controller: BedController, *, axis: str) -> None:
    await require_controller(controller, SutaIntretechController)._stop_axis(axis)


async def _timed_move_motor(
    controller: BedController, raising: bool, duration_ms: int, *, up: str, down: str
) -> None:
    await require_controller(controller, SutaIntretechController).hold_control(
        up if raising else down, duration_ms
    )
