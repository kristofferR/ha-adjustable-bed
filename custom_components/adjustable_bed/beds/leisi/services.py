"""The hours in which the bed reacts to snoring."""

from __future__ import annotations

from datetime import time

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.leisi import SNORE_SENSITIVITY

SERVICE_SNORE_RESPONSE = "leisi_snore_response"


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        DEVICE_IDS,
        SIDE_FIELD,
        _call_targets,
        _capture_command_admission,
        _preflight_and_execute,
    )

    async def snore_response(call: ServiceCall) -> None:
        data = call.data
        times = [data.get("start_time"), data.get("end_time")]
        if data["enabled"] and None in times:
            raise invalid("leisi_snore_times_required")
        # The bed stores no seconds.
        start, end = (at or time() for at in times)
        targets = _call_targets(call)
        admissions = [
            _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
        ]
        await async_import_modules(call.hass, "beds.leisi.controller")
        from .controller import LeisiController

        await _preflight_and_execute(
            targets,
            LeisiController,
            lambda bed: bed.set_snore_response(
                start, end, enabled=data["enabled"], sensitivity=data["sensitivity"]
            ),
            admissions=admissions,
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_SNORE_RESPONSE,
        snore_response,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                **SIDE_FIELD,
                vol.Required("enabled"): bool,
                vol.Optional("start_time"): cv.time,
                vol.Optional("end_time"): cv.time,
                vol.Optional("sensitivity", default="medium"): vol.In(SNORE_SENSITIVITY),
            }
        ),
    )
