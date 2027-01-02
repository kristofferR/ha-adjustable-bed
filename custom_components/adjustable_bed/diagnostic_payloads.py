"""Shared payload formatting helpers for diagnostics and support bundles."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import CONF_ADDRESS

from .bluetooth_transport import advertised_local_name
from .codec import ai_zhimian, zleep
from .const import BED_TYPE_MASSAGE_MATTRESS, CONF_BED_TYPE, DOMAIN
from .profiles import ai_zhimian as zhimian_profile
from .profiles import delavender, massage_mattress, mok_planet

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
    from homeassistant.core import HomeAssistant

# Manufacturer records no export may contain: HomeLink's registration keys and
# sleep data, the device address in ZLEEP AI's and the serial number that is Mok Planet's.
PRIVATE_COMPANIES: Final = frozenset({0xFFF0, zleep.COMPANY, mok_planet.COMPANY})

MAX_ASCII_PREVIEW_LENGTH = 64
MAX_REPEATED_PAYLOADS = 5


def private_record(company: int, payload: bytes) -> bool:
    """Match the record, not the whole company, for shared AI智眠 identifiers."""
    return company in PRIVATE_COMPANIES or ai_zhimian.matches(company, payload)


def public_manufacturer_data(data: Mapping[int, bytes] | None) -> dict[int, bytes]:
    """Keep identifiers out of raw exports and derived fields such as company IDs."""
    return {k: v for k, v in (data or {}).items() if not private_record(k, v)}


def private_identity_addresses(hass: HomeAssistant) -> set[str]:
    """Include unloaded entries and nearby mattresses in another bed's capture."""
    return {
        address.upper()
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.data.get(CONF_BED_TYPE) == BED_TYPE_MASSAGE_MATTRESS
        and isinstance(address := entry.data.get(CONF_ADDRESS), str)
    }


def private_receiver_name(name: object) -> bool:
    """Names whose manufacturer record may be the receiver's identifier."""
    return massage_mattress.has_identity(name) or delavender.matches_prefix(name)


def private_advertisement_identity(info: BluetoothServiceInfoBleak) -> bool:
    """The manufacturer record can identify the receiver across scanner aliases."""
    names = (
        getattr(info, "name", None),
        getattr(getattr(info, "device", None), "name", None),
        advertised_local_name(info),
    )
    return any(map(private_receiver_name, names))


def public_advertisement_records(
    info: BluetoothServiceInfoBleak | None, *, bed_type: str | None = None
) -> dict[int, bytes]:
    """Some receivers use their whole manufacturer record as a stable ID."""
    if (
        info is None
        or bed_type == BED_TYPE_MASSAGE_MATTRESS
        or not isinstance(records := getattr(info, "manufacturer_data", None), Mapping)
        or private_advertisement_identity(info)
    ):
        return {}
    return public_manufacturer_data(records)


def scan_hints(info: BluetoothServiceInfoBleak) -> dict[str, dict[str, str | int]]:
    """Possible app matches for the diagnostic browser and reports only."""
    return {**zhimian_profile.scan_hints(info), **delavender.scan_hints(info)}


def payload_length(data: bytes | bytearray | memoryview | None) -> int | None:
    """Return payload length in bytes."""
    if data is None:
        return None
    return len(bytes(data))


def payload_ascii_preview(
    data: bytes | bytearray | memoryview | None,
    *,
    max_length: int = MAX_ASCII_PREVIEW_LENGTH,
) -> str | None:
    """Return a safe ASCII preview when the payload is printable."""
    if data is None:
        return None

    payload = bytes(data)
    if not payload:
        return ""

    if not all(32 <= byte <= 126 or byte in (9, 10, 13) for byte in payload):
        return None

    preview = payload.decode("ascii", errors="ignore")
    if len(preview) > max_length:
        return preview[:max_length] + "..."
    return preview


def format_payload(
    data: bytes | bytearray | memoryview | None,
    *,
    include_raw_hex_key: bool = False,
) -> dict[str, Any] | None:
    """Return a consistent payload representation."""
    if data is None:
        return None

    payload = bytes(data)
    formatted: dict[str, Any] = {
        "hex": payload.hex(),
        "length": len(payload),
        "ascii_preview": payload_ascii_preview(payload),
    }
    if include_raw_hex_key:
        formatted["data_hex"] = formatted["hex"]
    return formatted


def format_mapping_payloads(mapping: dict[Any, bytes] | None) -> dict[str, dict[str, Any]]:
    """Return a consistent payload mapping representation."""
    if not mapping:
        return {}
    return {
        str(key): format_payload(value) or {"hex": "", "length": 0, "ascii_preview": ""}
        for key, value in mapping.items()
        if not isinstance(key, int) or not private_record(key, value)
    }


def summarize_repeated_payloads(
    payloads: Sequence[bytes | bytearray | memoryview],
    *,
    limit: int = MAX_REPEATED_PAYLOADS,
) -> list[dict[str, Any]]:
    """Return the most common payloads with counts."""
    counter = Counter(bytes(payload).hex() for payload in payloads)
    repeated: list[dict[str, Any]] = []

    for payload_hex_value, count in counter.most_common(limit):
        payload = bytes.fromhex(payload_hex_value)
        repeated.append(
            {
                "count": count,
                "payload": format_payload(payload),
            }
        )

    return repeated


def new_connection_attempt_details(attempt: int, preferred_adapter: str) -> dict[str, Any]:
    """Return a fresh connection-attempt details dict.

    Used by both ``coordinator.py`` and ``ble_diagnostics.py`` so the
    schema stays in sync.
    """
    return {
        "attempt": attempt,
        "started_at": datetime.now(UTC).isoformat(),
        "preferred_adapter": preferred_adapter,
        "selected_source": None,
        "actual_source": None,
        "selected_rssi": None,
        "selected_connectable": None,
        "non_connectable_fallback_used": False,
        "visible_sources": [],
        "lookup_elapsed_seconds": None,
        "connect_elapsed_seconds": None,
        "total_elapsed_seconds": None,
        "error": None,
        "error_type": None,
        "error_category": None,
        "pairing": {
            "required": None,
            "requested": None,
            "decision": None,
            "adapter_pairing_supported": None,
            "bond_marker_before_attempt": None,
            "bond_marker_after_detection": None,
            "os_bond_reported": None,
            "transient_skip_was_set": None,
            "connection_result": None,
            "error": None,
            "error_type": None,
            "bond_verification": None,
        },
        "service_discovery": {
            "attempted": False,
            "success": None,
            "service_count": None,
        },
        "result": "started",
    }
