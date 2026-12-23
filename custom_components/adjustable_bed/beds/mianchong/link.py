"""One Mianchong Sleep connection: startup, heartbeat, writes and their replies."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from abc import abstractmethod
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...codec import mianchong as codec
from ...command_scheduler import note_frame_skipped
from ...controller_state import AnyStateKey, StateUpdate
from ...errors import BedNotConnectedError, failed
from ...profiles import mianchong as app
from ..base import BedController
from . import state

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

# A command, and for the bed base's command 20 the operation it answers.
type ReplyKey = tuple[int, int | None]


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    waiting: dict[ReplyKey, asyncio.Future[codec.Message]] = field(default_factory=dict)
    lost: asyncio.Event = field(default_factory=asyncio.Event)
    firmware: str | None = None
    # Startup writes that may still be repeated, as the app does without a reply.
    clock_tries: int = app.ATTEMPTS
    pair_tries: int = app.ATTEMPTS
    accepted: bool | None = None
    # A stop could not be written, although the link may still say it is connected.
    stalled: bool = False


class MianchongController(BedController):
    """What both products share."""

    # Published as unknown when the link ends.
    live_keys: tuple[AnyStateKey, ...] = ()

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: Link | None = None
        self._heart: asyncio.Task[None] | None = None
        self._paired = False

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({codec.NOTIFY})

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        link = self._link
        return {
            "firmware": link.firmware if link else None,
            "pairing_accepted": link.accepted if link else None,
        }

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        """Leave the pairing code and the alarm times out of traces and logs."""
        message = codec.parse(command)
        if message and message.payload and message.command in (codec.PAIR, codec.ALARM_SAVE):
            return None
        return BedController._format_command_trace_payload(self, command)

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {"paired": self._paired}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self._paired = state.get("paired") is True

    # Connection

    def current(self, link: Link) -> bool:
        return (
            self._link is link
            and link.client is self.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def check(self, link: Link) -> None:
        if not self.current(link):
            raise BedNotConnectedError

    def live(self) -> Link:
        if self._link is None or not self.current(self._link):
            note_frame_skipped()
            raise BedNotConnectedError
        return self._link

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self.live()
        await self.start_link(link)
        await self._introduce(link)
        self._start_heartbeat(link)

    async def start_link(self, link: Link) -> None:
        """Run what must come before anything else on a new link."""

    async def _introduce(self, link: Link) -> None:
        """Set the clock, and pair once. Both are repeated until the product answers.

        The app never sends its firmware commands here, and neither does this.
        """
        if link.firmware is None and link.clock_tries:
            link.clock_tries -= 1
            await self.send(link, codec.clock(self._local_seconds()), track=False)
        if not self._paired and link.accepted is None and link.pair_tries:
            link.pair_tries -= 1
            await self.send(link, codec.pair(self._pairing_code), track=False)

    @property
    def _pairing_code(self) -> str:
        """Twelve characters that stay the same for this entry, as the app's do for a phone."""
        return hashlib.sha256(self._coordinator.entry.entry_id.encode()).hexdigest()[:12]

    @staticmethod
    def _local_seconds() -> int:
        """Local wall time. The app leaves out daylight saving time, so its alarms ring late."""
        now = dt_util.now()
        offset = now.utcoffset()
        assert offset is not None  # Home Assistant's time has a zone.
        return int(now.timestamp()) + int(offset.total_seconds())

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.send(self.live(), codec.clock(self._local_seconds()))

    async def async_resume_session(self) -> None:
        self._start_heartbeat(self.live())

    def _start_heartbeat(self, link: Link) -> None:
        if self._heart is not None:
            self._heart.cancel()
        self._heart = self._coordinator.entry.async_create_background_task(
            self._coordinator.hass, self._beat(link), "Mianchong Sleep heartbeat"
        )

    async def _beat(self, link: Link) -> None:
        while True:
            await asyncio.sleep(app.HEARTBEAT)
            if not self.current(link):
                return
            try:
                # It must never hold the link back from a stop.
                await self.send(
                    link, codec.frame(codec.HEARTBEAT), track=False, cancel=asyncio.Event(),
                    timeout=app.REPLY, skip_if_busy=True,
                )
            except (BleakError, ConnectionError, TimeoutError):
                _LOGGER.debug("Heartbeat failed", exc_info=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self.current(self._link):
                return
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            service = client.services.get_service(codec.SERVICE)
            write = service.get_characteristic(codec.WRITE) if service else None
            notify = service.get_characteristic(codec.NOTIFY) if service else None
            if write is None or notify is None:
                raise BedNotConnectedError("mianchong_receiver")
            link = self._link = Link(
                client, self._coordinator.connection_generation, write, notify
            )

            def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self.current(link):
                    self._receive(link, bytes(data))

            try:
                await client.start_notify(notify, receive)
                self.check(link)
            except BaseException:
                self.on_disconnect()
                raise

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            self.on_disconnect()
            if link is not None and link.client.is_connected and not link.stalled:
                await link.client.stop_notify(link.notify)

    async def stop_keepalive(self) -> None:
        task, self._heart = self._heart, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def on_disconnect(self) -> None:
        if self._heart is not None:
            self._heart.cancel()
            self._heart = None
        link, self._link = self._link, None
        if link is None:
            return
        link.lost.set()
        for reply in link.waiting.values():
            reply.cancel()
        link.waiting.clear()
        self.forward_controller_state_updates(*(StateUpdate(key, None) for key in self.live_keys))

    # Messages

    def _receive(self, link: Link, data: bytes) -> None:
        message = codec.parse(data)
        if message is None or codec.private(message):
            _LOGGER.debug("Received %d private or damaged bytes", len(data))
        else:
            self.forward_raw_notification(codec.NOTIFY, data)
        if message is None:
            return
        if message.command == codec.CLOCK:
            link.firmware = codec.version(message.payload) or ""
            self.forward_controller_state_updates(state.FIRMWARE(link.firmware or None))
        elif message.command == codec.PAIR and message.payload:
            link.accepted = self._paired = message.payload[0] == 0
            if not link.accepted:
                _LOGGER.warning("%s did not accept pairing", self._coordinator.name)
            self._coordinator.save_app_state(self)
        else:
            self.handle(message)
        reply = link.waiting.pop(self.reply_key(message), None)
        if reply is not None and not reply.done():
            reply.set_result(message)

    @abstractmethod
    def handle(self, message: codec.Message) -> None:
        """Publish what the product reports."""

    def reply_key(self, message: codec.Message) -> ReplyKey:
        return message.command, None

    async def send(
        self,
        link: Link,
        data: bytes,
        *,
        track: bool = True,
        cancel: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
        before_write: Callable[[], None] | None = None,
        timeout: float = app.WRITE_TIMEOUT,
        skip_if_busy: bool = False,
    ) -> None:
        self.check(link)
        await self._write_gatt_with_retry(
            codec.WRITE,
            data,
            cancel_event=cancel,
            characteristic=link.write,
            # Android's default write type for these properties.
            response="write-without-response" not in link.write.properties,
            expected_client=link.client,
            settle_write=True,
            write_timeout=timeout,
            skip_if_busy=skip_if_busy,
            track_command_write=track,
            on_submit=on_submit,
            before_write=before_write,
        )

    async def ask(
        self,
        link: Link,
        data: bytes,
        key: ReplyKey,
        *,
        attempts: int = 1,
        wait: float = app.REPLY,
        track: bool = False,
        cancel: asyncio.Event | None = None,
        before_write: Callable[[], None] | None = None,
    ) -> codec.Message | None:
        """Write until the reply arrives. ``None`` means silence or a cancelled command."""
        cancel = cancel or self._coordinator.cancel_command
        reply: asyncio.Future[codec.Message] = asyncio.get_running_loop().create_future()
        link.waiting[key] = reply
        try:
            for attempt in range(attempts):
                await self.send(
                    link, data, track=track and not attempt, cancel=cancel,
                    before_write=before_write,
                )
                if await self._either(reply, cancel, wait):
                    break
            if reply.done() and not reply.cancelled():
                return reply.result()
            self.check(link)
            return None
        finally:
            if link.waiting.get(key) is reply:
                del link.waiting[key]

    @staticmethod
    async def _either(reply: asyncio.Future[Any], cancel: asyncio.Event, wait: float) -> bool:
        """Wait for a reply or a cancelled command, and say whether either came."""
        cancelled = asyncio.ensure_future(cancel.wait())
        try:
            done, _ = await asyncio.wait(
                (reply, cancelled), timeout=wait, return_when=asyncio.FIRST_COMPLETED
            )
            return bool(done)
        finally:
            cancelled.cancel()

    async def pause(self, link: Link, seconds: float) -> bool:
        """Wait, and say whether the command may go on."""
        cancel = self._coordinator.cancel_command
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await cancel.wait()
        self.check(link)
        return not cancel.is_set()

    def silent(self) -> Exception:
        return failed("mianchong_silent", device_name=self._coordinator.name)

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        note_frame_skipped()
        raise self.not_supported("raw writes")
