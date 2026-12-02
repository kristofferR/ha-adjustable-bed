"""M-Firm 900 controls over a qualified iFlex session."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bleak_retry_connector import BleakOutOfConnectionSlotsError
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth

from ..bluetooth_freshness import async_gate_connection
from ..card import CARD_MASSAGE
from ..const import CONF_M_FIRM_900_RECEIVER
from ..errors import BedNotConnectedError
from ..profiles.m_firm_900 import M_FIRM_900
from .base import require_controller
from .catalog_buttons import Kind, catalog_button, on_off_switch
from .entity_specs import ControllerButtonSpec, ControllerSwitchSpec
from .rize_contempo_iii import (
    QualifiedIFlexController,
    matches_iflex_name,
    require_address_confirmation,
)

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice
    from habluetooth import BaseHaScanner
    from habluetooth.manager import BluetoothManager
    from habluetooth.wrappers import _HaWrappedBleakBackend
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext


def require_m_firm_900_device(
    hass: HomeAssistant, address: str, source: str, *, expected_scanner: BaseHaScanner | None = None,
) -> BLEDevice:
    """Resolve a current device from the one qualified scanner."""
    if expected_scanner is not None and bluetooth.async_scanner_by_source(hass, source) is not expected_scanner:
        raise BedNotConnectedError(CONF_M_FIRM_900_RECEIVER)
    _, device = async_gate_connection(hass, address, source=source, raw_name_matches=matches_iflex_name)
    if device is None:
        raise BedNotConnectedError(CONF_M_FIRM_900_RECEIVER)
    return device


class MFirm900BleakClient(HaBleakClientWrapper):
    """Apply the selected scanner to HA's backend selection for this attempt."""

    def __init__(
        self, device: BLEDevice, *, hass: HomeAssistant, source: str,
        expected_scanner: BaseHaScanner | None = None, **kwargs: Any,
    ) -> None:
        super().__init__(device, **kwargs)
        self._hass = hass
        self._receiver_address = device.address
        self._receiver_source = source
        self._expected_scanner = expected_scanner

    def _async_get_best_available_backend_and_device(
        self, manager: BluetoothManager,
    ) -> _HaWrappedBleakBackend:
        # The wrapper stores only the address when passed a BLEDevice. Constrain
        # its selection here, while retaining HA's backend and slot management.
        device = require_m_firm_900_device(
            self._hass, self._receiver_address, self._receiver_source,
            expected_scanner=self._expected_scanner,
        )
        scanner = manager.async_scanner_by_source(self._receiver_source)
        if scanner is None or not scanner.connectable:
            raise BedNotConnectedError(CONF_M_FIRM_900_RECEIVER)
        backend = self._async_get_backend_for_ble_device(manager, scanner, device)
        if backend is None:
            raise BleakOutOfConnectionSlotsError(f"No connection slot on {scanner.source}")
        return backend


class MFirm900Controller(QualifiedIFlexController):
    """One qualified receiver with a discrete massage switch and light cycle."""

    _back_axis = "back"

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, M_FIRM_900)

    @property
    def supports_massage_off_control(self) -> bool:
        return False  # The massage switch owns both power commands.

    @property
    def supports_light_toggle_control(self) -> bool:
        return False

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            on_off_switch(
                "m_firm_900_massage",
                "massage",
                lambda c: require_controller(c, MFirm900Controller).massage_on(),
                lambda c: c.massage_off(),
                card=CARD_MASSAGE,
            ),
        )

    async def cycle_under_bed_light(self) -> None:
        await self._send("light_cycle")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        cycle = catalog_button(
            "m_firm_900_light_cycle",
            "Cycle under-bed light",
            lambda c: require_controller(c, MFirm900Controller).cycle_under_bed_light(),
            kind=Kind.LIGHT,
        )
        assert cycle is not None
        return (*super().controller_button_specs, cycle)


async def build_controller(ctx: BuildContext) -> MFirm900Controller:
    require_address_confirmation(ctx, M_FIRM_900.key)
    return MFirm900Controller(ctx.coordinator)
