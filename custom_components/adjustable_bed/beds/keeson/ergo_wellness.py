"""Ergo Wellness's gated A00A/B002/B004 session and controls."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Final, cast

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.util import dt as dt_util

from ...card import CARD_LIGHTING, CARD_UTILITY
from ...codec.keeson import TRANSPORTS
from ...command_scheduler import CommandContext, current_command_context, note_frame_skipped
from ...const import (
    CONF_ERGO_WELLNESS_BED_ID,
    CONF_ERGO_WELLNESS_DUAL_READINGS,
    CONF_ERGO_WELLNESS_TIMED_MODES,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed, invalid
from ...execution import STREAM_HOLD, ExecutionCapabilities
from ...profiles import ergo_wellness as app
from ...state_keys import LIGHT_TIMER_OPTION, MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    SleepSide,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from ..lifecycle import ControllerSession
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_TRANSPORT: Final = TRANSPORTS["json"]
_WRITE_TIMEOUT: Final = 5.0  # Bound each Home Assistant write, including release.
_BRIGHTNESS: Final = StateKey[int | None]("ergo_wellness_brightness")
_LIGHT_TIMERS: Final = tuple(
    f"{minutes} min" for minutes in range(1, app.DURATIONS["motion_light"][2] + 1)
)
_MODE_END: Final = {
    mode: StateKey[datetime | None](f"ergo_wellness_{mode}_ends") for mode in app.TIMED_MODES
}


@dataclass(frozen=True, slots=True)
class _ReadingKeys:
    heart: StateKey[int | None]
    breathing: StateKey[int | None]
    presence: StateKey[bool | None]
    movements: StateKey[int | None]


_READINGS: Final[dict[SleepSide, _ReadingKeys]] = {
    side: _ReadingKeys(
        StateKey(f"ergo_wellness_{prefix}heart_rate"),
        StateKey(f"ergo_wellness_{prefix}breathing_rate"),
        StateKey(f"ergo_wellness_{prefix}bed_presence"),
        StateKey(f"ergo_wellness_{prefix}body_movement_count"),
    )
    for side, prefix in ((None, ""), ("left", "left_"), ("right", "right_"))
}
_SELF_CHECK: Final = StateKey[str | None]("ergo_wellness_self_check_status")


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    write: BleakGATTCharacteristic
    indicate: BleakGATTCharacteristic
    response: bool
    ready: bool = False
    timer_frames: int = 0
    telemetry_frames: int = 0

    def fits(self, size: int) -> bool:
        backend = getattr(self.client, "_backend", None)
        if callable(getattr(backend, "_acquire_mtu", None)):
            # BlueZ supplies MTU minus 3 through the characteristic callback
            # for every characteristic, even one with only acknowledged writes.
            mtu = getattr(backend, "_mtu_size", None)
            limit = max((mtu or 23) - 3, self.write.max_write_without_response_size)
        else:
            limit = self.client.mtu_size - 3
        if not self.response:
            limit = min(limit, self.write.max_write_without_response_size)
        return size <= min(limit, app.APP_SPLIT_BYTES)


def _gatt_roles(
    client: BleakClient,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic, bool]:
    """Resolve one exact role pair and an unambiguous short-write type."""
    services = [service for service in client.services if service.uuid == _TRANSPORT.service_uuid]
    if len(services) != 1:
        raise failed("ergo_wellness_gatt")
    write = [char for char in services[0].characteristics if char.uuid == _TRANSPORT.write_uuid]
    indicate = [char for char in services[0].characteristics if char.uuid == _TRANSPORT.notify_uuid]
    if len(write) != 1 or len(indicate) != 1:
        raise failed("ergo_wellness_gatt")
    writer, indications = write[0], indicate[0]
    # The supported backends select the CCCD mode from the available properties.
    if "indicate" not in indications.properties or "notify" in indications.properties:
        raise failed("ergo_wellness_indications")
    modes = {"write", "write-without-response"}.intersection(writer.properties)
    if len(modes) != 1:
        raise failed("ergo_wellness_write_mode")
    return writer, indications, "write" in modes


async def _prepare_gatt(
    link: _Link,
    device_id: str,
    is_current: Callable[[], bool],
    receive: Callable[[BleakGATTCharacteristic, bytearray], None],
) -> None:
    client = link.client
    acquire_mtu = getattr(getattr(client, "_backend", None), "_acquire_mtu", None)
    # Brightness at zero is the longest supported request for this ID.
    required_size = len(app.brightness_frame(0, device_id))
    if (
        not link.fits(required_size)
        and callable(acquire_mtu)
        and any(
            {"write-without-response", "notify"}.intersection(char.properties)
            for char in client.services.characteristics.values()
        )
    ):
        # BlueZ needs an eligible characteristic before it can report the MTU.
        await cast(Callable[[], Awaitable[None]], acquire_mtu)()
    if not is_current():
        raise BedNotConnectedError
    if not link.fits(required_size):
        raise failed("ergo_wellness_att_size")
    # Keep B004 enabled for the session and support captures.
    await client.start_notify(link.indicate, receive)
    await asyncio.sleep(app.INDICATION_WAIT)
    if not is_current():
        raise BedNotConnectedError


async def async_check_access(client: BleakClient, device_id: str) -> None:
    """Run the setup probe's non-writing check on its temporary connection."""
    await asyncio.sleep(app.CONNECT_WAIT)
    if not client.is_connected:
        raise BedNotConnectedError
    link = _Link(client, 0, *_gatt_roles(client))
    await _prepare_gatt(link, device_id, lambda: client.is_connected, lambda _sender, _data: None)


async def _move(controller: BedController, *, action: str) -> None:
    await controller.hold_control(action, app.TAP_MS)


async def _start_mode(controller: BedController, *, action: str) -> None:
    await cast(ErgoWellnessController, controller).start_timed_mode(action)


async def _set_brightness(controller: BedController, value: float) -> None:
    if not float(value).is_integer() or not 0 <= value <= 100:
        raise invalid("ergo_wellness_setting")
    await cast(ErgoWellnessController, controller).set_brightness(int(value))


class ErgoWellnessController(RunningPosition):
    """A separate app profile that uses the shared Keeson JSON encoder."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, device_id: str, *, timed_modes: bool,
        dual_readings: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self._address = coordinator.address.casefold()
        self._device_id = device_id
        self.position_frames = frozenset(
            app.remote_frame(action, device_id)
            for action in ("flat", "zero_g", "memory_1", "memory_2", "memory_3")
        )
        self.motor_frames = frozenset(app.remote_frame(action, device_id) for action in app.HELD)
        self._timed_modes = timed_modes
        self._reading_sides: tuple[SleepSide, ...] = ("left", "right") if dual_readings else (None,)
        self._link: _Link | None = None
        self._released_hold: tuple[_Link, CommandContext] | None = None
        self._movements: dict[SleepSide, int] = {}
        self._self_check: str | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return _TRANSPORT.write_uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        # Subscribing to B004 does not establish authorization to write B002.
        return False

    @property
    def protocol_diagnostics(self) -> dict[str, int]:
        link = self._link
        if link is None or not link.ready or not self._is_current(link):
            return {}
        return {
            "timer_shape_frames": link.timer_frames,
            "telemetry_shape_frames": link.telemetry_frames,
        }

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.HELD)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return app.TAP_MS // app.HOLD_MS, app.HOLD_MS

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
            and self._coordinator.address.casefold() == self._address
        )

    def _check_current(self, link: _Link) -> None:
        if not self._is_current(link) or not link.ready:
            note_frame_skipped()
            raise BedNotConnectedError

    def _ready_link(self) -> _Link:
        if self._link is None:
            raise BedNotConnectedError
        self._check_current(self._link)
        return self._link

    async def async_on_connect(self, session: ControllerSession) -> None:
        await asyncio.sleep(app.CONNECT_WAIT)
        if not session.is_current():
            raise BedNotConnectedError
        await session.async_start_notify()

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        # The code 4 information query belongs to network setup.
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._is_current(self._link) and self._link.ready:
                return
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            if self._link is not None:
                self._clear_feedback()
            link = _Link(client, self._coordinator.connection_generation, *_gatt_roles(client))
            self._link = link

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if not self._is_current(link) or sender is not link.indicate:
                    return
                payload = bytes(data)
                if link.ready:
                    match app.decode_reply(payload, single_sleeper=len(self._reading_sides) == 1):
                        case app.TimedMode() as timer:
                            link.timer_frames += 1
                            if self._timed_modes:
                                self._publish_timer(timer)
                        case app.SleepReading() as reading:
                            link.telemetry_frames += 1
                            self._publish_readings(reading)
                        case None:
                            self._publish_self_check(app.self_check_status(payload))
                self.forward_raw_notification(link.indicate.uuid, payload, log_payload=False)

            try:
                await _prepare_gatt(link, self._device_id, lambda: self._is_current(link), receive)
                link.ready = True
            except BaseException:
                if self._link is link:
                    self._link = None
                raise

    async def stop_notify(self) -> None:
        link, self._link = self._link, None
        self._released_hold = None
        if link is not None:
            self._clear_feedback()
            async with self.ble_lock:
                if self.client is link.client and link.client.is_connected:
                    await link.client.stop_notify(link.indicate)

    def on_disconnect(self) -> None:
        self._link = None
        self._released_hold = None
        self._clear_feedback()

    def _clear_feedback(self) -> None:
        self._clear_modes()
        self._movements.clear()
        self._self_check = None
        self.forward_controller_state_updates(_SELF_CHECK(None))
        for side in self._reading_sides:
            keys = _READINGS[side]
            self.forward_controller_state_updates(
                keys.presence(None), keys.heart(None), keys.breathing(None), keys.movements(None)
            )

    def _publish_self_check(self, status: int | None) -> None:
        """Follow the app's diagnostic screen: a value in range starts, 49152+ ends a run."""
        if status is None:
            return
        if status >= app.SELF_CHECK_DONE:
            if self._self_check != "running":
                return
            self._self_check = "complete"
        elif status >= 1:
            self._self_check = "running"
        else:
            return
        self.forward_controller_state_updates(_SELF_CHECK(self._self_check))

    def _clear_modes(self) -> None:
        if self._timed_modes:
            self.forward_controller_state_updates(*(key(None) for key in _MODE_END.values()))

    def _publish_timer(self, timer: app.TimedMode) -> None:
        if timer.seconds == 0:
            self._clear_modes()
        elif timer.seconds > 0:
            deadline = dt_util.utcnow() + timedelta(seconds=timer.seconds)
            self.forward_controller_state_updates(_MODE_END[timer.mode](deadline))

    def _publish_readings(self, reading: app.SleepReading) -> None:
        side = self._reading_sides[0 if len(self._reading_sides) == 1 else reading.side]
        keys = _READINGS[side]
        movements = self._movements.get(side, 0) + reading.movement
        self._movements[side] = movements
        self.forward_controller_state_updates(
            keys.presence(reading.occupied),
            keys.heart(reading.heart_rate if reading.occupied else None),
            keys.breathing(reading.breathing_rate if reading.occupied else None),
            keys.movements(movements),
        )

    def _format_command_trace_payload(self, command: bytes) -> dict[str, int]:
        # Every envelope carries the user's bed ID.
        return {"length": len(command)}

    async def _send(
        self,
        frame: bytes,
        link: _Link,
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
        cleanup: bool = False,
    ) -> None:
        def check() -> None:
            self._check_current(link)
            if not link.fits(len(frame)):
                note_frame_skipped()
                raise failed("ergo_wellness_att_size")

        def submitted() -> None:
            if not cleanup:
                self._released_hold = None
            if on_submit is not None:
                on_submit()

        await self._write_gatt_with_retry(
            link.write.uuid,
            frame,
            cancel_event=cancel,
            response=link.response,
            characteristic=link.write,
            before_write=check,
            on_submit=submitted,
            settle_write=True,
            write_timeout=_WRITE_TIMEOUT,
            track_command_write=not cleanup,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.HOLD_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._ready_link()
        cancel = cancel_event or self._coordinator.cancel_command
        for index in range(repeat_count):
            if cancel.is_set():
                note_frame_skipped()
                return
            await self._send(command, link, cancel)
            if index + 1 < repeat_count:
                await _wait(cancel, repeat_delay_ms / 1000)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._ready_link()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        deadline = asyncio.get_running_loop().time() + self.leased_hold_ms(duration_ms) / 1000
        frame = app.remote_frame(control, self._device_id)
        submitted = False

        def on_submit() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            await self._send(
                app.remote_frame("release", self._device_id), link, asyncio.Event(), cleanup=True
            )
            if context is not None:
                context.cleanup_stop_sent = True
                self._released_hold = (link, context)

        try:
            while not cancel.is_set():
                await self._send(frame, link, cancel, on_submit=on_submit)
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                await _wait(cancel, min(remaining, app.HOLD_MS / 1000))
                if asyncio.get_running_loop().time() >= deadline:
                    break
        finally:
            if not submitted:
                note_frame_skipped()
            elif self._is_current(link) and link.ready:
                await settled(release())

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.HELD or type(duration_ms) is not int or duration_ms <= 0:
            raise invalid("ergo_wellness_control")

    async def _click(self, action: str) -> None:
        await self.write_command(app.remote_frame(action, self._device_id))

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        await self.hold_control("foot_up", app.TAP_MS)

    async def move_feet_down(self) -> None:
        await self.hold_control("foot_down", app.TAP_MS)

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    async def stop_all(self) -> None:
        link = self._ready_link()
        context = current_command_context()
        if context is not None and self._released_hold is not None:
            released_link, owner = self._released_hold
            if released_link is link and any(owner is old for old in context.preempted_contexts):
                self._released_hold = None
                return
        cancel = asyncio.Event()
        await self._press_then_stop(
            partial(self._send, app.remote_frame("head_up", self._device_id), link, cancel),
            partial(self._send, app.remote_frame("release", self._device_id), link, cancel),
            repeat=True,
            interval_s=app.HOLD_MS / 1000,
        )

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                translation,
                partial(_move, action=up),
                partial(_move, action=down),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_is_native=True),
            )
            for axis, translation, up, down in (
                ("back", "keeson_back", "head_up", "head_down"),
                ("legs", "keeson_legs", "foot_up", "foot_down"),
                ("head_extension", "ergo_wellness_head_extension", "head_out", "head_in"),
                ("lumbar", "lumbar", "waist_out", "waist_in"),
            )
        )

    async def preset_flat(self) -> None:
        if self._timed_modes:
            link = self._ready_link()
            with self.sent_state(
                *(key(None) for key in _MODE_END.values()), is_current=lambda: self._is_current(link)
            ):
                await self._click("flat")
        else:
            await self._click("flat")

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_zero_g(self) -> None:
        await self._click("zero_g")

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 3

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._click(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("ergo_wellness_control")

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        await self._click("light")

    @property
    def supports_massage(self) -> bool:
        return True

    async def massage_head_toggle(self) -> None:
        await self._click("head_massage")

    async def massage_foot_toggle(self) -> None:
        await self._click("foot_massage")

    @property
    def massage_mode_step_is_timer(self) -> bool:
        return True

    async def massage_mode_step(self) -> None:
        link = self._ready_link()
        with self.sent_state(
            MASSAGE_TIMER_MINUTES(None), is_current=lambda: self._is_current(link)
        ):
            await self._click("massage_clock")

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(range(1, app.DURATIONS["massage"][2] + 1))

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if type(minutes) is not int or minutes not in self.massage_timer_options:
            raise invalid("ergo_wellness_setting")
        link = self._ready_link()
        with self.sent_state(
            MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._is_current(link)
        ):
            await self.write_command(app.duration_frame("massage", minutes, self._device_id))

    @property
    def supports_light_timer(self) -> bool:
        return True

    @property
    def light_timer_options(self) -> list[str]:
        return list(_LIGHT_TIMERS)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in _LIGHT_TIMERS:
            raise invalid("ergo_wellness_setting")
        minutes = _LIGHT_TIMERS.index(timer_option) + 1
        link = self._ready_link()
        with self.sent_state(
            LIGHT_TIMER_OPTION(timer_option), is_current=lambda: self._is_current(link)
        ):
            await self.write_command(app.duration_frame("motion_light", minutes, self._device_id))

    async def set_brightness(self, progress: int) -> None:
        if type(progress) is not int or not 0 <= progress <= 100:
            raise invalid("ergo_wellness_setting")
        link = self._ready_link()
        with self.sent_state(_BRIGHTNESS(progress), is_current=lambda: self._is_current(link)):
            await self.write_command(app.brightness_frame(progress, self._device_id))

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            ControllerNumberSpec(
                _BRIGHTNESS,
                _BRIGHTNESS,
                _BRIGHTNESS,
                0,
                100,
                1,
                _set_brightness,
                native_unit_of_measurement="%",
                assumed_state=True,
                card=CARD_LIGHTING,
            ),
        )

    async def start_timed_mode(self, action: str) -> None:
        if not self._timed_modes or action not in app.TIMED_MODES:
            raise invalid("ergo_wellness_control")
        await self._click(action)

    async def run_self_check(self) -> None:
        await self.write_command(app.self_check_frame(self._device_id))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        sleep = (
            *(
                spec
                for side in self._reading_sides
                for spec in (
                    sleep_rate_sensor_spec("heart_rate", _READINGS[side].heart, _READINGS[side].heart, side),
                    sleep_rate_sensor_spec(
                        "breathing_rate", _READINGS[side].breathing, _READINGS[side].breathing, side
                    ),
                    ControllerStateSensorSpec(
                        _READINGS[side].movements,
                        "body_movement_count" if side is None else f"body_movement_count_{side}",
                        _READINGS[side].movements,
                        "mdi:run",
                        entity_registry_enabled_default=True,
                        entity_category=None,
                        card=CARD_UTILITY,
                    ),
                )
            ),
            ControllerStateSensorSpec(
                _SELF_CHECK, "self_check_status", _SELF_CHECK, "mdi:clipboard-check-outline",
                entity_registry_enabled_default=False,
            ),
        )
        if not self._timed_modes:
            return sleep
        return (*sleep, *(
            ControllerStateSensorSpec(
                key, key, key, "mdi:timer-outline", device_class=SensorDeviceClass.TIMESTAMP,
                entity_registry_enabled_default=True, entity_category=None,
            )
            for key in _MODE_END.values()
        ))

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            sleep_flag_binary_sensor_spec("bed_presence", _READINGS[side].presence, _READINGS[side].presence, side)
            for side in self._reading_sides
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def confirmation_required(_controller: BedController) -> None:
            raise invalid("button_confirmation_required")

        self_check = ControllerButtonSpec(
            "ergo_wellness_self_check", "Run bed self-check", confirmation_required,
            translation_key="ergo_wellness_self_check", diagnostic=True,
            requires_confirmation=True, enforce_confirmation=True, invalidates_position=True,
            confirmed_press_fn=lambda ctrl: require_controller(ctrl, ErgoWellnessController).run_self_check(),
            scheduler_resource="motor:*",
        )
        if not self._timed_modes:
            return (self_check,)
        specs = (
            catalog_button(
                f"ergo_wellness_{mode}",
                f"Start {mode} mode",
                partial(_start_mode, action=mode),
                kind=Kind.PRESET,
                invalidates_position=True,
            )
            for mode in app.TIMED_MODES
        )
        # The standard Flat preset is the app's stop action for all three modes.
        return (self_check, *(spec for spec in specs if spec is not None))


async def build_controller(ctx: BuildContext) -> ErgoWellnessController:
    device_id = app.known_bed_id(ctx.data.get(CONF_ERGO_WELLNESS_BED_ID))
    if device_id is None:
        raise failed("ergo_wellness_bed_id")
    if ctx.client is not None and not app.matches_id(device_id, ctx.advertisement_local_name):
        raise failed("ergo_wellness_name_mismatch")
    return ErgoWellnessController(
        ctx.coordinator,
        device_id,
        timed_modes=ctx.data.get(CONF_ERGO_WELLNESS_TIMED_MODES) is True,
        dual_readings=ctx.data.get(CONF_ERGO_WELLNESS_DUAL_READINGS) is True,
    )


async def _wait(cancel: asyncio.Event, seconds: float) -> None:
    try:
        async with asyncio.timeout(seconds):
            await cancel.wait()
    except TimeoutError:
        pass
