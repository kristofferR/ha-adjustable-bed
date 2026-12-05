"""Automatic anti-snore and local sleep-history actions for meise.motion."""

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.meise_motion import LEVELS, POSITIONS
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
)

if TYPE_CHECKING:
    from .controller import MeiseMotionController


async def handle_sleep_settings(call: ServiceCall) -> ServiceResponse:
    targets = _call_targets(call)
    operation = call.data["operation"]
    if operation == "history" and sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.meise_motion.controller")
    from .controller import MeiseMotionController

    result: ServiceResponse = {}

    def validate(controller: MeiseMotionController) -> None:
        controller.validate_sleep_settings()
        if operation == "anti_snore":
            controller.validate_user_control()

    async def execute(controller: MeiseMotionController) -> None:
        validate(controller)
        if operation == "anti_snore":
            await controller.set_anti_snore(
                call.data["enabled"], POSITIONS[call.data["position"]], LEVELS[call.data["level"]]
            )
            return
        acknowledge = call.data["acknowledge"]
        transfer = await controller.read_history(
            all_records=call.data["all_records"], acknowledge=acknowledge
        )
        result["received"] = transfer.has_reply
        if acknowledge:
            result["acknowledged"] = bool(transfer.rows)
        result["records"] = [
            {
                "time": row.time.isoformat(),
                "heart": row.raw[3],
                "breath": row.raw[4],
                "state": row.raw[5],
                "sleep_state": row.raw[6] & 15 if row.raw[6] & 15 in (1, 2, 3, 4) else 0,
            }
            for row in transfer.rows
        ]

    await _preflight_and_execute(
        targets,
        MeiseMotionController,
        execute,
        validate=validate,
        resource="*",
        admit=True,
        admissions=admissions,
    )
    return result


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "meise_motion_sleep",
        handle_sleep_settings,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required("operation"): vol.In(("anti_snore", "history")),
            vol.Optional("enabled", default=True): bool,
            vol.Optional("position", default="head"): vol.In(POSITIONS),
            vol.Optional("level", default="low"): vol.In(LEVELS),
            vol.Optional("all_records", default=False): bool,
            vol.Optional("acknowledge", default=False): bool,
            **SIDE_FIELD,
        }),
        supports_response=SupportsResponse.OPTIONAL,
    )
