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

# Bounded pre-connect wait used when conflicting or unverified merged-cache
# advertisements leave the current pairing mode unconfirmed.
PAIRING_CONFIRM_TIMEOUT_S: float = 2.0

_MAX_FUTURE_SKEW_S: float = 5.0


@dataclass(slots=True)
class _SourceObservation:
    """Latest 0xFFFF pairing-mode knowledge for one scanner channel."""

    payload: bytes
    connectable: bool
    # Per-packet verified timestamp when 0xFFFF was definitely transmitted:
    # - a raw BLE AD packet containing AD type 0xFF for company ID 0xFFFF, or
    # - a live watcher callback where 0xFFFF appeared for the first time on this
    #   channel (absent from pre-watcher cache) or changed from its prior payload.
    exact_seen_at: float | None
    # Latest packet timestamp when this channel reported ``payload`` (recency
    # only; may be None for untimed caches such as Bleak HaScanner or
    # pre-watcher raw name-only packets).
    last_seen_at: float | None
    # Local monotonic timestamp when this observation was recorded. Fallback
    # TTL anchor ONLY for untimed recency; never proves fresh PAIRING_ACTIVE.
    recorded_at: float
    # True when exact_seen_at came from a live advertisement callback rather
    # than a pre-watcher cache/snapshot seed.
    live_exact: bool = False
    # True when a pre-watcher Bleak cache observation on an adapter has been
    # superseded by a live raw MGMT observation on that same adapter; payload
    # history is still retained so subsequent Bleak callbacks compare honestly.
    superseded: bool = False
    # True once this channel reported RSSI_INVALIDATED. Kept in history so a
    # carried-forward parsed packet cannot later masquerade as a first sighting.
    invalidated: bool = False


@dataclass(frozen=True, slots=True)
class _Assessment:
    mode: PairingMode | None
    ambiguous: bool


@dataclass(slots=True)
class PairingTracker:
    """Tracks per-channel 0xFFFF pairing payloads before Home Assistant arbitration."""

    address: str
    hass: HomeAssistant | None = None
    by_source: dict[str, _SourceObservation] = field(default_factory=dict)
    resolved_mode: PairingMode | None = None
    resolved_at: float | None = None
    resolved_source: str | None = None
    temporary: bool = False
    unsubscribe: Callable[[], None] | None = None
    _waiters: list[tuple[float, asyncio.Future[tuple[PairingMode, str, float]]]] = field(
        default_factory=list
    )

    @callback
    def observe_service_info(self, info: BluetoothServiceInfoBleak) -> None:
        """Record one per-packet advertisement from any scanner before arbitration."""
        if info.address.upper() != self.address:
            return
        source = _source_key(getattr(info, "source", None))
        raw_attr = getattr(info, "raw", None)
        raw_bytes = bytes(raw_attr) if isinstance(raw_attr, (bytes, bytearray)) else None
        channel = _channel_key(self.hass, source, raw_bytes)
        now = _monotonic()
        if _is_invalidated_rssi(getattr(info, "rssi", None)):
            if (prev := self.by_source.get(channel)) is not None:
                prev.invalidated = True
            return
        obs = _record_observation(
            self.by_source,
            source=channel,
            raw=raw_bytes,
            mfg_data=getattr(info, "manufacturer_data", None),
            seen_at=_coerce_timestamp(getattr(info, "time", None)),
            connectable=bool(getattr(info, "connectable", False)),
            live=True,
            now=now,
        )
        if obs is None:
            return
        if (
            raw_bytes is not None
            and obs.live_exact
            and obs.exact_seen_at is not None
            and _has_separate_bleak_channel(self.hass, source)
        ):
            # A live raw MGMT packet supersedes an older/untimed Bleak cache on
            # the same adapter while keeping Bleak's payload history intact.
            parsed_obs = self.by_source.get(_parsed_key(source))
            if parsed_obs is not None and (
                parsed_obs.last_seen_at is None
                or parsed_obs.last_seen_at <= obs.exact_seen_at
            ):
                parsed_obs.superseded = True
        mode = codec.parse_pairing_mode(obs.payload)
        if self.resolved_mode is not None and mode is not self.resolved_mode and (
            (
                obs.exact_seen_at is not None
                and (self.resolved_at is None or obs.exact_seen_at >= self.resolved_at)
            )
            or (
                self.resolved_mode is PairingMode.PAIRING_ACTIVE
                and not obs.superseded
                and obs.last_seen_at is not None
                and self.resolved_at is not None
                and obs.last_seen_at > self.resolved_at
            )
        ):
            self.set_resolved_mode(None, None)
        if obs.exact_seen_at is not None and not obs.superseded and self._waiters:
            for confirm_since, future in list(self._waiters):
                if not future.done() and obs.exact_seen_at >= confirm_since:
                    future.set_result((mode, channel, obs.exact_seen_at))

    def seed_from_cache(self, hass: HomeAssistant) -> None:
        """Seed per-channel observations from HA's current scanner and merged caches."""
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

    def close(self, hass: HomeAssistant) -> None:
        """Unsubscribe this tracker and remove it if it is still registered."""
        unsub = self.unsubscribe
        self.unsubscribe = None
        if unsub is not None:
            with suppress(Exception):
                unsub()
        if self.temporary:
            current = domain_value(hass, _PAIRING_TRACKERS)
            if current is not None and current.get(self.address) is self:
                current.pop(self.address, None)


_PAIRING_TRACKERS: DomainKey[dict[str, PairingTracker]] = DomainKey("stagehands_pairing_trackers")


def _source_key(source: Any) -> str:
    text = str(source or "")
    return text or "__anonymous__"


def _parsed_key(source: str) -> str:
    return f"\x00parsed:{source}"


def _has_separate_bleak_channel(hass: HomeAssistant | None, source: str) -> bool:
    """Return True only for local HaScanner adapters with separate MGMT and Bleak paths."""
    if hass is None:
        return False
    with suppress(Exception):
        scanner = bluetooth.async_scanner_by_source(hass, source)
        if scanner is not None:
            from habluetooth import HaScanner

            return isinstance(scanner, HaScanner)
    return False


def _channel_key(hass: HomeAssistant | None, source: str, raw: bytes | None) -> str:
    """Keep one history for remote scanners; split only local HaScanner MGMT vs Bleak."""
    if raw is None and _has_separate_bleak_channel(hass, source):
        return _parsed_key(source)
    return source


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


def _within_ttl(ts: float, now: float) -> bool:
    age = now - ts
    return -_MAX_FUTURE_SKEW_S <= age <= PAIRING_OBSERVATION_TTL_S


def _has_fresh_mode_evidence(obs: _SourceObservation, now: float) -> bool:
    """Return True when packet-level pairing-mode evidence is within the TTL."""
    return (
        not obs.invalidated
        and not obs.superseded
        and obs.exact_seen_at is not None
        and _within_ttl(obs.exact_seen_at, now)
    )


def _is_recently_heard(obs: _SourceObservation, now: float) -> bool:
    """Return True when either exact mode evidence or latest sighting is within TTL."""
    if obs.invalidated or obs.superseded:
        return False
    if _has_fresh_mode_evidence(obs, now):
        return True
    if obs.last_seen_at is not None:
        return _within_ttl(obs.last_seen_at, now)
    return _within_ttl(obs.recorded_at, now)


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


def _scanner_snapshot_entry(
    scanner: Any, address: str, ble_address: str | None
) -> tuple[Any, bytes | None, float | None] | None:
    """Return ``(adv, raw, seen_at)`` from one coherent scanner snapshot if present."""
    serializer = getattr(scanner, "serialize_discovered_devices", None)
    if not callable(serializer):
        return None
    snapshot: Any = None
    with suppress(Exception):
        snapshot = serializer()
    if snapshot is None:
        return None
    adv_map = getattr(snapshot, "discovered_device_advertisement_datas", None)
    raw_map = getattr(snapshot, "discovered_device_raw", None)
    ts_map = getattr(snapshot, "discovered_device_timestamps", None)
    keys = (address, address.upper(), ble_address)
    adv: Any = None
    if isinstance(adv_map, Mapping):
        for key in keys:
            if key and key in adv_map:
                entry_pair = adv_map[key]
                if isinstance(entry_pair, tuple) and len(entry_pair) == 2:
                    adv = entry_pair[1]
                break
    raw_bytes: bytes | None = None
    if isinstance(raw_map, Mapping):
        for key in keys:
            if key and key in raw_map:
                candidate = raw_map[key]
                if isinstance(candidate, (bytes, bytearray)):
                    raw_bytes = bytes(candidate)
                break
    if adv is None and raw_bytes is None:
        return None
    seen_at: float | None = None
    if isinstance(ts_map, Mapping):
        for key in keys:
            if key and key in ts_map:
                seen_at = _coerce_timestamp(ts_map[key])
                break
    return adv, raw_bytes, seen_at


def _scanner_fallback_timestamp(
    scanner: Any, address: str, ble_address: str | None
) -> float | None:
    timestamps = getattr(scanner, "discovered_device_timestamps", None)
    if not isinstance(timestamps, Mapping):
        return None
    for key in (address, address.upper(), ble_address):
        if key and key in timestamps:
            return _coerce_timestamp(timestamps[key])
    return None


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
    """Merge one sighting into per-channel state with honest per-packet provenance."""
    prev = by_source.get(source)

    if raw is not None:
        raw_payload = raw_manufacturer_data(raw, codec.MANUFACTURER_ID)
        if raw_payload is None:
            # Packet omitted 0xFFFF (for example a name-only scan response).
            # Retain any prior active observation when its payload still matches
            # cached manufacturer_data; if a cache fold shows the merged 0xFFFF
            # value changed while unwatched, record the new value as inexact.
            if prev is not None and not prev.invalidated:
                if (
                    not live
                    and isinstance(mfg_data, Mapping)
                    and codec.MANUFACTURER_ID in mfg_data
                ):
                    carried = bytes(mfg_data[codec.MANUFACTURER_ID])
                    if carried != prev.payload:
                        obs = _SourceObservation(
                            payload=carried,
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
                not live
                and prev is None
                and isinstance(mfg_data, Mapping)
                and codec.MANUFACTURER_ID in mfg_data
            ):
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
                live_exact=live or (prev is not None and prev.live_exact and prev.payload == raw_payload),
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
            # First live sighting on a parsed/Bleak channel absent from
            # pre-watcher cache, or a genuine payload change on that channel:
            # cannot be carry-forward.
            obs = _SourceObservation(
                payload=payload,
                connectable=connectable,
                exact_seen_at=seen_at,
                last_seen_at=seen_at,
                recorded_at=now,
                live_exact=seen_at is not None,
                superseded=False,
                invalidated=False,
            )
            by_source[source] = obs
            return obs

        # Same payload on a parsed or Bleak (raw=None) channel: may be a genuine
        # repeat or a name-only / BlueZ PropertiesChanged carry-forward. Keep
        # exact_seen_at, recorded_at, and superseded unchanged while advancing
        # last_seen_at so live LOCKED conflicts stay visible without forging confirmation.
        new_last = prev.last_seen_at
        if seen_at is not None and (new_last is None or seen_at > new_last):
            new_last = seen_at
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable or prev.connectable,
            exact_seen_at=prev.exact_seen_at,
            last_seen_at=new_last,
            recorded_at=prev.recorded_at,
            live_exact=prev.live_exact,
            superseded=prev.superseded,
            invalidated=False,
        )
        by_source[source] = obs
        return obs

    # Cache seed / cache fold for a merged (raw=None) channel. Keep
    # exact_seen_at as None on new or changed values so merged-cache timestamps
    # only convey source recency and never fabricate packet-level freshness.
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
            live_exact=prev.live_exact,
            superseded=prev.superseded,
            invalidated=False,
        )
        by_source[source] = obs
        return obs

    if (
        seen_at is not None
        and (
            prev.last_seen_at is None
            or (seen_at, connectable) > (prev.last_seen_at, prev.connectable)
        )
        and (prev.exact_seen_at is None or seen_at > prev.exact_seen_at)
    ):
        obs = _SourceObservation(
            payload=payload,
            connectable=connectable,
            exact_seen_at=None,
            last_seen_at=seen_at,
            recorded_at=now,
            superseded=False,
            invalidated=False,
        )
        by_source[source] = obs
        return obs
    return prev


def _record_local_bleak_cache(
    by_source: dict[str, _SourceObservation],
    *,
    source: str,
    sighting_adv: Any,
    connectable: bool,
    now: float,
) -> bool:
    """Seed a local HaScanner's separate Bleak cache under ``_parsed_key(source)``."""
    if sighting_adv is None or _is_invalidated_rssi(getattr(sighting_adv, "rssi", None)):
        return False
    mfg_data = getattr(sighting_adv, "manufacturer_data", None)
    if not isinstance(mfg_data, Mapping) or codec.MANUFACTURER_ID not in mfg_data:
        return False
    parsed_channel = _parsed_key(source)
    obs = _record_observation(
        by_source,
        source=parsed_channel,
        raw=None,
        mfg_data=mfg_data,
        seen_at=None,
        connectable=connectable,
        live=False,
        now=now,
    )
    if obs is None:
        return False
    raw_obs = by_source.get(source)
    if (
        raw_obs is not None
        and raw_obs.live_exact
        and obs.exact_seen_at is None
        and obs.last_seen_at is None
    ):
        # Live MGMT raw evidence on this adapter supersedes its untimed Bleak
        # cache while retaining the Bleak payload for future Bleak comparisons.
        obs.superseded = True
    return True


def _collect_cache_observations(
    hass: HomeAssistant,
    address: str,
    by_source: dict[str, _SourceObservation],
    *,
    now: float,
) -> bool:
    """Fold HA's per-scanner and merged caches into per-channel ``by_source`` state."""
    saw_live_info = False
    raw_snapshot_timestamps: dict[str, float | None] = {}
    parsed_snapshot_sources: set[str] = set()

    # Pass 1: Read raw bytes, timestamp, and manufacturer data coherently from
    # each registered scanner's serialized snapshot (including local HaScanner
    # MGMT side-channel records in _previous_service_info).
    with suppress(Exception):
        for scanner in bluetooth.async_current_scanners(hass):
            entry = _scanner_snapshot_entry(scanner, address, None)
            if entry is None:
                continue
            source = _source_key(getattr(scanner, "source", None))
            adv, raw_bytes, seen_at = entry
            if raw_bytes is not None:
                raw_snapshot_timestamps[source] = seen_at
            else:
                parsed_snapshot_sources.add(source)
            if adv is not None and _is_invalidated_rssi(getattr(adv, "rssi", None)):
                continue
            saw_live_info = True
            _record_observation(
                by_source,
                source=_channel_key(hass, source, raw_bytes),
                raw=raw_bytes,
                mfg_data=getattr(adv, "manufacturer_data", None) if adv is not None else None,
                seen_at=seen_at,
                connectable=bool(getattr(scanner, "connectable", False)),
                live=False,
                now=now,
            )

    # Pass 2: Inspect per-scanner caches. For local HaScanner instances with a
    # separate Bleak cache alongside an MGMT raw snapshot, record the Bleak
    # cache under its own parsed channel so Bleak and MGMT histories never mix.
    with suppress(Exception):
        sightings = bluetooth.async_scanner_devices_by_address(
            hass, address, connectable=False
        )
        for sighting in sightings:
            scanner = getattr(sighting, "scanner", None)
            source = _source_key(getattr(scanner, "source", None))
            sighting_adv = getattr(sighting, "advertisement", None)
            connectable = bool(getattr(scanner, "connectable", False))
            has_bleak_cache = getattr(scanner, "scanner", None) is not None
            if source in raw_snapshot_timestamps:
                if has_bleak_cache and _record_local_bleak_cache(
                    by_source,
                    source=source,
                    sighting_adv=sighting_adv,
                    connectable=connectable,
                    now=now,
                ):
                    saw_live_info = True
                continue
            if source in parsed_snapshot_sources:
                continue
            ble_dev = getattr(sighting, "ble_device", None)
            ble_addr = getattr(ble_dev, "address", None)
            entry = _scanner_snapshot_entry(scanner, address, ble_addr)
            if entry is not None:
                adv, raw_bytes, seen_at = entry
                if raw_bytes is not None:
                    raw_snapshot_timestamps[source] = seen_at
                else:
                    parsed_snapshot_sources.add(source)
                if adv is not None and _is_invalidated_rssi(getattr(adv, "rssi", None)):
                    continue
                saw_live_info = True
                _record_observation(
                    by_source,
                    source=_channel_key(hass, source, raw_bytes),
                    raw=raw_bytes,
                    mfg_data=getattr(adv, "manufacturer_data", None) if adv is not None else None,
                    seen_at=seen_at,
                    connectable=connectable,
                    live=False,
                    now=now,
                )
                if raw_bytes is not None and has_bleak_cache:
                    _record_local_bleak_cache(
                        by_source,
                        source=source,
                        sighting_adv=sighting_adv,
                        connectable=connectable,
                        now=now,
                    )
                continue
            if sighting_adv is None or _is_invalidated_rssi(getattr(sighting_adv, "rssi", None)):
                continue
            saw_live_info = True
            _record_observation(
                by_source,
                source=_channel_key(hass, source, None),
                raw=None,
                mfg_data=getattr(sighting_adv, "manufacturer_data", None),
                seen_at=_scanner_fallback_timestamp(scanner, address, ble_addr),
                connectable=connectable,
                live=False,
                now=now,
            )

    # Pass 3: Fold HA's merged service-info caches. For sources with an MGMT raw
    # snapshot, accept a parsed (raw=None) service-info report under the parsed
    # channel only when strictly newer than the snapshot (for example a restored
    # MGMT snapshot followed by Bleak fallback on the same adapter).
    with suppress(Exception):
        for connectable in (True, False):
            info = bluetooth.async_last_service_info(
                hass, address, connectable=connectable
            )
            if info is None or _is_invalidated_rssi(getattr(info, "rssi", None)):
                continue
            source = _source_key(getattr(info, "source", None))
            raw_attr = getattr(info, "raw", None)
            raw_bytes = bytes(raw_attr) if isinstance(raw_attr, (bytes, bytearray)) else None
            info_ts = _coerce_timestamp(getattr(info, "time", None))
            if raw_bytes is None and source in parsed_snapshot_sources:
                continue
            strictly_newer_parsed_fallback = False
            if raw_bytes is None and source in raw_snapshot_timestamps:
                snap_ts = raw_snapshot_timestamps[source]
                if info_ts is None or snap_ts is None or info_ts <= snap_ts:
                    continue
                strictly_newer_parsed_fallback = True
            saw_live_info = True
            obs = _record_observation(
                by_source,
                source=_channel_key(hass, source, raw_bytes),
                raw=raw_bytes,
                mfg_data=getattr(info, "manufacturer_data", None),
                seen_at=info_ts,
                connectable=connectable,
                live=False,
                now=now,
            )
            if obs is not None and strictly_newer_parsed_fallback:
                obs.superseded = False

    return saw_live_info


def _evaluate(by_source: Mapping[str, _SourceObservation], now: float) -> _Assessment:
    """Return a decided pairing mode, or mark unverified/conflicting state ambiguous."""
    recent = [obs for obs in by_source.values() if _is_recently_heard(obs, now)]
    if not recent:
        return _Assessment(mode=None, ambiguous=False)

    verified_active: list[_SourceObservation] = []
    unverified_active: list[_SourceObservation] = []
    non_active: list[_SourceObservation] = []
    for obs in recent:
        mode = codec.parse_pairing_mode(obs.payload)
        if mode is PairingMode.PAIRING_ACTIVE:
            if _has_fresh_mode_evidence(obs, now):
                verified_active.append(obs)
            else:
                unverified_active.append(obs)
        else:
            non_active.append(obs)

    if not verified_active:
        if unverified_active and not non_active:
            if any(obs.exact_seen_at is None for obs in unverified_active):
                return _Assessment(mode=None, ambiguous=True)
            return _Assessment(mode=PairingMode.LOCKED, ambiguous=False)
        if unverified_active and non_active:
            if all(obs.exact_seen_at is not None for obs in unverified_active):
                modes = {codec.parse_pairing_mode(obs.payload) for obs in non_active}
                if len(modes) == 1:
                    return _Assessment(mode=next(iter(modes)), ambiguous=False)
            exact_non = [obs for obs in non_active if _has_fresh_mode_evidence(obs, now)]
            if exact_non:
                best_time = max(
                    obs.exact_seen_at for obs in exact_non if obs.exact_seen_at is not None
                )
                if all(
                    other.last_seen_at is not None and other.last_seen_at < best_time
                    for other in unverified_active
                ):
                    modes = {
                        codec.parse_pairing_mode(obs.payload)
                        for obs in exact_non
                        if obs.exact_seen_at == best_time
                    }
                    if len(modes) == 1:
                        return _Assessment(mode=next(iter(modes)), ambiguous=False)
            return _Assessment(mode=None, ambiguous=True)
        modes = {codec.parse_pairing_mode(obs.payload) for obs in non_active}
        if len(modes) == 1:
            return _Assessment(mode=next(iter(modes)), ambiguous=False)
        return _Assessment(mode=PairingMode.LOCKED, ambiguous=False)

    if not non_active:
        return _Assessment(mode=PairingMode.PAIRING_ACTIVE, ambiguous=False)

    exact_fresh = [
        obs for obs in (*verified_active, *non_active) if _has_fresh_mode_evidence(obs, now)
    ]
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
            for obs in (*verified_active, *unverified_active, *non_active)
            if codec.parse_pairing_mode(obs.payload) is not best_mode
            and not (
                codec.parse_pairing_mode(obs.payload) is PairingMode.PAIRING_ACTIVE
                and obs.exact_seen_at is not None
                and not _has_fresh_mode_evidence(obs, now)
            )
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
    if (existing := trackers.get(address)) is not None and existing.temporary:
        existing.close(hass)
    tracker = PairingTracker(address, hass=hass)
    trackers[address] = tracker
    tracker.seed_from_cache(hass)

    with suppress(Exception):
        tracker.unsubscribe = bluetooth.async_register_advertisement_callback(
            hass, tracker.observe_service_info, address
        )

    def _cleanup() -> None:
        unsub = tracker.unsubscribe
        tracker.unsubscribe = None
        if unsub is not None:
            with suppress(Exception):
                unsub()
        current = domain_value(hass, _PAIRING_TRACKERS)
        if current is not None and current.get(address) is tracker:
            current.pop(address, None)

    entry.async_on_unload(_cleanup)


async def async_confirm_pairing_mode(
    hass: HomeAssistant, coordinator: AdjustableBedCoordinator
) -> Callable[[], None] | None:
    """Resolve pairing mode before connecting, waiting only when unconfirmed.

    When no persistent ``watch_pairing_mode`` subscription is active, installs a
    temporary watcher that stays active until ``read_pairing_mode`` consumes it
    at controller startup (or the returned cleanup runs on connect failure or
    cancellation).
    """
    address = coordinator.address.upper()
    trackers = domain_registry(hass, _PAIRING_TRACKERS, dict)
    tracker = trackers.get(address)
    temporary_tracker = False
    now = _monotonic()

    if tracker is None or tracker.temporary:
        if tracker is not None:
            tracker.close(hass)
        tracker = PairingTracker(address, hass=hass, temporary=True)
        tracker.seed_from_cache(hass)
        trackers[address] = tracker
        temporary_tracker = True
        with suppress(Exception):
            tracker.unsubscribe = bluetooth.async_register_advertisement_callback(
                hass, tracker.observe_service_info, address
            )

    cleanup: Callable[[], None] | None = (
        (lambda: tracker.close(hass)) if temporary_tracker else None
    )

    try:
        tracker.set_resolved_mode(None, None)
        working = dict(tracker.by_source)
        _collect_cache_observations(hass, address, working, now=now)

        assessment = _evaluate(working, now)
        if not assessment.ambiguous:
            return cleanup

        # Wait briefly for packet-level evidence (a raw 0xFFFF packet or a live
        # payload transition) before deciding to bond.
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
            tracker.set_resolved_mode(None, None)
        finally:
            with suppress(ValueError):
                tracker._waiters.remove(waiter)
        return cleanup
    except BaseException:
        if cleanup is not None:
            cleanup()
        raise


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
            tracker.close(coordinator.hass)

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
