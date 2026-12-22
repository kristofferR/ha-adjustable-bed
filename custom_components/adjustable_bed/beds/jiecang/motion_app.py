"""What Avanti Motion and Vitapur RisePro share beyond NeomotionF.

Both are later builds of one app: they keep the last receiver in service order,
start their data subscription after a delay, repeat Flat without a release,
show the bed's stored alarm, and toggle automatic lighting before it reports.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from ...alarm import WEEKDAYS
from ...card import CARD_LIGHTING
from ...codec import jiecang as codec
from ...command_scheduler import current_command_context
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import MOTION_LIGHT_TIMERS, JiecangProfile, Schedule, preset_command
from ...state_keys import AUTOMATIC_LIGHT, StateKey
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec
from .neomotion import MotionController
from .qualified import Receiver, _Session, ordered_receivers

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient

    from ...controller_state import StateUpdate
    from ..entity_specs import MotorControlSpec

_ALARM_TIME: Final = StateKey[str]("avanti_alarm_time")
_ALARM_ENABLED: Final = StateKey[bool]("alarm_enabled")
_DAYS: Final = StateKey[tuple[str, ...]]("weekdays")
_WAKE: Final = StateKey[str | None]("wake_action")
_HUMAN: Final = StateKey[bool]("avanti_automatic_available")
HEAD_FOOT_LEVELS: Final = (StateKey[int]("head_massage_level"), StateKey[int]("foot_massage_level"))
RIGHT_LEFT_LEVELS: Final = (StateKey[int]("right_massage_level"), StateKey[int]("left_massage_level"))


def select_last_receiver(
    client: BleakClient, address: str, profile: JiecangProfile, *, address_error: str, gatt_error: str,
) -> Receiver:
    """Last output and last name win independently. Only complete tuples can be used."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(address_error)
    receivers = ordered_receivers(
        client.services, profile.transports, gatt_error=gatt_error,
        notify_only=True, require_name_notify=False,
    )
    if not receivers:
        raise BedNotConnectedError(gatt_error)
    name = next((r.name for r in reversed(receivers) if r.name is not None), None)
    late = name if name and "notify" in name.properties and any(r.transport == "g3" for r in receivers) else None
    return replace(
        receivers[-1], name=name, late_name=late,
        earlier_data=tuple(r.data for r in receivers[:-1]),
    )


def snap_timer(rgb: codec.RGBState) -> codec.RGBState | None:
    """Round a reported timeout to the app's timer slider, or reject one past its end."""
    minutes = rgb.seconds // 60
    index = minutes if minutes <= 5 else minutes // 5 + 4
    return replace(rgb, seconds=MOTION_LIGHT_TIMERS[index]) if index < len(MOTION_LIGHT_TIMERS) else None


class MotionAppController(MotionController):
    """Shared session, alarm, Flat hold and automatic-light behavior of the two apps."""

    key_prefix: str
    data_notify_ms: int
    resume_queries: Schedule
    """Queries the app repeats when it returns to the foreground on a bed with a light."""
    alarm_level_keys = HEAD_FOOT_LEVELS

    # The app draws the automatic-light button before the bed reports its setting.
    _human_visible = False
    _human_reported = False

    def _select_receiver(self, client: BleakClient) -> Receiver:
        return select_last_receiver(
            client, self._coordinator.address, self.profile,
            address_error=self.address_error, gatt_error=self.gatt_error,
        )

    def _wrapped_name(self, receiver: Receiver) -> bool:
        # The app checks the FF12 flag first, independently of the final name target.
        return all(data.uuid.lower() != codec.TRANSPORTS["g1"].notify_uuid for data in receiver.data_channels)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._session is None or not self._current(self._session):
            if await self._pause(self.data_notify_ms, self._coordinator.cancel_command):
                raise BedNotConnectedError(self.readiness_error)
        await super().start_notify(callback)

    def _receive_name(self, session: _Session, payload: bytes) -> None:
        # Dispatch protocol reports on either subscription. Never trace name data.
        self._receive_report(session, payload)

    def _reset_reports(self) -> None:
        self._human_visible = self._human_reported = False

    def _on_report(self, session: _Session, report: codec.Notification) -> None:
        if self._reports_from is not session:
            self._reset_reports()
        previous = self._human_visible, self._human_reported
        if report.alarm and report.alarm.wake is None and self._reports_from is session and self._alarm:
            report = replace(report, alarm=replace(report.alarm, wake=self._alarm.wake))
        super()._on_report(session, report)
        if previous != (self._human_visible, self._human_reported):
            self.forward_controller_state_updates(_HUMAN(self._human_visible))
        if alarm := report.alarm:
            self.forward_controller_state_updates(*self._alarm_updates(alarm))

    # Movement and presets

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, translation_key="neck") if spec.key == "head" else spec
            for spec in super().motor_control_specs
        )

    @property
    def _head_axis(self) -> codec.Axis:
        return "head" if "head" in self.profile.layouts[self._configured_layout] else "back"

    async def move_head_up(self) -> None:
        await self._move_axis(self._head_axis, True)

    async def move_head_down(self) -> None:
        await self._move_axis(self._head_axis, False)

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

    # Alarm

    def _alarm_updates(self, alarm: codec.AlarmState) -> tuple[StateUpdate, ...]:
        first, second = self.alarm_level_keys
        return (
            _ALARM_TIME(f"{alarm.hour:02}:{alarm.minute:02}"), _ALARM_ENABLED(alarm.enabled),
            _DAYS(tuple(day for day, selected in zip(WEEKDAYS, alarm.weekdays, strict=True) if selected)),
            _WAKE(alarm.wake), first(alarm.back_level), second(alarm.leg_level),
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
        key = f"{self.key_prefix}_alarm_time"
        return (ControllerStateSensorSpec(
            key, key, _ALARM_TIME, "mdi:alarm",
            attribute_keys=(_ALARM_ENABLED, _DAYS, _WAKE, *self.alarm_level_keys),
            entity_registry_enabled_default=True, entity_category=None,
        ),)

    # Automatic light

    @property
    def supports_automatic_light(self) -> bool:
        return self.supports_lights and self._human_reported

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

    def controller_button_available(self, key: str) -> bool:
        if key == f"{self.key_prefix}_automatic_light":
            return self.supports_lights and self._human_visible and not self._human_reported
        return super().controller_button_available(key)

    @property
    def _light_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        """The refresh the app runs on resume, and the toggle it offers before a report."""
        if not self.supports_lights:
            return ()
        refresh, toggle = f"{self.key_prefix}_refresh", f"{self.key_prefix}_automatic_light"
        buttons = [ControllerButtonSpec(
            refresh, "Refresh bed settings",
            lambda c: require_controller(c, MotionAppController)._schedule_refresh(),
            translation_key=refresh, diagnostic=True, cancel_movement=False,
        )]
        if self.controller_button_available(toggle):
            buttons.append(ControllerButtonSpec(
                toggle, "Toggle automatic light",
                lambda c: require_controller(c, MotionAppController)._toggle_human(),
                translation_key=toggle, icon="mdi:lightbulb-auto",
                card=CARD_LIGHTING, cancel_movement=False,
            ))
        return tuple(buttons)

    async def _schedule_refresh(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("light")
        await self._schedule(self.resume_queries)
