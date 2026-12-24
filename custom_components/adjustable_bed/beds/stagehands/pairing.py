"""Per-scanner pairing-mode advertisement tracking for Stagehands units."""

from __future__ import annotations

import asyncio
import math
import time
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

try:  # pragma: no cover - fallback only if bluetooth_data_tools changes
    from bluetooth_data_tools import monotonic_time_coarse as _monotonic
except ImportError:  # pragma: no cover
    _monotonic = time.monotonic

# Expire pairing-mode observations older than this so stale scanners cannot keep
# blocking or forcing bonding indefinitely.
PAIRING_OBSERVATION_TTL_S: float = 60.0

# Bounded pre-connect wait used ONLY when conflicting scanners leave the current
# pairing mode ambiguous (for example pre-watcher caches or parsed proxies).
PAIRING_CONFIRM_TIMEOUT_S: float = 2.0

_MAX_FUTURE_SKEW_S: float = 5.0


@dataclass(slots=True)
class _SourceObservation:
    """Latest 0xFFFF pairing-mode knowledge for one Bluetooth scanner source."""

    payload: bytes
    connectable: bool
    # Per-packet verified timestamp when 0xFFFF was definitely transmitted:
    # - a raw BLE AD packet containing AD type 0xFF for company ID 0xFFFF, or
    # - a live watcher callback where 0xFFFF appeared for the first time on this
    #   source (absent from pre-watcher cache) or changed from its prior payload.
    exact_seen_at: float | None
    # Latest packet timestamp when this source reported ``payload`` (may be None
    # for untimed caches such as Bleak HaScanner or pre-watcher raw name-only).
    last_seen_at: float | None
    # Local monotonic timestamp when this observation was recorded/refreshed.
    recorded_at: float
    # True once this source reported RSSI_INVALIDATED. Kept in history so a
    # carried-forward parsed packet cannot later masquerade as a first sighting.
    invalidated: bool = False


@dataclass(frozen=True, slots=True)
class _Assessment:
    mode: PairingMode | None
    ambiguous: bool


@dataclass(slots=True)
class PairingTracker:
    """Tracks per-source 0xFFFF pairing payloads before Home Assistant arbitration."""

    address: str
    by_source: dict[str, _SourceObservation] = field(default_factory=dict)
    resolved_mode: PairingMode | None = None
    resolved_at: float | None = None
    temporary: bool = False
    _waiters: list[tuple[float, asyncio.Future[PairingMode]]] = field(default_factory=list)

    @callback
    def observe_service_info(self, info: BluetoothServiceInfoBleak) -> None:
        """Record one per-packet advertisement from any scanner before arbitration."""
        if info.address.upper() != self.address:
            return
        source = _source_key(getattr(info, "source", None))
        now = _monotonic()
        if _is_invalidated_rssi(getattr(info, "rssi", None)):
            if (prev := self.by_source.get(source)) is not None:
                prev.invalidated = True
            return
        raw_attr = getattr(info, "raw", None)
        raw_bytes = bytes(raw_attr) if isinstance(raw_attr, (bytes, bytearray)) else None
        obs = _record_observation(
            self.by_source,
            source=source,
            raw=raw_bytes,
            mfg_data=getattr(info, "manufacturer_data", None),
            seen_at=_coerce_timestamp(getattr(info, "time", None)),
            connectable=bool(getattr(info, "connectable", False)),
            live=True,
            now=now,
        )
        if obs is not None and obs.exact_seen_at is not None and self._waiters:
            mode = codec.parse_pairing_mode(obs.payload)
            for confirm_since, future in list(self._waiters):
                if not future.done() and obs.exact_seen_at >= confirm_since:
                    future.set_result(mode)

    def seed_from_cache(self, hass: HomeAssistant) -> None:
        """Seed per-source observations from HA's current scanner and merged caches."""
        _collect_cache_observations(hass, self.address, self.by_source, now=_monotonic())

    def set_resolved_mode(self, mode: PairingMode | None, now: float) -> None:
        self.resolved_mode = mode
        self.resolved_at = now if mode is not None else None

    def consume_resolved_mode(self, now: float) -> PairingMode | None:
        mode = self.resolved_mode
        resolved_at = self.resolved_at
        self.resolved_mode = None
        self.resolved_at = None
        if mode is None or resolved_at is None:
            return None
        age = now - resolved_at
        if -_MAX_FUTURE_SKEW_S <= age <= PAIRING_OBSERVATION_TTL_S:
            return mode
        return None


_PAIRING_TRACKERS: DomainKey[dict[str, PairingTracker]] = DomainKey("stagehands_pairing_trackers")


def _source_key(source: Any) -> str:
    text = str(source or "")
    return text or "__anonymous__"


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


def _is_fresh(obs: _SourceObservation, now: float) -> bool:
    if obs.invalidated:
        return False
    ref_ts = obs.last_seen_at if obs.last_seen_at is not None else obs.exact_seen_at
    if ref_ts is not None:
        age = now - ref_ts
        return -_MAX_FUTURE_SKEW_S <= age <= PAIRING_OBSERVATION_TTL_S
    age = now - obs.recorded_at
    return -_MAX_FUTURE_SKEW_S <= age <= PAIRING_OBSERVATION_TTL_S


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


def _record_observation(
    by_source: dict[str, _SourceObservation],
    *,
    source: str,
    raw: bytes | None,
    mfg_data: Any,
    seen_at: float | None,
    connectable: bool,
    live: bool,
    now: float,
) -> _SourceObservation | None:
    """Merge one sighting into per-source state with honest per-packet provenance."""
    prev = by_source.get(source)

    if raw is not None:
        raw_payload = raw_manufacturer_data(raw, codec.MANUFACTURER_ID)
        if raw_payload is None:
            # Packet omitted 0xFFFF (for example a name-only scan response).
            # Retain any prior active observation for this source; on a
            # pre-watcher cache seed, record carried-forward 0xFFFF as untimed.
            if prev is not None and not prev.invalidated:
                return prev
            if isinstance(mfg_data, Mapping) and codec.MANUFACTURER_ID in mfg_data:
                obs = _SourceObservation(
                    payload=bytes(mfg_data[codec.MANUFACTURER_ID]),
                    connectable=connectable,
                    exact_seen_at=None,
                    last_seen_at=None,
                    recorded_at=now,
                    invalidated=False,
                )
                by_source[source] = obs
                return obs
            return None

        if seen_at is None:
            if prev is None or prev.invalidated:
                obs = _SourceObservation(
                    payload=raw_payload,
                    connectable=connectable,
                    exact_seen_at=None,
                    last_seen_at=None,
                    recorded_at=now,
                    invalidated=False,
                )
                by_source[source] = obs
                return obs
            return prev

        if (
            prev is None
            or prev.invalidated
            or prev.exact_seen_at is None
            or (seen_at, connectable) >= (prev.exact_seen_at, prev.connectable)
        ):
            new_last = (
                seen_at
                if (
                    prev is None
                    or prev.invalidated
                    or prev.payload != raw_payload
                    or prev.last_seen_at is None
                )
                else max(seen_at, prev.last_seen_at)
            )
            obs = _SourceObservation(
                payload=raw_payload,
                connectable=connectable,
                exact_seen_at=seen_at,
                last_seen_at=new_last,
                recorded_at=now,
                invalidated=False,
            )
            by_source[source] = obs
            return obs
        return prev

    if not isinstance(mfg_data, Mapping) or codec.MANUFACTURER_ID not in mfg_data:
        return None
    payload = bytes(mfg_data[codec.MANUFACTURER_ID])

    if live:
        if prev is None or prev.payload != payload:
            # First live sighting on a source absent from pre-watcher cache, or
            # a value change on an existing source: cannot be carry-forward.
            obs = _SourceObservation(
                payload=payload,
                connectable=connectable,
                exact_seen_at=seen_at,
                last_seen_at=seen_at,
                recorded_at=now,
                invalidated=False,
            )
            by_source[source] = obs
            return obs

        # Same payload on a parsed (raw=None) source: may be a genuine repeat or
        # a name-only carry-forward. Keep exact_seen_at unchanged while updating
        # last_seen_at so ambiguity against another scanner stays visible.
        new_last = prev.last_seen_at
        if seen_at is not None and (new_last is None or seen_at > new_last):
            new_last = seen_at
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable or prev.connectable,
            exact_seen_at=prev.exact_seen_at,
            last_seen_at=new_last,
            recorded_at=now,
            invalidated=False,
        )
        by_source[source] = obs
        return obs

    # Cache seed / cache fold for a parsed (raw=None) source.
    if prev is None or prev.invalidated:
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable,
            exact_seen_at=None,
            last_seen_at=seen_at,
            recorded_at=now,
            invalidated=False,
        )
        by_source[source] = obs
        return obs

    if prev.payload == payload:
        new_last = prev.last_seen_at
        if seen_at is not None and (new_last is None or seen_at > new_last):
            new_last = seen_at
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable or prev.connectable,
            exact_seen_at=prev.exact_seen_at,
            last_seen_at=new_last,
            recorded_at=prev.recorded_at,
            invalidated=False,
        )
        by_source[source] = obs
        return obs

    if (
        prev.exact_seen_at is None
        and seen_at is not None
        and (
            prev.last_seen_at is None
            or (seen_at, connectable) > (prev.last_seen_at, prev.connectable)
        )
    ):
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable,
            exact_seen_at=None,
            last_seen_at=seen_at,
            recorded_at=now,
            invalidated=False,
        )
        by_source[source] = obs
        return obs
    return prev


def _collect_cache_observations(
    hass: HomeAssistant,
    address: str,
    by_source: dict[str, _SourceObservation],
    *,
    now: float,
) -> bool:
    """Fold HA's per-scanner and merged caches into ``by_source``."""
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
            _record_observation(
                by_source,
                source=_source_key(getattr(scanner, "source", None)),
                raw=raw_bytes,
                mfg_data=getattr(adv, "manufacturer_data", None),
                seen_at=seen_at,
                connectable=bool(getattr(scanner, "connectable", False)),
                live=False,
                now=now,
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
            _record_observation(
                by_source,
                source=_source_key(getattr(info, "source", None)),
                raw=raw_bytes,
                mfg_data=getattr(info, "manufacturer_data", None),
                seen_at=_coerce_timestamp(getattr(info, "time", None)),
                connectable=connectable,
                live=False,
                now=now,
            )

    return saw_live_info


def _evaluate(by_source: Mapping[str, _SourceObservation], now: float) -> _Assessment:
    """Return a decided pairing mode, or mark conflicting unverified sources ambiguous."""
    fresh = [obs for obs in by_source.values() if _is_fresh(obs, now)]
    if not fresh:
        return _Assessment(mode=None, ambiguous=False)

    modes = {codec.parse_pairing_mode(obs.payload) for obs in fresh}
    if len(modes) == 1:
        return _Assessment(mode=next(iter(modes)), ambiguous=False)

    exact_fresh = [obs for obs in fresh if obs.exact_seen_at is not None]
    if exact_fresh:
        best = max(
            exact_fresh,
            key=lambda obs: (
                obs.exact_seen_at if obs.exact_seen_at is not None else float("-inf"),
                obs.connectable,
            ),
        )
        best_mode = codec.parse_pairing_mode(best.payload)
        best_time = best.exact_seen_at
        assert best_time is not None
        disagreeing = [
            obs for obs in fresh if codec.parse_pairing_mode(obs.payload) is not best_mode
        ]
        if all(
            other.last_seen_at is not None and other.last_seen_at < best_time
            for other in disagreeing
        ):
            return _Assessment(mode=best_mode, ambiguous=False)

    return _Assessment(mode=None, ambiguous=True)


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


async def async_confirm_pairing_mode(
    hass: HomeAssistant, coordinator: AdjustableBedCoordinator
) -> None:
    """Resolve pairing mode before connecting, waiting only when sources conflict."""
    address = coordinator.address.upper()
    trackers = domain_registry(hass, _PAIRING_TRACKERS, dict)
    tracker = trackers.get(address)
    temporary_unsub: Callable[[], None] | None = None
    temporary_tracker = False
    now = _monotonic()

    if tracker is None or tracker.temporary:
        tracker = PairingTracker(address, temporary=True)
        tracker.seed_from_cache(hass)
        trackers[address] = tracker
        temporary_tracker = True

    tracker.set_resolved_mode(None, now)
    working = dict(tracker.by_source)
    saw_live_info = bool(working)
    if _collect_cache_observations(hass, address, working, now=now):
        saw_live_info = True

    assessment = _evaluate(working, now)
    if not assessment.ambiguous:
        if assessment.mode is not None:
            tracker.set_resolved_mode(assessment.mode, now)
        elif saw_live_info:
            tracker.set_resolved_mode(PairingMode.LEGACY, now)
        return

    # Scanners disagree without verified per-packet ordering: wait briefly for a
    # fresh raw 0xFFFF packet or live value transition before deciding to bond.
    if temporary_tracker:
        with suppress(Exception):
            temporary_unsub = bluetooth.async_register_advertisement_callback(
                hass, tracker.observe_service_info, address
            )
    loop = asyncio.get_running_loop()
    future: asyncio.Future[PairingMode] = loop.create_future()
    waiter = (now, future)
    tracker._waiters.append(waiter)
    try:
        async with asyncio.timeout(PAIRING_CONFIRM_TIMEOUT_S):
            confirmed = await future
        tracker.set_resolved_mode(confirmed, _monotonic())
    except TimeoutError:
        # Never request a bond on unconfirmed ambiguous merged advertisements.
        tracker.set_resolved_mode(PairingMode.LOCKED, _monotonic())
    finally:
        with suppress(ValueError):
            tracker._waiters.remove(waiter)
        if temporary_unsub is not None:
            temporary_unsub()
        if temporary_tracker and trackers.get(address) is tracker and tracker.resolved_mode is None:
            trackers.pop(address, None)


def read_pairing_mode(
    coordinator: AdjustableBedCoordinator,
    fallback_manufacturer_data: Mapping[int, bytes] | None = None,
) -> PairingMode:
    """Return the verified 0xFFFF pairing mode across all scanners."""
    address = coordinator.address.upper()
    now = _monotonic()
    by_source: dict[str, _SourceObservation] = {}
    saw_live_info = False

    trackers = domain_value(coordinator.hass, _PAIRING_TRACKERS)
    if trackers is not None and (tracker := trackers.get(address)) is not None:
        resolved = tracker.consume_resolved_mode(now)
        if tracker.temporary:
            trackers.pop(address, None)
        if resolved is not None:
            return resolved
        by_source.update(tracker.by_source)
        saw_live_info = bool(by_source)

    if _collect_cache_observations(coordinator.hass, address, by_source, now=now):
        saw_live_info = True

    assessment = _evaluate(by_source, now)
    if assessment.ambiguous:
        return PairingMode.LOCKED
    if assessment.mode is not None:
        return assessment.mode

    if not saw_live_info and fallback_manufacturer_data is not None:
        raw = fallback_manufacturer_data.get(codec.MANUFACTURER_ID)
        if raw is not None:
            return codec.parse_pairing_mode(bytes(raw))
    return PairingMode.LEGACY
