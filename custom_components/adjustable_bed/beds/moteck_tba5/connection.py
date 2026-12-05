"""Route TBA5 connections through eligible BlueZ adapters and ESPHome proxies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

from bleak_retry_connector import (
    BleakOutOfConnectionSlotsError,
    device_source,
    path_from_ble_device,
)
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth

from ...bluetooth_freshness import AdvertisementEvidence, FreshnessStatus, async_check_advertisement
from ...bluetooth_transport import (
    TransportClass,
    async_path_for_source,
    classify_scanner,
    is_esphome_proxy_path,
)
from ...errors import BedNotConnectedError
from ...validators import is_valid_mac_address

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice
    from habluetooth import BaseHaScanner
    from habluetooth.manager import BluetoothManager
    from habluetooth.wrappers import _HaWrappedBleakBackend
    from homeassistant.core import HomeAssistant

_UNUSABLE_ADDRESSES = {"00:00:00:00:00:00", "02:00:00:00:00:00", "FF:FF:FF:FF:FF:FF"}


def usable_adapter_address(source: str, address: str) -> bool:
    return (
        is_valid_mac_address(source)
        and source.upper() not in _UNUSABLE_ADDRESSES
        and source.casefold() != address.casefold()
    )


@dataclass(frozen=True, slots=True)
class _Candidate:
    scanner: BaseHaScanner
    device: BLEDevice
    evidence: AdvertisementEvidence


@dataclass(frozen=True, slots=True)
class MoteckTba5Routing:
    """The same eligible set for setup's discovery and the actual connect."""

    hass: HomeAssistant
    address: str
    preferred_adapter: str | None
    excluded: frozenset[str] = frozenset()

    def candidates(self) -> list[_Candidate]:
        candidates = []
        address = self.address.upper()
        for sighting in bluetooth.async_scanner_devices_by_address(self.hass, address, connectable=True):
            scanner, device = sighting.scanner, sighting.ble_device
            source = scanner.source
            adapter = scanner.adapter
            path = path_from_ble_device(device)
            if (
                source in self.excluded
                or not scanner.connectable
                or not usable_adapter_address(source, address)
                or bluetooth.async_scanner_by_source(self.hass, source) is not scanner
                or device.address.upper() != address
            ):
                continue
            local_bluez = (
                classify_scanner(scanner) is TransportClass.LOCAL
                and not device_source(device)
                and adapter
                and isinstance(path, str)
                and path.startswith(f"/org/bluez/{adapter}/dev_")
            )
            proxy = (
                device_source(device) == source
                and is_esphome_proxy_path(async_path_for_source(self.hass, source))
            )
            if not (local_bluez or proxy):
                continue
            evidence = async_check_advertisement(
                self.hass, address, source=source, connectable_only=True,
            )
            if evidence.is_fresh:
                candidates.append(_Candidate(scanner, device, evidence))
        preferred = (self.preferred_adapter or "").casefold()
        return sorted(candidates, key=lambda candidate: (
            candidate.scanner.source.casefold() != preferred,
            -(candidate.evidence.rssi if candidate.evidence.rssi is not None else -127),
            candidate.scanner.source,
        ))

    def gate(self) -> tuple[AdvertisementEvidence, BLEDevice | None]:
        candidates = self.candidates()
        if candidates:
            return candidates[0].evidence, candidates[0].device
        return AdvertisementEvidence(FreshnessStatus.MISSING), None


class MoteckTba5ConnectOptions(TypedDict, total=False):
    tba5_routing: MoteckTba5Routing


class MoteckTba5BleakClient(HaBleakClientWrapper):
    """Use HA's slot and backend handling on eligible BlueZ and ESPHome paths."""

    def __init__(self, device: BLEDevice, *, tba5_routing: MoteckTba5Routing, **kwargs: Any) -> None:
        if device.address.casefold() != tba5_routing.address.casefold():
            raise BedNotConnectedError("moteck_tba5_endpoint")
        super().__init__(device, **kwargs)
        self._routing = tba5_routing

    def _async_get_best_available_backend_and_device(
        self, manager: BluetoothManager,
    ) -> _HaWrappedBleakBackend:
        candidates = self._routing.candidates()
        if not candidates:
            raise BedNotConnectedError("moteck_tba5_adapter")
        for candidate in candidates:
            scanner = candidate.scanner
            if manager.async_scanner_by_source(scanner.source) is scanner:
                if backend := self._async_get_backend_for_ble_device(manager, scanner, candidate.device):
                    return backend
        raise BleakOutOfConnectionSlotsError("No connection slot on an eligible MOTECK TBA5 adapter")
