"""Resolve the pump's live endpoints in service discovery order."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ...codec.smart_air_bed import Stream
from ...errors import BedNotConnectedError
from ...profiles.smart_air_bed import SERVICE_PARTS

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic


@dataclass(slots=True, eq=False)
class Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    reader: BleakGATTCharacteristic
    stream: Stream = field(default_factory=Stream)
    subscribed: bool = False
    scale_received: bool = False
    last_input: float = 0
    watchdog_at: float = 0
    next_write: float = 0
    last_status_query: float | None = None
    fast_pending: bool = False
    sequence: int = 0
    throttles: dict[str, float] = field(default_factory=dict)


def resolve(client: BleakClient, address: str, generation: int = 0) -> Link:
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("smart_air_bed_receiver")
    writer = reader = None
    shared: list[BleakGATTCharacteristic] = []
    for service in client.services:
        uuid = service.uuid.lower().removesuffix("-0000-1000-8000-00805f9b34fb")
        if not any(part in uuid for part in SERVICE_PARTS):
            continue
        for char in service.characteristics:
            write = "write-without-response" in char.properties
            notify = "notify" in char.properties
            if write and notify:
                shared.append(char)
            elif write and writer is None:
                writer = char
            elif notify and reader is None:
                reader = char
        if writer is not None and reader is not None:
            break
    if shared:
        writer = writer or shared[0]
        reader = reader or shared[min(1, len(shared) - 1)]
    if (
        writer is None
        or reader is None
        or any(
            client.services.get_characteristic(char.handle) is not char for char in (writer, reader)
        )
    ):
        raise BedNotConnectedError("smart_air_bed_gatt")
    return Link(client, generation, writer, reader)
