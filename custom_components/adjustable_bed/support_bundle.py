"""Combined support bundle generation for Adjustable Bed."""

from __future__ import annotations

import inspect
import json
import logging
from collections.abc import Iterator
from contextlib import nullcontext, suppress
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from secrets import token_hex
from typing import TYPE_CHECKING, Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.const import (
    CONF_SOURCE_CONFIG_ENTRY_ID,
    CONF_SOURCE_DEVICE_ID,
    CONF_SOURCE_DOMAIN,
    CONF_SOURCE_MODEL,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_SOURCE
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .adapter import RSSI_UNAVAILABLE, get_discovered_service_info
from .ble_auth import is_ble_authentication_error
from .ble_diagnostics import BLEDiagnosticRunner
from .bluetooth_diagnostics import connection_reachability
from .const import (
    ADAPTER_AUTO,
    BED_TYPE_MASSAGE_MATTRESS,
    CONF_BED_TYPE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_PREFERRED_ADAPTER,
    CONF_PROFILE_ID,
    CONF_PROFILE_MIGRATION,
    CONF_PROTOCOL_VARIANT,
    CONF_SIDE,
    DEVICE_INFO_CHARS,
    DOMAIN,
    SUPPORTED_BED_TYPES,
    requires_pairing,
)
from .detection import detect_bed_type_detailed
from .diagnostic_payloads import (
    format_mapping_payloads,
    private_advertisement_identity,
    private_identity_addresses,
    public_advertisement_records,
)
from .download import is_bundle_filename
from .pairing import iter_children
from .profile_decisions import async_profile_decision_history
from .redaction import (
    mentions_only,
    names_pattern,
    redact_bundle,
    redact_pairlink_frames,
    redact_sleep_number_sessions,
    redact_sleeptracker_sessions,
    redact_stagehands_secrets,
)
from .support_logs import (
    async_setup_support_logs,
    contains_manufacturer_data,
    known_bluetooth_addresses,
)
from .support_proxy_logs import DATA_PAIRING_PROXY_LOGS, capture_proxy_logs
from .support_report import (
    _get_bluetooth_info,
    _get_connection_info,
    _get_controller_info,
    _get_integration_info,
    _get_pairing_info,
    _get_system_info,
)

if TYPE_CHECKING:
    from .paired_coordinator import BedChild

_LOGGER = logging.getLogger(__name__)

_REPORT_VERSION = "2.6"
_MAX_NEARBY_BLUETOOTH_DEVICES = 30
MAX_SAVED_BUNDLES = 5
_PRIVACY_NOTE = (
    "Bluetooth addresses keep only their manufacturer prefix. Credentials, typed names,"
    " health and presence readings, other nearby devices and log lines about them are"
    " left out. Captured notifications are raw bytes from the bed and can include"
    " sensor readings."
)
_BLUETOOTH_DOMAIN = "bluetooth"
_ESPHOME_DOMAIN = "esphome"
_ESPHOME_PAIRING_FEATURE_FLAG = 1 << 3
_OMITTED_SCANNER_DIAGNOSTIC_FRAGMENTS = (
    "advertisement",
    "discovered_device",
    "history",
)


async def generate_support_bundle(
    hass: HomeAssistant,
    *,
    address: str,
    capture_duration: int,
    include_logs: bool,
    coordinator: BedChild | None = None,
    entry: ConfigEntry | None = None,
    device_id: str | None = None,
) -> dict[str, Any]:
    """Generate a single combined support bundle."""
    timestamp = datetime.now(UTC)
    integration = await async_get_integration(hass, DOMAIN)
    integration_version = str(integration.version) if integration.version is not None else "unknown"
    pre_capture_command_trace = (
        list(coordinator.command_trace) if coordinator is not None else []
    )
    reproduction_command_trace = [
        trace
        for trace in pre_capture_command_trace
        if trace.get("intent_id") is not None
    ]

    preferred_source = (
        coordinator.adapter_details.get("preferred") if coordinator is not None else
        entry.options.get(CONF_PREFERRED_ADAPTER, entry.data.get(CONF_PREFERRED_ADAPTER))
        if entry is not None else None
    )
    if not isinstance(preferred_source, str):
        preferred_source = None
    log_buffer = async_setup_support_logs(hass) if include_logs else None
    pre_capture_logs = log_buffer.snapshot() if log_buffer is not None else []
    pairing_logs, pairing_logs_truncated = (
        log_buffer.pairing_snapshot(address) if log_buffer is not None else ([], False)
    )
    with log_buffer.capture_debug() if log_buffer is not None else nullcontext():
        async with (
            capture_proxy_logs(hass, address, preferred_source)
            if include_logs else nullcontext([])
        ) as proxy_logs:
            runner = BLEDiagnosticRunner(
                hass,
                address,
                capture_duration=capture_duration,
                coordinator=coordinator,
            )
            diagnostics_report = await runner.run_diagnostics()

    private_id = runner.hide_manufacturer_data
    bluetooth_info = await _build_bluetooth_section(
        hass,
        address,
        diagnostics_report.to_dict(),
        coordinator,
        hide_target_id=private_id,
    )
    bluetooth_info["proxy_logs"] = proxy_logs
    bluetooth_info["pairing_proxy_logs"] = (
        hass.data.get(DATA_PAIRING_PROXY_LOGS, {}).get(address.upper(), []) if include_logs else []
    )

    if coordinator is not None:
        connection = _get_connection_info(coordinator)
        connection_history = coordinator.connection_history
        adapter = coordinator.adapter_details
        controller = _get_controller_info(coordinator)
        position_data = dict(coordinator.position_data)
    else:
        connection = _build_connection_info_from_diagnostics(diagnostics_report.to_dict())
        connection_history = {}
        adapter = _build_raw_adapter_info(diagnostics_report.to_dict())
        controller = {"initialized": False, "class": None, "characteristic_uuid": None}
        position_data = {}

    recent_logs = log_buffer.snapshot() if log_buffer is not None else []
    # Preserve the original failure if verbose capture traffic fills the ring.
    recent_logs = list({
        (log.get("timestamp"), log.get("name"), log.get("message")): log
        for log in [*pairing_logs, *pre_capture_logs, *recent_logs]
    }.values())
    # Lines about other people's devices stay out of a file posted publicly.
    known = known_bluetooth_addresses(hass, address)
    logged = len(recent_logs)
    # The same receiver ID can recur in a standalone BlueZ update without the scan name.
    def keep_log(log: dict[str, str]) -> bool:
        message = log.get("message", "")
        return mentions_only(message, known) and not (private_id and contains_manufacturer_data(message))

    recent_logs = [log for log in recent_logs if keep_log(log)]
    pairing_logs = [log for log in pairing_logs if keep_log(log)]
    if private_id:
        for key in ("proxy_logs", "pairing_proxy_logs"):
            bluetooth_info[key] = [
                {**proxy, "entries": [log for log in proxy.get("entries", []) if keep_log(log)]}
                for proxy in bluetooth_info[key]
            ]
    diagnostic_dict = diagnostics_report.to_dict()
    pairing = _build_pairing_assessment(
        diagnostic_dict,
        entry=entry,
        coordinator=coordinator,
    )
    evidence = _build_evidence_summary(
        capture_duration=capture_duration,
        include_logs=include_logs,
        recent_logs=recent_logs,
        pairing_logs=pairing_logs,
        pairing_logs_truncated=pairing_logs_truncated,
        diagnostic_report=diagnostic_dict,
        reproduction_command_trace=reproduction_command_trace,
        pairing=pairing,
        bluetooth_info=bluetooth_info,
        configured=entry is not None,
        controller=controller,
    )

    report: dict[str, Any] = {
        "metadata": {
            "report_version": _REPORT_VERSION,
            "generated_at": timestamp.isoformat(),
            "capture_duration_seconds": capture_duration,
            "integration_domain": DOMAIN,
            "log_source": "memory" if include_logs else "not_requested",
            "withheld_log_entries": logged - len(recent_logs),
            "privacy": _PRIVACY_NOTE,
        },
        "target": {
            "mode": "configured_device" if entry is not None else "target_address",
            "address": address,
            "device_id": device_id,
            "entry_id": entry.entry_id if entry is not None else None,
            "title": entry.title if entry is not None else None,
        },
        "system": _get_system_info(hass, integration_version),
        "integration": _get_integration_info(entry) if entry is not None else _empty_integration_info(address),
        "profile": _build_profile_section(entry, address),
        "profile_recommendations": await async_profile_decision_history(hass, address),
        "device": diagnostics_report.device,
        "detection": diagnostics_report.detection,
        "connection": connection,
        "connection_history": connection_history,
        "connection_attempt_details": diagnostics_report.connection_attempt_details,
        "adapter": adapter,
        "bluetooth": bluetooth_info,
        "pairing": pairing,
        "gatt_services": diagnostics_report.gatt_services,
        "gatt_summary": diagnostics_report.gatt_summary,
        "device_information": diagnostics_report.device_information,
        "controller": controller,
        "position_data": position_data,
        "notifications": diagnostics_report.notifications,
        "notification_summary": diagnostics_report.notification_summary,
        "command_timing": diagnostics_report.command_timing,
        "command_trace": diagnostics_report.command_trace if coordinator is not None else [],
        "recent_logs": recent_logs,
        "pairing_logs": pairing_logs,
        "evidence": evidence,
        "supported_bed_types": list(SUPPORTED_BED_TYPES),
        "errors": list(diagnostics_report.errors),
    }

    redact_sleep_number_sessions(report)
    redact_sleeptracker_sessions(report)
    redact_pairlink_frames(report)
    redact_stagehands_secrets(report)
    # Log lines repeat the names users typed. A name a device advertises stays:
    # detection matches it, and the address policy already covers its suffix.
    typed = {other.title for other in hass.config_entries.async_entries(DOMAIN)}
    if coordinator is not None:
        typed.add(coordinator.name)
    if (names := names_pattern(typed - set(_advertised_names(report)))) is not None:
        # Copies: the records still belong to the shared log buffer.
        for section in ("recent_logs", "pairing_logs"):
            report[section] = [
                {**log, "message": names.sub(lambda match: "*" * len(match.group(0)), log["message"])}
                for log in report[section]
            ]
    return redact_bundle(report, hass=hass)


def _advertised_names(data: Any) -> Iterator[str]:
    """Yield every device and scanner name the report records."""
    if isinstance(data, dict):
        for key, value in data.items():
            if key in ("name", "device_name") and isinstance(value, str):
                yield value
            else:
                yield from _advertised_names(value)
    elif isinstance(data, list):
        for item in data:
            yield from _advertised_names(item)


async def _build_bluetooth_section(
    hass: HomeAssistant,
    address: str,
    diagnostics_report: dict[str, Any],
    coordinator: BedChild | None,
    *,
    hide_target_id: bool = False,
) -> dict[str, Any]:
    """Build the support bundle Bluetooth section."""
    info: dict[str, Any]
    if coordinator is not None:
        info = await _get_bluetooth_info(hass, coordinator)
    else:
        info = {
            "last_advertisement": None, "scanners": [],
            "reachability": connection_reachability(hass, address),
        }
    info["last_advertisement"] = diagnostics_report.get("advertisement")
    info["advertisements_by_source"] = diagnostics_report.get("advertisements_by_source", [])
    info["scanner_count"] = diagnostics_report.get("device", {}).get("scanner_count")
    info["visible_sources"] = diagnostics_report.get("device", {}).get("visible_sources", [])
    info["selected_source"] = diagnostics_report.get("device", {}).get("selected_source")
    info["actual_source"] = diagnostics_report.get("device", {}).get("actual_source")
    info["non_connectable_fallback_used"] = diagnostics_report.get("device", {}).get(
        "non_connectable_fallback_used"
    )
    info["target_address"] = address

    try:
        info["nearby_devices"] = _build_nearby_device_inventory(
            hass,
            address,
            target_bed_type=coordinator.bed_type if coordinator else None,
            hide_target_id=hide_target_id,
        )
    except Exception as err:
        info["nearby_devices_error"] = str(err)

    try:
        info["scanners"] = await _build_scanner_status(
            hass,
            diagnostics_report.get("advertisements_by_source", []),
            address=address,
        )
    except Exception as err:
        info["scanners_error"] = str(err)

    return info


def _build_nearby_device_inventory(
    hass: HomeAssistant,
    target_address: str,
    *,
    target_bed_type: str | None = None,
    hide_target_id: bool = False,
    limit: int = _MAX_NEARBY_BLUETOOTH_DEVICES,
) -> dict[str, Any]:
    """Return a ranked, bounded inventory of nearby Bluetooth devices."""
    grouped: dict[str, list[Any]] = {}
    for service_info in get_discovered_service_info(
        hass,
        include_non_connectable=True,
    ):
        address = str(getattr(service_info, "address", "")).upper()
        if not address:
            continue
        grouped.setdefault(address, []).append(service_info)

    devices: list[dict[str, Any]] = []
    normalized_target = target_address.upper()
    private_addresses = private_identity_addresses(hass)
    if hide_target_id or target_bed_type == BED_TYPE_MASSAGE_MATTRESS:
        private_addresses.add(normalized_target)
    for address, snapshots in grouped.items():
        # One scanner may have the name, while another has the better payload.
        private = address in private_addresses or any(map(private_advertisement_identity, snapshots))
        candidates = [
            _nearby_device_snapshot(info, normalized_target, private_identity=private)
            for info in snapshots
        ]
        best = max(candidates, key=_nearby_device_priority)
        sources = sorted(
            (
                {
                    "source": candidate["source"],
                    "rssi": candidate["rssi"],
                    "connectable": candidate["connectable"],
                }
                for candidate in candidates
            ),
            key=lambda source: (
                not source["connectable"],
                -(source["rssi"] if isinstance(source["rssi"], int) else RSSI_UNAVAILABLE),
                source["source"] or "",
            ),
        )
        best["sources"] = sources
        best["source_count"] = len(sources)
        devices.append(best)

    devices.sort(key=_nearby_device_sort_key)
    # Only the target and other possible beds are listed; the rest are people's
    # phones, watches and neighbours' devices, so they are only counted.
    beds: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for device in devices:
        is_bed = device["is_target"] or device["detection"]["supported_match"]
        (beds if is_bed else others).append(device)
    included = beds[: max(0, limit)]
    for rank, device in enumerate(included, start=1):
        device["rank"] = rank

    return {
        "limit": limit,
        "total_visible": len(devices),
        "included": len(included),
        "truncated": len(beds) > len(included),
        "other_devices": len(others),
        "other_connectable_devices": sum(device["connectable"] for device in others),
        "ranking": [
            "supported_bed_match",
            "detection_confidence",
            "connectable",
            "rssi",
        ],
        "devices": included,
    }


def _nearby_device_snapshot(
    service_info: Any,
    target_address: str,
    *,
    private_identity: bool = False,
) -> dict[str, Any]:
    """Serialize one nearby advertisement with detection evidence."""
    try:
        detection = detect_bed_type_detailed(service_info, private_identity=private_identity)
        bed_type = detection.bed_type
        detection_info: dict[str, Any] = {
            "bed_type": bed_type,
            "confidence": detection.confidence,
            "signals": list(detection.signals),
            "ambiguous_types": list(detection.ambiguous_types or []),
            "supported_match": bed_type in SUPPORTED_BED_TYPES if bed_type else False,
        }
    except Exception as err:
        detection_info = {
            "bed_type": None,
            "confidence": 0.0,
            "signals": [],
            "ambiguous_types": [],
            "supported_match": False,
            "error": str(err),
        }

    raw_rssi = getattr(service_info, "rssi", None)
    rssi = raw_rssi if isinstance(raw_rssi, int) else None
    raw_name = getattr(service_info, "name", None)
    name = raw_name if isinstance(raw_name, str) else None
    raw_source = getattr(service_info, "source", None)
    source = raw_source if isinstance(raw_source, str) else None
    service_uuids = getattr(service_info, "service_uuids", None) or []
    service_data = getattr(service_info, "service_data", None)
    address = str(getattr(service_info, "address", "")).upper()

    return {
        "address": address,
        "name": name,
        "rssi": rssi,
        "source": source,
        "connectable": bool(getattr(service_info, "connectable", True)),
        "is_target": address == target_address,
        "service_uuids": sorted(str(uuid).lower() for uuid in service_uuids),
        "manufacturer_data": {} if private_identity else format_mapping_payloads(
            public_advertisement_records(service_info)
        ),
        "service_data": format_mapping_payloads(
            service_data if isinstance(service_data, dict) else None
        ),
        "detection": detection_info,
    }


def _nearby_device_priority(device: dict[str, Any]) -> tuple[bool, float, bool, int]:
    """Return the descending priority tuple for one nearby device snapshot."""
    detection = device["detection"]
    rssi = device["rssi"] if isinstance(device["rssi"], int) else RSSI_UNAVAILABLE
    return (
        bool(detection["supported_match"]),
        float(detection["confidence"]),
        bool(device["connectable"]),
        rssi,
    )


def _nearby_device_sort_key(device: dict[str, Any]) -> tuple[Any, ...]:
    """Return a stable ascending key with likely and strong devices first."""
    supported, confidence, connectable, rssi = _nearby_device_priority(device)
    return (
        not supported,
        -confidence,
        not connectable,
        -rssi,
        (device["name"] or "").lower(),
        device["address"],
    )


async def _build_scanner_status(
    hass: HomeAssistant,
    advertisements_by_source: list[dict[str, Any]],
    *,
    address: str | None = None,
) -> list[dict[str, Any]]:
    """Return enriched status for local adapters and remote Bluetooth proxies."""
    advertisements = {
        row.get("source"): row
        for row in advertisements_by_source
        if isinstance(row, dict) and row.get("source")
    }
    registrations = {
        entry.data.get(CONF_SOURCE): entry
        for entry in hass.config_entries.async_entries(_BLUETOOTH_DOMAIN)
        if entry.data.get(CONF_SOURCE)
    }

    rows: list[dict[str, Any]] = []
    for scanner in bluetooth.async_current_scanners(hass):
        source = str(getattr(scanner, "source", "unknown"))
        connector = getattr(scanner, "connector", None)
        registration = registrations.get(source)
        registration_data = registration.data if registration is not None else {}
        source_domain = registration_data.get(CONF_SOURCE_DOMAIN)
        target = advertisements.get(source)
        connections_in_progress = getattr(scanner, "connections_in_progress", None)
        if callable(connections_in_progress):
            connections_in_progress = connections_in_progress()
        connection_failures = getattr(scanner, "connection_failures", None)
        if callable(connection_failures):
            connection_failures = connection_failures(address) if address is not None else None

        row: dict[str, Any] = {
            "source": source,
            "name": getattr(scanner, "name", "unknown"),
            "scanner_class": type(scanner).__name__,
            "scanner_type": _scanner_type(source_domain, connector),
            "source_domain": source_domain,
            "source_model": registration_data.get(CONF_SOURCE_MODEL),
            "scanning": getattr(scanner, "scanning", None),
            "connectable": getattr(scanner, "connectable", None),
            "connector": type(connector).__name__ if connector is not None else None,
            "current_mode": _simple_value(getattr(scanner, "current_mode", None)),
            "requested_mode": _simple_value(getattr(scanner, "requested_mode", None)),
            "connecting_count": getattr(scanner, "connecting_count", None),
            "connections_in_progress": _json_friendly(connections_in_progress),
            "connection_failures": _json_friendly(connection_failures),
            "target_visible": target is not None,
            "target_rssi": target.get("rssi") if target else None,
            "target_connectable": target.get("connectable") if target else None,
            "selected_for_connection": bool(
                target and target.get("selected_for_connection")
            ),
        }

        details = getattr(scanner, "details", None)
        if isinstance(details, dict):
            row["details"] = _json_friendly(details)

        diagnostics_method = getattr(scanner, "async_diagnostics", None)
        if callable(diagnostics_method):
            try:
                scanner_diagnostics = diagnostics_method()
                if inspect.isawaitable(scanner_diagnostics):
                    scanner_diagnostics = await scanner_diagnostics
                if isinstance(scanner_diagnostics, dict):
                    row["diagnostics"] = _compact_scanner_diagnostics(
                        scanner_diagnostics
                    )
            except Exception as err:
                row["diagnostics_error"] = str(err)

        if registration is not None:
            row["bluetooth_registration"] = {
                "entry_id": registration.entry_id,
                "entry_state": _simple_value(registration.state),
                "source_config_entry_id": registration_data.get(
                    CONF_SOURCE_CONFIG_ENTRY_ID
                ),
                "source_device_id": registration_data.get(CONF_SOURCE_DEVICE_ID),
            }

        if source_domain == _ESPHOME_DOMAIN:
            row["esphome_proxy"] = _build_esphome_proxy_status(
                hass,
                registration_data.get(CONF_SOURCE_CONFIG_ENTRY_ID),
            )

        rows.append(row)

    rows.sort(key=lambda row: (not row["selected_for_connection"], row["source"]))
    return rows


def _scanner_type(source_domain: Any, connector: Any) -> str:
    """Classify a scanner without depending on optional integration modules."""
    if source_domain == _ESPHOME_DOMAIN:
        return "esphome_proxy"
    if source_domain:
        return "remote_proxy"
    if connector is not None and "remote" in type(connector).__name__.lower():
        return "remote_proxy"
    return "local_adapter"


def _build_esphome_proxy_status(
    hass: HomeAssistant,
    source_config_entry_id: Any,
) -> dict[str, Any]:
    """Return ESPHome runtime and Bluetooth slot status when HA exposes it."""
    status: dict[str, Any] = {
        "config_entry_id": source_config_entry_id,
        "entry_found": False,
    }
    if not isinstance(source_config_entry_id, str):
        return status

    entry = hass.config_entries.async_get_entry(source_config_entry_id)
    if entry is None:
        return status

    status.update(
        {
            "entry_found": True,
            "title": entry.title,
            "entry_state": _simple_value(entry.state),
            "disabled_by": _simple_value(entry.disabled_by),
        }
    )

    try:
        runtime = entry.runtime_data
    except (AttributeError, RuntimeError):
        runtime = None
    if runtime is None:
        status["runtime_data_available"] = False
        return status

    status["runtime_data_available"] = True
    status["available"] = getattr(runtime, "available", None)
    status["api_version"] = _api_version(getattr(runtime, "api_version", None))

    device_info = getattr(runtime, "device_info", None)
    if device_info is not None:
        raw_feature_flags = getattr(
            device_info, "bluetooth_proxy_feature_flags", None
        )
        feature_flags = raw_feature_flags
        feature_flags_compat = getattr(
            device_info, "bluetooth_proxy_feature_flags_compat", None
        )
        if callable(feature_flags_compat):
            try:
                feature_flags = feature_flags_compat(
                    getattr(runtime, "api_version", None)
                )
            except Exception:
                pass
        status["device"] = {
            "name": getattr(device_info, "name", None),
            "friendly_name": getattr(device_info, "friendly_name", None),
            "model": getattr(device_info, "model", None),
            "manufacturer": getattr(device_info, "manufacturer", None),
            "esphome_version": getattr(device_info, "esphome_version", None),
            "compilation_time": getattr(device_info, "compilation_time", None),
            "project_name": getattr(device_info, "project_name", None),
            "project_version": getattr(device_info, "project_version", None),
            "bluetooth_mac_address": getattr(
                device_info, "bluetooth_mac_address", None
            ),
            "bluetooth_proxy_feature_flags": raw_feature_flags,
            "bluetooth_proxy_feature_flags_effective": _simple_value(feature_flags),
            "pairing_supported": (
                bool(feature_flags & _ESPHOME_PAIRING_FEATURE_FLAG)
                if isinstance(feature_flags, int)
                else None
            ),
        }

    bluetooth_device = getattr(runtime, "bluetooth_device", None)
    if bluetooth_device is not None:
        status["bluetooth"] = {
            "available": getattr(bluetooth_device, "available", None),
            "connections_free": getattr(
                bluetooth_device, "ble_connections_free", None
            ),
            "connections_limit": getattr(
                bluetooth_device, "ble_connections_limit", None
            ),
        }

    return status


def _build_pairing_assessment(
    diagnostics_report: dict[str, Any],
    *,
    entry: ConfigEntry | None,
    coordinator: BedChild | None,
) -> dict[str, Any]:
    """Turn raw GATT authentication evidence into a clear pairing verdict."""
    detection = diagnostics_report.get("detection", {})
    bed_type = (
        entry.data.get(CONF_BED_TYPE)
        if entry is not None
        else detection.get("bed_type")
    )
    protocol_variant = (
        entry.data.get(CONF_PROTOCOL_VARIANT)
        if entry is not None
        else None
    )
    pairing_required = bool(bed_type and requires_pairing(bed_type, protocol_variant))
    probe_uuids = {uuid.lower() for uuid in DEVICE_INFO_CHARS.values()}
    successful_probes: list[str] = []
    authentication_errors: list[dict[str, Any]] = []

    for service in diagnostics_report.get("gatt_services", []):
        for characteristic in service.get("characteristics", []):
            uuid = str(characteristic.get("uuid", "")).lower()
            read_error = characteristic.get("read_error")
            if isinstance(read_error, str) and is_ble_authentication_error(
                Exception(read_error)
            ):
                authentication_errors.append(
                    {
                        "uuid": characteristic.get("uuid"),
                        "handle": characteristic.get("handle"),
                        "error": read_error,
                    }
                )
            if uuid in probe_uuids and characteristic.get("read_result") is not None:
                successful_probes.append(characteristic.get("uuid"))

    if not pairing_required:
        status = "not_required"
    elif authentication_errors:
        status = "authentication_failed"
    elif successful_probes:
        status = "verified"
    else:
        status = "unverified"

    saved_bond = (
        entry.data.get(CONF_BLE_BOND_ESTABLISHED) if entry is not None else None
    )
    pairing_supported = getattr(coordinator, "pairing_supported", None)
    if not isinstance(pairing_supported, bool):
        pairing_supported = None

    device = diagnostics_report.get("device", {})
    preferred = (
        entry.data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO)
        if entry is not None
        else ADAPTER_AUTO
    )
    selected = device.get("selected_source")
    actual = device.get("actual_source")
    coordinator_pairing = getattr(coordinator, "pairing_diagnostics", None)
    base_pairing = _get_pairing_info(
        entry,
        coordinator if isinstance(coordinator_pairing, dict) else None,
        diagnostic_backend=device.get("pairing", {}),
    )

    return {
        **base_pairing,
        "required": pairing_required,
        "status": status,
        "bed_type": bed_type,
        "protocol_variant": protocol_variant,
        "configured_bond_marker": saved_bond,
        "configured_bond_conflicts_with_capture": bool(
            saved_bond is True and authentication_errors
        ),
        "coordinator_pairing_supported": pairing_supported,
        "backend_flags": device.get("pairing", {}),
        "auth_gated_probe": {
            "successful_characteristics": successful_probes,
            "authentication_errors": authentication_errors,
        },
        "source": {
            "preferred": preferred,
            "selected": selected,
            "actual": actual,
            "matches_preference": (
                None
                if not preferred or preferred == ADAPTER_AUTO or actual is None
                else actual == preferred
            ),
        },
    }

def _build_evidence_summary(
    *,
    capture_duration: int,
    include_logs: bool,
    recent_logs: list[dict[str, str]],
    diagnostic_report: dict[str, Any],
    reproduction_command_trace: list[dict[str, Any]],
    pairing: dict[str, Any],
    bluetooth_info: dict[str, Any],
    configured: bool,
    controller: dict[str, Any],
    pairing_logs: list[dict[str, str]] | None = None,
    pairing_logs_truncated: bool = False,
) -> dict[str, Any]:
    """Summarize whether the bundle contains enough evidence to act on."""
    if pairing_logs is None:
        pairing_logs = []
    command_count = len(diagnostic_report.get("command_trace", []))
    reproduction_command_count = len(reproduction_command_trace)
    notification_count = diagnostic_report.get("notification_summary", {}).get(
        "total_notifications", 0
    )
    log_failure = next(
        (
            log
            for log in recent_logs
            if log.get("name") == DOMAIN
            and log.get("message", "").startswith("Could not read ")
        ),
        None,
    )
    log_capture_failed = log_failure is not None
    log_capture_error = log_failure.get("log_read_error") if log_failure else None
    # "missing" (logging likely off) vs "unreadable" (permissions/log path):
    # only the first is fixed by configuring `logger:`.
    log_capture_reason = log_failure.get("log_read_reason") if log_failure else None
    proxy_log_entry_count = sum(
        len(entries)
        for proxy_log in [
            *bluetooth_info.get("proxy_logs", []),
            *bluetooth_info.get("pairing_proxy_logs", []),
        ]
        if isinstance((entries := proxy_log.get("entries")), list)
    )
    if not include_logs:
        log_status = "not_requested"
    elif proxy_log_entry_count or (recent_logs and not log_capture_failed):
        log_status = "available"
    elif log_capture_failed:
        log_status = "unavailable"
    else:
        log_status = "empty"

    warnings: list[str] = []
    if configured and reproduction_command_count == 0:
        warnings.append(
            "No user command reproduction was captured. Retry at least one failed "
            "Home Assistant command before generating the bundle."
        )
    if capture_duration > 0 and not notification_count:
        subscriptions = [
            char.get("notify_subscription", {})
            for service in diagnostic_report.get("gatt_services", [])
            for char in service.get("characteristics", [])
            if char.get("notify_subscription", {}).get("attempted")
        ]
        if diagnostic_report.get("gatt_services") == []:
            warnings.append(
                "No usable GATT services were captured. The bundle was saved, but "
                "the Bluetooth connection/service discovery did not succeed."
            )
        elif subscriptions and not any(item.get("success") for item in subscriptions):
            warnings.append(
                "No BLE notification subscription succeeded. The bundle was saved, "
                "but remote activity could not be captured. See the subscription errors."
            )
        else:
            warnings.append(
                "No BLE notifications were captured. Operate the physical remote during "
                "the capture window when protocol traffic is needed."
            )
    if pairing_logs_truncated:
        warnings.append("The pairing attempt produced more than 200 HA log entries; its earliest entries were dropped.")
    if log_status == "not_requested":
        warnings.append("Recent logs were not requested for this bundle.")
    elif log_status == "unavailable" and log_capture_reason == "unreadable":
        warnings.append(
            f"The Home Assistant log file could not be read ({log_capture_error}), "
            "so the bundle contains no log. Check the file's permissions and the "
            "configured log path."
        )
    elif log_status == "unavailable":
        # Deliberately not `logger:` - that only sets levels and never installs a
        # file handler, so it cannot help an install that logs to stdout.
        warnings.append(
            "No Home Assistant log file was found, so the bundle contains no log "
            f"({log_capture_error}). Use the integration's Enable debug logging "
            "action, reproduce the problem, then disable it to download the log."
        )
    elif log_status == "empty":
        warnings.append("No relevant Adjustable Bed or Bluetooth log entries were found.")
    if pairing.get("configured_bond_conflicts_with_capture"):
        warnings.append(
            "The saved bond marker says paired, but this capture observed an "
            "unauthenticated GATT link on the selected source."
        )
    if configured and not controller.get("initialized"):
        warnings.append("The controller was not initialized when the bundle was assembled.")

    selected_source = pairing.get("source", {}).get("actual") or pairing.get(
        "source", {}
    ).get("selected")
    for scanner in bluetooth_info.get("scanners", []):
        if scanner.get("source") != selected_source:
            continue
        proxy = scanner.get("esphome_proxy")
        if isinstance(proxy, dict) and proxy.get("available") is False:
            warnings.append("The selected ESPHome Bluetooth proxy reports unavailable.")
        if include_logs and isinstance(proxy, dict) and not any(
            row.get("source") == selected_source for row in bluetooth_info.get("proxy_logs", [])
        ):
            warnings.append("The selected ESPHome proxy was not available for log capture when the bundle started.")
        bluetooth_status = proxy.get("bluetooth", {}) if isinstance(proxy, dict) else {}
        if bluetooth_status.get("connections_free") == 0:
            warnings.append("The selected ESPHome proxy has no free BLE connection slots.")

    for origin, proxy_logs in (
        ("current capture", bluetooth_info.get("proxy_logs", [])),
        ("retained pairing attempt", bluetooth_info.get("pairing_proxy_logs", [])),
    ):
        for proxy_log in proxy_logs:
            if proxy_log.get("status") != "available":
                warnings.append(
                    f"ESPHome Bluetooth log capture ({origin}) for "
                    f"{proxy_log.get('source', 'unknown source')}: "
                    f"{proxy_log.get('status')} ({proxy_log.get('reason', 'no Bluetooth messages received')})."
                )

    return {
        "command_trace_count": command_count,
        "reproduction_command_trace_count": reproduction_command_count,
        "non_reproduction_command_trace_count": max(
            0, command_count - reproduction_command_count
        ),
        "notification_count": notification_count,
        "log_capture_status": log_status,
        "log_capture_reason": log_capture_reason,
        "log_capture_error": log_capture_error,
        "recent_log_entry_count": len(recent_logs),
        "pairing_log_entry_count": len(pairing_logs),
        "pairing_log_truncated": pairing_logs_truncated,
        "proxy_log_entry_count": proxy_log_entry_count,
        "usable_recent_log_entry_count": 0 if log_capture_failed else len(recent_logs),
        "pairing_status": pairing.get("status"),
        "complete": not warnings,
        "warnings": warnings,
    }


def _compact_scanner_diagnostics(value: dict[str, Any]) -> dict[str, Any]:
    """Drop large advertisement inventories while preserving scanner health."""
    return {
        str(key): _json_friendly(item)
        for key, item in value.items()
        if not any(
            fragment in str(key).lower()
            for fragment in _OMITTED_SCANNER_DIAGNOSTIC_FRAGMENTS
        )
    }


def _json_friendly(value: Any) -> Any:
    """Convert diagnostic values to stable JSON-friendly primitives."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {str(key): _json_friendly(item) for key, item in value.items()}
    if isinstance(value, list | tuple | set):
        return [_json_friendly(item) for item in value]
    return str(value)


def _simple_value(value: Any) -> Any:
    """Return the scalar value of enums used by Home Assistant APIs."""
    if isinstance(value, Enum):
        return value.value
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)


def _api_version(value: Any) -> dict[str, int] | str | None:
    """Serialize an ESPHome API version without importing optional modules."""
    if value is None:
        return None
    major = getattr(value, "major", None)
    minor = getattr(value, "minor", None)
    if isinstance(major, int) and isinstance(minor, int):
        return {"major": major, "minor": minor}
    return str(value)


def _build_connection_info_from_diagnostics(diagnostics_report: dict[str, Any]) -> dict[str, Any]:
    """Build connection info for a raw-address run."""
    gatt_services = diagnostics_report.get("gatt_services", [])
    return {
        "is_connected": False,
        "is_connecting": False,
        "mtu_size": None,
        "services_discovered": len(gatt_services),
        "service_uuids": [uuid for service in gatt_services if (uuid := service.get("uuid")) is not None],
    }


def _build_raw_adapter_info(diagnostics_report: dict[str, Any]) -> dict[str, Any]:
    """Build adapter details for raw-address runs."""
    device = diagnostics_report.get("device", {})
    return {
        "preferred": "auto",
        "actual": device.get("actual_source"),
        "available": device.get("visible_sources", []),
    }


def _build_profile_section(entry: ConfigEntry | None, address: str) -> dict[str, Any] | None:
    """Return the stored profile ids and the schema 5 migration record.

    The record keeps the schema the entry came from and the saved fields each
    id was derived from. A paired entry lists every side; ``targeted`` marks
    the sides this bundle's address reaches (both, for a single-address pair).
    """
    if entry is None:
        return None
    section: dict[str, Any] = {
        "schema_version": entry.version,
        "schema_minor_version": entry.minor_version,
        "profile_id": entry.data.get(CONF_PROFILE_ID),
        "migration": entry.data.get(CONF_PROFILE_MIGRATION),
    }
    if children := iter_children(entry.data):
        target = address.upper()
        section["sides"] = {
            str(child.get(CONF_SIDE)): {
                "profile_id": child.get(CONF_PROFILE_ID),
                "targeted": str(child.get(CONF_ADDRESS, "")).upper() == target,
            }
            for child in children
        }
    return section


def _empty_integration_info(address: str) -> dict[str, Any]:
    """Return a standardized integration section for raw-address runs."""
    return {
        "entry_id": None,
        "version": None,
        "title": None,
        "bed_type": None,
        "protocol_variant": None,
        "motor_count": None,
        "has_massage": None,
        "disable_angle_sensing": None,
        "preferred_adapter": None,
        "ble_bond_established": None,
        "address": address,
        "kaidi_room_id": None,
        "kaidi_target_vaddr": None,
        "kaidi_product_id": None,
        "kaidi_sofa_acu_no": None,
        "kaidi_adv_type": None,
        "kaidi_resolved_variant": None,
        "kaidi_variant_source": None,
        "configured_device": False,
    }


def save_support_bundle(hass: HomeAssistant, report: dict[str, Any], address: str) -> Path:
    """Save the support bundle to a JSON file in the config directory."""
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    # The file name is published with the file: only the manufacturer prefix.
    address_safe = address.replace(":", "").lower()[:6]
    # The random part keeps two captures in the same second apart.
    filename = f"adjustable_bed_support_bundle_{address_safe}_{timestamp}_{token_hex(3)}.json"

    config_dir = Path(hass.config.config_dir)
    filepath = config_dir / filename

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, default=str)

    _LOGGER.info("Support bundle saved to %s", filepath)
    _prune_saved_bundles(config_dir)
    return filepath


def _prune_saved_bundles(config_dir: Path) -> None:
    """Keep only the newest bundles; older ones would sit in every backup."""
    saved: list[tuple[float, Path]] = []
    for path in config_dir.iterdir():
        if is_bundle_filename(path.name):
            # A concurrent save may have pruned it already.
            with suppress(FileNotFoundError):
                saved.append((path.stat().st_mtime, path))
    saved.sort(reverse=True)
    for _mtime, path in saved[MAX_SAVED_BUNDLES:]:
        path.unlink(missing_ok=True)
