"""Administrator-only FitBed actions. Body and sleep data stays in the response."""

from __future__ import annotations

from typing import Final

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util.json import JsonObjectType

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles import fitbed as app
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)
from ..heka.services import PrivateSettingsSchema


def _number(low: int, high: int) -> vol.All:
    return vol.All(_whole_number, vol.Range(min=low, max=high))


_FEEL: Final = vol.In(app.FEELS)
_POSTURE: Final = {vol.Required("posture"): vol.In(app.POSTURES)}
_OPTIONS: Final = {
    "send_profile": vol.All(
        {
            vol.Optional("body"): {
                vol.Required("sex"): vol.In(("male", "female")),
                vol.Required("height"): _number(50, 200),
                vol.Required("weight"): _number(20, 200),
                vol.Required("age"): _number(0, 120),
            },
            vol.Optional("bedding"): {
                vol.Optional("pillow_height", default="medium"): vol.In(app.LEVELS),
                vol.Optional("pillow_firmness", default="medium"): _FEEL,
                vol.Optional("mattress_feel", default="medium"): _FEEL,
                vol.Optional("conditions", default=list): vol.All(
                    [vol.In(app.CONDITIONS)], vol.Unique()
                ),
                vol.Optional("shoulder_preference", default="medium"): _FEEL,
                vol.Optional("waist_preference", default="medium"): _FEEL,
                vol.Optional("leg_preference", default="medium"): _FEEL,
            },
            vol.Optional("clothing"): {
                vol.Required("shirt"): vol.In(app.SHIRTS),
                vol.Required("trousers"): _number(0, 100),
            },
        },
        vol.Length(min=1),
    ),
    "level": {},
    "capture_pressure": _POSTURE,
    "upload_pressure": {
        **_POSTURE,
        vol.Required("pressures"): vol.All([_number(0, 65535)], vol.Length(min=30, max=30)),
        vol.Optional("levels"): vol.All([_number(0, 99)], vol.Length(min=2, max=2)),
    },
    "read_records": {},
    "erase_records": {},
}


async def handle(call: ServiceCall) -> ServiceResponse:
    action = call.data["operation"]
    if call.data["confirmed"] is not True:
        raise invalid("confirmation_required", action="run this mattress operation")
    try:
        options = vol.Schema(_OPTIONS[action])(dict(call.data["settings"].values))
    except vol.Invalid as err:
        # The message must not repeat a private value.
        raise invalid("fitbed_settings") from err
    targets = _call_targets(call)
    if len(targets) != 1 or len(_command_targets(*targets[0])) != 1:
        raise invalid("single_command_target_required")
    admission = _capture_command_admission(*targets[0], ("configuration",))
    await async_import_modules(call.hass, "beds.fitbed.controller")
    from .controller import FitBed

    result: JsonObjectType = {}

    async def run(bed: FitBed) -> None:
        result.update(await bed.operation(action, options))

    await _preflight_and_execute(
        targets,
        FitBed,
        run,
        validate=lambda bed: bed.validate_operation(action),
        require_live=True,
        admissions=[admission],
    )
    if not result:
        raise invalid("heka_cancelled")
    return result


def register_services(hass: HomeAssistant) -> None:
    async_register_admin_service(
        hass,
        DOMAIN,
        "fitbed_mattress",
        handle,
        schema=PrivateSettingsSchema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("operation"): vol.In(tuple(_OPTIONS)),
                vol.Required("confirmed"): bool,
                vol.Optional("settings"): dict,
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
