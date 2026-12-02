"""Read-only receiver qualification shared by setup and the live command link."""

from __future__ import annotations

from typing import TYPE_CHECKING

from bleak.backends.device import BLEDevice

from ...errors import BedNotConnectedError
from ...profiles.ai_bed import FFE0, FFE1
from ...profiles.mpe_v2 import receiver_model

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


def select_receiver(
    client: BleakClient, address: str, model: str | None,
) -> BleakGATTCharacteristic:
    """Validate the selected model and find its write and notify characteristic."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("mpe_v2_address")
    # HA can route the connection through a different scanner after lookup.
    peer = getattr(client, "_connected_device", None)
    if (
        not isinstance(peer, BLEDevice)
        or peer.address.casefold() != address.casefold()
        or model is None
        or receiver_model(peer.name) != model
    ):
        raise BedNotConnectedError("mpe_v2_model")
    service = client.services.get_service(FFE0)
    controls = [char for char in service.characteristics if char.uuid.lower() == FFE1] if service else []
    if len(controls) != 1:
        raise BedNotConnectedError("mpe_v2_gatt")
    (control,) = controls
    if (
        not {"write", "write-without-response"}.intersection(control.properties)
        or not {"notify", "indicate"}.intersection(control.properties)
    ):
        raise BedNotConnectedError("mpe_v2_gatt")
    return control
