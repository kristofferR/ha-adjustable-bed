"""AI智眠 scan hints for support reports. The names and services are shared."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from ..codec import ai_zhimian as wire

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

PREFIXES: Final = ("YZM", "MIF", "XG0")
_SERVICES: Final = {"00003000-0606-0505-0404-030302020101", "0000ffe0-0000-1000-8000-00805f9b34fb"}


def scan_hints(info: BluetoothServiceInfoBleak) -> dict[str, dict[str, int | str]]:
    """Report the app's interpretation only, never select a controller from these hints."""
    name = info.name
    if not isinstance(name, str) or not name.upper().startswith(PREFIXES):
        return {}
    if not any(str(uuid).lower() in _SERVICES for uuid in info.service_uuids or ()):
        return {}

    records = [
        (company, payload)
        for company, payload in (info.manufacturer_data or {}).items()
        if wire.matches(company, payload)
    ]
    hints: dict[str, int | str] = {"app_candidate": "AI智眠"}
    version = None
    if records:
        hints["protocol_version"] = 3
        # HA can combine packets and the source record order is lost.
        if len(records) == 1:
            version = wire.bed_version(*records[0])
    elif name.upper().startswith(("YZM", "XG0")):
        hints["protocol_version"] = 2
        component = name.partition("-")[2].partition("-")[0][:2]
        if len(component) == 2:
            version = {"B2": 112, "4C": 412, "3A": 310}.get(component)
            if version is None and component.isascii() and component[0].isdigit():
                version = int(component if component.isdigit() else component[0])
    if version is not None:
        hints["bed_version"] = version
    return {"ai_zhimian_scan": hints}
