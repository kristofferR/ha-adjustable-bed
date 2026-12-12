"""Best-effort Bluetooth evidence for failed connections and support reports."""

import logging

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothReachabilityIntent
from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


def connection_reachability(hass: HomeAssistant, address: str) -> str | None:
    """Describe the current paths without masking the original connection error.

    The returned prose is for humans only, never a routing or retry input.
    Exporters must apply their normal report redaction to it.
    """
    try:
        return bluetooth.async_address_reachability_diagnostics(
            hass, address, BluetoothReachabilityIntent.CONNECTION
        )
    except Exception:  # A missing/unloading Bluetooth manager is valid here.
        _LOGGER.debug("Bluetooth reachability diagnostics unavailable", exc_info=True)
        return None


def seen_by_connectable_scanner(hass: HomeAssistant, address: str) -> bool:
    """Return whether any connectable scanner currently has this receiver.

    Home Assistant raises the same "no backend with an available connection
    slot" error when every path is out of slots and when no connectable scanner
    sees the receiver at all. Only a receiver some scanner can see is slot
    pressure. An unknown answer keeps the slot reading.
    """
    try:
        return bool(
            bluetooth.async_scanner_devices_by_address(hass, address.upper(), connectable=True)
        )
    except Exception:  # A missing/unloading Bluetooth manager is valid here.
        _LOGGER.debug("Connectable scanner lookup unavailable", exc_info=True)
        return True
