"""Calma's periodic single-payload sender over the Okin UART route."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Final

from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..card import CARD_PRESET_SAVE
from ..codec import okin_nframe as codec
from ..command_scheduler import note_frame_skipped
from ..errors import BedNotConnectedError, invalid
from ..execution import ExecutionCapabilities
from ..profiles import calma
from ..state_keys import UNDER_BED_LIGHTS_ON, StateKey
from .base import BedController, require_controller
from .cancellation import cancellable
from .catalog_buttons import save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .lifecycle import CapabilitySnapshotPolicy
from .okin_uart import Link, PeriodicOkinUartController, _wait

if TYPE_CHECKING:
    from .builder import BuildContext
    from .lifecycle import ControllerSession


ALARM_TIME: Final = StateKey[str | None]("calma_alarm_time")
ALARM_ENABLED: Final = StateKey[bool | None]("calma_alarm_enabled")
_ALARM: Final = AlarmCapability(
    weekdays=True,
    wake_actions=tuple(calma.WAKE_ACTIONS),
    confirm_actions=frozenset(calma.WAKE_ACTIONS) - {"flat"},
)


def _press(control: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await controller.hold_control(control, calma.TAP_MS)

    return press


def _timed_move(motor: str) -> Callable[[BedController, bool, int], Coroutine[Any, Any, None]]:
    async def move(controller: BedController, up: bool, duration_ms: int) -> None:
        direction = "out" if up else "in"
        await controller.hold_control(f"{motor}_{direction}", duration_ms)

    return move


class CalmaUartController(PeriodicOkinUartController):
    """The common timing, movement controls and link cleanup used by Calma."""

    refresh_ms = calma.TICK_MS
    require_movement_write = True
    release_unwritten_hold = True
    gatt_error_key = "calma_gatt"
    capability_route: str = calma.CB24_ROUTE

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, str]:
        return {"receiver": self.capability_route}

    async def async_after_connect(self, session: ControllerSession) -> None:
        if session.is_current():
            session.persist_capability_snapshot()

    async def _send(
        self, link: Link, frame: bytes, cancel: asyncio.Event, *, repeat: int = 1,
        track: bool = True, on_submit: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        for _ in range(repeat):
            if await _wait(cancel, self._tick_delay(loop.time())):
                if track:
                    note_frame_skipped()
                return
            await self._write(link, frame, cancel, track=track, on_submit=on_submit)

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return calma.EXECUTION

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(calma.MOVEMENT)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor,
                motor,
                _press(f"{motor}_out"),
                _press(f"{motor}_in"),
                lambda controller: controller.stop_all(),
                scheduler_resource="*",
                timed_move_fn=_timed_move(motor),
                hold=ControllerMotorHoldSpec(f"{motor}_out", f"{motor}_in", stop_scope="side"),
            )
            for motor in ("motor_1", "motor_2")
        )

    @property
    def supports_preset_flat(self) -> bool:
        return True

    async def move_head_up(self) -> None:
        raise self.not_supported("head movement")

    async def move_head_down(self) -> None:
        raise self.not_supported("head movement")

    async def move_back_up(self) -> None:
        raise self.not_supported("back movement")

    async def move_back_down(self) -> None:
        raise self.not_supported("back movement")

    async def move_legs_up(self) -> None:
        raise self.not_supported("legs movement")

    async def move_legs_down(self) -> None:
        raise self.not_supported("legs movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("feet movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("feet movement")

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = PeriodicOkinUartController.stop_all


class CalmaController(CalmaUartController):
    """The CB24 Dot receiver available from Calma's picker."""

    stop_frame = codec.frame40(calma.STOP)
    # The app's library has an interrupt command, but nothing in the app sends it.
    tap_frame = codec.frame40(calma.MOVEMENT["motor_1_out"])
    position_frames = frozenset(codec.frame40(key) for key in calma.PRESETS.values())
    motor_frames = frozenset(codec.frame40(key) for key in calma.MOVEMENT.values())
    _alarm: codec.CalmaAlarmReport | None = None
    _alarm_reply: asyncio.Future[codec.CalmaAlarmReport | None] | None = None
    _status: codec.CalmaStatusReport | None = None

    async def _key(self, key: int, *, repeat: int = 1) -> None:
        await self._send(
            self._live(), codec.frame40(key), self._coordinator.cancel_command, repeat=repeat,
        )

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        loop = asyncio.get_running_loop()
        previous: dict[int, tuple[bytes, float]] = {}

        def receive(data: bytes) -> None:
            feedback = codec.parse_calma_feedback(data)
            if feedback is None:
                return
            if (
                isinstance(feedback, codec.CalmaAlarmReport)
                and self._alarm_reply is not None
                and not self._alarm_reply.done()
            ):
                self._alarm_reply.set_result(feedback)
            now = loop.time()
            last = previous.get(data[1])
            light_unknown = (
                not isinstance(feedback, codec.CalmaAlarmReport)
                and self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
            )
            if (
                last and last[0] == data
                and now - last[1] < calma.NOTIFICATION_DUPLICATE_WINDOW
                and not light_unknown
            ):
                return
            previous[data[1]] = (data, now)
            if isinstance(feedback, codec.CalmaAlarmReport):
                self._alarm = feedback
                time = (
                    f"{feedback.hour:02}:{feedback.minute:02}"
                    if feedback.hour < 24 and feedback.minute < 60 else None
                )
                self.forward_controller_state_updates(
                    ALARM_TIME(time), ALARM_ENABLED(feedback.enabled),
                )
            else:
                if isinstance(feedback, codec.CalmaStatusReport):
                    self._status = feedback
                    feedback = feedback.light
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(feedback))

        return receive

    def on_disconnect(self) -> None:
        if self._alarm_reply is not None and not self._alarm_reply.done():
            self._alarm_reply.set_result(None)
        self._alarm = self._status = None
        if self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is not None:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))
        super().on_disconnect()

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {"bed_status": asdict(self._status)} if self._status is not None else {}

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in calma.MOVEMENT:
            raise self.not_supported(control)
        await self._held(codec.frame40(calma.MOVEMENT[control]), self.leased_hold_ms(duration_ms))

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
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    async def preset_flat(self) -> None:
        await self._key(calma.PRESETS["flat"])

    async def preset_zero_g(self) -> None:
        await self._key(calma.PRESETS["zero_g"])

    async def preset_anti_snore(self) -> None:
        await self._key(calma.PRESETS["anti_snore"])

    async def preset_tv(self) -> None:
        await self._key(calma.PRESETS["tv"])

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._key(calma.PRESETS[f"memory_{memory_num}"])

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._save(f"memory_{memory_num}")

    async def _save(self, preset: str) -> None:
        cancel = self._coordinator.cancel_command
        await self._key(calma.PRESETS[preset], repeat=calma.SAVE_ATTEMPTS)
        self._position_saved(cancel)

    async def _reset_memory(self) -> None:
        await self._key(calma.RESET_MEMORY, repeat=calma.SAVE_ATTEMPTS)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *(
                save_button(
                    f"calma_save_{preset}", label,
                    lambda c, p=preset: require_controller(c, CalmaController)._save(p),
                    scheduler_resource="*",
                )
                for preset, label in (
                    ("zero_g", "Save zero gravity"),
                    ("anti_snore", "Save anti-snore"),
                    ("tv", "Save TV position"),
                )
            ),
            ControllerButtonSpec(
                "calma_reset_memory", "Reset saved positions",
                lambda c: require_controller(c, CalmaController)._reset_memory(),
                "mdi:restore",
                translation_key="calma_reset_memory",
                scheduler_resource="*",
                requires_confirmation=True,
                enforce_confirmation=True,
                entity_registry_enabled_default=False,
                combine_sides=False,
                card=CARD_PRESET_SAVE,
            ),
        )

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    async def async_refresh_diagnostics(self) -> None:
        await self._send(
            self._live(), calma.LIGHT_QUERY, self._coordinator.cancel_command, track=False,
        )

    async def lights_toggle(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command

        def invalidate_light() -> None:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

        await self._send(link, codec.frame40(calma.LIGHT_TOGGLE), cancel, on_submit=invalidate_light)
        await self._send(link, calma.LIGHT_QUERY, cancel, track=False)

    async def _apply_light_toggle(self, on: bool) -> None:
        await self.lights_toggle()

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def _query_alarm(
        self, link: Link, cancel: asyncio.Event, queued_at: float,
    ) -> float | None:
        loop = asyncio.get_running_loop()
        if await _wait(cancel, queued_at + calma.ALARM_QUERY_DELAY - loop.time()):
            return None
        invoked_at = loop.time()
        await self._send(link, calma.ALARM_QUERY, cancel, track=False)
        return invoked_at

    async def _refresh_alarm(self, cancel: asyncio.Event, *, track: bool) -> None:
        link, queued_at = self._live(), asyncio.get_running_loop().time()
        await self._send(link, calma.clock_frame(dt_util.now()), cancel, track=track)
        await self._query_alarm(link, cancel, queued_at)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        self._phase = asyncio.get_running_loop().time()
        await self._refresh_alarm(asyncio.Event(), track=False)

    async def sync_clock(self) -> None:
        await self._refresh_alarm(self._coordinator.cancel_command, track=True)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return _ALARM

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "calma_alarm_time", "calma_alarm_time", ALARM_TIME, "mdi:alarm",
                attribute_keys=(ALARM_ENABLED,), entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        reply: asyncio.Future[codec.CalmaAlarmReport | None] = loop.create_future()

        def arm_verification() -> None:
            self._alarm_reply = reply

        try:
            frame = calma.alarm_frame(alarm, self._alarm)
            queued_at = loop.time()
            if alarm.enabled:
                await self._send(link, calma.clock_frame(dt_util.now()), cancel, track=False)
            await self._send(link, frame, cancel, on_submit=arm_verification)
            queried_at = await self._query_alarm(link, cancel, queued_at)
            if queried_at is None or cancel.is_set():
                return
            remaining = queried_at + calma.ALARM_VERIFY_TIMEOUT - loop.time()
            report = await cancellable(asyncio.wait_for(reply, remaining), cancel)
            self._live(link)
            if (
                report is None or report.enabled != alarm.enabled
                or alarm.enabled and (
                    report.hour != alarm.hour or report.minute != alarm.minute
                    or report.repeat != calma.alarm_repeat(alarm.weekdays)
                    or report.wake != calma.WAKE_ACTIONS[alarm.wake_action]
                )
            ):
                raise invalid("calma_alarm_not_confirmed")
        finally:
            if self._alarm_reply is reply:
                self._alarm_reply = None
            if not reply.done():
                reply.cancel()


async def build_controller(ctx: BuildContext) -> CalmaUartController:
    """Pick the codec from the selected address's observed names."""
    name = calma.receiver_name(
        ctx.advertisement_local_name or ctx.advertisement_name, ctx.live_device_name,
    )
    stored = calma.snapshot_route(ctx.stored_capabilities("calma"))
    saved = stored if isinstance(stored, calma.Receiver) else None
    receiver = saved if ctx.client is None else calma.alternate_receiver(name)
    if receiver is not None:
        await ctx.preload("calma_alternate")
        from .calma_alternate import CalmaAlternateController

        return CalmaAlternateController(ctx.coordinator, receiver)
    if ctx.client is not None and saved is not None and not calma.matches_advertisement(
        ctx.manufacturer_data or {}, name,
    ):
        raise BedNotConnectedError("calma_incompatible_receiver")
    return CalmaController(ctx.coordinator)
