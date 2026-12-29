"""Sleep Spa's direct Nordic UART receiver session and motor commands."""

from __future__ import annotations

import asyncio
import math
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import okin_5a, okin_cb37, okin_nframe
from ...command_scheduler import note_frame_skipped, recheck_next_frame
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...errors import BedModelMismatchError, BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import easy_rest
from ...profiles import sleep_spa as app
from ...profiles.easy_rest import Receiver
from ..base import BedController
from ..cancellation import attempt_all, cancellable
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerMotorHoldSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from ..running_position import only_releases
from ..starcode.dialect import manufacturer_dialect
from ..starcode.m1x12_protocol import clock_packet
from ..uart_roles import device_info_characteristic
from . import alarms
from .features import MOVING, SleepSpaFeatures
from .transport import require_gatt_roles, require_receiver

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext

_INTERVAL = 0.1
_WRITE_TIMEOUT = 2.0
_SPEAKER_STATUS_TIMEOUT = 2.0
_STATUS_TIMEOUT = 2.0
_AXIS = {motor: index for index, motor in enumerate(app.MOTORS)}
_POSITION_OFFSETS = (4, 6, 8, 10)


class SleepSpaController(SleepSpaFeatures):
    """A receiver previously selectable on the S5000 or S9000 Sleep Spa app."""

    _write_with_response = False
    position_frames = frozenset(
        key.frame(star) for key in app.PRESETS.values() for star in (False, True)
    )
    motor_frames = frozenset(
        key.frame(star) for pair in app.MOTORS.values() for key in pair for star in (False, True)
    )

    def __init__(
        self, coordinator: AdjustableBedCoordinator, receiver: Receiver, product: str,
        platform_name: str
    ) -> None:
        super().__init__(coordinator)
        self.receiver = receiver
        self.product = product
        self.platform_name = platform_name
        self.j47 = receiver == Receiver.J47
        self.f23 = receiver in app.F23_RECEIVERS
        self.cb37 = receiver == Receiver.CB37
        self.sonic = receiver.cb25 and product != "s5000"
        self.acoustic = self.sonic and self.f23
        self.normal_massage = (receiver.cb25 or self.cb37) and product == "s5000"
        self.motors = tuple(app.MOTORS)[:app.motor_count(receiver, product)]
        self._cb37_retry: asyncio.TimerHandle | None = None
        self._cb37_task: asyncio.Task[None] | None = None
        self._cb37_queue: deque[bytes] = deque()
        self._cb37_pages: set[int] = set()
        self._cb37_requested: set[int] = set()
        self._light_correction: asyncio.Task[None] | None = None
        self._status_wait: tuple[Callable[[bytes], bool], asyncio.Future[None]] | None = None
        self._checked_alarm: AlarmRequest | None = None
        self.star = False
        self.model: tuple[str, int] | None = None
        self.revision: str | None = None
        self._session: BleakClient | None = None
        self._writer: BleakGATTCharacteristic | None = None
        self._notifier: BleakGATTCharacteristic | None = None
        self._generation = 0
        self._sender_lock = asyncio.Lock()
        self._next_tick = 0.0
        self._last_payload: bytes | None = None
        self._last_notification = 0.0
        self._positions: dict[str, int] = {}
        self._extra_positions: tuple[int, int] | None = None
        self._progress_reply = asyncio.Event()
        self._progress_reply.set()
        self._progress_active = False
        self._progress_axis: str | None = None
        self._awaiting_replacement_report = False

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(hold="latched" if self.cb37 else "stream")

    @property
    def control_characteristic_uuid(self) -> str:
        return app.TRANSPORT.write_uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return True

    @property
    def supports_direct_position_control(self) -> bool:
        return self.receiver.cb25

    supports_position_feedback = supports_direct_position_control

    def can_skip_direct_position(self, motor: str) -> bool:
        return motor != self._progress_axis and not self._position_may_run

    @property
    def supports_combined_position_control(self) -> bool:
        return self.receiver.cb25

    @property
    def supports_clock_sync(self) -> bool:
        return self.f23 or self.cb37 or (
            self.receiver == Receiver.CB254202 and (
                self.product != "s9000ai" or self.advanced_alarm_layout
            )
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        return self.receiver == Receiver.CB254202 or self.acoustic

    @property
    def version(self) -> int:
        try:
            return int(self.revision or "")
        except ValueError:
            return 0

    @property
    def advanced_alarm_layout(self) -> bool:
        return self.f23 or (
            self.receiver == Receiver.CB254202
            and self.product != "s5000"
            and 150 <= self.version < 200
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self.advanced_alarm_layout:
            music_version = int("".join(filter(str.isdecimal, self.revision or "")) or "0")
            return alarms.advanced_capability(
                basic=not self.sonic,
                wake_only=self.receiver == Receiver.CB254202 and self.product == "s9000",
                alternate_music=150 <= music_version < 200,
            )
        if self.receiver == Receiver.CB254202 and self.product != "s9000ai":
            return alarms.ORDINARY
        return None

    def _alarm_slot(self, alarm: AlarmRequest) -> int:
        if self.receiver == Receiver.CB254202 and self.product == "s9000":
            return 1
        return alarm.slot - 1

    def _validate_alarm_conflict(self, alarm: AlarmRequest) -> None:
        if self.advanced_alarm_layout and alarm.enabled:
            other = self._advanced_alarm_records.get(1 - self._alarm_slot(alarm))
            if other is not None and other[7:9] == bytes((alarm.hour, alarm.minute)):
                if self._reported_alarm_enabled.get(1 - self._alarm_slot(alarm), False):
                    raise invalid("sleep_spa_alarm_conflict")

    def _alarm_frame(self, alarm: AlarmRequest) -> bytes:
        if self.advanced_alarm_layout:
            slot = self._alarm_slot(alarm)
            return alarms.advanced_setting(
                alarm, slot, self._advanced_alarm_records.get(slot), basic=not self.sonic,
            )
        return alarms.ordinary_setting(alarm, self._ordinary_alarm_record)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self._checked_alarm = None
        advanced = self.advanced_alarm_layout
        await self._request_status(
            self._alarm_query(),
            lambda data: data.startswith(b"\xa5\x0c") and len(data) >= (25 if advanced else 17),
            "sleep_spa_alarm_state_unknown",
        )
        self._validate_alarm_conflict(alarm)
        self._checked_alarm = alarm

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None:
            raise self.not_supported("set_alarm")
        if self._checked_alarm != alarm:
            # Sequential pairs can reconnect between checking and writing.
            await self.check_alarm(alarm)
        self._checked_alarm = None
        self._validate_alarm_conflict(alarm)
        if alarm.enabled:
            await self._send((self._clock_frame(alarm.reference_time),), track=False)
            recheck_next_frame()
        await self._send(
            (partial(self._alarm_frame, alarm),),
            before_frame=partial(self._validate_alarm_conflict, alarm),
        )
        await self._send((self._alarm_query(),), track=False)

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return self._progress_active or super().reconnect_for_explicit_stop

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "receiver": self.receiver.value,
            "manufacturer_branch": "star" if self.star else "bitmap",
            "model": self.model,
            "software_revision": self.revision,
            "additional_positions": self._extra_positions,
            **self.accessory_diagnostics,
        }

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        write, notify, revision = require_gatt_roles(client, self.receiver)

        self._generation += 1
        generation = self._generation
        self._notify_callback = callback
        self._session = client
        self._writer, self._notifier = write, notify

        def receive(_characteristic: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._owns(client, generation):
                self._receive(bytes(data))

        subscribed = False
        try:
            if revision is not None and self.receiver not in (Receiver.CB37, Receiver.DOT) and "read" in revision.properties:
                raw_revision = await self._read_information(
                    client, revision, timeout=5 if self.receiver == Receiver.ELEVATE else 2,
                )
                self.revision = "".join(map(chr, raw_revision)) or None
                if self.receiver == Receiver.ELEVATE:
                    self.forward_controller_state_update(self.revision_key, self.revision)
            if notify is not None:
                await client.start_notify(notify, receive)
                subscribed = True
            manufacturer = (
                device_info_characteristic(client.services, "manufacturer_name")
                if self.receiver.cb25 else None
            )
            raw_manufacturer = (
                await self._read_information(client, manufacturer, timeout=2)
                if manufacturer is not None
                else b""
            )
            if not self._owns(client, generation):
                raise BedNotConnectedError
            self.star = self.receiver == Receiver.ELEVATE or manufacturer_dialect(raw_manufacturer) == "star"
            self._next_tick = asyncio.get_running_loop().time() + _INTERVAL
            startup = (okin_5a.WAKE,) if self.star else ()
            if self.f23:
                startup = (*startup, clock_packet(dt_util.now()))
            if self.cb37 and write is not None:
                startup = (okin_cb37.QUERY_CONFIG, self._clock_frame(), okin_cb37.QUERY_SOFTWARE)
            await self._send(startup, cancel_event=asyncio.Event(), track=False)
            if self.cb37 and write is not None:
                self._schedule_cb37_retry(client, generation)
        except BaseException:
            if subscribed and self._owns(client, generation):
                await self.stop_notify()
            elif self._session is client and self._generation == generation:
                self.on_disconnect()
            raise

    @staticmethod
    async def _read_information(
        client: BleakClient, characteristic: BleakGATTCharacteristic, *, timeout: float
    ) -> bytes:
        try:
            return bytes(await asyncio.wait_for(client.read_gatt_char(characteristic), timeout))
        except BleakError, TimeoutError, OSError:
            return b""

    def _owns(self, client: BleakClient, generation: int) -> bool:
        return (
            self._session is client
            and self.client is client
            and self._generation == generation
            and client.is_connected
        )

    def on_disconnect(self) -> None:
        self._generation += 1
        self._session = None
        self._writer = self._notifier = None
        self._positions.clear()
        self._extra_positions = None
        self._last_payload = None
        self._acknowledge_target()
        self._progress_active = False
        self.model = None
        self.revision = None
        self.star = False
        self._reset_accessory_state()
        if self._cb37_retry is not None:
            self._cb37_retry.cancel()
            self._cb37_retry = None
        if self._cb37_task is not None:
            self._cb37_task.cancel()
            self._cb37_task = None
        self._cb37_queue.clear()
        self._cb37_pages.clear()
        self._cb37_requested.clear()
        if self._light_correction is not None and self._light_correction is not asyncio.current_task():
            self._light_correction.cancel()
        if self._audio_reply is not None and not self._audio_reply.done():
            self._audio_reply.set_result(None)
        if self._status_wait is not None and not self._status_wait[1].done():
            self._status_wait[1].set_result(None)
        self._checked_alarm = None
        self.accessory_diagnostics.clear()

    async def stop_notify(self) -> None:
        client, notifier = self._session, self._notifier
        self.on_disconnect()
        self._notify_callback = None
        if client is not None and notifier is not None and client.is_connected:
            await client.stop_notify(notifier)

    def _queue_cb37(self, frames: Sequence[bytes], client: BleakClient, generation: int) -> None:
        self._cb37_queue.extend(frames)
        if self._cb37_task is not None:
            return

        async def send() -> None:
            try:
                cancel = asyncio.Event()
                with suppress(BedNotConnectedError, BleakError, OSError, TimeoutError):
                    while self._owns(client, generation) and self._cb37_queue:
                        # A waiting STOP takes the sender after the outstanding write.
                        await self._send(
                            (self._cb37_queue.popleft(),), cancel_event=cancel, track=False,
                            owner=(client, generation),
                        )
            finally:
                if self._cb37_task is asyncio.current_task():
                    self._cb37_task = None

        self._cb37_task = self._coordinator.hass.async_create_background_task(
            send(), "Sleep Spa configuration",
        )

    def _schedule_cb37_retry(self, client: BleakClient, generation: int) -> None:
        def retry() -> None:
            self._cb37_retry = None
            if self._owns(client, generation):
                self._cb37_pages.clear()
                self._cb37_requested.clear()
                self._queue_cb37((okin_cb37.QUERY_CONFIG,), client, generation)

        self._cb37_retry = asyncio.get_running_loop().call_later(12, retry)

    def _receive_cb37(self, data: bytes) -> None:
        notice = okin_cb37.configuration_notice(data)
        if notice is not None:
            page, mask = notice
            self._cb37_pages.add(page)
            self.accessory_diagnostics["configuration_loaded"] = len(self._cb37_pages) == mask.bit_count()
            self._accept_cb37_config(data, page)
            pages = {
                index for index in range(2, 9)
                if mask & (1 << (index - 1))
            } - self._cb37_pages - self._cb37_requested
            if pages and self._writer is not None and self._session is not None:
                self._cb37_requested.update(pages)
                frames = tuple(okin_cb37.configuration(index) for index in sorted(pages))
                self._queue_cb37(frames, self._session, self._generation)
        else:
            self._apply_cb37_report(data)

    def _schedule_light_correction(self, mode: str) -> None:
        if self._light_correction is not None or self._session is None or self._writer is None:
            return
        client, generation = self._session, self._generation

        async def correct(_controller: BedController) -> None:
            if self._owns(client, generation):
                await self._set_light_mode(mode)

        async def run() -> None:
            try:
                with suppress(BedNotConnectedError, BleakError, OSError, TimeoutError):
                    await self._coordinator.async_execute_controller_command(
                        correct, cancel_running=False, read_positions_after_operation=False,
                        admit_if=lambda: self._owns(client, generation),
                        expected_controller=self,
                    )
            finally:
                self._light_correction = None

        self._light_correction = self._coordinator.hass.async_create_background_task(
            run(), "Sleep Spa light mode",
        )

    def _receive(self, data: bytes) -> None:
        self.forward_raw_notification(app.TRANSPORT.notify_uuid, data)
        if self.cb37 and self._old_brightness_echo(data):
            return
        loop = asyncio.get_running_loop()
        now = loop.time()
        position_report = self.receiver.cb25 and len(data) >= 18 and data.startswith(b"\xa5\x0d")
        duplicate = data == self._last_payload and now - self._last_notification < 0.2
        if self._status_wait is not None:
            accepts, reply = self._status_wait
            if not reply.done() and accepts(data):
                self._last_payload, self._last_notification = data, now
                if self.cb37:
                    self._apply_cb37_report(data, requested=True)
                else:
                    self.apply_accessory_report(data)
                reply.set_result(None)
                return
        if duplicate:
            # A requested status can match the last report exactly.
            if self._audio_reply is not None and len(data) >= 23 and data.startswith(b"\xa5\x0e"):
                self._audio_report(data, duplicate=True)
            if self.receiver in (Receiver.CB25_STAR, Receiver.CB254202) and data.startswith(b"\xa5\x0c"):
                self._receive_alarm(data)
            if not (position_report and self._awaiting_replacement_report):
                if position_report and self._progress_axis is not None:
                    # Admit the next axis without retiring a possibly moving target.
                    self._progress_reply.set()
                return
        else:
            self._last_payload, self._last_notification = data, now

        if self.receiver == Receiver.ELEVATE:
            return
        if self.cb37:
            self._receive_cb37(data)
        elif self.receiver == Receiver.DOT:
            self._receive_cb24(data)
        elif position_report:
            if not duplicate:
                for motor, offset in zip(app.MOTORS, _POSITION_OFFSETS, strict=True):
                    value = min(data[offset], 100)
                    self._positions[motor] = value
                    if self._notify_callback is not None and motor in self.motors:
                        self._notify_callback(motor, float(value))
                self._extra_positions = (min(data[5], 100), min(data[7], 100))
            self._acknowledge_target()
            if not duplicate:
                self.forward_controller_state_update(MOVING, data[17] != 0)
            if data[17] == 0:
                self._progress_active = False
                self._position_ended()
        elif self.j47 and len(data) >= 6 and data.startswith(b"\x5a\xbc\x10"):
            if (model := app.MODEL_INFO.get(data[3])) is not None:
                self.model = model
                self.forward_controller_state_update(self.model_key, model[0])
        else:
            self.apply_accessory_report(data)

    async def _send(
        self,
        frames: Sequence[bytes | Callable[[], bytes]],
        *,
        repeat_count: int = 1,
        cancel_event: asyncio.Event | None = None,
        track: bool = True,
        owner: tuple[BleakClient, int] | None = None,
        progress_axis: str | None = None,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        before_frame: Callable[[], None] | None = None,
    ) -> None:
        if not frames:
            return
        cancel = self._coordinator.cancel_command if cancel_event is None else cancel_event
        client, generation = owner if owner is not None else (self._session, self._generation)
        writer = self._writer
        if client is None or writer is None:
            raise BedNotConnectedError

        def check_owner() -> None:
            if not self._owns(client, generation):
                raise BedNotConnectedError
            if before_frame is not None:
                before_frame()

        async with self._sender_lock:
            loop = asyncio.get_running_loop()
            for tick in range(repeat_count):
                for frame in frames:
                    if cancel.is_set():
                        note_frame_skipped()
                        return
                    now = loop.time()
                    if self._next_tick < now:
                        missed = math.floor((now - self._next_tick) / _INTERVAL) + 1
                        self._next_tick += missed * _INTERVAL
                    if tick and deadline is not None and self._next_tick > deadline:
                        return
                    await asyncio.sleep(max(0, self._next_tick - now))
                    command, factory = (frame, None) if isinstance(frame, bytes) else (b"", frame)
                    await self._write_gatt_with_retry(
                        app.TRANSPORT.write_uuid,
                        command,
                        response=False,
                        cancel_event=cancel,
                        expected_client=client,
                        characteristic=writer,
                        before_write=check_owner,
                        command_factory=factory,
                        track_command_write=track,
                        settle_write=True,
                        write_timeout=_WRITE_TIMEOUT,
                        on_submit=partial(self._progress_submitted, progress_axis)
                        if progress_axis is not None
                        else on_submit,
                    )
                    self._next_tick += _INTERVAL

    async def _request_status(
        self, frame: bytes, accepts: Callable[[bytes], bool], error_key: str,
        *, track: bool = False,
    ) -> None:
        client, generation = self._session, self._generation
        if client is None:
            raise BedNotConnectedError
        loop = asyncio.get_running_loop()
        reply: asyncio.Future[None] = loop.create_future()
        pending = (accepts, reply)

        def submitted() -> None:
            self._status_wait = pending

        async def wait_for_reply() -> None:
            await reply

        cancel = self._coordinator.cancel_command
        try:
            await self._send((frame,), track=track, owner=(client, generation), on_submit=submitted)
            async with asyncio.timeout(_STATUS_TIMEOUT):
                await cancellable(wait_for_reply(), cancel)
            if not self._owns(client, generation):
                raise BedNotConnectedError
        except TimeoutError:
            raise invalid(error_key) from None
        finally:
            if self._status_wait is pending:
                self._status_wait = None
            reply.cancel()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send((command,), repeat_count=repeat_count, cancel_event=cancel_event)

    async def _released(
        self,
        frame: bytes,
        count: int,
        *,
        star: bool | None = None,
        duration_ms: int | None = None,
        owner: tuple[BleakClient, int] | None = None,
    ) -> None:
        client, generation = owner if owner is not None else (self._session, self._generation)
        if client is None:
            raise BedNotConnectedError
        stop = self._stop_frame() if star is None else app.STOP.frame(star)

        async def release() -> None:
            if self._owns(client, generation):
                await self._send(
                    (stop,), cancel_event=asyncio.Event(), track=False, owner=(client, generation)
                )

        async with self.releasing(release):
            deadline = (
                asyncio.get_running_loop().time() + duration_ms / 1000
                if duration_ms is not None
                else None
            )
            await self._send(
                (frame,), repeat_count=count, owner=(client, generation), deadline=deadline
            )

    async def _use_bluetooth_input(self) -> None:
        client, generation = self._session, self._generation
        if client is None:
            raise BedNotConnectedError
        owner = (client, generation)
        cancel = self._coordinator.cancel_command
        reply = asyncio.get_running_loop().create_future()

        def expect_reply() -> None:
            self._audio_reply = reply

        try:
            await self._send(
                (okin_5a.request(0xE0),), track=False, owner=owner, on_submit=expect_reply
            )
            if cancel.is_set():
                note_frame_skipped()
                return
            try:
                source = await asyncio.wait_for(reply, _SPEAKER_STATUS_TIMEOUT)
            except TimeoutError:
                raise invalid("sleep_spa_audio_input_unknown") from None
        finally:
            if self._audio_reply is reply:
                self._audio_reply = None
            reply.cancel()
        if not self._owns(client, generation):
            raise BedNotConnectedError
        if source == "usb":
            await self._send((okin_5a.command(0x31, 0x40),), owner=owner)
        elif source == "internal":
            await self._set_noise("off", owner=owner)

    async def stop_all(self) -> None:
        client = self._session
        if client is None:
            raise BedNotConnectedError
        release = self._stop_frame()
        frames = (release,)
        if self.receiver.cb25 and not only_releases():
            frames += (self._position_frame(7, 0),)
        generation = self._generation

        async def send_stop(frame: bytes) -> None:
            await self._send((frame,), cancel_event=asyncio.Event(), owner=(client, generation))

        self._acknowledge_target()
        await attempt_all(partial(send_stop, frame) for frame in frames)
        self._progress_active = False

    async def _move(self, axis: str, direction: int, duration_ms: int | None = None) -> None:
        if axis not in self.motors:
            raise self.not_supported(axis)
        self._acknowledge_target()
        if self.cb37:
            await self._hold_cb37(axis, direction, duration_ms)
            return
        if self.receiver == Receiver.ELEVATE:
            frame = okin_5a.command(0x40 + 2 * _AXIS[axis] + direction)
        else:
            frame = app.MOTORS[axis][direction].frame(self.star)
        await self._released(
            frame,
            self.motor_pulse_settings()[0] if duration_ms is None else math.ceil(duration_ms / 100),
            duration_ms=duration_ms,
        )

    async def _hold_cb37(self, axis: str, direction: int, duration_ms: int | None) -> None:
        client, generation = self._session, self._generation
        if client is None:
            raise BedNotConnectedError
        owner = (client, generation)
        cancel = self._coordinator.cancel_command

        async def release() -> None:
            if self._owns(*owner):
                await self._send(
                    (okin_cb37.STOP,), cancel_event=asyncio.Event(), owner=owner, track=False,
                )

        async with self.releasing(release):
            frame = okin_cb37.motion(app.MOTORS[axis][direction].bitmap)
            loop = asyncio.get_running_loop()
            submitted_at: float | None = None

            def submitted() -> None:
                nonlocal submitted_at
                if submitted_at is None:
                    submitted_at = loop.time()

            seconds = duration_ms / 1000 if duration_ms is not None else self.motor_pulse_settings()[0] / 10
            await self._send((frame,), owner=owner, on_submit=submitted)
            if submitted_at is not None and loop.time() < submitted_at + seconds:
                with suppress(TimeoutError):
                    async with asyncio.timeout_at(submitted_at + seconds):
                        await cancel.wait()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        motors = tuple(
            f"{axis}_{direction}" for axis in self.motors for direction in ("up", "down")
        )
        return motors + tuple(app.VOLUME_KEYS) if self.acoustic else motors

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 100 <= duration_ms <= 60_000:
            raise self.not_supported(control)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        duration_ms = self.leased_hold_ms(duration_ms)
        if control in app.VOLUME_KEYS:
            await self._released(
                okin_5a.command(app.VOLUME_KEYS[control], 0x40),
                math.ceil(duration_ms / 100),
                duration_ms=duration_ms,
            )
        else:
            axis, direction = control.rsplit("_", 1)
            await self._move(axis, int(direction == "down"), duration_ms)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key=motor,
                translation_key=f"sleep_spa_{motor}",
                open_fn=spec.open_fn,
                close_fn=spec.close_fn,
                stop_fn=spec.stop_fn,
                position_key=motor,
                hold=ControllerMotorHoldSpec(
                    up_control=f"{motor}_up",
                    down_control=f"{motor}_down",
                    start_delay_ms=100,
                    release_delay_ms=0,
                    press_hold_ms=None,
                ),
            )
            for motor in self.motors
            for spec in (self._position_spec(motor),)
        )

    @staticmethod
    def _position_spec(axis: str) -> PositionNumberSpec:
        spec = build_position_number_spec(axis, max_value=100, unit=POSITION_UNIT_PERCENT)
        return replace(
            spec, translation_key=f"sleep_spa_{axis}_position", motor=f"sleep_spa_{axis}"
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(self._position_spec(motor) for motor in self.motors) if self.receiver.cb25 else ()

    async def read_positions(self, motor_count: int = 2) -> None:
        if self.receiver.cb25:
            await self._send((self._query(0xD0),), track=False)

    def _query(self, code: int) -> bytes:
        return (okin_5a.request if self.star else okin_nframe.request)(code)

    def _position_frame(self, axis: int, value: int) -> bytes:
        builder = okin_5a.position_target if self.star else okin_nframe.position_target
        return builder(axis, value)

    def _acknowledge_target(self) -> None:
        self._progress_axis = None
        self._awaiting_replacement_report = False
        self._progress_reply.set()

    def _progress_submitted(self, axis: str) -> None:
        self._position_started()
        self._progress_active = True
        self._progress_axis = axis
        self._progress_reply.clear()

    def _replacement_stop_submitted(self) -> None:
        self._awaiting_replacement_report = True
        self._progress_reply.clear()

    async def _wait_for_progress(self, axis: str) -> None:
        try:
            await asyncio.wait_for(self._progress_reply.wait(), timeout=2)
        except TimeoutError:
            raise invalid("position_feedback_missing", motor=axis) from None

    async def set_motor_position(self, motor: str, position: int) -> None:
        await self.set_motor_positions({motor: position})

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        if not self.receiver.cb25 or any(
            axis not in self.motors or not 0 <= target <= 100 for axis, target in positions.items()
        ):
            raise self.not_supported("position target")
        client, generation = self._session, self._generation
        if client is None:
            raise BedNotConnectedError
        owner = (client, generation)
        cancel = self._coordinator.cancel_command

        def ready() -> bool:
            if cancel.is_set():
                note_frame_skipped()
                return False
            if not self._owns(*owner):
                raise BedNotConnectedError
            return True

        if missing := positions.keys() - self._positions.keys():
            self._progress_reply.clear()
            await self.read_positions()
            await self._wait_for_progress(next(iter(sorted(missing))))
        missing = positions.keys() - self._positions.keys()
        if missing:
            if not self._owns(client, generation):
                raise BedNotConnectedError
            raise invalid("position_feedback_missing", motor=next(iter(sorted(missing))))
        # A matching axis in this group should only stop movement from an earlier request.
        replace_previous = self._position_may_run
        for axis, target in positions.items():
            pending_on_axis = axis == self._progress_axis
            # Either running or stopped feedback admits the next set point.
            if not pending_on_axis and not cancel.is_set():
                await self._wait_for_progress(axis)
            if not ready():
                return
            if pending_on_axis or (
                replace_previous
                and self._position_may_run
                and abs(self._positions[axis] - target) < 5
            ):
                try:
                    await self._send(
                        (self._position_frame(7, 0),),
                        owner=owner,
                        on_submit=self._replacement_stop_submitted,
                    )
                    if not cancel.is_set():
                        await self._wait_for_progress(axis)
                finally:
                    self._awaiting_replacement_report = False
                if not ready():
                    return
                replace_previous = False
            if abs(self._positions[axis] - target) >= 5:
                await self._send(
                    (self._position_frame(_AXIS[axis], target),),
                    owner=owner,
                    progress_axis=axis,
                )
                replace_previous = False

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise self.not_supported("clock synchronization")
        await self._send((self._clock_frame(),))

    def _clock_frame(self, now: datetime | None = None) -> bytes:
        return easy_rest.clock_frame(
            now if now is not None else dt_util.now(), self.receiver, star=self.star, version=self.version,
        )

    def _stop_frame(self) -> bytes:
        return easy_rest.stop_frame(self.receiver, self.star)

    async def _preset(self, name: str) -> None:
        self._acknowledge_target()
        if not self.receiver.cb25:
            if name != "flat":
                raise self.not_supported(name)
            await self._send((easy_rest.flat_frame(self.receiver, self.star),))
            return
        await self._released(app.PRESETS[name].frame(self.star), 3)

    async def save_position(self, name: str) -> None:
        if not self.receiver.cb25 or name not in app.SAVE:
            raise self.not_supported("save position")
        await self._released(app.SAVE[name].frame(self.star), 55)

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_lounge(self) -> None:
        await self._preset("reading")

    async def preset_memory(self, memory_num: int) -> None:
        if memory_num not in (1, 2) or not self.receiver.cb25:
            raise self.not_supported(f"memory {memory_num}")
        await self._preset(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self.save_position(f"memory_{memory_num}")

    async def move_back_up(self) -> None:
        await self._move("back", 0)

    async def move_back_down(self) -> None:
        await self._move("back", 1)

    async def move_legs_up(self) -> None:
        await self._move("legs", 0)

    async def move_legs_down(self) -> None:
        await self._move("legs", 1)

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar", 0)

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar", 1)

    async def move_neck_up(self) -> None:
        await self._move("pillow", 0)

    async def move_neck_down(self) -> None:
        await self._move("pillow", 1)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = stop_all
    move_head_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all
    move_lumbar_stop = stop_all
    move_neck_stop = stop_all
    move_pillow_up = move_neck_up
    move_pillow_down = move_neck_down
    move_pillow_stop = stop_all


async def build_controller(ctx: BuildContext) -> BedController:
    saved = ctx.data.get(CONF_BLE_DEVICE_NAME)
    observed = ctx.advertisement_local_name or ctx.advertisement_name or ctx.live_device_name
    receiver = require_receiver(
        saved, observed, ctx.manufacturer_data,
        historical=ctx.variant == app.HISTORICAL_VARIANT,
        saved_entry=True,
    )
    product = ctx.data.get(CONF_PRODUCT_TYPE)
    if not isinstance(product, str) or product not in app.PRODUCTS:
        raise BedModelMismatchError("sleep_spa_saved_receiver")
    platform_name = ctx.live_device_name or observed or str(saved)
    if app.saved_receiver(platform_name) is None and app.saved_receiver(observed) is None:
        platform_name = str(saved)
    return SleepSpaController(ctx.coordinator, receiver, product, platform_name)
