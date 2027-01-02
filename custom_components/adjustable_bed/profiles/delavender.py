"""Delavender AI 1.7 scan and screen choices, for diagnostics only."""

from __future__ import annotations

from copy import copy
from typing import TYPE_CHECKING, Final

from bluetooth_data_tools import parse_advertisement_data

from ..bluetooth_transport import advertised_local_name, is_mac_like_name

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

SERVICE: Final = "8653000a-43e6-47b7-9cb0-5fc21d4ae340"
NOTIFY: Final = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
WRITE: Final = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
PREFIXES: Final = ("M3", "M6", "H1", "D4", "D2", "L2")
# More specific names override the first M61–M68 pass. MSG2 never passes the scan.
_MODELS: Final = {
    "M33S": 9,
    **{f"M6{i}S": 9 + i for i in range(1, 10)},
    **{f"H12{i}": 18 + i for i in range(1, 9)},
    **{f"D2{i}": 26 + i for i in range(1, 9)},
    "L2": 35,
    **{f"M6{i}": i for i in range(1, 9)},
}


def matches_prefix(name: object) -> bool:
    # HA can substitute an address starting with D2 or D4 for a missing name.
    return isinstance(name, str) and name.startswith(PREFIXES) and not is_mac_like_name(name)


def without_receiver_id(info: BluetoothServiceInfoBleak) -> BluetoothServiceInfoBleak:
    """Keep the ID out of company-based detection without changing HA's cached scan."""
    clean = copy(info)
    clean.manufacturer_data = {}
    return clean


def private_advertisement(info: BluetoothServiceInfoBleak) -> bool:
    """Cached names can still identify sensitive records, even without a scan match."""
    return (
        matches_prefix(getattr(info, "name", None))
        or matches_prefix(getattr(getattr(info, "device", None), "name", None))
        or matches_prefix(advertised_local_name(info))
    )


def candidate_name(info: BluetoothServiceInfoBleak) -> str | None:
    """The peripheral needs a name, but only the advertised local name selects a model."""
    if not getattr(info, "manufacturer_data", None) or not isinstance(
        getattr(getattr(info, "device", None), "name", None), str
    ):
        return None
    # HA can merge records from an older packet into the current scan.
    if isinstance(raw := getattr(info, "raw", None), bytes):
        packet = parse_advertisement_data((raw,))
        name = packet.local_name if packet.manufacturer_data else None
    else:
        if not getattr(getattr(info, "advertisement", None), "manufacturer_data", None):
            return None
        name = advertised_local_name(info)
    return name if matches_prefix(name) else None


def scan_hints(info: BluetoothServiceInfoBleak) -> dict[str, dict[str, str | int]]:
    """Describe app screens, never physical actuators, values or a confirmed controller."""
    if not (name := candidate_name(info)):
        return {}
    model = next((prefix for prefix in _MODELS if name.startswith(prefix)), None)
    kind = _MODELS[model] if model else 0
    single = kind in (9, 13, 15, 16, 17, 18)
    hints: dict[str, str | int] = {
        "app_candidate": "Delavender AI",
        "model_prefix": model or name[:2],
        "app_type": kind,
        "electric_tab": kind in (3, 4, 9, 12, 14, 15, 16, 21, 23, 24, 25, 28, 30, 32, 34),
        "alarm_side_picker": not (10 <= kind <= 18 or kind == 35),
        "vitals_panel": single or kind in (24, 25, 26),
    }
    if kind != 9:  # M33S leaves the previous heating visibility unchanged.
        hints["heating_tab"] = kind in (5, 13, 14, 15, 18, 22, 23, 24, 29, 30, 33, 34)
    if kind == 35:
        hints.update(
            layout="two bags",
            pressure_sides="no pressure panel",
            firmness_zones="left and right bags",
            alarms=False,
        )
    elif single:
        hints.update(layout="single", pressure_sides="left only")
    else:
        # The pressure picker can be hidden while both adjustment groups remain.
        hidden = name.startswith("M6") and "S" in name
        hints.update(layout="dual", pressure_sides="picker hidden" if hidden else "left and right")
    if 1 <= kind <= 8:
        hints["firmness_zones"] = "shoulder, back, waist per side"
    elif kind == 9:
        hints["firmness_zones"] = "shoulder, waist, buttock"
    elif 10 <= kind <= 26:
        zones = "shoulder, back, waist, lumbar, buttock, leg"
        hints["firmness_zones"] = zones if kind <= 18 else f"{zones} per side"
    return {"delavender_scan": hints}
