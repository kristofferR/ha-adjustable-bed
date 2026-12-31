"""The acknowledged YZM transport used by setup and runtime."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...errors import BedNotConnectedError
from ...profiles.yzm_p1 import P1, Endpoint

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


def select_roles(
    client: BleakClient, endpoint: Endpoint = P1,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    service = next((s for s in client.services if s.uuid.lower() in endpoint.services), None)
    write = service.get_characteristic(endpoint.write) if service else None
    notify = service.get_characteristic(endpoint.notify) if service else None
    if (
        write is None or "write" not in write.properties
        or notify is None or "notify" not in notify.properties
    ):
        raise BedNotConnectedError("yzm_p1_receiver")
    return write, notify
