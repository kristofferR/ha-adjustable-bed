"""INTEX Air Mattress Remote 1.6 (6), in Bluetooth device-name priority order."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from ..codec.intex import Screen, key
from ..execution import ExecutionCapabilities

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

MARKER: Final = "0060424b2d424c45"
SUBSCRIBE_DELAY: Final = 0.5
WRITE_DELAY: Final = 0.01
WRITE_TIMEOUT: Final = 1.0
RETRY: Final = 0.5
HOLD_MS: Final = 1000
STEP_DELAY: Final = 0.05
DEBOUNCE: Final = 3.0
STOP_GAP: Final = 0.1


@dataclass(frozen=True, slots=True)
class Profile:
    screen: Screen
    # Key order gives the tap/hold bit pairs. Values are independent heartbeat masks.
    keys: dict[str, int]

    def frame(self, control: str, *, held: bool = False) -> bytes:
        return key(self.screen, 1 << (2 * tuple(self.keys).index(control) + held))

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(hold="stream", hold_controls=frozenset(self.keys))


PROFILES: Final = {
    "AIRBED-01": Profile(Screen.SIMPLE, {"inflate": 1, "deflate": 2, "stop": 4, "adjust": 8}),
    "AIRBED-10": Profile(Screen.BED, {"inflate": 1, "deflate": 8, "stop": 16}),
    "MEDIUM": Profile(Screen.MEDIUM, {"inflate": 1, "deflate": 8, "stop": 16}),
}


def identify(info: BluetoothServiceInfoBleak) -> str | None:
    """HA splits out the little-endian company id. Restore it before the hex search."""
    if not info.manufacturer_data or info.rssi < -120:
        return None
    company, data = next(reversed(info.manufacturer_data.items()))
    if MARKER not in (company.to_bytes(2, "little") + data).hex():
        return None
    name = info.device.name or ""
    return next((token for token in PROFILES if token in name), None)
