"""iCtrl X1 1.91 (8), com.logic.wb.emomo. Layout comes from the entry reply."""

from dataclasses import dataclass
from typing import Final

from ..codec import ictrl_x1 as codec
from ..execution import STREAM_HOLD, ExecutionCapabilities


@dataclass(frozen=True, slots=True)
class Layout:
    number: int
    motors: tuple[str, ...]
    slots: int
    home: bytes | None


_MAIN = ("back",)
_HEAD = ("back", "head")
_LUMBAR = ("back", "lumbar")
_ALL = ("back", "head", "lumbar")

LAYOUTS: Final = {
    0: Layout(0, _ALL, 4, None),
    1: Layout(1, _MAIN, 4, bytes.fromhex("0000ff00ff00")),
    2: Layout(2, _HEAD, 4, bytes.fromhex("0000ff000000")),
    3: Layout(3, _LUMBAR, 4, bytes.fromhex("00000000ff00")),
    4: Layout(4, _ALL, 4, bytes(6)),
    10: Layout(10, _MAIN, 0, bytes.fromhex("ffffff00ff00")),
    # The app decodes complete pairs of the odd-length H literal FFFFFF000FFFF.
    20: Layout(20, _HEAD, 0, bytes.fromhex("ffffff000fff")),
    30: Layout(30, _LUMBAR, 0, bytes.fromhex("ffffffffff00")),
    40: Layout(40, _ALL, 0, bytes.fromhex("ffffffffffff")),
}
SELECTORS: Final = {
    bytes.fromhex("ffffff00ff00"): 10,
    bytes.fromhex("ffffff00ffff"): 20,
    bytes.fromhex("ffffffffff00"): 30,
    bytes.fromhex("ffffffffffff"): 40,
}


def select_layout(data: bytes, previous: Layout | None) -> Layout | None:
    """Ignore incomplete entry messages, retaining the last usable selection."""
    if len(data) < 2:
        return None
    if data[1] != 0x0E:
        return previous or LAYOUTS[0]
    position = codec.snapshot(data)
    if position is None:
        return None
    if position in SELECTORS:
        return LAYOUTS[SELECTORS[position]]
    lumbar = position[2:4] != b"\xff\x00"
    headrest = position[4:] != b"\xff\x00"
    return LAYOUTS[1 + 2 * lumbar + headrest]


@dataclass(frozen=True, slots=True)
class X1Profile:
    name_fragment: str = "iCtrl-"
    interval_ms: int = 50
    stop_count: int = 5
    execution: ExecutionCapabilities = STREAM_HOLD


X1: Final = X1Profile()
