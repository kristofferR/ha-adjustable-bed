"""BANVILLE direct Bluetooth controls for a single physical receiver."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..codec import banville as wire
from ..codec import okin_nframe, xiaobao
from ..command_scheduler import copy_context_without_command, note_frame_skipped
from ..controller_state import StateUpdate
from ..errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import banville as app
from ..profiles.harlequin import OKIN_STOP_WORD
from ..state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    StateKey,
    massage_intensity,
)
from .base import BedController, require_controller
from .cancellation import cancellable
from .catalog_buttons import massage_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from .okin_uart import Link, OkinUartController, _wait

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession


ALARM_TIME: Final = StateKey[str | None]("banville_alarm_time")
ALARM_ENABLED: Final = StateKey[bool]("banville_alarm_enabled")
_LOGGER = logging.getLogger(__name__)
_ALARM: Final = AlarmCapability(
    wake_actions=tuple(wire.WAKE_ACTIONS),
    confirm_actions=frozenset({"memory_1", "memory_2"}),
    gentle_wake=True,
)
_POSITION_ALARM: Final = replace(_ALARM, wake_actions=("memory_1", "memory_2"))
_GATT_ERROR: Final = "banville_receiver_mismatch"
_MASSAGE_LABELS: Final[dict[wire.MassageAction, str]] = {
    "timer": "Cycle massage timer",
    "pattern": "Cycle massage pattern",
    "foot": "Increase foot massage",
    "head": "Increase head massage",
}


async def _tap_motor(controller: BedController, control: str) -> None:
    await require_controller(controller, BanvilleController)._tap(control)


async def _time_motor(controller: BedController, up: bool, ms: int, axis: str) -> None:
    await controller.hold_control(f"{axis}_{'up' if up else 'down'}", ms)


class BanvilleController(OkinUartController):
    """Route exact gestures and replies through a validated Nordic UART session."""

    gatt_error_key = _GATT_ERROR
    refresh_ms = app.REFRESH_MS
    release_ms = 0
    stop_repeat_ms = app.RELEASE_MS
    allow_failed_stop_repeat = True
    settle_writes = require_subscription_for_writes = require_movement_write = True
    respect_lease_deadline = pace_from_submission = True
    write_timeout = 1.0

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.Profile
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self.driver = profile.driver
        self.stop_frame = wire.movement(self.driver, 0)
        if self.driver == "p2":
            self.interrupt_frame = xiaobao.STOP
        self._directions = {
            f"{axis}_{direction}": index + offset
            for axis, index in profile.axes
            for offset, direction in enumerate(("up", "down"))
        }
        self.position_frames = frozenset(wire.preset(self.driver, preset) for preset in wire.PRESETS)
        if self.driver == "p1":
            self.tap_frame = okin_nframe.frame40(OKIN_STOP_WORD)
            motor_indices = self._directions.values()
        else:
            motor_indices = range(1, len(wire.P2_MOTOR_KEYS))
        self.motor_frames = frozenset(wire.movement(self.driver, index) for index in motor_indices)
        self._updates = asyncio.Event()
        self._light_mode = wire.LIGHT_NORMAL
        self._light: wire.LightReport | None = None
        self._massage: wire.MassageReport | None = None
        self._alarm: wire.AlarmReport | None = None
        self._mfp_pending: dict[int, None] = {}
        self._mfp_attempted: set[int] = set()
        self._mfp_task: asyncio.Task[None] | None = None
        self._startup_complete = False
        self._status: dict[str, int] = {}

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*self._directions, *(wire.PRESETS if self.driver == "p1" else ()))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 0 < duration_ms <= HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=HOLD_CEILING_MS)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        index = self._directions.get(control)
        frame = wire.movement(self.driver, index) if index is not None else wire.preset(self.driver, control)
        await self._held(frame, duration_ms)

    async def _tap(self, control: str) -> None:
        count, _ = self.motor_pulse_settings()
        await self.hold_control(control, min(count * self.refresh_ms, HOLD_CEILING_MS))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis, axis,
                partial(_tap_motor, control=f"{axis}_up"),
                partial(_tap_motor, control=f"{axis}_down"),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up", f"{axis}_down", stop_scope="side", press_hold_ms=None,
                ),
                timed_move_fn=partial(_time_motor, axis=axis),
            )
            for axis, _ in self.profile.axes
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    async def move_head_up(self) -> None:
        await self._tap("both_heads_up" if self.profile.motors == 5 else "head_up")

    async def move_head_down(self) -> None:
        await self._tap("both_heads_down" if self.profile.motors == 5 else "head_down")

    async def move_feet_up(self) -> None:
        await self._tap("feet_up")

    async def move_feet_down(self) -> None:
        await self._tap("feet_down")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_back_stop = move_legs_stop = move_feet_stop = move_head_stop
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_programming(self) -> bool:
        return self.driver == "p2"

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self.supports_memory_programming

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset((1, 2)) if self.supports_memory_programming else frozenset()

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        preset = key.removeprefix("preset_")
        if self.driver == "p1" and preset in wire.PRESETS:
            return ControllerHoldSpec(preset)
        return None

    async def _recall(self, preset: str) -> None:
        if self.driver == "p1":
            await self.hold_control(preset, app.PRESET_HOLD_MS)
        else:
            await self.write_command(wire.preset(self.driver, preset))

    async def preset_flat(self) -> None:
        await self._recall("flat")

    async def preset_zero_g(self) -> None:
        await self._recall("zero_g")

    async def preset_tv(self) -> None:
        await self._recall("tv")

    async def preset_anti_snore(self) -> None:
        await self._recall("anti_snore")

    def _memory_key(self, slot: int) -> str:
        if slot not in (1, 2):
            raise self.not_supported("this memory position")
        return f"memory_{slot}"

    async def preset_memory(self, memory_num: int) -> None:
        await self._recall(self._memory_key(memory_num))

    async def _save(self, preset: str) -> None:
        if not self.supports_memory_programming:
            raise NotImplementedError
        await self.write_command(wire.preset(self.driver, preset, save=True))

    async def program_memory(self, memory_num: int) -> None:
        if self.supports_memory_programming:
            raise invalid("button_confirmation_required")
        await self.program_memory_confirmed(memory_num)

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self._save(self._memory_key(memory_num))

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        return self._on_notification

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._startup_complete = False
        if self._mfp_task is not None:
            self._mfp_task.cancel()
            self._mfp_task = None
        self._mfp_pending.clear()
        self._mfp_attempted.clear()
        self._light_mode = wire.LIGHT_NORMAL
        self._light = self._massage = self._alarm = None
        self._status.clear()
        self._updates.set()

    def _on_notification(self, data: bytes) -> None:
        report = wire.parse_alarm(self.driver, data, dt_util.now())
        if report is not None:
            self._alarm = report
            time = (
                f"{report.hour:02}:{report.minute:02}"
                if report.is_enabled and report.hour < 24 and report.minute < 60 else None
            )
            self.forward_controller_state_updates(ALARM_ENABLED(report.is_enabled), ALARM_TIME(time))
        elif self.driver == "p2":
            if (mfp := wire.parse_mfp(data)) is not None:
                if mfp.light_mode is not None:
                    self._light_mode = mfp.light_mode
                index = mfp.retry_index
                if index is not None and index not in self._mfp_attempted:
                    self._mfp_pending[index] = None
                    if self._startup_complete:
                        self._schedule_mfp_retries(self._live())
            elif self.supports_lights and (light := wire.parse_light(data, self._light_mode)) is not None:
                self._light_mode = light.mode
                self._light = light
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(light.on))
        if self.supports_massage:
            parse_massage = wire.parse_massage_p1 if self.driver == "p1" else wire.parse_massage_p2
            if (massage := parse_massage(data)) is not None:
                self._massage = massage
                self.forward_controller_state_updates(
                    massage_intensity("head")(massage.head),
                    massage_intensity("foot")(massage.foot),
                    MASSAGE_PATTERN(massage.pattern),
                    MASSAGE_TIMER_MINUTES(massage.timer_minutes),
                    MASSAGE_ACTIVE(massage.active),
                )
        if status := wire.state_observers(self.driver, data):
            self._status = status
        self._updates.set()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "driver": self.driver,
            "layout": self.profile.motors,
            "status": self._status,
            "alarm": asdict(self._alarm) if self._alarm is not None else None,
        }

    async def _write_mfp_retry(self, link: Link, cancel: asyncio.Event) -> None:
        if not self._mfp_pending:
            return
        index = next(iter(self._mfp_pending))
        self._mfp_pending.pop(index)
        self._mfp_attempted.add(index)
        await self._write_optional_query(link, wire.check_mfp(index), cancel)

    def _schedule_mfp_retries(self, link: Link) -> None:
        if not self._mfp_pending or self._mfp_task is not None:
            return
        self._mfp_task = copy_context_without_command().run(
            lambda: self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, self._run_mfp_retries(link), "BANVILLE feature query",
                eager_start=False,
            )
        )

    async def _run_mfp_retries(self, link: Link) -> None:
        cancel = asyncio.Event()

        async def retry(controller: BedController) -> None:
            if controller is self and self._is_current(link):
                await self._write_mfp_retry(link, cancel)
            else:
                cancel.set()

        try:
            # Take the coordinator's command lock one write at a time. The
            # connection guard forbids reopening the link for a stale reply.
            while self._mfp_pending and self._is_current(link) and not cancel.is_set():
                await self._coordinator.async_execute_controller_query(
                    retry, run_if=lambda: self._is_current(link),
                    skip_disconnect=True, preserve_idle_deadline=True, preemptible=False,
                )
        except (BleakError, ConnectionError, TimeoutError) as err:
            _LOGGER.debug("BANVILLE feature query stopped: %s", err)
        finally:
            if self._mfp_task is asyncio.current_task():
                self._mfp_task = None

    async def _write_optional_query(self, link: Link, frame: bytes, cancel: asyncio.Event) -> None:
        try:
            await self._write(link, frame, cancel, track=False)
        except (BleakError, ConnectionError, TimeoutError) as err:
            _LOGGER.debug("BANVILLE status query failed: %s", err)

    async def _startup(self, link: Link) -> None:
        cancel = asyncio.Event()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + app.QUERY_DELAY_MS / 1000
        if self.driver == "p2":
            await self._write(link, wire.check_mfp(), cancel, track=False)
        while (remaining := deadline - loop.time()) > 0:
            if self._mfp_pending:
                await self._write_mfp_retry(link, cancel)
                continue
            self._updates.clear()
            try:
                async with asyncio.timeout(remaining):
                    await self._updates.wait()
            except TimeoutError:
                break
        await self._write(link, wire.clock(self.driver, dt_util.now()), cancel, track=False)
        await self._write_optional_query(link, wire.check_alarm(self.driver), cancel)
        if self.supports_massage:
            await self._refresh_massage(link, cancel)
        self._startup_complete = self._is_current(link)
        if self._startup_complete:
            self._schedule_mfp_retries(link)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await self._startup(self._live())

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(wire.clock(self.driver, dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return _ALARM if self.profile.supports_massage_alarm else _POSITION_ALARM

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        frame = wire.alarm(
            self.driver, enabled=alarm.enabled, wake=alarm.wake_action if alarm.enabled else "memory_1",
            hour=alarm.hour, minute=alarm.minute, soft=alarm.gentle_wake,
        )
        await self._write(link, frame, cancel)
        if not await _wait(cancel, app.QUERY_DELAY_MS / 1000):
            await self._write(link, wire.check_alarm(self.driver), cancel, track=False)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        alarm = (
            ControllerStateSensorSpec(
                "banville_alarm_time", "banville_alarm_time", ALARM_TIME, "mdi:alarm",
                attribute_keys=(ALARM_ENABLED,), entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )
        if not self.supports_massage:
            return alarm
        return (*alarm, ControllerStateSensorSpec(
            "banville_massage_pattern", "banville_massage_pattern", MASSAGE_PATTERN,
            "mdi:waves", entity_registry_enabled_default=True, entity_category=None,
        ))

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self.supports_massage:
            return ()
        return (ControllerStateBinarySensorSpec(
            "banville_massage_active", "banville_massage_active", MASSAGE_ACTIVE,
            "mdi:vibrate", entity_registry_enabled_default=True, entity_category=None,
        ),)

    async def _request[Report](
        self, link: Link, query: bytes, reply: Callable[[], Report | None],
        cancel: asyncio.Event,
    ) -> Report:
        await self._write(link, query, cancel, track=False)

        async def receive() -> Report:
            while (report := reply()) is None:
                self._updates.clear()
                await self._updates.wait()
                self._live(link)
            return report

        try:
            async with asyncio.timeout(1):
                return await cancellable(receive(), cancel)
        except TimeoutError as error:
            raise BedCommandTimedOutError() from error

    @property
    def supports_lights(self) -> bool:
        return self.profile.has_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights and self.driver == "p2"

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_light_state_feedback

    @property
    def supports_under_bed_lights(self) -> bool:
        return self.supports_light_state_feedback

    async def _query_light(self, link: Link, cancel: asyncio.Event) -> wire.LightReport:
        self._light = None
        return await self._request(link, wire.CHECK_LIGHT, lambda: self._light, cancel)

    async def read_light_state(self) -> tuple[StateUpdate, ...]:
        if not self.supports_light_state_feedback:
            return await super().read_light_state()
        report = await self._query_light(self._live(), self._coordinator.cancel_command)
        return (UNDER_BED_LIGHTS_ON(report.on),)

    async def _set_light(self, target: bool | None) -> None:
        if not self.supports_lights or self.driver == "p1" and target is not None:
            raise NotImplementedError
        link, cancel = self._live(), self._coordinator.cancel_command
        report = None
        if self.driver == "p2":
            report = await self._query_light(link, cancel)
            if target is report.on:
                note_frame_skipped()
                return
        if report is None:
            await self._write(link, wire.light(self.driver), cancel)
        else:
            # A feature reply can arrive after the light report and change its mode.
            report = report._replace(mode=self._light_mode)
            with self.sent_state(UNDER_BED_LIGHTS_ON(not report.on)):
                await self._write(link, wire.light(self.driver, report), cancel)
            await self._write(link, wire.CHECK_LIGHT, cancel, track=False)

    async def lights_toggle(self) -> None:
        await self._set_light(None)

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    underbed_lights_on = lights_on
    underbed_lights_off = lights_off
    underbed_lights_toggle = lights_toggle

    @property
    def supports_massage(self) -> bool:
        return self.profile.has_massage

    @property
    def reports_massage_state(self) -> bool:
        return self.supports_massage

    async def _refresh_massage(self, link: Link, cancel: asyncio.Event) -> None:
        if not await _wait(cancel, app.MASSAGE_QUERY_DELAY_MS / 1000):
            await self._write_optional_query(link, wire.check_massage(self.driver), cancel)

    async def _cycle_massage(self, action: wire.MassageAction) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        link, cancel = self._live(), self._coordinator.cancel_command
        cached = 0
        if self.driver == "p2":
            self._massage = None
            report = await self._request(
                link, wire.check_massage(self.driver), lambda: self._massage, cancel,
            )
            cached = getattr(report, action)
        await self._write(link, wire.massage(self.driver, action, cached), cancel)
        await self._refresh_massage(link, cancel)

    async def _refresh_status(self) -> None:
        for frame in (wire.check_state(self.driver), wire.check_alarm(self.driver)):
            await self.write_command(frame)
        if self.driver == "p2" and self.supports_massage:
            await self.write_command(wire.check_massage(self.driver))
        if self.supports_light_state_feedback:
            await self.write_command(wire.CHECK_LIGHT)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = [
            ControllerButtonSpec(
                "banville_refresh", "Refresh bed status",
                lambda ctrl: require_controller(ctrl, BanvilleController)._refresh_status(),
                translation_key="banville_refresh", diagnostic=True,
            ),
        ]
        if self.supports_memory_programming:
            for preset, label in (
                ("zero_g", "Save zero gravity"), ("tv", "Save TV"), ("anti_snore", "Save anti-snore"),
            ):
                async def save(ctrl: BedController, preset: str = preset) -> None:
                    await require_controller(ctrl, BanvilleController)._save(preset)

                specs.append(
                    save_button(f"banville_save_{preset}", label, save, enforce_confirmation=True)
                )
            for slot in sorted(self.memory_slots_programmed_by_presets):
                specs.append(
                    save_button(
                        f"program_memory_{slot}",
                        f"Save to memory {slot}",
                        lambda ctrl, slot=slot: ctrl.program_memory(slot),
                        confirmed_press_fn=lambda ctrl, slot=slot: ctrl.program_memory_confirmed(slot),
                        icon="mdi:content-save",
                        cancel_movement=False,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                    )
                )
        if self.supports_massage:
            for action, label in _MASSAGE_LABELS.items():
                async def cycle(ctrl: BedController, action: wire.MassageAction = action) -> None:
                    await require_controller(ctrl, BanvilleController)._cycle_massage(action)

                specs.append(massage_button(f"banville_massage_{action}", label, cycle))
        return tuple(specs)


def validate_receiver(variant: str | None, name: str | None) -> app.Profile:
    """Match the manually chosen driver to the selected receiver's BLE name."""
    profile = app.PROFILES.get(variant or "")
    if profile is None or app.driver_from_name(name) != profile.driver:
        raise BedNotConnectedError(_GATT_ERROR)
    return profile


async def build_controller(ctx: BuildContext) -> BanvilleController:
    if ctx.client is None:
        profile = app.PROFILES.get(ctx.variant or "")
        if profile is None:
            raise BedNotConnectedError(_GATT_ERROR)
    else:
        name = ctx.live_device_name or ctx.advertisement_local_name or ctx.advertisement_name
        profile = validate_receiver(ctx.variant, name)
    return BanvilleController(ctx.coordinator, profile)
