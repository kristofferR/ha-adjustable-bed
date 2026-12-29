"""Admit ESPHome response writes until a correlated reply or confirmed teardown."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..bluetooth_transport import client_source, client_uses_esphome_proxy, esphome_backend
from ..command_scheduler import note_write_not_counted
from ..errors import BedNotConnectedError

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak_esphome.backend.client import ESPHomeClient

    from ..address_lock import ReentrantAddressLock

# After an unanswered write no answer confirms a release any more. Wait for one
# refresh of these remotes at most, so that the whole release still goes out.
_UNCONFIRMED_RELEASE_WAIT: Final = 0.09
PROXY_DISCONNECT_TIMEOUT: Final = 3.0


def esphome_peer(client: BleakClient, address: str) -> ESPHomeClient | None:
    """Get the ESPHome backend only when it owns this peer and scanner route."""
    proxy = esphome_backend(client)
    if proxy is None or not proxy._source:
        return None
    if (
        proxy.address.casefold() != address.casefold()
        or f"{proxy._address_as_int:012x}" != address.replace(":", "").casefold()
        or client_source(client) not in (None, proxy._source)
    ):
        return None
    return proxy


def response_uncertain(
    error: BleakError | TimeoutError, client: BleakClient, char: BleakGATTCharacteristic,
) -> bool:
    """Whether a submitted write failed in a way that can leave its answer to come."""
    if isinstance(error, TimeoutError):
        return True
    if error.__cause__ is None or not client_uses_esphome_proxy(client):
        return False
    from aioesphomeapi.core import APIConnectionError, BluetoothGATTAPIError

    cause = error.__cause__
    # The proxy identifies its GATT response by address and handle. A
    # corresponding ATT rejection settles this write and permits another.
    return isinstance(cause, APIConnectionError) and not (
        isinstance(cause, BluetoothGATTAPIError)
        and cause.error.error > 0
        and cause.error.address == int(client.address.replace(":", ""), 16)
        and cause.error.handle == char.handle
    )


def proxy_disconnect_confirmation(
    client: BleakClient, proxy: ESPHomeClient, *, error_key: str, timeout: float,
) -> Callable[[], Coroutine[object, object, None]]:
    """Keep the original proxy peer even after the wrapper reports a local drop."""
    api, peer, source = proxy._client, proxy._address_as_int, proxy._source

    def same_backend() -> bool:
        return proxy._client is api and proxy._address_as_int == peer and proxy._source == source

    async def confirm_disconnect() -> None:
        # The wrapper may have detached after a drop. The original backend
        # still owns the API disconnect reply for this receiver.
        attached, current_route = getattr(client, "_backend", None), client_source(client)
        if attached not in (None, proxy) or current_route not in (None, source) or not same_backend():
            raise BedNotConnectedError(error_key)

        def same_route() -> bool:
            return (
                getattr(client, "_backend", None) is attached
                and client_source(client) == current_route and same_backend()
            )

        try:
            async with asyncio.timeout(timeout):
                await proxy.disconnect()
            if proxy.is_connected or not same_route():
                raise BedNotConnectedError(error_key)
        finally:
            if same_route():
                if (untrack := getattr(client, "_untrack_if_down", None)) is not None:
                    untrack()

    return confirm_disconnect


async def close_proxy_link(
    lock: ReentrantAddressLock,
    confirm: Callable[[], Coroutine[object, object, None]],
    *,
    error_key: str,
) -> None:
    """Keep the address reserved while the proxy confirms physical teardown."""
    if not lock.proxy_disconnect_pending:
        if not lock.reserve_proxy_write(confirm, caller=asyncio.current_task()):
            raise BedNotConnectedError(error_key)
        lock.finish_proxy_write(confirm, settled=False)
    await lock.async_confirm_proxy_disconnect()


def proxy_link(client: BleakClient, proxy: ESPHomeClient, char: BleakGATTCharacteristic) -> object:
    """Name the connection and handle that a proxy's write reply belongs to."""
    return client, proxy, proxy._client, proxy._address_as_int, proxy._source, char.handle


async def write_proxy_response(
    client: BleakClient, proxy: ESPHomeClient, lock: ReentrantAddressLock,
    char: BleakGATTCharacteristic, payload: bytes, expires: float, *,
    admit: Callable[[], None], on_submit: Callable[[], None] | None,
    owner: asyncio.Task[object] | None, error_key: str = "bed_stop_unconfirmed",
    disconnect_timeout: float = PROXY_DISCONNECT_TIMEOUT, release: bool = False,
) -> None:
    """Keep the address and handle's waiter until reply or original-link teardown.

    A ``release`` still goes out on its own link after an earlier write there got
    no reply. The next reply may be the earlier write's, so it stays unconfirmed.
    """
    api, peer, source = proxy._client, proxy._address_as_int, proxy._source
    route = client_source(client)
    confirm_disconnect = proxy_disconnect_confirmation(
        client, proxy, error_key=error_key, timeout=disconnect_timeout,
    )

    def same_link() -> bool:
        return (
            esphome_backend(client) is proxy and client_source(client) == route
            and proxy._client is api and proxy._address_as_int == peer and proxy._source == source
        )

    admit()
    unresolved = lock.proxy_disconnect_pending
    if not same_link() or not lock.reserve_proxy_write(
        confirm_disconnect, caller=owner, link=proxy_link(client, proxy, char), release=release,
    ):
        raise BedNotConnectedError(error_key)
    if unresolved:
        expires = min(expires, asyncio.get_running_loop().time() + _UNCONFIRMED_RELEASE_WAIT)
    replied = True
    try:
        if on_submit is not None:
            on_submit()
        replied = False
        try:
            async with asyncio.timeout_at(expires):
                await client.write_gatt_char(char, payload, response=True)
                note_write_not_counted()  # The enclosing operation owns delivery accounting.
        except BleakError as err:
            from aioesphomeapi.core import BluetoothGATTAPIError

            cause = err.__cause__
            replied = (
                not unresolved
                and isinstance(cause, BluetoothGATTAPIError) and cause.error.error > 0
                and cause.error.address == peer and cause.error.handle == char.handle and same_link()
            )
            if replied:
                raise
            raise BedNotConnectedError(error_key) from err
        except (Exception, asyncio.CancelledError) as err:
            raise BedNotConnectedError(error_key) from err
        if unresolved or not same_link() or not client.is_connected or asyncio.get_running_loop().time() >= expires:
            raise BedNotConnectedError(error_key)
        replied = True
    finally:
        lock.finish_proxy_write(confirm_disconnect, settled=replied)
