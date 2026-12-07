"""AI Bed typed services through shared targeting, admission and serialization."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util.json import JsonObjectType

from ...alarm import WEEKDAYS as MONDAY_FIRST_WEEKDAYS
from ...const import DOMAIN
from ...errors import invalid, rejected
from ...import_executor import async_import_modules
from ...profiles.mpe_v2 import ADAPTIVE_ZONES
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _execute_preflighted,
    _family_command,
    _preflight_and_execute,
    _release_preflighted,
    _validation_controller,
    _whole_number,
)
from ..base import require_controller
from .qc import ITEMS
from .requests import Request


def _weekday_monday_zero(value: object) -> int:
    if isinstance(value, str) and value.lower() in MONDAY_FIRST_WEEKDAYS:
        return MONDAY_FIRST_WEEKDAYS.index(value.lower())
    number = _whole_number(value)
    if not 0 <= number <= 6:
        raise vol.Invalid("weekday must be 0..6 or a weekday name")
    return number


async def handle_request(call: ServiceCall) -> None:
    action = call.data["action"]
    if call.data.get("confirmed") is not True:
        if action == "privacy_pin":
            raise invalid("confirmation_required", action="change the AI Bed privacy PIN")
        if action == "sleep_aid" and all(call.data[key] == 0 for key in ("head", "foot", "duration")):
            raise invalid("confirmation_required", action="set the AI Bed Sleep Aid gears and duration to zero")
    targets = _call_targets(call)
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.ai_bed.controller")
    from .controller import AiBedController

    fields = {
        key: value
        for key, value in call.data.items()
        if key not in (CONF_DEVICE_ID, "side", "confirmed")
    }
    fields["weekdays"] = tuple(fields.get("weekdays", ()))
    request = Request(**fields)
    preflighted = []
    try:
        for parent, side in targets:
            for child in _command_targets(parent, side):
                bed = require_controller(
                    await _validation_controller(parent, child, preflighted), AiBedController
                )
                bed.validate_request(request)

        async def execute(controller):
            bed = require_controller(controller, AiBedController)
            # Sequential pairs release the link when this callback returns.
            stamp = await bed.prepare_request(request)
            await bed.execute_request(request, stamp)

        await _execute_preflighted(
            targets, preflighted, _family_command(AiBedController, execute), admissions=admissions
        )
    except (ValueError, NotImplementedError, TypeError) as error:
        raise rejected(error) from error
    finally:
        await _release_preflighted(preflighted)


async def handle_production_qc(call: ServiceCall) -> ServiceResponse:
    if call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="run the AI Bed production-line QC check")

    targets = _call_targets(call)
    if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("one_bed_only")

    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.ai_bed.controller")
    from .controller import AiBedController

    items = tuple(dict.fromkeys(call.data["items"]))
    response: ServiceResponse = {}

    async def execute(controller: AiBedController) -> None:
        verdicts: JsonObjectType = dict(await controller.run_production_qc(items))
        response["verdicts"] = verdicts

    await _preflight_and_execute(
        targets,
        AiBedController,
        execute,
        supported=lambda controller: controller.supports_production_qc,
        resource="*",
        admissions=admissions,
    )
    if not response:
        raise invalid("ai_bed_qc_cancelled")
    return response


async def handle_firmness(call: ServiceCall) -> None:
    targets = _call_targets(call)
    data = call.data
    zones = {zone: data[zone] for zone in ADAPTIVE_ZONES if zone in data}
    side = int(data["mattress_side"] == "right")
    await async_import_modules(call.hass, "beds.ai_bed.adaptive")
    from .adaptive import MpeAdaptiveController

    def validate(bed: MpeAdaptiveController) -> None:
        bed.firmness_command(side, zones)

    await _preflight_and_execute(
        targets, MpeAdaptiveController,
        lambda bed: bed.set_firmness(side, zones),
        validate=validate,
    )


async def handle_sleep_schedule(call: ServiceCall) -> None:
    targets = _call_targets(call)
    await async_import_modules(call.hass, "beds.ai_bed.adaptive")
    from .adaptive import MpeAdaptiveController

    await _preflight_and_execute(
        targets, MpeAdaptiveController,
        lambda bed: bed.set_sleep_schedule(call.data["start_time"], call.data["end_time"]),
    )


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "ai_bed",
        handle_request,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("action"): vol.In(
                    (
                        "inflation",
                        "vibration_apply",
                        "vibration_preview",
                        "privacy_pin",
                        "settings_query",
                        "sleep_aid",
                    )
                ),
                vol.Optional("enabled", default=True): cv.boolean,
                vol.Optional("hour", default=0): vol.All(_whole_number, vol.Range(min=0, max=23)),
                vol.Optional("minute", default=0): vol.All(
                    _whole_number, vol.Range(min=0, max=59)
                ),
                vol.Optional("weekdays", default=[]): [_weekday_monday_zero],
                vol.Optional("mode", default=0): vol.All(_whole_number, vol.Range(min=0, max=2)),
                vol.Optional("head", default=1): vol.All(_whole_number, vol.Range(min=0, max=15)),
                vol.Optional("foot", default=1): vol.All(_whole_number, vol.Range(min=0, max=15)),
                vol.Optional("duration", default=0): vol.All(_whole_number, vol.Range(min=0, max=60)),
                vol.Optional("seconds", default=5): vol.All(
                    _whole_number, vol.In((3, 5, 10, 15, 30))
                ),
                vol.Optional("pin", default=""): str,
                vol.Optional("music_stop", default=False): cv.boolean,
                vol.Optional("music_track"): vol.All(_whole_number, vol.Range(min=1, max=12)),
                vol.Optional("music_volume"): vol.All(_whole_number, vol.Range(min=0, max=30)),
                vol.Optional("music_minutes"): vol.All(_whole_number, vol.Range(min=1, max=60)),
                vol.Optional("confirmed", default=False): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "ai_bed_qc",
        handle_production_qc,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("items"): vol.All([vol.In(ITEMS)], vol.Length(min=1, max=len(ITEMS))),
                vol.Optional("confirmed", default=False): bool,
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN, "mpe_set_firmness", handle_firmness,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required("mattress_side"): vol.In(("left", "right")),
            **{vol.Optional(zone): vol.All(_whole_number, vol.Range(min=15, max=100))
               for zone in ADAPTIVE_ZONES},
            **SIDE_FIELD,
        }),
    )
    hass.services.async_register(
        DOMAIN, "mpe_set_sleep_schedule", handle_sleep_schedule,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required("start_time"): cv.time,
            vol.Required("end_time"): cv.time,
            **SIDE_FIELD,
        }),
    )
