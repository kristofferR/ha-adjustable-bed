"""Enable or remove an OrmatekSmartBed wake-up saved through set_alarm."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...import_executor import async_import_modules
from ...profiles.ormatek_smartbed import WAKE_SLOTS


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        DEVICE_IDS,
        _call_targets,
        _capture_command_admission,
        _preflight_and_execute,
        _whole_number,
    )

    async def change_wake_up(call: ServiceCall) -> None:
        targets = _call_targets(call)
        admissions = [_capture_command_admission(parent, side) for parent, side in targets]
        await async_import_modules(call.hass, "beds.ormatek_smartbed.controller")
        from .controller import OrmatekSmartBedController

        slot, operation = call.data["slot"], call.data["operation"]
        confirmed = call.data["confirmed"]
        await _preflight_and_execute(
            targets,
            OrmatekSmartBedController,
            lambda controller: controller.change_wake(slot, operation, confirmed=confirmed),
            validate=lambda controller: controller.validate_wake_change(
                slot, operation, confirmed=confirmed
            ),
            cancel_running=True,
            resource="*",
            admissions=admissions,
        )

    hass.services.async_register(
        DOMAIN,
        "ormatek_smartbed_change_wake_up",
        change_wake_up,
        schema=vol.Schema(
            {
                vol.Required("device_id"): DEVICE_IDS,
                vol.Required("slot"): vol.All(_whole_number, vol.Range(min=1, max=WAKE_SLOTS)),
                vol.Required("operation"): vol.In(("enable", "disable", "delete")),
                vol.Optional("confirmed", default=False): cv.boolean,
            }
        ),
    )
