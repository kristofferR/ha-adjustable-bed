"""Apply one sleeper's firmness preset with one pump operation."""

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN
from ...import_executor import async_import_modules


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        DEVICE_IDS,
        _call_targets,
        _capture_command_admission,
        _preflight_and_execute,
    )

    async def set_firmness(call: ServiceCall) -> None:
        targets = _call_targets(call)
        admissions = [_capture_command_admission(parent, side, ("*",)) for parent, side in targets]
        await async_import_modules(call.hass, "beds.air_pedic.air")
        from .air import Mattress

        middle = call.data.get("middle")
        ends = call.data.get("head_foot")
        await _preflight_and_execute(
            targets,
            Mattress,
            lambda c: c.set_display_pressures(call.data["sleeper"], middle, ends),
            validate=lambda c: c.validate_targets(middle, ends),
            cancel_running=True,
            resource="*",
            require_live=True,
            admit=True,
            admissions=admissions,
        )

    level = vol.All(vol.Coerce(float), vol.Range(min=10, max=99))
    hass.services.async_register(
        DOMAIN,
        "air_pedic_firmness",
        set_firmness,
        schema=vol.Schema(
            {
                vol.Required("device_id"): DEVICE_IDS,
                vol.Required("sleeper"): vol.In(("left", "right")),
                vol.Optional("middle"): level,
                vol.Optional("head_foot"): level,
            }
        ),
    )
