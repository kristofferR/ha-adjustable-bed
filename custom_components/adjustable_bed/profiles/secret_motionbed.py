"""Secret Motion Bed 1.0.2 (7) over the Okin AA/2A codec."""

from typing import Final

from ..codec import okin_soundwave as codec
from ..execution import STREAM_HOLD

SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
NAME_PREFIX: Final = "Smartbed"

INIT: Final = codec.query(5, (1, 255, 255, 0, 0, 0x22, 0x25, 0x12, 0x4B))
INIT_PREFIX: Final = INIT[:5]
STOP: Final = codec.record(1, 2, ())
MOVES: Final = {
    direction: codec.record(1, 1, (mask, 0, 0, 0), query=True)
    for direction, mask in (("back_up", 1), ("back_down", 2), ("legs_up", 4), ("legs_down", 8))
}
PRESETS: Final = {
    name: codec.record(1, 3, (index,), query=True)
    for name, index in (("flat", 9), ("zero_g", 5), ("anti_snore", 4))
}

INIT_DELAY_S: Final = 0.25
INIT_ATTEMPTS: Final = 3
INIT_WAIT_S: Final = 1.5
REFRESH_MS: Final = 300
STOP_WAIT_S: Final = 0.5
BUSY_RETRY_S: Final = 0.7
MAX_HOLD_MS: Final = 30_000
TV_HOLD_MS: Final = 25_000
EXECUTION: Final = STREAM_HOLD


def preset_busy(data: bytes) -> bool:
    """The app tests four offsets and never extracts a preset ID."""
    return len(data) >= 7 and (data[0], data[1], data[3], data[4]) == (0x2A, 0x40, 1, 3)


def address_matches(address: object, confirmed: object) -> bool:
    """Require the exact receiver address that the owner uses in the app."""
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmed, str)
        and address.casefold() == confirmed.strip().casefold()
    )
