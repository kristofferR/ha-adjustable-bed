"""Explicit classic Richmat service selection on the current physical session."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic

from ...codec import richmat as codec
from ...profiles.richmat import CLASSIC_TRANSPORTS
from .protocol import Wire

# The five apps share one fixed service order: W1, W2, Nordic UART, then W4.
# Nordic UART takes the bare resource bytes (RAW); the others are framed.
ROUTES: tuple[tuple[str, str, str, Wire], ...] = tuple(
    (
        transport.service_uuid,
        transport.write_uuid,
        transport.notify_uuid,
        "RAW" if transport.single else "FRAMED",
    )
    for transport in (codec.TRANSPORTS[key] for key in CLASSIC_TRANSPORTS)
)


@dataclass(frozen=True, slots=True)
class Transport:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    wire: Wire
    prefer_write_without_response: bool = False

    @property
    def has_notifications(self) -> bool:
        return bool(set(self.notify.properties) & {"notify", "indicate"})

    @property
    def response(self) -> bool:
        if self.prefer_write_without_response and "write-without-response" in self.write.properties:
            return False
        return "write" in self.write.properties


def group_lane(client: BleakClient) -> Transport | None:
    """The receiver's local group lane on W3 (FFE0), when it has the write and notify roles."""
    spec = codec.TRANSPORTS["w3"]
    service = client.services.get_service(spec.service_uuid)
    write = service.get_characteristic(spec.write_uuid) if service else None
    notify = service.get_characteristic(spec.notify_uuid) if service else None
    if (
        write is None
        or notify is None
        or not set(write.properties) & {"write", "write-without-response"}
    ):
        return None
    return Transport(client, write, notify, "RAW")


# The framed command characteristics, which the first-service apps know by their UUID.
_FRAMED_WRITES = frozenset(codec.TRANSPORTS[key].write_uuid for key in ("w1", "w2"))
# iPhones keep these to themselves.
_HIDDEN_SERVICES = frozenset(f"0000{code}-0000-1000-8000-00805f9b34fb" for code in ("1800", "1801"))


def select_first(client: BleakClient, *, always_framed: bool) -> Transport | None:
    """The last writable characteristic of the bed's first service, or None without one.

    Keys are whole frames on a known command characteristic, and one byte on any other
    unless the remote ``always_framed`` them.
    """
    service = next((s for s in client.services if s.uuid.lower() not in _HIDDEN_SERVICES), None)
    if service is None:
        return None
    writes = [c for c in service.characteristics if "write" in c.properties]
    if not writes:
        return None
    write = writes[-1]
    reports = [
        c for c in service.characteristics if set(c.properties) & {"notify", "indicate"}
    ]
    framed = always_framed or write.uuid.lower() in _FRAMED_WRITES
    return Transport(client, write, reports[-1] if reports else write, "FRAMED" if framed else "RAW")


def select(
    client: BleakClient, *, third_service: bool = False,
    excluded_fallback_services: Collection[str] = (),
) -> Transport:
    for service_uuid, write_uuid, notify_uuid, wire in ROUTES:
        service = client.services.get_service(service_uuid)
        if service is None:
            continue
        write = service.get_characteristic(write_uuid)
        notify = service.get_characteristic(notify_uuid)
        if write is None or notify is None:
            raise ValueError("The first matching app service has incomplete characteristics")
        if not set(write.properties) & {"write", "write-without-response"}:
            raise ValueError("The app's command characteristic is not writable")
        return Transport(client, write, notify, wire)
    services = list(client.services)
    if (
        third_service
        and len(services) > 2
        and (not excluded_fallback_services or services[2].uuid not in excluded_fallback_services)
    ):
        writes = [c for c in services[2].characteristics if set(c.properties) & {"write", "write-without-response"}]
        reads = [c for c in services[2].characteristics if set(c.properties) & {"read", "notify", "indicate"}]
        if writes and reads:
            return Transport(client, writes[-1], reads[-1], "RAW")
    raise ValueError("No complete app transport; third-service fallback requires explicit selection")
