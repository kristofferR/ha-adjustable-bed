"""One Bryte channel negotiation and its serialized transactions."""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING
from uuid import UUID

from bleak.exc import BleakError

from ...codec import bryte as wire
from ...command_scheduler import (
    admit_frame,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...errors import BedNotConnectedError, invalid
from ...profiles import bryte as app
from ...profiles import bryte_sleep as sleep
from ..cancellation import cancellable, settled

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


@dataclass(slots=True)
class _Pending:
    opcode: int
    tx: int
    future: asyncio.Future[wire.Reply]
    # Multipart replies carry no separate status.
    success: int | None
    on_ack: Callable[[bytes], None] | None


class Link:
    """A channel and transaction ID space belong to exactly one BLE connection."""

    def __init__(
        self,
        client: BleakClient,
        lock: asyncio.Lock,
        current: Callable[[], bool],
        broadcast: Callable[[bytes], None],
    ) -> None:
        self.client = client
        self._lock = lock
        self._current = current
        self._broadcast = broadcast
        self._responses = wire.Receiver()
        self._pending: _Pending | None = None
        self._tx = 0
        self._subscribed: dict[str, BleakGATTCharacteristic] = {}
        self._reply_uuid = ""
        self.route = app.V4
        self._writer: BleakGATTCharacteristic
        self.serial = ""
        self.firmware: tuple[int, ...] = ()
        self.recovery = self.reachable = self.ready = False

    def check(self) -> None:
        if not self._current() or not self.client.is_connected:
            raise BedNotConnectedError()

    def _characteristic(self, service: str, uuid: str, *properties: str) -> BleakGATTCharacteristic:
        self.check()
        matches = [
            char
            for svc in self.client.services
            if svc.uuid == service
            for char in svc.characteristics
            if char.uuid == uuid
        ]
        if len(matches) != 1 or not set(properties).intersection(matches[0].properties):
            raise BedNotConnectedError("bryte_receiver")
        return matches[0]

    async def _subscribe(self, uuid: str, response: bool) -> None:
        target = self._characteristic(self.route.service, uuid, "notify")
        if response:
            if uuid in (self.route.broadcast, self.route.writer):
                raise BedNotConnectedError("bryte_receiver")
            self._reply_uuid = uuid
            self._responses = wire.Receiver()

        def receive(_char: BleakGATTCharacteristic, value: bytearray) -> None:
            if not self._current() or not value or not self.client.is_connected:
                return
            try:
                if not response:
                    if self.ready:
                        self._broadcast(bytes(value))
                elif uuid == self._reply_uuid and self._pending is not None:
                    pending = self._pending
                    if not pending.future.done() and value[:2] == bytes((pending.opcode, pending.tx)):
                        reply = self._responses.feed(bytes(value))
                        if reply:
                            # A broadcast can arrive before the writer resumes.
                            if reply.status == pending.success and pending.on_ack is not None:
                                pending.on_ack(reply.data)
                            pending.future.set_result(reply)
            except ValueError:
                if response and self._pending and not self._pending.future.done():
                    self._pending.future.set_exception(invalid("bryte_reply"))

        await self.client.start_notify(target, receive)
        self._subscribed[uuid] = target

    async def _switch(self, uuid: str) -> None:
        self.check()
        old = self._reply_uuid
        self._reply_uuid = ""
        await self.client.stop_notify(self._subscribed[old])
        del self._subscribed[old]
        await self._subscribe(uuid, True)

    async def open(self, serial: str, license_input: str, environment: str) -> None:
        """Choose the info table by GATT, then choose the transport by software."""
        initial = app.V4 if self.client.services.get_service(app.V4.service) else app.V3
        values = []
        for uuid in initial.reads:
            if uuid:
                char = self._characteristic(initial.info, uuid, "read")
                values.append((await self.client.read_gatt_char(char)).decode())
            else:
                values.append("")
        _, self.serial, _, firmware, software = values
        if (
            not serial
            or not self.serial.strip()
            or not (serial in self.serial or self.serial in serial)
        ):
            raise BedNotConnectedError("bryte_receiver")
        self.firmware = app.version(firmware)
        ids = app.validation_ids(self.firmware)
        self.route = app.V4 if app.version(software) >= (4, 0) else app.V3
        if self.route is app.V4 and not license_input.strip():
            raise invalid("bryte_license")
        self._writer = self._characteristic(
            self.route.service, self.route.writer, "write", "write-without-response"
        )
        await self._subscribe(self.route.response, True)
        await self._subscribe(self.route.broadcast, False)
        if self.route is app.V3:
            nonce = int.from_bytes(secrets.token_bytes(8), signed=True)
            index = wire.channel_index(await self.exchange(wire.channel(nonce)), nonce)
            await self._switch(app.short(f"000{index}"))
        else:
            name = str(UUID(bytes=secrets.token_bytes(16), version=4))
            echo, tx, bed, mode = wire.parse_challenge(await self.exchange(wire.challenge(name)))
            if echo != name or mode not in (1, 2, 3):
                raise invalid("bryte_reply")
            await self._switch(str(UUID(tx)))
            auth = await self.exchange(wire.authorize(name, bed, self.serial, license_input, mode))
            if auth[:1] != b"\x01":
                raise invalid("bryte_incompatible" if auth[:1] == b"\x03" else "bryte_license")
        settings = wire.fields(await self.exchange(wire.read_settings(*ids)))
        received, self.recovery = app.environment(settings)
        if received != environment:
            raise invalid("bryte_environment")
        self.reachable = wire.reachability(await self.exchange(wire.information(1)))
        self.ready = True

    async def open_without_session(self) -> None:
        """Open a first-generation mattress, which answers requests as they come.

        A mattress that needs the negotiated channel or authorization is refused
        before the first request.
        """
        if self.client.services.get_service(app.V4.service):
            raise invalid("bryte_sleep_session")
        self.route = app.V3
        values = []
        for uuid in self.route.reads:
            char = self._characteristic(self.route.info, uuid, "read")
            values.append((await self.client.read_gatt_char(char)).decode().strip("\0 "))
        model, self.serial, _, firmware, software = values
        if not sleep.supported(model) or sleep.needs_session(software):
            raise invalid("bryte_sleep_session")
        self._writer = self._characteristic(
            self.route.service, self.route.writer, "write", "write-without-response"
        )
        await self._subscribe(self.route.response, True)
        await self._subscribe(self.route.broadcast, False)
        # The answer proves that the mattress takes requests without a session.
        info = wire.fields(await self.exchange(wire.information(sleep.FIRMWARE_INFO)))
        self.firmware = app.version(info.get(sleep.FIRMWARE_INFO, b"").decode() or firmware)
        self.ready = True

    async def exchange(
        self,
        request: wire.Request,
        cancel: asyncio.Event | None = None,
        *,
        timeout: float = app.RESPONSE_TIMEOUT,
        admit: Callable[[], bool] | None = None,
        on_ack: Callable[[bytes], None] | None = None,
        on_refused: Callable[[], None] | None = None,
    ) -> bytes:
        """Do not retry a fragment or move the rest of a batch onto a new link.

        ``on_refused`` tells a refusal from an answer that was lost.
        """
        try:
            async with asyncio.timeout(timeout):
                return await cancellable(
                    self._exchange(request, cancel, admit, on_ack, on_refused), cancel
                )
        except TimeoutError, ValueError:
            raise invalid("bryte_reply") from None
        except asyncio.CancelledError:
            if cancel is not None:
                note_frame_skipped()
            raise

    async def _exchange(
        self,
        request: wire.Request,
        cancel: asyncio.Event | None,
        admit: Callable[[], bool] | None,
        on_ack: Callable[[bytes], None] | None,
        on_refused: Callable[[], None] | None,
    ) -> bytes:
        async with self._lock:
            self.check()
            if admit is not None and not admit():
                return b""
            self._tx = self._tx % 250 + 1
            future = asyncio.get_running_loop().create_future()
            multipart = request.command in (
                wire.Command.CHALLENGE,
                wire.Command.OPERATIONS,
                wire.Command.READ_SETTINGS,
                wire.Command.READ_SIDE_SETTINGS,
                wire.Command.INFORMATION,
            )
            success = None if multipart else 1
            self._pending = _Pending(request.command, self._tx, future, success, on_ack)
            try:
                for frame in request.frames(self._tx):
                    self.check()
                    if cancel is not None and cancel.is_set():
                        raise asyncio.CancelledError
                    # Keep a STOP's last identity check and write in the same turn.
                    await settled(self._send(frame, cancel), eager_start=admit is not None)
                reply: wire.Reply = await future
                self.check()
                if reply.status != success:
                    if on_refused is not None:
                        on_refused()
                    raise invalid("bryte_reply")
                return reply.data
            finally:
                if not future.cancel() and not future.cancelled():
                    future.exception()  # A lost link may also have failed the pending write.
                self._pending = None

    async def _send(self, frame: bytes, cancel: asyncio.Event | None) -> None:
        self.check()
        if cancel is not None and cancel.is_set():
            raise asyncio.CancelledError
        if cancel is not None:
            admit_frame(cancel)
        async with asyncio.timeout(app.RESPONSE_TIMEOUT):
            await self.client.write_gatt_char(
                self._writer, frame, response="write" in self._writer.properties
            )
        # The mattress acts on a request only once its last fragment (1) arrived.
        if cancel is None or frame[2] != 1:
            note_write_not_counted()
        else:
            note_frame_written(cancel)

    def invalidate(self) -> None:
        self.ready = False
        if self._pending and not self._pending.future.done():
            self._pending.future.set_exception(BedNotConnectedError())

    async def close(self) -> None:
        self.invalidate()
        for target in self._subscribed.values():
            if self.client.is_connected:
                with suppress(BleakError, OSError):
                    await self.client.stop_notify(target)
        self._subscribed.clear()
