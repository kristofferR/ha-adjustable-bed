"""Per-address serialization of BLE connection attempts.

Several code paths in this integration can try to connect to the same bed at
once: the coordinator's retry loop, the config flow's capability probe and
pairing step, the pairing repair flow, and the support-bundle diagnostic. BlueZ
allows only one outstanding ``Device1.Connect()`` per device, so an overlapping
attempt fails immediately with ``org.bluez.Error.InProgress`` — and bleak's
cleanup for the loser then calls ``Disconnect()``, which can abort the
connection the winner was still establishing. Two retry loops racing this way
can keep a bed permanently unreachable.

Issue #385 caught exactly that in the field: two diagnostic attempts failed in
0.259s each with ``[org.bluez.Error.InProgress]`` while the coordinator had a
connect in flight.

Holding this lock across a whole connect attempt makes a competing caller wait
instead of poisoning the in-flight attempt. Waiting is always preferable: a
delayed connection still works, an aborted one does not.

The lock is **reentrant per asyncio task**, which a plain ``asyncio.Lock`` is
not. These paths legitimately nest: the support-bundle capture holds the
address for its whole capture and then asks the coordinator to reconnect a
dropped link (``async_ensure_connected`` → ``_async_connect_locked``), which
acquires the same address. With a plain lock that awaits itself and the capture
hangs forever. Reentrancy is the right semantic here because the nested call is
part of the same logical operation on the same device, in the same task, so
letting it through cannot interleave it with a competing caller.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from types import TracebackType
from typing import TYPE_CHECKING, Final

from homeassistant.core import HomeAssistant

from .beds.cancellation import settled
from .const import DOMAIN

if TYPE_CHECKING:
    from bleak import BleakClient

_LOCKS_KEY: Final = f"{DOMAIN}_connect_locks"
_LOGGER = logging.getLogger(__name__)


class ReentrantAddressLock:
    """An asyncio lock that the owning task may re-acquire.

    Only the task that already holds the lock is let through; any other task
    waits as it would on a plain ``asyncio.Lock``.
    """

    def __init__(self) -> None:
        """Initialize an unowned lock."""
        self._lock = asyncio.Lock()
        self._owner: asyncio.Task[object] | None = None
        self._depth = 0
        self._retained_setup_client: BleakClient | None = None
        self._retained_setup_requires_native_teardown = False
        self._retained_setup_operation: asyncio.Task[None] | None = None
        self._confirm_proxy_disconnect: Callable[[], Coroutine[object, object, None]] | None = None
        self._proxy_link: object = None
        self._proxy_writer: Callable[[], Coroutine[object, object, None]] | None = None

    @property
    def proxy_disconnect_pending(self) -> bool:
        """Whether a proxy may still own a physical link with an unresolved reply."""
        return self._confirm_proxy_disconnect is not None

    @property
    def proxy_write_in_flight(self) -> bool:
        """Whether the owner is still waiting for its write reply."""
        return self._proxy_writer is not None

    def reserve_proxy_write(
        self,
        confirm: Callable[[], Coroutine[object, object, None]],
        *,
        caller: asyncio.Task[object] | None = None,
        link: object = None,
        release: bool = False,
    ) -> bool:
        """Reserve the address before submitting an ESPHome response write.

        ``link`` names the connection and handle written to. While an unresolved
        reply holds the address, only a ``release`` on that same link may still go
        out, and it leaves the address held.
        """
        pending = self.proxy_disconnect_pending
        if (
            self.proxy_write_in_flight
            or (pending and not (release and link is not None and link == self._proxy_link))
            or (self.locked() and (caller is None or self._owner is not caller))
            or self.retained_setup_client is not None
        ):
            return False
        if not pending:
            self._confirm_proxy_disconnect = confirm
            self._proxy_link = link
        self._proxy_writer = confirm
        return True

    def finish_proxy_write(
        self, confirm: Callable[[], Coroutine[object, object, None]], *, settled: bool,
    ) -> None:
        """Settle only this write's reservation, retaining ambiguous responses."""
        if self._proxy_writer is not confirm:
            return
        self._proxy_writer = None
        if settled and self._confirm_proxy_disconnect is confirm:
            self._confirm_proxy_disconnect = self._proxy_link = None

    async def async_confirm_proxy_disconnect(self) -> None:
        """Release the fence only when the captured disconnect completes."""
        await self._acquire(allow_retained=False, allow_proxy_disconnect=True)
        try:
            if not self.proxy_write_in_flight and (confirm := self._confirm_proxy_disconnect) is not None:
                await confirm()
                if self._confirm_proxy_disconnect is confirm:
                    self._confirm_proxy_disconnect = self._proxy_link = None
        finally:
            self.release()

    @property
    def retained_setup_operation(self) -> asyncio.Task[None] | None:
        """The owned native operation and teardown, independent of a flow wait."""
        return self._retained_setup_operation

    @property
    def retained_setup_client(self) -> BleakClient | None:
        """Return the failed setup owner until native closure is observed."""
        client = self._retained_setup_client
        if client is not None and not client.is_connected and self._retained_setup_operation is None:
            self._retained_setup_client = None
            self._retained_setup_requires_native_teardown = False
            return None
        return client

    @property
    def retained_setup_requires_native_teardown(self) -> bool:
        """Keep the captured owner's cleanup policy across app changes."""
        return self.retained_setup_client is not None and self._retained_setup_requires_native_teardown

    def retain_setup_client(self, client: BleakClient, *, native_teardown: bool = False) -> None:
        """Transfer a terminal failed setup link to this HA-owned address."""
        prior = self.retained_setup_client
        if prior is not None and prior is not client:
            raise ConnectionError("A failed setup connection still owns this address")
        if client.is_connected:
            self._retained_setup_requires_native_teardown = native_teardown or (
                prior is client and self._retained_setup_requires_native_teardown
            )
            self._retained_setup_client = client

    def retain_setup_operation(
        self, client: BleakClient, operation: asyncio.Task[object],
        cleanup: Callable[[], Coroutine[object, object, None]] | None = None,
    ) -> None:
        """Own an issued native operation after its caller stops waiting.

        A Python timeout does not cancel a BlueZ RPC. Keep this address fenced
        until that operation and any captured-client cleanup actually settle.
        """
        prior = self.retained_setup_client
        if self._retained_setup_operation is not None or (prior is not None and prior is not client):
            raise ConnectionError("A setup operation still owns this address")
        self._retained_setup_client = client

        async def finish() -> None:
            async def observe() -> None:
                try:
                    await operation
                except (Exception, asyncio.CancelledError):
                    _LOGGER.debug("Retained native setup operation failed", exc_info=True)

            try:
                await settled(observe())
            except asyncio.CancelledError:
                pass  # Its native result was observed before cleanup can start.
            if cleanup is not None:
                await self._acquire(allow_retained=True)
                try:
                    # Check the captured owner after acquiring the shared lock.
                    if self._retained_setup_client is client:
                        await settled(cleanup())
                finally:
                    self.release()

        def finished(task: asyncio.Task[None]) -> None:
            try:
                task.result()
            except (Exception, asyncio.CancelledError):
                _LOGGER.debug("Retained setup cleanup failed", exc_info=True)
            finally:
                if self._retained_setup_operation is task:
                    self._retained_setup_operation = None
                    _ = self.retained_setup_client

        task = asyncio.create_task(finish(), name="adjustable_bed_retained_setup")
        self._retained_setup_operation = task
        task.add_done_callback(finished)

    async def async_release_setup_client(
        self, *, expected_client: BleakClient | None = None,
        disconnect: Callable[[BleakClient], Coroutine[object, object, None]] | None = None,
    ) -> None:
        """Try the exact retained owner's disconnect, without opening a link."""
        await self._acquire(allow_retained=True)
        try:
            client = self.retained_setup_client
            if client is not None and (expected_client is None or client is expected_client):
                try:
                    if disconnect is None:
                        await client.disconnect()
                    else:
                        await disconnect(client)
                finally:
                    # A successful return alone does not prove native closure.
                    _ = self.retained_setup_client
        finally:
            self.release()

    def locked(self) -> bool:
        """Return True while any task holds the lock."""
        return self._lock.locked()

    async def acquire(self) -> None:
        """Acquire the lock, or re-enter it when this task already owns it."""
        await self._acquire(allow_retained=False)

    async def _acquire(self, *, allow_retained: bool, allow_proxy_disconnect: bool = False) -> None:
        task = asyncio.current_task()
        if self._retained_setup_operation is not None and self._retained_setup_operation is not task:
            raise ConnectionError("A native setup operation still owns this address")
        if self._owner is not None and self._owner is task:
            if self.proxy_disconnect_pending and not allow_proxy_disconnect:
                raise ConnectionError("The Bluetooth proxy has not confirmed disconnection")
            if not allow_retained and self.retained_setup_client is not None:
                raise ConnectionError("A failed setup connection still owns this address")
            self._depth += 1
            return
        await self._lock.acquire()
        if self.proxy_disconnect_pending and not allow_proxy_disconnect:
            self._lock.release()
            raise ConnectionError("The Bluetooth proxy has not confirmed disconnection")
        if self._retained_setup_operation is not None and self._retained_setup_operation is not task:
            self._lock.release()
            raise ConnectionError("A native setup operation still owns this address")
        if not allow_retained and self.retained_setup_client is not None:
            self._lock.release()
            raise ConnectionError("A failed setup connection still owns this address")
        self._owner = task
        self._depth = 1

    def release(self) -> None:
        """Release one level of ownership."""
        if self._depth == 0:
            raise RuntimeError("Lock is not acquired")
        self._depth -= 1
        if self._depth == 0:
            self._owner = None
            self._lock.release()

    async def __aenter__(self) -> ReentrantAddressLock:
        """Acquire the lock for an ``async with`` block."""
        await self.acquire()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Release the lock at the end of an ``async with`` block."""
        self.release()


def async_get_connect_lock(hass: HomeAssistant, address: str) -> ReentrantAddressLock:
    """Return the shared connect lock for ``address``.

    Locks are stored on ``hass.data`` rather than at module scope so they do not
    leak between Home Assistant instances (or between tests).
    """
    locks: dict[str, ReentrantAddressLock] = hass.data.setdefault(_LOCKS_KEY, {})
    return locks.setdefault(address.upper(), ReentrantAddressLock())
