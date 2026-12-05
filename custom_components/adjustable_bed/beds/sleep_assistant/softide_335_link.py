"""Live peer and GATT admission for the Softide 3.3.5 remote."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from bleak_retry_connector import BleakOutOfConnectionSlotsError
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth

from ...bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
    async_gate_connection,
    fresh_raw_advertisement_from_scanner,
    raw_has_complete_local_name_matching,
)
from ...bluetooth_transport import client_source, esphome_backend
from ...const import ADAPTER_AUTO
from ...errors import BedNotConnectedError
from ...profiles import softide_335 as app

if TYPE_CHECKING:
    from collections.abc import Callable, Collection

    from aioesphomeapi import APIClient
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice
    from bleak_esphome.backend.client import ESPHomeClient
    from habluetooth import BaseHaScanner, BluetoothManager
    from habluetooth.wrappers import _HaWrappedBleakBackend
    from homeassistant.core import HomeAssistant

RECEIVER_ERROR: Final = "softide_335_receiver_mismatch"
NAME_ERROR: Final = "softide_335_live_name"
UNCONFIRMED: Final = "bed_stop_unconfirmed"
IO_TIMEOUT: Final = 3.0


def _name_for_route(variant: str, name: object) -> bytes | None:
    if isinstance(name, str) and variant in app.ROUTES and app.route_for_name(name) == variant:
        return name.encode()
    return None


def gate_receiver(
    hass: HomeAssistant, address: str, variant: str, name: object, preferred: str | None,
    *, exclude_sources: Collection[str] = (),
) -> tuple[AdvertisementEvidence, BLEDevice | None]:
    """Prefer the requested scanner among those with a qualifying raw packet."""
    expected = _name_for_route(variant, name)
    if expected is None:
        return AdvertisementEvidence(FreshnessStatus.MISSING), None

    def matches(value: bytes) -> bool:
        return value == expected

    if preferred and preferred != ADAPTER_AUTO and preferred not in exclude_sources:
        evidence, device = async_gate_connection(hass, address, source=preferred, raw_name_matches=matches)
        if device is not None:
            return evidence, device
    return async_gate_connection(hass, address, raw_name_matches=matches, exclude_sources=exclude_sources)


@dataclass(frozen=True, slots=True)
class ScannerRoute:
    hass: HomeAssistant
    address: str
    name: bytes
    scanner: BaseHaScanner

    @classmethod
    def require(
        cls, hass: HomeAssistant, address: str, variant: str, name: object, source: str | None,
    ) -> ScannerRoute:
        scanner = bluetooth.async_scanner_by_source(hass, source) if source is not None else None
        expected = _name_for_route(variant, name)
        if scanner is None or scanner.source != source or expected is None:
            raise BedNotConnectedError(NAME_ERROR)
        return cls(hass, address.upper(), expected, scanner)

    def require_raw_name(self) -> None:
        raw = fresh_raw_advertisement_from_scanner(self.hass, self.address, self.scanner)
        if raw is None or not raw_has_complete_local_name_matching(raw, lambda value: value == self.name):
            raise BedNotConnectedError(NAME_ERROR)

    def require_connected(self, client: BleakClient) -> None:
        if getattr(client, "_connected_scanner", None) is not self.scanner:
            raise BedNotConnectedError(NAME_ERROR)
        self.require_raw_name()


class Softide335BleakClient(HaBleakClientWrapper):
    """Use HA's backend and slot handling for the admitted scanner only."""

    def __init__(self, device: BLEDevice, *, softide_335_route: ScannerRoute, **kwargs: Any) -> None:
        if device.address.upper() != softide_335_route.address:
            raise BedNotConnectedError(RECEIVER_ERROR)
        super().__init__(device, **kwargs)
        self._route = softide_335_route

    def _async_get_best_available_backend_and_device(
        self, manager: BluetoothManager,
    ) -> _HaWrappedBleakBackend:
        # The default HA selector reranks every visible adapter even when given
        # a BLEDevice. Recheck the admitted scanner before selecting its backend.
        route = self._route
        scanner = route.scanner
        if manager.async_scanner_by_source(scanner.source) is not scanner:
            raise BedNotConnectedError(NAME_ERROR)
        route.require_raw_name()
        # A BlueZ scanner's raw packet and connectable device handle are separate.
        sighting = scanner.get_discovered_device_advertisement_data(route.address)
        if sighting is None or sighting[0].address.upper() != route.address:
            raise BedNotConnectedError(RECEIVER_ERROR)
        if backend := self._async_get_backend_for_ble_device(manager, scanner, sighting[0]):
            return backend
        raise BleakOutOfConnectionSlotsError(f"No connection slot on {scanner.source}")


@dataclass(frozen=True, slots=True)
class ProxyPeer:
    api: APIClient
    source: str
    address: int

    def matches(self, proxy: ESPHomeClient) -> bool:
        """Compare against the proxy actually carrying the BLE connection."""
        return (
            proxy._client is self.api
            and proxy._source == self.source
            and proxy._address_as_int == self.address
        )


def require_peer(client: BleakClient, address: str) -> ProxyPeer | None:
    """Give the actual connected address and proxy precedence over scanner predictions."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError(RECEIVER_ERROR)
    connected_device = getattr(client, "_connected_device", None)
    if connected_device is not None and connected_device.address.upper() != address.upper():
        raise BedNotConnectedError(RECEIVER_ERROR)
    proxy = esphome_backend(client)
    if proxy is None:
        return None
    source = client_source(client)
    if (
        not source
        or proxy._source != source
        or proxy._address_as_int != int(address.replace(":", ""), 16)
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return ProxyPeer(proxy._client, source, proxy._address_as_int)


def require_proxy_peer(client: BleakClient, address: str, original: ProxyPeer | None) -> None:
    """A cache clear qualifies only the exact peer on that proxy API connection."""
    current = require_peer(client, address)
    if (
        original is None
        or current is None
        or original.api is not current.api
        or original.source != current.source
        or original.address != current.address
    ):
        raise BedNotConnectedError("fresh_gatt_proxy_cache")


@dataclass(slots=True)
class Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    response: bool
    is_current: Callable[[], bool]
    proxy: ProxyPeer | None
    fenced: bool = False


def qualify(
    hass: HomeAssistant,
    client: BleakClient,
    address: str,
    variant: str,
    expected_name: object,
) -> Link:
    """Qualify the live peer by its original advertisement and exact GATT roles."""
    name = _name_for_route(variant, expected_name)
    if name is None:
        raise BedNotConnectedError(RECEIVER_ERROR)
    route = app.ROUTES[variant]
    peer = require_peer(client, address)
    table = client.services
    backend = getattr(client, "_backend", None)
    source = client_source(client)
    scanner = getattr(client, "_connected_scanner", None)
    if scanner is None or not source or scanner.source != source:
        raise BedNotConnectedError(NAME_ERROR)
    ScannerRoute(hass, address, name, scanner).require_raw_name()

    services = [service for service in table if service.uuid == route.service]
    if len(services) != 1:
        raise BedNotConnectedError(RECEIVER_ERROR)
    service = services[0]

    def role(char_uuid: str) -> BleakGATTCharacteristic:
        chars = [
            char for service in table for char in service.characteristics if char.uuid == char_uuid
        ]
        if (
            len(chars) != 1
            or not any(char is chars[0] for char in service.characteristics)
            or chars[0].service_handle != service.handle
            or table.get_characteristic(chars[0].handle) is not chars[0]
        ):
            raise BedNotConnectedError(RECEIVER_ERROR)
        return chars[0]

    writer = role(route.write)
    notifier = role(route.notify)
    if "notify" not in notifier.properties:
        raise BedNotConnectedError(RECEIVER_ERROR)
    can_command = (
        "write-without-response" in writer.properties
        and writer.max_write_without_response_size >= len(app.RELEASE)
    )
    if not can_command and "write" not in writer.properties:
        raise BedNotConnectedError(RECEIVER_ERROR)

    def is_current() -> bool:
        if (
            not client.is_connected
            or client.address.upper() != address.upper()
            or getattr(client, "_backend", None) is not backend
            or client_source(client) != source
            or getattr(client, "_connected_scanner", None) is not scanner
            or bluetooth.async_scanner_by_source(hass, source) is not scanner
            or client.services is not table
            or any(table.get_characteristic(char.handle) is not char for char in (writer, notifier))
        ):
            return False
        try:
            if peer is None:
                return require_peer(client, address) is None
            require_proxy_peer(client, address, peer)
        except BedNotConnectedError:
            return False
        return True

    if not is_current():
        raise BedNotConnectedError(RECEIVER_ERROR)
    return Link(client, writer, notifier, not can_command, is_current, peer)
