"""S3 mattress settings that take several zones or times at once."""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...alarm import WEEKDAYS
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.sensai import SIDES
from ...profiles.stareep_s3 import FIRMNESS, HEAT_TEMPERATURE, ZONES
from ...services import DEVICE_IDS, SIDE_FIELD, _call_targets, _preflight_and_execute, _whole_number

if TYPE_CHECKING:
    from .mattress import MattressController


def _minute(value: str | time) -> time:
    parsed = cv.time(value)
    if parsed.second or parsed.microsecond or parsed.tzinfo:
        raise invalid("stareep_minutes")
    return parsed


async def _controller(hass: HomeAssistant) -> type[MattressController]:
    await async_import_modules(hass, "beds.stareep.mattress")
    from .mattress import MattressController

    return MattressController


async def handle_firmness(call: ServiceCall) -> None:
    targets = _call_targets(call)
    zones = call.data["zones"]

    def validate(bed: MattressController) -> None:
        bed.cells(zones)

    await _preflight_and_execute(
        targets,
        await _controller(call.hass),
        lambda bed: bed.set_firmness(zones, call.data["level"]),
        validate=validate,
    )


async def handle_schedule(call: ServiceCall) -> None:
    targets = _call_targets(call)
    data = call.data
    await _preflight_and_execute(
        targets,
        await _controller(call.hass),
        lambda bed: bed.set_sleep_schedule(
            data["mattress_side"], data["start_time"], data["end_time"]
        ),
    )


async def handle_heating_timer(call: ServiceCall) -> None:
    targets = _call_targets(call)
    data = call.data
    side = data["mattress_side"]
    days = sum(1 << WEEKDAYS.index(day) for day in set(data.get("weekdays", ())))
    if data["enabled"] and not (days and {"start_time", "end_time", "temperature"} <= data.keys()):
        raise invalid("stareep_heating_timer")

    async def execute(bed: MattressController) -> None:
        if data["enabled"]:
            await bed.set_heating_timer(
                side, data["start_time"], data["end_time"], days, data["temperature"]
            )
        else:
            await bed.turn_off_heating_timer(side)

    await _preflight_and_execute(
        targets, await _controller(call.hass), execute, supported=lambda bed: bed.model.heat
    )


def register_services(hass: HomeAssistant) -> None:
    target = {vol.Required(CONF_DEVICE_ID): DEVICE_IDS, **SIDE_FIELD}
    side = {**target, vol.Required("mattress_side"): vol.In(SIDES)}
    zones = [f"{side}_{zone}" for side in SIDES for zone in ZONES]
    hass.services.async_register(
        DOMAIN,
        "stareep_set_firmness",
        handle_firmness,
        schema=vol.Schema(
            {
                **target,
                vol.Required("zones"): vol.All([vol.In(zones)], vol.Length(min=1)),
                vol.Required("level"): vol.All(_whole_number, vol.In(FIRMNESS.values)),
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "stareep_set_sleep_schedule",
        handle_schedule,
        schema=vol.Schema(
            {**side, vol.Required("start_time"): _minute, vol.Required("end_time"): _minute}
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "stareep_set_heating_timer",
        handle_heating_timer,
        schema=vol.Schema(
            {
                **side,
                vol.Optional("enabled", default=True): cv.boolean,
                vol.Optional("start_time"): _minute,
                vol.Optional("end_time"): _minute,
                vol.Optional("weekdays"): [vol.In(WEEKDAYS)],
                vol.Optional("temperature"): vol.All(
                    _whole_number, vol.In(HEAT_TEMPERATURE.values)
                ),
            }
        ),
    )
