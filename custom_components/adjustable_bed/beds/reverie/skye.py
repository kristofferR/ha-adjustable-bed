"""Skye Nightstand. The 108 and 110 iPhone controllers share the timed comfort paths."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Collection
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import reverie as codec
from ...command_scheduler import (
    CommandOutcome,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
)
from ...const import REVERIE_CHAR_UUID, REVERIE_NIGHTSTAND_SERVICE_UUID, REVERIE_SERVICE_UUID
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import skye_nightstand as app
from ...profiles.reverie_iphone import Receiver, Setting
from ...state_keys import LIGHT_LEVEL, MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, massage_intensity
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import massage_button
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from ..lifecycle import ControllerSession
from .comfort import ReverieComfortRequest, RoutineSteps
from .controller import ReverieCommands
from .nightstand import ReverieNightstandCommands
from .profiles import ReverieModelProfile
from .purple import (
    PurplePowerbase108Controller,
    PurplePowerbase110Controller,
    PurplePowerbaseControls,
    TimedSteps,
)
from .wave import WAVE_PATTERN

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

MOVING: Final = StateKey[bool | None]("skye_moving")
LAYOUT: Final = StateKey[str | None]("skye_layout")
STEPS: Final = {
    f"massage_{zone}_{direction}": (zone, sign)
    for zone in app.ZONES
    for direction, sign in (("up", 1), ("down", -1))
}


class SkyeControls(PurplePowerbaseControls):
    """Skye has no base catalog, memory buttons, tilt scaling or model presets."""

    identify_seconds = app.IDENTIFY_SECONDS
    _massage_head_level: int
    _massage_foot_level: int
    _massage_wave_level: int

    def _set_app(self, base: str | None, receiver_name: str | None, *, third_motor: bool) -> None:
        self.panel = app.PANELS.get(base or "", app.PANELS[app.DEFAULT])
        self.receiver = (
            app.DIRECT
            if self.module == "110"
            else (app.OLD if receiver_name == "Reverie" else app.NEW)
        )
        self.receiver_name = receiver_name
        self.model_id = "Skye Nightstand"
        self.model = ReverieModelProfile(
            self.model_id,
            0,
            nightlight=True,
            tandem=False,
            presets=True,
            memory_positions=False,
            positions=True,
            massage=True,
            comfort_settings=True,
            routines=True,
            alarms=not self.receiver.old,
            dashboard_edit=False,
            lumbar=third_motor,
            pillow=False,
            body_tilt=False,
        )
        self.tilt_base = False
        self._timed = TimedSteps(self)
        self._massage_timer = TimedSteps(self)
        self._motion_timer: asyncio.TimerHandle | None = None
        self._link = self.client

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.panel.execution

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return self.capability_snapshot()

    def capability_snapshot(self) -> dict[str, Any]:
        return {"module": self.module, "old": self.receiver.old}

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "skye_moving",
                "skye_moving",
                MOVING,
                None,
                device_class=BinarySensorDeviceClass.MOVING,
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )

    def _motion(self, moving: bool, timeout: float | None = None) -> None:
        if self._motion_timer is not None:
            self._motion_timer.cancel()
            self._motion_timer = None
        self.forward_controller_state_update(MOVING, moving)
        if moving and timeout is not None:
            self._motion_timer = asyncio.get_running_loop().call_later(timeout, self._motion, False)

    def on_disconnect(self) -> None:
        self._massage_timer.cancel()
        self._timed.cancel()
        if self._motion_timer is not None:
            self._motion_timer.cancel()
        super().on_disconnect()

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            massage_button(
                "skye_full_body",
                "Full body massage",
                lambda c: require_controller(c, SkyeControls)._full_body(),
            ),
            ControllerButtonSpec(
                "skye_identify",
                "Identify bed",
                lambda c: require_controller(c, SkyeControls)._identify(),
                "mdi:bed-outline",
                "skye_identify",
                combine_sides=False,
                diagnostic=True,
            ),
        )

    @property
    def supports_massage_timer(self) -> bool:
        return self.model.massage

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.MASSAGE_TIMERS)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer or minutes not in app.MASSAGE_TIMERS:
            raise invalid("option_unavailable")
        self._coordinator.require_persistent_command_connection("long_action_needs_connection")
        self._massage_timer.start([(minutes * 60, self._timer_stop)])
        self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, minutes)

    async def _timer_stop(self) -> None:
        await self.massage_off()

    def _clear_timer(self) -> None:
        self._massage_timer.cancel()
        self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, None)

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return "head" in self.massage_intensity_zones

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return "foot" in self.massage_intensity_zones

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*super().held_control_options, *self._step_controls())

    def _step_controls(self) -> tuple[str, ...]:
        return tuple(k for k, (zone, _) in STEPS.items() if zone in self.massage_intensity_zones)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return ControllerHoldSpec(key) if key in self._step_controls() else None

    async def massage_head_up(self) -> None:
        await self._step("head", 1, self._massage_head_level)

    async def massage_head_down(self) -> None:
        await self._step("head", -1, self._massage_head_level)

    async def massage_foot_up(self) -> None:
        await self._step("foot", 1, self._massage_foot_level)

    async def massage_foot_down(self) -> None:
        await self._step("foot", -1, self._massage_foot_level)

    async def _step(
        self, zone: str, sign: int, slider: int, cancel: asyncio.Event | None = None
    ) -> None:
        level = max(0, min(10, slider + sign))
        command = ReverieCommands.massage_head if zone == "head" else ReverieCommands.massage_foot
        with self.sent_state(massage_intensity(zone)(level)):
            await self.write_command(codec.frame(command(level)), cancel_event=cancel)
        if zone == "head":
            self._massage_head_level = level
        else:
            self._massage_foot_level = level

    def on_gesture_release(self) -> bool:
        """Distinguish an inside release from STOP, expiry and pointer cancellation."""
        return True

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in STEPS:
            await super().hold_control(control, duration_ms)
            return
        self.validate_hold_control(control, duration_ms)
        zone, sign = STEPS[control]
        group = app.PAIR_COMMAND.get()
        if isinstance(self, Skye110) and group and group.both:
            raw, _ = self._paired_steps(group, zone)
            slider = min(10, raw // self.massage_step)
        else:
            slider = self._massage_head_level if zone == "head" else self._massage_foot_level
        loop = asyncio.get_running_loop()
        end = loop.time() + duration_ms / 1000
        tick = loop.time() + self.panel.repeat_seconds
        cancel = self._coordinator.cancel_command
        while loop.time() < end:
            try:
                await asyncio.wait_for(cancel.wait(), min(tick, end) - loop.time())
            except TimeoutError:
                if tick >= end:
                    break
                if 0 <= slider + sign <= 10:
                    if self.module == "108":
                        slider += sign
                    await self._step(zone, sign, slider)
                tick += self.panel.repeat_seconds
                continue
            break
        # An inside release is another step. STOP or expiry must never increase massage.
        if cancel.is_set():
            context = current_command_context()
            if context is None or context.cancel_reason is not CommandOutcome.RELEASED:
                note_frame_skipped()
                return
            cancel = context.cancel_event_after(context.cancel_generation)
        with command_frames_counted():
            await self._step(zone, sign, slider, cancel)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.model.alarms:
            return None
        limits = [("head_position", 0, 100), ("foot_position", 0, 100)]
        if self.model.third_motor:
            limits.append(("lumbar_position", 0, 100))
        return AlarmCapability(
            position_limits=tuple(limits),
            massage_levels=10,
            slots=app.SLOTS if self.module == "110" else 1,
            allows_slot_overwrite=self.module == "110",
        )

    def validate_routine(self, steps: RoutineSteps) -> None:
        if not steps or any(
            request is None or not minutes or minutes < 1 for request, minutes in steps
        ):
            raise invalid("skye_routine")
        super().validate_routine(steps)

    def validate_reload(self, entries: list[tuple[int, list[ReverieComfortRequest]]]) -> None:
        if not self.model.alarms:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        if self.module == "110" and len(entries) > app.SLOTS:
            raise invalid(
                "alarm_value_out_of_range",
                device_name=self._coordinator.name,
                option="slot",
                min="1",
                max=str(app.SLOTS),
            )
        for seconds, requests in entries:
            if seconds < 0:
                raise invalid("alarm_time_passed", device_name=self._coordinator.name)
            for request in requests:
                # Stored alarms always use the memory format, even on firmware 1.0.
                super()._validate_composer_values(request)
                if isinstance(self, Skye108):
                    self._position()

    async def reload_alarms(self, entries: list[tuple[int, list[ReverieComfortRequest]]]) -> None:
        """Each accepted entry takes one index, even when it has no movement."""
        self.validate_reload(entries)
        loop = asyncio.get_running_loop()
        start = loop.time()
        if self.module == "110":
            await self._store_alarm(None, 1, Setting(0, 0, 0))
        for index, (seconds, requests) in enumerate(entries):
            if self.module == "110" and self._phone_timed and index and requests:
                try:
                    await asyncio.wait_for(
                        self._coordinator.cancel_command.wait(), start + index * 2 - loop.time()
                    )
                    return
                except TimeoutError:
                    pass
            for request in requests:
                if self._coordinator.cancel_command.is_set():
                    return
                setting = Setting(
                    request.head_position or 0,
                    request.foot_position or 0,
                    request.lumbar_position or 0,
                    request.head_massage,
                    request.foot_massage,
                )
                if isinstance(self, Skye110):
                    await self._arm(seconds, index, setting)
                else:
                    await self._store_alarm(seconds, 1, setting)

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not alarm.enabled:
            if self.module == "108":
                raise invalid("skye_alarm_no_off")
            if not alarm.confirm_slot_overwrite:
                raise invalid("skye_clear_confirmation")
        super().validate_alarm(alarm)
        if alarm.enabled and isinstance(self, Skye108) and self.client is not None:
            self._position()


class Skye108(SkyeControls, PurplePowerbase108Controller):
    """The old receiver also accepts eight-byte status and has no stored alarms."""

    travel = app.TRAVEL_108

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, base: str | None, receiver_name: str | None
    ):
        super().__init__(coordinator, base=base, receiver_name=receiver_name)
        self._samples: deque[tuple[int, int]] = deque(maxlen=2 if self.receiver.old else 5)

    def _position(self) -> tuple[int, int]:
        head, foot = super()._position()
        if head is None or foot is None:
            raise invalid("skye_position_needed")
        return head, foot

    def _validate_composer_values(self, request: ReverieComfortRequest) -> None:
        super()._validate_composer_values(request)
        if self.client is not None:
            self._position()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write_gatt_with_retry(
            REVERIE_CHAR_UUID,
            command,
            repeat_count,
            repeat_delay_ms,
            cancel_event=cancel_event,
            expected_client=self._link,
        )

    async def wake_up(self, request: ReverieComfortRequest) -> None:
        """Run the old phone alarm now. The HA automation owns the schedule."""
        self.validate_comfort_request(request)
        setting = Setting(
            request.head_position or 0,
            request.foot_position or 0,
            0,
            request.head_massage,
            request.foot_massage,
        )
        steps, check_at = self._staged_steps(setting)

        # The foot massage and the second evaluation can share a deadline.
        # Finish that setter before replacing the first set of timers.
        async def check() -> None:
            if last_at == check_at:
                await last()
            if not self._coordinator.cancel_command.is_set():
                await self._apply_setting(setting)

        last_at, last = steps[-1]
        if last_at == check_at:
            steps.pop()
        steps.append((check_at, check))
        await self._start_steps(steps)

    def _parse_position_data(self, data: bytearray) -> None:
        if self._link is None or self.client is not self._link:
            return
        if len(data) == 8 and self.receiver.old:
            data = bytearray((codec.PREFIX, *data))
        if len(data) != 9 or data[0] != codec.PREFIX:
            return
        self._samples.append((data[2], data[3]))
        self._motion(len(set(self._samples)) > 1, 0.5 if self.receiver.old else None)
        super()._parse_position_data(data)

    async def set_motor_position(self, motor: str, position: int) -> None:
        if not self.receiver.old:
            self._samples.extend((i, i) for i in range(5))
        await super().set_motor_position(motor, position)

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone in app.ZONES:
            level = max(0, min(10, level))
        await super().set_massage_intensity(zone, level)

    async def massage_off(self) -> None:
        self._clear_timer()
        await super().massage_off()

    async def _full_body(self) -> None:
        await self.massage_off()
        for zone in app.ZONES:
            await self.set_massage_intensity(zone, app.FULL_BODY)

    async def _identify(self) -> None:
        lit = False

        async def finish() -> None:
            if self.client is not self._link:
                return
            try:
                await self._send(ReverieCommands.STOP_MASSAGE, cancel_event=asyncio.Event())
                self._clear_timer()
                self._massage_head_level = self._massage_foot_level = self._massage_wave_level = 0
                self.forward_controller_state_updates(
                    massage_intensity("head")(0), massage_intensity("foot")(0), WAVE_PATTERN("off")
                )
            finally:
                if lit:
                    await self._send(self.light_toggle, cancel_event=asyncio.Event())

        async with self.releasing(finish):
            await self._send([app.IDENTIFY_FOOT])
            lit = not self._coordinator.cancel_command.is_set()
            if lit:
                await self._send(self.light_toggle)
                await self._identify_pause()


def role(uuid: str) -> str:
    """Only the version characteristic matches by full UUID."""
    if uuid.lower() == app.FIRMWARE:
        return "1534"
    key = uuid[4:-28].lower()
    return key if key in app.ROLES else ""


class Skye110(SkyeControls, PurplePowerbase110Controller):
    """Address each matching characteristic in discovery order, including non-DB80 prefixes."""

    travel = app.TRAVEL_110

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        base: str | None,
        receiver_name: str | None,
        channels: tuple[BleakGATTCharacteristic, ...],
        roles: tuple[str, ...],
        layout: str,
    ) -> None:
        self.channels = channels
        self.roles = roles
        self.layout = layout
        self._session: ControllerSession | None = None
        self._saved = 0
        self._light_reports = 0
        self._raw = {"head": 0, "foot": 0}
        self._positions: dict[str, int] = {}
        self._firmware = (0, 0)
        super().__init__(coordinator, base=base, receiver_name=receiver_name, third_motor=False)
        self._update_model()

    def _travel_origin(self) -> tuple[int, int]:
        if "1041" not in self._positions or "1042" not in self._positions:
            raise invalid("skye_position_needed")
        return self._positions["1041"], self._positions["1042"]

    def _validate_composer_values(self, request: ReverieComfortRequest) -> None:
        super()._validate_composer_values(request)
        if self._phone_timed:
            self._travel_origin()
            needed = {"1041", "1042", "1060", "1061"}
            if self.model.third_motor:
                needed.add("1040")
        else:
            needed = {"10d0"}
        if not needed.issubset(self.roles):
            raise invalid("option_unavailable")

    def _update_model(self) -> None:
        third = bool({"1020", "1040"}.intersection(self.roles))
        alarm_roles = {"10c0", "10d0"}
        self.model = replace(
            self.model,
            nightlight="10a0" in self.roles,
            presets="10d0" in self.roles,
            massage=bool(self.massage_intensity_zones),
            alarms=alarm_roles.issubset(self.roles) and all(
                "write" in c.properties for c in self.channels if role(c.uuid) in alarm_roles
            ),
            lumbar=third and self.layout == "lumbar",
            pillow=third and self.layout == "pillow",
            body_tilt=third and self.layout == "tilt",
        )

    @property
    def control_characteristic_uuid(self) -> str:
        return next(
            (c.uuid for c in self.channels if role(c.uuid) == "1021"),
            super().control_characteristic_uuid,
        )

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def reads_light_state_on_connect(self) -> bool:
        return True

    def capability_snapshot(self) -> dict[str, Any]:
        return {**super().capability_snapshot(), "roles": list(self.roles), "layout": self.layout}

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {**self.capability_snapshot(), "firmware": self._firmware}

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        await session.async_start_notify()
        await self.status()
        session.persist_capability_snapshot()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if not (client := self.client) or self._active_notify_characteristics:
            return
        for channel in self.channels:
            if not {"notify", "indicate"}.intersection(channel.properties):
                continue
            try:
                async with self._ble_lock:
                    await client.start_notify(channel.uuid, partial(self._receive, channel.uuid))
                self._active_notify_characteristics.append(channel.uuid)
            except BleakError:
                # Status also reads these roles, including receivers that refuse a subscription.
                continue

    def _receive(self, uuid: str, _sender: object, data: bytearray) -> None:
        if self._link is not None and self.client is self._link:
            self.forward_raw_notification(uuid, bytes(data))
            self._decode(role(uuid), data)

    def _decode(self, key: str, data: bytearray) -> None:
        if not data:
            return
        raw = data[0]
        if key == "1534" and len(data) >= 2:
            self._firmware = (data[1], raw)
            self._timed_comfort = self._firmware == app.TIMED_FIRMWARE
        elif key == "10e0" and len(data) >= 3:
            previous = self.layout
            self.layout = app.LAYOUTS[data[2] if data[2] in (1, 2) else 0]
            self._update_model()
            if previous != self.layout and "1040" in self._positions and self._notify_callback:
                self._notify_callback(self.layout, float(self._positions["1040"]))
            self.forward_controller_state_update(LAYOUT, self.layout)
            if self._session is not None and self._session.is_current():
                self._session.persist_capability_snapshot(reconcile=True)
        elif key in app.POSITIONS:
            self._positions[key] = raw
            axis = ("back", "legs", self.layout)[app.POSITIONS.index(key)]
            if self._notify_callback:
                self._notify_callback(axis, float(raw))
            self._motion(True, 0.6)
        elif key in app.ZONES.values():
            self._massage_value("head" if key == "1061" else "foot", raw)
        elif key == "10a0":
            self._light_reports += 1
            self._handle_light(None, data)

    async def _read_channel(self, channel: BleakGATTCharacteristic) -> None:
        if "read" not in channel.properties:
            return
        try:
            async with self._ble_lock:
                if self.client is None or self.client is not self._link:
                    return
                data = await self.client.read_gatt_char(channel.uuid)
            self._decode(role(channel.uuid), data)
        except BleakError:
            return

    async def status(self) -> None:
        # The outer pass visits every connected receiver. With both selected each
        # lane owns its reads, and sends its part of every nested layout query.
        group = app.PAIR_COMMAND.get()
        receivers = [self]
        if group is not None:
            receivers = [
                c
                for child in group.receivers
                if isinstance(c := child.controller, Skye110) and c.client is not None
            ]
        for receiver in receivers:
            for channel in receiver.channels:
                if role(channel.uuid) == "10e0":
                    if "10e0" in self.roles:
                        await self._write_role("10e0", codec.variant(), query=True)
                elif receiver is self or (group is not None and not group.both):
                    await receiver._read_channel(channel)

    async def read_positions(self, motor_count: int = 2) -> None:
        """Position feedback is subscribed. Explicit refresh uses the whole status pass."""

    async def _write_role(
        self,
        key: str,
        data: bytes,
        cancel: asyncio.Event | None = None,
        *,
        query: bool = False,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        if key not in self.roles:
            raise invalid("option_unavailable")
        for channel in self.channels:
            if role(channel.uuid) == key:
                await self._write_gatt_with_retry(
                    channel.uuid,
                    data,
                    cancel_event=cancel,
                    expected_client=self._link,
                    characteristic=channel,
                    track_command_write=not query,
                    on_write=on_write,
                )

    async def _write_to_char(
        self,
        char_uuid: str,
        value: int,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write_role(role(char_uuid), codec.control_byte(value), cancel_event)

    async def _write_bytes_to_char(
        self, char_uuid: str, value: bytes, *, cancel_event: asyncio.Event | None = None
    ) -> None:
        await self._write_role(role(char_uuid), value, cancel_event)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            b
            for b in super().controller_button_specs
            if (b.key != "skye_full_body" or len(self.massage_intensity_zones) == 2)
            and (b.key != "skye_identify" or "10a0" in self.roles or "1060" in self.roles)
        ]
        buttons.append(
            ControllerButtonSpec(
                "skye_refresh",
                "Refresh bed status",
                lambda c: require_controller(c, Skye110).status(),
                "mdi:refresh",
                "skye_refresh",
                diagnostic=True,
                cancel_movement=False,
            )
        )
        if "10e0" in self.roles:
            for index, key in enumerate(("skye_lumbar", "skye_pillow")):

                async def change(c: BedController, setting: int = index) -> None:
                    await require_controller(c, Skye110)._change_layout(setting)

                buttons.append(
                    ControllerButtonSpec(
                        key,
                        ("Use lumbar support", "Use pillow tilt")[index],
                        change,
                        "mdi:bed-outline",
                        key,
                        confirmed_press_fn=change,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        combine_sides=False,
                    )
                )
        return tuple(buttons)

    async def _change_layout(self, setting: int) -> None:
        await self._write_role("10e0", codec.variant(setting))
        try:
            await asyncio.wait_for(self._coordinator.cancel_command.wait(), 2)
        except TimeoutError:
            await self.status()

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if "10e0" not in self.roles:
            return ()
        return (ControllerStateSensorSpec("skye_layout", "skye_layout", LAYOUT, "mdi:bed-outline"),)

    @property
    def supports_preset_flat(self) -> bool:
        return self.model.presets

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return super().controller_select_specs if "1080" in self.roles else ()

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        # Dual Tilt has the same unsigned range as the other two layouts.
        return ()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            spec
            for spec, key in zip(super().motor_control_specs, app.DIRECTIONS, strict=False)
            if key in self.roles
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(
            build_position_number_spec(axis, max_value=100, unit=POSITION_UNIT_PERCENT)
            for axis, key in zip(("back", "legs", self.layout), app.POSITIONS, strict=True)
            if key in self.roles
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            *(
                f"{spec.key}_{direction}"
                for spec in self.motor_control_specs
                for direction in ("up", "down")
            ),
            *self._step_controls(),
        )

    async def _stop_third_motor(self, motor: str) -> None:
        # A layout reply can rename the third axis while the motor is moving.
        await self._stop_motors()

    async def _stop_motors(self, first: str = "") -> None:
        self._timed.cancel()
        await self._release_roles(app.DIRECTIONS, ReverieNightstandCommands.MOTOR_STOP)

    async def _release_roles(self, roles: Collection[str], value: int) -> None:
        """Visit each matching characteristic once, even if another release fails."""
        errors: list[Exception] = []
        for channel in self.channels:
            key = role(channel.uuid)
            if key not in roles:
                continue
            try:
                await self._write_gatt_with_retry(
                    channel.uuid,
                    codec.control_byte(value),
                    characteristic=channel,
                    cancel_event=asyncio.Event(),
                    expected_client=self._link,
                )
                if key in app.ZONES.values():
                    self._massage_value("head" if key == "1061" else "foot", 0)
            except Exception as err:  # noqa: BLE001 - still attempt every release
                errors.append(err)
        if errors:
            raise errors[0]

    async def set_motor_position(self, motor: str, position: int) -> None:
        motor = {"head": "back", "feet": "legs", "foot": "legs"}.get(motor, motor)
        axes = ("back", "legs", self.layout)
        if motor not in axes:
            raise invalid("option_unavailable")
        self._timed.cancel()
        await self._write_role(app.POSITIONS[axes.index(motor)], codec.percent(position))

    @property
    def _third_range(self) -> tuple[int, int] | None:
        return (0, 100) if self.model.third_motor else None

    async def _write_preset_mode(self, mode: int) -> None:
        await self._write_role("10d0", codec.control_byte(mode))

    def _setting_frame(
        self, setting: Setting, *, slot: int | None = None, seconds: int = 0
    ) -> bytes:
        return codec.setting(
            setting.head,
            setting.foot,
            setting.third,
            setting.head_massage or 0,
            setting.foot_massage or 0,
            slot=slot,
            seconds=seconds,
        )

    async def _store_alarm(self, seconds: int | None, slot: int, setting: Setting) -> None:
        if seconds is None:
            await self._write_role("10c0", codec.CLEAR_ALARMS)
            return
        index = slot - 1
        if self._timed_comfort and index:
            try:
                await asyncio.wait_for(self._coordinator.cancel_command.wait(), 2 * index)
                return
            except TimeoutError:
                pass
        await self._arm(seconds, index, setting)

    async def _arm(self, seconds: int, index: int, setting: Setting) -> None:
        slot = app.FIRST_SLOT + index
        await self._write_role("10d0", self._setting_frame(setting, slot=slot, seconds=seconds))
        await self._write_role("10c0", codec.arm_alarm(slot, seconds))

    @property
    def supports_light_level_control(self) -> bool:
        return self.model.nightlight

    async def read_light_state(self) -> tuple[StateUpdate, ...]:
        for channel in self.channels:
            if role(channel.uuid) == "10a0":
                await self._read_channel(channel)
        if self._light_brightness is None:
            return ()
        return LIGHT_LEVEL(self._light_brightness), UNDER_BED_LIGHTS_ON(
            bool(self._light_brightness)
        )

    async def lights_toggle(self) -> None:
        await self._light(0 if self._light_brightness else self._saved or 100)

    async def lights_on(self) -> None:
        await self._light(self._saved or 100)

    async def lights_off(self) -> None:
        await self._light(0)

    async def _write_light(
        self, value: int, cancel: asyncio.Event | None = None, *, save: bool = False
    ) -> None:
        reports = self._light_reports

        def needs_update() -> bool:
            # A receiver report during the write takes precedence over a commanded level.
            return (
                self._link is not None
                and self.client is self._link
                and self._light_reports == reports
            )

        def written() -> None:
            if needs_update():
                self._light_brightness = value
            if save:
                self._saved = value

        with self.sent_state(
            LIGHT_LEVEL(value), UNDER_BED_LIGHTS_ON(bool(value)), is_current=needs_update
        ):
            await self._write_role("10a0", codec.percent(value), cancel, on_write=written)

    async def _light(self, value: int) -> None:
        await self._write_light(value)
        await self.status()

    async def set_light_level(self, level: int) -> None:
        goal = max(0, min(100, level))
        if goal == self._saved and self._light_brightness != goal:
            await self._light(goal)
            return
        while self._saved != goal:
            try:
                await asyncio.wait_for(self._coordinator.cancel_command.wait(), 0.05)
                return
            except TimeoutError:
                value = app.brightness(self._saved, goal)
                await self._write_light(value, save=True)
                if self._saved != value:  # A skipped write cannot advance the ramp.
                    return
        await self.status()

    @property
    def massage_intensity_zones(self) -> list[str]:
        return [zone for zone, key in app.ZONES.items() if key in self.roles]

    def _massage_value(self, zone: str, raw: int) -> None:
        self._raw[zone] = raw
        level = min(10, raw // self.massage_step)
        if zone == "head":
            self._massage_head_level = level
        else:
            self._massage_foot_level = level
        self.forward_controller_state_update(massage_intensity(zone), level)

    def _paired_steps(self, group: app.PairCommand, zone: str) -> tuple[int, list[Skye110]]:
        """The shared slider and each step start at the first selected receiver."""
        order = [
            c
            for child in group.receivers
            if isinstance(c := child.controller, Skye110)
            for key in c.roles
            if key == app.ZONES[zone]
        ]
        if not order:
            return self._raw[zone], []
        return group.raw.setdefault(zone, order[0]._raw[zone]), order

    async def _step(
        self, zone: str, sign: int, slider: int, cancel: asyncio.Event | None = None
    ) -> None:
        group = app.PAIR_COMMAND.get()
        raw = self._raw[zone]
        if group and group.both:
            # Each tick visits the selected channels in order. A slow write on
            # one side must not give its next step to the other side.
            raw, order = self._paired_steps(group, zone)
            if self not in order:
                note_frame_skipped()
                return
            lane = self._coordinator.address, zone
            index = group.next_step.get(lane, order.index(self))
            group.next_step[lane] = index + len(order)
            raw += index * sign * self.massage_step
        for channel in self.channels:
            if role(channel.uuid) != app.ZONES[zone]:
                continue
            value = app.step(raw, up=sign > 0)
            if value is None:
                note_frame_skipped()
                return
            raw = value
            await self._write_gatt_with_retry(
                channel.uuid,
                codec.control_byte(value),
                characteristic=channel,
                cancel_event=cancel,
                expected_client=self._link,
                on_write=partial(self._massage_value, zone, value),
            )

    async def _timed_massage(self, zone: str, level: int) -> None:
        if zone not in app.ZONES or not 0 <= level <= 10:
            raise invalid("option_unavailable")
        value = level * self.massage_step
        await self._write_role(
            app.ZONES[zone],
            codec.control_byte(value),
            on_write=partial(self._massage_value, zone, value),
        )

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone == "wave":
            if level == 0:
                await self.massage_off()
                return
            await super().set_massage_intensity(zone, level)
            await self.status()
        else:
            await self._timed_massage(zone, level)
            if self.panel.refresh_slider:
                await self.status()

    async def _stop_zones(self) -> None:
        self._clear_timer()
        await self._release_roles(app.ZONES.values(), 0)
        self._massage_wave_level = 0
        self.forward_controller_state_update(WAVE_PATTERN, "off")

    async def _timer_stop(self) -> None:
        await settled(self._stop_zones())

    async def massage_off(self) -> None:
        await self._timer_stop()
        await self.status()

    async def _full_body(self) -> None:
        await self._timer_stop()
        for zone in app.ZONES:
            await self._timed_massage(zone, app.FULL_BODY)
        await self.status()

    async def _identify(self) -> None:
        toggled = False

        async def toggle(cancel: asyncio.Event | None = None) -> None:
            if "10a0" in self.roles:
                await self._write_light(0 if self._light_brightness else 100, cancel)

        async def finish() -> None:
            try:
                await self._stop_zones()
            finally:
                if toggled:
                    await toggle(asyncio.Event())

        async with self.releasing(finish):
            if "1060" in self.roles:
                await self.massage_foot_up()
            toggled = not self._coordinator.cancel_command.is_set()
            if toggled:
                await toggle()
                await self._identify_pause()


def select_receiver(previous: Receiver | None, service: str, name: str | None) -> Receiver | None:
    """A later successful service match wins. An absent name can't assign 108."""
    if service in (REVERIE_NIGHTSTAND_SERVICE_UUID, app.VERSION_SERVICE):
        return app.DIRECT
    if service == REVERIE_SERVICE_UUID and isinstance(name, str):
        return app.OLD if name == "Reverie" else app.NEW
    return previous


async def build_controller(ctx: BuildContext) -> SkyeControls:
    stored = ctx.stored_capabilities(ctx.bed_type) or {}
    name = ctx.advertisement_local_name or ctx.live_device_name or ctx.advertisement_name
    channels: tuple[BleakGATTCharacteristic, ...] = ()
    layout = stored.get("layout", "lumbar")
    if ctx.client is None:
        receiver = (
            (app.OLD if stored.get("old") else app.NEW)
            if stored.get("module") == "108"
            else app.DIRECT
        )
        roles = tuple(stored.get("roles", app.ROLES))
    else:
        receiver = None
        services = ctx.client.services
        if name not in app.RECEIVERS or services is None:
            raise BedNotConnectedError("skye_receiver")
        for service in services:
            receiver = select_receiver(receiver, service.uuid.lower(), name)
        if receiver is app.DIRECT:
            channels = tuple(
                c
                for service in services
                if service.uuid.lower() in (REVERIE_NIGHTSTAND_SERVICE_UUID, app.VERSION_SERVICE)
                for c in service.characteristics
                if role(c.uuid) in (*app.ROLES, "1534")
            )
            roles = tuple(role(c.uuid) for c in channels)
            if not set(roles).intersection(
                (*app.DIRECTIONS, *app.POSITIONS, *app.ZONES.values(), "10a0", "10d0")
            ):
                raise BedNotConnectedError("skye_receiver")
        elif receiver is None or not any(
            c.uuid.lower() == REVERIE_CHAR_UUID
            for s in services
            if s.uuid.lower() == REVERIE_SERVICE_UUID
            for c in s.characteristics
        ):
            raise BedNotConnectedError("skye_receiver")
        else:
            roles = ()
    if receiver.module == "108":
        return Skye108(
            ctx.coordinator, base=ctx.variant, receiver_name="Reverie" if receiver.old else name
        )
    return Skye110(
        ctx.coordinator,
        base=ctx.variant,
        receiver_name=name,
        channels=channels,
        roles=roles,
        layout=layout if layout in app.LAYOUTS else "lumbar",
    )
