"""Manual DANDY HOME controls on an owner-confirmed Nordic UART receiver."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakKeyDictionary, WeakSet

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ..alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ..bluetooth_freshness import async_freshest_raw_advertisements
from ..codec.okin_nframe import frame40
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import (
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from ..errors import BedNotConnectedError, failed, invalid, setup_stopped
from ..profiles import dandy_home as profile
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .cancellation import cancellable, settled
from .catalog_buttons import Kind, catalog_button, save_button
from .entity_specs import ControllerButtonSpec, MotorControlSpec
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from .running_position import RunningPosition

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..command_scheduler import CommandContext, StreamMember
    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities
    from .base import ControllerSession
    from .builder import BuildContext

_ALARM_STATUS_BUTTON: Final = "dandy_home_alarm_status_refresh"
_ALARM: Final = AlarmCapability(
    weekdays=True, wake_actions=tuple(profile.ALARM_POSITIONS),
    confirm_actions=frozenset(profile.ALARM_POSITIONS) - {"flat"},
)
# Keep unresolved STOP state when the coordinator rebuilds its controller.
_UNRESOLVED_STOP: WeakSet[AdjustableBedCoordinator] = WeakSet()
# The alarm the owner last read with Refresh alarm status. Reads the integration
# makes for itself don't count: the owner has not asked about those alarms.
_REVIEWED_ALARM: WeakKeyDictionary[
    AdjustableBedCoordinator, profile.Version6AlarmStatus
] = WeakKeyDictionary()


class _AlarmReplyTimeout(TimeoutError):
    """The acknowledged query got no matching notification."""


def select_writer(client: BleakClient | None, address: str) -> BleakGATTCharacteristic:
    """Resolve a unique ordinary writer on the actual selected receiver."""
    if client is None or not client.is_connected:
        raise BedNotConnectedError()
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("dandy_home_gatt")
    services = [service for service in client.services if service.uuid == NORDIC_UART_SERVICE_UUID]
    if len(services) == 1:
        writers = [
            char for char in services[0].characteristics if char.uuid == NORDIC_UART_WRITE_CHAR_UUID
        ]
        if len(writers) == 1 and "write-without-response" in writers[0].properties:
            return writers[0]
    raise BedNotConnectedError("dandy_home_gatt")


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    generation: int


async def build_controller(ctx: BuildContext) -> BedController:
    if not profile.confirmed_address(
        ctx.coordinator.address, ctx.data.get(CONF_DANDY_HOME_CONFIRMED_ADDRESS)
    ):
        raise setup_stopped("dandy_home_confirmation_required")
    return DandyHomeController(ctx.coordinator)


async def _timed_move(
    controller: BedController, up: bool, duration_ms: int, *, axis: str,
) -> None:
    assert isinstance(controller, DandyHomeController)
    await controller.move(axis, up, duration_ms / 1000)


async def _snooze(controller: BedController) -> None:
    assert isinstance(controller, DandyHomeController)
    await controller.recall("snooze")


async def _refresh_alarm_status(controller: BedController) -> None:
    await require_controller(controller, DandyHomeController).refresh_alarm_status()


class DandyHomeController(RunningPosition):
    """Compose held axes and send releases within the originating BLE session."""

    position_frames = frozenset(map(frame40, profile.PRESETS.values()))
    motor_frames = frozenset(map(frame40, range(1, 0x100)))

    @property
    def execution(self) -> ExecutionCapabilities:
        return profile.EXECUTION

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._stream: tuple[_Link, float] | None = None
        self._released: tuple[_Link, CommandContext] | None = None
        self._alarm_status: profile.Version6AlarmStatus | None = None
        self._alarm_dialect: profile.AlarmDialect | None = None
        self._owned_alarm: profile.Version6AlarmStatus | None = None
        self._once_at: datetime | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return NORDIC_UART_WRITE_CHAR_UUID

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 3

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        button = catalog_button(
            "snooze", "Snooze", _snooze, kind=Kind.PRESET, invalidates_position=True,
        )
        assert button is not None
        return (
            button,
            ControllerButtonSpec(
                _ALARM_STATUS_BUTTON, "Refresh alarm status", _refresh_alarm_status, "mdi:refresh",
                cancel_movement=False, combine_sides=False, diagnostic=True,
                requires_live_connection=True,
            ),
            *(
                save_button(
                    f"dandy_home_save_{preset}", label,
                    lambda ctrl, selected=preset: require_controller(ctrl, DandyHomeController).recall(selected, save=True),
                    scheduler_resource="*",
                )
                for preset, label in (
                    ("flat", "Save flat position"), ("zero_g", "Save zero gravity"), ("snooze", "Save snooze position"),
                )
            ),
        )

    def controller_button_available(self, key: str) -> bool:
        if key != _ALARM_STATUS_BUTTON:
            return super().controller_button_available(key)
        link = self._link
        return link is not None and self._current(link) and self._alarm_reader(link) is not None

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        names = {"back": "left_head", "legs": "legs"}
        return tuple(
            replace(
                spec, translation_key=names[spec.key],
                timed_move_fn=partial(_timed_move, axis=spec.key),
            )
            for spec in super().motor_control_specs if spec.key in names
        ) + (
            MotorControlSpec(
                "head", "right_head", lambda ctrl: ctrl.move_head_up(), lambda ctrl: ctrl.move_head_down(),
                lambda ctrl: ctrl.move_head_stop(), timed_move_fn=partial(_timed_move, axis="head"),
            ),
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        self._alarm_status = None
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        writer = select_writer(client, self._coordinator.address)
        self._link = _Link(client, writer, self._coordinator.connection_generation)

    def on_disconnect(self) -> None:
        self._link = None
        self._released = None
        self._alarm_status = None

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {
            "alarm_dialect": self._alarm_dialect,
            "owned_alarm": asdict(self._owned_alarm) if self._owned_alarm is not None else None,
            "once_at": self._once_at.isoformat() if self._once_at is not None else None,
        }

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        dialect = state.get("alarm_dialect")
        self._alarm_dialect = profile.AlarmDialect(dialect) if dialect is not None else None
        owned = state.get("owned_alarm")
        self._owned_alarm = profile.Version6AlarmStatus(**owned) if isinstance(owned, dict) else None
        once_at = state.get("once_at")
        self._once_at = dt_util.parse_datetime(once_at) if isinstance(once_at, str) else None

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and self._coordinator.connection_generation == link.generation
            and link.client.is_connected
        )

    def _require_link(self) -> _Link:
        if (link := self._link) is None or not self._current(link):
            raise BedNotConnectedError()
        return link

    async def async_validate_linked_readiness(self) -> None:
        self._require_link()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        if self._alarm_status is None or self._link is None or not self._current(self._link):
            return {}
        return {"alarm_status": asdict(self._alarm_status)}

    def _alarm_reader(self, link: _Link) -> BleakGATTCharacteristic | None:
        if "write" not in link.writer.properties:
            return None
        readers = [
            char
            for service in link.client.services if service.uuid == NORDIC_UART_SERVICE_UUID
            for char in service.characteristics if char.uuid == NORDIC_UART_READ_CHAR_UUID
        ]
        if len(readers) != 1 or not {"notify", "indicate"}.intersection(readers[0].properties):
            return None
        return readers[0]

    def _advertises_version_6(self) -> bool:
        packets = async_freshest_raw_advertisements(
            self._coordinator.hass, self._coordinator.address,
        )
        return bool(packets) and all(
            profile.advertises_version_6(name, raw) for name, raw in packets
        )

    def _alarm_selection(self) -> profile.AlarmSelection:
        selections = {
            profile.alarm_candidates(name, raw)
            for name, raw in async_freshest_raw_advertisements(
                self._coordinator.hass, self._coordinator.address,
            )
        }
        return selections.pop() if len(selections) == 1 else ((), None, False)

    def _validate_alarm_route(
        self, link: _Link, reader: BleakGATTCharacteristic, selection: profile.AlarmSelection | None,
    ) -> None:
        if not self._current(link):
            raise BedNotConnectedError()
        if self._coordinator in _UNRESOLVED_STOP:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        agreed = self._advertises_version_6() if selection is None else selection == self._alarm_selection()
        if self._alarm_reader(link) is not reader or not agreed:
            raise self.not_supported("alarm status for this receiver")

    def _note_alarm(self, current: profile.Version6AlarmStatus) -> None:
        """Record what the bed holds; another alarm than the reviewed one ends that review."""
        self._alarm_status = current
        if _REVIEWED_ALARM.get(self._coordinator) != current:
            _REVIEWED_ALARM.pop(self._coordinator, None)

    async def refresh_alarm_status(self) -> None:
        link, reader = self._alarm_link()
        self._alarm_status = None
        _REVIEWED_ALARM.pop(self._coordinator, None)
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        try:
            if self._advertises_version_6():
                admit = partial(self._validate_alarm_route, link, reader, None)
                self._alarm_status = await self._query_alarm(link, reader, profile.V6, admit, cancel, track=True)
            else:
                _, self._alarm_status, _ = await self._find_alarm(link, reader, cancel, track=True)
            _REVIEWED_ALARM[self._coordinator] = self._alarm_status
        except asyncio.CancelledError:
            if not cancel.is_set():
                raise

    def _alarm_link(self) -> tuple[_Link, BleakGATTCharacteristic]:
        link = self._require_link()
        reader = self._alarm_reader(link)
        if reader is None:
            raise self.not_supported("alarm status for this receiver")
        return link, reader

    async def _write_alarm(
        self, link: _Link, frame: bytes, admit: Callable[[], None], cancel: asyncio.Event, *,
        track: bool, on_submit: Callable[[], None] | None = None,
    ) -> None:
        backend = native_bluez_backend(link.client)
        write_operation = (
            partial(
                write_bluez_with_admission, link.client, backend, link.writer,
                response=True, admit=admit, on_submit=on_submit,
                track_command_write=False, retry_in_progress=False,
            )
            if backend is not None else None
        )
        await self._write_gatt_with_retry(
            link.writer.uuid, frame, cancel_event=cancel, response=True,
            characteristic=link.writer, expected_client=link.client,
            before_write=admit, track_command_write=track, settle_write=True,
            write_timeout=profile.ALARM_QUERY_TIMEOUT_S, write_operation=write_operation,
            on_submit=on_submit if write_operation is None else None,
        )

    async def _query_alarm(
        self, link: _Link, reader: BleakGATTCharacteristic, dialect: profile.AlarmDialect,
        admit: Callable[[], None], cancel: asyncio.Event, *, track: bool = False,
    ) -> profile.Version6AlarmStatus:
        admit()
        timeout = profile.ALARM_QUERY_TIMEOUT_S
        reply = asyncio.get_running_loop().create_future()
        submitted = False

        def require_current() -> None:
            if not self._current(link):
                raise BedNotConnectedError()

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if not submitted or sender is not reader or not self._current(link) or reply.done():
                return
            if (status := profile.parse_alarm(dialect, bytes(data))) is not None:
                reply.set_result(status)

        async def unsubscribe() -> None:
            reply.cancel()
            with suppress(BleakError, TimeoutError, ConnectionError):
                async with asyncio.timeout(timeout), self._ble_lock:
                    if self._current(link):
                        await link.client.stop_notify(reader)

        async def wait_for_reply() -> profile.Version6AlarmStatus:
            try:
                async with asyncio.timeout(timeout):
                    return await reply
            except TimeoutError as error:
                raise _AlarmReplyTimeout from error

        try:
            async with asyncio.timeout(timeout), self._ble_lock:
                require_current()
                await link.client.start_notify(reader, receive)
            require_current()
            await self._write_alarm(
                link, profile.ALARM_QUERIES[dialect], admit, cancel,
                track=track, on_submit=mark_submitted,
            )
            require_current()
            status = await cancellable(wait_for_reply(), cancel)
            admit()
            return status
        finally:
            await settled(unsubscribe())

    async def _find_alarm(
        self, link: _Link, reader: BleakGATTCharacteristic, cancel: asyncio.Event, *, track: bool = False,
    ) -> tuple[profile.AlarmDialect, profile.Version6AlarmStatus, Callable[[], None]]:
        selection = self._alarm_selection()
        candidates = selection[0]
        admit = partial(self._validate_alarm_route, link, reader, selection)
        if not candidates:
            raise self.not_supported("alarm status for this receiver")
        saved = self._alarm_dialect
        if saved in candidates:
            assert saved is not None
            candidates = (saved, *(dialect for dialect in candidates if dialect is not saved))
        for dialect in candidates:
            for _ in range(2):
                try:
                    current = await self._query_alarm(link, reader, dialect, admit, cancel, track=track)
                except _AlarmReplyTimeout:
                    continue
                return dialect, current, admit
        raise failed("dandy_home_alarm_unconfirmed")

    @property
    def alarm_capability(self) -> AlarmCapability:
        return _ALARM

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link, reader = self._alarm_link()
        cancel = self._coordinator.cancel_command
        dialect, current, admit = await self._find_alarm(link, reader, cancel)
        self._note_alarm(current)
        target = profile.alarm_target(dialect, alarm)
        if current.secondary_data_present:
            raise invalid("dandy_home_alarm_conflict")
        if current == target:
            # Matching bytes do not establish ownership or date for a foreign alarm.
            note_frame_skipped()
            return
        owns_current = dialect is self._alarm_dialect and current == self._owned_alarm
        if current.time is not None and not owns_current and (
            alarm.enabled
            or not alarm.confirm_custom_position
            or _REVIEWED_ALARM.get(self._coordinator) != current
        ):
            raise invalid("dandy_home_alarm_conflict")
        candidates = self._alarm_selection()[0]
        if (
            dialect is profile.LEGACY and dialect is not self._alarm_dialect
            and (not candidates or candidates[0] is not dialect) and self._owned_alarm is None
        ):
            raise self.not_supported("changing an unqualified legacy alarm")

        batch_admission = ALARM_WRITE_ADMISSION.get()
        setting_submitted = False

        def admit_setting() -> None:
            admit()
            if not setting_submitted and batch_admission is not None:
                batch_admission()

        def mark_setting_submitted() -> None:
            nonlocal setting_submitted
            setting_submitted = True

        if alarm.enabled:
            when = alarm.occurrence()

            def admit_clock() -> None:
                self._check_clock_write(current, admit_setting)
                if when.timestamp() - dt_util.now().timestamp() < 5:
                    raise invalid("dandy_home_alarm_too_near")

            await self._write_alarm(
                link, profile.alarm_clock(dialect, dt_util.now()), admit_clock, cancel,
                track=False, on_submit=mark_setting_submitted,
            )
            await self._wait_until(asyncio.get_running_loop().time() + profile.ALARM_RETRY_GAP_S, cancel)
        frame = profile.alarm_frame(dialect, target)
        await self._write_alarm(
            link, frame, admit_setting, cancel, track=True, on_submit=mark_setting_submitted,
        )
        if dialect is profile.V6:
            await self._wait_until(asyncio.get_running_loop().time() + profile.ALARM_RETRY_GAP_S, cancel)
            await self._write_alarm(link, frame, admit, cancel, track=True)
        await self._wait_until(asyncio.get_running_loop().time() + profile.ALARM_SETTLE_S[dialect], cancel)
        confirmed = await self._query_alarm(link, reader, dialect, admit, cancel)
        self._note_alarm(confirmed)
        if confirmed != target:
            raise failed("dandy_home_alarm_unconfirmed")
        self._alarm_dialect = dialect
        self._owned_alarm = target if alarm.enabled else None
        self._once_at = alarm.occurrence() if alarm.enabled and not alarm.weekdays else None
        self._coordinator.save_app_state(self)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    def _clock_is_safe(self, current: profile.Version6AlarmStatus, now: datetime) -> bool:
        if current.secondary_data_present:
            return False
        if current.time is None:
            return True
        if not current.day_mask & 0x80:
            return (
                current == self._owned_alarm and self._once_at is not None
                and self._once_at.timestamp() - now.timestamp() >= 60
            )
        hour, minute = map(int, current.time.split(":"))
        first = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return not any(
            current.day_mask & (1 << (when.isoweekday() % 7))
            and 0 <= when.timestamp() - now.timestamp() < 60
            for when in (first, first + timedelta(days=1))
        )

    def _check_clock_write(
        self, current: profile.Version6AlarmStatus, admit: Callable[[], None],
    ) -> None:
        admit()
        if not self._clock_is_safe(current, dt_util.now()):
            raise invalid("dandy_home_alarm_too_near")

    async def sync_clock(self) -> None:
        link, reader = self._alarm_link()
        cancel = self._coordinator.cancel_command
        dialect, current, admit = await self._find_alarm(link, reader, cancel)
        self._note_alarm(current)
        now = dt_util.now()
        await self._write_alarm(
            link, profile.alarm_clock(dialect, now), partial(self._check_clock_write, current, admit),
            cancel, track=True,
        )
        self._alarm_dialect = dialect
        self._coordinator.save_app_state(self)

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._require_link()
        reader = self._alarm_reader(link)
        selection = self._alarm_selection()
        candidates, hint, has_manufacturer = selection
        saved = self._alarm_dialect
        dialect = hint if has_manufacturer else saved
        if (
            reader is None or dialect is None or dialect not in candidates
            or (saved is not None and saved is not dialect)
            or self._coordinator in _UNRESOLVED_STOP
        ):
            return
        admit = partial(self._validate_alarm_route, link, reader, selection)
        cancel = asyncio.Event()
        with suppress(BleakError, ConnectionError, TimeoutError, HomeAssistantError):
            current = await self._query_alarm(link, reader, dialect, admit, cancel)
            now = dt_util.now()
            self._note_alarm(current)
            await self._write_alarm(
                link, profile.alarm_clock(dialect, now), partial(self._check_clock_write, current, admit),
                cancel, track=False,
            )

    async def _write(
        self, link: _Link, word: int, cancel: asyncio.Event, *, track: bool,
        deadline: float | None = None, allow_expiry: bool = False,
        response: bool = False, on_submit: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        attempt_deadline = loop.time() + profile.REFRESH_S
        capped = deadline is not None and deadline <= attempt_deadline
        if capped:
            attempt_deadline = deadline

        def validate() -> None:
            if not self._current(link):
                raise BedNotConnectedError()
            if loop.time() >= attempt_deadline:
                raise GattWriteDeadlineExpired()

        def validate_confirmed_stop() -> None:
            validate()
            if not self._can_confirm_stop(link):
                raise BedNotConnectedError("bed_stop_unconfirmed")

        # Bound the whole attempt, including a stalled backend, within one
        # refresh period. Let an already submitted write settle before STOP.
        try:
            validate()
            write_operation = None
            if response:
                backend = native_bluez_backend(link.client)
                if backend is None:
                    raise BedNotConnectedError("bed_stop_unconfirmed")
                write_operation = partial(
                    write_bluez_with_admission, link.client, backend, link.writer,
                    response=True, admit=validate_confirmed_stop, on_submit=None,
                    track_command_write=False,
                )
            async with gatt_write_deadline(attempt_deadline):
                await self._write_gatt_with_retry(
                    link.writer.uuid, frame40(word), cancel_event=cancel, response=response,
                    characteristic=link.writer, expected_client=link.client, before_write=validate,
                    track_command_write=track,
                    settle_write=True, write_deadline=attempt_deadline,
                    on_submit=on_submit, write_operation=write_operation,
                )
            validate()
        except GattWriteDeadlineExpired:
            # The scheduler retires members when the shared hold ends.
            if not (capped and allow_expiry):
                raise

    def _note_unresolved_stop(self) -> None:
        _UNRESOLVED_STOP.add(self._coordinator)

    def _can_confirm_stop(self, link: _Link) -> bool:
        # ESPHome matches replies by address and handle, which cannot
        # distinguish a stale acknowledgment from this STOP write.
        candidates = self._alarm_selection()[0]
        identified = bool(candidates) and (
            candidates[0] is not profile.V6 or self._alarm_dialect in candidates
        )
        return (
            native_bluez_backend(link.client) is not None
            and self._alarm_reader(link) is not None
            and (self._advertises_version_6() or identified)
        )

    async def _release(self, link: _Link, *, track: bool = False) -> None:
        if self._current(link):
            self._note_unresolved_stop()
        loop = asyncio.get_running_loop()
        start = loop.time()
        cancel = asyncio.Event()
        wrote = False
        stopped = False
        last_error: Exception | None = None

        for offset in profile.STOP_OFFSETS_S:
            await asyncio.sleep(max(0, start + offset - loop.time()))
            if not self._current(link):
                if not wrote and last_error is None:
                    raise BedNotConnectedError()
                break
            # Keep the immediate STOP delivery path. On the qualified alarm
            # route, the final attempt can also confirm receiver acceptance.
            # Elsewhere the alarm fence lifts once it was sent without an error.
            response = offset == profile.STOP_OFFSETS_S[-1] and self._can_confirm_stop(link)
            try:
                await self._write(link, profile.STOP, cancel, track=track, response=response)
            except (BleakError, TimeoutError, ConnectionError) as err:
                last_error = err
                stopped = stopped and not response
            else:
                wrote = stopped = True
        if not wrote and last_error is not None:
            raise last_error
        if stopped and self._current(link):
            _UNRESOLVED_STOP.discard(self._coordinator)
        if wrote and not track and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            self._released = (link, context)

    async def stop_all(self) -> None:
        """Release, after a motor key while a position runs: the app sends STOP around
        every position key too, and the bed goes on."""
        link = self._require_link()
        context = current_command_context()
        if self._position_may_run:
            self._released = None
            await self._press_then_stop(
                partial(
                    self._write, link, profile.BOTH_HEADS_UP, asyncio.Event(), track=True,
                    on_submit=self._note_unresolved_stop,
                ),
                partial(self._release, link, track=True),
                repeat=True,
                interval_s=profile.REFRESH_S,
            )
            return
        if context is not None and self._released is not None:
            released_link, owner = self._released
            if released_link is link and any(prior is owner for prior in context.preempted_contexts):
                note_frame_skipped()
                return
        await self._release(link, track=True)

    async def _wait_until(self, at: float, cancel: asyncio.Event) -> None:
        with suppress(TimeoutError):
            async with asyncio.timeout_at(at):
                await cancel.wait()

    async def move(self, axis: str, up: bool, duration_s: float) -> None:
        link = self._require_link()
        word = profile.MOVEMENT[axis][0 if up else 1]
        loop = asyncio.get_running_loop()
        start = loop.time()
        ceiling = self.execution.hold_ceiling_ms
        assert ceiling is not None
        deadline = start + min(duration_s, ceiling / 1000)
        cancel = self._coordinator.cancel_command
        async with self.releasing(lambda: self._release(link)):
            while loop.time() < deadline and not cancel.is_set():
                next_tick = loop.time() + profile.REFRESH_S
                await self._write(
                    link, word, cancel, track=True, deadline=deadline,
                    on_submit=self._note_unresolved_stop,
                )
                await self._wait_until(min(next_tick, deadline), cancel)

    @property
    def stream_tick_s(self) -> float:
        return profile.REFRESH_S

    @property
    def stream_deadline(self) -> float | None:
        return self._stream[1] if self._stream is not None else None

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        now = asyncio.get_running_loop().time()
        if self._stream is None:
            ceiling = self.execution.hold_ceiling_ms
            assert ceiling is not None
            self._stream = self._require_link(), now + ceiling / 1000
        link, deadline = self._stream
        word = 0
        for member in members:
            word |= profile.MOVEMENT[member.motor][0 if member.action == "up" else 1]
        # Changing the set of held axes never restarts the stock hold clock.
        await self._write(
            link, word, self._coordinator.cancel_command, track=True, deadline=deadline,
            allow_expiry=True, on_submit=self._note_unresolved_stop,
        )

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...],
    ) -> None:
        # Membership changes trigger an immediate scheduler tick with the
        # current remaining axes. The last member leaves a burst to release_stream.
        return None

    async def release_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            await self._release(stream[0])

    async def recall(self, preset: str, *, save: bool = False) -> None:
        """Keep the initial STOP and its two delayed attempts in stock wire order."""
        context = current_command_context()
        action_key = f"dandy_home:{preset}:{'save' if save else 'recall'}"
        if not save and context is not None and context.replaced_action_key == action_key:
            note_frame_skipped()
            return
        link = self._require_link()
        word = profile.PRESETS[preset]
        if context is not None:
            context.active_action_key = action_key
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        duration = profile.SAVE_MAX_S if save else profile.RECALL_MAX_S
        writes = profile.SAVE_WRITES if save else profile.RECALL_WRITES
        first, second = profile.STOP_OFFSETS_S[1:]
        success = False
        preset_submitted = False

        def mark_preset_submitted() -> None:
            nonlocal preset_submitted
            preset_submitted = True

        async def write_at(offset: float, before: float, word: int) -> bool:
            await self._wait_until(start + offset, cancel)
            if cancel.is_set():
                note_frame_skipped()
                return False
            await self._write(
                link, word, cancel, track=word != profile.STOP, deadline=start + before,
                on_submit=mark_preset_submitted if word != profile.STOP else None,
            )
            return not cancel.is_set()

        async def stop_unfinished() -> None:
            if context is not None:
                context.active_action_key = None
            if not success:
                if preset_submitted:
                    self._note_unresolved_stop()
                await self._release(link)

        async with self.releasing(stop_unfinished):
            if not await write_at(0, first, profile.STOP) or not await write_at(0, first, word):
                return
            if not await write_at(first, second, profile.STOP):
                return
            if not await write_at(second, profile.REFRESH_S, profile.STOP):
                return
            for index in range(1, writes):
                if not await write_at(index * profile.REFRESH_S, duration, word):
                    return
            if save:
                await self._wait_until(start + writes * profile.REFRESH_S, cancel)
                if cancel.is_set():
                    return
                self._position_saved(cancel)
            success = True

    async def move_back_up(self) -> None:
        await self.move("back", True, self.stream_tick_s)

    async def move_back_down(self) -> None:
        await self.move("back", False, self.stream_tick_s)

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self.move("legs", True, self.stream_tick_s)

    async def move_legs_down(self) -> None:
        await self.move("legs", False, self.stream_tick_s)

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_head_up(self) -> None:
        await self.move("head", True, self.stream_tick_s)

    async def move_head_down(self) -> None:
        await self.move("head", False, self.stream_tick_s)

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        raise self.not_supported("separate foot movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("separate foot movement")

    async def move_feet_stop(self) -> None:
        raise self.not_supported("separate foot movement")

    async def preset_flat(self) -> None:
        await self.recall("flat")

    async def preset_zero_g(self) -> None:
        await self.recall("zero_g")

    async def preset_memory(self, memory_num: int) -> None:
        key = f"memory_{memory_num}"
        if key not in profile.PRESETS:
            raise self.not_supported("memory slot")
        await self.recall(key)

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.recall(f"memory_{memory_num}", save=True)
