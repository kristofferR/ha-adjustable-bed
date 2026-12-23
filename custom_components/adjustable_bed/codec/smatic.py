"""S-Matic mattress frames: two zones, no checksum, and no fixed UUID.

A write carries the level minus one. The first read uses another scale, five
units per level, so a written frame that is read back must not be decoded.
"""

from __future__ import annotations

from typing import Final, Literal

type Zone = Literal["shoulder", "hip"]
ZONES: Final[tuple[Zone, Zone]] = ("shoulder", "hip")
LEVELS: Final = range(1, 21)

RECALIBRATE: Final = b"\x02\x01\x00\x00\x02\x00\x00"
CALIBRATION_STARTED: Final = 0x03
CALIBRATION_ENDED: Final = 0x05


def firmness(shoulder: int, hip: int) -> bytes:
    if shoulder not in LEVELS or hip not in LEVELS:
        raise ValueError("Invalid firmness level")
    return bytes((1, 1, shoulder - 1, 0, 2, hip - 1, 0))


def levels(data: bytes) -> tuple[int, int] | None:
    """Shoulder and hip from the read after connecting, or None without controls."""
    if len(data) < 6:
        return None
    # The app has no upper limit here, but its slider ends at 20.
    shoulder, hip = (min(-(-raw // 5) + 1, LEVELS[-1]) for raw in (data[2], data[5]))
    return shoulder, hip
