"""Response settlement for Flex Remote on ESPHome's address-and-handle API."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from bleak.exc import BleakDBusError, BleakError, BleakGATTProtocolError

from ...bluetooth_transport import client_source, esphome_backend
from ...command_scheduler import note_write_not_counted
from ...errors import BedNotConnectedError
from .. import proxy_write

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak_esphome.backend.client import ESPHomeClient

    from ...address_lock import ReentrantAddressLock

PROXY_WRITE_TIMEOUT = 2.0
_PROXY_DISCONNECT_TIMEOUT = 5.0


def write_rejected(
    error: BleakError, characteristic: BleakGATTCharacteristic, proxy: ESPHomeClient | None,
) -> bool:
    """Identify a negative reply to this write, including ESPHome's exact ATT role."""
    if proxy is not None:
        from aioesphomeapi.core import BluetoothGATTAPIError

        cause = error.__cause__
        return (
            isinstance(cause, BluetoothGATTAPIError)
            and cause.error.address == proxy._address_as_int
            and cause.error.handle == characteristic.handle
            and cause.error.error > 0
        )
    return isinstance(error, BleakGATTProtocolError) or (
        isinstance(error, BleakDBusError)
        and (
            error.dbus_error in {"org.bluez.Error.NotPermitted", "org.bluez.Error.NotSupported"}
            or (
                error.dbus_error == "org.bluez.Error.Failed"
                and "ATT error: 0x" in (error.dbus_error_details or "")
            )
        )
    )


async def write_proxy_response(
    client: BleakClient, proxy: ESPHomeClient, characteristic: BleakGATTCharacteristic,
    payload: bytes, *, lock: ReentrantAddressLock, caller: asyncio.Task[object] | None,
    submit: Callable[[], None], check_link: Callable[[], None], ambiguous: Callable[[], None],
    release: bool = False,
) -> None:
    """Own one reply subscription, quarantining the link if settlement fails."""
    if release and lock.proxy_disconnect_pending:
        await proxy_write.write_proxy_response(
            client, proxy, lock, characteristic, payload,
            asyncio.get_running_loop().time() + PROXY_WRITE_TIMEOUT,
            admit=check_link, on_submit=submit, owner=caller, release=True,
        )
        return
    api, address, source = proxy._client, proxy._address_as_int, proxy._source
    wrapper_source = client_source(client)

    def same_proxy() -> bool:
        return proxy._client is api and proxy._address_as_int == address and proxy._source == source

    def check_route() -> None:
        check_link()
        if (
            not source or wrapper_source not in (None, source)
            or esphome_backend(client) is not proxy or client_source(client) != wrapper_source
            or not same_proxy()
        ):
            raise BedNotConnectedError()

    async def confirm_disconnect() -> None:
        # ESPHome waits for the physical peer's disconnected reply on this backend.
        backend, current_source = getattr(client, "_backend", None), client_source(client)

        def same_route() -> bool:
            return (
                getattr(client, "_backend", None) is backend
                and client_source(client) == current_source and same_proxy()
            )

        if (backend is not None and backend is not proxy) or current_source not in (None, source) or not same_proxy():
            raise BedNotConnectedError()
        async with asyncio.timeout(_PROXY_DISCONNECT_TIMEOUT):
            await proxy.disconnect()
        if not same_route() or proxy.is_connected:
            raise BedNotConnectedError()
        if (untrack := getattr(client, "_untrack_if_down", None)) is not None:
            untrack()

    check_route()
    if not lock.reserve_proxy_write(
        confirm_disconnect, caller=caller, link=proxy_write.proxy_link(client, proxy, characteristic),
    ):
        raise BedNotConnectedError("bed_stop_unconfirmed")

    replied = True
    try:
        submit()
        replied = False
        try:
            await client.write_gatt_char(characteristic, payload, response=True)
        except BleakError as err:
            if write_rejected(err, characteristic, proxy):
                check_route()
                replied = True
            raise
        check_route()
        replied = True
        note_write_not_counted()  # The owning GATT writer records delivery.
    finally:
        # The caller's write lane settles this task before issuing any release.
        # If its bounded wait ran out, an ACK could still target this handle.
        lock.finish_proxy_write(confirm_disconnect, settled=replied)
        if not replied:
            ambiguous()
