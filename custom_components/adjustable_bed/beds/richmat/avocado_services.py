"""Manage an existing alarm without replacing the receiver's schedule."""

from typing import Final

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN, PAIR_CONNECTION_MODE_SEQUENTIAL
from ...errors import invalid
from ...import_executor import async_import_modules
from ...paired_coordinator import BedChild
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _execute_preflighted,
    _family_command,
    _pair_mode,
    _preflight_each,
    _Selection,
    _whole_number,
)
from ..base import BedController, controller_as

SERVICE: Final = "avocado_alarm"


async def handle_alarm(call: ServiceCall) -> None:
    operation = call.data["operation"]
    slot = call.data.get("slot")
    if (operation == "list") != (slot is None):
        raise invalid("avocado_alarm_slot")
    if operation != "list" and not call.data.get("confirmed"):
        raise invalid("button_confirmation_required")

    targets = _call_targets(call)
    selection = _Selection.capture(targets)
    sequential = slot is not None and PAIR_CONNECTION_MODE_SEQUENTIAL in selection.modes
    if sequential and sum(map(len, selection.children)) != 1:
        raise invalid("single_command_target_required")
    admissions = [
        _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
    ]
    await async_import_modules(call.hass, "beds.richmat.avocado_plus")
    from .avocado_plus import AvocadoPlusController

    records: dict[AvocadoPlusController, tuple[int, int]] = {}

    async def validate(target: BedChild, controller: BedController) -> None:
        plus = controller_as(controller, AvocadoPlusController)
        if plus is None or plus.alarm_capability is None:
            raise invalid("feature_not_supported", device_name=target.name, feature="this action")
        if not plus.original_plus and operation in ("list", "delete_and_refresh"):
            raise invalid("avocado_2_no_list")
        if slot is not None and not sequential:
            records[plus] = await plus.prepare_record(slot)

    ready = await _preflight_each(
        targets,
        validate,
        require_live=lambda ctrl: (
            slot is not None
            and not sequential
            and controller_as(ctrl, AvocadoPlusController) is not None
        ),
    )

    async def execute(controller: AvocadoPlusController) -> None:
        selection.require_unchanged(call, check_mode=slot is not None)
        if slot is None:
            # The connection strategy may have changed during preflight.
            collect = any(
                _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL
                and any(child.controller is controller for child in children)
                for (parent, _), children in zip(targets, selection.children, strict=True)
            )
            await controller.refresh_alarms(collect=collect)
        elif sequential:
            # A sequential side releases its link at the end of each callback.
            await controller.manage_alarm(operation, slot)
        elif (identity := records.get(controller)) is not None:
            await controller.change_alarm(operation, identity)
        else:
            raise invalid("bed_changed")

    await _execute_preflighted(
        targets,
        ready,
        _family_command(AvocadoPlusController, execute),
        admissions=admissions,
    )


def async_register_avocado_alarm(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        SERVICE,
        handle_alarm,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("operation"): vol.In(
                    ("list", "enable", "disable", "delete", "delete_and_refresh")
                ),
                vol.Optional("slot"): vol.All(_whole_number, vol.Range(min=1, max=7)),
                vol.Optional("confirmed"): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
