"""Property-selected GATT roles and the read-only motor layout probe."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...codec import medeli_lace as codec
from ...command_scheduler import note_write_not_counted
from ...errors import BedNotConnectedError
from ...profiles import medeli_lace as app

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService

type ReceiveNotification = Callable[[BleakGATTCharacteristic, bytes, bool], None]


def _bluez_service(service: BleakGATTService) -> tuple[str, Mapping[str, object]] | None:
    # Bleak's BlueZ service retains the org.bluez.GattService1 record.
    obj = getattr(service, "obj", None)
    if (
        isinstance(obj, tuple)
        and len(obj) == 2
        and isinstance(obj[0], str)
        and isinstance(obj[1], Mapping)
    ):
        return obj[0], obj[1]
    return None


def _top_level(services: list[BleakGATTService]) -> list[BleakGATTService]:
    records = {
        service.handle: record for service in services if (record := _bluez_service(service))
    }
    included = {
        path
        for _, props in records.values()
        if isinstance(paths := props.get("Includes"), list)
        for path in paths
    }
    return [
        service
        for service in services
        if (record := records.get(service.handle)) is None
        or (record[0] not in included and record[1].get("Primary") is not False)
    ]


@dataclass(frozen=True, slots=True)
class Roles:
    writer: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic | None

    @property
    def without_response(self) -> bool:
        return "write-without-response" in self.writer.properties


def resolve_roles(client: BleakClient, address: str, profile: app.Profile) -> Roles:
    """Resolve fresh role handles only on the selected peripheral."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("medeli_lace_receiver")
    services = list(client.services)
    # BlueZ builds the service and characteristic collections from sets.
    bluez = any(_bluez_service(service) is not None for service in services)
    if bluez:
        services.sort(key=lambda service: service.handle)
    if profile.top_level_only:
        services = _top_level(services)
    write = notify = None
    for service in services:
        characteristics = service.characteristics
        if bluez:
            characteristics = sorted(characteristics, key=lambda char: char.handle)
        for characteristic in characteristics:
            if (
                "write" in characteristic.properties
                or "write-without-response" in characteristic.properties
            ):
                write = characteristic
            if "notify" in characteristic.properties:
                notify = characteristic
    if write is None:
        raise BedNotConnectedError("medeli_lace_receiver")
    return Roles(write, notify)


async def _subscribe_once(
    client: BleakClient,
    notify: BleakGATTCharacteristic,
    callback: ReceiveNotification,
    is_current: Callable[[], bool],
) -> bool:
    # Some backends deliver initial reports inside start_notify. Keep those
    # reports only if this particular registration succeeds.
    initial: list[bytes] | None = []
    accepted = False

    def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if sender is not notify or not is_current():
            return
        if accepted:
            callback(notify, bytes(data), False)
        elif initial is not None:
            initial.append(bytes(data))

    try:
        async with asyncio.timeout(app.QUERY_TIMEOUT):
            await client.start_notify(notify, receive)
        if not is_current():
            return False
        for data in initial:
            callback(notify, data, True)
        accepted = True
        return True
    finally:
        initial = None


async def subscribe(
    client: BleakClient,
    roles: Roles,
    profile: app.Profile,
    callback: ReceiveNotification,
    *,
    attempts: int,
    is_current: Callable[[], bool],
) -> bool:
    notify = roles.notify
    if notify is None:
        return False
    for _ in range(attempts):
        if not is_current():
            return False
        try:
            return await _subscribe_once(client, notify, callback, is_current)
        except BleakError, TimeoutError, OSError:
            if profile.notify_attempts == 1:
                raise BedNotConnectedError("medeli_lace_notifications") from None
            await asyncio.sleep(app.ECHO_TIMEOUT)
    return False


async def probe_layout(client: BleakClient, address: str, profile: app.Profile) -> int:
    """Query only the motor count. The setup flow owns the temporary link."""
    roles = resolve_roles(client, address, profile)
    if codec.Group.MOTORS in profile.forced_queries and not roles.without_response:
        raise BedNotConnectedError("medeli_lace_write_mode")
    buffer = profile.buffer()
    reply: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    sent = False

    def receive(_sender: BleakGATTCharacteristic, data: bytes, initial: bool) -> None:
        for frame in buffer.push(data):
            result = codec.reply(frame.data)
            if (
                sent
                and not frame.began_before_submission
                and result is not None
                and result.group == codec.Group.MOTORS
                and result.payload
            ):
                if not reply.done():
                    reply.set_result(result.payload[0])

    subscribed = await subscribe(
        client,
        roles,
        profile,
        receive,
        attempts=profile.notify_attempts,
        is_current=lambda: client.is_connected and not reply.done(),
    )
    try:
        async with asyncio.timeout(app.QUERY_TIMEOUT):
            buffer.mark_submission()
            sent = True
            await client.write_gatt_char(
                roles.writer,
                codec.query(codec.Group.MOTORS),
                response=not roles.without_response,
            )
            note_write_not_counted()
        if subscribed:
            try:
                async with asyncio.timeout(app.QUERY_TIMEOUT):
                    return profile.motor_count(await reply)
            except TimeoutError:
                pass
        if not client.is_connected:
            raise BedNotConnectedError("medeli_lace_receiver")
        return profile.motor_count(None)
    finally:
        reply.cancel()
        if subscribed and roles.notify is not None and client.is_connected:
            try:
                async with asyncio.timeout(app.QUERY_TIMEOUT):
                    await client.stop_notify(roles.notify)
            except BleakError, TimeoutError, OSError:
                pass
