"""Bind Power Bob Ultra connections to a qualified live Bluetooth scanner."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

from bleak_retry_connector import BleakOutOfConnectionSlotsError
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth

from ..bluetooth_freshness import (
    FreshScannerAdvertisement,
    fresh_scanner_advertisement,
    raw_has_complete_local_name_matching,
)
from ..const import ADAPTER_AUTO, CONF_POWER_BOB_ULTRA_RECEIVER
from ..errors import BedNotConnectedError
from ..profiles.rize_contempo_iii import NAME_FRAGMENT

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.device import BLEDevice
    from habluetooth import BaseHaScanner
    from habluetooth.manager import BluetoothManager
    from habluetooth.wrappers import _HaWrappedBleakBackend
    from homeassistant.core import HomeAssistant


def _matches_name(raw: bytes) -> bool:
    try:
        return NAME_FRAGMENT in raw.decode()
    except UnicodeDecodeError:
        return False


def _qualified_packet(
    scanner: BaseHaScanner, address: str,
) -> FreshScannerAdvertisement | None:
    packet = fresh_scanner_advertisement(scanner, address)
    return packet if packet and raw_has_complete_local_name_matching(packet.raw, _matches_name) else None


def _require_current_packet(
    scanner: BaseHaScanner, registered: BaseHaScanner | None, address: str,
) -> FreshScannerAdvertisement:
    if registered is scanner and (packet := _qualified_packet(scanner, address.upper())):
        return packet
    raise BedNotConnectedError(CONF_POWER_BOB_ULTRA_RECEIVER)


def require_connected_power_bob_receiver(
    hass: HomeAssistant,
    client: BleakClient,
    address: str,
    *,
    expected_scanner: BaseHaScanner | None = None,
    require_fresh: bool = True,
) -> BaseHaScanner:
    """Check the connected scanner instance and, on admission, its raw packet."""
    scanner = getattr(client, "_connected_scanner", None)
    if (
        not client.is_connected
        or client.address.upper() != address.upper()
        or scanner is None
        or (expected_scanner is not None and scanner is not expected_scanner)
    ):
        raise BedNotConnectedError(CONF_POWER_BOB_ULTRA_RECEIVER)
    registered = bluetooth.async_scanner_by_source(hass, scanner.source)
    if require_fresh:
        _require_current_packet(scanner, registered, address)
    elif registered is not scanner or not scanner.connectable:
        raise BedNotConnectedError(CONF_POWER_BOB_ULTRA_RECEIVER)
    return scanner


@dataclass(frozen=True, slots=True)
class PowerBobRoute:
    scanner: BaseHaScanner
    packet: FreshScannerAdvertisement

    @property
    def source(self) -> str:
        return self.scanner.source

    def require_current(self, registered: BaseHaScanner | None) -> FreshScannerAdvertisement:
        return _require_current_packet(self.scanner, registered, self.packet.device.address)

    def require_connected(self, hass: HomeAssistant, client: BleakClient) -> None:
        """Prove the actual link before cache maintenance or protocol use."""
        require_connected_power_bob_receiver(
            hass, client, self.packet.device.address, expected_scanner=self.scanner,
        )


class PowerBobConnectOptions(TypedDict, total=False):
    power_bob_route: PowerBobRoute


def select_power_bob_route(
    hass: HomeAssistant,
    address: str,
    source: str | None,
    *,
    excluded: set[str] | None = None,
) -> PowerBobRoute | None:
    """Choose a fresh, named receiver on a registered connectable route."""
    address = address.upper()
    if source and source != ADAPTER_AUTO:
        scanner = bluetooth.async_scanner_by_source(hass, source)
        scanners = (scanner,) if scanner is not None and scanner.source == source else ()
    else:
        scanners = tuple(
            device.scanner for device in bluetooth.async_scanner_devices_by_address(
                hass, address, connectable=True,
            )
        )
    return min(
        (
            PowerBobRoute(scanner, packet)
            for scanner in scanners
            if scanner.source not in (excluded or ())
            and bluetooth.async_scanner_by_source(hass, scanner.source) is scanner
            and (packet := _qualified_packet(scanner, address)) is not None
        ),
        key=lambda route: (route.packet.age_seconds, -route.packet.rssi, route.source),
        default=None,
    )


class PowerBobBleakClient(HaBleakClientWrapper):
    """Keep HA's connection lifecycle while restricting its backend selector."""

    def __init__(self, device: BLEDevice, *, power_bob_route: PowerBobRoute, **kwargs: Any) -> None:
        super().__init__(device, **kwargs)
        self._power_bob_route = power_bob_route

    def _async_get_best_available_backend_and_device(
        self, manager: BluetoothManager,
    ) -> _HaWrappedBleakBackend:
        # HA's wrapper ranks all visible paths even when given a scanner's
        # BLEDevice. Reuse its backend/slot handling for the admitted path.
        route = self._power_bob_route
        packet = route.require_current(manager.async_scanner_by_source(route.source))
        if backend := self._async_get_backend_for_ble_device(manager, route.scanner, packet.device):
            return backend
        raise BleakOutOfConnectionSlotsError(
            f"No available connection slot on Bluetooth scanner {route.source}"
        )
