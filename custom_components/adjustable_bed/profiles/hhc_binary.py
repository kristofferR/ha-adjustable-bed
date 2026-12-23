"""What the CHEERS Z series and SS-Sleep apps do alike on the HHC binary frame."""

from typing import Final

from ..execution import STREAM_HOLD, ExecutionCapabilities

type Pair = tuple[int, int]  # Up and down code.

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
WRITE: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"

EXECUTION: Final[ExecutionCapabilities] = STREAM_HOLD
# One interval serves held keys, release frames, repeated keys and preludes.
INTERVAL_MS: Final = 100
# A shorter press of a held button in the card is a tap.
TAP_MS: Final = 500
STOP: Final = 0x0000
