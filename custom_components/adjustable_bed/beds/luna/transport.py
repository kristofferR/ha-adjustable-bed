"""Luna's receiver-scoped GATT transaction and periodic query plumbing."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from bleak.exc import BleakError, BleakGATTProtocolError, BleakGATTProtocolErrorCode

from ...command_scheduler import note_frame_skipped
from ...errors import BedNotConnectedError
from ...profiles.luna import PROFILES, Profile, Route
from ..base import BedController, ProfileExecution

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)


def _writes(char: BleakGATTCharacteristic) -> bool:
    return bool({"write", "write-without-response"}.intersection(char.properties))


def _notifies(char: BleakGATTCharacteristic) -> bool:
    return bool({"notify", "indicate"}.intersection(char.properties))


@dataclass(slots=True)
class Link:
    client: BleakClient
    tx: BleakGATTCharacteristic
    rx: BleakGATTCharacteristic | None
    current: Callable[[], bool]
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    subscription: object | None = None
    chunk_size: int = 180

    @property
    def response(self) -> bool:
        return "write" in self.tx.properties


def resolve_link(
    client: BleakClient, route: Route, current: Callable[[], bool],
) -> Link:
    profile = PROFILES[route]
    service = client.services.get_service(profile.service)
    if service is None:
        raise BedNotConnectedError("luna_receiver")
    chars = service.characteristics

    def exact(uuid: str | None) -> BleakGATTCharacteristic | None:
        return next((char for char in chars if char.uuid == uuid), None)

    first_write = next((char for char in chars if _writes(char)), None)
    if route is Route.OKIN:
        tx = next((char for char in chars if char.uuid == profile.write or _writes(char)), None)
        rx = next((char for char in chars if char.uuid == profile.notify or "notify" in char.properties), tx)
    elif route in (Route.SINO_FRAME, Route.SINO_MATTRESS):
        preferred = exact(profile.write)
        if route is Route.SINO_FRAME:
            tx = preferred if preferred is not None and _writes(preferred) else next((
                char for mode in ("write", "write-without-response")
                for char in chars if mode in char.properties
            ), None)
        else:
            tx = preferred or first_write
        rx = preferred if preferred is not None and _notifies(preferred) else next(
            (char for char in chars if _notifies(char)), tx,
        )
    else:
        tx = exact(profile.write) or first_write
        if route is Route.XIAOMENG:
            rx = next((char for char in chars if _notifies(char)), None)
        else:
            rx = exact(profile.notify) or tx
    if tx is None or not _writes(tx):
        raise BedNotConnectedError("luna_receiver")
    return Link(client, tx, rx, current)


class LunaController(ProfileExecution[Profile], BedController):
    """Run one app route on the peer explicitly selected for this config entry."""

    def __init__(self, coordinator: AdjustableBedCoordinator, route: Route) -> None:
        super().__init__(coordinator)
        self.route = route
        self.profile = PROFILES[route]
        self._link: Link | None = None
        self._heartbeat: asyncio.Task[None] | None = None
        self._motion = False
        self._details: dict[str, object] = {}

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return self.route is not Route.AIDI

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.tx.uuid if self._link is not None else self.profile.write or ""

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return dict(self._details)

    def _owns(self, link: Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected and link.current()

    def _check(self, link: Link) -> None:
        if not self._owns(link):
            raise BedNotConnectedError()

    def _live(self) -> Link:
        link = self._link
        if link is None:
            raise BedNotConnectedError()
        self._check(link)
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if (
            client is None or not client.is_connected or not session.is_current()
            or client.address.casefold() != session.address.casefold()
        ):
            raise BedNotConnectedError("luna_receiver")
        self._link = link = resolve_link(client, self.route, session.is_current)
        await session.async_start_notify()
        await self._startup(link)
        self._check(link)

    async def async_after_connect(self, session: ControllerSession) -> None:
        if self._heartbeat_frame() is not None and self._heartbeat is None:
            self._heartbeat = self._coordinator.entry.async_create_background_task(
                session.hass, self._poll(self._live()), "Luna Bluetooth heartbeat",
            )

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def _startup(self, link: Link) -> None:
        """Send the selected route's initial records."""

    def _heartbeat_frame(self) -> bytes | None:
        return None

    def _heartbeat_allowed(self) -> bool:
        return not self._motion

    async def _poll(self, link: Link) -> None:
        while self._owns(link):
            await asyncio.sleep(self.profile.heartbeat_s)
            if (frame := self._heartbeat_frame()) is None:
                return
            if not self._owns(link) or not self._heartbeat_allowed() or link.lock.locked():
                continue
            try:
                await self._send(link, frame, asyncio.Event(), track=False, idle_only=True)
            except (BleakError, TimeoutError, BedNotConnectedError):
                _LOGGER.debug("Luna heartbeat could not be sent")

    def _receive(self, link: Link, payload: bytes) -> None:
        """Consume this route's framed feedback."""

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if callback is not None:
            self._notify_callback = callback
        link = self._live()
        char = link.rx
        if char is None or link.subscription is not None:
            return
        token = link.subscription = object()

        def receive(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if self._owns(link) and link.subscription is token and sender.handle == char.handle:
                self._receive(link, bytes(payload))

        try:
            async with self._ble_lock, asyncio.timeout(2):
                self._check(link)
                await link.client.start_notify(char, receive)
        except (BleakError, TimeoutError):
            link.subscription = None
            _LOGGER.debug("Luna receiver rejected the optional notification subscription")

    async def stop_notify(self) -> None:
        self._notify_callback = None
        link = self._link
        if link is None or link.rx is None or link.subscription is None:
            return
        link.subscription = None
        if self._owns(link):
            async with self._ble_lock, asyncio.timeout(2):
                await link.client.stop_notify(link.rx)

    def on_disconnect(self) -> None:
        self._link = None
        self._notify_callback = None
        if self._heartbeat is not None:
            self._heartbeat.cancel()
            self._heartbeat = None
        self._details.clear()

    async def stop_keepalive(self) -> None:
        task, self._heartbeat = self._heartbeat, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    @staticmethod
    async def _wait(cancel: asyncio.Event, seconds: float) -> None:
        if seconds > 0 and not cancel.is_set():
            with suppress(TimeoutError):
                async with asyncio.timeout(seconds):
                    await cancel.wait()

    async def _send(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
        delay_ms: int = 0,
        idle_only: bool = False,
        on_submit: Callable[[], None] | None = None,
        on_written: Callable[[], None] | None = None,
        on_frame_submitted: Callable[[], None] | None = None,
    ) -> None:
        """Call on_submit for the first chunk and on_written after the whole frame, even on Stop."""
        self._check(link)
        async with link.lock:
            await self._wait(cancel, (self.profile.queue_ms + delay_ms) / 1000)
            if (idle_only and not self._heartbeat_allowed()) or cancel.is_set():
                if track:
                    note_frame_skipped()
                return
            limit = link.tx.max_write_without_response_size if not link.response else 512
            if not self.profile.chunked and len(frame) > limit:
                raise BedNotConnectedError("luna_payload_too_long")
            size = min(limit, link.chunk_size) if self.profile.chunked else len(frame)
            if size <= 0:
                raise BedNotConnectedError("luna_payload_too_long")
            completed = False

            def chunk_submitted() -> None:
                if not offset and on_submit is not None:
                    on_submit()
                if on_frame_submitted is not None and end == len(frame):
                    on_frame_submitted()

            def chunk_written() -> None:
                nonlocal completed
                completed = True
                if on_written is not None and end == len(frame):
                    on_written()

            offset = 0
            while offset < len(frame):
                end = min(offset + size, len(frame))
                completed = False
                try:
                    if offset:
                        await self._wait(cancel, 0.03)
                    if cancel.is_set():
                        if track:
                            note_frame_skipped()
                        return
                    await self._write_gatt_with_retry(
                        link.tx.uuid, frame[offset:end], response=link.response,
                        expected_client=link.client, characteristic=link.tx, cancel_event=cancel,
                        before_write=lambda: self._check(link), on_submit=chunk_submitted, on_write=chunk_written,
                        track_command_write=track, settle_write=True, write_timeout=2,
                        skip_if_busy=idle_only,
                    )
                except BleakGATTProtocolError as err:
                    # A definite invalid-length response to the first chunk
                    # permits retry. A later or uncertain error could have sent
                    # a prefix that is still buffered at the receiver.
                    if not self.profile.chunked or offset or size <= 20 or err.code != BleakGATTProtocolErrorCode.INVALID_ATTRIBUTE_VALUE_LENGTH:
                        raise
                    link.chunk_size = size = 20
                    continue
                except asyncio.CancelledError:
                    if track and (not completed or end < len(frame)):
                        note_frame_skipped()
                    raise
                offset = end

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        for index in range(repeat_count):
            await self._send(link, command, cancel, delay_ms=repeat_delay_ms if index else 0)
            if cancel.is_set():
                break

    async def _no_motor(self) -> None:
        raise self.not_supported("Motor movement")

    move_head_up = move_head_down = move_head_stop = _no_motor
    move_back_up = move_back_down = move_back_stop = _no_motor
    move_feet_up = move_feet_down = move_feet_stop = _no_motor
    move_legs_up = move_legs_down = move_legs_stop = _no_motor
    stop_all = _no_motor

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory position")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Save memory")
