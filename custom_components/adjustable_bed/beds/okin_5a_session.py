"""Okin 5A sessions with writes bound to one qualified Nordic UART link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..address_lock import async_get_connect_lock
from ..bluetooth_transport import client_source, esphome_backend
from ..codec.okin_5a import TRANSPORTS
from ..command_scheduler import (
    PairedFramesEnded,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ..errors import BedNotConnectedError
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .okin_7byte import Okin7ByteController
from .proxy_write import proxy_link, write_proxy_response

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from ..profiles.okin_5a import Okin5AProfile
    from .lifecycle import ControllerSession

_WRITE_TIMEOUT: Final = 1.0
_PROXY_DISCONNECT_TIMEOUT: Final = 5.0


def select_nus_writer(client: BleakClient, error_key: str) -> BleakGATTCharacteristic:
    """Return one writable RX handle owned by the client's unique NUS service."""
    transport = TRANSPORTS["nus"]
    table = client.services
    services = [service for service in table if service.uuid.lower() == transport.service_uuid]
    if len(services) != 1:
        raise BedNotConnectedError(error_key)
    chars = [
        char for char in services[0].characteristics if char.uuid.lower() == transport.write_uuid
    ]
    if (
        len(chars) != 1
        or not {"write", "write-without-response"}.intersection(chars[0].properties)
        or table.get_characteristic(chars[0].handle) is not chars[0]
    ):
        raise BedNotConnectedError(error_key)
    return chars[0]


@dataclass(frozen=True, slots=True)
class NusLink:
    client: BleakClient
    write: BleakGATTCharacteristic
    is_current: Callable[[], bool]


class WriteEnded(Exception):
    """A command reached the writer after its admission ended."""


class Okin5ASessionController(Okin7ByteController):
    """Bind session open, controls and bounded close to the qualified link."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: Okin5AProfile, session_close: bytes,
    ) -> None:
        super().__init__(coordinator, profile=profile)
        self.session_close = session_close
        self._link: NusLink | None = None
        self._unconfirmed_response_link: NusLink | None = None
        self._active = False

    def _qualify_link(self, session: ControllerSession, client: BleakClient) -> NusLink:
        raise NotImplementedError

    def _live(self, expected: NusLink | None = None, *, release: bool = False) -> NusLink:
        link = self._link
        if (
            link is None
            # An unanswered write bars new keys, never a release or Stop.
            or (link is self._unconfirmed_response_link and not release)
            or (expected is not None and link is not expected)
            or self._coordinator.controller is not self
            or not link.is_current()
        ):
            raise BedNotConnectedError()
        return link

    def _require_command_route(self, link: NusLink) -> None:
        """Check route-specific admission for an active command."""

    async def async_validate_linked_readiness(self) -> None:
        link = self._live()
        if not self._active:
            raise BedNotConnectedError()
        self._require_command_route(link)

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError()
        self._link = self._qualify_link(session, client)
        await self.async_resume_session()

    async def async_resume_session(self) -> None:
        link = self._live()
        if self._active:
            return
        await self._activate(link)

    async def _activate(
        self, link: NusLink, *, require_route: Callable[[], None] | None = None,
    ) -> None:
        await self._write_frame(
            link, self.profile.wake[0], asyncio.Event(), session_frame=True, on_submit=require_route,
        )
        self._live(link)
        if require_route is not None:
            require_route()
        self._active = True

    async def async_prepare_disconnect(self, client: BleakClient) -> None:
        if self._active and (link := self._link) is not None and link.client is client:
            self._active = False
            await self._write_frame(link, self.session_close, asyncio.Event(), session_frame=True)

    def on_disconnect(self) -> None:
        self._link = None
        self._unconfirmed_response_link = None
        self._active = False

    async def _write_frame(
        self,
        link: NusLink,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        session_frame: bool = False,
        cleanup_frame: bool = False,
        release: bool = False,
    ) -> None:
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_is_cancelling = capture_caller_cancellation()
        # The settled write can run in a child task while the lifecycle caller owns the address.
        session_caller = asyncio.current_task() if session_frame else None

        def admit() -> None:
            if session_frame and caller_is_cancelling():
                raise asyncio.CancelledError
            self._live(link, release=release)
            if not session_frame and not self._active:
                raise BedNotConnectedError()
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_is_cancelling()
                or (deadline is not None and now >= deadline)
                or (
                    context is not None
                    and (
                        (context.hold_deadline is not None and now >= context.hold_deadline)
                        or (
                            context.caller_is_cancelling is not None
                            and context.caller_is_cancelling()
                        )
                    )
                )
            ):
                note_frame_skipped()
                raise WriteEnded
            if not session_frame:
                self._require_command_route(link)

        def submitted() -> None:
            if on_submit is not None:
                on_submit()
            self._frame_submitted(frame)

        def submit() -> None:
            admit()
            if getattr(link.client, "_backend", None) is not write_backend:
                raise BedNotConnectedError()
            if on_submit is not None:
                on_submit()

        response = "write" in link.write.properties
        write_backend = getattr(link.client, "_backend", None)
        backend = native_bluez_backend(link.client)
        proxy = esphome_backend(link.client) if response else None

        async def guarded_write(outbound: bytes) -> None:
            assert backend is not None
            try:
                await write_bluez_with_admission(
                    link.client,
                    backend,
                    link.write,
                    outbound,
                    response=response,
                    admit=admit,
                    on_submit=submitted,
                )
            except BedNotConnectedError:
                if session_frame and caller_is_cancelling():
                    raise asyncio.CancelledError from None
                raise

        async def guarded_proxy_response(outbound: bytes) -> None:
            from aioesphomeapi.core import BluetoothGATTAPIError

            assert proxy is not None
            api, address, source = proxy._client, proxy._address_as_int, proxy._source
            handle = link.write.handle
            disconnect_lock = async_get_connect_lock(self._coordinator.hass, self._coordinator.address)
            if release and link is self._unconfirmed_response_link:
                await write_proxy_response(
                    link.client, proxy, disconnect_lock, link.write, outbound,
                    asyncio.get_running_loop().time() + _WRITE_TIMEOUT,
                    admit=admit, on_submit=submitted, owner=None, release=True,
                )
                return

            def same_proxy() -> bool:
                return (
                    proxy._client is api
                    and proxy._address_as_int == address
                    and proxy._source == source
                )

            def write_is_current() -> bool:
                return (
                    self._link is link
                    and self._coordinator.controller is self
                    and link.is_current()
                    and esphome_backend(link.client) is proxy
                    and client_source(link.client) == write_source
                    and same_proxy()
                )

            async def confirm_disconnect() -> None:
                # Use the original backend even after its local client went down.
                # Its disconnect waits for this peer's connected=False API reply.
                wrapper_backend = getattr(link.client, "_backend", None)
                wrapper_source = client_source(link.client)
                if (
                    (wrapper_backend is not None and wrapper_backend is not proxy)
                    or wrapper_source not in (None, source)
                    or not same_proxy()
                ):
                    raise BedNotConnectedError()

                def same_route() -> bool:
                    return (
                        getattr(link.client, "_backend", None) is wrapper_backend
                        and client_source(link.client) == wrapper_source
                        and same_proxy()
                    )

                try:
                    async with asyncio.timeout(_PROXY_DISCONNECT_TIMEOUT):
                        await proxy.disconnect()
                    if not same_route() or proxy.is_connected:
                        raise BedNotConnectedError()
                finally:
                    if same_route() and (
                        untrack := getattr(link.client, "_untrack_if_down", None)
                    ) is not None:
                        untrack()

            admit()
            write_source = client_source(link.client)
            if (
                not source or write_source not in (None, source)
                or esphome_backend(link.client) is not proxy
                or not disconnect_lock.reserve_proxy_write(
                    confirm_disconnect, caller=session_caller,
                    link=proxy_link(link.client, proxy, link.write),
                )
            ):
                raise BedNotConnectedError()
            replied = True
            try:
                submitted()
                replied = False
                try:
                    await link.client.write_gatt_char(link.write, outbound, response=True)
                except BleakError as err:
                    cause = err.__cause__
                    replied = (
                        isinstance(cause, BluetoothGATTAPIError)
                        and cause.error.error > 0
                        and cause.error.address == address
                        and cause.error.handle == handle
                        and write_is_current()
                    )
                    raise
                if not write_is_current():
                    raise BedNotConnectedError()
                replied = True
                note_write_not_counted()  # The shared writer records delivery.
            finally:
                # ESPHome matches responses by address and handle. After the
                # waiter ends, a late response could acknowledge the next write.
                if not replied and self._link is link:
                    self._unconfirmed_response_link = link
                disconnect_lock.finish_proxy_write(confirm_disconnect, settled=replied)

        write_operation = None
        if backend is not None:
            write_operation = guarded_write
        elif proxy is not None:
            write_operation = guarded_proxy_response

        async def send() -> None:
            await self._write_gatt_with_retry(
                link.write.uuid,
                frame,
                cancel_event=cancel,
                expected_client=link.client,
                characteristic=link.write,
                response=response,
                on_submit=submit if write_operation is None else None,
                write_operation=write_operation,
                settle_write=True,
                write_timeout=_WRITE_TIMEOUT,
                track_command_write=not (session_frame or cleanup_frame),
                on_write=on_write,
            )

        if (
            context is not None and context.paired_frame is not None
            and not session_frame and not cleanup_frame
        ):
            try:
                await context.paired_frame(send, deadline=deadline)
            except PairedFramesEnded:
                raise WriteEnded from None
        else:
            await send()
