"""BlueZ writes with command admission checked at each native retry."""

from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING

from ..command_scheduler import (
    note_frame_skipped,
    readmit_gatt_first_frame,
    reject_gatt_first_frame,
)
from ..errors import BedNotConnectedError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from bleak import BleakClient
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from dbus_fast import Message


def native_bluez_backend(client: BleakClient) -> BleakClientBlueZDBus | None:
    """Find native BlueZ through the HA wrapper without importing it on other hosts."""
    if "bleak.backends.bluezdbus.client" not in sys.modules:
        return None
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus

    backend = getattr(client, "_backend", None)
    return backend if isinstance(backend, BleakClientBlueZDBus) else None


async def write_bluez_with_admission(
    client: BleakClient,
    backend: BleakClientBlueZDBus,
    characteristic: BleakGATTCharacteristic,
    frame: bytes,
    *,
    response: bool,
    admit: Callable[[], None],
    on_submit: Callable[[], None] | None,
    on_rejected: Callable[[], None] | None = None,
    disconnected_key: str = "bed_not_connected",
    track_command_write: bool = True,
    retry_in_progress: bool = True,
    call_write: Callable[[Message], Awaitable[Message]] | None = None,
) -> None:
    """Settle each WriteValue before retrying a rejected attempt under admission.

    A caller can supply its own settlement policy for the exact native call.
    """
    from bleak.backends.bluezdbus import defs
    from bleak.backends.bluezdbus.utils import assert_gatt_reply
    from dbus_fast.message import Message
    from dbus_fast.signature import Variant

    bus = backend._bus
    while (
        bus is not None
        and backend._bus is bus
        and getattr(client, "_backend", None) is backend
    ):
        message = Message(
            destination=defs.BLUEZ_SERVICE,
            path=characteristic.obj[0],
            interface=defs.GATT_CHARACTERISTIC_INTERFACE,
            member="WriteValue",
            signature="aya{sv}",
            body=[frame, {"type": Variant("s", "request" if response else "command")}],
        )
        admit()
        readmit_gatt_first_frame()
        if on_submit is not None:
            on_submit()
        reply = await (bus.call(message) if call_write is None else call_write(message))
        if not retry_in_progress or reply.error_name != defs.BLUEZ_ERROR_IN_PROGRESS:
            assert_gatt_reply(reply)
            return
        # BlueZ rejected this call. Check admission again before the next poll.
        reject_gatt_first_frame()
        if on_rejected is not None:
            on_rejected()
        admit()
        await asyncio.sleep(0.01)
    if track_command_write:
        note_frame_skipped()
    raise BedNotConnectedError(disconnected_key)
