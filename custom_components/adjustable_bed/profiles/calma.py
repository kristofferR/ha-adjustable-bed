"""Accepted controls and discovery signature from Calma 1.0.1."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from ..execution import STREAM_HOLD

TICK_MS: Final = 100
TAP_MS: Final = 400
STOP: Final = 0
MOVEMENT: Final = MappingProxyType({
    "motor_1_out": 1,
    "motor_1_in": 2,
    "motor_2_out": 4,
    "motor_2_in": 8,
})
EXECUTION: Final = STREAM_HOLD
_DOT_IDS: Final = frozenset({b"\x00\x00", b"\x00\x01", b"\x00\x31", b"\x00\x02", b"\x00\x04"})


def matches_advertisement(manufacturer_data: Mapping[int, bytes]) -> bool:
    """Match the five DOT identifiers under any manufacturer ID."""
    return any(
        payload.startswith(b"DOT") and payload[3:5] in _DOT_IDS
        for payload in manufacturer_data.values()
    )
