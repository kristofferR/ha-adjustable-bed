"""SensAI selections that span several zones or times."""

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.sensai import FIRMNESS, SIDES, ZONES
from ...services import DEVICE_IDS, SIDE_FIELD, _call_targets, _preflight_and_execute, _whole_number


async def handle_firmness(call: ServiceCall) -> None:
    targets = _call_targets(call)
    zones = call.data["zones"]
    await async_import_modules(call.hass, "beds.sensai.controller")
    from .controller import SensaiController

    def validate(bed: SensaiController) -> None:
        bed.selected_zones(zones)

    await _preflight_and_execute(
        targets,
        SensaiController,
        lambda bed: bed.firmness(zones, call.data["level"]),
        validate=validate,
        require_live=True,
    )


async def handle_window(call: ServiceCall) -> None:
    targets = _call_targets(call)
    side = call.data["mattress_side"]
    start, end = call.data["start_time"], call.data["end_time"]
    if start.second or end.second or start.microsecond or end.microsecond:
        raise invalid("sensai_minutes")
    await async_import_modules(call.hass, "beds.sensai.controller")
    from .controller import SensaiController

    await _preflight_and_execute(
        targets,
        SensaiController,
        lambda bed: bed.sleep_window(side, start, end),
        supported=lambda bed: side in bed.profile.sides,
    )


def register_services(hass: HomeAssistant) -> None:
    target = {vol.Required(CONF_DEVICE_ID): DEVICE_IDS, **SIDE_FIELD}
    zones = [f"{side}_{zone}" for side in SIDES for zone in ZONES]
    hass.services.async_register(
        DOMAIN,
        "sensai_set_firmness",
        handle_firmness,
        schema=vol.Schema(
            {
                **target,
                vol.Required("zones"): vol.All([vol.In(zones)], vol.Length(min=1)),
                vol.Required("level"): vol.All(
                    _whole_number,
                    vol.In(FIRMNESS.values),
                ),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "sensai_set_sleep_window",
        handle_window,
        schema=vol.Schema(
            {
                **target,
                vol.Required("mattress_side"): vol.In(SIDES),
                vol.Required("start_time"): cv.time,
                vol.Required("end_time"): cv.time,
            }
        ),
    )
