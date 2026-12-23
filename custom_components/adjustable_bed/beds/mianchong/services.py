"""Alarm changes and stored sleep data for one Mianchong Sleep bed base."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv

from ...codec.mianchong import ALARM_SLOTS
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)

ACTIONS = ("alarms", "toggle", "delete", "history")


async def handle(call: ServiceCall) -> ServiceResponse:
    data = call.data
    action = data["action"]
    if action in ("toggle", "delete") and "slot" not in data:
        raise invalid("mianchong_alarm_slot")
    if action == "toggle" and "enabled" not in data:
        raise invalid("mianchong_alarm_enabled")
    if action == "delete" and data["confirmed"] is not True:
        raise invalid("confirmation_required", action="delete this alarm")
    targets = _call_targets(call)
    if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.mianchong.controller")
    from .records import MianchongBed

    response: ServiceResponse = {}

    async def execute(bed: MianchongBed) -> None:
        if action == "alarms":
            response.update(await bed.alarm_list())
        elif action == "history":
            response.update(await bed.sleep_history())
        elif action == "toggle":
            await bed.switch_alarm(data["slot"], data["enabled"])
        else:
            await bed.delete_alarm(data["slot"])

    await _preflight_and_execute(
        targets, MianchongBed, execute, resource="*", admit=True, admissions=admissions
    )
    return response if call.return_response else None


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "mianchong_sleep",
        handle,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required("action"): vol.In(ACTIONS),
            vol.Optional("slot"): vol.All(_whole_number, vol.Range(min=1, max=ALARM_SLOTS)),
            vol.Optional("enabled"): cv.boolean,
            vol.Optional("confirmed", default=False): bool,
        }),
        supports_response=SupportsResponse.OPTIONAL,
    )
