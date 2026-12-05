"""Aromatherapy settings for Smart Base, Bedtech and Easy Rest receivers."""

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...import_executor import async_import_modules
from ...services import DEVICE_IDS, SIDE_FIELD, _call_targets, _preflight_and_execute

SERVICE = "set_aroma_timers"
SCHEMA = vol.Schema({
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("mode_2_minutes"): vol.All(cv.positive_int, vol.Range(min=1, max=60)),
    vol.Required("mode_3_minutes"): vol.All(cv.positive_int, vol.Range(min=1, max=60)),
    vol.Required("pause_hours"): vol.All(cv.positive_int, vol.Range(min=1, max=12)),
    **SIDE_FIELD,
})


async def _set_aroma(call: ServiceCall) -> None:
    await async_import_modules(call.hass, "beds.richmat.smart_base")
    from .smart_base import SmartBaseController

    values = (call.data["mode_2_minutes"], call.data["mode_3_minutes"], call.data["pause_hours"])
    await _preflight_and_execute(
        _call_targets(call), SmartBaseController, lambda controller: controller.set_aroma(values),
        validate=lambda controller: controller.validate_aroma(values), admit=True,
    )


def async_register_aroma_timers(hass: HomeAssistant) -> None:
    hass.services.async_register(DOMAIN, SERVICE, _set_aroma, schema=SCHEMA)
