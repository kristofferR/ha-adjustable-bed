"""Layout and wire profile for Movita AI-1000 1.1.0."""

from typing import Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTServiceCollection
from bleak.exc import BleakError

from ..codec import keeson as codec
from .keeson import KeesonProfile

LAYOUTS: Final = {"2": "2 motors", "3": "3 motors", "4": "4 motors"}
MOTORS: Final = {
    "head": (codec.HEAD_UP, codec.HEAD_DOWN),
    "feet": (codec.FOOT_UP, codec.FOOT_DOWN),
    "tilt": (codec.TILT_UP, codec.TILT_DOWN),
    "lumbar": (codec.LUMBAR_UP, codec.LUMBAR_DOWN),
}
PROFILE: Final = KeesonProfile(
    key="movita",
    header=0xE6,
    side=0,
    hold=None,
    fixed_write=True,
    no_response=True,
    lights=None,
    massage="none",
)


def resolve_write(services: BleakGATTServiceCollection) -> BleakGATTCharacteristic:
    """Require the app's no-response characteristic under its exact service."""
    transport = codec.TRANSPORTS["base"]
    service = services.get_service(transport.service_uuid)
    write = service.get_characteristic(transport.write_uuid) if service else None
    if write is None or "write-without-response" not in write.properties:
        raise BleakError("Movita requires FFE5/FFE9 write without response")
    return write
