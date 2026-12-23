"""Alarm changes and private history for one King Care mattress."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv

from ...alarm import WEEKDAYS
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.king_care import ALARM_SLOTS
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)

ACTIONS = ("alarms", "edit", "toggle", "delete", "history")
_CONFIRMED = {"edit": "change this alarm", "delete": "delete this alarm"}


async def handle(call: ServiceCall) -> ServiceResponse:
    data = call.data
    action = data["action"]
    if action in _CONFIRMED and data["confirmed"] is not True:
        raise invalid("confirmation_required", action=_CONFIRMED[action])
    changes = action in ("edit", "toggle", "delete")
    if changes and "slot" not in data:
        raise invalid("king_care_alarm_slot")
    at = data.get("time")
    if at is not None and (at.second or at.microsecond):
        raise invalid("alarm_time_whole_minutes")
    targets = _call_targets(call)
    if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.king_care.controller")
    from .controller import KingCareController

    response: ServiceResponse = {}

    async def execute(controller: KingCareController) -> None:
        if action == "alarms":
            response.update(await controller.alarm_list())
        elif action == "history":
            response.update(await controller.sleep_history(data.get("date"), data.get("end_date")))
        else:
            days = data.get("weekdays")
            await controller.change_alarm(
                action,
                data["slot"],
                enabled=data.get("enabled"),
                at=at,
                days=None
                if days is None
                else tuple(i for i, day in enumerate(WEEKDAYS) if day in days),
            )

    await _preflight_and_execute(
        targets, KingCareController, execute, resource="*", admit=True, admissions=admissions
    )
    return response if call.return_response else None


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "king_care",
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("action"): vol.In(ACTIONS),
                vol.Optional("slot"): vol.All(_whole_number, vol.Range(min=1, max=ALARM_SLOTS)),
                vol.Optional("enabled"): cv.boolean,
                vol.Optional("time"): cv.time,
                vol.Optional("weekdays"): vol.All(cv.ensure_list, [vol.In(WEEKDAYS)]),
                vol.Optional("date"): cv.date,
                vol.Optional("end_date"): cv.date,
                vol.Optional("confirmed", default=False): bool,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
