"""Enable or remove an OrmatekSmartBed wake-up saved through set_alarm."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN
from ...import_executor import async_import_modules
from ...profiles.ormatek_smartbed import WAKE_SLOTS


def register_services(hass: HomeAssistant) -> None:
    from ...services import DEVICE_IDS, _call_targets, _preflight_and_execute, _whole_number

    async def change_wake_up(call: ServiceCall) -> None:
        await async_import_modules(call.hass, "beds.ormatek_smartbed.controller")
        from .controller import OrmatekSmartBedController

        slot, operation = call.data["slot"], call.data["operation"]
        await _preflight_and_execute(
            _call_targets(call),
            OrmatekSmartBedController,
            lambda controller: controller.change_wake(slot, operation),
            validate=lambda controller: controller.validate_wake_change(slot, operation),
            cancel_running=True,
            resource="*",
            admit=True,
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
            }
        ),
    )
