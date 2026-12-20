"""Fresh AI MATTRESS selection, link ownership and whole-message delivery."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakOutOfConnectionSlotsError
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth

from ...bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
    fresh_scanner_advertisement,
)
from ...bluetooth_transport import async_connection_paths, client_source
from ...codec.stareep_mi import MattressNotifications, standard_trailer
from ...command_scheduler import note_write_not_counted
from ...errors import BedNotConnectedError
from ...profiles import ai_mattress as app
from ...profiles.sensai import WRITE
from ..sensai import protocol
from ..sensai.controller import MattressController
from ..sensai.transport import Link, resolve_receiver

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice
    from habluetooth import BaseHaScanner, BluetoothManager
    from habluetooth.wrappers import _HaWrappedBleakBackend
    from homeassistant.core import HomeAssistant

    from ...bluetooth_freshness import FreshScannerAdvertisement
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


def packet_fields(raw: bytes) -> tuple[str | None, dict[int, bytes]]:
    """Keep the first manufacturer field and prefer Complete over Shortened Local Name."""
    names: dict[int, str] = {}
    manufacturer: dict[int, bytes] = {}
    offset = 0
    while offset < len(raw) and (size := raw[offset]):
        end = offset + size + 1
        if end > len(raw):
            return None, {}
        kind, body = raw[offset + 1], raw[offset + 2 : end]
        if kind in (8, 9):
            names[kind] = body.decode(errors="replace")
        elif kind == 255 and not manufacturer:
            manufacturer[int.from_bytes(body[:2], "little")] = body[2:]
        offset = end
    return names.get(9, names.get(8)), manufacturer


def _matching_packet(
    scanner: BaseHaScanner | None, address: str, name: object
) -> FreshScannerAdvertisement | None:
    if scanner is None or not app.identify(name):
        return None
    packet = fresh_scanner_advertisement(scanner, address.upper())
    if packet and packet.device.name == name and app.admits(packet_fields(packet.raw)[0]):
        return packet
    return None


def gate_receiver(
    hass: HomeAssistant,
    address: str,
    name: object,
    preferred: str | None,
    *,
    excluded: Collection[str] = (),
) -> tuple[AdvertisementEvidence, BLEDevice | None]:
    """Apply the app's packet and peripheral tests before choosing a scanner."""
    paths = async_connection_paths(hass, address)
    for path in sorted(paths, key=lambda p: (not p.can_connect, p.source != preferred)):
        if path.source in excluded or not path.connectable:
            continue
        scanner = bluetooth.async_scanner_by_source(hass, path.source)
        if packet := _matching_packet(scanner, address, name):
            return AdvertisementEvidence(
                FreshnessStatus.FRESH,
                age_seconds=packet.age_seconds,
                rssi=packet.rssi,
                source=path.source,
                path=path,
            ), packet.device
    return AdvertisementEvidence(FreshnessStatus.MISSING), None


class MattressBleakClient(HaBleakClientWrapper):
    """Keep HA's slot handling without reranking decoded-only scanners into the link."""

    def __init__(self, device: BLEDevice, *, source: str, **kwargs: Any) -> None:
        super().__init__(device, **kwargs)
        self._source = source
        self._peer = device.address.upper()
        self._name = device.name

    def _async_get_best_available_backend_and_device(
        self,
        manager: BluetoothManager,
    ) -> _HaWrappedBleakBackend:
        scanner = manager.async_scanner_by_source(self._source)
        if scanner is None or not _matching_packet(scanner, self._peer, self._name):
            raise BedNotConnectedError("ai_mattress_receiver")
        # A local adapter's live D-Bus handle is distinct from its raw observation.
        live = scanner.get_discovered_device_advertisement_data(self._peer)
        if not live or live[0].address.upper() != self._peer:
            raise BedNotConnectedError("ai_mattress_receiver")
        if backend := self._async_get_backend_for_ble_device(manager, scanner, live[0]):
            return backend
        raise BleakOutOfConnectionSlotsError(f"No connection slot on {self._source}")


def fresh_selection(
    hass: HomeAssistant,
    address: str,
    client: BleakClient | None,
    name: str | None,
) -> tuple[str, dict[int, bytes]]:
    source = client_source(client) if client is not None else None
    scanner = bluetooth.async_scanner_by_source(hass, source) if source else None
    if getattr(client, "_connected_scanner", scanner) is not scanner:
        raise BedNotConnectedError("ai_mattress_receiver")
    if packet := _matching_packet(scanner, address, name):
        local, manufacturer = packet_fields(packet.raw)
        if local:
            return local, manufacturer
    raise BedNotConnectedError("ai_mattress_receiver")


def receiver(
    client: BleakClient, address: str
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    try:
        return resolve_receiver(client, address, allow_indicate=True)
    except BedNotConnectedError as err:
        raise BedNotConnectedError("ai_mattress_receiver") from err


class Transport(MattressController):
    notification_stream = MattressNotifications
    clock_after_alarm = False

    def __init__(self, ctx: BuildContext, profile: app.MattressProfile) -> None:
        self.route = profile
        super().__init__(ctx, profile)

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None:
            raise BedNotConnectedError()
        self._link = Link(client, session.is_current, *receiver(client, session.address))
        await session.async_start_notify()
        await self._send(protocol.SETTINGS, track=False)
        await self._send(protocol.VERSIONS, track=False)
        self._send_later(lambda: protocol.SETTINGS, app.REFRESH_DELAY)

    async def _send(
        self,
        frame: bytes,
        *,
        track: bool = True,
        cancel: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        link = self._live()
        response = "write" in link.tx.properties

        def check() -> None:
            if not self._owns(link) or link.subscription is None:
                raise BedNotConnectedError()

        async def chunks(packet: bytes) -> None:
            # Settle a submitted message as one unit. Never interleave fragments
            # with an ACK refresh or finish a partial message on a replacement link.
            mtu = link.client.mtu_size or 23
            limit = min(512, max(1, mtu - 3))
            if not response:
                limit = min(limit, link.tx.max_write_without_response_size or 20)
            pos = 0
            while pos < len(packet):
                check()
                chunk = packet[pos : pos + (link.write_capacity or limit)]
                try:
                    await link.client.write_gatt_char(link.tx, chunk, response=response)
                except BleakError as exc:
                    message = str(exc).lower().replace(" ", "")
                    if len(chunk) <= 20 or not any(
                        s in message
                        for s in (
                            "invalidattributelength",
                            "invalidattributevaluelength",
                            "invalidvaluelength",
                        )
                    ):
                        raise
                    link.write_capacity = 20
                    continue
                pos += len(chunk)
                if pos < len(packet):
                    note_write_not_counted()

        def written() -> None:
            if self._owns(link) and on_write is not None:
                on_write()

        async with link.lock:
            await self._write_gatt_with_retry(
                WRITE,
                standard_trailer(frame),
                response=response,
                characteristic=link.tx,
                expected_client=link.client,
                before_write=check,
                on_submit=on_submit,
                on_write=written,
                track_command_write=track,
                cancel_event=cancel if track else asyncio.Event(),
                settle_write=True,
                write_timeout=5,
                write_operation=chunks,
            )
