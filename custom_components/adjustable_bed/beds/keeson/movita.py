"""Movita AI-1000 controls and session-bound release and readback."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final, cast

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE
from ...codec import keeson as codec
from ...command_scheduler import (
    CommandContext,
    admit_frame,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError
from ...profiles import movita as app
from ...profiles.keeson import KeesonCommands as K
from ...profiles.keeson import Preset
from ...state_keys import MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES, massage_intensity
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .controller import KeesonController, _wait_unless_cancelled

if TYPE_CHECKING:
    from ...controller_state import StateUpdate
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..lifecycle import ControllerSession


WRITE_TIMEOUT: Final = 3.0
ALARM_ENABLED: Final = StateKey[bool]("movita_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("movita_alarm_time")
ALARM_DAYS: Final = StateKey[tuple[str, ...]]("weekdays")
ALARM_REPEAT: Final = StateKey[bool]("repeat")
ALARM_WAKE: Final = StateKey[str | None]("wake_action")
WAKE_ACTION_NAMES: Final = {value: action for action, value in app.WAKE_ACTIONS.items()}
MASSAGE_MODE: Final = StateKey[str | None]("movita_massage_mode")
MASSAGE_LEVEL: Final = massage_intensity("all")
PRESET_LABELS: Final[dict[Preset, str]] = {
    "flat": "Flat",
    "zero_g": "Zero gravity",
    "anti_snore": "Anti-snore",
    "lounge": "Lounge",
    "tv": "TV position",
}


class _SessionChanged(ConnectionError):
    """The original BLE endpoint was lost before dispatch."""


@dataclass(slots=True)
class _Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    decoder: codec.MovitaReplyDecoder = field(default_factory=codec.MovitaReplyDecoder)
    subscription: object | None = None
    alarm: _AlarmQuery | None = None
    massage_report_generation: int = 0


@dataclass(frozen=True, slots=True)
class _AlarmQuery:
    expected: codec.MovitaAlarm | None
    reply: asyncio.Event = field(default_factory=asyncio.Event)

    def matches(self, actual: codec.MovitaAlarm) -> bool:
        if self.expected is None:
            return True
        return actual == self.expected if self.expected.days else actual.days == 0


class MovitaController(KeesonController):
    def __init__(self, coordinator: AdjustableBedCoordinator, *, layout: str) -> None:
        super().__init__(coordinator, variant="base")
        self.profile = app.for_layout(layout)
        self._link: _Link | None = None

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return True

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        raise self.not_supported("timed movement")

    def motor_pulse_settings(self) -> tuple[int, int]:
        return (1, 0)

    async def _step(self, word: int) -> None:
        raise self.not_supported("massage")

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def async_discover_capabilities(self) -> None:
        self._link = None
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Movita is disconnected")
        self._link = _Link(client, *app.resolve_roles(client.services))

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({codec.TRANSPORTS["base"].notify_uuid})

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._connection()
        if link.subscription is not None:
            return
        token = object()
        link.subscription = token

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._current(link) and link.subscription is token:
                self._receive(link, bytes(data))

        try:
            try:
                await link.client.start_notify(link.notify, receive)
            except BleakError:
                await asyncio.sleep(app.NOTIFY_RETRY_S)
                if not self._current(link) or link.subscription is not token:
                    raise _SessionChanged("Movita BLE session changed") from None
                await link.client.start_notify(link.notify, receive)
        except Exception, asyncio.CancelledError:
            if link.subscription is token:
                link.subscription = None
            raise

    async def stop_notify(self) -> None:
        link = self._link
        if link is not None and self._current(link) and link.subscription is not None:
            link.subscription = None
            link.decoder = codec.MovitaReplyDecoder()
            await link.client.stop_notify(link.notify)

    def on_disconnect(self) -> None:
        if self._link is not None and self._link.alarm is not None:
            self._link.alarm.reply.set()
        self._link = None
        super().on_disconnect()

    async def async_after_connect(self, session: ControllerSession) -> None:
        await self._write_clock(asyncio.Event())

    def _receive(self, link: _Link, data: bytes) -> None:
        self.forward_raw_notification(link.notify.uuid, data)
        reply = link.decoder.receive(data)
        if isinstance(reply, codec.MovitaAlarm):
            # Off replies can carry ignored time bytes. Active replies must be usable.
            if reply.days and (reply.hour > 23 or reply.minute > 59):
                return
            self.forward_controller_state_updates(
                ALARM_ENABLED(bool(reply.days)),
                ALARM_TIME(f"{reply.hour:02d}:{reply.minute:02d}" if reply.days else None),
                ALARM_DAYS(
                    tuple(
                        name
                        for index, name in enumerate(WEEKDAYS)
                        if reply.days & (1 << ((index + 1) % 7))
                    )
                ),
                ALARM_REPEAT(bool(reply.days & 0x80)),
                ALARM_WAKE(WAKE_ACTION_NAMES.get(reply.wake) if reply.days else None),
            )
            if link.alarm is not None and link.alarm.matches(reply):
                link.alarm.reply.set()
        elif isinstance(reply, codec.MovitaMassage):
            link.massage_report_generation += 1
            timer = reply.timer if 1 <= reply.timer <= 3 else 0
            mode = str(reply.mode)
            self.forward_controller_state_updates(
                MASSAGE_ACTIVE(bool(timer)),
                MASSAGE_TIMER_MINUTES(timer * 10),
                MASSAGE_LEVEL(reply.intensity if 1 <= reply.intensity <= 3 else None),
                MASSAGE_MODE(mode if mode in app.MASSAGE_MODES else None),
            )

    def _current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _connection(self) -> _Link:
        link = self._link
        if link is None or not self._current(link):
            raise _SessionChanged("Movita BLE session changed")
        return link

    async def _write(
        self,
        link: _Link,
        command: bytes,
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        async with self._ble_lock:
            if cancel.is_set():
                note_frame_skipped()
                return
            if not self._current(link):
                raise _SessionChanged("Movita BLE session changed")
            admit_frame(cancel)
            self._record_command_trace(
                link.write.uuid, command, response=False, characteristic=link.write
            )
            if on_submit is not None:
                on_submit()
            self._frame_submitted(command)
            async with asyncio.timeout(WRITE_TIMEOUT):
                await link.client.write_gatt_char(link.write, command, response=False)
            self._frame_written(command)
            note_frame_written(cancel)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        cancel = self._coordinator.cancel_command if cancel_event is None else cancel_event
        await self._write(self._connection(), command, cancel)

    async def _release(self, link: _Link, *, on_submit: Callable[[], None] | None = None) -> None:
        await self._write(
            link, self._build_command(codec.RELEASE), asyncio.Event(), on_submit=on_submit
        )

    def capture_stop(self) -> Callable[[], Awaitable[None]]:
        """Bind an explicit STOP to the write endpoint present at admission."""
        link = self._link

        async def stop() -> None:
            if link is None or not self._current(link):
                raise BedNotConnectedError
            try:
                await self._end_position(
                    lambda: settled(self._release(link)),
                    lambda frame: self._write(link, frame, asyncio.Event()),
                )
            except _SessionChanged as err:
                raise BedNotConnectedError from err

        return stop

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if (motor == "tilt" and not self.has_tilt_support) or (
            motor == "lumbar" and not self.has_lumbar_support
        ):
            raise self.not_supported(motor)
        if direction is None:
            await self.stop_all()
            return
        await self._gesture(app.MOTORS[motor][0 if direction else 1])

    async def _move_back_legs(self, direction: bool | None) -> None:
        await self._move_motor("back_legs", direction)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        combined = MotorControlSpec(
            key="back_legs",
            translation_key="back_legs",
            open_fn=lambda ctrl: cast(MovitaController, ctrl).move_back_legs_up(),
            close_fn=lambda ctrl: cast(MovitaController, ctrl).move_back_legs_down(),
            stop_fn=lambda ctrl: ctrl.stop_all(),
            scheduler_resource="motor:*",
        )
        return tuple(
            replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side", press_hold_ms=None
                ),
            )
            for spec in (*super().motor_control_specs, combined)
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(key for key in app.HELD if self.execution.hold_for(key))

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        await self._gesture(app.HELD[control], self.leased_hold_ms(duration_ms))

    async def _preset(self, preset: Preset) -> None:
        await self._gesture(app.PRESETS[preset])

    async def preset_memory(self, memory_num: int) -> None:
        await self.recall_memory(memory_num, hold_ms=0)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        self.validate_memory_recall(slot)
        await self._gesture(app.MEMORY, hold_ms)

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    async def program_memory(self, memory_num: int) -> None:
        await self.recall_memory(memory_num, hold_ms=app.SAVE_HOLD_MS)

    async def lights_toggle(self) -> None:
        await self._gesture(app.LIGHT)

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"preset_{key}" for key in (*app.PRESETS, "memory_1"))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons(
            (
                *(
                    catalog_button(
                        f"preset_{preset}",
                        label,
                        _preset_action(preset),
                        hold=ControllerHoldSpec(preset),
                        invalidates_position=True,
                    )
                    for preset, label in PRESET_LABELS.items()
                ),
                catalog_button(
                    "preset_memory_1",
                    "Memory 1",
                    lambda ctrl: ctrl.preset_memory(1),
                    hold=ControllerHoldSpec("memory_1"),
                    invalidates_position=True,
                )
                if self.supports_memory_presets
                else None,
                *(
                    save_button(
                        f"movita_save_{preset}",
                        f"Save {label}",
                        _preset_action(preset, save=True),
                        invalidates_position=True,
                    )
                    for preset, label in PRESET_LABELS.items()
                    if preset != "flat"
                ),
                catalog_button(
                    "movita_reset_presets",
                    "Reset presets",
                    lambda ctrl: cast(MovitaController, ctrl)._gesture(app.RESET, app.SAVE_HOLD_MS),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    invalidates_position=True,
                ),
                catalog_button(
                    "movita_refresh_alarm",
                    "Refresh bed alarm",
                    lambda ctrl: cast(MovitaController, ctrl).refresh_alarm(),
                    diagnostic=True,
                    cancel_movement=False,
                ),
                catalog_button(
                    "movita_refresh_massage",
                    "Refresh massage status",
                    lambda ctrl: cast(MovitaController, ctrl).refresh_massage(),
                    diagnostic=True,
                    cancel_movement=False,
                ),
            )
        )

    async def _gesture(self, word: int, duration_ms: int = 0) -> None:
        link = self._connection()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        submitted = False
        release_submitted_to_ble = False
        release_error: Exception | asyncio.CancelledError | None = None

        def mark_release_submitted() -> None:
            nonlocal release_submitted_to_ble
            release_submitted_to_ble = True

        async def release_submitted() -> None:
            nonlocal release_error
            # An interrupted write may already have reached the receiver.
            if release_submitted_to_ble:
                if release_error is not None:
                    raise release_error
                return
            if submitted:
                try:
                    await self._release(link, on_submit=mark_release_submitted)
                except (Exception, asyncio.CancelledError) as err:
                    release_error = err
                    raise
                if context is not None:
                    context.cleanup_stop_sent = True

        async def stop_on_original(_operation: CommandContext) -> None:
            try:
                await release_submitted()
            except _SessionChanged as err:
                raise BedNotConnectedError from err

        def mark_submitted() -> None:
            # A timeout can leave delivery uncertain once Bleak owns the write.
            nonlocal submitted
            submitted = True
            if context is not None:
                context.cleanup_stop_sent = False
                context.paired_abort_stop = stop_on_original

        command = self._build_command(word)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000
        interval = app.REFRESH_MS / 1000
        save_ms = app.SAVE_HOLD_MS if word in self._position_words else None
        async with self.releasing(release_submitted):
            with self._save_hold(save_ms):
                for _ in range(0, max(1, duration_ms), app.REFRESH_MS):
                    next_tick = loop.time() + interval
                    await settled(self._write(link, command, cancel, on_submit=mark_submitted))
                    await _wait_unless_cancelled(cancel, min(next_tick, deadline) - loop.time())
                    if cancel.is_set() or loop.time() >= deadline:
                        return
                await _wait_unless_cancelled(cancel, deadline - loop.time())

    async def stop_all(self) -> None:
        await self.capture_stop()()

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_toggle_control(self) -> bool:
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

    def massage_intensity_min(self, zone: str) -> int:
        return 1

    async def massage_toggle(self) -> None:
        await self.write_command(self._build_command(app.MASSAGE_TOGGLE))

    async def _send_massage_setting(self, command: bytes, update: StateUpdate) -> None:
        link = self._connection()
        generation = link.massage_report_generation
        with self.sent_state(
            update,
            is_current=lambda: self._current(link) and link.massage_report_generation == generation,
        ):
            await self._write(link, command, self._coordinator.cancel_command)

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone != "all" or level not in app.MASSAGE_INTENSITIES:
            raise self.not_supported(f"massage intensity {zone} {level}")
        await self._send_massage_setting(
            self._build_command(app.MASSAGE_INTENSITIES[level]), MASSAGE_LEVEL(level)
        )

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.MASSAGE_TIMERS)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in app.MASSAGE_TIMERS:
            raise self.not_supported(f"massage timer {minutes}")
        await self._send_massage_setting(
            app.massage_option(K.MASSAGE_TIMER_STEP, app.MASSAGE_TIMERS[minutes]),
            MASSAGE_TIMER_MINUTES(minutes),
        )

    async def set_massage_mode(self, mode: str) -> None:
        if mode not in app.MASSAGE_MODES:
            raise self.not_supported(f"massage mode {mode}")
        await self._send_massage_setting(
            app.massage_option(K.MASSAGE_WAVE_STEP, app.MASSAGE_MODES[mode]), MASSAGE_MODE(mode)
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                "movita_massage_mode",
                "movita_massage_mode",
                MASSAGE_MODE,
                tuple(app.MASSAGE_MODES),
                lambda ctrl, mode: cast(MovitaController, ctrl).set_massage_mode(mode),
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "movita_massage_active",
                "movita_massage_active",
                MASSAGE_ACTIVE,
                "mdi:vibrate",
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
            ControllerStateBinarySensorSpec(
                "movita_alarm_enabled",
                "movita_alarm_enabled",
                ALARM_ENABLED,
                "mdi:alarm",
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "movita_alarm_time",
                "movita_alarm_time",
                ALARM_TIME,
                "mdi:alarm",
                attribute_keys=(ALARM_DAYS, ALARM_REPEAT, ALARM_WAKE),
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )

    async def refresh_massage(self) -> None:
        link = self._connection()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        for attempt in range(3):
            if cancel.is_set():
                note_frame_skipped()
                return
            next_tick = loop.time() + app.REFRESH_MS / 1000
            await self._write(link, app.MASSAGE_QUERY, cancel)
            if attempt < 2:
                await _wait_unless_cancelled(cancel, next_tick - loop.time())

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._write_clock(self._coordinator.cancel_command)

    async def _write_clock(self, cancel: asyncio.Event) -> None:
        link = self._connection()
        loop = asyncio.get_running_loop()
        next_tick = loop.time() + app.CLOCK_REPEAT_S
        frame = codec.clock(dt_util.now())
        await self._write(link, frame, cancel)
        await _wait_unless_cancelled(cancel, next_tick - loop.time())
        await self._write(link, frame, cancel)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            weekdays=True, wake_actions=tuple(app.WAKE_ACTIONS), time_to_turn_off=True
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._connection()
        cancel = self._coordinator.cancel_command
        expected = codec.MovitaAlarm(
            alarm.hour,
            alarm.minute,
            app.alarm_days(alarm.reference_time, alarm.hour, alarm.minute, alarm.weekdays)
            if alarm.enabled
            else 0,
            app.WAKE_ACTIONS[alarm.wake_action],
        )
        await self._write(link, expected.encode(), cancel)
        await _wait_unless_cancelled(cancel, app.ALARM_SETTLE_S)
        if not cancel.is_set():
            await self._query_alarm(link, cancel, expected)

    async def refresh_alarm(self) -> None:
        await self._query_alarm(self._connection(), self._coordinator.cancel_command, None)

    async def _query_alarm(
        self, link: _Link, cancel: asyncio.Event, expected: codec.MovitaAlarm | None
    ) -> None:
        query = _AlarmQuery(expected)

        def arm() -> None:
            link.alarm = query

        try:
            # The app repeats until a callback arrives. Bound the retry within HA's command lane.
            for _ in range(2):
                await self._write(link, codec.MOVITA_ALARM_QUERY, cancel, on_submit=arm)
                if cancel.is_set():
                    return
                with suppress(TimeoutError):
                    await cancellable(
                        asyncio.wait_for(query.reply.wait(), app.ALARM_REPLY_S), cancel
                    )
                    if not self._current(link):
                        raise _SessionChanged("Movita BLE session changed")
                    return
            raise TimeoutError("Movita alarm did not report the requested state")
        finally:
            if link.alarm is query:
                link.alarm = None


def _preset_action(preset: Preset, *, save: bool = False) -> MotorCommandCallable:
    async def run(controller: BedController) -> None:
        await cast(MovitaController, controller)._gesture(
            app.PRESETS[preset], app.SAVE_HOLD_MS if save else 0
        )

    return run


async def build_controller(ctx: BuildContext) -> MovitaController:
    return MovitaController(ctx.coordinator, layout=ctx.variant or "")
