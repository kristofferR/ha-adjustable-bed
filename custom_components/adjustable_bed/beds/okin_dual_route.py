"""Shared UART role discovery and timed Okin release writes."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService


# GATT roles. The app compares upper-cased UUID strings and keeps scanning, so
# the last matching write and notify roles win independently of the protocol.
NUS_SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
FFE5_SERVICE: Final = "0000ffe5-0000-1000-8000-00805f9b34fb"
FFE9_WRITE: Final = "0000ffe9-0000-1000-8000-00805f9b34fb"
FFE0_SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
FFE4_NOTIFY: Final = "0000ffe4-0000-1000-8000-00805f9b34fb"


def uart_roles(
    services: Iterable[BleakGATTService],
) -> tuple[BleakGATTCharacteristic | None, BleakGATTCharacteristic | None]:
    """Select the last matching write and notify destinations independently."""
    write = notify = None
    # The app keeps iterating, so the last matching role of each kind wins.
    for service in services:
        service_uuid = service.uuid.lower()
        for char in service.characteristics:
            char_uuid = char.uuid.lower()
            if service_uuid == NUS_SERVICE and char_uuid == NUS_WRITE:
                write = char
            elif service_uuid == NUS_SERVICE and char_uuid == NUS_NOTIFY:
                notify = char
            elif service_uuid == FFE5_SERVICE and char_uuid == FFE9_WRITE:
                write = char
            elif service_uuid == FFE0_SERVICE and char_uuid == FFE4_NOTIFY:
                notify = char
    return write, notify


async def timed_release(
    offsets: Iterable[float], send_stop: Callable[[], Awaitable[None]], *, started_at: float | None = None,
) -> None:
    """Attempt every scheduled STOP and wait for cleanup despite cancellation."""

    async def release() -> None:
        failure: Exception | None = None
        loop = asyncio.get_running_loop()
        started = loop.time() if started_at is None else started_at
        for offset in offsets:
            await asyncio.sleep(max(0, started + offset - loop.time()))
            try:
                await send_stop()
            except Exception as error:
                failure = failure or error
        if failure is not None:
            raise failure

    task = asyncio.create_task(release())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    if cancelled:
        # The caller's cancellation wins; still retrieve a STOP failure.
        if not task.cancelled():
            task.exception()
        raise asyncio.CancelledError
    task.result()
