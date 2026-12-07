"""One settings write on a fresh connection, while the bed's command link is released.

Some apps change a receiver setting on a connection of its own: with their
control connection closed, they connect, write once and close, with no
subscription or startup. This copies that; no controller runs on the link.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection

from ..address_lock import async_get_connect_lock
from ..bluetooth_freshness import async_wait_for_advertisement
from ..bluetooth_transport import (
    async_path_for_source,
    async_prepare_fresh_proxy_gatt,
    client_source,
    esphome_backend,
    require_fresh_proxy_reconnect,
)
from ..command_scheduler import note_frame_written
from ..const import ADAPTER_AUTO, CONF_PREFERRED_ADAPTER
from ..errors import BedNotConnectedError, failed
from .cancellation import settled
from .proxy_write import proxy_disconnect_confirmation, write_proxy_response

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice
    from bleak_esphome.backend.client import ESPHomeClient

    from ..address_lock import ReentrantAddressLock
    from ..coordinator import AdjustableBedCoordinator

_TIMEOUT = 1.0


@dataclass(frozen=True, slots=True)
class Writer:
    characteristic: BleakGATTCharacteristic
    response: bool


@dataclass(frozen=True, slots=True)
class SettingsErrors:
    """The translation keys one app's settings connection reports."""

    failed: str
    """The write or the disconnect did not complete."""
    unconfirmed: str
    """A proxy did not confirm the write or the disconnect."""
    advertised: str = "bed_not_connected"
    """The selected receiver is not advertising."""
    peer: str = "bed_not_connected"
    """The connection reached another device."""
    roles: str = "bed_not_connected"
    """The receiver's GATT table changed before the write."""


def verify_peer(client: BleakClient, address: str, key: str) -> None:
    """Verify the actual receiver before inspecting or changing its GATT cache."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(key)
    for peer in (getattr(client, "_connected_device", None), getattr(client, "_backend", None)):
        actual = getattr(peer, "address", None)
        if isinstance(actual, str) and actual.casefold() != address.casefold():
            raise BedNotConnectedError(key)
    if (proxy := esphome_backend(client)) is not None and (
        proxy._address_as_int != int(address.replace(":", ""), 16)
        or not proxy._source
        or client_source(client) not in (None, proxy._source)
    ):
        raise BedNotConnectedError(key)


async def async_write_settings(
    coordinator: AdjustableBedCoordinator,
    operation: str,
    select: Callable[[BleakClient], tuple[Writer, bytes]],
    errors: SettingsErrors,
    *,
    skip: Callable[[BLEDevice], bool] | None = None,
    admit: Callable[[], None] | None = None,
    settle_s: float = 0,
) -> None:
    """Write once on a fresh connection, then close it.

    ``select`` picks the writer and bytes from the fresh GATT table, raising
    when the receiver has none. ``skip`` ends before connecting, ``admit`` can
    refuse just before the write is submitted, and ``settle_s`` keeps the link
    open after the write.
    """
    address = coordinator.address
    source = coordinator.entry.data.get(CONF_PREFERRED_ADAPTER)
    try:
        async with coordinator.async_transport_operation(operation):
            _, device = await async_wait_for_advertisement(
                coordinator.hass,
                address,
                source=source if source != ADAPTER_AUTO else None,
            )
            if device is None or device.address.casefold() != address.casefold():
                raise BedNotConnectedError(errors.advertised)
            if skip is not None and skip(device):
                return
            lock = async_get_connect_lock(coordinator.hass, address)

            async def connect() -> BleakClient:
                return await establish_connection(
                    BleakClient,
                    device,
                    address,
                    max_attempts=1,
                    use_services_cache=False,
                )

            client = await connect()
            proxy = esphome_backend(client)
            close_pending = True
            try:
                verify_peer(client, address, errors.peer)
                path_source = client_source(client)
                path = async_path_for_source(coordinator.hass, path_source) if path_source else None
                if (proxy_source := await async_prepare_fresh_proxy_gatt(client, path)) is not None:
                    previous = client
                    close_pending = False
                    await _close(previous, lock, proxy, errors)
                    client = await connect()
                    proxy = esphome_backend(client)
                    close_pending = True
                    verify_peer(client, address, errors.peer)
                    require_fresh_proxy_reconnect(client, previous, proxy_source)
                writer, payload = select(client)
                char, table = writer.characteristic, client.services

                def admit_write() -> None:
                    verify_peer(client, address, errors.peer)
                    if (
                        client.services is not table
                        or table.get_characteristic(char.handle) is not char
                    ):
                        raise BedNotConnectedError(errors.roles)
                    if admit is not None:
                        admit()

                # The private settings write stays out of command traces.
                if writer.response and proxy is not None:
                    await write_proxy_response(
                        client,
                        proxy,
                        lock,
                        char,
                        payload,
                        asyncio.get_running_loop().time() + _TIMEOUT,
                        admit=admit_write,
                        on_submit=None,
                        owner=asyncio.current_task(),
                        error_key=errors.unconfirmed,
                        disconnect_timeout=_TIMEOUT,
                    )
                else:
                    admit_write()
                    async with asyncio.timeout(_TIMEOUT):
                        await client.write_gatt_char(char, payload, response=writer.response)
                note_frame_written(None)
                if settle_s:
                    await asyncio.sleep(settle_s)
            finally:
                if close_pending:
                    await _close(client, lock, proxy, errors)
    except BedNotConnectedError:
        raise
    except (BleakError, TimeoutError, OSError) as error:
        raise failed(errors.failed) from error


async def _close(
    client: BleakClient,
    lock: ReentrantAddressLock,
    proxy: ESPHomeClient | None,
    errors: SettingsErrors,
) -> None:
    if proxy is not None:
        if not lock.proxy_disconnect_pending:
            confirm = proxy_disconnect_confirmation(
                client,
                proxy,
                error_key=errors.unconfirmed,
                timeout=_TIMEOUT,
            )
            if not lock.reserve_proxy_write(confirm, caller=asyncio.current_task()):
                raise BedNotConnectedError(errors.unconfirmed)
            # Even a completed write keeps the address until physical teardown.
            lock.finish_proxy_write(confirm, settled=False)
        await lock.async_confirm_proxy_disconnect()
        return
    if not client.is_connected:
        return

    async def disconnect() -> None:
        async with asyncio.timeout(_TIMEOUT):
            await client.disconnect()
        if client.is_connected:
            raise failed(errors.failed)

    try:
        await settled(disconnect())
    finally:
        if client.is_connected:
            lock.retain_setup_client(client)
