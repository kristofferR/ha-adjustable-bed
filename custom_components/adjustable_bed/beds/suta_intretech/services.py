"""SUTA (Intretech) family actions for PIN change and stored alarm management."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util.json import JsonValueType

from ...const import (
    BED_TYPE_SUTA_INTRETECH,
    CONF_SUTA_INTRETECH_PIN,
    DOMAIN,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from ...errors import invalid, rejected
from ...paired_coordinator import BedChild, SingleAddressPairedCoordinator
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    BedTarget,
    _call_targets,
    _command_targets,
    _execute_sided,
    _get_controller_for_service,
    _release_preflighted,
    _whole_number,
)

if TYPE_CHECKING:
    from ..base import BedController
    from .controller import SutaIntretechController

SERVICE_SUTA_INTRETECH_CHANGE_PIN = "suta_intretech_change_pin"
SERVICE_SUTA_INTRETECH_ALARM = "suta_intretech_alarm"

ATTR_PIN_CONFIRMATION = "suta_intretech_pin_confirmation"
ATTR_ACTION = "action"
ATTR_SLOT = "slot"
ATTR_BED_SIDE = "bed_side"


async def _single_suta_intretech_target(
    call: ServiceCall,
    *,
    requested_bed_side: str | None = None,
) -> tuple[BedTarget, str, BedChild, SutaIntretechController]:
    """Connect and return exactly one physical Intretech-protocol SUTA receiver."""
    from .controller import SutaIntretechController

    targets = _call_targets(call)
    if len(targets) != 1:
        raise invalid("one_bed_only")
    coordinator, side = targets[0]
    if (
        requested_bed_side is not None
        and side in (SIDE_LEFT, SIDE_RIGHT)
        and requested_bed_side != side
    ):
        raise invalid("side_selection_conflict", inferred_side=side, side=requested_bed_side)
    physical_targets = _command_targets(coordinator, side)
    unique_receivers = list({t.operation_identity: t for t in physical_targets}.values())
    if len(unique_receivers) != 1:
        raise invalid("one_bed_only")
    target: BedChild = (
        coordinator.inner
        if isinstance(coordinator, SingleAddressPairedCoordinator)
        else unique_receivers[0]
    )
    if target.bed_type != BED_TYPE_SUTA_INTRETECH:
        raise invalid("action_for_other_beds", beds="SUTA (Intretech) beds")

    candidate = target.capability_controller
    if isinstance(candidate, SutaIntretechController) and not candidate.is_intretech:
        raise invalid("not_supported_by_bed", feature="this action")

    controller = await _get_controller_for_service(target)
    if not isinstance(controller, SutaIntretechController) or not controller.is_intretech:
        await _release_preflighted([(coordinator, target)])
        raise invalid("not_supported_by_bed", feature="this action")
    return coordinator, side, target, controller


async def handle_suta_intretech_change_pin(call: ServiceCall) -> None:
    """Change the 6-digit Bluetooth PIN on one SUTA (Intretech) bed."""
    from ...coordinator import AdjustableBedCoordinator, ChildEntryView
    from .controller import SutaIntretechController

    if call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="change the bed PIN")

    pin = call.data[CONF_SUTA_INTRETECH_PIN]
    confirmation = call.data[ATTR_PIN_CONFIRMATION]
    if not isinstance(pin, str) or len(pin) != 6 or not pin.isascii() or not pin.isdecimal():
        raise invalid("suta_intretech_pin_invalid")
    if pin != confirmation:
        raise invalid("pin_mismatch")

    coordinator, side, target, _controller = await _single_suta_intretech_target(call)
    entry = target.entry
    if not isinstance(entry, (ConfigEntry, ChildEntryView)):
        await _release_preflighted([(coordinator, target)])
        raise invalid("pin_not_saved")

    persisted = False

    def persist_new_pin() -> None:
        nonlocal persisted
        if persisted:
            return
        if isinstance(target, AdjustableBedCoordinator):
            target.persist_internal_entry_data({CONF_SUTA_INTRETECH_PIN: pin})
        else:
            data = {**entry.data, CONF_SUTA_INTRETECH_PIN: pin}
            if isinstance(entry, ConfigEntry):
                call.hass.config_entries.async_update_entry(entry, data=data)
            else:
                entry.persist_data(data, keys=(CONF_SUTA_INTRETECH_PIN,))
        persisted = True

    changed = False

    async def change(controller: BedController) -> None:
        nonlocal changed
        if not isinstance(controller, SutaIntretechController) or not controller.is_intretech:
            raise invalid("not_supported_by_bed", feature="changing the bed PIN")
        await controller.change_pin(pin, on_accepted=persist_new_pin)
        changed = True

    try:
        await _execute_sided(
            coordinator,
            side,
            change,
            cancel_running=False,
            resource="configuration",
            read_positions_after_operation=False,
        )
        if not changed:
            raise invalid("action_stopped")
    except (PermissionError, ValueError) as err:
        raise rejected(err) from err

    # Ensure persisted even if a custom/mocked controller skipped on_accepted.
    persist_new_pin()

    # The bed resets Bluetooth after the 0x66/0x44 reset ACK so the new PIN takes effect.
    await target.async_disconnect()


async def handle_suta_intretech_alarm(call: ServiceCall) -> ServiceResponse:
    """List or delete stored wake alarms on one SUTA (Intretech) bed."""
    from .controller import SutaIntretechController

    action = call.data[ATTR_ACTION]
    bed_side = call.data.get(ATTR_BED_SIDE)
    if action == "delete":
        if call.data.get("confirmed") is not True:
            raise invalid("confirmation_required", action="delete the stored alarm")
        slot = call.data.get(ATTR_SLOT)
        if not isinstance(slot, int) or slot not in (1, 2, 3):
            raise invalid("suta_intretech_alarm_slot_invalid")
    else:
        slot = None

    coordinator, side, _target, _controller = await _single_suta_intretech_target(
        call,
        requested_bed_side=bed_side if isinstance(bed_side, str) else None,
    )
    effective_bed_side = side if side in (SIDE_LEFT, SIDE_RIGHT) else bed_side
    alarms_result: list[JsonValueType] = []
    completed = False

    async def run(controller: BedController) -> None:
        nonlocal alarms_result, completed
        if not isinstance(controller, SutaIntretechController) or not controller.is_intretech:
            raise invalid("not_supported_by_bed", feature="stored alarm management")
        if action == "delete":
            assert slot is not None
            await controller.delete_alarm(slot, side=effective_bed_side)
        else:
            alarms_result.clear()
            alarms_result.extend(await controller.list_alarms(refresh=True))
        completed = True

    try:
        await _execute_sided(
            coordinator,
            side,
            run,
            cancel_running=False,
            resource="configuration",
            read_positions_after_operation=False,
        )
        if not completed:
            raise invalid("action_stopped")
    except (PermissionError, ValueError) as err:
        raise rejected(err) from err

    if action == "list":
        return {"alarms": alarms_result, "stream_complete_confirmed": False}
    return None


def async_register_suta_intretech_services(hass: HomeAssistant) -> None:
    """Register SUTA (Intretech) PIN change and stored alarm management services."""
    target_fields = {
        vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
        **SIDE_FIELD,
    }
    hass.services.async_register(
        DOMAIN,
        SERVICE_SUTA_INTRETECH_CHANGE_PIN,
        handle_suta_intretech_change_pin,
        schema=vol.Schema(
            {
                **target_fields,
                vol.Required(CONF_SUTA_INTRETECH_PIN): cv.string,
                vol.Required(ATTR_PIN_CONFIRMATION): cv.string,
                vol.Required("confirmed"): vol.All(cv.boolean, vol.In((True,))),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SUTA_INTRETECH_ALARM,
        handle_suta_intretech_alarm,
        schema=vol.Schema(
            {
                **target_fields,
                vol.Required(ATTR_ACTION): vol.In(("list", "delete")),
                vol.Optional(ATTR_SLOT): vol.All(_whole_number, vol.Range(min=1, max=3)),
                vol.Optional(ATTR_BED_SIDE): vol.In((SIDE_LEFT, SIDE_RIGHT, SIDE_BOTH)),
                vol.Optional("confirmed", default=False): cv.boolean,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
