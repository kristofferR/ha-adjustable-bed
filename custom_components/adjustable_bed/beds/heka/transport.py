"""One subscribed FFE1 receiver of a Glamour app. Transactions never follow a reconnect.

HEKA, Smart Bed, MLS Sleep, 瑞梦思Sleep and FitBed share this link.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util.json import JsonObjectType

from ...codec import heka
from ...command_scheduler import copy_context_without_command, note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles import heka as app
from ..base import BedController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..entity_specs import MotorControlSpec, PositionNumberSpec
    from ..lifecycle import ControllerSession


@dataclass(slots=True)
class Link:
    client: BleakClient
    char: BleakGATTCharacteristic
    current: Callable[[], bool]
    ready: bool = False
    occupied: bool = False
    replies: asyncio.Queue[bytes] = field(default_factory=lambda: asyncio.Queue(128))
    # Answers to pushes, written in order outside any command.
    answers: asyncio.Queue[Callable[[], bytes]] = field(default_factory=asyncio.Queue)
    answering: asyncio.Task[None] | None = None

    def clear(self) -> None:
        while not self.replies.empty():
            self.replies.get_nowait()


class Receiver(BedController):
    # The error for a missing channel or a receiver that is not the selected one.
    receiver_error: ClassVar[str] = "heka_receiver"
    # Which write to use when the channel offers both kinds.
    acknowledged: ClassVar[bool] = True

    @staticmethod
    def private(data: bytes) -> bool:
        """Whether traces and logs must hide this frame."""
        return heka.private(data)

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.IO

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def _unavailable(self) -> None:
        raise self.not_supported("Movement")

    move_head_up = move_head_down = move_head_stop = _unavailable
    move_back_up = move_back_down = move_back_stop = _unavailable
    move_legs_up = move_legs_down = move_legs_stop = _unavailable
    move_feet_up = move_feet_down = move_feet_stop = _unavailable
    preset_flat = stop_all = _unavailable

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory position")

    program_memory = preset_memory

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        return None if self.private(command) else super()._format_command_trace_payload(command)

    @property
    def address(self) -> str:
        return self._coordinator.address

    def owns(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and link.current()
            and link.ready
            and app.home_address(link.client.address) == app.home_address(self._coordinator.address)
        )

    def live(self) -> Link:
        if self._link is None or not self.owns(self._link):
            raise BedNotConnectedError()
        return self._link

    def check(self, link: Link) -> None:
        if not self.owns(link):
            raise BedNotConnectedError()

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if (
            client is None
            or not session.is_current()
            or not client.is_connected
            or app.home_address(client.address) != app.home_address(session.address)
        ):
            raise BedNotConnectedError()
        service = client.services.get_service(app.SERVICE)
        chars = [c for c in service.characteristics if c.uuid == app.IO] if service else []
        if (
            len(chars) != 1
            or "notify" not in chars[0].properties
            or not {"write", "write-without-response"}.intersection(chars[0].properties)
        ):
            raise BedNotConnectedError(self.receiver_error)
        self._link = link = Link(client, chars[0], session.is_current)
        await session.async_start_notify()
        self.check(link)
        await self.startup(link)

    async def startup(self, link: Link) -> None:
        """Run the selected receiver's initialization sequence."""

    def receive(self, link: Link, data: bytes) -> None:
        """Dispatch a whole notification from the subscribed characteristic."""

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        if link is None:
            raise BedNotConnectedError()
        if callback is not None:
            self._notify_callback = callback
        if link.ready:
            return

        def receive(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if self.owns(link) and sender.handle == link.char.handle:
                data = bytes(payload)
                self.forward_raw_notification(app.IO, data, log_payload=not self.private(data))
                self.receive(link, data)

        async with self._ble_lock, asyncio.timeout(3):
            await link.client.start_notify(link.char, receive)
            link.ready = True
            self.check(link)

    async def stop_notify(self) -> None:
        self._notify_callback = None
        if (link := self._link) and self.owns(link):
            link.ready = False
            async with self._ble_lock, asyncio.timeout(3):
                await link.client.stop_notify(link.char)

    def on_disconnect(self) -> None:
        if link := self._link:
            link.ready = False
            if link.answering is not None:
                link.answering.cancel()
            link.clear()
            link.replies.put_nowait(b"")
        self._link = None
        self._notify_callback = None

    @contextmanager
    def finish_on_stop(self) -> Generator[None]:
        """A STOP ending a finite command is normal, including after a submitted write."""
        try:
            yield
        except ServiceValidationError as err:
            if err.translation_key != "heka_cancelled":
                raise

    def check_cancel(self, link: Link) -> None:
        self.check(link)
        if self._coordinator.cancel_command.is_set():
            note_frame_skipped()
            raise invalid("heka_cancelled")

    async def pause(self, link: Link, seconds: float) -> None:
        self.check_cancel(link)
        if seconds > 0:
            try:
                async with asyncio.timeout(seconds):
                    await self._coordinator.cancel_command.wait()
            except TimeoutError:
                pass
        self.check_cancel(link)

    async def send(
        self,
        link: Link,
        data: bytes,
        *,
        cleanup: bool = False,
        track: bool = True,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        self.check(link)
        await self._write_gatt_with_retry(
            app.IO,
            data,
            response="write" in link.char.properties
            and (self.acknowledged or "write-without-response" not in link.char.properties),
            expected_client=link.client,
            characteristic=link.char,
            before_write=lambda: self.check(link),
            cancel_event=asyncio.Event() if cleanup else self._coordinator.cancel_command,
            settle_write=True,
            write_timeout=3,
            track_command_write=track,
            on_submit=on_submit,
            on_write=on_write,
        )
        if not cleanup:
            self.check_cancel(link)

    async def wait(
        self,
        link: Link,
        match: Callable[[bytes], bool],
        timeout: float,
        *,
        cleanup: bool = False,
    ) -> bytes:
        """Filter in the receiving session, under the original deadline."""

        async def receive_matching() -> bytes:
            while True:
                data = await link.replies.get()
                self.check(link)
                if match(data):
                    return data

        async with asyncio.timeout(timeout):
            if cleanup:
                return await receive_matching()
            self.check_cancel(link)
            reply = asyncio.create_task(receive_matching())
            cancel = asyncio.create_task(self._coordinator.cancel_command.wait())
            try:
                await asyncio.wait((reply, cancel), return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in (reply, cancel):
                    task.cancel()
                await asyncio.gather(reply, cancel, return_exceptions=True)
            self.check_cancel(link)
            return reply.result()

    async def submit(
        self, link: Link, data: bytes, on_submit: Callable[[], None] | None = None
    ) -> None:
        """Send one setting. A STOP or a newer command ends it without an error."""
        with self.finish_on_stop():
            await self.send(link, data, on_submit=on_submit)

    async def ask(
        self,
        link: Link,
        data: bytes,
        *,
        length: int = 1,
        timeout: float = 2,
        attempts: int = 1,
        track: bool = True,
    ) -> bytes:
        """Return the payload of the reply with the request's head."""
        for _ in range(attempts):
            link.clear()
            await self.send(link, data, track=track)
            try:
                reply = await self.wait(
                    link, lambda d: d[:3] == data[:3] and len(d) >= 3 + length, timeout
                )
            except TimeoutError:
                continue
            return reply[3:]
        raise invalid("heka_reply")

    def answer(self, link: Link, build: Callable[[], bytes]) -> None:
        """Queue the app's immediate answer to a push. ``build`` runs when it is sent."""
        link.answers.put_nowait(build)
        if link.answering is None or link.answering.done():

            def start() -> asyncio.Task[None]:
                return self._coordinator.entry.async_create_background_task(
                    self._coordinator.hass, self._send_answers(link), "mattress_answers"
                )

            link.answering = copy_context_without_command().run(start)

    async def _send_answers(self, link: Link) -> None:
        with suppress(BedNotConnectedError):
            while not link.answers.empty():
                with suppress(BleakError, TimeoutError):
                    await self.send(link, link.answers.get_nowait()(), cleanup=True, track=False)

    async def self_check(self, *, load: bool, proceed: bool) -> JsonObjectType:
        """Run the app's self-check and return its findings."""
        raise self.not_supported("a self-check")

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("Repeat")
        if cancel_event is not None and cancel_event.is_set():
            note_frame_skipped()
            return
        await self.send(self.live(), command)
