"""The bed base: motors, presets, settings and its sleep sensor.

A tap in the app starts a motor and the next tap stops it. The app sends nothing
when the finger lifts, the page closes or the link drops, so here every movement
is stopped by whatever ends it. A stop that a lost link left unsent goes out first
on the next one.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.hass_dict import HassKey

from ...codec import mianchong as codec
from ...command_scheduler import CommandKind, current_command_context, note_frame_skipped
from ...const import DOMAIN
from ...errors import BedNotConnectedError, failed, invalid, keyed
from ...execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import mianchong as app
from ...state_keys import AUTOMATIC_LIGHT, massage_intensity
from ..base import require_controller
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from . import state
from .link import Link, MianchongController, ReplyKey

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController

# Operations the bed has not reported as stopped, with the direction byte that started
# them, by address: each link has its own controller.
_OWED_STOPS: Final[HassKey[dict[str, dict[int, int]]]] = HassKey(f"{DOMAIN}_mianchong_owed_stops")
_MODE: Final[ReplyKey] = (codec.CONTROL, app.QUERY)
_LOGGER = logging.getLogger(__name__)
_VIBRATION: Final = massage_intensity("all")


class StopUnconfirmed(HomeAssistantError):
    """The bed got its stop but did not report that it stopped."""

    def __init__(self) -> None:
        message, keywords = keyed("bed_stop_unconfirmed")
        super().__init__(message, **keywords)


def _bed(controller: BedController) -> BedBase:
    return require_controller(controller, BedBase)


class BedBase(MianchongController):
    live_keys = (
        state.ACTIVITY, state.HEART_RATE, state.BREATHING_RATE, state.BED_PRESENCE,
        state.SNORING, state.BODY_MOVEMENT,
    )

    def __init__(self, coordinator: AdjustableBedCoordinator, direction: int) -> None:
        super().__init__(coordinator)
        self._direction = direction
        # A preset that still moves the bed while another command takes its turn.
        self._preset: tuple[int, ...] | None = None
        self._preset_limit = 0.0
        self._preset_seen = False
        # One-tap sleep ran, so its end still has to turn the vibration off.
        self._vibration_due = False
        self._owed = coordinator.hass.data.setdefault(_OWED_STOPS, {}).setdefault(
            coordinator.address.upper(), {}
        )

    # Reports

    def reply_key(self, message: codec.Message) -> ReplyKey:
        if message.command == codec.CONTROL and len(message.payload) > 1:
            return message.command, message.payload[1]
        return message.command, None

    def handle(self, message: codec.Message) -> None:
        if message.command == codec.CONTROL:
            status = codec.base_status(message.payload)
            if status is not None:
                if status.mode == app.SLEEP_PROGRAM:
                    self._vibration_due = True
                self.forward_controller_state_updates(
                    state.ACTIVITY(app.ACTIVITIES.get(status.mode)),
                    state.SLEEP_PROGRAM(status.mode == app.SLEEP_PROGRAM),
                    state.ANTI_SNORE(status.settings.anti_snore),
                    AUTOMATIC_LIGHT(status.settings.night_light),
                    _VIBRATION(status.settings.vibration),
                )
        elif message.command == codec.VITALS:
            if (reading := codec.vitals(message.payload)) is not None:
                self._show_vitals(reading)
        elif message.command == codec.ALARM_READ:
            if (alarms := codec.alarms(message.payload)) is not None:
                self.forward_controller_state_updates(state.ALARMS(len(alarms)))

    def _show_vitals(self, reading: codec.Vitals) -> None:
        known = reading.state != app.SENSOR_UNKNOWN
        in_bed = reading.state != app.SENSOR_OUT_OF_BED if known else None
        self.forward_controller_state_updates(
            state.BED_PRESENCE(in_bed),
            state.BODY_MOVEMENT(reading.state == app.SENSOR_MOVEMENT if known else None),
            state.HEART_RATE(in_bed and reading.heart_rate or None),
            state.BREATHING_RATE(in_bed and reading.breathing_rate or None),
            state.SNORING(reading.snoring == 1 if in_bed else None),
        )

    def _operate(self, operation: int, *, stop: bool = False) -> bytes:
        return codec.operate(self._direction, operation, stop=stop)

    async def _read(
        self, link: Link, *, attempts: int = 1, wait: float = app.REPLY,
        cancel: asyncio.Event | None = None,
    ) -> codec.BaseStatus | None:
        """Ask for the mode. An earlier report never stands in for the answer.

        The bed's own remote or a phone can start a motor at any time.
        """
        reply = await self.ask(
            link, self._operate(app.QUERY), _MODE, attempts=attempts, wait=wait, cancel=cancel
        )
        return codec.base_status(reply.payload) if reply else None

    async def async_refresh_diagnostics(self) -> None:
        link = self.live()
        await self._send_owed(link)
        await self._introduce(link)
        status = await self._read(link)
        if self._preset is not None and status is not None and status.mode not in self._preset:
            # The command that should have followed this preset never ran.
            self._settle()
        await self.guard_preset(link)
        await self.ask(link, codec.frame(codec.VITALS), (codec.VITALS, None))

    async def sync_clock(self) -> None:
        await super().sync_clock()
        await self._finish_preset(self.live())

    async def refresh(self) -> None:
        link = self.live()
        if await self._read(link, attempts=app.STOP_ATTEMPTS) is None:
            if self._coordinator.cancel_command.is_set():
                return
            raise self.silent()
        await self.ask(link, codec.frame(codec.ALARM_READ), (codec.ALARM_READ, None))
        await self._finish_preset(link)

    # Stopping

    @property
    def owes_stop(self) -> bool:
        return bool(self._owed)

    @property
    def requests_connection_recovery(self) -> bool:
        """Reconnect to a bed whose link dropped before its stop was sent."""
        return self.owes_stop

    async def start_link(self, link: Link) -> None:
        await self._send_owed(link)

    async def async_refresh_auth(self) -> None:
        # Runs before every command, so an owed stop goes out first.
        if self._link is not None and self.current(self._link):
            try:
                await self._send_owed(self._link)
            except (BleakError, OSError):
                # Stop goes on, since it can use a new link. Nothing else may start now.
                context = current_command_context()
                if context is None or context.kind is not CommandKind.STOP:
                    raise

    async def stop_keepalive(self) -> None:
        """Leave nothing moving behind. The replies still arrive at this point."""
        await super().stop_keepalive()
        link = self._link
        if link is not None and self.current(link) and not link.stalled:
            self._preset = None
            await self._send_owed(link)

    async def _send_owed(self, link: Link) -> None:
        """Repeat the stops the bed has not confirmed.

        One it still does not confirm stays owed, but must not hold back a connection
        or a command, Stop among them.
        """
        # A preset that is still followed owes nothing yet.
        if self._owed and self._preset is None:
            try:
                await self._halt(link, *self._owed)
            except StopUnconfirmed:
                _LOGGER.debug("The bed has still not confirmed its stop")

    def _stop_frame(self, operation: int) -> bytes:
        """The app's own stop: the motor's release, or the brake for everything else.

        The app turns a second tap into the release frame. That frame has another
        argument than the start, and the app has no frame that does both.
        """
        direction = self._owed.get(operation, self._direction)
        if operation in app.MOTOR_OPERATIONS:
            return codec.operate(direction, operation, stop=True)
        return codec.operate(direction, app.BRAKE)

    def _owe(self, *operations: int) -> None:
        for operation in operations:
            self._owed.setdefault(operation, self._direction)

    def _owes(self, mode: int) -> bool:
        """Whether a reported mode is a movement that still needs its stop."""
        return mode in self._owed or mode == app.RESETTING and app.RESET in self._owed

    async def _halt(self, link: Link, *operations: int, everything: bool = False) -> None:
        """Stop these operations until the bed reports that they, or all, have ended.

        Without that report the stop stays owed, and so does the stop of a movement that
        these should have replaced.
        """
        self._preset = None
        self._owe(*operations)
        fresh = asyncio.Event()
        pending = tuple(operations)
        for _ in range(app.STOP_ATTEMPTS):
            for frame in dict.fromkeys(map(self._stop_frame, pending)):
                await self._write_stop(link, frame)
            status = await self._read(link, cancel=fresh)
            if status is None:
                pending = tuple(self._owed)
                continue
            if status.mode in app.STILL or not everything and not self._owes(status.mode):
                self._settle()
                return
            pending = (status.mode,)
            self._owe(status.mode)
        raise StopUnconfirmed

    async def _end(self, link: Link, *operations: int) -> None:
        """Stop on this link, or at once on a new one, whose startup sends what is owed.

        A working link on which the bed reports that it still moves is kept: a new one
        would not help, so that is an error of its own.
        """
        try:
            self.check(link)
            await self._halt(link, *operations)
            return
        except (BleakError, OSError):
            _LOGGER.debug("Could not stop on this link, reconnecting", exc_info=True)
        await self._reconnect(link)
        if self._owed:
            raise StopUnconfirmed

    async def _reconnect(self, link: Link) -> BedBase:
        """Replace a link that takes no stop with a new one."""
        link.stalled = True
        try:
            controller = _bed(await self.reconnect_to_stop(link.client))
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err
        controller._vibration_due |= self._vibration_due
        return controller

    def _settle(self) -> None:
        """Nothing this controller started is still moving."""
        self._preset = None
        self._owed.clear()

    async def _write_stop(self, link: Link, data: bytes) -> None:
        for left in reversed(range(app.STOP_ATTEMPTS)):
            try:
                await self.send(link, data, cancel=asyncio.Event())
                link.stalled = False
                return
            except (BleakError, TimeoutError) as err:
                # Another try on a link that did not even answer only costs time.
                if isinstance(err, TimeoutError) or not left or not self.current(link):
                    link.stalled = True
                    raise

    async def stop_all(self) -> None:
        link = self.live()
        if not link.stalled:
            try:
                await self._stop_everything(link)
                return
            except (BleakError, OSError):
                _LOGGER.debug("Could not stop on this link, reconnecting", exc_info=True)
        controller = await self._reconnect(link)
        try:
            await controller._stop_everything(controller.live())
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err

    async def _stop_everything(self, link: Link) -> None:
        # What Home Assistant started needs no question first.
        for frame in dict.fromkeys(map(self._stop_frame, self._owed)):
            await self._write_stop(link, frame)
        status = await self._read(link, wait=app.STOP_REPLY, cancel=asyncio.Event())
        if status is None:
            # Any motor may run, and the brake stops none of them.
            running: tuple[int, ...] = (*app.MOTOR_OPERATIONS, app.BRAKE)
        else:
            running = (app.BRAKE if status.mode in app.STILL else status.mode,)
        await self._halt(link, *running, everything=True)
        if self._vibration_due:
            await self._end_vibration(link)

    # Motors

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor, motor,
                lambda c, m=motor: _bed(c).tap(m, True),
                lambda c, m=motor: _bed(c).tap(m, False),
                lambda c: _bed(c).stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{motor}_up", f"{motor}_down", stop_scope="side", press_hold_ms=None
                ),
                timed_move_fn=lambda c, up, ms, m=motor: _bed(c).hold_control(
                    f"{m}_{'up' if up else 'down'}", ms
                ),
            )
            for motor in app.MOTORS
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{motor}_{way}" for motor in app.MOTORS for way in ("up", "down"))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Start a motor once, then stop it when the hold or its link ends."""
        self.validate_hold_control(control, duration_ms)
        motor, _, way = control.rpartition("_")
        operation = app.MOTORS[motor][way == "down"]
        link = self.live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        end: float | None = None
        sent = False

        def submitted() -> None:
            nonlocal end
            end = loop.time() + self.leased_hold_ms(duration_ms) / 1000
            self._owe(operation)

        async def release() -> None:
            if sent:
                await self._end(link, operation)
            elif end is not None or self._preset is not None:
                await self._end(link, *self._owed)

        async with self.releasing(release):
            await self.send(link, self._operate(operation), on_submit=submitted)
            sent = end is not None
            if end is not None:
                endings = [asyncio.ensure_future(event.wait()) for event in (cancel, link.lost)]
                try:
                    await asyncio.wait(
                        endings, timeout=max(0, end - loop.time()),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    for ending in endings:
                        ending.cancel()
                self.check(link)

    async def tap(self, motor: str, up: bool) -> None:
        """Move for the configured movement per tap."""
        count, delay = self.motor_pulse_settings()
        duration = min(max(1, count) * max(1, delay), LATCHED_HOLD_CEILING_MS)
        await self.hold_control(f"{motor}_{'up' if up else 'down'}", duration)

    async def move_back_up(self) -> None:
        await self.tap("back", True)

    async def move_back_down(self) -> None:
        await self.tap("back", False)

    async def move_legs_up(self) -> None:
        await self.tap("legs", True)

    async def move_legs_down(self) -> None:
        await self.tap("legs", False)

    move_head_up, move_head_down = move_back_up, move_back_down
    move_feet_up, move_feet_down = move_legs_up, move_legs_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Presets

    async def _run(self, operation: int, *modes: int) -> None:
        """Send the bed to a preset and follow it, so that anything can stop it."""
        link = self.live()

        def submitted() -> None:
            self._owe(operation)
            self._preset, self._preset_seen = modes or (operation,), False
            self._preset_limit = asyncio.get_running_loop().time() + app.MOVE_LIMIT

        async with self.releasing(lambda: self._leave_preset(link)):
            await self.send(link, self._operate(operation), on_submit=submitted)
            await self._follow(link)

    async def _finish_preset(self, link: Link) -> None:
        """Follow the preset that a setting interrupted."""
        if self._preset is not None:
            async with self.releasing(lambda: self._leave_preset(link)):
                await self._follow(link)

    def _yielded(self) -> bool:
        """Whether the next command takes over the preset.

        As in the app, a setting leaves it running and another movement replaces it.
        """
        scheduler = self._coordinator.command_scheduler
        return scheduler.has_pending and not scheduler.has_pending_stop

    def _overdue(self) -> bool:
        return asyncio.get_running_loop().time() >= self._preset_limit

    @property
    def preset_deadline(self) -> float | None:
        """When a command that has its turn must let a running preset be stopped."""
        return None if self._preset is None else self._preset_limit

    async def guard_preset(self, link: Link) -> None:
        """Keep the limit of a preset while a long command has its turn."""
        if self._preset is not None and self._overdue():
            await self._halt(link, *self._owed)

    async def _leave_preset(self, link: Link) -> None:
        """Stop a preset that ended early. One the bed reached has settled already."""
        if self._preset is not None and (self._overdue() or not self._yielded()):
            await self._end(link, *self._owed)

    async def _follow(self, link: Link) -> None:
        """Watch the reported mode until the bed has reached the preset.

        Returning with the preset still set makes the caller stop it.
        """
        loop = asyncio.get_running_loop()
        patience = loop.time() + app.MOVE_START
        while self._preset is not None and not self._overdue() and not self._yielded():
            status = await self._read(link)
            if self._coordinator.cancel_command.is_set():
                return
            late = loop.time() >= patience
            if status is None:
                if late:
                    return
            elif status.mode in self._preset:
                self._preset_seen, patience = True, loop.time() + app.MOVE_START
            elif self._preset_seen or late:
                if not self._owes(status.mode):
                    self._settle()
                # Otherwise the movement this preset should have replaced still runs.
                return
            if not await self.pause(link, app.MODE_INTERVAL):
                return

    async def preset_flat(self) -> None:
        await self._run(app.RESET, app.RESET, app.RESETTING)

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_zero_g(self) -> None:
        await self._run(app.ZERO_GRAVITY)

    async def entertainment(self) -> None:
        await self._run(app.ENTERTAINMENT)

    async def get_up(self) -> None:
        await self._run(app.GET_UP)

    # Saved position

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1})

    def _check_slot(self, slot: int) -> None:
        if slot != 1:
            raise self.not_supported(f"memory preset {slot}")

    async def preset_memory(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        await self._run(app.SAVED_ANGLE)

    async def program_memory(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        reply = await self.ask(
            self.live(), self._operate(app.SAVE_ANGLE), (codec.CONTROL, app.SAVE_ANGLE), track=True
        )
        if self._coordinator.cancel_command.is_set():
            return
        if reply is None or len(reply.payload) < 3 or reply.payload[2] & 0x0F != 1:
            raise failed("mianchong_not_saved", device_name=self._coordinator.name)

    # Settings. One byte holds all three, so each change starts from a fresh report.

    async def _configure(self, change: Callable[[codec.Settings], codec.Settings]) -> None:
        link = self.live()
        status = await self._read(link, attempts=app.STOP_ATTEMPTS)
        if status is None:
            note_frame_skipped()
            if self._coordinator.cancel_command.is_set():
                return
            raise self.silent()
        await self.send(link, codec.configure(self._direction, change(status.settings)))
        await self._read(link)
        await self._finish_preset(link)

    async def set_anti_snore(self, on: bool) -> None:
        await self._configure(lambda settings: replace(settings, anti_snore=on))

    @property
    def supports_automatic_light(self) -> bool:
        return True

    async def set_automatic_light(self, enabled: bool) -> None:
        await self._configure(lambda settings: replace(settings, night_light=enabled))

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["all"]

    @property
    def massage_intensity_max(self) -> int:
        return 3

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone != "all" or level not in range(4):
            raise invalid("value_out_of_range", min=0, max=3, step=1)
        await self._configure(lambda settings: replace(settings, vibration=level))

    async def massage_off(self) -> None:
        await self.set_massage_intensity("all", 0)

    # One-tap sleep

    async def set_sleep_program(self, on: bool) -> None:
        link = self.live()
        if on:
            def submitted() -> None:
                # Stop then ends the whole program, even without a report of it.
                self._vibration_due = True

            async with self.releasing(lambda: self._leave_preset(link)):
                await self.send(link, self._operate(app.SLEEP_PROGRAM), on_submit=submitted)
                status = await self._read(link, attempts=app.STOP_ATTEMPTS)
                if status is not None and not self._owes(status.mode):
                    self._settle()
            return
        status = await self._read(link, attempts=app.STOP_ATTEMPTS)
        if self._coordinator.cancel_command.is_set() or (
            status is not None and status.mode != app.SLEEP_PROGRAM
        ):
            note_frame_skipped()
            return
        # A bed that does not answer gets the brake too. The missing answer is then reported.
        await self.send(link, self._operate(app.BRAKE))
        await self._end_vibration(link)

    async def _end_vibration(self, link: Link) -> None:
        """The app ends the program with the brake and then the vibration."""
        await asyncio.sleep(app.SLEEP_OFF_DELAY)
        fresh = asyncio.Event()
        status = await self._read(link, attempts=app.STOP_ATTEMPTS, cancel=fresh)
        if status is None:
            raise StopUnconfirmed
        settings = replace(status.settings, vibration=0)
        await self.send(link, codec.configure(self._direction, settings), cancel=fresh)
        self._vibration_due = False
        await self._read(link, cancel=fresh)

    # Entities

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons((
            catalog_button(
                "mianchong_entertainment", "Entertainment", lambda c: _bed(c).entertainment(),
                kind=Kind.PRESET,
            ),
            catalog_button(
                "mianchong_get_up", "Get-up assist", lambda c: _bed(c).get_up(), kind=Kind.PRESET
            ),
            save_button(
                "program_memory_1", "Save memory 1", lambda c: c.program_memory(1),
                confirmed_press_fn=lambda c: c.program_memory_confirmed(1),
                requires_confirmation=True, enforce_confirmation=True, cancel_movement=False,
            ),
            ControllerButtonSpec(
                "mianchong_refresh", "Refresh bed status", lambda c: _bed(c).refresh(),
                translation_key="mianchong_refresh", diagnostic=True, inspection=True,
                cancel_movement=False,
            ),
        ))

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                state.ANTI_SNORE, state.ANTI_SNORE, lambda c, on: _bed(c).set_anti_snore(on),
                state.ANTI_SNORE, icon="mdi:sleep-off", cancel_running=False,
            ),
            ControllerSwitchSpec(
                state.SLEEP_PROGRAM, state.SLEEP_PROGRAM,
                lambda c, on: _bed(c).set_sleep_program(on),
                state.SLEEP_PROGRAM, icon="mdi:power-sleep",
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                state.ACTIVITY, state.ACTIVITY, state.ACTIVITY, "mdi:bed-outline",
                entity_registry_enabled_default=True, entity_category=None,
            ),
            sleep_rate_sensor_spec("heart_rate", state.HEART_RATE, state.HEART_RATE),
            sleep_rate_sensor_spec("breathing_rate", state.BREATHING_RATE, state.BREATHING_RATE),
            ControllerStateSensorSpec(state.ALARMS, state.ALARMS, state.ALARMS, "mdi:alarm"),
            firmware_sensor(),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            sleep_flag_binary_sensor_spec("bed_presence", state.BED_PRESENCE, state.BED_PRESENCE),
            sleep_flag_binary_sensor_spec("snoring", state.SNORING, state.SNORING),
            sleep_flag_binary_sensor_spec("body_movement", state.BODY_MOVEMENT, state.BODY_MOVEMENT),
        )


def firmware_sensor() -> ControllerStateSensorSpec:
    return ControllerStateSensorSpec(
        state.FIRMWARE, state.FIRMWARE, state.FIRMWARE, "mdi:chip"
    )
