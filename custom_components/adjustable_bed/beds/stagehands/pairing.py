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
    # - a raw BLE AD packet containing AD type 0xFF for company ID 0xFFFF,
    # - a live callback from a local Bleak HaScanner carrying 0xFFFF, or
    # - a live watcher callback on a parsed remote scanner where 0xFFFF
    #   appeared for the first time (absent from cache) or changed payload.
    exact_seen_at: float | None
    # Timestamp of the pairing-mode evidence itself (used to expire
    # PAIRING_ACTIVE). Never bumped by same-payload parsed remote repeats.
    mode_seen_at: float | None
    # Local monotonic timestamp when mode evidence was recorded/changed
    # (fallback TTL anchor only when mode_seen_at is None).
    mode_recorded_at: float
    # Latest packet timestamp when this source reported ``payload`` (may be None
    # for untimed caches such as Bleak HaScanner or pre-watcher raw name-only).
    last_seen_at: float | None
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
    hass: HomeAssistant | None = None
    by_source: dict[str, _SourceObservation] = field(default_factory=dict)
    resolved_mode: PairingMode | None = None
    resolved_at: float | None = None
    resolved_source: str | None = None
    temporary: bool = False
    _waiters: list[tuple[float, asyncio.Future[tuple[PairingMode, str, float]]]] = field(
        default_factory=list
    )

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
        local_bleak = raw_bytes is None and _is_local_bleak_source(self.hass, source)
        obs = _record_observation(
            self.by_source,
            source=source,
            raw=raw_bytes,
            mfg_data=getattr(info, "manufacturer_data", None),
            seen_at=_coerce_timestamp(getattr(info, "time", None)),
            connectable=bool(getattr(info, "connectable", False)),
            live=True,
            local_bleak=local_bleak,
            now=now,
        )
        if obs is None:
            return
        mode = codec.parse_pairing_mode(obs.payload)
        if (
            self.resolved_mode is not None
            and obs.exact_seen_at is not None
            and mode is not self.resolved_mode
            and (self.resolved_at is None or obs.exact_seen_at >= self.resolved_at)
        ):
            self.set_resolved_mode(None, None)
        if obs.exact_seen_at is not None and self._waiters:
            for confirm_since, future in list(self._waiters):
                if not future.done() and obs.exact_seen_at >= confirm_since:
                    future.set_result((mode, source, obs.exact_seen_at))

    def seed_from_cache(self, hass: HomeAssistant) -> None:
        """Seed per-source observations from HA's current scanner and merged caches."""
        _collect_cache_observations(hass, self.address, self.by_source, now=_monotonic())

    def set_resolved_mode(
        self,
        mode: PairingMode | None,
        resolved_at: float | None,
        *,
        source: str | None = None,
    ) -> None:
        if mode is None or resolved_at is None:
            self.resolved_mode = None
            self.resolved_at = None
            self.resolved_source = None
            return
        self.resolved_mode = mode
        self.resolved_at = resolved_at
        self.resolved_source = source

    def consume_resolved_mode(self, now: float) -> tuple[PairingMode, float, str | None] | None:
        mode = self.resolved_mode
        resolved_at = self.resolved_at
        resolved_source = self.resolved_source
        self.set_resolved_mode(None, None)
        if mode is None or resolved_at is None:
            return None
        if _within_ttl(resolved_at, now):
            return (mode, resolved_at, resolved_source)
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


def _is_local_bleak_source(hass: HomeAssistant | None, source: str) -> bool:
    """Return True when ``source`` is a local Bleak HaScanner (no habluetooth merge)."""
    if hass is None:
        return False
    with suppress(Exception):
        scanner = bluetooth.async_scanner_by_source(hass, source)
        if scanner is not None:
            from habluetooth import HaScanner

            return isinstance(scanner, HaScanner)
    return False


def _within_ttl(ts: float, now: float) -> bool:
    age = now - ts
    return -_MAX_FUTURE_SKEW_S <= age <= PAIRING_OBSERVATION_TTL_S


def _has_fresh_mode_evidence(obs: _SourceObservation, now: float) -> bool:
    """Return True when pairing-mode evidence itself is within the TTL."""
    if obs.invalidated:
        return False
    ref_ts = obs.exact_seen_at if obs.exact_seen_at is not None else obs.mode_seen_at
    if ref_ts is not None:
        return _within_ttl(ref_ts, now)
    return _within_ttl(obs.mode_recorded_at, now)


def _is_recently_heard(obs: _SourceObservation, now: float) -> bool:
    """Return True when either mode evidence or latest packet from ``obs`` is within TTL."""
    if obs.invalidated:
        return False
    if _has_fresh_mode_evidence(obs, now):
        return True
    return obs.last_seen_at is not None and _within_ttl(obs.last_seen_at, now)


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
    local_bleak: bool = False,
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
            if (
                not live
                and prev is None
                and isinstance(mfg_data, Mapping)
                and codec.MANUFACTURER_ID in mfg_data
            ):
                obs = _SourceObservation(
                    payload=bytes(mfg_data[codec.MANUFACTURER_ID]),
                    connectable=connectable,
                    exact_seen_at=None,
                    mode_seen_at=None,
                    mode_recorded_at=now,
                    last_seen_at=None,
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
                    mode_seen_at=None,
                    mode_recorded_at=now,
                    last_seen_at=None,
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
                mode_seen_at=seen_at,
                mode_recorded_at=now,
                last_seen_at=new_last,
                invalidated=False,
            )
            by_source[source] = obs
            return obs
        return prev

    if not isinstance(mfg_data, Mapping) or codec.MANUFACTURER_ID not in mfg_data:
        return None
    payload = bytes(mfg_data[codec.MANUFACTURER_ID])

    if live:
        if local_bleak:
            # Local Bleak HaScanner passes AdvertisementData directly without
            # habluetooth's BaseHaRemoteScanner dict carry-forward and never
            # supplies raw AD bytes or cache timestamps.
            ts = seen_at if seen_at is not None else now
            if (
                prev is None
                or prev.invalidated
                or prev.exact_seen_at is None
                or (ts, connectable) >= (prev.exact_seen_at, prev.connectable)
            ):
                new_last = (
                    ts
                    if (
                        prev is None
                        or prev.invalidated
                        or prev.payload != payload
                        or prev.last_seen_at is None
                    )
                    else max(ts, prev.last_seen_at)
                )
                obs = _SourceObservation(
                    payload=payload,
                    connectable=connectable,
                    exact_seen_at=ts,
                    mode_seen_at=ts,
                    mode_recorded_at=now,
                    last_seen_at=new_last,
                    invalidated=False,
                )
                by_source[source] = obs
                return obs
            return prev

        if prev is None or prev.payload != payload:
            # First live sighting on a parsed source absent from pre-watcher
            # cache, or a value change on an existing source: cannot be carry-forward.
            obs = _SourceObservation(
                payload=payload,
                connectable=connectable,
                exact_seen_at=seen_at,
                mode_seen_at=seen_at,
                mode_recorded_at=now,
                last_seen_at=seen_at,
                invalidated=False,
            )
            by_source[source] = obs
            return obs

        # Same payload on a parsed remote (raw=None) source: may be a genuine
        # repeat or a name-only carry-forward. Keep exact_seen_at, mode_seen_at,
        # and mode_recorded_at unchanged (so expired PAIRING_ACTIVE cannot be
        # revived by a name-only update) while advancing last_seen_at so live
        # LOCKED repeats stay visible against conflicting scanners.
        new_last = prev.last_seen_at
        if seen_at is not None and (new_last is None or seen_at > new_last):
            new_last = seen_at
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable or prev.connectable,
            exact_seen_at=prev.exact_seen_at,
            mode_seen_at=prev.mode_seen_at,
            mode_recorded_at=prev.mode_recorded_at,
            last_seen_at=new_last,
            invalidated=False,
        )
        by_source[source] = obs
        return obs

    # Cache seed / cache fold for a parsed or local (raw=None) source.
    if prev is None or prev.invalidated:
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable,
            exact_seen_at=None,
            mode_seen_at=seen_at,
            mode_recorded_at=now,
            last_seen_at=seen_at,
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
            mode_seen_at=prev.mode_seen_at,
            mode_recorded_at=prev.mode_recorded_at,
            last_seen_at=new_last,
            invalidated=False,
        )
        by_source[source] = obs
        return obs

    if prev.exact_seen_at is not None:
        if seen_at is not None and seen_at > prev.exact_seen_at:
            obs = _SourceObservation(
                payload=payload,
                connectable=connectable,
                exact_seen_at=seen_at,
                mode_seen_at=seen_at,
                mode_recorded_at=now,
                last_seen_at=seen_at,
                invalidated=False,
            )
            by_source[source] = obs
            return obs
        return prev

    if seen_at is not None and (
        prev.last_seen_at is None
        or (seen_at, connectable) > (prev.last_seen_at, prev.connectable)
    ):
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable,
            exact_seen_at=None,
            mode_seen_at=seen_at,
            mode_recorded_at=now,
            last_seen_at=seen_at,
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
    recent = [obs for obs in by_source.values() if _is_recently_heard(obs, now)]
    if not recent:
        return _Assessment(mode=None, ambiguous=False)

    # PAIRING_ACTIVE requires fresh mode evidence; a name-only carry-forward on a
    # parsed scanner cannot revive expired PAIRING_ACTIVE to trigger bonding.
    effective = [
        obs
        for obs in recent
        if codec.parse_pairing_mode(obs.payload) is not PairingMode.PAIRING_ACTIVE
        or _has_fresh_mode_evidence(obs, now)
    ]
    if not effective:
        return _Assessment(mode=PairingMode.LOCKED, ambiguous=False)

    modes = {codec.parse_pairing_mode(obs.payload) for obs in effective}
    if len(modes) == 1:
        return _Assessment(mode=next(iter(modes)), ambiguous=False)

    exact_fresh = [
        obs
        for obs in effective
        if obs.exact_seen_at is not None and _has_fresh_mode_evidence(obs, now)
    ]
    if exact_fresh:
        best_time = max(
            obs.exact_seen_at for obs in exact_fresh if obs.exact_seen_at is not None
        )
        best_modes = {
            codec.parse_pairing_mode(obs.payload)
            for obs in exact_fresh
            if obs.exact_seen_at == best_time
        }
        if len(best_modes) == 1:
            best_mode = next(iter(best_modes))
            disagreeing = [
                obs
                for obs in effective
                if codec.parse_pairing_mode(obs.payload) is not best_mode
            ]
            if all(
                other.last_seen_at is not None and other.last_seen_at < best_time
                for other in disagreeing
            ):
                return _Assessment(mode=best_mode, ambiguous=False)

    return _Assessment(mode=None, ambiguous=True)


def _is_resolved_superseded(
    by_source: Mapping[str, _SourceObservation],
    *,
    now: float,
    resolved_mode: PairingMode,
    resolved_at: float,
    resolved_source: str | None,
) -> bool:
    """Return True when current observations supersede a pre-connect confirmation."""
    if resolved_source is not None:
        source_obs = by_source.get(resolved_source)
        if (
            source_obs is None
            or not _has_fresh_mode_evidence(source_obs, now)
            or codec.parse_pairing_mode(source_obs.payload) is not resolved_mode
        ):
            return True
    for obs in by_source.values():
        if not _is_recently_heard(obs, now):
            continue
        if codec.parse_pairing_mode(obs.payload) is resolved_mode:
            continue
        if (
            obs.exact_seen_at is not None
            and _has_fresh_mode_evidence(obs, now)
            and obs.exact_seen_at >= resolved_at
        ):
            return True
        if (
            resolved_mode is PairingMode.PAIRING_ACTIVE
            and obs.last_seen_at is not None
            and obs.last_seen_at > resolved_at
        ):
            return True
    return False


def watch_pairing_mode(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: AdjustableBedCoordinator
) -> None:
    """Subscribe to per-packet advertisements for one Stagehands entry."""
    address = coordinator.address.upper()
    trackers = domain_registry(hass, _PAIRING_TRACKERS, dict)
    tracker = PairingTracker(address, hass=hass)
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
        tracker = PairingTracker(address, hass=hass, temporary=True)
        tracker.seed_from_cache(hass)
        trackers[address] = tracker
        temporary_tracker = True

    tracker.set_resolved_mode(None, None)
    working = dict(tracker.by_source)
    _collect_cache_observations(hass, address, working, now=now)

    assessment = _evaluate(working, now)
    if not assessment.ambiguous:
        if temporary_tracker and trackers.get(address) is tracker:
            trackers.pop(address, None)
        return

    # Scanners disagree without verified per-packet ordering: wait briefly for a
    # fresh raw 0xFFFF packet, live local HaScanner packet, or live transition
    # before deciding to bond.
    if temporary_tracker:
        with suppress(Exception):
            temporary_unsub = bluetooth.async_register_advertisement_callback(
                hass, tracker.observe_service_info, address
            )
    loop = asyncio.get_running_loop()
    future: asyncio.Future[tuple[PairingMode, str, float]] = loop.create_future()
    waiter = (now, future)
    tracker._waiters.append(waiter)
    try:
        async with asyncio.timeout(PAIRING_CONFIRM_TIMEOUT_S):
            confirmed_mode, confirmed_source, confirmed_at = await future
        tracker.set_resolved_mode(
            confirmed_mode,
            confirmed_at,
            source=confirmed_source,
        )
    except TimeoutError:
        # Leave unconfirmed ambiguous state unresolved; read_pairing_mode
        # fail-safes to LOCKED unless fresher unambiguous evidence arrives.
        tracker.set_resolved_mode(None, None)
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

    resolved: tuple[PairingMode, float, str | None] | None = None
    trackers = domain_value(coordinator.hass, _PAIRING_TRACKERS)
    if trackers is not None and (tracker := trackers.get(address)) is not None:
        resolved = tracker.consume_resolved_mode(now)
        by_source.update(tracker.by_source)
        saw_live_info = bool(by_source)
        if tracker.temporary:
            trackers.pop(address, None)

    if _collect_cache_observations(coordinator.hass, address, by_source, now=now):
        saw_live_info = True

    assessment = _evaluate(by_source, now)
    if not assessment.ambiguous and assessment.mode is not None:
        return assessment.mode

    if resolved is not None:
        resolved_mode, resolved_at, resolved_source = resolved
        if not _is_resolved_superseded(
            by_source,
            now=now,
            resolved_mode=resolved_mode,
            resolved_at=resolved_at,
            resolved_source=resolved_source,
        ):
            return resolved_mode

    if assessment.ambiguous:
        return PairingMode.LOCKED

    if not saw_live_info and fallback_manufacturer_data is not None:
        raw = fallback_manufacturer_data.get(codec.MANUFACTURER_ID)
        if raw is not None:
            return codec.parse_pairing_mode(bytes(raw))
    return PairingMode.LEGACY
