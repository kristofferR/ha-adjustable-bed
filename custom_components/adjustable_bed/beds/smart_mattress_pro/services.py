"""One atomic adjustment of a nonempty set of air cells."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.smart_mattress_pro import STRENGTHS
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)


async def handle(call: ServiceCall) -> None:
    targets = _call_targets(call)
    if len(targets) != 1 or len(_command_targets(*targets[0])) != 1:
        raise invalid("single_command_target_required")
    admission = _capture_command_admission(*targets[0], ("configuration",))
    await async_import_modules(call.hass, "beds.smart_mattress_pro.controller")
    from .controller import Controller

    async def adjust(controller: Controller) -> None:
        await controller.adjust_cells(
            call.data["cells"], call.data["direction"], call.data["strength"]
        )

    await _preflight_and_execute(
        targets, Controller, adjust, require_live=True, admissions=[admission]
    )


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "smart_mattress_pro_adjust_cells",
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("cells"): vol.All(
                    cv.ensure_list,
                    vol.Length(min=1),
                    [vol.All(_whole_number, vol.Range(min=1, max=33))],
                ),
                vol.Required("direction"): vol.In(("raise", "lower")),
                vol.Optional("strength", default="low"): vol.In(STRENGTHS),
            }
        ),
    )
