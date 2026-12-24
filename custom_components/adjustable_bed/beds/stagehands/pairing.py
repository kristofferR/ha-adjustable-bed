"""Per-scanner pairing-mode advertisement tracking for Stagehands units."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant, callback

from ...bluetooth_freshness import RSSI_INVALIDATED
from ...codec import stagehands as codec
from ...codec.stagehands import PairingMode
from ...runtime_data import DomainKey, domain_registry, domain_value

if TYPE_CHECKING:
    from habluetooth import BluetoothServiceInfoBleak
    from homeassistant.config_entries import ConfigEntry

    from ...coordinator import AdjustableBedCoordinator


@dataclass(slots=True)
class _SourceObservation:
    """Latest verified 0xFFFF pairing payload heard by one Bluetooth scanner."""

    seen_at: float
    connectable: bool
    payload: bytes


@dataclass(slots=True)
class PairingTracker:
    """Tracks per-source 0xFFFF pairing payloads before Home Assistant arbitration."""

    address: str
    by_source: dict[str, _SourceObservation] = field(default_factory=dict)
    untimed: list[tuple[bool, bytes]] = field(default_factory=list)

    @callback
    def observe_service_info(self, info: BluetoothServiceInfoBleak) -> None:
        """Record one per-packet advertisement from any scanner before arbitration."""
        if info.address.upper() != self.address:
            return
        if _is_invalidated_rssi(getattr(info, "rssi", None)):
            return
        raw_attr = getattr(info, "raw", None)
        raw_bytes = bytes(raw_attr) if isinstance(raw_attr, (bytes, bytearray)) else None
        _merge_observation(
            self.by_source,
            self.untimed,
            source=str(getattr(info, "source", "") or ""),
            raw=raw_bytes,
            mfg_data=getattr(info, "manufacturer_data", None),
            seen_at=_coerce_timestamp(getattr(info, "time", None)),
            connectable=bool(getattr(info, "connectable", False)),
        )

    def seed_from_cache(self, hass: HomeAssistant) -> None:
        """Seed per-source observations from HA's current scanner and merged caches."""
        _collect_cache_observations(hass, self.address, self.by_source, self.untimed)


_PAIRING_TRACKERS: DomainKey[dict[str, PairingTracker]] = DomainKey("stagehands_pairing_trackers")


def _coerce_timestamp(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if math.isfinite(val):
            return val
    return None


def _is_invalidated_rssi(rssi: Any) -> bool:
    return (
        isinstance(rssi, (int, float))
        and not isinstance(rssi, bool)
        and rssi <= RSSI_INVALIDATED
    )


def raw_manufacturer_data(raw: bytes, company_id: int) -> bytes | None:
    """Return manufacturer payload for ``company_id`` from one raw BLE AD packet."""
    offset = 0
    total = len(raw)
    matched: bytes | None = None
    while offset < total:
        length = raw[offset]
        if length == 0:
            break
        end = offset + 1 + length
        if end > total:
            return None
        if raw[offset + 1] == 0xFF and length >= 3:
            cid = int.from_bytes(raw[offset + 2 : offset + 4], "little")
            if cid == company_id:
                matched = raw[offset + 4 : end]
        offset = end
    return matched


def _scanner_raw_and_timestamp(
    scanner: Any, address: str, ble_address: str | None
) -> tuple[bytes | None, float | None]:
    raw_map: Any = None
    timestamps = getattr(scanner, "discovered_device_timestamps", None)
    serializer = getattr(scanner, "serialize_discovered_devices", None)
    if callable(serializer):
        with suppress(Exception):
            snapshot = serializer()
            raw_map = getattr(snapshot, "discovered_device_raw", None)
            if not isinstance(timestamps, Mapping):
                timestamps = getattr(snapshot, "discovered_device_timestamps", None)
    keys = (address, address.upper(), ble_address)
    raw_bytes: bytes | None = None
    if isinstance(raw_map, Mapping):
        for key in keys:
            if key and key in raw_map:
                candidate = raw_map[key]
                if isinstance(candidate, (bytes, bytearray)):
                    raw_bytes = bytes(candidate)
                break
    seen_at: float | None = None
    if isinstance(timestamps, Mapping):
        for key in keys:
            if key and key in timestamps:
                seen_at = _coerce_timestamp(timestamps[key])
                break
    return raw_bytes, seen_at


def _merge_observation(
    by_source: dict[str, _SourceObservation],
    untimed: list[tuple[bool, bytes]],
    *,
    source: str,
    raw: bytes | None,
    mfg_data: Any,
    seen_at: float | None,
    connectable: bool,
) -> None:
    """Merge one sighting into per-source state without promoting carry-forward timestamps."""
    if raw is not None:
        raw_payload = raw_manufacturer_data(raw, codec.MANUFACTURER_ID)
        if raw_payload is None:
            # Packet omitted 0xFFFF (e.g. name-only scan response); retain any
            # earlier timed observation for this source and keep carried-forward
            # manufacturer data only as an untimed fallback.
            if (
                source not in by_source
                and isinstance(mfg_data, Mapping)
                and codec.MANUFACTURER_ID in mfg_data
            ):
                untimed.append((connectable, bytes(mfg_data[codec.MANUFACTURER_ID])))
            return
        if seen_at is None:
            untimed.append((connectable, raw_payload))
            return
        prev = by_source.get(source)
        if prev is None or (seen_at, connectable) >= (prev.seen_at, prev.connectable):
            by_source[source] = _SourceObservation(seen_at, connectable, raw_payload)
        return

    if not isinstance(mfg_data, Mapping) or codec.MANUFACTURER_ID not in mfg_data:
        return
    payload = bytes(mfg_data[codec.MANUFACTURER_ID])
    if seen_at is None:
        untimed.append((connectable, payload))
        return
    prev = by_source.get(source)
    if prev is not None and prev.payload == payload:
        # Parsed advertisements without raw bytes can carry forward the previous
        # 0xFFFF value on later name-only packets; preserve its observation time.
        if connectable and not prev.connectable:
            by_source[source] = _SourceObservation(prev.seen_at, True, prev.payload)
        return
    if prev is None or (seen_at, connectable) > (prev.seen_at, prev.connectable):
        by_source[source] = _SourceObservation(seen_at, connectable, payload)


def _collect_cache_observations(
    hass: HomeAssistant,
    address: str,
    by_source: dict[str, _SourceObservation],
    untimed: list[tuple[bool, bytes]],
) -> bool:
    """Fold HA's per-scanner and merged caches into ``by_source`` / ``untimed``."""
    saw_live_info = False
    with suppress(Exception):
        sightings = bluetooth.async_scanner_devices_by_address(
            hass, address, connectable=False
        )
        for sighting in sightings:
            adv = getattr(sighting, "advertisement", None)
            if adv is None or _is_invalidated_rssi(getattr(adv, "rssi", None)):
                continue
            saw_live_info = True
            scanner = getattr(sighting, "scanner", None)
            ble_dev = getattr(sighting, "ble_device", None)
            raw_bytes, seen_at = _scanner_raw_and_timestamp(
                scanner, address, getattr(ble_dev, "address", None)
            )
            _merge_observation(
                by_source,
                untimed,
                source=str(getattr(scanner, "source", "") or ""),
                raw=raw_bytes,
                mfg_data=getattr(adv, "manufacturer_data", None),
                seen_at=seen_at,
                connectable=bool(getattr(scanner, "connectable", False)),
            )

    with suppress(Exception):
        for connectable in (True, False):
            info = bluetooth.async_last_service_info(
                hass, address, connectable=connectable
            )
            if info is None or _is_invalidated_rssi(getattr(info, "rssi", None)):
                continue
            saw_live_info = True
            raw_attr = getattr(info, "raw", None)
            raw_bytes = bytes(raw_attr) if isinstance(raw_attr, (bytes, bytearray)) else None
            _merge_observation(
                by_source,
                untimed,
                source=str(getattr(info, "source", "") or ""),
                raw=raw_bytes,
                mfg_data=getattr(info, "manufacturer_data", None),
                seen_at=_coerce_timestamp(getattr(info, "time", None)),
                connectable=connectable,
            )

    return saw_live_info


def watch_pairing_mode(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: AdjustableBedCoordinator
) -> None:
    """Subscribe to per-packet advertisements for one Stagehands entry."""
    address = coordinator.address.upper()
    trackers = domain_registry(hass, _PAIRING_TRACKERS, dict)
    tracker = PairingTracker(address)
    trackers[address] = tracker
    tracker.seed_from_cache(hass)

    unsubscribe: Callable[[], None] | None = None
    with suppress(Exception):
        unsubscribe = bluetooth.async_register_advertisement_callback(
            hass, tracker.observe_service_info, address
        )

    def _cleanup() -> None:
        if unsubscribe is not None:
            unsubscribe()
        current = domain_value(hass, _PAIRING_TRACKERS)
        if current is not None and current.get(address) is tracker:
            current.pop(address, None)

    entry.async_on_unload(_cleanup)


def read_pairing_mode(
    coordinator: AdjustableBedCoordinator,
    fallback_manufacturer_data: Mapping[int, bytes] | None = None,
) -> PairingMode:
    """Return the newest verified 0xFFFF pairing mode across all scanners."""
    address = coordinator.address.upper()
    by_source: dict[str, _SourceObservation] = {}
    untimed: list[tuple[bool, bytes]] = []
    saw_live_info = False

    trackers = domain_value(coordinator.hass, _PAIRING_TRACKERS)
    if trackers is not None and (tracker := trackers.get(address)) is not None:
        by_source.update(tracker.by_source)
        untimed.extend(tracker.untimed)
        saw_live_info = bool(by_source or untimed)

    if _collect_cache_observations(coordinator.hass, address, by_source, untimed):
        saw_live_info = True

    if by_source:
        newest = max(
            by_source.values(),
            key=lambda obs: (obs.seen_at, obs.connectable),
        )
        return codec.parse_pairing_mode(newest.payload)

    if untimed:
        best = max(untimed, key=lambda item: item[0])
        return codec.parse_pairing_mode(best[1])

    if not saw_live_info and fallback_manufacturer_data is not None:
        raw = fallback_manufacturer_data.get(codec.MANUFACTURER_ID)
        if raw is not None:
            return codec.parse_pairing_mode(bytes(raw))
    return PairingMode.LEGACY
