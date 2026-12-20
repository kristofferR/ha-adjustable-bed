"""iCtrl X1 1.91 (8), iCtrlK1 1.91 (1) and iCtrl B1 1.0 (1)."""

from dataclasses import dataclass, replace
from typing import Final

from ..const import BED_TYPE_ICTRL_B1, BED_TYPE_ICTRL_K1, BED_TYPE_ICTRL_X1
from ..execution import STREAM_HOLD, ExecutionCapabilities, HoldMode


@dataclass(frozen=True, slots=True)
class Layout:
    number: int
    motors: tuple[str, ...]
    slots: int
    home: bytes | None
    hold_home: bool = False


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


class _K1Execution(ExecutionCapabilities):
    """K1 streams directions but latches the Home key where it has a release."""

    def hold_for(self, control: str | None = None) -> HoldMode | None:
        return "latched" if control == "home" else super().hold_for(control)


@dataclass(frozen=True, slots=True)
class ICtrlProfile:
    bed_type: str
    name_fragment: str
    layouts: dict[int, Layout]
    interval_ms: int = 50
    stop_count: int = 5
    execution: ExecutionCapabilities = STREAM_HOLD


X1: Final = ICtrlProfile(BED_TYPE_ICTRL_X1, "iCtrl-", LAYOUTS)
K1: Final = ICtrlProfile(
    BED_TYPE_ICTRL_K1, "iCtrl-",
    {
        n: replace(row, motors=("main", *row.motors[1:]), hold_home=n in (10, 20, 30, 40))
        for n, row in LAYOUTS.items()
    },
    execution=_K1Execution(hold="stream"),
)
B1: Final = ICtrlProfile(
    BED_TYPE_ICTRL_B1, "iCtrl",
    {n: Layout(n, ("motion",), 4, row.home) for n, row in LAYOUTS.items()},
)
PROFILES: Final = {app.bed_type: app for app in (X1, K1, B1)}

# App labels and held keys. The first pair has no proven anatomy on K1 or B1.
MOTORS: Final = {
    "back": ("ictrl_reclining", "back_up", "back_down"),
    "main": ("ictrl_main", "main_up", "main_down"),
    "motion": ("ictrl_motion", "open", "close"),
    "lumbar": ("lumbar", "lumbar_up", "lumbar_down"),
    "head": ("ictrl_headrest", "head_up", "head_down"),
}
PRIMARY_KEYS: Final = {
    "main_up": "back_up", "main_down": "back_down", "open": "back_up", "close": "back_down",
}


def select_layout(data: bytes, previous: Layout | None, app: ICtrlProfile = X1) -> Layout | None:
    """Only B1's entry parser retains a trailing empty token. Capture never does."""
    if not data or (len(data) == 1 and app is not B1):
        return None
    if data[1:2] != b"\x0e":
        return previous or app.layouts[0]
    if len(data) < (8 if app is B1 else 9):
        return None
    position = data[3:9]
    if position in SELECTORS:
        return app.layouts[SELECTORS[position]]
    lumbar = position[2:4] != b"\xff\x00"
    headrest = position[4:] != b"\xff\x00"
    return app.layouts[1 + 2 * lumbar + headrest]
