"""The self-check of a Glamour mattress, for every app that has one."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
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
)


async def handle(call: ServiceCall) -> ServiceResponse:
    if call.data["confirmed"] is not True:
        raise invalid("confirmation_required", action="start the self-check")
    targets = _call_targets(call)
    if len(targets) != 1 or len(_command_targets(*targets[0])) != 1:
        raise invalid("single_command_target_required")
    admission = _capture_command_admission(*targets[0], ("configuration",))
    await async_import_modules(call.hass, "beds.heka.transport")
    from ..heka.transport import Receiver

    result: JsonObjectType = {}

    async def run(bed: Receiver) -> None:
        result.update(
            await bed.self_check(
                load=call.data["check"] == "load", proceed=call.data["ignore_warnings"]
            )
        )

    await _preflight_and_execute(targets, Receiver, run, require_live=True, admissions=[admission])
    if not result:
        raise invalid("heka_cancelled")
    return result


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "mattress_self_check",
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Optional("check", default="empty"): vol.In(("empty", "load")),
                vol.Optional("ignore_warnings", default=False): bool,
                vol.Required("confirmed"): bool,
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
