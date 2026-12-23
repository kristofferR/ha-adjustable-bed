"""SleepyQ settings that need more than one value: air top-up and automatic firmness."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...alarm import WEEKDAYS
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles import sleepyq as app
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)

_REQUIRED = {
    "air_top_up": {"enabled"},
    "automatic": {"mattress_side", "mode"},
    "automatic_hours": {"mattress_side", "time", "end_time"},
}


async def handle(call: ServiceCall) -> None:
    data = call.data
    action = data["action"]
    if missing := _REQUIRED[action] - data.keys():
        raise invalid("sleepyq_fields", fields=", ".join(sorted(missing)))
    times = [data.get("time"), data.get("end_time")]
    if any(at is not None and (at.second or at.microsecond) for at in times):
        raise invalid("alarm_time_whole_minutes")
    start, end = ((at.hour, at.minute) if at is not None else None for at in times)
    days = sum(1 << WEEKDAYS.index(day) for day in set(data.get("weekdays", ())))
    if action == "air_top_up" and data["enabled"] and (start is None or not days):
        raise invalid("sleepyq_top_up")
    targets = _call_targets(call)
    if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.sleepyq.controller")
    from .controller import SleepyQController

    async def execute(bed: SleepyQController) -> None:
        if action == "air_top_up":
            await bed.set_top_up(start, days if data["enabled"] else 0)
        elif action == "automatic":
            person = (
                (data["sex"], data["age"], data["height"], data["weight"])
                if data.keys() >= {"sex", "age", "height", "weight"}
                else None
            )
            await bed.set_automatic(data["mattress_side"], data["mode"], person)
        elif start is not None and end is not None:
            await bed.set_automatic_hours(data["mattress_side"], start, end)

    await _preflight_and_execute(
        targets, SleepyQController, execute, resource="*", admit=True, admissions=admissions
    )


def register_services(hass: HomeAssistant) -> None:
    def number(values: range) -> vol.All:
        return vol.All(_whole_number, vol.Range(min=values[0], max=values[-1]))

    hass.services.async_register(
        DOMAIN,
        "sleepyq",
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("action"): vol.In(tuple(_REQUIRED)),
                vol.Optional("enabled"): cv.boolean,
                vol.Optional("time"): cv.time,
                vol.Optional("end_time"): cv.time,
                vol.Optional("weekdays"): vol.All(cv.ensure_list, [vol.In(WEEKDAYS)]),
                vol.Optional("mattress_side"): vol.In(app.SIDES),
                vol.Optional("mode"): vol.In(("off", *app.AUTOMATIC)),
                vol.Optional("sex"): vol.In(tuple(app.SEXES)),
                vol.Optional("age"): number(app.AGES),
                vol.Optional("height"): number(app.HEIGHTS),
                vol.Optional("weight"): number(app.WEIGHTS),
            }
        ),
    )
