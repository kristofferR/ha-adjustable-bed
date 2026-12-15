"""One selected MAC, scanner and network address. No GATT or adapter configuration."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from ...bluetooth_transport import TransportClass, classify_scanner
from ...codec import homelink as codec
from ...errors import BedNotConnectedError
from ...import_executor import async_import_modules
from ...profiles import homelink as app
from ...runtime_data import DomainKey, domain_registry
from ..cancellation import cancellable

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

_LOGGER = logging.getLogger(__name__)

type Response = codec.Pending | codec.Heartbeat | codec.State


class Advertiser(Protocol):
    async def send(
        self,
        value: bytes,
        seconds: float,
        cancel: asyncio.Event | None,
        *,
        on_register: Callable[[], None] | None = None,
    ) -> None: ...
    async def withdraw(self) -> None: ...
    def close(self) -> None: ...


def adapters(hass: HomeAssistant) -> dict[str, str]:
    try:
        scanners = tuple(bluetooth.async_current_scanners(hass))
    except RuntimeError:
        # Bluetooth may not have initialized when setup opens.
        return {}
    return {
        scanner.source: scanner.adapter
        for scanner in scanners
        if classify_scanner(scanner) == TransportClass.LOCAL
        # AUTO windows may be scheduled on a different, stronger scanner.
        and scanner.requested_mode is bluetooth.BluetoothScanningMode.ACTIVE
        and scanner.current_mode is bluetooth.BluetoothScanningMode.ACTIVE
        and re.fullmatch("hci[0-9]+", scanner.adapter or "")
        and sum(item.source == scanner.source for item in scanners) == 1
    }


class Slot:
    """Serialize replacement on a local adapter, including single-instance adapters."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.queries = asyncio.Lock()
        self.active: Advertiser | None = None
        self.poll: asyncio.Task[bool] | None = None
        self.moving: Advertiser | None = None
        self.control_until = 0.0
        self.stopping = False


_SLOTS = DomainKey[dict[str, Slot]]("_homelink_slots")


class Session:
    """Own the reply listener for the lifetime of setup or a loaded entry."""

    def __init__(self, target: app.Target, advertiser: Advertiser | None = None) -> None:
        self.target = target
        self.sender = codec.Sender()
        self._receiver = codec.Receiver()
        self._advertiser = advertiser
        self._unsubscribe: Callable[[], None] | None = None
        self._slot = Slot()
        self._waiting: asyncio.Future[Response] | None = None
        self._expected: type[object] | None = None
        self._lock = asyncio.Lock()

    @property
    def ready(self) -> bool:
        return self._advertiser is not None

    async def open(self, hass: HomeAssistant) -> None:
        adapter = adapters(hass).get(self.target.source)
        if not adapter:
            raise BedNotConnectedError("homelink_unavailable")
        await async_import_modules(hass, "beds.homelink.bluez")
        from .bluez import Advertiser as BlueZAdvertiser

        self._slot = domain_registry(hass, _SLOTS, dict).setdefault(self.target.source, Slot())
        self._advertiser = BlueZAdvertiser(adapter, self.target.source)
        self.listen(hass)

    def listen(self, hass: HomeAssistant) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        # The change callback sees only HA's strongest source. The per-packet
        # callback runs before arbitration, including on a weaker local adapter.
        self._unsubscribe = bluetooth.async_register_advertisement_callback(
            hass, self._receive, self.target.mac
        )

    @callback
    def _receive(self, info: BluetoothServiceInfoBleak) -> None:
        if (
            info.address.upper() != self.target.mac
            or info.source != self.target.source
            or (info.name or "").upper().startswith("XL08")
        ):
            return
        if value := info.manufacturer_data.get(codec.COMPANY):
            self.receive(value)

    def receive(self, value: bytes) -> None:
        response = self._receiver.parse(value, self.target.key)
        waiter = self._waiting
        if (
            response is None
            or waiter is None
            or waiter.done()
            or type(response) is not self._expected
        ):
            return
        if isinstance(response, codec.Pending):
            if response.model != app.MODEL:
                return
        elif response.address != self.target.address:
            return
        waiter.set_result(response)

    def close(self) -> None:
        if self._waiting is not None:
            self._waiting.cancel()
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None
        self.end_hold()
        if self._advertiser is not None:
            # Let BlueZ expire a final Stop or angle command even after entry unload.
            if (
                self._slot.active is not self._advertiser
                or self._slot.control_until <= asyncio.get_running_loop().time()
            ):
                self._advertiser.close()
            self._advertiser = None

    def _busy(self, *, control: bool = False) -> bool:
        slot = self._slot
        return (slot.moving is not None and slot.moving is not self._advertiser) or (
            (slot.active is not self._advertiser or (control and not slot.stopping))
            and slot.control_until > asyncio.get_running_loop().time()
        )

    @property
    def defer_poll(self) -> bool:
        return (
            self._slot.moving is not None
            or self._slot.control_until > asyncio.get_running_loop().time()
        )

    def begin_hold(self) -> None:
        if self._busy(control=True) or not self.ready:
            raise BedNotConnectedError("homelink_unavailable")
        self._slot.moving = self._advertiser

    def end_hold(self) -> None:
        if self._slot.moving is self._advertiser:
            self._slot.moving = None

    def _accept_state(self) -> None:
        self._expected = codec.State

    async def _send_query(self, frame: bytes) -> bool:
        # The queries lock admits one poll. STOP can preempt it while queued
        # for the adapter or in BlueZ, without cancelling its setup flow.
        slot = self._slot
        slot.poll = asyncio.create_task(self._send(frame, app.QUERY_WINDOW_S, query=True))
        try:
            return await slot.poll
        except asyncio.CancelledError:
            if (task := asyncio.current_task()) is not None and task.cancelling():
                raise
            return False
        finally:
            slot.poll = None

    async def _send(
        self,
        frame: bytes,
        seconds: float,
        cancel: asyncio.Event | None = None,
        *,
        command: bytes | None = None,
        query: bool = False,
    ) -> bool:
        slot = self._slot
        stop = command == app.STOP
        if stop and slot.poll is not None:
            slot.poll.cancel()
        async with slot.lock:
            # A control may have finished registering while this poll was queued.
            if query and self.defer_poll:
                return False
            if stop and slot.stopping and slot.active is not self._advertiser:
                # A competing Stop gets the same minimum interval as the
                # app's two release requests, without waiting the full 3 s.
                earliest = slot.control_until - app.CONTROL_WINDOW_S + app.RELEASE_S
                if (delay := earliest - asyncio.get_running_loop().time()) > 0:
                    await asyncio.sleep(delay)
            advertiser = self._advertiser
            if advertiser is None or (not stop and self._busy(control=command is not None)):
                raise BedNotConnectedError("homelink_unavailable")

            try:
                if slot.active is not None and slot.active is not advertiser:
                    await cancellable(slot.active.withdraw(), cancel)
                if self._advertiser is not advertiser or (cancel is not None and cancel.is_set()):
                    raise asyncio.CancelledError
                slot.active = advertiser
                slot.control_until = 0
                slot.stopping = False
                if query:
                    await advertiser.send(frame, seconds, cancel, on_register=self._accept_state)
                else:
                    await advertiser.send(frame, seconds, cancel)
            except Exception as err:
                _LOGGER.debug("HomeLink advertisement failed (%s)", type(err).__name__)
                raise BedNotConnectedError("homelink_unavailable") from None
            if command is not None and command not in app.DIRECTIONS.values():
                slot.stopping = stop
                slot.control_until = asyncio.get_running_loop().time() + seconds
            return True

    async def control(self, command: bytes, cancel: asyncio.Event) -> None:
        async with self._lock:
            if cancel.is_set():
                raise asyncio.CancelledError
            await self._send(
                self.sender.control(self.target.address, self.target.key, command),
                app.CONTROL_WINDOW_S,
                cancel,
                command=command,
            )

    async def _exchange[T: Response](
        self, expected: type[T], build: Callable[[], bytes], attempts: int, interval: float
    ) -> T | None:
        async with self._lock:
            loop = asyncio.get_running_loop()
            self._waiting = loop.create_future()
            try:
                for _ in range(attempts):
                    # Ignore late state through each retry's flush and BlueZ setup.
                    self._expected = None if expected is codec.State else expected
                    deadline = loop.time() + interval
                    if expected is codec.State:
                        # Only other polls wait for the advertising window.
                        # A movement can still preempt this exchange.
                        await asyncio.sleep(app.QUERY_FLUSH_S)
                        async with self._slot.queries:
                            if not self._waiting.done() and not await self._send_query(build()):
                                return None
                            if not self._waiting.done():
                                await asyncio.wait((self._waiting,), timeout=app.QUERY_WINDOW_S)
                    else:
                        window = (
                            app.DISCOVERY_WINDOW_S
                            if expected is codec.Pending
                            else app.CONTROL_WINDOW_S
                        )
                        await self._send(build(), window)
                    if not self._waiting.done():
                        await asyncio.wait((self._waiting,), timeout=max(0, deadline - loop.time()))
                    if self._waiting.done():
                        reply = self._waiting.result()
                        assert isinstance(reply, expected)
                        return reply
                return None
            finally:
                self._waiting = None
                self._expected = None

    async def discover(self) -> codec.Pending | None:
        return await self._exchange(
            codec.Pending, self.sender.discover, 20, app.DISCOVERY_INTERVAL_S
        )

    async def register(self, pending: codec.Pending) -> codec.Heartbeat | None:
        return await self._exchange(
            codec.Heartbeat,
            lambda: self.sender.register(self.target.address, self.target.key, pending),
            app.REGISTER_ATTEMPTS,
            app.REGISTER_INTERVAL_S,
        )

    async def query(self, *, setup: bool) -> codec.State | None:
        if self._busy():
            return None
        if (delay := self._slot.control_until - asyncio.get_running_loop().time()) > 0:
            await asyncio.sleep(delay)
        return await self._exchange(
            codec.State,
            lambda: self.sender.query(self.target.address, self.target.key, setup=setup),
            3 if setup else 2,
            app.SETUP_INTERVAL_S if setup else app.POLL_INTERVAL_S,
        )
