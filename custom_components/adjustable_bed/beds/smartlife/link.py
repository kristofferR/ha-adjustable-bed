"""One qualified Smartlife subscription and its outstanding requests."""

from __future__ import annotations

import asyncio
from bisect import bisect
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, NamedTuple
from uuid import UUID

from bleak.exc import BleakError

from ...codec import smartlife as wire
from ...command_scheduler import note_frame_skipped
from ...errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ...profiles import smartlife as app
from ..base import BedController
from . import state

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService

    from ...coordinator import AdjustableBedCoordinator


def channel(client: BleakClient, address: str, *, mobile: bool = False) -> BleakGATTCharacteristic:
    """The characteristic must be unique within the selected primary service."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("smartlife_receiver")
    services = [s for s in client.services if s.uuid == app.SERVICE]
    if len(services) != 1:
        raise BedNotConnectedError("smartlife_receiver")
    chars = [c for c in services[0].characteristics if c.uuid == app.CHANNEL]
    if len(chars) != 1 or client.services.get_characteristic(chars[0].handle) is not chars[0]:
        raise BedNotConnectedError("smartlife_receiver")
    char = chars[0]
    if mobile:
        if (
            "notify" not in char.properties
            or not {"write", "write-without-response"}.intersection(char.properties)
            or sum(d.uuid == app.CCCD for d in char.descriptors) != 1
        ):
            raise BedNotConnectedError("smartlife_receiver")
    elif "write-without-response" not in char.properties or not {"notify", "indicate"}.intersection(
        char.properties
    ):
        raise BedNotConnectedError("smartlife_receiver")
    return char


class Endpoints(NamedTuple):
    """Every frame goes to all writers. Replies from all readers form one stream."""

    writers: tuple[BleakGATTCharacteristic, ...]
    readers: tuple[BleakGATTCharacteristic, ...]


def endpoints(client: BleakClient, address: str, variant: str | None) -> Endpoints:
    if variant == app.IOBED:
        return _first_unnamed_service(client, address)
    char = channel(client, address, mobile=variant in app.MOBILE_APPS)
    return Endpoints((char,), (char,))


def _candidate(uuid: str) -> bool:
    short, _, base = uuid.lower().partition("-")
    if base != "0000-1000-8000-00805f9b34fb" or not short.startswith("0000"):
        return True
    return not any(int(short, 16) in skipped for skipped in app.IOBED_SKIPPED)


def _qt_order(service: BleakGATTService) -> tuple[int, bytes]:
    """The app walks Qt's sorted map: UUID variant first, then the fields."""
    uuid = UUID(service.uuid).bytes
    return bisect((0x80, 0xC0, 0xE0), uuid[8]), uuid


def _first_unnamed_service(client: BleakClient, address: str) -> Endpoints:
    """iOBED has no UUID of its own. Repeat its choice, or refuse the receiver."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("smartlife_receiver")
    services = sorted((s for s in client.services if _candidate(s.uuid)), key=_qt_order)
    for service in services:
        chars = sorted(service.characteristics, key=lambda c: c.handle)
        writers = [
            c for c in chars if {"write", "write-without-response"}.intersection(c.properties)
        ]
        replies = [
            c
            for c in chars
            if {"read", "notify", "indicate"}.intersection(c.properties)
            and any(d.uuid == app.CCCD for d in c.descriptors)
        ]
        if not writers or not replies:
            continue
        readers = [c for c in replies if {"notify", "indicate"}.intersection(c.properties)]
        if (
            not readers
            # Qt keeps one service per UUID, so a repeated one has no known winner.
            or sum(s.uuid == service.uuid for s in services) != 1
            or any(
                client.services.get_characteristic(c.handle) is not c for c in (*writers, *readers)
            )
        ):
            break
        return Endpoints(tuple(writers), tuple(readers))
    raise BedNotConnectedError("smartlife_receiver")


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    endpoints: Endpoints
    stream: wire.Stream = field(default_factory=wire.Stream)
    pending: dict[str, asyncio.Future[wire.Reading | None]] = field(default_factory=dict)
    failures: int = 0
    service_errors: int = 0
    retiring: bool = False
    combined: bool | None = None
    bounds: tuple[date, date] | None = None
    settings_read: bool = False
    last_today: float = 0
    today: date | None = None
    alarms: dict[int, wire.Alarm] | None = None
    incoming: dict[int, wire.Alarm] | None = None
    list_started: float = 0
    listing: asyncio.Event = field(default_factory=asyncio.Event)
    turns: wire.TurnStream | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    history: dict[str, wire.TurnStream] = field(default_factory=dict)

    def updating_alarms(self) -> bool:
        if (
            self.incoming is not None
            and asyncio.get_running_loop().time() - self.list_started >= app.ALARM_TIMEOUT
        ):
            self.incoming = None
        return self.incoming is not None

    @property
    def active(self) -> str:
        if self.combined is None:
            return ""
        return "C" if self.combined else "LR"

    def alarm_frame(self, frame: str) -> int | None:
        try:
            record = {"<ARS>": "S", "<ARE>": "E"}.get(frame) or wire.Alarm.parse(frame)
        except ValueError:
            record = None
        return self.alarm_event(record)

    def alarm_event(self, record: wire.Alarm | str | None) -> int | None:
        if record == "S":
            self.alarms = None
            self.incoming = {}
            self.list_started = asyncio.get_running_loop().time()
        elif record == "E":
            self.alarms, self.incoming = self.incoming, None
            self.listing.set()
            if self.alarms is not None:
                return len(self.alarms)
        elif self.incoming is not None:
            if not isinstance(record, wire.Alarm):
                self.incoming = None
                return None
            if record.index in self.incoming and self.incoming[record.index] != record:
                self.incoming = None
            else:
                self.incoming[record.index] = record
        return None


class SmartlifeLink(BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        if self.profile.variant != app.IOBED:
            return app.CHANNEL
        return self._link.endpoints.writers[0].uuid if self._link else ""

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def _format_command_trace_payload(self, command: bytes) -> None:
        # Even a request may reveal the user's schedule or sleep dates.
        return None

    def current(self, link: Link) -> bool:
        return (
            self._link is link
            and link.client is self.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    @property
    def link(self) -> Link:
        if self._link is None or not self.current(self._link):
            note_frame_skipped()
            raise BedNotConnectedError("smartlife_receiver")
        return self._link

    def _check(self, link: Link) -> None:
        if not self.current(link) or link.retiring:
            note_frame_skipped()
            raise BedNotConnectedError("smartlife_receiver")

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self.current(self._link):
                return
            if self._link is not None:
                self.on_disconnect()
            client = self.client
            if client is None:
                raise BedNotConnectedError("smartlife_receiver")
            link = Link(
                client,
                self._coordinator.connection_generation,
                endpoints(client, self._coordinator.address, self.profile.variant),
                stream=wire.Stream(preserve_spaces=self.profile.mobile),
            )
            if not self.profile.cow:
                link.combined = False
            self._link = link

            def receive(sender: BleakGATTCharacteristic, chunk: bytearray) -> None:
                if (
                    not self.current(link)
                    or link.retiring
                    or not any(
                        sender.handle == c.handle and sender.uuid == c.uuid
                        for c in link.endpoints.readers
                    )
                ):
                    return
                self.forward_raw_notification(sender.uuid, bytes(chunk), log_payload=False)
                for frame in link.stream.feed(bytes(chunk)):
                    try:
                        self._receive(link, frame)
                    except ValueError:
                        # Never include the record or the parser's exception in logs.
                        continue

            try:
                for char in link.endpoints.readers:
                    await client.start_notify(char, receive)
                    self._check(link)
            except BaseException:
                if self._link is link:
                    self.on_disconnect()
                raise

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            for pending in link.pending.values():
                if not pending.done():
                    pending.set_result(None)
            link.listing.set()
            link.finished.set()
            link.history.clear()
            link.alarms = link.incoming = None
            link.turns = None

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            self.on_disconnect()
            if link is not None and link.client.is_connected:
                for char in link.endpoints.readers:
                    await link.client.stop_notify(char)

    def _receive(self, link: Link, frame: str) -> None:
        if frame.startswith("<AR"):
            count = link.alarm_frame(frame)
            if count is not None:
                self.forward_controller_state_updates(state.ALARMS(count))
            return
        if frame.startswith("<DG"):
            if link.turns is not None and link.turns.feed(frame):
                link.finished.set()
            return
        prefix = next((p for p in link.pending if frame.startswith(p)), None)
        matched = prefix is not None
        value = wire.parse(frame, cow=self.profile.cow, matched=matched)
        if value is None:
            return
        if frame.startswith("<OS") and isinstance(value, bool):
            if link.combined != value:
                link.settings_read = False
            link.combined = value
        updates = state.updates(frame[1:3], frame[3], value, link.active, matched)
        if updates:
            self.forward_controller_state_updates(*updates)
        if prefix is not None:
            future = link.pending.pop(prefix)
            if not future.done():
                future.set_result(value)

    def _retire(self, link: Link) -> None:
        if link.retiring or not self.current(link):
            return
        link.retiring = True
        self._coordinator.entry.async_create_background_task(
            self._coordinator.hass,
            self._coordinator.async_recover_unresponsive_session(lambda: self.current(link)),
            name="smartlife_notification_timeout",
        )

    async def request(
        self,
        link: Link,
        request: wire.Request,
        *,
        track: bool = False,
        required: bool = True,
        wait: bool = True,
        before_write: Callable[[], None] | None = None,
    ) -> wire.Reading | None:
        """Arm before submission, start the timeout only after the write settles."""
        mobile = self.profile.mobile
        prefix = wire.mobile_signal(request) if mobile else request.prefix
        timeout = app.MOBILE_REPLY if mobile else app.REPLY_SECONDS

        def check() -> None:
            self._check(link)
            if before_write is not None:
                before_write()

        for _ in range(3 if mobile else 1):
            self._check(link)
            future = asyncio.get_running_loop().create_future() if prefix and wait else None
            if future is not None:
                link.pending[prefix] = future
            try:
                try:
                    for char in link.endpoints.writers:
                        await self._write_gatt_with_retry(
                            char.uuid,
                            request.data,
                            response=mobile and "write-without-response" not in char.properties,
                            characteristic=char,
                            expected_client=link.client,
                            before_write=check,
                            track_command_write=track,
                            settle_write=True,
                            write_timeout=app.MOBILE_IO if mobile else app.REPLY_SECONDS,
                        )
                except BleakError, TimeoutError:
                    if mobile:
                        link.service_errors += 1
                        if link.service_errors >= 4:
                            self._retire(link)
                    else:
                        link.failures += 1
                    raise
                self._check(link)
                if self._coordinator.cancel_command.is_set():
                    raise asyncio.CancelledError
                if future is None:
                    return None
                try:
                    async with asyncio.timeout(timeout):
                        value = await future
                except TimeoutError:
                    continue
                self._check(link)
                link.failures = 0
                return value
            finally:
                if future is not None and link.pending.get(prefix) is future:
                    del link.pending[prefix]

        link.failures += 1
        if mobile and link.failures >= 2:
            self._retire(link)
            raise BedCommandTimedOutError
        if required:
            raise BedCommandTimedOutError
        return None

    async def refresh_list(self, link: Link) -> dict[int, wire.Alarm]:
        if link.updating_alarms():
            raise invalid("smartlife_alarm")
        link.listing.clear()
        link.alarms = None
        try:
            await self.request(link, wire.ALARMS)
            async with asyncio.timeout(app.ALARM_TIMEOUT):
                await link.listing.wait()
            self._check(link)
            if link.alarms is None:
                raise invalid("smartlife_alarm")
            return link.alarms
        except TimeoutError:
            raise BedCommandTimedOutError from None
        finally:
            link.incoming = None

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    async def stop_all(self) -> None:
        """Discrete targets have no release. Relaxation has its own stop switch."""

    async def _unsupported(self, memory_num: int | None = None) -> None:
        note_frame_skipped()
        raise self.not_supported("adjustable base motors or position presets")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported
