"""Session-owned GATT traffic and response correlation for Taly."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from ...codec import taly as wire
from ...command_scheduler import admit_frame, note_frame_skipped
from ...errors import BedNotConnectedError
from ...profiles.taly import CHUNK_DELAY, CHUNK_LIMIT
from ..base import BedController
from ..cancellation import cancellable, settled

if TYPE_CHECKING:
    from ..lifecycle import ControllerSession


@dataclass(slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool
    tx_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    pending: tuple[Callable[[wire.Reply], bool], asyncio.Future[wire.Reply]] | None = None


class TalyTransport(BedController):
    """Own the exact characteristic pair and at most one reply waiter per link."""

    _link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def live(self, expected: Link | None = None) -> Link:
        link = self._link
        if (
            link is None
            or (expected is not None and link is not expected)
            or self.client is not link.client
            or not link.client.is_connected
        ):
            raise BedNotConnectedError()
        return link

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is not None and client.address.upper() == self._coordinator.address.upper():
            for service in client.services:
                if service.uuid.lower() != wire.SERVICE:
                    continue
                write = service.get_characteristic(wire.WRITE)
                notify = service.get_characteristic(wire.NOTIFY)
                if (
                    write is not None
                    and notify is not None
                    and {"write", "write-without-response"}.intersection(write.properties)
                    and {"notify", "indicate"}.intersection(notify.properties)
                ):
                    self._link = Link(
                        client, write, notify, "write-without-response" not in write.properties
                    )
                    return
        raise BedNotConnectedError("taly_receiver_mismatch")

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self.live()

        def notify(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._link is not link
                or self.client is not link.client
                or sender is not link.notify
            ):
                return
            if (reply := wire.notification(bytes(data))) is None:
                return
            self.process_reply(reply)
            if link.pending is not None:
                match, future = link.pending
                if not future.done() and match(reply):
                    future.set_result(reply)

        await link.client.start_notify(link.notify, notify)

    async def stop_notify(self) -> None:
        if self._link is not None and self._link.client.is_connected:
            with suppress(BleakError):
                await self._link.client.stop_notify(self._link.notify)

    def on_disconnect(self) -> None:
        if self._link is not None and self._link.pending is not None:
            self._link.pending[1].cancel()
        self._link = None

    def process_reply(self, reply: wire.Reply) -> None:
        """Publish recognized notifications for a current target."""

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    @asynccontextmanager
    async def transaction(self, expected: Link | None = None) -> AsyncGenerator[Link]:
        link = self.live(expected)
        async with link.tx_lock:
            yield self.live(link)

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command[4:9] == b"\x01\0\x2b\x14\x0f" or command[4:8] in (
            b"\xfd\x14\x02\x06",
            b"\xff\x14\x02\x11",
            b"\xfe\x14\0\x0b",
        ):
            return None
        return super()._format_command_trace_payload(command)

    async def send(
        self,
        link: Link,
        frame: bytes,
        *,
        cancel: asyncio.Event | None = None,
        preparation: bool = False,
        validate: Callable[[], None] | None = None,
        on_admit: Callable[[], None] | None = None,
    ) -> None:
        self.live(link)
        cancel = cancel if cancel is not None else self._coordinator.cancel_command
        limit = (
            CHUNK_LIMIT
            if link.response
            else min(CHUNK_LIMIT, link.write.max_write_without_response_size)
        )
        if limit < 1:
            raise BedNotConnectedError("taly_receiver_mismatch")

        def before_write(first_chunk: bool) -> None:
            if first_chunk and not preparation:
                # The chunks of a long frame are sent with an event of their own.
                admit_frame(cancel)
            try:
                self.live(link)
                if validate is not None:
                    validate()
                if first_chunk and on_admit is not None:
                    on_admit()
            except asyncio.CancelledError, ConnectionError, ServiceValidationError:
                if not preparation:
                    note_frame_skipped()
                raise

        if cancel.is_set():
            if not preparation:
                note_frame_skipped()
            raise asyncio.CancelledError

        async def submit(packet_cancel: asyncio.Event) -> None:
            for offset in range(0, len(frame), limit):
                if offset:
                    await asyncio.sleep(CHUNK_DELAY)
                await self._write_gatt_with_retry(
                    wire.WRITE,
                    frame[offset : offset + limit],
                    cancel_event=packet_cancel,
                    response=link.response,
                    characteristic=link.write,
                    expected_client=link.client,
                    before_write=partial(before_write, offset == 0),
                    write_timeout=1,
                    settle_write=True,
                    track_command_write=not preparation,
                )

        if len(frame) > limit:
            # Once fragmentation starts, drain the record before another
            # command can take the GATT lane. A changed link still fences it.
            await settled(submit(asyncio.Event()), eager_start=True)
        else:
            await submit(cancel)

    async def request(
        self,
        link: Link,
        frame: bytes,
        scopes: tuple[bytes, ...],
        match: Callable[[wire.Reply], bool],
        *,
        timeout: float = 1.0,
        attempts: int = 3,
        preparation: bool = False,
        validate: Callable[[], None] | None = None,
        on_admit: Callable[[], None] | None = None,
    ) -> wire.Reply:
        cancel = asyncio.Event() if preparation else self._coordinator.cancel_command

        async def exchange() -> wire.Reply:
            future = asyncio.get_running_loop().create_future()
            link.pending = (lambda reply: reply.scope in scopes and match(reply), future)
            try:
                for attempt in range(attempts):
                    await self.send(
                        link,
                        frame,
                        cancel=cancel,
                        preparation=preparation,
                        validate=validate,
                        on_admit=on_admit,
                    )
                    try:
                        async with asyncio.timeout(timeout):
                            return await asyncio.shield(future)
                    except TimeoutError:
                        if attempt + 1 == attempts:
                            raise
                        await asyncio.sleep(0.5)
                        if future.done():
                            return future.result()
                raise AssertionError("Taly request needs at least one attempt")
            finally:
                link.pending = None
                future.cancel()

        try:
            reply = await cancellable(exchange(), cancel)
        except asyncio.CancelledError:
            # A disconnected link cancels its reply waiter. Preserve ordinary
            # command cancellation only while that link is still current.
            self.live(link)
            raise
        self.live(link)
        if validate is not None:
            validate()
        return reply
