"""The acknowledged P1 transport used by both setup and runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...codec import yzm_p1 as wire
from ...errors import BedNotConnectedError

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


def select_roles(client: BleakClient) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    service = client.services.get_service(wire.SERVICE)
    write = service.get_characteristic(wire.WRITE) if service else None
    notify = service.get_characteristic(wire.NOTIFY) if service else None
    if (
        write is None or "write" not in write.properties
        or notify is None or "notify" not in notify.properties
    ):
        raise BedNotConnectedError("yzm_p1_receiver")
    return write, notify
