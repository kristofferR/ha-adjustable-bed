"""Read-only receiver qualification shared by setup and the live command link."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bleak.backends.device import BLEDevice

from ...errors import BedNotConnectedError
from ...profiles.mpe_v2 import MODEL_PROFILES, receiver_model

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


def select_receiver(
    client: BleakClient, address: str, model: str | None,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Validate the selected model and resolve both GATT roles on this link."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("mpe_v2_address")
    # HA can route the connection through a different scanner after lookup.
    peer = getattr(client, "_connected_device", None)
    if (
        not isinstance(peer, BLEDevice)
        or peer.address.casefold() != address.casefold()
        or model is None
        or model not in MODEL_PROFILES
        or receiver_model(peer.name) != model
    ):
        raise BedNotConnectedError("mpe_v2_model")
    profile = MODEL_PROFILES[model]
    service = client.services.get_service(profile.service)
    if service is None:
        raise BedNotConnectedError("mpe_v2_gatt")
    writes = [char for char in service.characteristics if char.uuid.lower() == profile.write]
    notifications = [
        char for char in service.characteristics if char.uuid.lower() == profile.notify
    ]
    if len(writes) != 1 or len(notifications) != 1:
        raise BedNotConnectedError("mpe_v2_gatt")
    (write,) = writes
    (notify,) = notifications
    if (
        not {"write", "write-without-response"}.intersection(write.properties)
        or not {"notify", "indicate"}.intersection(notify.properties)
    ):
        raise BedNotConnectedError("mpe_v2_gatt")
    return write, notify
