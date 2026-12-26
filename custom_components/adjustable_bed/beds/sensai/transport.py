"""One SensAI receiver. The notification buffer and delayed reads belong to its link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...codec.stareep_mi import STRETCH_STOP, MattressNotifications, SensaiNotifications
from ...command_scheduler import note_frame_skipped
from ...errors import BedNotConnectedError
from ...profiles import sensai as app
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, ProfileExecution
from ..bluez_write import native_bluez_backend
from . import protocol

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


def resolve_receiver(
    client: BleakClient, address: str, *, allow_indicate: bool = False
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Require unique, usable roles inside the selected peer's service."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("sensai_receiver")
    services = [service for service in client.services if service.uuid == app.SERVICE]
    if len(services) != 1:
        raise BedNotConnectedError("sensai_receiver")
    writers = [char for char in services[0].characteristics if char.uuid == app.WRITE]
    readers = [char for char in services[0].characteristics if char.uuid == app.NOTIFY]
    if (
        len(writers) != 1
        or len(readers) != 1
        or not ("notify" in readers[0].properties or (allow_indicate and "indicate" in readers[0].properties))
        or not {"write", "write-without-response"}.intersection(writers[0].properties)
    ):
        raise BedNotConnectedError("sensai_receiver")
    return writers[0], readers[0]


@dataclass(slots=True)
class Link:
    client: BleakClient
    current: Callable[[], bool]
    tx: BleakGATTCharacteristic
    rx: BleakGATTCharacteristic
    write_capacity: int = 0
    subscription: object | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    tasks: set[asyncio.Task[None]] = field(default_factory=set)


class Transport(ProfileExecution[app.Profile], BedController):
    def __init__(self, ctx: BuildContext, profile: app.Profile) -> None:
        super().__init__(ctx.coordinator)
        self.profile = profile
        self._link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[()]:
        return ()

    @property
    def position_number_specs(self) -> tuple[()]:
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return self.profile.motors

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        """The bed goes on to a level or a preset without its link."""
        return self.profile.motors and not CONTROLLER_GESTURE_RELEASE.get()

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object]:
        return {"length": len(command)}

    def _owns(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and link.current()
        )

    def _live(self) -> Link:
        link = self._link
        if link is None or not self._owns(link):
            raise BedNotConnectedError()
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None:
            raise BedNotConnectedError()
        link = self._link = Link(
            client, session.is_current, *resolve_receiver(client, session.address)
        )
        if (
            "write-without-response" in link.tx.properties
            and link.tx.max_write_without_response_size == 20
        ):
            # Native BlueZ can report the default size until it acquires the negotiated MTU.
            if (backend := native_bluez_backend(client)) is not None:
                try:
                    async with asyncio.timeout(5):
                        await backend._acquire_mtu()
                except (BleakError, OSError, TimeoutError) as err:
                    raise BedNotConnectedError("sensai_payload") from err
                link.write_capacity = backend.mtu_size - 3
                self._live()
        await session.async_start_notify()
        if self._live().subscription is None:
            raise BedNotConnectedError("sensai_receiver")
        await asyncio.sleep(app.SETTLE_SECONDS)
        await self._send(protocol.SETTINGS, track=False)
        self._send_later(lambda: protocol.VERSIONS, app.VERSION_DELAY)

    def _send_later(self, frame: Callable[[], bytes], delay: float = 0) -> None:
        link = self._live()

        async def query() -> None:
            await asyncio.sleep(delay)
            if self._owns(link):
                with suppress(BleakError, TimeoutError, ConnectionError):
                    await self._send(frame(), track=False)

        task = self._coordinator.entry.async_create_background_task(
            self._coordinator.hass,
            query(),
            "SensAI scheduled write",
        )
        link.tasks.add(task)
        task.add_done_callback(link.tasks.discard)

    def _record(self, op: int, data: bytes) -> None:
        raise NotImplementedError

    notification_stream: type[SensaiNotifications] | type[MattressNotifications] = SensaiNotifications

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if link.subscription is not None:
            return
        token = link.subscription = object()
        stream = self.notification_stream()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                not self._owns(link)
                or link.subscription is not token
                or sender.handle != link.rx.handle
            ):
                return
            self.forward_raw_notification(app.NOTIFY, bytes(data), log_payload=False)
            for op, payload in stream.feed(bytes(data)):
                self._record(op, payload)

        try:
            async with self._ble_lock, asyncio.timeout(5):
                await link.client.start_notify(link.rx, receive)
        except BaseException:
            link.subscription = None
            raise

    async def stop_notify(self) -> None:
        link = self._link
        if link is not None and link.subscription is not None:
            link.subscription = None
            if self._owns(link):
                async with self._ble_lock, asyncio.timeout(5):
                    await link.client.stop_notify(link.rx)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            for task in link.tasks:
                task.cancel()

    async def _send(
        self,
        frame: bytes,
        *,
        track: bool = True,
        cancel: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        link = self._live()
        response = "write-without-response" not in link.tx.properties
        if not response and len(frame) > (
            link.write_capacity or link.tx.max_write_without_response_size
        ):
            raise BedNotConnectedError("sensai_payload")
        async with link.lock:

            def check() -> None:
                if not self._owns(link) or link.subscription is None:
                    raise BedNotConnectedError()

            written = False

            def sent() -> None:
                nonlocal written
                written = True
                if on_write is not None and self._owns(link):
                    on_write()

            try:
                await self._write_gatt_with_retry(
                    app.WRITE,
                    frame,
                    response=response,
                    characteristic=link.tx,
                    expected_client=link.client,
                    before_write=check,
                    on_submit=on_submit,
                    on_write=sent,
                    track_command_write=track,
                    cancel_event=cancel if track else asyncio.Event(),
                    settle_write=True,
                    write_timeout=5,
                )
            finally:
                # The legacy app immediately attempts a read of C, ignoring its result.
                if written and self._owns(link):
                    with suppress(BleakError, TimeoutError, ConnectionError):
                        async with self._ble_lock, asyncio.timeout(2):
                            if self._owns(link):
                                await link.client.read_gatt_char(link.tx)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(command, cancel=cancel_event)

    async def _unsupported(self) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    preset_flat = _unsupported

    async def stop_all(self) -> None:
        """End a movement the bed makes by itself, to a level or a preset.

        These two apps have no button for it. Stareep, for the same receiver, ends its
        ``18`` movements with this frame ("End running").
        """
        if not self.profile.motors:
            note_frame_skipped()
            return
        await self._send(STRETCH_STOP, cancel=asyncio.Event())

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError
