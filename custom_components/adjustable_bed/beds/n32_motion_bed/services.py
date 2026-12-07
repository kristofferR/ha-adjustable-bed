"""Delete one of the N32 Motion Bed's three stored alarms.

``set_alarm`` with ``enabled: false`` keeps the slot's time, as the app's
toggle does; the app's delete clears every field, which it cannot express.
"""

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
    _whole_number,
)


async def handle_delete_alarm(call: ServiceCall) -> None:
    if call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="delete the stored alarm")
    targets = _call_targets(call)
    admissions = [
        _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
    ]
    await async_import_modules(call.hass, "beds.n32_motion_bed.controller")
    from .controller import N32MotionBedController

    slot = call.data["slot"]
    await _preflight_and_execute(
        targets,
        N32MotionBedController,
        lambda controller: controller.apply_alarm(slot, "delete", None),
        # Connect and check every selected bed before the first slot is cleared.
        require_live=True,
        admissions=admissions,
    )


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "n32_motion_bed_delete_alarm",
        handle_delete_alarm,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("slot"): vol.All(_whole_number, vol.Range(min=1, max=3)),
                vol.Optional("confirmed", default=False): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
