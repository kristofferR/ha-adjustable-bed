"""Wellness Retreat's side-addressed UART remote."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_CONTROLLED_SIDE, CARD_LIGHTING, CARD_MASSAGE_TIMER
from ...codec import sleep_assistant as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...command_target import admitted_command_target
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed, invalid
from ...execution import ExecutionCapabilities
from ...profiles import wellness_retreat as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..keeson.clock_reply import queue_clock_reply
from ..lifecycle import ControllerSession
from ..running_position import BOTH_SIDES, RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_SIDE: Final = StateKey[str | None]("wellness_retreat_side")
_COLOUR: Final = StateKey[int | None]("wellness_retreat_light_colour")


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool


async def _side(controller: BedController, value: str) -> None:
    require_controller(controller, WellnessRetreatController).select_side(value)


async def _colour(controller: BedController, value: float) -> None:
    if not float(value).is_integer() or not 0 <= value <= app.MAX_COLOUR:
        raise invalid("wellness_retreat_control")
    await require_controller(controller, WellnessRetreatController).set_colour(int(value))


async def _press(controller: BedController, *, key: str) -> None:
    await require_controller(controller, WellnessRetreatController).press(key)


async def _motor_button(controller: BedController, *, key: str) -> None:
    ctrl = require_controller(controller, WellnessRetreatController)
    count, cadence = ctrl.motor_pulse_settings()
    await ctrl.hold_control(key, count * cadence)


async def _reply_clock(controller: BedController, *, link: _Link) -> None:
    await require_controller(controller, WellnessRetreatController).reply_clock(link)


class WellnessRetreatController(RunningPosition):
    position_frames = frozenset(
        app.frame(app.COMMANDS[action], side)
        for action in ("flat", "zero_g", "reading", "tv", "anti_snore", "demo", "music")
        for side in app.SIDES.values()
    )
    motor_frames = frozenset(
        app.frame(app.COMMANDS[f"{axis}_{direction}"], side)
        for axis in ("head", "feet", "tilt")
        for direction in ("up", "down")
        for side in app.SIDES.values()
    )

    def __init__(self, coordinator: AdjustableBedCoordinator, layout: str, name: str) -> None:
        super().__init__(coordinator)
        self._layout = layout
        self._identity = codec.wellness_identity(name)
        self._side = "both"
        self._link: _Link | None = None
        self._hardware_version: str | None = None
        self._timers: dict[int, int] = {}

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, app.REFRESH_MS

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    def _current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _live(self) -> _Link:
        if self._link is None or not self._current(self._link):
            raise BedNotConnectedError()
        return self._link

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"layout": self._layout, "hardware_version": self._hardware_version}

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.forward_controller_state_update(_SIDE, self._side)
        await session.async_start_notify()
        link = self._live()
        await asyncio.sleep(app.COLOUR_DELAY)
        await self._write(link, self._identity, asyncio.Event(), track=False)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link is not None and self._current(self._link):
            return
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError()
        service = client.services.get_service(codec.SERVICE)
        write = service.get_characteristic(codec.WRITE) if service is not None else None
        notify = service.get_characteristic(codec.NOTIFY) if service is not None else None
        if write is None or notify is None or "notify" not in notify.properties:
            raise failed("wellness_retreat_gatt")
        without_response = "write-without-response" in write.properties
        if not without_response and "write" not in write.properties:
            raise failed("wellness_retreat_gatt")
        # Android's characteristic defaults to a command when it advertises that mode.
        link = _Link(client, write, notify, not without_response)
        self._link = link

        def receive(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if not self._current(link) or sender.handle != link.notify.handle:
                return
            data = bytes(payload)
            self.forward_raw_notification(codec.NOTIFY, data)
            if data[:1] == b"\x8e":
                self._hardware_version = (
                    codec.wellness_hardware_version(data) or self._hardware_version
                )
                queue_clock_reply(
                    self._coordinator,
                    partial(self._current, link),
                    partial(_reply_clock, link=link),
                )
            if len(data) == 22 and (minutes := codec.wellness_timer(data, 0)) is not None:
                self._timers[0] = self._timers[data[14]] = minutes
                self.forward_controller_state_update(
                    MASSAGE_TIMER_MINUTES, self._timers.get(app.SIDES[self._side])
                )

        try:
            await link.client.start_notify(link.notify, receive)
        except BaseException:
            if self._link is link:
                self._link = None
            raise

    async def stop_notify(self) -> None:
        link, self._link = self._link, None
        if link is not None and link.client.is_connected:
            await link.client.stop_notify(link.notify)

    async def async_resume_session(self) -> None:
        await self.start_notify()

    def on_disconnect(self) -> None:
        self._link = None
        self._hardware_version = None
        self._timers.clear()
        self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, None)

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command == self._identity:
            return {"hex": "**REDACTED**", "length": len(command)}
        return super()._format_command_trace_payload(command)

    async def _write(
        self, link: _Link, frame: bytes, event: asyncio.Event, *, track: bool = True
    ) -> None:
        def confirm_link() -> None:
            if not self._current(link):
                raise BedNotConnectedError()

        await self._write_gatt_with_retry(
            codec.WRITE,
            frame,
            cancel_event=event,
            characteristic=link.write,
            expected_client=link.client,
            before_write=confirm_link,
            response=link.response,
            track_command_write=track,
            settle_write=True,
            write_timeout=5,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        event = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        link = self._live()
        for index in range(repeat_count):
            await self._write(link, command, event)
            if index + 1 < repeat_count:
                await cancellable(asyncio.sleep(repeat_delay_ms / 1000), event)

    @property
    def retain_live_controller_offline(self) -> bool:
        return True

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {"side": self._side}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        side = state.get("side")
        self.select_side(side if isinstance(side, str) and side in app.SIDES else "both")

    @property
    def selected_command_target(self) -> str:
        return self._side

    @property
    def _target(self) -> int:
        return app.SIDES[admitted_command_target(self._coordinator) or self._side]

    def select_side(self, side: str) -> None:
        if side not in app.SIDES:
            raise invalid("wellness_retreat_control")
        self._side = side
        self.forward_controller_state_updates(
            _SIDE(side), MASSAGE_TIMER_MINUTES(self._timers.get(app.SIDES[side]))
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                _SIDE,
                _SIDE,
                _SIDE,
                tuple(app.SIDES),
                _side,
                local_select_fn=self.select_side,
                card=CARD_CONTROLLED_SIDE,
            ),
        )

    def _has(self, key: str) -> bool:
        return key not in app.LIMITED_COMMANDS or self._layout in app.LIMITED_COMMANDS[key]

    async def _release(self, link: _Link, side: int, delay_ms: int) -> None:
        await asyncio.sleep(delay_ms / 1000)
        if self._current(link):
            await self._write(
                link, app.frame(app.COMMANDS["stop"], side), asyncio.Event(), track=False
            )
            if (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True

    async def press(self, key: str, *, duration_ms: int | None = None) -> None:
        if key not in app.COMMANDS or not self._has(key):
            raise invalid("wellness_retreat_control")
        link, side = self._live(), self._target
        cancel = self._coordinator.cancel_command
        frame = app.frame(app.COMMANDS[key], side)
        cadence_ms = app.TIMER_MS if key == "massage_timer" else app.REFRESH_MS
        release_ms = app.TIMER_MS if key in ("massage_timer", "light_toggle") else app.RELEASE_MS
        if cancel.is_set():
            note_frame_skipped()
            return
        try:
            if duration_ms is None:
                await self._write(link, frame, cancel)
                return
            loop = asyncio.get_running_loop()
            duration = self.leased_hold_ms(duration_ms)
            for elapsed in range(0, duration, cadence_ms):
                until_release = min(cadence_ms, duration - elapsed)
                tick = loop.time() + until_release / 1000
                await self._write(link, frame, cancel)
                await cancellable(asyncio.sleep(max(0, tick - loop.time())), cancel)
        finally:
            await settled(self._release(link, side, release_ms))

    @property
    def held_control_options(self) -> tuple[str, ...]:
        basic = ("head_up", "head_down", "feet_up", "feet_down")
        return basic + tuple(
            key for key in ("tilt_up", "tilt_down", "massage_timer") if self._has(key)
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        axes = [("back", "head"), ("legs", "feet")]
        if self.has_tilt_support:
            axes.append(("tilt", "tilt"))
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                partial(_motor_button, key=f"{key}_up"),
                partial(_motor_button, key=f"{key}_down"),
                lambda controller: controller.stop_all(),
                scheduler_resource="motor:*",
                hold=ControllerMotorHoldSpec(
                    f"{key}_up",
                    f"{key}_down",
                    press_hold_ms=None,
                    stop_scope="side",
                ),
            )
            for axis, key in axes
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("wellness_retreat_control")
        await self.press(control, duration_ms=duration_ms)

    async def _tap_motor(self, key: str) -> None:
        await self.press(key, duration_ms=self._coordinator.motor_pulse_count * app.REFRESH_MS)

    async def move_head_up(self) -> None:
        await self._tap_motor("head_up")

    async def move_head_down(self) -> None:
        await self._tap_motor("head_down")

    async def move_feet_up(self) -> None:
        await self._tap_motor("feet_up")

    async def move_feet_down(self) -> None:
        await self._tap_motor("feet_down")

    async def move_tilt_up(self) -> None:
        await self._tap_motor("tilt_up")

    async def move_tilt_down(self) -> None:
        await self._tap_motor("tilt_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    def _frame_side(self, frame: bytes) -> int:
        return frame[11] - 1 if frame[11] else BOTH_SIDES

    def _scoped_side(self) -> int:
        return self._target - 1 if self._target else BOTH_SIDES

    async def stop_all(self) -> None:
        link, side = self._live(), self._target
        pending = self._running_sides
        if self._position_may_run and side == 0 and len(pending) == 1:
            side = next(iter(pending)) + 1
        cancel = asyncio.Event()
        await self._press_then_stop(
            partial(self._write, link, app.frame(app.COMMANDS["head_up"], side), cancel),
            partial(self._write, link, app.frame(app.COMMANDS["stop"], side), cancel),
            repeat=True,
            interval_s=app.REFRESH_MS / 1000,
        )

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = move_tilt_stop = stop_all

    @property
    def has_tilt_support(self) -> bool:
        return self._has("tilt_up")

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    supports_preset_reading = supports_preset_zero_g
    supports_massage = supports_preset_zero_g
    supports_lights = supports_light_toggle_control = supports_preset_zero_g
    supports_clock_sync = supports_preset_zero_g

    @property
    def supports_preset_tv(self) -> bool:
        return self._has("tv")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._has("anti_snore")

    async def preset_flat(self) -> None:
        await self.press("flat")

    async def preset_zero_g(self) -> None:
        await self.press("zero_g")

    async def preset_reading(self) -> None:
        await self.press("reading")

    async def preset_tv(self) -> None:
        await self.press("tv")

    async def preset_anti_snore(self) -> None:
        await self.press("anti_snore")

    @property
    def supports_memory_presets(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory preset")

    program_memory = preset_memory

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"preset_{key}" for key in app.POSITIONS[self._layout] if key != "music")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        positions = (
            catalog_button(
                "wellness_retreat_music" if key == "music" else f"preset_{key}",
                f"Position {label}",
                partial(_press, key=key),
                kind=Kind.PRESET,
                invalidates_position=True,
            )
            for key, label in app.POSITIONS[self._layout].items()
        )
        others = (
            catalog_button(
                f"wellness_retreat_{key}",
                label,
                partial(_press, key=key),
                kind=kind,
                invalidates_position=kind is Kind.PRESET,
                hold=ControllerHoldSpec(key) if key == "massage_timer" else None,
            )
            for key, label, kind in (
                ("demo", "Demo", Kind.PRESET),
                ("head_massage", "Head massage", Kind.MASSAGE),
                ("foot_massage", "Foot massage", Kind.MASSAGE),
                ("massage_mode", "Cycle massage mode", Kind.MASSAGE),
                ("massage_timer", "Cycle massage timer", Kind.MASSAGE),
            )
            if self._has(key)
        )
        return unique_buttons((*positions, *others))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            massage_timer_sensor_spec(
                "massage_timer", "massage_timer", MASSAGE_TIMER_MINUTES, card=CARD_MASSAGE_TIMER
            ),
        )

    async def lights_toggle(self) -> None:
        await self.press("light_toggle")

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            ControllerNumberSpec(
                _COLOUR,
                _COLOUR,
                _COLOUR,
                0,
                app.MAX_COLOUR,
                1,
                _colour,
                assumed_state=True,
                card=CARD_LIGHTING,
            ),
        )

    async def set_colour(self, colour: int) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        await cancellable(asyncio.sleep(app.COLOUR_DELAY), cancel)
        with self.sent_state(_COLOUR(colour)):
            await self._write(link, codec.wellness_colour(colour), cancel)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(slots=6, weekdays=True)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        await cancellable(asyncio.sleep(0.1), cancel)
        frame = (
            codec.alarm(
                alarm.slot,
                alarm.hour,
                alarm.minute,
                "2",
                sum(1 << ((day + 1) % 7) for day in alarm.weekdays),
                True,
            )
            if alarm.enabled
            else codec.clear_alarm(alarm.slot)
        )
        await self._write(link, frame, cancel)

    async def reply_clock(self, link: _Link) -> None:
        if not self._current(link):
            return
        await self._write(
            link, codec.local_clock(dt_util.now()), self._coordinator.cancel_command, track=False
        )

    async def sync_clock(self) -> None:
        await self.write_command(codec.local_clock(dt_util.now()))


async def build_controller(ctx: BuildContext) -> BedController:
    layout = ctx.data.get(CONF_PRODUCT_TYPE)
    name = ctx.data.get(CONF_BLE_DEVICE_NAME)
    if not isinstance(layout, str) or layout not in app.LAYOUTS or not isinstance(name, str):
        raise invalid("wellness_retreat_settings")
    try:
        return WellnessRetreatController(ctx.coordinator, layout, name)
    except ValueError as error:
        raise invalid("wellness_retreat_settings") from error
