"""Read-only validation shared by Sleep Spa setup and the receiver session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components import bluetooth

from ...errors import BedModelMismatchError, BedNotConnectedError
from ...profiles import sleep_spa as app
from ...profiles.easy_rest import Receiver
from ..uart_roles import device_info_characteristic

if TYPE_CHECKING:
    from collections.abc import Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant


def receiver_advertisement(
    hass: HomeAssistant, address: str,
) -> tuple[str | None, dict[int, bytes] | None]:
    """Select a whole scan record, preferring one that identifies the receiver."""
    fallback: tuple[str | None, dict[int, bytes] | None] = (None, None)
    for connectable in (True, False):
        info = bluetooth.async_last_service_info(hass, address, connectable=connectable)
        if info is None:
            continue
        name, manufacturer = app.scan_identity(info)
        if app.saved_receiver(name, manufacturer) is not None:
            return name, manufacturer
        if fallback[0] is None:
            fallback = name, manufacturer
    return fallback


def require_receiver(
    saved_name: object,
    observed_name: object,
    manufacturer_data: Mapping[int, bytes] | None = None,
    *,
    historical: bool = False,
    saved_entry: bool = False,
) -> Receiver:
    """Reject a recognized Bluetooth name from a different receiver route."""
    selected = app.saved_receiver(saved_name)
    observed = app.saved_receiver(observed_name, manufacturer_data)
    same_name = (
        isinstance(saved_name, str)
        and isinstance(observed_name, str)
        and saved_name.strip().casefold() == observed_name.strip().casefold()
    )
    if observed == Receiver.DOT and same_name:
        selected = observed
    if selected is None:
        if (
            saved_entry
            and isinstance(saved_name, str)
            and saved_name.strip().upper().startswith("SMARTBED")
            and (observed_name is None or same_name)
            and observed is None
        ):
            # Setup verified this name with the advertisement's manufacturer data.
            return Receiver.DOT
        raise BedModelMismatchError("sleep_spa_saved_receiver")
    if observed != selected and (
        observed is not None
        or isinstance(observed_name, str)
        and observed_name.strip().upper().startswith(("STAR35", "SLEEPSTAR", "SLEEPBT", "SMARTBED"))
    ):
        raise BedModelMismatchError("sleep_spa_receiver_mismatch")
    if historical:
        if not isinstance(saved_name, str) or not saved_name.strip().upper().startswith(app.HISTORICAL_PREFIXES):
            raise BedModelMismatchError("sleep_spa_receiver_mismatch")
        if observed is not None and not (
            isinstance(observed_name, str) and observed_name.strip().upper().startswith(app.HISTORICAL_PREFIXES)
        ):
            raise BedModelMismatchError("sleep_spa_receiver_mismatch")
        return Receiver.F23
    return selected


def require_gatt_roles(
    client: BleakClient, receiver: Receiver,
) -> tuple[
    BleakGATTCharacteristic,
    BleakGATTCharacteristic | None,
    BleakGATTCharacteristic | None,
]:
    """Validate each receiver's UART and Device Information requirements."""
    services = client.services
    uart = services.get_service(app.TRANSPORT.service_uuid)
    write = uart.get_characteristic(app.TRANSPORT.write_uuid) if uart is not None else None
    notify = uart.get_characteristic(app.TRANSPORT.notify_uuid) if uart is not None else None
    if write is not None and "write-without-response" not in write.properties:
        write = None
    if notify is not None and not {"notify", "indicate"}.intersection(notify.properties):
        notify = None
    revision = device_info_characteristic(services, "software_revision")
    if write is None:
        raise BedNotConnectedError(
            "sleep_spa_cb37_writer" if receiver == Receiver.CB37 else "sleep_spa_gatt_roles"
        )
    if receiver != Receiver.CB37 and (notify is None or receiver != Receiver.DOT and revision is None):
        raise BedNotConnectedError("sleep_spa_gatt_roles")
    return write, notify, revision
