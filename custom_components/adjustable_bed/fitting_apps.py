"""The apps made for beds like a configured one, for Reconfigure's first question.

A bed's advertisement and its connected services match the discovery hints of
several apps. That narrows which apps are worth trying. It never proves that
one works: apps sharing a receiver can still send different commands.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from .const import BED_TYPE_DIAGNOSTIC, CONF_BED_TYPE, SUPPORTED_BED_TYPES
from .detection import resolve_bed_type_choice
from .discovery_hints import ServiceHint, first_pass, service_bed_types
from .profile_review import suggested_apps
from .profiles import yzm_p1


def connected_service_uuids(runtime: object) -> tuple[str, ...]:
    """Return the services of a runtime's live connection, or none without one."""
    client = getattr(runtime, "client", None)
    if client is None or not client.is_connected:
        return ()
    try:
        return tuple(str(service.uuid) for service in client.services)
    except BleakError:
        # The link is up but its services are not discovered yet.
        return ()


def fitting_app_choices(
    hass: HomeAssistant, data: Mapping[str, Any], service_uuids: Iterable[str] = ()
) -> list[str]:
    """Return bed-type list values of other apps made for beds like this one.

    Most specific first: the apps known for the saved route, then the apps whose
    declared name or manufacturer record the bed advertises, then those that
    only share one of its services.
    """
    address = data.get(CONF_ADDRESS)
    info = None
    if isinstance(address, str):
        for connectable in (True, False):
            info = bluetooth.async_last_service_info(hass, address, connectable=connectable)
            if info is not None:
                break
    named: set[str] = set()
    advertised = {uuid.lower() for uuid in service_uuids}
    shared = set(service_bed_types(advertised))
    if info is not None:
        advertised.update(uuid.lower() for uuid in info.service_uuids or ())
        for hint in first_pass(info).hints:
            (shared if isinstance(hint, ServiceHint) else named).update(hint.bed_types)
    if (
        isinstance(address, str)
        and (all_info := bluetooth.async_last_service_info(hass, address, connectable=False))
        is not None
    ):
        advertised.update(uuid.lower() for uuid in all_info.service_uuids or ())
        shared.update(yzm_p1.APPS.keys() & service_bed_types(advertised))
    saved = data.get(CONF_BED_TYPE)
    choices = [
        *suggested_apps(hass, data),
        *sorted(named),
        *sorted(shared - named),
    ]
    return [
        choice
        for choice in dict.fromkeys(choices)
        if choice != saved
        and (bed_type := resolve_bed_type_choice(choice)[0]) in SUPPORTED_BED_TYPES
        and bed_type != BED_TYPE_DIAGNOSTIC
        and (
            bed_type not in yzm_p1.APPS
            or (receiver := yzm_p1.receiver(
                hass, bed_type, address if isinstance(address, str) else None,
            )) is not None and advertised.intersection(receiver.endpoint.services)
        )
    ]
