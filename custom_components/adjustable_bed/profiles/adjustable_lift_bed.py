"""The ordinary Adjustable Lift Bed picker and its independent settings flags."""

from collections.abc import Mapping
from typing import ClassVar, Final

from ..const import (
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    CONF_ADJUSTABLE_LIFT_BED_RECEIVER,
    CONF_BLE_DEVICE_NAME,
)
from .bedgear import ergobed_eligible as eligible
from .ergobed import ErgoBedProfile

SERVICE: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
CHARACTERISTIC: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"


def confirmed_address(data: Mapping[str, object], address: str) -> bool:
    confirmation = data.get(CONF_ADJUSTABLE_LIFT_BED_RECEIVER)
    return bool(address) and isinstance(confirmation, str) and confirmation.casefold() == address.casefold()


def selected_name(data: Mapping[str, object], address: str) -> str | None:
    name = data.get(CONF_BLE_DEVICE_NAME)
    if isinstance(name, str) and eligible(name) and confirmed_address(data, address):
        return name
    return None


class AdjustableLiftBedProfile(ErgoBedProfile):
    key: ClassVar[str] = BED_TYPE_ADJUSTABLE_LIFT_BED

    @property
    def panel_label(self) -> str:
        return "PanelFour" if self.panel == "WR1140" else self.panel

    @property
    def axes(self) -> tuple[tuple[str, str, str], ...]:
        axes = super().axes
        if self.panel == "PanelZero":
            # The app draws this axis with a lift pictogram.
            return tuple(("lift", up, down) if key == "tilt" else (key, up, down) for key, up, down in axes)
        if self.char(8) + self.char(9) == "95":
            return (*axes[:-1], ("tilt", "p", "q"))
        return axes

    @property
    def timer(self) -> bool:
        return not self.rgb

    @property
    def automatic_clock(self) -> bool:
        return not self.alarm
