"""Start a GhostBed Massage Topper program with every setting at once."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN
from ...import_executor import async_import_modules
from ...profiles import ghostbed_topper as app
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
    _whole_number,
)


async def handle(call: ServiceCall) -> None:
    data = call.data
    targets = _call_targets(call)
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.ghostbed_topper.controller")
    from .controller import GhostBedTopperController

    async def start(controller: GhostBedTopperController) -> None:
        await controller.start(
            data["program"],
            vibration=data["vibration"],
            heating=data["heating"],
            intensity=data["intensity"],
            minutes=data["duration"],
        )

    await _preflight_and_execute(
        targets, GhostBedTopperController, start, resource="*", admit=True, admissions=admissions
    )


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "ghostbed_topper_start",
        handle,
        # Nothing has a default: heat and strength are always the caller's choice.
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("program"): vol.In(app.PROGRAMS),
                vol.Required("vibration"): vol.All(_whole_number, vol.In(app.VIBRATION)),
                vol.Required("heating"): bool,
                vol.Required("intensity"): vol.All(_whole_number, vol.In(app.INTENSITY)),
                vol.Required("duration"): vol.All(_whole_number, vol.In(app.TIMER.values())),
            }
        ),
    )
