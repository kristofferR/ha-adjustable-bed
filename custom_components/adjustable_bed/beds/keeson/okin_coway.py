"""OKIN motion Bed (Coway) controls and its single onboard alarm."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...codec import keeson as codec
from ...command_scheduler import note_frame_skipped, recheck_next_frame
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import okin_coway as app
from ...profiles.keeson_qualified import OKIN_COWAY_RECEIVER
from ...state_keys import ALARM_WAKE_ACTION, ALARM_WEEKDAYS
from ..catalog_buttons import save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
)
from ..running_position import RunningPosition
from .clock_reply import ReplyAfterStop, queue_clock_reply
from .qualified import QualifiedKeesonController, _HoldEnded, _Link

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..base import BedController
    from ..lifecycle import ControllerSession

ALARM_ENABLED: Final = StateKey[bool | None]("okin_coway_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("okin_coway_alarm_time")
CLEAR_DAYS: Final = "okin_coway_clear_alarm_days"


class OkinCowayController(QualifiedKeesonController, RunningPosition):
    """Keep the remote, alarm updates and feedback on the confirmed address."""

    receiver = OKIN_COWAY_RECEIVER
    moves = app.MOVES
    presets = app.PRESETS
    tap_hold_s = app.REFRESH_MS / 1000
    motor_frames = frozenset(map(app.remote, app.MOVES.values()))
    _release_attempts = len(app.PROFILE.release.steps)
    _sync_clock_on_connect = False
    _subscription: object | None = None
    _weekly: app.Alarm | None = None
    _wake = "none"

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.PROFILE.execution

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def motor_translation_keys(self) -> dict[str, str]:
        return {"head": "head_tilt"}

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command.startswith((b"\xe7\x80\x01", b"\xed\x80\x03")):
            return None
        return super()._format_command_trace_payload(command)

    def _control_frame(self, word: int) -> bytes:
        return app.remote(word)

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.REFRESH_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.REFRESH_MS)

    async def stop_all(self) -> None:
        if not self._position_may_run:
            await self._stop_link(require_completed_release=True)
            return
        link = self._connection()
        await self._press_then_stop(
            lambda: self._write(
                link, app.remote(app.MOVES["back_up"]), asyncio.Event(), cleanup=True,
            ),
            lambda: self._release_movement(link, track=True),
            repeat=True,
        )

    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    async def _send_word(self, word: int) -> None:
        # This path is for recalls. A save of the same slot uses the held writer.
        try:
            await self._write(
                self._connection(),
                self._control_frame(word),
                self._coordinator.cancel_command,
                on_submit=self._position_started,
            )
        except _HoldEnded:
            return

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return app.PROFILE.memory_slots

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(app.PROFILE.memory)

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._send_word(app.PROFILE.memory[memory_num])

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._hold_word(app.PROFILE.memory[memory_num], app.SAVE_MS, motor=False)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            *(
                save_button(
                    f"program_memory_{slot}", f"Save memory {slot}",
                    lambda c, slot=slot: c.program_memory(slot),
                    requires_confirmation=True, enforce_confirmation=True,
                )
                for slot in app.PROFILE.memory
            ),
            *(
                save_button(
                    f"program_{key}", f"Save {self.presets[key][1]}",
                    lambda c, key=key: cast(OkinCowayController, c)._hold_word(
                        app.HELD[key], app.SAVE_MS, motor=False,
                    ),
                    requires_confirmation=True, enforce_confirmation=True,
                )
                for key in ("zero_g", "tv")
            ),
            ControllerButtonSpec(
                "okin_coway_refresh_alarm", "Refresh alarm",
                lambda c: c.write_command(app.QUERY),
                translation_key="okin_coway_refresh_alarm", diagnostic=True,
                cancel_movement=False, entity_registry_enabled_default=False,
            ),
            ControllerButtonSpec(
                CLEAR_DAYS, "Clear alarm repeat days", lambda c: cast(OkinCowayController, c)._clear_alarm_days(),
                translation_key=CLEAR_DAYS, requires_live_connection=True,
                cancel_movement=False, scheduler_resource="configuration",
                requires_confirmation=True, enforce_confirmation=True,
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(weekdays=True, wake_actions=tuple(app.WAKE))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            days = tuple(WEEKDAYS[day][:3] for day in alarm.weekdays)
            await self._enable_alarm(alarm.hour, alarm.minute, days, alarm.wake_action)
        else:
            await self._write_alarm(self._connection(), app.DISABLE)

    def controller_button_available(self, key: str) -> bool:
        return key != CLEAR_DAYS or self._weekly is not None

    async def _clear_alarm_days(self) -> None:
        if (alarm := self._weekly) is None:
            raise invalid("okin_coway_alarm_missing")
        await self._enable_alarm(
            alarm.hour, alarm.minute, alarm.stored_days, alarm.wake or self._wake, source=alarm,
        )

    async def _enable_alarm(
        self, hour: int, minute: int, days: tuple[str, ...], wake: str, *, source: app.Alarm | None = None,
    ) -> None:
        link = self._connection()
        now = dt_util.now()
        frame = app.alarm_frame(hour, minute, days, wake, now)
        try:
            await self._write(link, codec.clock(now), self._coordinator.cancel_command)
            await asyncio.sleep(app.ALARM_DELAY_MS / 1000)
        except _HoldEnded:
            return
        except asyncio.CancelledError:
            note_frame_skipped()
            raise
        recheck_next_frame()
        await self._write_alarm(link, frame, wake=wake, source=source)

    async def _write_alarm(
        self, link: _Link, frame: bytes, *, wake: str | None = None, source: app.Alarm | None = None,
    ) -> None:
        previous: app.Alarm | None = None
        submitted = False

        def admit() -> None:
            nonlocal submitted, previous
            # A later report can arrive while waiting for GATT or between attempts.
            if source is not None and self._weekly is not source:
                note_frame_skipped()
                raise invalid("okin_coway_alarm_missing")
            if submitted:
                return
            # Only reports preceding the first submission become stale. Later
            # feedback owns both the repeat days and the remembered wake action.
            previous = self._weekly
            if wake is not None:
                self._wake = wake
            submitted = True

        cancel = self._coordinator.cancel_command
        try:
            await self._attempts(link, frame, app.ALARM_WRITES, cancel, on_submit=admit)
        except _HoldEnded:
            return
        finally:
            if previous is not None and self._weekly is previous:
                self._weekly = None
                self.forward_controller_state_update(ALARM_WEEKDAYS, None)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (ControllerStateSensorSpec(
            ALARM_TIME, ALARM_TIME, ALARM_TIME, "mdi:alarm",
            attribute_keys=(ALARM_WEEKDAYS, ALARM_WAKE_ACTION), entity_category=None,
        ),)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (ControllerStateBinarySensorSpec(
            ALARM_ENABLED, ALARM_ENABLED, ALARM_ENABLED, "mdi:alarm", entity_category=None,
        ),)

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._connection()
        receiver = link.roles.receiver
        if self._subscription is not None or receiver is None:
            return
        token = self._subscription = object()

        def current() -> bool:
            return self._subscription is token and self._link is link

        def admit_reply() -> None:
            if not current():
                raise BedNotConnectedError
            if self._coordinator.command_scheduler.has_pending_stop:
                raise ReplyAfterStop

        async def end_report(_controller: BedController) -> None:
            await self._write(
                link, app.END_REPORT, asyncio.Event(), track=False, cleanup=True, on_submit=admit_reply,
            )

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if not current() or sender.handle != receiver.handle:
                return
            try:
                self._require_current(link)
            except BedNotConnectedError:
                return
            if (alarm := app.parse_alarm(bytes(data))) is None:
                return
            queue_clock_reply(self._coordinator, current, end_report, preemptible=False)
            self._weekly = alarm if alarm.stored_days else None
            if alarm.wake is not None:
                self._wake = alarm.wake
            self.forward_controller_state_updates(
                ALARM_ENABLED(alarm.enabled),
                ALARM_TIME(f"{alarm.hour:02d}:{alarm.minute:02d}"),
                ALARM_WEEKDAYS(tuple(WEEKDAYS[(int(day) - 2) % 7] for day in alarm.stored_days)),
                ALARM_WAKE_ACTION(self._wake),
            )

        try:
            async with asyncio.timeout(3):
                await link.client.start_notify(receiver, receive)
        except (BleakError, OSError):
            # A receiver without usable alarm feedback can still accept every write.
            if current():
                self._subscription = None

    async def stop_notify(self) -> None:
        if self._subscription is None:
            return
        self._subscription = None
        link = self._connection()
        if (receiver := link.roles.receiver) is not None:
            await link.client.stop_notify(receiver)

    def on_disconnect(self) -> None:
        self._subscription = self._weekly = None
        self._wake = "none"
        super().on_disconnect()
