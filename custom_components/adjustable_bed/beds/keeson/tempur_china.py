"""Tempur China controls for an owner-confirmed receiver."""

import asyncio
import logging
from collections.abc import Callable, Coroutine, Mapping
from datetime import datetime
from typing import Any

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import keeson as codec
from ...command_scheduler import Delivery, delivered
from ...errors import invalid
from ...execution import ExecutionCapabilities
from ...profiles import tempur_china as app
from ...profiles.keeson_qualified import TEMPUR_CHINA_RECEIVER
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, MotorCommandCallable
from ..gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from ..lifecycle import ControllerSession
from ..running_position import RunningPosition
from .qualified import QualifiedKeesonController, _HoldEnded, _Link

_LOGGER = logging.getLogger(__name__)


def _press(word: int) -> MotorCommandCallable:
    async def send(controller: BedController) -> None:
        await controller.write_command(codec.frame(word))

    return send


class TempurChinaController(QualifiedKeesonController, RunningPosition):
    """Use one original-link neutral for a submitted directional hold."""

    receiver = TEMPUR_CHINA_RECEIVER
    moves = app.MOVES
    presets = app.PRESETS
    position_frames = frozenset(codec.frame(word) for word in (app.MEMORY, *(x[0] for x in app.PRESETS.values())))
    motor_frames = frozenset(codec.frame(word) for word in app.MOVES.values())
    _sync_clock_on_connect = False
    _skip_busy_refreshes = True

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        link = self._connection()
        await asyncio.sleep(app.CLOCK_STARTUP_DELAY_S)
        try:
            await self._write_clock(link, startup=True)
        except (BleakError, TimeoutError):
            _LOGGER.debug("Tempur China startup clock write failed", exc_info=True)
        self._require_current(link)

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    # The receiver reports no alarms and the app keeps its list in its account,
    # so Home Assistant keeps the three slots it writes as the whole table. A
    # one-time alarm also keeps when it goes off, so it is never sent again.
    _alarms: tuple[tuple[app.Alarm, datetime | None] | None, ...] = (None,) * app.ALARM_SLOTS

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=app.ALARM_WAKE_ACTIONS,
            weekdays=True,
            slots=app.ALARM_SLOTS,
            massage=True,
            requires_wake_action=True,
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        # Absolute time, so a clock change or a slow connection cannot resend one.
        now = dt_util.now()
        alarms = [
            None if slot is None or (slot[1] is not None and slot[1].timestamp() <= now.timestamp()) else slot
            for slot in self._alarms
        ]
        # The record has no date, so a one-time alarm whose time passed while the
        # command waited would go off a day late. Refuse it instead.
        once = None if alarm.weekdays or not alarm.enabled else alarm.occurrence()
        if once is not None and once.timestamp() <= now.timestamp():
            raise invalid("alarm_time_passed", device_name=self._coordinator.name)
        alarms[alarm.slot - 1] = (
            (
                app.Alarm(alarm.hour, alarm.minute, alarm.weekdays, alarm.wake_action, alarm.massage),
                once,
            )
            if alarm.enabled else None
        )

        def show(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                self._alarms = tuple(alarms)
                self._coordinator.save_app_state(self)

        frame = app.alarm_table([None if slot is None else slot[0] for slot in alarms])
        try:
            with delivered(show):
                await self._write(self._connection(), frame, self._coordinator.cancel_command)
        except _HoldEnded:
            return

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {"alarms": [
            None if slot is None else [
                slot[0].hour, slot[0].minute, list(slot[0].weekdays), slot[0].wake_action,
                slot[0].vibration, None if slot[1] is None else slot[1].isoformat(),
            ]
            for slot in self._alarms
        ]}

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        saved = state.get("alarms")
        alarms: list[tuple[app.Alarm, datetime | None] | None] = [None] * app.ALARM_SLOTS
        if isinstance(saved, list):
            for slot, fields in enumerate(saved[: app.ALARM_SLOTS]):
                if not isinstance(fields, list) or len(fields) != 6:
                    continue
                hour, minute, weekdays, wake, vibration, once = fields
                try:
                    goes_off = None if once is None else datetime.fromisoformat(once)
                except TypeError, ValueError:
                    continue
                if (
                    type(hour) is int and 0 <= hour <= 23 and type(minute) is int and 0 <= minute <= 59
                    and isinstance(weekdays, list)
                    and all(type(day) is int and 0 <= day <= 6 for day in weekdays)
                    and wake in app.ALARM_WAKE_ACTIONS and type(vibration) is bool
                    and (goes_off is None) is bool(weekdays)
                    and (goes_off is None or goes_off.tzinfo is not None)
                ):
                    alarms[slot] = (app.Alarm(hour, minute, tuple(weekdays), wake, vibration), goes_off)
        self._alarms = tuple(alarms)

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._send_word(app.MEMORY)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def _write(
        self, link: _Link, data: bytes, cancel: asyncio.Event, *,
        on_submit: Callable[[], None] | None = None, **options: Any,
    ) -> None:
        def submitted() -> None:
            if on_submit is not None:
                on_submit()
            self._frame_submitted(data)

        # The host adapter has a write of its own, which reports nothing to the shared one.
        await super()._write(link, data, cancel, on_submit=submitted, **options)

    async def _restore_flat(self) -> None:
        link = self._connection()
        cancel = self._coordinator.cancel_command
        flat = codec.frame(app.PRESETS["flat"][0])
        loop = asyncio.get_running_loop()
        repeat_at = None

        def submitted() -> None:
            nonlocal repeat_at
            repeat_at = loop.time() + app.FLAT_REPEAT_DELAY_S

        try:
            await self._write(link, flat, cancel, on_submit=submitted)
            if repeat_at is None:
                return
            try:
                async with asyncio.timeout_at(repeat_at):
                    await cancel.wait()
            except TimeoutError:
                await self._write(link, flat, cancel)
        except _HoldEnded:
            return

    async def stop_all(self) -> None:
        if not self._position_may_run:
            return
        link = self._connection()
        tap = self._control_frame(self.moves["back_up"])
        await self._press_then_stop(
            lambda: self._write(link, tap, asyncio.Event(), cleanup=True),
            lambda: self._release_movement(link, track=True),
            repeat=True,
        )

    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    def _movement_release_frame(self) -> bytes:
        return app.release_frame()

    async def _await_hold_refresh(
        self, refresh: Coroutine[object, object, None], cancel: asyncio.Event, deadline: float,
    ) -> None:
        try:
            async with gatt_write_deadline(deadline):
                await cancellable(refresh, cancel, preserve_error=True)
        except GattWriteDeadlineExpired:
            return
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if not cancel.is_set() or (task is not None and task.cancelling()):
                raise

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons((
            *super().controller_button_specs,
            *(
                catalog_button(key, label, _press(word), kind=Kind.MASSAGE)
                for key, (word, label) in app.MASSAGE_BUTTONS.items()
            ),
            catalog_button("under_bed_light", "Under-bed light", _press(app.LIGHT), kind=Kind.LIGHT),
            catalog_button(
                "tempur_china_restore_flat", "Restore flat after anti-snore",
                lambda c: require_controller(c, TempurChinaController)._restore_flat(),
                kind=Kind.EXTRA, invalidates_position=True,
            ),
        ))
