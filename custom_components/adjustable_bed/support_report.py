"""Support report generation for the Adjustable Bed integration."""

from __future__ import annotations

import logging
import os
import stat
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant

from .adapter import find_service_info_by_address
from .beds.kaidi.protocol import extract_kaidi_advertisement, kaidi_advertisement_to_dict
from .bluetooth_diagnostics import connection_reachability
from .const import (
    CONF_BED_TYPE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_KAIDI_ADV_TYPE,
    CONF_KAIDI_PRODUCT_ID,
    CONF_KAIDI_RESOLVED_VARIANT,
    CONF_KAIDI_ROOM_ID,
    CONF_KAIDI_SOFA_ACU_NO,
    CONF_KAIDI_TARGET_VADDR,
    CONF_KAIDI_VARIANT_SOURCE,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    connection_gated_by_bond,
    requires_pairing,
)
from .diagnostic_payloads import public_advertisement_records
from .profiles.ai_zhimian import scan_hints
from .support_logs import DATA_SUPPORT_LOGS

if TYPE_CHECKING:
    from .paired_coordinator import BedChild

_LOGGER = logging.getLogger(__name__)

def _get_system_info(hass: HomeAssistant, integration_version: str) -> dict[str, Any]:
    """Get system information."""
    return {
        "integration_version": integration_version,
        "home_assistant_version": HA_VERSION,
        "python_version": sys.version,
        "os": sys.platform,
        "timezone": str(hass.config.time_zone),
    }


def _get_integration_info(entry: ConfigEntry) -> dict[str, Any]:
    """Get integration configuration info."""
    return {
        "entry_id": entry.entry_id,
        "version": entry.version,
        "title": entry.title,
        "bed_type": entry.data.get(CONF_BED_TYPE),
        "protocol_variant": entry.data.get(CONF_PROTOCOL_VARIANT, "auto"),
        "motor_count": entry.data.get(CONF_MOTOR_COUNT),
        "has_massage": entry.data.get(CONF_HAS_MASSAGE),
        "disable_angle_sensing": entry.data.get(CONF_DISABLE_ANGLE_SENSING),
        "preferred_adapter": entry.data.get(CONF_PREFERRED_ADAPTER),
        "ble_bond_established": entry.data.get(CONF_BLE_BOND_ESTABLISHED),
        "address": entry.data.get(CONF_ADDRESS),
        "kaidi_room_id": entry.data.get(CONF_KAIDI_ROOM_ID),
        "kaidi_target_vaddr": entry.data.get(CONF_KAIDI_TARGET_VADDR),
        "kaidi_product_id": entry.data.get(CONF_KAIDI_PRODUCT_ID),
        "kaidi_sofa_acu_no": entry.data.get(CONF_KAIDI_SOFA_ACU_NO),
        "kaidi_adv_type": entry.data.get(CONF_KAIDI_ADV_TYPE),
        "kaidi_resolved_variant": entry.data.get(CONF_KAIDI_RESOLVED_VARIANT),
        "kaidi_variant_source": entry.data.get(CONF_KAIDI_VARIANT_SOURCE),
    }


def _get_connection_info(coordinator: BedChild) -> dict[str, Any]:
    """Get connection state information."""
    is_connected = coordinator.is_connected
    client = coordinator.client

    info: dict[str, Any] = {
        "is_connected": is_connected,
        "is_connecting": coordinator.is_connecting,
    }

    if client and is_connected:
        info.update(
            {
                "mtu_size": getattr(client, "mtu_size", None),
                "services_discovered": len(list(client.services)) if client.services else 0,
            }
        )

        # Get service UUIDs
        if client.services:
            info["service_uuids"] = [str(service.uuid) for service in client.services]

    return info


def _get_pairing_info(
    entry: ConfigEntry | None,
    coordinator: BedChild | None = None,
    *,
    diagnostic_backend: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Consolidate integration and Bluetooth-backend pairing diagnostics."""
    if coordinator is not None:
        info = coordinator.pairing_diagnostics
    else:
        bed_type = entry.data.get(CONF_BED_TYPE) if entry is not None else None
        protocol_variant = (
            entry.data.get(CONF_PROTOCOL_VARIANT) if entry is not None else None
        )
        info = {
            "required": requires_pairing(bed_type, protocol_variant) if bed_type else None,
            "connection_gated_by_bond": (
                connection_gated_by_bond(bed_type, protocol_variant) if bed_type else None
            ),
            "persisted_bond_marker": (
                bool(entry.data.get(CONF_BLE_BOND_ESTABLISHED, False))
                if entry is not None
                else None
            ),
            "runtime_bond_established": None,
            "adapter_pairing_supported": None,
            "transient_skip_next_attempt": None,
            "bond_probe_timed_out": None,
            "last_bond_verification": None,
            "backend_reports": [],
            "connection_attempts": [],
        }

    if diagnostic_backend is not None:
        info["diagnostic_backend"] = dict(diagnostic_backend)
    return info


def _get_controller_info(coordinator: BedChild) -> dict[str, Any]:
    """Get controller information."""
    info: dict[str, Any] = {"initialized": coordinator.controller is not None}

    if coordinator.controller:
        controller = coordinator.controller
        info.update(
            {
                "class": type(controller).__name__,
                "characteristic_uuid": controller.control_characteristic_uuid,
            }
        )

        # Whatever the connect-time protocol handshake resolved to (capabilities,
        # authentication state, ...). Empty for controllers with no handshake.
        protocol_state = controller.protocol_diagnostics
        if protocol_state:
            info["protocol_state"] = protocol_state

    return info


async def _get_bluetooth_info(
    hass: HomeAssistant, coordinator: BedChild
) -> dict[str, Any]:
    """Get Bluetooth adapter and advertisement information."""
    info: dict[str, Any] = {"reachability": connection_reachability(hass, coordinator.address)}

    # Get last known advertisement data
    service_info, service_info_connectable = find_service_info_by_address(
        hass,
        coordinator.address,
        allow_non_connectable=True,
    )
    if service_info:
        # Guard against None values for optional BLE advertisement fields
        service_uuids = service_info.service_uuids or []
        manufacturer_data = public_advertisement_records(service_info, bed_type=coordinator.bed_type)
        service_data = service_info.service_data or {}

        info["last_advertisement"] = {
            **scan_hints(service_info),
            "captured_at": datetime.now(UTC).isoformat(),
            "device_name": service_info.name,
            "rssi": getattr(service_info, "rssi", None),
            "service_uuids": [str(uuid) for uuid in service_uuids],
            "manufacturer_data": {
                str(k): bytes(v).hex()
                for k, v in manufacturer_data.items()
            },
            "service_data": {str(k): bytes(v).hex() for k, v in service_data.items()},
            "connectable": service_info_connectable,
        }
        kaidi_advertisement = extract_kaidi_advertisement(manufacturer_data)
        if kaidi_advertisement is not None:
            info["last_advertisement"]["kaidi"] = kaidi_advertisement_to_dict(
                kaidi_advertisement
            )
        # Include source info (adapter/proxy)
        if hasattr(service_info, "source"):
            info["last_advertisement"]["source"] = service_info.source
    else:
        info["last_advertisement"] = None

    # Get scanner/adapter info if available
    try:
        # Use async_current_scanners which is available in modern HA versions
        scanners = bluetooth.async_current_scanners(hass)
        info["scanners"] = [
            {
                "source": getattr(scanner, "source", "unknown"),
                "name": getattr(scanner, "name", "unknown"),
                "scanning": getattr(scanner, "scanning", None),
                "connector": type(getattr(scanner, "connector", None)).__name__
                if hasattr(scanner, "connector")
                else None,
            }
            for scanner in scanners
        ]
    except Exception as err:
        info["scanners_error"] = str(err)

    return info


class _NotARegularFile(OSError):
    """The log path exists but is a FIFO, device, or similar."""


def _open_regular_file(log_path: str) -> int:
    """Open ``log_path`` read-only and return a validated file descriptor.

    Raises ``_NotARegularFile`` for a FIFO or device and ``OSError`` for
    anything else; the caller owns the descriptor on success.

    This is the one copy of the hang-prevention rule, because two copies of
    safety-critical logic drift. ``O_NONBLOCK`` stops a FIFO open from waiting
    for a writer, and ``fstat`` describes the object actually opened, so the
    type check cannot be raced by a path swapped after a bare ``stat``.
    """
    # Check before opening as well as after. O_NONBLOCK keeps *us* from waiting
    # on a FIFO, but opening its read end can release a writer that was blocked
    # waiting for a reader, and closing again immediately can then hand that
    # writer EPIPE - disrupting the very log stream this is inspecting. Refuse
    # special files without touching them.
    # stat, not lstat: a symlink pointing at a real log file is a legitimate
    # setup and must be followed, while a symlink to a FIFO resolves to the FIFO
    # and is refused on its own merits.
    if not stat.S_ISREG(os.stat(log_path).st_mode):
        raise _NotARegularFile(f"{log_path} is not a regular file")

    fd = os.open(log_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        # Re-check on the descriptor: the pre-check above races with anything
        # that could swap the path between the two calls.
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _NotARegularFile(f"{log_path} is not a regular file")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _probe_log_file(log_path: str) -> tuple[bool, str | None, str | None]:
    """Return ``(available, reason, error)`` for the Home Assistant log file.

    Runs in an executor (blocking file I/O). ``reason`` is ``"missing"``,
    ``"not_a_file"`` or ``"unreadable"`` when the file cannot be used.

    ``os.stat`` comes first and the file is never read. If the path is a FIFO or
    a device - which is exactly what a container redirecting its logs to stdout
    can leave behind - then ``open()`` alone blocks until a writer appears, and
    a read would also consume a byte of somebody else's stream. Statting cannot
    block, so the hazard is settled before anything is opened.
    """
    try:
        fd = _open_regular_file(log_path)
    except FileNotFoundError as err:
        return False, "missing", str(err)
    except _NotARegularFile as err:
        return False, "not_a_file", str(err)
    except OSError as err:
        # Covers fstat as well as open: every failure has to degrade into a
        # reason, because the caller probes outside its own error handling.
        return False, "unreadable", str(err)

    try:
        size = os.fstat(fd).st_size
    except OSError as err:
        return False, "unreadable", str(err)
    finally:
        os.close(fd)

    if size == 0:
        # A left-over empty file while the running instance logs to stdout is
        # readable but will never yield evidence, so readability alone is not
        # proof that logs will be captured. Home Assistant writes its startup
        # banner immediately, so an empty file means nothing is writing here.
        # Deliberately no mtime "liveness" check: a quiet instance can go a long
        # time without a record, and a threshold would misreport it.
        return False, "empty_file", f"{log_path} is empty"
    return True, None, None


async def async_check_log_file(hass: HomeAssistant) -> dict[str, Any]:
    """Check memory capture availability, falling back to a safe disk probe."""
    if DATA_SUPPORT_LOGS in hass.data:
        return {"available": True, "reason": None, "path": "memory", "error": None}
    log_path = hass.config.path("home-assistant.log")
    # Uses Home Assistant's shared executor, deliberately.
    #
    # os.open on a wedged network or FUSE mount cannot be cancelled, so no
    # arrangement here can free the worker; the only question is which pool it
    # is stranded in. A private executor would
    # instead leave a thread that concurrent.futures joins at interpreter
    # shutdown, which can block a clean Home Assistant restart: strictly worse.
    # The caller's timeout is what keeps the *service* responsive.
    available, reason, error = await hass.async_add_executor_job(
        _probe_log_file, log_path
    )
    return {
        "available": available,
        "reason": reason,
        "path": log_path,
        "error": error,
    }


def build_missing_log_notice(
    reason: str | None, error: str | None, *, future: bool = False
) -> str:
    """Explain a bundle that has (or will have) no logs, and how to fix it.

    Shared by the pre-capture warning and the finished-bundle notification so
    both give the same remedy. Note what is deliberately absent: telling the
    user to configure `logger:`. That only sets levels; it does not create a
    file handler, so it cannot help an install that logs to stdout.
    """
    headline = (
        "⚠️ **This bundle will contain no logs.**"
        if future
        else "⚠️ **This bundle contains no logs.**"
    )
    if reason == "unreadable":
        return (
            f"{headline} The Home Assistant log file could not be read "
            f"(`{error}`), so the reason a command failed is usually not "
            "recoverable from it. Check the file's permissions and the "
            "configured log path, then run this service again."
        )
    return (
        f"{headline} Home Assistant is not writing a `home-assistant.log` file "
        "(common on container installs that log to stdout), so the reason a "
        "command failed is usually not recoverable from it.\n\n"
        "Use **Settings → Devices & services → Adjustable Bed → ⋮ → "
        "Enable debug logging** instead, reproduce the problem, then "
        "**Disable debug logging** to download the captured log and attach it "
        "alongside this bundle. The full log is also available under "
        "**Settings → System → Logs → Load full logs**."
    )
