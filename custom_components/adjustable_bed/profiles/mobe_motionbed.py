"""MOBE 모션베드 (MOBE motion bed) 1.0.13 (32) over the Okin AA/2A codec."""

from typing import Final

from ..codec import okin_soundwave as codec
from ..execution import STREAM_HOLD

SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NAME_PREFIX: Final = "Smartbed"

INIT: Final = codec.query(5, (1, 255, 255, 0, 0, 0x22, 0x25, 0x12, 0x4B))
INIT_REPLY: Final = INIT[:5]
RELEASE: Final = codec.movement(0)
STOP: Final = codec.record(1, 2, ())
MOVES: Final = {
    direction: codec.movement(mask)
    for direction, mask in (("back_up", 1), ("back_down", 2), ("legs_up", 4), ("legs_down", 8))
}
_CODES: Final = {"zero_g": 1, "memory_1": 2, "tv": 3, "anti_snore": 4, "wake_up": 5}
PRESETS: Final = {"flat": codec.preset(9)} | {
    name: codec.preset(code) for name, code in _CODES.items()
}
SAVES: Final = {name: codec.preset(code + 0x20, save=True) for name, code in _CODES.items()}
# The app saves to these, whose angle the bed came with, only once the bed stands still.
FACTORY_POSITIONS: Final = frozenset({"zero_g", "tv", "anti_snore"})

INIT_DELAY_S: Final = 0.25
INIT_WRITES: Final = 3
INIT_WAIT_S: Final = 1.5
REFRESH_MS: Final = 300
MAX_HOLD_MS: Final = 30_000
RELEASE_TO_STOP_S: Final = 0.15
STOP_WRITES: Final = 8
STOP_WAIT_S: Final = 0.3
BUSY_RETRY_S: Final = 0.7
# Home Assistant's own limit on how long a preset listens for a refusal. The app has none.
BUSY_REPLY_S: Final = 0.7
# A STOP frame this long after a preset means the bed has arrived.
ARRIVAL_MIN_S: Final = 1.0
# Without that report the app takes the preset to be over after a minute.
PRESET_MAX_S: Final = 60.0
EXECUTION: Final = STREAM_HOLD


def preset_refused(data: bytes) -> bool:
    """Whether the bed was too busy for a preset. The report does not say which one."""
    return (
        len(data) >= 7 and data[0] in (0x2A, 0xAA) and (data[1], data[3], data[4]) == (0x40, 1, 3)
    )
