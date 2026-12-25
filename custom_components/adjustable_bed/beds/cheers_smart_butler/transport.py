"""Validate the receiver address and select its GATT roles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from ...codec import ascii_io
from ...const import (
    BED_TYPE_CHEERS_SMART_BUTLER,
    CONF_BED_TYPE,
    CONF_CHEERS_SMART_BUTLER_RECEIVER,
    CONF_PRODUCT_TYPE,
)
from ...errors import BedNotConnectedError
from ...profiles import cheers_smart_butler as app

if TYPE_CHECKING:
    from collections.abc import Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

_WRITE_MODES: Final = frozenset({"write", "write-without-response"})
_NOTIFY_MODES: Final = frozenset({"notify", "indicate"})
_GENERIC_SERVICES: Final = frozenset(
    {
        "00001800-0000-1000-8000-00805f9b34fb",
        "00001801-0000-1000-8000-00805f9b34fb",
    }
)


@dataclass(frozen=True, slots=True)
class Roles:
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic | None
    response: bool


def require_roles(client: BleakClient, profile: app.Profile) -> Roles:
    """Admit the declared roles only when discovery order cannot change the target."""
    gatt = tuple(client.services)
    services = [service for service in gatt if service.uuid.lower() == profile.service]
    if len(services) != 1:
        raise BedNotConnectedError("cheers_smart_butler_gatt")
    service = services[0]
    if profile.route == "mattress" and any(
        candidate.uuid.lower() == app.MOTOR_SERVICE for candidate in gatt
    ):
        raise BedNotConnectedError("cheers_smart_butler_gatt")
    writers = [char for char in service.characteristics if char.uuid.lower() == profile.writer]
    if len(writers) != 1 or not (modes := _WRITE_MODES.intersection(writers[0].properties)):
        raise BedNotConnectedError("cheers_smart_butler_gatt")
    writer = writers[0]
    response = "write-without-response" not in modes
    mattress = profile.route == "mattress"
    # The low-ID app takes the last primary service, so a writer or notifier
    # elsewhere could be the one it means. The generic services always come first.
    competing = (
        tuple(other for other in gatt if other.uuid.lower() not in _GENERIC_SERVICES)
        if profile.route == "p1"
        else (service,)
    )
    if not mattress and any(
        char is not writer and _WRITE_MODES.intersection(char.properties)
        for candidate in competing
        for char in candidate.characteristics
    ):
        raise BedNotConnectedError("cheers_smart_butler_gatt")
    if not response and writer.max_write_without_response_size < (
        len(ascii_io.initialize()) if mattress else 9
    ):
        raise BedNotConnectedError("cheers_smart_butler_gatt")

    notify_candidates = [
        char
        for candidate in competing
        for char in candidate.characteristics
        if _NOTIFY_MODES.intersection(char.properties)
    ]
    declared = [char for char in service.characteristics if char.uuid.lower() == profile.notifier]
    notifier = declared[0] if len(declared) == 1 else None
    if notify_candidates or declared or not mattress:
        if (
            notifier is None
            or notifier is writer
            or notify_candidates != [notifier]
            or len(_NOTIFY_MODES.intersection(notifier.properties)) != 1
            or sum(descriptor.uuid.lower() == app.CCCD for descriptor in notifier.descriptors) != 1
        ):
            raise BedNotConnectedError("cheers_smart_butler_gatt")
    elif any(
        _NOTIFY_MODES.intersection(char.properties)
        for candidate in gatt
        if candidate.uuid.lower() not in _GENERIC_SERVICES
        for char in candidate.characteristics
    ):
        # The mattress may have no notify channel. Its generic fallback must
        # not identify a different channel in that case.
        raise BedNotConnectedError("cheers_smart_butler_gatt")
    return Roles(writer, notifier, response)


def require_selection(address: str, data: Mapping[str, object]) -> app.Profile:
    """Require a supported product and the owner's confirmation of this address."""
    profile = app.profile(data.get(CONF_PRODUCT_TYPE))
    if (
        profile is None
        or data.get(CONF_BED_TYPE) != BED_TYPE_CHEERS_SMART_BUTLER
        or not app.address_matches(address, data.get(CONF_CHEERS_SMART_BUTLER_RECEIVER))
    ):
        raise BedNotConnectedError("cheers_smart_butler_receiver")
    return profile


def qualify_receiver(
    client: BleakClient,
    address: str,
    data: Mapping[str, object],
    observed_names: tuple[str, ...],
) -> tuple[app.Profile, Roles]:
    """Check the owner-selected product, exact address and live endpoints."""
    profile = require_selection(address, data)
    if not client.is_connected or not app.address_matches(address, client.address):
        raise BedNotConnectedError("cheers_smart_butler_gatt")
    if any(app.sofa_name(name) for name in observed_names) or (
        profile.route == "mattress" and not any(app.mattress_name(name) for name in observed_names)
    ):
        raise BedNotConnectedError("cheers_smart_butler_gatt")
    return profile, require_roles(client, profile)


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    roles: Roles
    ready: bool = False
    subscribed: bool = False
    direction: str | None = None
