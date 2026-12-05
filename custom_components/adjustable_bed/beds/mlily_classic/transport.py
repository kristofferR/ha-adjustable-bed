"""Qualify an ordinary MLILY 1.0.3 transport on the connected receiver."""

from bleak import BleakClient

from ...codec import richmat
from ...errors import BedNotConnectedError
from ..richmat_classic.transport import Transport, select

_GROUP_SERVICE = richmat.TRANSPORTS["w3"].service_uuid


def select_link(client: BleakClient, *, third_service: bool, raw_only: bool = False) -> Transport:
    """Use the fixed routes first, then the explicitly enabled ordinary fallback."""
    if not client.is_connected:
        raise BedNotConnectedError
    try:
        link = select(
            client, third_service=third_service, excluded_fallback_services=(_GROUP_SERVICE,)
        )
    except ValueError as err:
        raise BedNotConnectedError("mlily_classic_gatt") from err
    if raw_only and link.wire != "RAW":
        raise BedNotConnectedError("mlily_classic_gatt")
    return link
