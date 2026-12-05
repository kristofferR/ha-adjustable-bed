"""Delete a receiver-local repeat alarm on MotionFlex Series 3."""

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)


async def handle_delete_alarm(call: ServiceCall) -> None:
    if call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="delete the stored alarm")
    targets = _call_targets(call)
    if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("single_command_target_required")
    admissions = [
        _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
    ]
    await async_import_modules(call.hass, "beds.motionflex.controller")
    from .controller import MotionFlexController

    await _preflight_and_execute(
        targets, MotionFlexController,
        lambda controller: controller.delete_repeat_alarm(call.data["alarm_number"]),
        supported=lambda controller: controller.product.repeat_alarm,
        admissions=admissions,
    )


def async_register_motionflex_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN, "motionflex_delete_alarm", handle_delete_alarm,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required("alarm_number"): vol.All(_whole_number, vol.Range(min=0, max=255)),
            vol.Optional("confirmed", default=False): cv.boolean,
        }),
    )
