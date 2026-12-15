"""myisense mattress pump and the base's count-based status format."""

from dataclasses import dataclass
from struct import unpack_from
from typing import Final, Literal

type Chamber = Literal["left", "right"]

PUMP_SERVICE: Final = "57e34968-7076-417f-b645-4789bd9e02df"
PUMP_STATUS: Final = "084103c2-3350-4fec-9900-84e468c702df"
PUMP_STOP: Final = "ff8b5e76-a610-4ccd-9e7e-354f72c902df"
WRITE: Final[dict[Chamber, str]] = {
    "left": "95ae8e50-29af-47bc-aa34-55daac0202df",
    "right": "ace41e3d-1e48-4fac-bcae-43d7e7d202df",
}
READ: Final[dict[Chamber, str]] = {
    "left": "a3cded49-47e6-4d77-8e10-3e2c5d6602df",
    "right": "0638f1b8-f242-4c47-b5b1-a07623cc02df",
}


def pressure(value: int) -> bytes:
    return bytes((value & 255,))


def stop(*, disconnect: bool) -> bytes:
    return b"\xff" if disconnect else b"\x01"


def pump_status(data: bytes) -> int | None:
    if len(data) < 2:
        return None
    # Both Java bytes sign-extend before the OR, including the low byte.
    low, high = unpack_from("bb", data)
    return high << 8 | low


def firmness(data: bytes) -> int | None:
    return max((value for value in data if value < 128), default=0) if data else None


@dataclass(frozen=True, slots=True)
class Status:
    head: int
    foot: int
    head_level: int
    foot_level: int
    timer: int
    light: bool

    @property
    def seconds(self) -> int:
        minutes = max(0, self.timer) / 15356416 * 10
        return int(minutes) * 60 + int(minutes % 1 * 60)


def parse_status(
    data: bytes, layouts: tuple[tuple[int, bool], ...]
) -> Status | Literal["secondary"] | None:
    """All four layouts and the unmatched fallback share the field offsets."""
    if len(data) < 15:
        return None
    checked = next((check for size, check in layouts if size == len(data)), False)
    if checked and data[14] & 0x20:
        return "secondary"
    # Command, subcommand, massage status and the tail never gate delivery.
    return Status(*unpack_from("<HHBBix?", data, 3))
