"""Structured multi-field edits. No opaque account payloads enter the BLE writer."""

from __future__ import annotations

from datetime import time
from math import isfinite
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...alarm import WEEKDAYS
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.ai_mattress import TILES
from ...profiles.sensai import FIRMNESS, SIDES, ZONES
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
    _whole_number,
)

if TYPE_CHECKING:
    from .controller import AiMattressController


def _minute(value: str | time) -> time:
    parsed = cv.time(value)
    if parsed.second or parsed.microsecond or parsed.tzinfo:
        raise invalid("sensai_minutes")
    return parsed


def _point(value: object) -> float:
    if (
        type(value) not in (int, float)
        or not isinstance(value, (int, float))
        or not 0 <= value <= 6553.5
        or not isfinite(value)
    ):
        raise invalid("option_unavailable")
    return float(value)


_SIDE = {vol.Required("mattress_side"): vol.In(SIDES)}
_TIME = {vol.Required("start"): _minute, vol.Required("end"): _minute}
_SLOT = {**_SIDE, vol.Required("slot"): vol.All(_whole_number, vol.Range(min=1, max=3))}
_DAYS = {vol.Required("weekdays"): [vol.In(WEEKDAYS)]}
_ZONE = vol.In([f"{side}_{zone}" for side in SIDES for zone in ZONES])
_TEMP = vol.All(_whole_number, vol.Range(min=30, max=42))
_LEVEL = vol.All(_whole_number, vol.Range(min=0, max=20))
_ENABLED = {vol.Required("enabled"): bool}
_ACTIONS = {
    "sleep_window": {**_SIDE, **_TIME},
    "firmness": {
        vol.Required("zones"): vol.All([_ZONE], vol.Length(min=1)),
        vol.Required("level"): vol.All(_whole_number, vol.In(FIRMNESS.values)),
    },
    "step_firmness": {vol.Required("zone"): _ZONE, vol.Required("increase"): bool},
    "recall_pressure": {
        vol.Required("levels"): vol.All(
            {_ZONE: vol.All(_whole_number, vol.Range(min=15, max=100))}, vol.Length(min=1)
        )
    },
    "recall_motor": {**_SIDE, vol.Required("head"): _LEVEL, vol.Required("foot"): _LEVEL},
    "recall_heat": {
        vol.Required("temperatures"): vol.All({vol.In(TILES): _TEMP}, vol.Length(min=1))
    },
    "heat_schedule": {
        **_TIME,
        **_DAYS,
        **_ENABLED,
        vol.Required("zone"): vol.In(TILES),
        vol.Required("preset"): _TEMP,
        vol.Required("temperature"): _TEMP,
    },
    "pad_temperature": {
        **_SIDE,
        vol.Required("temperature"): vol.All(_whole_number, vol.Range(min=16, max=104)),
    },
    "reserve": {
        **_ENABLED,
        vol.Required("start"): _minute,
        vol.Required("hours"): vol.All(_whole_number, vol.In((2, 4))),
    },
    "edit_plan": {
        **_SLOT,
        **_TIME,
        **_DAYS,
        **_ENABLED,
        vol.Required("ai"): bool,
        vol.Required("temperatures"): vol.All(
            [vol.All(_whole_number, vol.Range(min=16, max=40))], vol.Length(min=3, max=3)
        ),
        vol.Optional("durations", default=[2, 0, 0]): vol.All(
            [vol.All(_whole_number, vol.Range(min=0, max=255))], vol.Length(min=3, max=3)
        ),
    },
    "toggle_plan": _SLOT,
    "delete_plan": _SLOT,
    "upload_curve": {**_SLOT, vol.Required("points"): vol.All([_point], vol.Length(min=1, max=36))},
}


async def handle(call: ServiceCall) -> None:
    action = call.data["action"]
    if (
        action in ("edit_plan", "toggle_plan", "delete_plan", "heat_schedule", "upload_curve")
        and call.data.get("confirmed") is not True
    ):
        raise invalid("confirmation_required", action=action.replace("_", " "))
    try:
        fields = vol.Schema(_ACTIONS[action])(call.data["settings"])
    except vol.Invalid as exc:
        raise invalid("ai_mattress_fields") from exc
    targets = _call_targets(call)
    if len(targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.ai_mattress.controller")
    from .controller import AiMattressController
    from .protocol import plan

    side = fields.get("mattress_side", "left")
    days = sum(1 << WEEKDAYS.index(day) for day in set(fields.get("weekdays", ())))
    slot = fields.get("slot", 1)
    body = (
        plan(
            fields["start"],
            fields["end"],
            days,
            fields["enabled"],
            fields["ai"],
            fields["temperatures"],
            fields["durations"],
        )
        if action == "edit_plan"
        else None
    )

    def validate(bed: AiMattressController) -> None:
        if action in ("firmness", "step_firmness", "recall_pressure"):
            bed.selected_zones(
                fields.get("zones") or list(fields.get("levels", {})) or [fields["zone"]]
            )
        elif action == "recall_motor":
            bed.require_motion(side, bed.motor_count)
        elif action in ("recall_heat", "heat_schedule"):
            if not bed.route.heat:
                raise invalid("option_unavailable")
        elif action == "sleep_window":
            if not bed.route.settings or side not in bed.profile.sides:
                raise invalid("option_unavailable")
        elif not bed.route.pad or (side == "right" and not bed.dual):
            raise invalid("option_unavailable")

    async def execute(bed: AiMattressController) -> None:
        validate(bed)
        match action:
            case "sleep_window":
                await bed.sleep_window(side, fields["start"], fields["end"])
            case "firmness":
                await bed.firmness(fields["zones"], fields["level"])
            case "step_firmness":
                await bed.step_pressure(fields["zone"], fields["increase"])
            case "recall_pressure":
                await bed.set_pressure(fields["levels"], saved=True)
            case "recall_motor":
                await bed.saved_motor(side, fields["head"], fields["foot"])
            case "recall_heat":
                await bed.saved_heat(fields["temperatures"])
            case "heat_schedule":
                await bed.schedule(
                    TILES[fields["zone"]],
                    fields["enabled"],
                    fields["start"],
                    fields["end"],
                    days,
                    fields["preset"],
                    fields["temperature"],
                )
            case "pad_temperature":
                await bed.pad_target(side, fields["temperature"])
            case "reserve":
                await bed.reserve(fields["start"], fields["enabled"], fields["hours"] == 2)
            case "upload_curve":
                await bed.upload_curve(side, slot, fields["points"])
            case _:
                await bed.edit_plan(side, slot, action.removesuffix("_plan"), body)

    await _preflight_and_execute(
        targets,
        AiMattressController,
        execute,
        validate=validate,
        require_live=True,
        admissions=admissions,
        resource=None,
    )


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "ai_mattress",
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                **SIDE_FIELD,
                vol.Required("action"): vol.In(_ACTIONS),
                vol.Required("settings"): dict,
                vol.Optional("confirmed"): bool,
            }
        ),
    )
