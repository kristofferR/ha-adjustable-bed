"""Avanti Motion 1.2.9 on a single, owner-selected Bluetooth receiver."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from ...alarm import WEEKDAYS
from ...card import CARD_LIGHTING
from ...codec import jiecang as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    AVANTI_DATA_NOTIFY_MS,
    AVANTI_MODELS,
    AVANTI_MOTION,
    AVANTI_PICKER_DELAY_MS,
    AVANTI_RESUME,
    AVANTI_TOGGLE,
    MOTION_LIGHT_DEFAULT,
    MOTION_LIGHT_TIMERS,
    QUERY_LIGHT,
    AvantiModel,
    Tap,
    preset_command,
    wake_schedule,
)
from ...state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    StateKey,
)
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec
from .neomotion import MotionController
from .qualified import Receiver, _Session, ordered_receivers

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient

    from ...controller_state import StateUpdate
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..entity_specs import MotorControlSpec

_ALARM_TIME: Final = StateKey[str]("avanti_alarm_time")
_ALARM_ENABLED: Final = StateKey[bool]("alarm_enabled")
_DAYS: Final = StateKey[tuple[str, ...]]("weekdays")
_WAKE: Final = StateKey[str | None]("wake_action")
_FIRST: Final = StateKey[int]("head_massage_level")
_SECOND: Final = StateKey[int]("foot_massage_level")
_HUMAN: Final = StateKey[bool]("avanti_automatic_available")


def select_avanti_receiver(client: BleakClient, address: str) -> Receiver:
    """Last output and last name win independently. Only complete tuples can be used."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("avanti_address")
    receivers = ordered_receivers(
        client.services, AVANTI_MOTION.transports, gatt_error="avanti_gatt",
        notify_only=True, require_name_notify=False,
    )
    if not receivers:
        raise BedNotConnectedError("avanti_gatt")
    name = next((r.name for r in reversed(receivers) if r.name is not None), None)
    late = name if name and "notify" in name.properties and any(r.transport == "g3" for r in receivers) else None
    return replace(
        receivers[-1], name=name, late_name=late,
        earlier_data=tuple(r.data for r in receivers[:-1]),
    )


class AvantiController(MotionController):
    app_profile = AVANTI_MOTION
    address_error = "avanti_address"
    gatt_error = "avanti_gatt"
    layout_error = "avanti_model"
    readiness_error = "avanti_layout_report"

    def __init__(self, coordinator: AdjustableBedCoordinator, model: AvantiModel) -> None:
        super().__init__(coordinator, model.layout, light=model.light, massage=model.massage)
        self.model = model
        self._power_revision = 0
        self._picker_suppressed = False
        self._human_visible = self._human_reported = False

    def _select_receiver(self, client: BleakClient) -> Receiver:
        return select_avanti_receiver(client, self._coordinator.address)

    def _wrapped_name(self, receiver: Receiver) -> bool:
        # The app checks the FF12 flag first, independently of the final name target.
        return all(data.uuid.lower() != codec.TRANSPORTS["g1"].notify_uuid for data in receiver.data_channels)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._session is None or not self._current(self._session):
            if await self._pause(AVANTI_DATA_NOTIFY_MS, self._coordinator.cancel_command):
                raise BedNotConnectedError(self.readiness_error)
        await super().start_notify(callback)

    def _receive_name(self, session: _Session, payload: bytes) -> None:
        # Dispatch protocol reports on either subscription. Never trace name data.
        self._receive_report(session, payload)

    def _on_report(self, session: _Session, report: codec.Notification) -> None:
        if self._reports_from is not session:
            self._picker_suppressed = self._human_visible = self._human_reported = False
        previous = self._human_visible, self._human_reported
        if report.alarm and report.alarm.wake is None and self._reports_from is session and self._alarm:
            report = replace(report, alarm=replace(report.alarm, wake=self._alarm.wake))
        super()._on_report(session, report)
        if previous != (self._human_visible, self._human_reported):
            self.forward_controller_state_updates(_HUMAN(self._human_visible))
        if alarm := report.alarm:
            self.forward_controller_state_updates(*self._alarm_updates(alarm))

    @staticmethod
    def _alarm_updates(alarm: codec.AlarmState) -> tuple[StateUpdate, ...]:
        return (
            _ALARM_TIME(f"{alarm.hour:02}:{alarm.minute:02}"), _ALARM_ENABLED(alarm.enabled),
            _DAYS(tuple(day for day, selected in zip(WEEKDAYS, alarm.weekdays, strict=True) if selected)),
            _WAKE(alarm.wake), _FIRST(alarm.back_level), _SECOND(alarm.leg_level),
        )

    async def _write_alarm(self, state: codec.AlarmState, frame: bytes) -> None:
        session = self._live()
        previous = self._alarm

        def written() -> None:
            if self._current(session) and self._alarm is previous:
                self._alarm = state

        with self.sent_state(
            *self._alarm_updates(state), is_current=lambda: self._current(session) and self._alarm is state,
        ):
            await self._write(session, frame, self._coordinator.cancel_command, on_written=written)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._alarm_visible:
            return ()
        return (ControllerStateSensorSpec(
            "avanti_alarm_time", "avanti_alarm_time", _ALARM_TIME, "mdi:alarm",
            attribute_keys=(_ALARM_ENABLED, _DAYS, _WAKE, _FIRST, _SECOND),
            entity_registry_enabled_default=True, entity_category=None,
        ),)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, translation_key="neck") if spec.key == "head" else spec
            for spec in super().motor_control_specs
        )

    async def move_head_up(self) -> None:
        await self._move_axis("head" if self.model.layout == "standard_4_legacy" else "back", True)

    async def move_head_down(self) -> None:
        await self._move_axis("head" if self.model.layout == "standard_4_legacy" else "back", False)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return ("flat",) if self._layout_verified else ()

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("neomotion_preset")
        self.validate_hold_control(control, duration_ms)
        session = self._live()
        cancel = self._coordinator.cancel_command
        frame = preset_command(self.layout, "flat")
        ms = self.profile.hold.repeat_ms
        loop = asyncio.get_running_loop()
        end = loop.time() + duration_ms / 1000
        # Flat repeats like the arrows, but has no release packet of its own.
        submitted = False

        def mark_submitted(_at: float) -> None:
            nonlocal submitted
            submitted = True

        await self._repeat(
            session, frame, (duration_ms + ms - 1) // ms, ms, cancel, on_submit=mark_submitted, deadline=end,
        )
        if not submitted:
            return
        if not await self._pause((end - loop.time()) * 1000, cancel):
            await self._write(session, frame, cancel, deadline=end + ms / 1000)
        elif (context := current_command_context()) is not None and context.cancellation_started_at is not None:
            await self._final_motion(session, context, frame, context.cancellation_started_at + ms / 1000)

    async def preset_yoga(self) -> None:
        if not self.supports_preset_yoga:
            raise invalid("neomotion_preset")
        await self._preset("yoga")

    @property
    def _massage_zones(self) -> tuple[str, str]:
        return ("left", "right") if self._configured_layout == "standard_3_split_upper" or self._divided else ("head", "foot")

    def _massage_tap(self, *, divided: bool) -> Tap:
        return Tap()

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self.write_command(codec.massage_mode(bilateral=self._divided))

    @property
    def supports_wake_routine(self) -> bool:
        return self._layout_verified

    async def execute_wake_routine(self, *, preset: str, head_level: int = 0, foot_level: int = 0) -> None:
        wake = next((action for action in codec.WAKE_CODES if action == preset and action != "yoga"), None)
        if wake is None:
            raise invalid("neomotion_preset")
        schedule = wake_schedule(self.profile, self._configured_layout, wake, head_level, foot_level)
        session = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        remaining = 0

        def started() -> None:
            nonlocal remaining
            remaining = 3

        try:
            for offset, frame in schedule:
                if await self._pause(offset - (loop.time() - start) * 1000, cancel):
                    note_frame_skipped()
                    return
                if frame == codec.SHORT_RELEASE:
                    await self._release(session, frame, 0, None)
                    remaining -= 1
                elif not await self._write(session, frame, cancel, on_submit=started if offset < 800 else None):
                    return
        finally:
            if remaining:
                releases = tuple((30 * i, codec.SHORT_RELEASE) for i in range(remaining))
                await self._release_schedule(session, releases, loop.time(), None)

    async def stop_wake_routine(self) -> None:
        await self.write_command(codec.massage_stop())

    def _picker_allowed(self, capabilities: codec.Capabilities) -> bool:
        # 0E tests the selected model, not a light capability bit.
        self._picker_suppressed = not self.model.human
        return self.model.human

    def _update_light(self, report: codec.Notification) -> None:
        if self.model.human and (report.capabilities or report.automatic_light is not None):
            self._human_visible = True
            if report.automatic_light is not None:
                self._human_reported = True
                self._human = report.automatic_light == 0
                self.forward_controller_state_updates(AUTOMATIC_LIGHT(self._human))
        if rgb := report.rgb:
            if not self._picker_suppressed:
                self._color_visible = True
            minutes = rgb.seconds // 60
            index = minutes if minutes <= 5 else minutes // 5 + 4
            if index < len(MOTION_LIGHT_TIMERS):
                self._rgb = replace(rgb, seconds=MOTION_LIGHT_TIMERS[index])
                self._light_on = rgb.on
                self._publish_rgb(self._rgb)
        elif report.legacy_light is not None:
            self._power_revision += 1
            self._light_on = report.legacy_light
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(self._light_on))

    @property
    def supports_light_color_control(self) -> bool:
        return self.supports_lights and self._color_visible

    @property
    def supports_automatic_light(self) -> bool:
        return self.supports_lights and self._human_reported

    async def _set_light_power(self, on: bool | None) -> None:
        session = self._live()
        if not self.supports_lights:
            raise self.not_supported("changing the under-bed light")
        cancel = self._coordinator.cancel_command
        if self._light_on is None:
            # Recover a partial power sequence on the next request, never after STOP.
            known = await self.await_report(
                lambda: self._light_on is not None or not self._current(session),
                lambda: self._write(session, QUERY_LIGHT, cancel, command_frame=False),
            )
            if cancel.is_set():
                note_frame_skipped()
                return
            if not self._current(session):
                raise BedNotConnectedError()
            if not known:
                raise invalid("neomotion_light_state")
        if on is not None and on == self._light_on:
            return
        state = replace(self._rgb or MOTION_LIGHT_DEFAULT, on=not self._light_on)
        delay, toggle = AVANTI_TOGGLE
        loop = asyncio.get_running_loop()
        start = loop.time()

        def invalidate_power() -> None:
            self._light_on = None
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

        assumed = False
        with self.sent_state(UNDER_BED_LIGHTS_ON(state.on), is_current=lambda: assumed):
            if not await self._write(session, self._rgb_frame(state), cancel, on_submit=invalidate_power):
                return
            if await self._pause(delay - (loop.time() - start) * 1000, cancel):
                note_frame_skipped()
                return
            if await self._write(session, toggle, cancel) and self._current(session) and self._light_on is None:
                self._light_on = state.on
                assumed = True

    async def _write_picker(self, rgb: codec.RGBState, *, repeat: bool = False) -> None:
        session = self._live()
        if repeat and await self._pause(AVANTI_PICKER_DELAY_MS, self._coordinator.cancel_command):
            note_frame_skipped()
            return
        if not self._current(session) or not self.supports_light_color_control:
            raise invalid("neomotion_light_state")
        previous = self._rgb
        power_revision = self._power_revision

        def written() -> None:
            # A power-only report supersedes only the power part of this write.
            if self._current(session) and self._rgb is previous:
                self._rgb = rgb
                if self._power_revision == power_revision:
                    self._light_on = True

        def current() -> bool:
            return self._current(session) and self._rgb is rgb

        picker = (
            UNDER_BED_LIGHTS_RGB((rgb.red, rgb.green, rgb.blue)),
            LIGHT_LEVEL(rgb.brightness),
            LIGHT_TIMER_OPTION(str(rgb.seconds)),
        )
        # Publish a single coherent update even when a power report won the race.
        with (
            self.sent_state(
                UNDER_BED_LIGHTS_ON(True), *picker,
                is_current=lambda: current() and self._power_revision == power_revision,
            ),
            self.sent_state(
                *picker, is_current=lambda: current() and self._power_revision != power_revision,
            ),
        ):
            await self._write(
                session, self._rgb_frame(rgb), self._coordinator.cancel_command, on_written=written,
            )

    def controller_button_available(self, key: str) -> bool:
        if key == "avanti_automatic_light":
            return self.supports_lights and self._human_visible and not self._human_reported
        return super().controller_button_available(key)

    async def set_automatic_light(self, enabled: bool) -> None:
        session = self._live()
        if not self.supports_automatic_light or self._human is None:
            raise invalid("neomotion_light_state")
        if self._human == enabled:
            return

        def invalidate() -> None:
            self._human = None
            self.forward_controller_state_updates(AUTOMATIC_LIGHT(None))

        assumed = False
        with self.sent_state(AUTOMATIC_LIGHT(enabled), is_current=lambda: assumed):
            try:
                sent = await self._write(
                    session, codec.AUTOMATIC_LIGHT_TOGGLE, self._coordinator.cancel_command, on_submit=invalidate,
                )
                if sent and self._current(session) and self._human is None:
                    self._human = enabled
                    assumed = True
            finally:
                if self._current(session) and self._human is None:
                    self._human_reported = False
                    self.forward_controller_state_updates(_HUMAN(self._human_visible))

    async def _toggle_human(self) -> None:
        if not self._human_visible or self._human_reported:
            raise invalid("neomotion_light_state")
        await self.write_command(codec.AUTOMATIC_LIGHT_TOGGLE)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._layout_verified:
            return ()
        buttons = list(super().controller_button_specs)
        buttons.append(ControllerButtonSpec(
            "avanti_refresh_light", "Refresh light settings", lambda c: c.write_command(QUERY_LIGHT),
            translation_key="avanti_refresh_light", diagnostic=True, cancel_movement=False,
        ))
        if self.supports_lights:
            buttons.append(ControllerButtonSpec(
                "avanti_refresh", "Refresh bed settings",
                lambda c: require_controller(c, AvantiController)._schedule_refresh(),
                translation_key="avanti_refresh", diagnostic=True, cancel_movement=False,
            ))
        if self.controller_button_available("avanti_automatic_light"):
            buttons.append(ControllerButtonSpec(
                "avanti_automatic_light", "Toggle automatic light",
                lambda c: require_controller(c, AvantiController)._toggle_human(),
                translation_key="avanti_automatic_light", icon="mdi:lightbulb-auto",
                card=CARD_LIGHTING, cancel_movement=False,
            ))
        return tuple(buttons)

    async def _schedule_refresh(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("light")
        await self._schedule(AVANTI_RESUME)


async def build_controller(ctx: BuildContext) -> AvantiController:
    model = AVANTI_MODELS.get(ctx.variant or "")
    if model is None:
        raise BedNotConnectedError("avanti_model")
    return AvantiController(ctx.coordinator, model)
