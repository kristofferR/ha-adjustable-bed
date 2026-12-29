"""Read-only validation shared by Sleep Spa setup and the receiver session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...errors import BedModelMismatchError, BedNotConnectedError
from ...profiles import sleep_spa as app
from ...profiles.easy_rest import identify as bedding_receiver
from ..uart_roles import device_info_characteristic, gatt_roles

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


def require_receiver(saved_name: object, observed_name: object) -> app.Receiver:
    """Reject a recognized Bluetooth name from a different receiver route."""
    selected = app.saved_receiver(saved_name)
    if selected is None:
        raise BedModelMismatchError("sleep_spa_saved_receiver")
    observed = app.saved_receiver(observed_name)
    if observed == selected:
        return selected
    if observed is not None or (
        isinstance(observed_name, str)
        and (
            observed_name.strip().upper().startswith(("STAR35", "SLEEPSTAR", "SLEEPBT"))
            or bedding_receiver(observed_name.strip(), {}) is not None
        )
    ):
        raise BedModelMismatchError("sleep_spa_receiver_mismatch")
    return selected


def require_gatt_roles(
    client: BleakClient,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Require the UART pair and the software revision handle before writing."""
    services = client.services
    roles = gatt_roles(services)
    revision = device_info_characteristic(services, "software_revision")
    if roles is None or revision is None:
        raise BedNotConnectedError("sleep_spa_gatt_roles")
    return *roles, revision
