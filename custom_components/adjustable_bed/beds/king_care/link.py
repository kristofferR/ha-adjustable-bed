"""One King Care connection: paced writes, matched replies and the alarm list."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from ...codec import king_care as wire
from ...codec.smartlife import Alarm, Stream
from ...command_scheduler import note_frame_skipped
from ...controller_state import AnyStateKey, StateUpdate
from ...diagnostic_payloads import format_payload
from ...errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ...profiles import king_care as app
from ..aireloom_adapt.mattress import MattressController
from . import state

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

type Awaited = tuple[str, str]

# Alarm records, history dates and turns, and body pressure.
_PRIVATE: Final = re.compile(rb"<AS|AR[LRC]|<D[SG]|<PR")


def _first(client: BleakClient, uuid: str) -> BleakGATTCharacteristic | None:
    """The app looks a characteristic up by UUID alone and takes the first."""
    return next((c for s in client.services for c in s.characteristics if c.uuid == uuid), None)


def route(client: BleakClient, name: str | None) -> app.Transport:
    found = app.transport(
        name, {c.uuid for s in client.services for c in s.characteristics}
    )
    if found is None:
        raise BedNotConnectedError("king_care_receiver")
    return found


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    transport: app.Transport
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    pending: dict[Awaited, asyncio.Future[wire.Reading]] = field(default_factory=dict)
    free_at: float = 0
    busy: bool = False
    # The sides whose settings were read. Another mode has other sides to read.
    hydrated: str = ""
    # What this session's bed has reported. Older values cannot prove that it is still.
    reported: set[AnyStateKey] = field(default_factory=set)
    alarms: dict[int, Alarm] | None = None
    incoming: dict[int, Alarm] | None = None
    listed: asyncio.Event = field(default_factory=asyncio.Event)
    # King Care reads each notification on its own. BEREX joins them.
    stream: Stream = field(default_factory=Stream)
    turns: wire.TurnStream | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)

    def alarm(self, record: wire.Reading) -> int | None:
        """Collect one list. An unreadable record makes the whole list unusable."""
        if record == "S":
            self.alarms, self.incoming = None, {}
        elif record == "E" and self.incoming is not None:
            # An end without its start belongs to an interrupted or damaged list.
            self.alarms, self.incoming = self.incoming, None
            self.listed.set()
            return len(self.alarms)
        elif self.incoming is not None:
            if isinstance(record, Alarm) and record.index not in self.incoming:
                self.incoming[record.index] = record
            else:
                self.incoming = None
        return None


class KingCareLink(MattressController):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, model: app.Model, name: str | None
    ) -> None:
        super().__init__(coordinator)
        self.model = model
        self._ble_name = name
        self._link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return (self._link.transport if self._link else app.PLAIN).write

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        """Leave the user's schedule and history dates out of traces and logs."""
        text = wire.unwrap(command) if command.startswith(b"\xfe") else command
        return None if text is None or _PRIVATE.search(text) else format_payload(command)

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({app.PLAIN.notify, app.WRAPPED.notify})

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
            raise BedNotConnectedError
        return self._link

    def _check(self, link: Link) -> None:
        if not self.current(link):
            note_frame_skipped()
            raise BedNotConnectedError

    def _open(self, client: BleakClient) -> Link:
        """Find this connection's characteristics."""
        transport = route(client, self._ble_name)
        write, notify = _first(client, transport.write), _first(client, transport.notify)
        if write is None or notify is None:
            raise BedNotConnectedError("king_care_receiver")
        return Link(client, self._coordinator.connection_generation, transport, write, notify)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self.current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            link = self._link = self._open(client)

            def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self.current(link):
                    self._receive(link, bytes(data))

            try:
                await client.start_notify(link.notify, receive)
                self._check(link)
            except BaseException:
                self.on_disconnect()
                raise

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is None:
            return
        for pending in link.pending.values():
            pending.cancel()
        link.alarms = link.incoming = link.turns = None
        link.listed.set()
        link.finished.set()

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            self.on_disconnect()
            if link is not None and link.client.is_connected:
                await link.client.stop_notify(link.notify)

    def _receive(self, link: Link, data: bytes) -> None:
        payload = wire.unwrap(data) if link.transport.wrapped else data
        # A cut-off text could be part of a private record, so it is not logged either.
        whole = payload is not None and payload[:1] == b"<" and payload[-1:] == b">"
        self.forward_raw_notification(
            link.transport.notify,
            data,
            log_payload=whole and payload is not None and not _PRIVATE.search(payload),
        )
        if payload is None:
            return
        for reply in wire.parse(payload.decode("utf-8", "replace")):
            self._accept(link, reply)

    def _updates(self, reply: wire.Reply) -> list[StateUpdate]:
        return state.updates(reply, self.model)

    def _accept(self, link: Link, reply: wire.Reply) -> None:
        """Take one decoded reply, then wake the query that waits for it."""
        if reply.op == "AR":
            count = link.alarm(reply.value)
            if count is not None:
                self.forward_controller_state_updates(state.ALARMS(count))
        elif reply.op == "DG":
            if link.turns is not None and isinstance(reply.value, str):
                try:
                    if link.turns.feed(reply.value):
                        link.finished.set()
                except ValueError:
                    # Never put the record or its parse error in the log.
                    return
        else:
            if reply.op == "SR":
                link.busy = reply.value is True
            self.report(link, *self._updates(reply))
        for key in ((reply.op, reply.side), (reply.op, "")):
            future = link.pending.pop(key, None)
            if future is not None and not future.done():
                future.set_result(reply.value)

    def report(self, link: Link, *updates: StateUpdate) -> None:
        link.reported.update(update.key for update in updates)
        self.forward_controller_state_updates(*updates)

    def now(self, link: Link, key: AnyStateKey) -> object:
        """The value this session's bed reported, or None."""
        return self._coordinator.controller_state.get(key) if key in link.reported else None

    async def send(
        self,
        link: Link,
        request: wire.Request,
        *,
        track: bool = True,
        cancel: asyncio.Event | None = None,
        before_write: Callable[[], None] | None = None,
        changes: AnyStateKey | None = None,
    ) -> None:
        """Write one frame, at least 200 ms after the one before it.

        What the frame ``changes`` is unknown from the write until the bed answers.
        """

        def check() -> None:
            self._check(link)
            if before_write is not None:
                before_write()
            if changes is not None:
                link.reported.discard(changes)

        loop = asyncio.get_running_loop()
        self._check(link)
        if (wait := link.free_at - loop.time()) > 0:
            try:
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                if track:
                    note_frame_skipped()
                raise
        data = wire.wrap(request.data) if link.transport.wrapped else request.data
        try:
            await self._write_gatt_with_retry(
                link.transport.write,
                data,
                cancel_event=cancel,
                # Android's default write type for these properties.
                response="write-without-response" not in link.write.properties,
                characteristic=link.write,
                expected_client=link.client,
                before_write=check,
                track_command_write=track,
                settle_write=True,
                write_timeout=app.WRITE_TIMEOUT,
            )
        finally:
            link.free_at = loop.time() + app.WRITE_GAP
        if (cancel or self._coordinator.cancel_command).is_set():
            raise asyncio.CancelledError

    async def ask(
        self,
        link: Link,
        request: wire.Request,
        op: str,
        side: str = "",
        *,
        attempts: int = 1,
        required: bool = False,
    ) -> wire.Reading:
        """Send one query and wait for its reply. ``None`` means the bed kept silent."""
        key = op, side
        for _ in range(attempts):
            future: asyncio.Future[wire.Reading] = asyncio.get_running_loop().create_future()
            link.pending[key] = future
            try:
                await self.send(link, request, track=False)
                async with asyncio.timeout(app.REPLY_SECONDS):
                    return await future
            except TimeoutError:
                self._check(link)
            except asyncio.CancelledError:
                # A dropped link cancels the reply, not this task.
                if future.cancelled() and not self.current(link):
                    raise BedNotConnectedError from None
                raise
            finally:
                if link.pending.get(key) is future:
                    del link.pending[key]
        if required:
            raise BedCommandTimedOutError
        return None

    async def list_alarms(self, link: Link) -> dict[int, Alarm]:
        """Read a complete list. Only that may authorize a change."""
        link.listed.clear()
        link.alarms = link.incoming = None
        await self.send(link, wire.ALARMS, track=False)
        try:
            async with asyncio.timeout(app.LIST_SECONDS):
                await link.listed.wait()
        except TimeoutError:
            raise invalid("king_care_alarm_list") from None
        self._check(link)
        if link.alarms is None:
            raise invalid("king_care_alarm_list")
        return link.alarms
