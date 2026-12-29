"""Resolve the SmartOffice receiver advertised to the connected scanner."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Collection
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from bluetooth_data_tools import parse_advertisement_data
from habluetooth import BaseHaRemoteScanner, HaScanner, HaScannerRegistrationEvent, get_manager
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth
from homeassistant.core import callback
from homeassistant.util.hass_dict import HassKey

from ..bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    RSSI_INVALIDATED,
    advertisement_time_marker,
    has_fresh_advertisement_timestamp,
    raw_has_complete_local_name_matching,
)
from ..bluetooth_transport import async_connection_paths, client_source
from ..errors import BedNotConnectedError, SmartOfficeSlotUnavailable
from ..profiles import smartoffice as app

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData
    from habluetooth import BaseHaScanner, BluetoothManager, HaScannerRegistration
    from habluetooth.wrappers import _HaWrappedBleakBackend
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .smartoffice_bluez import DeviceFields

_SPLIT_PACKET_WAIT: Final = 2.0
_RECENT_OBSERVATIONS: Final[HassKey[dict[str, _ReceiverObservations]]] = HassKey(
    "adjustable_bed_smartoffice_advertisements"
)


def _fresh(seen_at: float) -> bool:
    return 0 <= advertisement_time_marker() - seen_at <= MAX_ADVERTISEMENT_AGE_SECONDS


def _scanners(hass: HomeAssistant, address: str) -> list[BaseHaScanner]:
    try:
        return [
            sighting.scanner
            for sighting in bluetooth.async_scanner_devices_by_address(hass, address, connectable=True)
        ]
    except RuntimeError:
        return []


@dataclass(slots=True)
class _PeerObservation:
    device: BLEDevice | None = None
    cached_name: str | None = None
    cached_manufacturer: dict[int, bytes] = field(default_factory=dict)
    previous_info: bluetooth.BluetoothServiceInfoBleak | None = None
    name: str | None = None
    # Decoded fields do not identify the original Complete or Shortened AD type.
    name_complete: bool | None = None
    listened_at: float = float("-inf")
    named_at: float = float("-inf")
    manufacturer: dict[int, tuple[bytes, float]] = field(default_factory=dict)

    def record_cache(self, device: BLEDevice, advertisement: AdvertisementData, *, native: bool = False) -> None:
        self.device = device
        self.cached_name = advertisement.local_name if native else device.name
        self.cached_manufacturer = advertisement.manufacturer_data.copy()
        self.previous_info = None

    def discard_conflicting_manufacturer(self, manufacturer: dict[int, bytes]) -> None:
        self.manufacturer = {
            company: proof for company, proof in self.manufacturer.items()
            if manufacturer.get(company) == proof[0]
        }

    def reconcile(self, device: BLEDevice, advertisement: AdvertisementData, *, native: bool) -> None:
        # The cache may reveal a change while no callback was registered.
        # Only the packet or a decoded change seen in the callback can prove new bytes.
        cached_name = self.previous_info.name if self.previous_info is not None else self.cached_name
        observed_name = advertisement.local_name if native else device.name
        if (cached_name or device.address) != (observed_name or device.address):
            self.name = None
            self.manufacturer.clear()
        self.discard_conflicting_manufacturer(advertisement.manufacturer_data)

    def observe_raw(self, raw: bytes, seen_at: float, *, eligible: bool) -> None:
        packet = parse_advertisement_data((raw,))
        if packet.local_name:
            expected = packet.local_name.encode()
            complete = raw_has_complete_local_name_matching(raw, lambda value: value == expected)
            self.observe_name(packet.local_name, seen_at, eligible=eligible, complete=complete)
        if eligible:
            self.observe_manufacturer(packet.manufacturer_data, seen_at)

    def observe_decoded(
        self, name: str | None, manufacturer: dict[int, bytes], seen_at: float, *, eligible: bool, native: bool = False,
    ) -> None:
        previous = self.previous_info
        cached_name = previous.name if previous is not None else self.cached_name
        cached_manufacturer = previous.manufacturer_data if previous is not None else self.cached_manufacturer
        if native and cached_name and not name:
            # A missing Name in the native Device1 snapshot revokes the old value.
            self.name = None
            self.manufacturer.clear()
        elif name and name != cached_name:
            self.observe_name(name, seen_at, eligible=eligible)
        if eligible:
            self.observe_manufacturer({
                company: value for company, value in manufacturer.items() if cached_manufacturer.get(company) != value
            }, seen_at)

    def observe_manufacturer(self, manufacturer: dict[int, bytes], seen_at: float) -> None:
        self.manufacturer.update((company, (value, seen_at)) for company, value in manufacturer.items())

    def observe_name(self, name: str, seen_at: float, *, eligible: bool, complete: bool | None = None) -> None:
        if not complete and self.name and _fresh(self.named_at) and self.name.lower().startswith(name.lower()):
            if complete is False and self.name_complete is None:
                self.name_complete = False
            if self.name_complete is True or self.name != name or (self.name_complete is False and complete is None):
                return
        if self.name is not None and name != self.name:
            self.name = None
            self.manufacturer.clear()
        if eligible and (complete or not app.receiver_name_needs_complete_field(name)):
            self.name = name
            self.name_complete = complete
            self.named_at = seen_at

    def fresh_identity(self, *, exact_name: bool = False) -> tuple[str | None, dict[int, bytes]]:
        return (
            self.name if _fresh(self.named_at) and (not exact_name or self.name_complete is not False) else None,
            {company: value for company, (value, seen_at) in self.manufacturer.items() if _fresh(seen_at)},
        )


@dataclass(slots=True)
class _ReceiverObservations:
    address: str
    peers: dict[BaseHaScanner, _PeerObservation] = field(default_factory=dict)
    bluez_peers: dict[BaseHaScanner, _PeerObservation] = field(default_factory=dict)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    watched_at: float = field(default_factory=advertisement_time_marker)
    watchers: int = 0
    unsubscribe: Callable[[], None] | None = None

    def current(self, scanner: BaseHaScanner, *, exact_name: bool = False) -> tuple[str | None, dict[int, bytes]]:
        """Read this scanner's current identity, including recent raw packet fragments."""
        snapshot = scanner.serialize_discovered_devices()
        raw = snapshot.discovered_device_raw.get(self.address)
        decoded_native = isinstance(scanner, HaScanner) and raw is None
        # AUTO can use raw BlueZ management advertisements and still connect via
        # Bleak. The two stores need not hold the same BLEDevice object.
        found = (
            scanner.get_discovered_device_advertisement_data(self.address)
            if decoded_native else snapshot.discovered_device_advertisement_datas.get(self.address)
        )
        if found is None or found[0].address.upper() != self.address:
            raise BedNotConnectedError("smartoffice_receiver")
        device, advertisement = found
        peer = self.peers.get(scanner)
        if peer is None or peer.device is not device:
            peer = self.peers[scanner] = _PeerObservation()
            peer.record_cache(device, advertisement, native=decoded_native)
        peer.reconcile(device, advertisement, native=decoded_native)
        if advertisement.rssi <= RSSI_INVALIDATED:
            raise BedNotConnectedError("smartoffice_receiver")
        if decoded_native:
            if not _fresh(peer.listened_at):
                raise BedNotConnectedError("smartoffice_receiver")
            name, manufacturer = peer.fresh_identity(exact_name=exact_name)
            if (bluez := self.bluez_peers.get(scanner)) is not None and (bluez.device is None or bluez.device is device):
                bluez.device = device
                explicit_name, explicit_manufacturer = bluez.fresh_identity(exact_name=exact_name)
                if explicit_name and advertisement.local_name and explicit_name.lower().startswith(advertisement.local_name.lower()):
                    name = explicit_name
                manufacturer.update({
                    company: value for company, value in explicit_manufacturer.items()
                    if advertisement.manufacturer_data.get(company) == value
                })
            return name, manufacturer

        seen_at = snapshot.discovered_device_timestamps.get(self.address)
        if seen_at is None or not _fresh(seen_at):
            raise BedNotConnectedError("smartoffice_receiver")
        if raw is not None and seen_at >= peer.listened_at:
            peer.listened_at = seen_at
            peer.observe_raw(raw, seen_at, eligible=True)
        return peer.fresh_identity(exact_name=exact_name)

    def seed(self, scanner: BaseHaScanner) -> None:
        """Take the scanner's cache baseline before listening to decoded callbacks."""
        with suppress(BedNotConnectedError):
            self.current(scanner)
        peer = self.peers.setdefault(scanner, _PeerObservation())
        found = scanner.serialize_discovered_devices().discovered_device_advertisement_datas.get(self.address)
        decoded_native = isinstance(scanner, HaScanner) and found is None
        if decoded_native:
            found = scanner.get_discovered_device_advertisement_data(self.address)
        if found is None:
            if peer.device is not None:
                self.peers[scanner] = _PeerObservation()
        else:
            peer.record_cache(*found, native=decoded_native)

    def bluez_fields(self, event: DeviceFields | None) -> None:
        if event is None:
            self.bluez_peers.clear()
        else:
            scanners = [
                scanner for scanner in self.peers if isinstance(scanner, HaScanner) and scanner.adapter == event.adapter
            ]
            if len(scanners) != 1:
                return
            scanner = scanners[0]
            if event.removed:
                self.bluez_peers.pop(scanner, None)
                self.peers[scanner] = _PeerObservation()
            else:
                bluez = self.bluez_peers.setdefault(scanner, _PeerObservation())
                fallback = self.peers[scanner]
                fields = event.changed
                name = fields["Name"].value if "Name" in fields else None
                manufacturer = fields["ManufacturerData"].value if "ManufacturerData" in fields else None
                rssi = fields["RSSI"].value if "RSSI" in fields else None
                seen_at = advertisement_time_marker()
                eligible = rssi is None or rssi > RSSI_INVALIDATED
                if "Name" in event.invalidated:
                    bluez.name = fallback.name = None
                if name and name.upper() != self.address:
                    bluez.observe_name(name, seen_at, eligible=eligible)
                    if fallback.name and not fallback.name.lower().startswith(name.lower()):
                        fallback.name = None
                        fallback.manufacturer.clear()
                if manufacturer is not None or "ManufacturerData" in event.invalidated:
                    values = {company: value.value for company, value in (manufacturer or {}).items()}
                    bluez.discard_conflicting_manufacturer(values)
                    fallback.discard_conflicting_manufacturer(values)
                    if eligible:
                        bluez.observe_manufacturer(values, seen_at)
        self.changed.set()


def observe_receiver(hass: HomeAssistant, address: str) -> Callable[[], None]:
    """Record source-owned packets during the whole setup or connection attempt."""
    # The read-only setup probe closes its link before the new entry connects.
    # Carry those source-owned observations across the handoff, with their original timestamps.
    recent = hass.data.setdefault(_RECENT_OBSERVATIONS, {})
    for peer_address, peer in tuple(recent.items()):
        if not peer.watchers and not _fresh(peer.watched_at):
            del recent[peer_address]
    address = address.upper()
    observations = recent.setdefault(address, _ReceiverObservations(address))
    observations.watched_at = advertisement_time_marker()
    observations.watchers += 1
    bluez_unsubscribe: Callable[[], None] | None = None

    def update_bluez_watch() -> None:
        nonlocal bluez_unsubscribe
        needs_bluez = (
            sys.platform == "linux"
            and not get_manager().has_advertising_side_channel
            and any(isinstance(scanner, HaScanner) for scanner in observations.peers)
        )
        if needs_bluez and bluez_unsubscribe is None:
            from .smartoffice_bluez import watch_device_fields

            bluez_unsubscribe = watch_device_fields(hass, address, observations.bluez_fields)
        elif not needs_bluez and bluez_unsubscribe is not None:
            bluez_unsubscribe()
            bluez_unsubscribe = None
            observations.bluez_peers.clear()

    def release_bluez() -> None:
        if bluez_unsubscribe is not None:
            bluez_unsubscribe()

    @callback
    def receive(info: bluetooth.BluetoothServiceInfoBleak) -> None:
        if (
            info.address.upper() != observations.address
            or not info.connectable
            or info.device.address.upper() != observations.address
        ):
            return
        scanner = bluetooth.async_scanner_by_source(hass, info.source)
        if scanner is None or not scanner.connectable:
            return
        native = isinstance(scanner, HaScanner)
        raw = info.raw
        decoded_native = native and raw is None
        advertisement = None
        if not (native and raw is not None):
            found = scanner.get_discovered_device_advertisement_data(observations.address)
            if found is None or found[0] is not info.device:
                return
            if decoded_native:
                advertisement = found[1]
        peer = observations.peers.get(scanner)
        new_device = peer is not None and peer.device is not info.device
        if peer is None or new_device:
            untracked_source = peer is None
            peer = observations.peers[scanner] = _PeerObservation(device=info.device)
            if decoded_native or untracked_source:
                # The first Bleak callback can already reflect a warm Device1
                # cache, even when Bleak has just created this BLEDevice.
                peer.record_cache(info.device, advertisement or info.advertisement, native=decoded_native)
        eligible = info.time >= peer.listened_at and has_fresh_advertisement_timestamp(info)
        if eligible:
            peer.listened_at = info.time
        peer.discard_conflicting_manufacturer(info.manufacturer_data)
        if raw is not None:
            peer.observe_raw(raw, info.time, eligible=eligible)
        elif advertisement is not None:
            # BlueZ passes all cached Device1 properties after even an RSSI-only
            # update. Use differences in Bleak's own record, before HA's merge.
            peer.observe_decoded(
                advertisement.local_name, advertisement.manufacturer_data, info.time, eligible=eligible, native=True,
            )
            peer.record_cache(info.device, advertisement, native=True)
        elif isinstance(scanner, BaseHaRemoteScanner):
            # Record all events, including invalid signal. The manager can inject
            # a cross-scanner name after this callback, and the proxy may reuse
            # that name on its next nameless packet.
            name = info.name if info.name.upper() != observations.address else None
            peer.observe_decoded(name, info.manufacturer_data, info.time, eligible=eligible)
        if not decoded_native:
            peer.previous_info = info
        observations.changed.set()

    @callback
    def scanner_changed(registration: HaScannerRegistration) -> None:
        scanner = registration.scanner
        if registration.event is HaScannerRegistrationEvent.REMOVED:
            observations.peers.pop(scanner, None)
            observations.bluez_peers.pop(scanner, None)
        elif registration.event is HaScannerRegistrationEvent.ADDED and scanner.connectable:
            observations.seed(scanner)
        update_bluez_watch()
        observations.changed.set()

    def release() -> None:
        observations.watchers -= 1
        if not observations.watchers:
            unsubscribe, observations.unsubscribe = observations.unsubscribe, None
            if unsubscribe is not None:
                unsubscribe()

    if observations.unsubscribe is None:
        try:
            with ExitStack() as subscriptions:
                manager = get_manager()
                subscriptions.callback(manager.async_register_scanner_registration_callback(scanner_changed, None))
                scanners = {scanner for scanner in bluetooth.async_current_scanners(hass) if scanner.connectable}
                observations.peers = {scanner: peer for scanner, peer in observations.peers.items() if scanner in scanners}
                observations.bluez_peers = {scanner: peer for scanner, peer in observations.bluez_peers.items() if scanner in scanners}
                for scanner in scanners:
                    observations.seed(scanner)
                subscriptions.callback(release_bluez)
                update_bluez_watch()
                subscriptions.callback(bluetooth.async_register_advertisement_callback(hass, receive, address))
                observations.unsubscribe = subscriptions.pop_all().close
        except RuntimeError:
            # With no HA scanner registry, only direct packet evidence can be used.
            release()
            return lambda: None
        except BaseException:
            release()
            raise
    return release


def watch_entry_receiver(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: AdjustableBedCoordinator,
) -> None:
    """Keep source observations across the loaded entry's reconnects."""
    entry.async_on_unload(observe_receiver(hass, coordinator.address))


def receiver_target_is_name(address: str, variant: str, target: str) -> bool:
    return variant == app.SHARED and target.upper() != address.upper()


def require_receiver_name(
    address: str, variant: str, target: str, name: str | None, manufacturer: dict[int, bytes],
) -> app.SharedSetup | None:
    """Apply the same target and model rules before and after connecting."""
    if variant == app.SHARED:
        if not receiver_target_is_name(address, variant, target) or target == name:
            if (shared := app.shared_setup(name or "", manufacturer)) is not None:
                return shared
    elif name and app.office_model(name) == variant:
        return None
    raise BedNotConnectedError("smartoffice_receiver")


@dataclass(frozen=True, slots=True)
class SmartOfficeRoute:
    observations: _ReceiverObservations
    scanner: BaseHaScanner
    variant: str
    target: str
    rssi: int | None

    def require_device(self) -> BLEDevice:
        address = self.observations.address
        name, manufacturer = self.observations.current(
            self.scanner, exact_name=receiver_target_is_name(address, self.variant, self.target),
        )
        require_receiver_name(address, self.variant, self.target, name, manufacturer)
        found = self.scanner.get_discovered_device_advertisement_data(address)
        if found is None or found[0].address.upper() != address:
            raise BedNotConnectedError("smartoffice_receiver")
        return found[0]


class SmartOfficeBleakClient(HaBleakClientWrapper):
    """Retain HA's backend handling and use only the admitted scanner."""

    def __init__(self, device: BLEDevice, *, smartoffice_route: SmartOfficeRoute, **kwargs: Any) -> None:
        super().__init__(device, **kwargs)
        self._route = smartoffice_route

    def _async_get_best_available_backend_and_device(self, manager: BluetoothManager) -> _HaWrappedBleakBackend:
        scanner = self._route.scanner
        if manager.async_scanner_by_source(scanner.source) is not scanner or not scanner.connectable:
            raise BedNotConnectedError("smartoffice_receiver")
        device = self._route.require_device()
        if (backend := self._async_get_backend_for_ble_device(manager, scanner, device)) is not None:
            return backend
        raise SmartOfficeSlotUnavailable(scanner.source)


async def async_select_route(
    hass: HomeAssistant, address: str, variant: str, target: str, preferred: str | None,
    *, excluded: Collection[str] = (),
) -> SmartOfficeRoute | None:
    """Prefer the configured scanner among those that can prove this receiver."""
    address = address.upper()
    observations = hass.data.get(_RECENT_OBSERVATIONS, {}).get(address)
    if observations is None or observations.unsubscribe is None:
        return None
    if not async_connection_paths(hass, address):
        return None
    try:
        async with asyncio.timeout(_SPLIT_PACKET_WAIT):
            while True:
                observations.changed.clear()
                paths = sorted(async_connection_paths(hass, address), key=lambda path: path.source != preferred)
                for path in paths:
                    if not path.connectable or not path.can_connect or path.source in excluded:
                        continue
                    scanner = bluetooth.async_scanner_by_source(hass, path.source)
                    if scanner is not None and scanner.connectable:
                        route = SmartOfficeRoute(observations, scanner, variant, target, path.rssi)
                        with suppress(BedNotConnectedError):
                            route.require_device()
                            return route
                await observations.changed.wait()
    except TimeoutError:
        raise BedNotConnectedError("smartoffice_receiver") from None


def connected_identity(
    hass: HomeAssistant, address: str, client: BleakClient, *, exact_name: bool = False,
) -> tuple[str | None, dict[int, bytes]]:
    """Use the actual connection source when the Bluetooth backend identifies it."""
    address = address.upper()
    observations = hass.data.get(_RECENT_OBSERVATIONS, {}).get(address)
    if observations is None:
        observations = _ReceiverObservations(address)
    if source := client_source(client):
        scanner = bluetooth.async_scanner_by_source(hass, source)
        connected_scanner = getattr(client, "_connected_scanner", None)
        if (
            scanner is None
            or not scanner.connectable
            or (connected_scanner is not None and connected_scanner is not scanner)
        ):
            raise BedNotConnectedError("smartoffice_receiver")
        return observations.current(scanner, exact_name=exact_name)

    scanners = _scanners(hass, address)
    if len(scanners) > 1:
        raise BedNotConnectedError("smartoffice_receiver")
    if scanners:
        return observations.current(scanners[0], exact_name=exact_name)

    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    if (
        info is None
        or info.address.upper() != address
        or info.device.address.upper() != address
    ):
        raise BedNotConnectedError("smartoffice_receiver")
    if not has_fresh_advertisement_timestamp(info):
        raise BedNotConnectedError("smartoffice_receiver")
    raw = getattr(info, "raw", None)
    if isinstance(raw, bytes):
        packet = _PeerObservation()
        packet.observe_raw(raw, info.time, eligible=True)
        return packet.fresh_identity(exact_name=exact_name)
    # Without an identified scanner there is no baseline for decoded fields.
    return None, {}
