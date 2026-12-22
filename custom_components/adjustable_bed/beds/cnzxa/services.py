"""Explicit private sleep report for one physical bed and one sleeper."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)


async def handle(call: ServiceCall) -> ServiceResponse:
    targets = _call_targets(call)
    if len(targets) != 1 or len(_command_targets(*targets[0])) != 1:
        raise invalid("single_command_target_required")
    admission = _capture_command_admission(*targets[0], ("configuration",))
    await async_import_modules(call.hass, "beds.cnzxa.controller")
    from .controller import Controller

    result: JsonObjectType = {}

    async def read(controller: Controller) -> None:
        when = call.data.get("date") or dt_util.now().date()
        result.update(
            await controller.report(
                call.data["period"], call.data["sleeper"], when, call.data["days_ago"]
            )
        )

    await _preflight_and_execute(
        targets, Controller, read, require_live=True, admissions=[admission]
    )
    if not result:
        raise invalid("cnzxa_report")
    return result


def register_services(hass: HomeAssistant) -> None:
    async_register_admin_service(
        hass,
        DOMAIN,
        "cnzxa_sleep_report",
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("period"): vol.In(("day", "week", "month", "daily", "hourly")),
                vol.Required("sleeper"): vol.In(("single", "left", "right")),
                vol.Optional("date"): cv.date,
                vol.Optional("days_ago", default=0): vol.All(
                    _whole_number, vol.Range(min=0, max=2)
                ),
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
