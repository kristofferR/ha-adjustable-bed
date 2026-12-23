"""Set both zones of one side with one pump operation."""

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN
from ...import_executor import async_import_modules
from ...profiles.kingsdown import MAX_FIRMNESS, MIN_FIRMNESS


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
        await async_import_modules(call.hass, "beds.kingsdown.pump")
        from .pump import Pump

        middle = call.data.get("middle")
        ends = call.data.get("head_foot")
        await _preflight_and_execute(
            targets,
            Pump,
            lambda c: c.set_pressures(call.data["mattress_side"], middle, ends),
            validate=lambda c: c.validate_targets(middle, ends),
            resource="*",
            require_live=True,
            admit=True,
            admissions=admissions,
        )

    level = vol.All(vol.Coerce(float), vol.Range(min=MIN_FIRMNESS, max=MAX_FIRMNESS))
    hass.services.async_register(
        DOMAIN,
        "kingsdown_firmness",
        set_firmness,
        schema=vol.Schema(
            {
                vol.Required("device_id"): DEVICE_IDS,
                vol.Required("mattress_side"): vol.In(("left", "right")),
                vol.Optional("middle"): level,
                vol.Optional("head_foot"): level,
            }
        ),
    )
