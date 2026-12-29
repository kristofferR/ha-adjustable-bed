"""Configure the time window for automatic anti-snore response."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...import_executor import async_import_modules
from ...profiles.medeli_lace import SENSITIVITY

SERVICE_ANTI_SNORE = "medeli_lace_anti_snore"


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        DEVICE_IDS,
        _call_targets,
        _capture_command_admission,
        _preflight_and_execute,
    )

    async def anti_snore(call: ServiceCall) -> None:
        targets = _call_targets(call)
        admissions = [
            _capture_command_admission(target, side, ("configuration",)) for target, side in targets
        ]
        await async_import_modules(call.hass, "beds.medeli_lace.controller")
        from .controller import MedeliLaceController

        data = call.data
        await _preflight_and_execute(
            targets,
            MedeliLaceController,
            lambda bed: bed.set_anti_snore(
                data["enabled"],
                data["start_time"],
                data["end_time"],
                data["sensitivity"],
            ),
            require_live=True,
            validate=lambda bed: bed.require_schedule_feedback(),
            admissions=admissions,
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_ANTI_SNORE,
        anti_snore,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("enabled"): bool,
                vol.Required("start_time"): cv.time,
                vol.Required("end_time"): cv.time,
                vol.Optional("sensitivity", default="high"): vol.In(SENSITIVITY),
            }
        ),
    )
