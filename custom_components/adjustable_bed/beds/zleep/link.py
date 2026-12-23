"""One authenticated ZLEEP AI link: roles, handshake, paced writes and replies."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import batched
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components import bluetooth

from ...codec import zleep as codec
from ...codec.zleep import Property, Value
from ...command_scheduler import current_command_context, note_frame_skipped
from ...errors import BedNotConnectedError
from ...profiles import zleep as app
from ..base import BedController
from ..bluez_write import native_bluez_backend
from ..cancellation import cancellable

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
# The size without a larger negotiated MTU.
_DEFAULT_CAPACITY: Final = 20


@dataclass(eq=False, slots=True)
class Link:
    """One connection's characteristic, stream and reported values."""

    client: BleakClient
    io: BleakGATTCharacteristic
    is_current: Callable[[], bool]
    # What the device advertises, for the handshake.
    address: bytes = field(repr=False)
    # Set while the device accepts property messages.
    ready: bool = False
    subscribed: bool = False
    # How many properties one read names.
    read_size: int = app.READ_SIZE
    # What a write without response carries, where BlueZ had to be asked.
    capacity: int = 0
    replies: codec.Replies = field(default_factory=codec.Replies)
    handshake: asyncio.Queue[bytes] = field(default_factory=lambda: asyncio.Queue(maxsize=4))
    values: dict[Property, Any] = field(default_factory=dict)
    # Counts and announces reports, for a read that waits for its reply.
    seen: dict[Property, int] = field(default_factory=dict)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    lane: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_write: float = 0.0


def resolve(client: BleakClient) -> BleakGATTCharacteristic:
    """Return the control characteristic; the last control service listed wins."""
    found = None
    for service in client.services:
        if (uuid := codec.ROLES.get(service.uuid.lower())) is not None:
            found = service.get_characteristic(uuid) or found
    if (
        found is None
        or not {"notify", "indicate"}.intersection(found.properties)
        or not {"write", "write-without-response"}.intersection(found.properties)
    ):
        raise BedNotConnectedError("zleep_receiver")
    return found


async def _wait(event: asyncio.Event) -> None:
    await event.wait()


class ZleepLink(BedController):
    """Own one session; the product controllers interpret its reports."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.IO if self._link is None else self._link.io.uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def restore_notifications_after_cancel(self) -> bool:
        # A new subscription needs a new handshake, which async_refresh_auth runs.
        return False

    async def _drop(self, link: Link) -> None:
        """Try to end a link that refused a stop."""
        if not self._owns(link):
            return
        try:
            async with asyncio.timeout(app.REPLY_TIMEOUT_S):
                await link.client.disconnect()
        except (BleakError, OSError, TimeoutError):
            _LOGGER.debug("Could not disconnect after a refused stop", exc_info=True)

    def _advertised(self) -> codec.Advertised:
        """The device's own record, whose address the handshake proves."""
        info = bluetooth.async_last_service_info(
            self._coordinator.hass, self._coordinator.address, connectable=True
        )
        found = (
            app.identify(info.service_data, info.manufacturer_data) if info is not None else None
        )
        if found is None:
            raise BedNotConnectedError("zleep_advertisement")
        product, record = found
        if product is not self.profile:
            raise BedNotConnectedError("zleep_model", model=product.label)
        return record

    def _owns(self, link: Link) -> bool:
        return self._link is link and self.client is link.client and link.is_current()

    def _check(self, link: Link) -> None:
        if not self._owns(link) or not link.client.is_connected:
            raise BedNotConnectedError

    def _live(self) -> Link:
        link = self._link
        if link is None or not link.ready:
            raise BedNotConnectedError
        self._check(link)
        return link

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        session.store_device_info(None, self.profile.label)
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None or not client.is_connected or not session.is_current():
            raise BedNotConnectedError
        record = self._advertised()
        self._link = link = Link(
            client, resolve(client), session.is_current, record.address,
            read_size=app.READ_SIZE if record.main else 1,
        )
        await self._learn_capacity(link)
        await session.async_start_notify()
        await self._authenticate(link)

    async def _learn_capacity(self, link: Link) -> None:
        """Ask BlueZ for the negotiated size, since it may report only the default."""
        if (
            "write-without-response" in link.io.properties
            and link.io.max_write_without_response_size <= _DEFAULT_CAPACITY
            and (backend := native_bluez_backend(link.client)) is not None
        ):
            with suppress(BleakError, OSError, TimeoutError):
                async with asyncio.timeout(app.REPLY_TIMEOUT_S):
                    await backend._acquire_mtu()
                link.capacity = backend.mtu_size - 3
            self._check(link)

    async def async_refresh_auth(self) -> None:
        if (link := self._link) is not None and not link.ready:
            await self.start_notify(self._notify_callback)
            await self._authenticate(link)

    async def async_resume_session(self) -> None:
        await self.async_refresh_auth()

    async def _authenticate(self, link: Link) -> None:
        while not link.handshake.empty():
            link.handshake.get_nowait()
        await asyncio.sleep(app.NOTIFY_SETTLE_S)
        await self._write(link, codec.hello(link.address), asyncio.Event(), track=False, gap=0)
        try:
            async with asyncio.timeout(app.REPLY_TIMEOUT_S):
                while not codec.is_challenge(challenge := await link.handshake.get()):
                    pass
            await self._write(
                link, codec.answer(link.address, challenge), asyncio.Event(), track=False, gap=0
            )
            async with asyncio.timeout(app.REPLY_TIMEOUT_S):
                while (accepted := codec.handshake_result(await link.handshake.get())) is None:
                    pass
        except TimeoutError as err:
            raise BedNotConnectedError("zleep_handshake") from err
        if not accepted:
            raise BedNotConnectedError("zleep_handshake")
        self._check(link)
        link.ready = True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        link = self._link
        if link is None or link.subscribed:
            return
        self._check(link)

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._owns(link):
                self._receive(link, bytes(data))

        # Half a reply from an earlier subscription would swallow the handshake.
        link.replies = codec.Replies()
        async with self._ble_lock:
            await link.client.start_notify(link.io, receive)
        link.subscribed = True

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not link.subscribed:
            return
        link.ready = link.subscribed = False
        self._forget()
        if self.client is link.client and link.client.is_connected:
            async with self._ble_lock:
                await link.client.stop_notify(link.io)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            link.ready = False
            link.changed.set()
            self._forget()

    def _forget(self) -> None:
        """Clear the state this link reported."""

    def _receive(self, link: Link, data: bytes) -> None:
        if not link.ready and not link.replies.pending and data[:1] in (b"\x81", b"\x83"):
            # Handshake frames prove the device's address, so they are not forwarded.
            if not link.handshake.full():
                link.handshake.put_nowait(data)
            return
        for raw, message in link.replies.feed(data, asyncio.get_running_loop().time()):
            found = codec.reports(message)
            if not any(app.is_private(item.target, self.profile.family) for item in found):
                self.forward_raw_notification(link.io.uuid, raw)
            for item in found:
                link.seen[item.target] = link.seen.get(item.target, 0) + 1
                self._report(link, item.target, item.value)
            if found:
                link.changed.set()

    def _report(self, link: Link, target: Property, value: object) -> None:
        """Consume one reported property."""

    async def _write(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
        gap: float | None = None,
        yields: bool = False,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        """Send one whole message, spaced from the last one as the app spaces them.

        One that ``yields`` stays unsent when a command waits for the link.
        """
        loop = asyncio.get_running_loop()
        async with link.lane:
            try:
                await cancellable(asyncio.sleep(max(0.0, link.next_write - loop.time())), cancel)
            except asyncio.CancelledError:
                if track:
                    note_frame_skipped()
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise
                return
            if yields and self._command_waits():
                return
            response = "write-without-response" not in link.io.properties
            if not response and len(frame) > max(
                link.capacity, link.io.max_write_without_response_size
            ):
                # The app never splits a message and asks for a large MTU instead.
                if "write" not in link.io.properties:
                    raise BedNotConnectedError("zleep_message_size")
                response = True
            try:
                await self._write_gatt_with_retry(
                    link.io.uuid, frame, cancel_event=cancel, response=response,
                    characteristic=link.io, expected_client=link.client,
                    before_write=lambda: self._check(link), on_submit=on_submit, on_write=on_write,
                    settle_write=True, write_timeout=app.WRITE_TIMEOUT_S, track_command_write=track,
                )
            finally:
                link.next_write = loop.time() + (app.WRITE_GAP_S if gap is None else gap)

    def _command_waits(self) -> bool:
        """Whether a command or STOP waits for the link while this is neither."""
        scheduler = self._coordinator.command_scheduler
        return current_command_context() is None and bool(
            scheduler.active or scheduler.has_pending or scheduler.has_pending_stop
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # Every message is sent once; the pulse settings never repeat one.
        await self._write(self._live(), command, cancel_event or self._coordinator.cancel_command)

    async def set_property(self, target: Property, value: Value) -> None:
        """Write one property for the running command."""
        link = self._live()
        await self._write(
            link, codec.control(target, value), self._coordinator.cancel_command,
            on_write=lambda: link.values.__setitem__(target, value),
        )

    async def _query(self, link: Link, targets: Iterable[Property]) -> None:
        """Read properties, as many per message as this module takes."""
        cancel = self._cancel_event
        for batch in batched(targets, link.read_size, strict=False):
            await self._write(link, codec.query(batch), cancel, track=False)

    async def _ask(self, link: Link, targets: tuple[Property, ...]) -> bool:
        """Read properties and wait until each was reported; False on no answer."""
        cancel = self._cancel_event
        before = {target: link.seen.get(target, 0) for target in targets}
        await self._query(link, targets)

        def answered() -> bool:
            return all(link.seen.get(target, 0) > count for target, count in before.items())

        try:
            async with asyncio.timeout(app.REPLY_TIMEOUT_S):
                while not answered():
                    link.changed.clear()
                    await cancellable(_wait(link.changed), cancel)
                    self._check(link)
        except TimeoutError:
            return False
        return True

    @property
    def _cancel_event(self) -> asyncio.Event:
        """The running operation's cancel event, or a fresh one outside any."""
        context = current_command_context()
        return asyncio.Event() if context is None else context.cancel_event

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if command[:1] in (b"\x80", b"\x82"):
            # Both handshake writes carry the device's address.
            return {"hex": "**REDACTED**", "length": len(command), "ascii_preview": None}
        return super()._format_command_trace_payload(command)
