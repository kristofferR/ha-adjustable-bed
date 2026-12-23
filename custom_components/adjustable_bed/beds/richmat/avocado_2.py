"""Avocado 2.0 product sessions. Schedules arrive unsolicited, even on Nordic."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmRequest
from ...codec import richmat as codec
from ...command_scheduler import (
    admit_frame,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import avocado_2 as app
from ...profiles.richmat import Button
from ...profiles.richmat_stop import StopKeys
from ..base import BedController, require_controller
from ..cancellation import settled
from ..entity_specs import ControllerStateSensorSpec, ControllerSwitchSpec
from ..richmat_app.receive import EXACT, Value, common, extended
from .avocado_plus import CLOCK, AvocadoPlusController, select_link
from .fixed import _Link
from .jerome_alarm import RepeatAlarm

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

VERSION: Final = StateKey[int | None]("avocado_version")
CHECK: Final = StateKey[str | None]("avocado_check")
CHECK_RUNNING: Final = StateKey[bool | None]("avocado_check_running")
RESULTS: Final = StateKey[dict[str, str]]("avocado_results")
_CHECK_STATES: Final = {1: "start", 2: "stop", 3: "pause", 4: "repeat"}
_SERVICE_CHANGED: Final = "00002a05-0000-1000-8000-00805f9b34fb"
_GATT: Final = "00001801-0000-1000-8000-00805f9b34fb"


async def _set_check(controller: BedController, enabled: bool) -> None:
    await require_controller(controller, Avocado2Controller).set_check(enabled)


class Avocado2Controller(AvocadoPlusController):
    """Avocado's second picker has different menus and no alarm list command."""

    _release_before_first_tick = False
    _listen_during_enable = True
    original_plus = False
    sends_all_off = True

    def __init__(self, coordinator: AdjustableBedCoordinator, model: str) -> None:
        if model not in app.PROFILES:
            raise invalid("avocado_2_model")
        super().__init__(coordinator, app.PROFILES[model])
        self._clock_model = model == "P4RN"
        self._version: int | None = None
        self._queries: asyncio.Task[None] | None = None
        self._version_requests = 0
        self._results: dict[str, str] = {}
        self._check_revision = 0
        self._reports: dict[str, Value] = {}
        self._motors_reported: dict[int, dict[str, Value]] = {}
        self._conflicts: set[int] = set()
        self._pending: dict[int, bytes | None] = {}
        self._cache_reset = False
        self._service_changed: Callable[[BleakGATTCharacteristic, bytearray], None] | None = None

    @property
    def supports_clock_sync(self) -> bool:
        return self._clock_model

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        # Some stacks own Generic Attribute internally. Subscribe only when
        # the backend exposes Service Changed. Bleak owns CCCD configuration.
        self._cache_reset = False
        gatt = next((s for s in client.services if s.uuid.lower() == _GATT), None)
        if gatt is not None:
            changed = next(
                (c for c in gatt.characteristics if c.uuid.lower() == _SERVICE_CHANGED), None
            )
            if changed is not None and {"indicate", "notify"}.intersection(changed.properties):

                def reset(_sender: BleakGATTCharacteristic, _data: bytearray) -> None:
                    if self.client is client and self._service_changed is reset:
                        self._cache_reset = True
                        self._reset_notification_state()

                self._service_changed = reset
                async with asyncio.timeout(self._write_timeout_s):
                    await client.start_notify(changed, reset)
        if not session.is_current() or self._cache_reset:
            raise BedNotConnectedError
        self._link = link = select_link(client, avocado_2=True)
        async with asyncio.timeout(self._write_timeout_s):
            await session.async_start_notify()
        if not session.is_current():
            raise BedNotConnectedError
        await self._write_on(
            link,
            codec.function(0, action="deviceFunctionItemExitLimit", single=link.single),
            asyncio.Event(),
            track_command_write=False,
        )
        if self.supports_clock_sync:
            await self._clock(link, session=session)
        await self._probe(link, session, version_one=False)

    def on_disconnect(self) -> None:
        self._service_changed = None
        super().on_disconnect()

    async def _probe(
        self, link: _Link, session: ControllerSession | None, *, version_one: bool
    ) -> None:
        generation = self._notification_generation
        prefix = "deviceFunctionVersionOne" if version_one else "deviceFunctionItem"
        loop = asyncio.get_running_loop()
        tick = loop.time()
        for action, code in app.VERSION_ONE if version_one else app.PROBES:
            tick += app.PROBE_INTERVAL
            await asyncio.sleep(max(0, tick - loop.time()))
            if generation != self._notification_generation or (
                session and not session.is_current()
            ):
                raise BedNotConnectedError
            try:
                await self._write_on(
                    link,
                    codec.function(code, action=prefix + action, single=link.single),
                    asyncio.Event(),
                    track_command_write=False,
                )
            except BleakError, OSError:
                if not version_one:
                    raise
                # settled() gives a write error priority over a concurrent
                # reset. Restore cancellation before advancing the queue.
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise asyncio.CancelledError from None
                self._current_link(link)

    async def _query_version(self, link: _Link) -> None:
        try:
            while self._version_requests:
                self._version_requests -= 1
                await self._probe(link, None, version_one=True)
        except BedNotConnectedError:
            return

    async def _clock(self, link: _Link, *, session: ControllerSession | None = None) -> None:
        if not self.supports_clock_sync:
            raise invalid("clock_sync_not_supported", device_name=self._coordinator.name)
        cancel = asyncio.Event() if session else self._coordinator.cancel_command
        for frame in codec.time_sync(dt_util.now(), build=codec.record_20_len, first_hex=True):
            if session and not session.is_current():
                raise BedNotConnectedError
            await self._write_on(link, frame, cancel, track_command_write=session is None)

    async def sync_clock(self) -> None:
        await self._clock(self._current_link())

    @property
    def normal_controls_available(self) -> bool:
        return self._version != 1

    @property
    def stop_keys(self) -> StopKeys | None:
        # A version 1 bed has none of these keys, and nothing here sets it moving.
        return super().stop_keys if self.normal_controls_available else None

    def _require_normal(self) -> None:
        if not self.normal_controls_available:
            raise invalid("avocado_2_version")

    def controller_button_available(self, key: str) -> bool:
        return self.normal_controls_available

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return () if self.normal_controls_available else ("massage_timer",)

    def validate_button_press(self, key: str) -> None:
        self._require_normal()

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        self._require_normal()

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return self.normal_controls_available and super().is_memory_slot_programmable(memory_num)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        self._require_normal()
        super().validate_hold_control(control, duration_ms)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self._require_normal()

    async def _zone(self, key: Button) -> None:
        # The 2.0 massage widgets are single presses, without a release.
        await self._send(key)

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command[:2] == b"\x6e\x20" and command[3:4] == b"\x05":
            return None  # Schedules can contain private wake times.
        return super()._format_command_trace_payload(command)

    async def _write_on(
        self,
        link: _Link,
        command: bytes,
        cancel: asyncio.Event,
        *,
        before_write: Callable[[], None] | None = None,
        track_command_write: bool = True,
    ) -> None:
        generation = self._notification_generation
        async with self.ble_lock:
            self._current_link(link)
            if cancel.is_set():
                note_frame_skipped()
                raise asyncio.CancelledError
            if generation != self._notification_generation:
                note_frame_skipped()
                raise BedNotConnectedError
            # Version 1 replaces all three normal menus with empty lists.
            # Releases, diagnostic keys and framed alarm records stay independent.
            if (
                track_command_write
                and not self.normal_controls_available
                and len(command) <= 5
                and command
                not in (
                    codec.function(
                        0x10, action="deviceFunctionItemSendStartDetection", single=link.single
                    ),
                    codec.function(0, single=link.single),
                )
            ):
                note_frame_skipped()
                raise invalid("avocado_2_version")
            if track_command_write:
                admit_frame(cancel)
            if before_write is not None:
                before_write()
            response = self._cache_reset or "write-without-response" not in link.tx.properties
            self._record_command_trace(
                link.tx.uuid, command, characteristic=link.tx, response=response
            )

            async def write() -> None:
                self._frame_submitted(command)
                async with asyncio.timeout(self._write_timeout_s):
                    await link.client.write_gatt_char(link.tx, command, response=response)
                self._frame_written(command)
                if track_command_write:
                    note_frame_written(cancel)
                else:
                    note_write_not_counted()

            await settled(write(), eager_start=True)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "avocado_detection",
                "avocado_detection",
                _set_check,
                state_key=CHECK_RUNNING,
                assumed_state=True,
                icon="mdi:stethoscope",
                available_fn=lambda ctrl: require_controller(
                    ctrl, Avocado2Controller
                )._subscriptions.get("detection_available", False),
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        alarms = super().controller_state_sensor_specs if self.supports_clock_sync else ()
        return (
            *alarms,
            ControllerStateSensorSpec(
                "avocado_check",
                "avocado_check",
                CHECK,
                "mdi:stethoscope",
                attribute_keys=(RESULTS,),
            ),
        )

    async def set_check(self, enabled: bool) -> None:
        link = self._current_link()
        revision: int | None = None
        frame = codec.function(
            0x10 if enabled else 0,
            action="deviceFunctionItemSendStartDetection" if enabled else "",
            single=link.single,
        )

        def admit() -> None:
            nonlocal revision
            if not self._subscriptions.get("detection_available"):
                raise invalid("avocado_2_detection")
            revision = self._check_revision
            if enabled:
                self._results.clear()
                self.forward_controller_state_update(RESULTS, {})

        # A stopped report can arrive before the Start write settles.
        with self.sent_state(
            CHECK_RUNNING(enabled),
            is_current=lambda: self._link is link and self._check_revision == revision,
        ):
            await self._write_on(link, frame, self._coordinator.cancel_command, before_write=admit)

    def _cancel_queries(self) -> None:
        self._version_requests = 0
        if self._queries is not None:
            self._queries.cancel()
            self._queries = None

    def _reset_notification_state(self) -> None:
        self._cancel_queries()
        self._check_revision += 1
        if self._link is None:
            self._version = None
            self.forward_controller_state_update(VERSION, None)
        self._reports.clear()
        self._motors_reported.clear()
        self._results.clear()
        self._conflicts.clear()
        self._pending.clear()
        self.forward_controller_state_updates(CHECK(None), CHECK_RUNNING(None), RESULTS({}))
        super()._reset_notification_state()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {**self._subscriptions, **self._reports, "motors": self._motors_reported.copy()}

    def _accept(self, frame: bytes) -> None:
        if event := EXACT.get(frame.hex()):
            if event == "detection_available" and event not in self._subscriptions:
                self._subscriptions[event] = True
                self.forward_controller_state_update(CHECK_RUNNING, False)
                return
            self._subscriptions[event] = True
            if self.supports_clock_sync and event == "clock_available":
                self._reported.set()
                self.forward_controller_state_update(CLOCK, "available")
        elif len(frame) == 5 and frame[1] == 0x90:
            tag, value = frame[2:4]
            fields = common(frame, massage_msb_first=True)
            if tag == 0:
                self._version = value
                self.forward_controller_state_update(VERSION, value)
                if value == 1 and self._link is not None:
                    self._version_requests += 1
                    if self._queries is None or self._queries.done():
                        self._queries = asyncio.create_task(self._query_version(self._link))
            if tag == 0xC2:
                status = _CHECK_STATES.get(value >> 4, "start")
                if status == "stop":
                    self._check_revision += 1
                    self.forward_controller_state_updates(CHECK(status), CHECK_RUNNING(False))
                else:
                    self.forward_controller_state_update(CHECK, status)
            elif 0xC3 <= tag <= 0xC6:
                number = value >> 4
                part = {3: "motor", 4: "massage", 5: "under_bed_light", 6: "usb"}[tag & 15]
                if tag >= 0xC5 or 1 <= number <= (5 if tag == 0xC3 else 2):
                    name = part if tag >= 0xC5 else f"{part}_{number}"
                    self._results[name] = str(fields["status"])
                    self.forward_controller_state_update(RESULTS, self._results.copy())
            elif "no" in fields:
                self._motors_reported[(tag & 15) >> 2] = fields
            else:
                self._reports.update(fields)
        elif len(frame) >= 7 and frame[1] == 0x20:
            self._extended(frame)

    def _extended(self, frame: bytes) -> None:
        group, sub, direction = frame[3:6]
        if group == 10 and 1 <= sub <= 6:
            self._reports["check_channel"] = sub
            return
        if direction not in (2, 3):
            return
        if (group, sub) == (5, 1):
            if (
                self.supports_clock_sync
                and self._subscriptions.get("clock_available")
                and len(frame) >= 13
            ):
                self._row(direction, RepeatAlarm(*frame[6:12]))
            return
        if (group, sub) == (6, 3):
            return  # Never retain a paired device's name.
        # Some decoder branches also accept a checksum in place of the
        # final field. Keep only complete payloads and actual optional values.
        minimum = {
            (1, 2): 11,
            (1, 3): 10,
            (2, 1): 9,
            (4, 1): 11,
            (4, 2): 10,
            (6, 4): 10,
            (6, 5): 10,
            (13, 2): 11,
            (13, 5): 11,
            (13, 7): 22,
            (13, 9): 13,
            (16, 2): 10,
            (17, 2): 10,
            (17, 3): 10,
            (17, 5): 8,
        }
        if len(frame) < minimum.get((group, sub), 9):
            return
        if values := extended(frame):
            if (group, sub) == (1, 2):
                if len(frame) < 12:
                    values.pop("angle", None)
                if len(frame) < 14:
                    values.pop("monitorHeight", None)
            if group == 9 and sub in (3, 4):
                self._reports.update(values)
            else:
                self._reports[f"report_{group}_{sub}"] = values

    def _row(self, direction: int, row: RepeatAlarm) -> None:
        slot = row.slot
        if not 1 <= slot <= 7 or slot in self._conflicts:
            return
        previous = self._records.get(slot)
        if slot in self._pending:
            if row.encode() != self._pending[slot] or (
                direction == 3 and slot not in self._occupied
            ):
                return
            del self._pending[slot]
        elif (direction == 3 and previous is None) or previous == row:
            return
        # Two different list rows for one slot cannot be addressed separately.
        if (direction == 2 and previous is not None) or row.hour >= 24 or row.minute >= 60:
            self._conflicts.add(slot)
            self._records.pop(slot, None)
        else:
            self._records[slot] = row
        self._occupied.add(slot)
        self._slot_revision[slot] += 1
        self._reported.set()
        self._publish_records()

    async def _read_slot(self, link: _Link, slot: int) -> None:
        # P4RN can send its rows after the clock reply. There is no list request.
        await self._wait_for_report(link, lambda: slot in self._records or slot in self._conflicts)

    def _admit_alarm_write(self, slot: int, packet: bytes, *, delete: bool) -> None:
        # Invalidate before submission. A report can arrive before the GATT
        # completion, and a failed or interrupted write leaves the slot unknown.
        self._pending[slot] = None if delete else packet
        self._slot_revision[slot] += 1
        if self._records.pop(slot, None) is not None:
            self._publish_records()
        if delete:
            self._occupied.discard(slot)

    def _is_schedule(self, alarm: AlarmRequest) -> bool:
        return alarm.enabled or alarm.time_provided

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not self.supports_clock_sync or not alarm.slot_provided:
            raise invalid("alarm_slot_required", device_name=self._coordinator.name)
        if self._is_schedule(alarm) and not alarm.confirm_slot_overwrite:
            raise invalid("avocado_2_confirm_slot")
        super().validate_alarm(alarm)

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if alarm.slot in self._conflicts:
            return None
        return super().alarm_record_identity(alarm)


async def build_controller(ctx: BuildContext) -> Avocado2Controller:
    return Avocado2Controller(ctx.coordinator, ctx.variant or "")
