"""Qualified Adjustable Lift Bed sessions on the HHC letter carrier."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Any

from bleak_retry_connector import BleakOutOfConnectionSlotsError
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth

from ...bluetooth_freshness import (
    AdvertisementEvidence,
    async_gate_connection,
    fresh_raw_advertisement_from_scanner,
    fresh_scanner_advertisement,
    raw_has_complete_local_name_matching,
)
from ...const import ADAPTER_AUTO
from ...errors import BedNotConnectedError, invalid
from ...profiles.adjustable_lift_bed import (
    CHARACTERISTIC,
    SERVICE,
    AdjustableLiftBedProfile,
    selected_name,
)
from ...profiles.ergobed import (
    CHARACTERISTIC_MARKER,
    SERVICE_MARKER,
    STARTUP_DELAY_MS,
    TIMER_MAX_SECONDS,
)
from ..catalog_buttons import save_button
from .controller import Link
from .ergobed import ErgoBedController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice
    from habluetooth import BaseHaScanner, BluetoothManager
    from habluetooth.wrappers import _HaWrappedBleakBackend
    from homeassistant.core import HomeAssistant

    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import ControllerButtonSpec, ControllerNumberSpec


async def _save_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


def gate_receiver(
    hass: HomeAssistant, address: str, name: str, preferred: str | None,
    *, excluded: Collection[str] = (),
) -> tuple[AdvertisementEvidence, BLEDevice | None]:
    """Prefer the requested scanner within the set with current packet proof."""
    expected = name.encode()

    def matches(value: bytes) -> bool:
        return value == expected

    if preferred and preferred != ADAPTER_AUTO and preferred not in excluded:
        evidence, device = async_gate_connection(hass, address, source=preferred, raw_name_matches=matches)
        if device is not None:
            return evidence, device
    return async_gate_connection(hass, address, raw_name_matches=matches, exclude_sources=excluded)


@dataclass(frozen=True, slots=True)
class LiftBedRoute:
    hass: HomeAssistant
    address: str
    name: str
    scanner: BaseHaScanner

    @classmethod
    def require(
        cls, hass: HomeAssistant, address: str, name: str, source: str | None,
    ) -> LiftBedRoute:
        scanner = bluetooth.async_scanner_by_source(hass, source) if source is not None else None
        if scanner is None or scanner.source != source:
            raise BedNotConnectedError("adjustable_lift_bed_receiver")
        return cls(hass, address.upper(), name, scanner)

    def require_connected(self, client: BleakClient) -> None:
        _require_live_packet(self.hass, client, self.address, self.name, expected_scanner=self.scanner)


class LiftBedBleakClient(HaBleakClientWrapper):
    """Use HA's backend and slot handling for the admitted scanner only."""

    def __init__(self, device: BLEDevice, *, lift_bed_route: LiftBedRoute, **kwargs: Any) -> None:
        if device.address.upper() != lift_bed_route.address:
            raise BedNotConnectedError("adjustable_lift_bed_receiver")
        super().__init__(device, **kwargs)
        self._lift_bed_route = lift_bed_route

    def _async_get_best_available_backend_and_device(
        self, manager: BluetoothManager,
    ) -> _HaWrappedBleakBackend:
        # HA's default selector reranks every visible scanner by connection score.
        route = self._lift_bed_route
        scanner = route.scanner
        if manager.async_scanner_by_source(scanner.source) is not scanner:
            raise BedNotConnectedError("adjustable_lift_bed_receiver")
        packet = fresh_scanner_advertisement(scanner, route.address)
        if packet is None or not _matches_name(packet.raw, route.name):
            raise BedNotConnectedError("adjustable_lift_bed_receiver")
        # On BlueZ the serialized raw observation and the live D-Bus device
        # handle are separate views of the same scanner.
        sighting = scanner.get_discovered_device_advertisement_data(route.address)
        if sighting is None or sighting[0].address.upper() != route.address:
            raise BedNotConnectedError("adjustable_lift_bed_receiver")
        device, _ = sighting
        if backend := self._async_get_backend_for_ble_device(manager, scanner, device):
            return backend
        raise BleakOutOfConnectionSlotsError(f"No connection slot on {scanner.source}")


def _matches_name(raw: bytes, name: str) -> bool:
    expected = name.encode()
    return raw_has_complete_local_name_matching(raw, lambda value: value == expected)


def _require_live_packet(
    hass: HomeAssistant, client: BleakClient, address: str, name: str,
    *, expected_scanner: BaseHaScanner | None = None,
) -> None:
    scanner = getattr(client, "_connected_scanner", None)
    if (
        not client.is_connected
        or client.address.casefold() != address.casefold()
        or scanner is None
        or (expected_scanner is not None and scanner is not expected_scanner)
    ):
        raise BedNotConnectedError("adjustable_lift_bed_receiver")
    raw = fresh_raw_advertisement_from_scanner(hass, address, scanner)
    # BlueZ can replay cached Name and RSSI values on a Connected property change.
    if raw is None or not _matches_name(raw, name):
        raise BedNotConnectedError("adjustable_lift_bed_receiver")


def select_link(hass: HomeAssistant, client: BleakClient, address: str, name: str) -> Link:
    """Resolve the one evidenced role on the confirmed, currently connected receiver."""
    _require_live_packet(hass, client, address, name)

    table = client.services
    services = [service for service in table if SERVICE_MARKER in service.uuid.lower()]
    if len(services) != 1 or services[0].uuid.lower() != SERVICE:
        raise BedNotConnectedError("adjustable_lift_bed_gatt")
    chars = [char for char in services[0].characteristics if CHARACTERISTIC_MARKER in char.uuid.lower()]
    if len(chars) != 1:
        raise BedNotConnectedError("adjustable_lift_bed_gatt")
    (char,) = chars
    if (
        char.uuid.lower() != CHARACTERISTIC
        or table.get_characteristic(char.handle) is not char
        or not {"notify", "write-without-response"}.issubset(char.properties)
    ):
        raise BedNotConnectedError("adjustable_lift_bed_gatt")
    return Link(client, char, (char,))


class AdjustableLiftBedController(ErgoBedController):
    profile: AdjustableLiftBedProfile
    _admitted_link: Link | None = None
    _count_setting_queries = False
    _startup_deadline = 0.0

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.automatic_clock

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise invalid("clock_sync_not_supported", device_name=self._coordinator.name)
        await super().sync_clock()

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({CHARACTERISTIC})

    def _select_transport(self, client: BleakClient) -> Link:
        return select_link(self._coordinator.hass, client, self._address, self.profile.name)

    def _startup_wait_seconds(self) -> float:
        return max(0, self._startup_deadline - asyncio.get_running_loop().time())

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._admitted_link = None
        self._startup_deadline = asyncio.get_running_loop().time() + STARTUP_DELAY_MS / 1000
        await super().start_notify(callback)
        self._admitted_link = self._current()

    def _reset_session_state(self) -> None:
        self._admitted_link = None
        super()._reset_session_state()

    def _check_link(self, link: Link) -> None:
        super()._check_link(link)
        if self._admitted_link is not link:
            raise BedNotConnectedError("adjustable_lift_bed_gatt")

    def _notification(self, link: Link, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if self._admitted_link is link and sender is link.write:
            super()._notification(link, sender, data)

    def _status_fields(self, text: str) -> dict[str, object]:
        fields = super()._status_fields(text)
        if (settings := fields.get("rgb_timer")) is not None and isinstance(settings, list):
            limits = (120, 120, 120, None) if self.profile.rgb else (None, None, None, TIMER_MAX_SECONDS)
            values = (self._parse_status_number(value) for value in settings)
            fields["rgb_timer"] = [
                str(value) if bound is not None and value is not None and 0 <= value <= bound else None
                for value, bound in zip(values, limits, strict=True)
            ]
        if not self.profile.alarm:
            fields.pop("alarm", None)
        return fields

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {**super().protocol_diagnostics, "layout": self.profile.panel_label}

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            *(
                save_button(
                    f"program_memory_{slot}",
                    f"Save memory {slot}",
                    partial(_save_memory, slot),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    cancel_movement=False,
                )
                for slot in range(1, self.memory_slot_count + 1)
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self.profile.timer:
            (timer,) = super().controller_number_specs
            return (replace(
                timer,
                key="adjustable_lift_bed_light_timer",
                translation_key="adjustable_lift_bed_light_timer",
            ),)
        return ()

    async def set_timer(self, seconds: float) -> None:
        if not self.profile.timer:
            raise invalid("hhc_control_unavailable")
        await super().set_timer(seconds)


async def build_controller(ctx: BuildContext) -> AdjustableLiftBedController:
    name = selected_name(ctx.data, ctx.coordinator.address)
    if name is None:
        raise BedNotConnectedError("adjustable_lift_bed_receiver")
    return AdjustableLiftBedController(ctx.coordinator, profile=AdjustableLiftBedProfile(name))
