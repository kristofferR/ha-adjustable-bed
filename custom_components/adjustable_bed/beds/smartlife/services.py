"""Single-receiver Smartlife actions with explicit physical sides."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...alarm import MATTRESS_SIDES, WEEKDAYS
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

ACTIONS = (
    "alarms",
    "edit",
    "toggle",
    "delete",
    "self_check",
    "day",
    "month",
    "year",
    "status",
    "save_firmness",
    "overview",
    "turns",
    "scenario_start",
    "scenario_stop",
    "scenario_level",
    "stop_scenario",
    "stop_and_calibrate",
)


async def handle(call: ServiceCall) -> ServiceResponse:
    data = call.data
    action = data["action"]
    if action in ("edit", "delete", "stop_and_calibrate") and data.get("confirmed") is not True:
        raise invalid(
            "confirmation_required",
            action={
                "edit": "change this alarm",
                "delete": "delete this alarm",
                "stop_and_calibrate": "calibrate pressure",
            }[action],
        )
    side = {"left": "L", "right": "R", "both": "C"}.get(data.get("mattress_side"), "")
    keep_side = {"left": "L", "right": "R"}.get(data.get("keep_side"))
    if keep_side is not None and (action != "edit" or side != "C"):
        raise invalid("smartlife_alarm")
    at = data.get("time")
    if action in ("edit", "self_check") and at is None:
        raise invalid("alarm_time_required")
    if at is not None and (at.second or at.microsecond):
        raise invalid("alarm_time_whole_minutes")
    if action in ("edit", "toggle", "delete") and (
        not side or "slot" not in data or (action == "toggle" and "enabled" not in data)
    ):
        raise invalid("smartlife_alarm")
    if action.startswith("scenario_") or action == "self_check":
        if side not in ("L", "R"):
            raise invalid("smartlife_side")
        if action == "scenario_level" and "level" not in data:
            raise invalid("smartlife_level")
    start, end = data.get("date"), data.get("end_date")
    if any(d is not None and not 2000 <= d.year <= 2099 for d in (start, end)) or (
        start is not None and end is not None and end < start
    ):
        raise invalid("smartlife_history")
    targets = _call_targets(call)
    if sum(len(_command_targets(p, s)) for p, s in targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(p, s) for p, s in targets]
    await async_import_modules(call.hass, "beds.smartlife.controller", "beds.smartlife.mobile")
    from .controller import SmartlifeController
    from .mobile import MobileController

    def validate(ctrl: SmartlifeController) -> None:
        if isinstance(ctrl, MobileController):
            if action == "save_firmness" and ctrl.profile.variant != "auto_pilot":
                raise invalid("smartlife_profile")
            if action not in (
                "save_firmness",
                "alarms",
                "edit",
                "toggle",
                "delete",
                "self_check",
                "day",
                "month",
                "year",
                "status",
            ):
                raise invalid("smartlife_profile")
            if action in ("day", "month", "year") and not ctrl.profile.history:
                raise invalid("smartlife_profile")
            if action != "alarms" and side not in tuple(ctrl.profile.sides):
                raise invalid("smartlife_side")
            if data.get("slot", 1) > 19 or keep_side is not None:
                raise invalid("smartlife_alarm")
            return
        if action == "edit" and "enabled" not in data:
            raise invalid("smartlife_alarm")
        if (
            action in ("year", "status", "save_firmness")
            or (action == "turns" and not ctrl.profile.cow)
            or (action in ("self_check", "day", "month", "overview") and ctrl.profile.cow)
        ):
            raise invalid("smartlife_profile")

    response: ServiceResponse = {}

    async def execute(ctrl: SmartlifeController) -> None:
        validate(ctrl)
        match action:
            case "alarms":
                response.update(await ctrl.alarm_list())
            case "edit" | "toggle" | "delete":
                days = tuple(i for i, d in enumerate(WEEKDAYS) if d in data.get("weekdays", ()))
                await ctrl.change_alarm(
                    action, data["slot"], side, data.get("enabled"), at, days, keep_side
                )
            case "self_check":
                await ctrl.self_check(side, data["time"])
            case "status" if isinstance(ctrl, MobileController):
                await ctrl.status(side)
                response.update(ctrl.passive_readings(side))
            case "save_firmness" if isinstance(ctrl, MobileController):
                await ctrl.save_firmness(side)
            case "day" | "month" | "year" if isinstance(ctrl, MobileController):
                response.update(await ctrl.sleep_history(side, action[0].upper(), start))
            case "day" | "month":
                response.update(
                    await ctrl.summary(start or dt_util.now().date(), action == "month")
                )
            case "overview":
                response.update(await ctrl.overview())
            case "turns":
                response.update(await ctrl.read_turns(start, end))
            case _:
                await ctrl.scenario(action, side, data.get("level"))

    await _preflight_and_execute(
        targets,
        SmartlifeController,
        execute,
        validate=validate,
        resource="*",
        admit=True,
        admissions=admissions,
    )
    return response if call.return_response else None


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "smartlife_command",
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("action"): vol.In(ACTIONS),
                vol.Optional("mattress_side"): vol.In(MATTRESS_SIDES),
                vol.Optional("keep_side"): vol.In(("left", "right")),
                vol.Optional("time"): cv.time,
                vol.Optional("weekdays"): vol.All(cv.ensure_list, [vol.In(WEEKDAYS)]),
                vol.Optional("slot"): vol.All(_whole_number, vol.Range(min=1, max=99)),
                vol.Optional("enabled"): cv.boolean,
                vol.Optional("date"): cv.date,
                vol.Optional("end_date"): cv.date,
                vol.Optional("level"): vol.All(_whole_number, vol.Range(min=1, max=9)),
                vol.Optional("confirmed", default=False): bool,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
