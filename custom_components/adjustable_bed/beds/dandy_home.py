"""Manual DANDY HOME controls on an owner-confirmed Nordic UART receiver."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakSet

from bleak.exc import BleakDBusError, BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ..alarm import ALARM_WRITE_ADMISSION, WEEKDAYS, AlarmCapability, AlarmRequest
from ..bluetooth_freshness import async_freshest_raw_advertisements
from ..codec.okin_nframe import frame40
from ..command_scheduler import (
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
    recheck_next_frame,
)
from ..const import (
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, failed, invalid, setup_stopped
from ..profiles import dandy_home as profile
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .cancellation import cancellable, settled
from .catalog_buttons import Kind, catalog_button, save_button
from .entity_specs import ControllerButtonSpec, ControllerStateBinarySensorSpec, MotorControlSpec
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from .running_position import RunningPosition

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Coroutine, Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..command_scheduler import CommandContext, StreamMember
    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities
    from .base import ControllerSession
    from .builder import BuildContext

_ALARM_STATUS_BUTTON: Final = "dandy_home_alarm_status_refresh"
ALARM_SCHEDULED: Final = StateKey[bool | None]("dandy_home_alarm_scheduled")
ALARM_TIME: Final = StateKey[str | None]("alarm_time")
ALARM_WEEKDAYS: Final = StateKey[tuple[str, ...] | None]("alarm_weekdays")
ALARM_REPEATS: Final = StateKey[bool | None]("alarm_repeats")
ALARM_WAKE_POSITION: Final = StateKey[str | None]("alarm_wake_position")
ALARM_OTHER_SLOTS: Final = StateKey[bool | None]("alarm_other_slots")
_ALARM: Final = AlarmCapability(
    weekdays=True, wake_actions=tuple(profile.ALARM_POSITIONS),
    confirm_actions=frozenset(profile.ALARM_POSITIONS) - {"flat"},
    batch_live_check=True,
)
# Keep unresolved STOP state when the coordinator rebuilds its controller.
_UNRESOLVED_STOP: WeakSet[AdjustableBedCoordinator] = WeakSet()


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


@dataclass(frozen=True, slots=True, eq=False)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    generation: int
    disconnected: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(frozen=True, slots=True)
class _AlarmRecord:
    table: profile.Version6AlarmStatus
    once_at: datetime | None

    def is_current(self, table: profile.Version6AlarmStatus, now: datetime) -> bool:
        return self.table == table and (
            self.once_at is None or self.once_at.timestamp() > now.timestamp()
        )


@dataclass(frozen=True, slots=True)
class _AlarmState:
    dialect: profile.AlarmDialect | None = None
    saved: _AlarmRecord | None = None
    pending: _AlarmRecord | None = None
    verified: bool = False
    missing: bool = False

    @property
    def owned(self) -> _AlarmRecord | None:
        return None if self.missing else self.saved

    def store(self) -> dict[str, Any]:
        saved = self.saved
        return {
            "alarm_dialect": self.dialect,
            "owned_alarm": asdict(saved.table) if saved is not None else None,
            "once_at": saved.once_at.isoformat() if saved is not None and saved.once_at is not None else None,
            "verified": self.verified,
            "missing": self.missing,
            "pending_alarm": asdict(self.pending.table) if self.pending is not None else None,
            "pending_once_at": (
                self.pending.once_at.isoformat()
                if self.pending is not None and self.pending.once_at is not None else None
            ),
        }


@dataclass(frozen=True, slots=True)
class _AlarmObservation:
    link: _Link
    dialect: profile.AlarmDialect
    table: profile.Version6AlarmStatus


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
        self._alarm_observation: _AlarmObservation | None = None
        self._alarm_state = _AlarmState()
        self._reviewed_alarm: _AlarmObservation | None = None
        self._alarm_cancel: asyncio.Event | None = None
        self._alarm_ack: asyncio.Task[None] | None = None
        self._auto_attempted = False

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
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (ControllerStateBinarySensorSpec(
            ALARM_SCHEDULED, ALARM_SCHEDULED, ALARM_SCHEDULED, "mdi:alarm",
            attribute_keys=(ALARM_TIME, ALARM_WEEKDAYS, ALARM_REPEATS, ALARM_WAKE_POSITION, ALARM_OTHER_SLOTS),
        ),)

    def command_start_allowed(self, resources: Collection[str]) -> bool:
        if self._alarm_cancel is not None and any(
            resource == "*" or resource.startswith(("motor:", "preset")) for resource in resources
        ):
            self._alarm_cancel.set()
        return super().command_start_allowed(resources)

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
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        writer = select_writer(client, self._coordinator.address)
        self._link = _Link(client, writer, self._coordinator.connection_generation)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        self._released = None
        self._reviewed_alarm = None
        self._auto_attempted = False
        if link is not None:
            link.disconnected.set()
        if self._alarm_ack is not None:
            self._alarm_ack.cancel()
            self._alarm_ack = None
        self._note_alarm(None)

    @property
    def explicit_app_state_writes(self) -> bool:
        return True

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return self._alarm_state.store()

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        def record(table_key: str, date_key: str) -> _AlarmRecord | None:
            table = state.get(table_key)
            if not isinstance(table, dict):
                return None
            status = profile.Version6AlarmStatus(**table)
            date = state.get(date_key)
            occurrence = dt_util.parse_datetime(date) if isinstance(date, str) else None
            if status.time is None or status.secondary_data_present or (
                not status.day_mask & 0x80 and (occurrence is None or occurrence.tzinfo is None)
            ):
                return None
            return _AlarmRecord(status, occurrence)

        dialect = state.get("alarm_dialect")
        saved = record("owned_alarm", "once_at")
        missing = saved is not None and state.get("missing") is True
        self._alarm_state = _AlarmState(
            profile.AlarmDialect(dialect) if dialect is not None else None,
            saved, record("pending_alarm", "pending_once_at"),
            verified=saved is not None and not missing and state.get("verified", True) is True,
            missing=missing,
        )

    async def _commit_alarm_state(self, state: _AlarmState, *, revoke: bool = False) -> None:
        if state == self._alarm_state and not revoke:
            return

        async def commit() -> None:
            try:
                if revoke:
                    self._alarm_state = state
                    await self._coordinator.async_write_app_state(self, state.store(), retain_on_error=True)
                else:
                    await self._coordinator.async_write_app_state(self, state.store())
            except OSError as error:
                raise failed("dandy_home_alarm_storage") from error
            self._alarm_state = state

        await settled(commit(), eager_start=True)

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self._coordinator.controller is self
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
        observation = self._alarm_observation
        if observation is None or not self._current(observation.link):
            return {}
        return {"alarm_status": asdict(observation.table)}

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
        self, link: _Link, reader: BleakGATTCharacteristic, selection: profile.AlarmSelection,
    ) -> None:
        if not self._current(link):
            raise BedNotConnectedError()
        if self._alarm_reader(link) is not reader or selection != self._alarm_selection():
            raise self.not_supported("alarm status for this receiver")

    def _note_alarm(
        self, observation: _AlarmObservation | None, *, reviewed: bool = False,
    ) -> None:
        """Publish receiver status independently of the locally saved schedule."""
        if reviewed or self._reviewed_alarm != observation:
            self._reviewed_alarm = observation if reviewed else None
        if self._alarm_observation == observation:
            return
        self._alarm_observation = observation
        table = observation.table if observation is not None else None
        scheduled = None if table is None else table.time is not None or table.secondary_data_present
        self.forward_controller_state_updates(
            ALARM_SCHEDULED(scheduled),
            ALARM_TIME(table.time if table else None),
            ALARM_WEEKDAYS(tuple(
                day for index, day in enumerate(WEEKDAYS)
                if table.day_mask & (1 << ((index + 1) % 7))
            ) if table else None),
            ALARM_REPEATS(bool(table.day_mask & 0x80) if table else None),
            ALARM_WAKE_POSITION(
                profile.alarm_wake_position(observation.dialect, observation.table)
                if observation else None
            ),
            ALARM_OTHER_SLOTS(table.secondary_data_present if table else None),
        )

    async def _alarm_exchange(
        self, link: _Link, operation: Callable[[asyncio.Event], Coroutine[object, object, None]],
        *, allow_command_cancel: bool = False,
    ) -> None:
        if self._alarm_cancel is not None:
            raise failed("dandy_home_alarm_radio_busy")
        cancel = self._coordinator.cancel_command
        self._alarm_cancel = cancel
        try:
            # The scheduler owns command cancellation. A dead link fails the exchange.
            await cancellable(operation(cancel), link.disconnected, preserve_error=True)
        except (asyncio.CancelledError, BleakError, TimeoutError) as error:
            if link.disconnected.is_set():
                raise BedNotConnectedError() from error
            task = asyncio.current_task()
            if (
                not isinstance(error, asyncio.CancelledError) or not allow_command_cancel
                or not cancel.is_set() or (task is not None and task.cancelling())
            ):
                raise
        finally:
            self._alarm_cancel = None

    def _alarm_link(self) -> tuple[_Link, BleakGATTCharacteristic]:
        link = self._require_link()
        reader = self._alarm_reader(link)
        if reader is None:
            raise self.not_supported("alarm status for this receiver")
        return link, reader

    def _alarm_admission(
        self, link: _Link, reader: BleakGATTCharacteristic, cancel: asyncio.Event,
    ) -> tuple[profile.AlarmSelection, Callable[[], None]]:
        selection = self._alarm_selection()
        if not selection[0]:
            raise self.not_supported("alarm status for this receiver")

        def admit() -> None:
            if cancel.is_set():
                note_frame_skipped()
                raise asyncio.CancelledError
            self._validate_alarm_route(link, reader, selection)

        return selection, admit

    def _check_alarm_radio(self) -> None:
        if self._coordinator in _UNRESOLVED_STOP:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        if self._alarm_ack is not None:
            raise failed("dandy_home_alarm_radio_busy")

    async def _await_alarm_radio(self, admit: Callable[[], None], cancel: asyncio.Event) -> None:
        for _ in range(profile.ALARM_RADIO_POLLS):
            admit()
            if (
                not self._ble_lock.locked()
                and self._coordinator not in _UNRESOLVED_STOP
                and self._alarm_ack is None
            ):
                return
            await self._alarm_delay(profile.ALARM_RADIO_POLL_S, cancel)
        admit()
        self._check_alarm_radio()
        if self._ble_lock.locked():
            raise failed("dandy_home_alarm_radio_busy")

    async def _alarm_delay(self, delay: float, cancel: asyncio.Event) -> None:
        await self._wait_until(asyncio.get_running_loop().time() + delay, cancel)
        if cancel.is_set():
            note_frame_skipped()
            raise asyncio.CancelledError

    async def _write_alarm(
        self, link: _Link, frame: bytes, admit: Callable[[], None], cancel: asyncio.Event, *,
        track: bool, on_submit: Callable[[], None] | None = None,
        on_ack: Callable[[], None] | None = None,
    ) -> None:
        await self._await_alarm_radio(admit, cancel)

        def admit_write() -> None:
            admit()
            self._check_alarm_radio()

        async def write(outbound: bytes) -> None:
            admit_write()
            backend = native_bluez_backend(link.client)
            if backend is None:
                if on_submit is not None:
                    on_submit()
                operation = link.client.write_gatt_char(link.writer, outbound, response=True)
            else:
                operation = write_bluez_with_admission(
                    link.client, backend, link.writer, outbound, response=True, admit=admit,
                    on_submit=on_submit, track_command_write=False, retry_in_progress=False,
                )

            async def send() -> None:
                await operation
                if on_ack is not None and self._current(link):
                    on_ack()

            # Timing out the waiter does not settle the transport's accepted request.
            # Keep its ticket until this exact backend call returns or its link ends.
            ticket = asyncio.create_task(send(), eager_start=True)
            if link.disconnected.is_set():
                ticket.cancel()
            else:
                self._alarm_ack = ticket

            def retire(done: asyncio.Task[None]) -> None:
                if done.cancelled():
                    return
                error = done.exception()
                no_ack = isinstance(error, TimeoutError) or (
                    isinstance(error, BleakDBusError) and error.dbus_error in {
                        "org.freedesktop.DBus.Error.NoReply", "org.freedesktop.DBus.Error.Timeout",
                    }
                )
                if self._alarm_ack is done and not no_ack:
                    self._alarm_ack = None

            ticket.add_done_callback(retire)
            await asyncio.shield(ticket)
            note_write_not_counted()  # The enclosing GATT writer records motion and alarm delivery.

        await cancellable(self._write_gatt_with_retry(
            link.writer.uuid, frame, cancel_event=cancel, response=True,
            characteristic=link.writer, expected_client=link.client,
            before_write=admit_write, track_command_write=track,
            write_timeout=profile.ALARM_QUERY_TIMEOUT_S, write_operation=write,
        ), cancel)
        if not self._current(link):
            raise BedNotConnectedError()

    async def _query_alarm(
        self, link: _Link, reader: BleakGATTCharacteristic, dialect: profile.AlarmDialect,
        admit: Callable[[], None], cancel: asyncio.Event, *, track: bool = False,
    ) -> _AlarmObservation:
        await self._await_alarm_radio(admit, cancel)
        timeout = profile.ALARM_QUERY_TIMEOUT_S
        reply: asyncio.Future[profile.Version6AlarmStatus] = asyncio.get_running_loop().create_future()
        submitted = subscribed = acknowledged = conflicting = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        def mark_acknowledged() -> None:
            nonlocal acknowledged
            acknowledged = True

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            nonlocal conflicting
            if not submitted or sender is not reader or not self._current(link) or reply.cancelled():
                return
            if (table := profile.parse_alarm(dialect, bytes(data))) is not None:
                if not reply.done():
                    reply.set_result(table)
                elif table != reply.result():
                    conflicting = True

        async def unsubscribe() -> None:
            reply.cancel()
            if subscribed:
                with suppress(BleakError, TimeoutError, ConnectionError):
                    async with asyncio.timeout(timeout), self._ble_lock:
                        if self._current(link):
                            await link.client.stop_notify(reader)

        async def wait_for_reply() -> profile.Version6AlarmStatus:
            try:
                async with asyncio.timeout(timeout):
                    return await asyncio.shield(reply)
            except TimeoutError as error:
                raise _AlarmReplyTimeout from error

        async def finish_query() -> None:
            # A notification can precede the query ACK. Even if STOP or a timeout
            # cuts off that ACK, a changed table invalidates the saved claim.
            try:
                await unsubscribe()
            finally:
                if reply.done() and not reply.cancelled():
                    observation = _AlarmObservation(link, dialect, reply.result())
                    if self._current(link):
                        self._note_alarm(observation if acknowledged and not conflicting else None)
                    if conflicting:
                        await self._revoke_alarm_claim(dialect)
                    else:
                        await self._reconcile_alarm(observation)

        try:
            async with asyncio.timeout(timeout), self._ble_lock:
                admit()
                subscribed = True
                await link.client.start_notify(reader, receive)
            await self._write_alarm(
                link, profile.ALARM_QUERIES[dialect], admit, cancel,
                track=track, on_submit=mark_submitted, on_ack=mark_acknowledged,
            )
            table = await cancellable(wait_for_reply(), cancel)
        finally:
            submitted = False
            await settled(finish_query(), eager_start=True)
        if conflicting:
            raise invalid("dandy_home_alarm_conflict")
        await self._await_alarm_radio(admit, cancel)
        return _AlarmObservation(link, dialect, table)

    async def _read_alarm(
        self, link: _Link, reader: BleakGATTCharacteristic, dialect: profile.AlarmDialect,
        admit: Callable[[], None], cancel: asyncio.Event, *, attempts: int = 2, track: bool = False,
    ) -> _AlarmObservation:
        for attempt in range(attempts):
            try:
                return await self._query_alarm(link, reader, dialect, admit, cancel, track=track)
            except _AlarmReplyTimeout:
                if attempt + 1 == attempts:
                    raise
        raise AssertionError("An alarm read needs a query attempt")

    async def _find_alarm(
        self, link: _Link, reader: BleakGATTCharacteristic, selection: profile.AlarmSelection,
        admit: Callable[[], None], cancel: asyncio.Event, *, track: bool = False,
        required: profile.AlarmDialect | None = None,
    ) -> _AlarmObservation:
        candidates, _, _ = selection
        saved = self._alarm_state.dialect
        if required is not None:
            if required not in candidates:
                raise invalid("dandy_home_alarm_conflict")
            candidates = (required,)
        elif saved in candidates:
            candidates = (saved, *(dialect for dialect in candidates if dialect is not saved))
        if track and candidates[0] is profile.V6 and self._advertises_version_6():
            candidates = (profile.V6,)
        for dialect in candidates:
            try:
                return await self._read_alarm(link, reader, dialect, admit, cancel, track=track)
            except _AlarmReplyTimeout:
                continue
        raise failed("dandy_home_alarm_unconfirmed")

    async def _revoke_alarm_claim(self, dialect: profile.AlarmDialect, *, empty: bool = False) -> None:
        state = self._alarm_state
        if state.dialect is not dialect:
            return
        saved = state.saved
        pending = state.pending
        if empty:
            pending = None
            if saved is not None and saved.once_at is not None and saved.once_at.timestamp() <= dt_util.now().timestamp():
                saved = None
        revoked = _AlarmState(dialect, saved, pending, missing=saved is not None)
        if revoked != state:
            await self._commit_alarm_state(revoked, revoke=True)

    async def _reconcile_alarm(self, observation: _AlarmObservation, *, verify_owned: bool = False) -> None:
        state = self._alarm_state
        table = observation.table
        if state.dialect is not observation.dialect:
            return
        now = dt_util.now()
        # Secondary occupancy fences writes, but does not hide the first slot.
        primary = replace(table, secondary_data_present=False) if table.secondary_data_present else table
        if (owned := state.owned) is not None and owned.is_current(primary, now):
            if verify_owned and not table.secondary_data_present:
                await self._commit_alarm_state(replace(state, verified=True))
        elif primary.time is None or owned is not None:
            await self._revoke_alarm_claim(observation.dialect, empty=primary.time is None)

    async def refresh_alarm_status(self) -> None:
        link, reader = self._alarm_link()

        async def refresh(cancel: asyncio.Event) -> None:
            self._note_alarm(None)
            selection, admit = self._alarm_admission(link, reader, cancel)
            current = await self._find_alarm(link, reader, selection, admit, cancel, track=True)
            self._note_alarm(current, reviewed=True)
            await self._reconcile_alarm(current, verify_owned=True)

        await self._alarm_exchange(link, refresh, allow_command_cancel=True)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return _ALARM

    @staticmethod
    def _alarm_occurrence(alarm: AlarmRequest) -> datetime | None:
        if not alarm.enabled:
            return None
        try:
            when = alarm.occurrence()
            for _ in range(8):
                if not alarm.weekdays or when.weekday() in alarm.weekdays:
                    return when
                when = replace(alarm, reference_time=when).occurrence()
        except ValueError as error:
            raise invalid("dandy_home_alarm_too_near") from error
        raise invalid("dandy_home_alarm_too_near")

    @staticmethod
    def _check_alarm_deadline(when: datetime | None) -> None:
        if when is not None and when.timestamp() - dt_util.now().timestamp() < profile.ALARM_DEADLINE_S:
            raise invalid("dandy_home_alarm_too_near")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        when = self._alarm_occurrence(alarm)
        self._check_alarm_deadline(when)
        link, reader = self._alarm_link()
        await self._alarm_exchange(link, partial(self._configure_alarm, link, reader, alarm, when))

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self._check_alarm_deadline(self._alarm_occurrence(alarm))
        link, reader = self._alarm_link()

        async def check(cancel: asyncio.Event) -> None:
            observation, target, _, _ = await self._prepare_alarm_change(link, reader, alarm, cancel)
            if alarm.enabled and observation.table != target:
                self._check_clock_write(observation)
                self._clock_frame(observation.dialect)

        await self._alarm_exchange(link, check)

    async def _prepare_alarm_change(
        self, link: _Link, reader: BleakGATTCharacteristic, alarm: AlarmRequest,
        cancel: asyncio.Event,
    ) -> tuple[_AlarmObservation, profile.Version6AlarmStatus, bool, Callable[[], None]]:
        selection, admit = self._alarm_admission(link, reader, cancel)
        state = self._alarm_state
        reviewed = self._reviewed_alarm
        required = state.dialect if state.owned is not None or state.pending is not None else None
        if not alarm.enabled and reviewed is not None:
            if required is not None and required is not reviewed.dialect:
                raise invalid("dandy_home_alarm_conflict")
            required = reviewed.dialect
        observation = await self._find_alarm(link, reader, selection, admit, cancel, required=required)
        state = self._alarm_state
        dialect, current = observation.dialect, observation.table
        target = profile.alarm_target(dialect, alarm)
        if current.secondary_data_present:
            raise invalid("dandy_home_alarm_other_slots")
        if current == target:
            return observation, target, False, admit

        owns_current = (
            state.dialect is dialect and (owned := state.owned) is not None
            and owned.is_current(current, dt_util.now())
        )
        observed_clear = current.time is not None and not owns_current
        if observed_clear and (
            alarm.enabled or not alarm.confirm_custom_position or self._reviewed_alarm != observation
        ):
            raise invalid("dandy_home_alarm_conflict")
        if dialect is profile.LEGACY and dialect is not state.dialect and selection[0][0] is not dialect:
            raise self.not_supported("changing an unqualified legacy alarm")
        return observation, target, observed_clear, admit

    async def _configure_alarm(
        self, link: _Link, reader: BleakGATTCharacteristic, alarm: AlarmRequest,
        when: datetime | None, cancel: asyncio.Event,
    ) -> None:
        observation, target, observed_clear, admit = await self._prepare_alarm_change(
            link, reader, alarm, cancel,
        )
        state = self._alarm_state
        dialect = observation.dialect
        if observation.table == target:
            if alarm.enabled:
                await self._reconcile_alarm(observation, verify_owned=True)
            elif state.dialect is dialect:
                await self._commit_alarm_state(_AlarmState(dialect))
            note_frame_skipped()
            return

        batch_admission = ALARM_WRITE_ADMISSION.get()

        def admit_local_mutation() -> None:
            admit()
            self._check_alarm_deadline(when)

        def admit_mutation() -> None:
            admit_local_mutation()
            if batch_admission is not None:
                batch_admission()

        if alarm.enabled:
            def admit_clock() -> None:
                admit_mutation()
                self._check_clock_write(observation)

            await self._write_alarm(
                link, self._clock_frame(dialect), admit_clock, cancel, track=False,
            )
            await self._alarm_delay(profile.ALARM_RETRY_GAP_S, cancel)
            recheck_next_frame()

        staged = _AlarmRecord(target, when if not alarm.weekdays else None) if alarm.enabled else None
        await self._await_alarm_radio(admit_mutation, cancel)
        previous = state if state.dialect is dialect else _AlarmState(dialect)
        if not observed_clear or previous.saved is not None:
            # The receiver can apply the first frame even if we never see its ACK.
            await self._commit_alarm_state(
                _AlarmState(dialect, previous.saved, staged, missing=previous.saved is not None),
                revoke=previous.saved is not None,
            )
        state_before_table = self._alarm_state

        def admit_table() -> None:
            admit_mutation()
            if observed_clear and (self._reviewed_alarm != observation or self._alarm_state is not state_before_table):
                raise invalid("dandy_home_alarm_conflict")

        submitted = False

        def mark_table_submitted() -> None:
            nonlocal submitted
            submitted = True
            # Until readback, an accepted or interrupted write can have changed the bed.
            self._note_alarm(None)

        frame = profile.alarm_frame(dialect, target)
        try:
            await self._write_alarm(
                link, frame, admit_table, cancel, track=True, on_submit=mark_table_submitted,
            )
            if dialect is profile.V6:
                await self._alarm_delay(profile.ALARM_RETRY_GAP_S, cancel)
                await self._write_alarm(link, frame, admit_local_mutation, cancel, track=True)
            await self._alarm_delay(profile.ALARM_SETTLE_S[dialect], cancel)
            confirmed = await self._read_alarm(link, reader, dialect, admit, cancel)
        except asyncio.CancelledError as error:
            if submitted and cancel.is_set() and not link.disconnected.is_set():
                raise failed("dandy_home_alarm_unconfirmed") from error
            raise
        except _AlarmReplyTimeout as error:
            raise failed("dandy_home_alarm_unconfirmed") from error
        if confirmed.table != target:
            raise failed("dandy_home_alarm_unconfirmed")
        if not observed_clear:
            await self._commit_alarm_state(_AlarmState(dialect, staged, verified=staged is not None))

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @staticmethod
    def _clock_frame(dialect: profile.AlarmDialect) -> bytes:
        try:
            return profile.alarm_clock(dialect, dt_util.now())
        except ValueError as error:
            raise invalid("dandy_home_clock_year") from error

    def _clock_is_safe(self, observation: _AlarmObservation, now: datetime) -> bool:
        current = observation.table
        if current.secondary_data_present:
            return False
        if current.time is None:
            return True
        if not current.day_mask & 0x7F:
            return False
        if not current.day_mask & 0x80:
            state = self._alarm_state
            owned = state.owned
            return (
                state.dialect is observation.dialect and owned is not None and owned.table == current
                and owned.once_at is not None and owned.once_at.timestamp() - now.timestamp() >= 60
            )
        hour, minute = map(int, current.time.split(":"))
        first = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return not any(
            current.day_mask & (1 << (when.isoweekday() % 7))
            and 0 <= when.timestamp() - now.timestamp() < 60
            for when in (first, first + timedelta(days=1))
        )

    def _check_clock_write(self, observation: _AlarmObservation) -> None:
        if not self._clock_is_safe(observation, dt_util.now()):
            raise invalid("dandy_home_alarm_too_near")

    async def sync_clock(self) -> None:
        link, reader = self._alarm_link()

        async def sync(cancel: asyncio.Event) -> None:
            selection, admit = self._alarm_admission(link, reader, cancel)
            current = await self._find_alarm(link, reader, selection, admit, cancel)
            self._note_alarm(current)

            def admit_clock() -> None:
                admit()
                self._check_clock_write(current)

            await self._write_alarm(
                link, self._clock_frame(current.dialect), admit_clock, cancel, track=True,
            )
            if self._alarm_state.dialect is None:
                await self._commit_alarm_state(_AlarmState(current.dialect))
            await self._reconcile_alarm(current, verify_owned=True)

        await self._alarm_exchange(link, sync)

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._require_link()
        reader = self._alarm_reader(link)
        if reader is None or self._auto_attempted:
            return
        self._auto_attempted = True
        with suppress(BleakError, ConnectionError, TimeoutError, HomeAssistantError):
            await self._alarm_exchange(
                link, partial(self._sync_alarm_on_connect, link, reader), allow_command_cancel=True,
            )

    async def _sync_alarm_on_connect(
        self, link: _Link, reader: BleakGATTCharacteristic, cancel: asyncio.Event,
    ) -> None:
        state = self._alarm_state
        has_record = state.saved is not None or state.pending is not None
        if has_record:
            await self._commit_alarm_state(replace(state, verified=False))
        selection, admit = self._alarm_admission(link, reader, cancel)
        candidates, hint, has_manufacturer = selection
        dialect = hint if has_manufacturer else state.dialect
        if self._coordinator in _UNRESOLVED_STOP or dialect is None or dialect not in candidates or (
            state.dialect is not None and state.dialect is not dialect
        ):
            return
        attempts = 2 if has_record else 1
        # Read before changing the clock so a foreign one-shot, or other slot,
        # cannot be triggered by resynchronizing the receiver.
        current = await self._read_alarm(link, reader, dialect, admit, cancel, attempts=attempts)
        if self._clock_is_safe(current, dt_util.now()):
            def admit_clock() -> None:
                admit()
                self._check_clock_write(current)

            await self._write_alarm(link, self._clock_frame(dialect), admit_clock, cancel, track=False)
            if has_record:
                await self._alarm_delay(profile.ALARM_RETRY_GAP_S, cancel)
                current = await self._read_alarm(link, reader, dialect, admit, cancel, attempts=attempts)
        await self._reconcile_alarm(current, verify_owned=True)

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
            candidates[0] is not profile.V6 or self._alarm_state.dialect in candidates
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
