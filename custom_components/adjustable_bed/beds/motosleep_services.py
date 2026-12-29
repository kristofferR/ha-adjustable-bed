"""Confirmed MotoSleep receiver configuration."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import ATTR_NAME, CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ..const import DOMAIN
from ..errors import invalid
from ..import_executor import async_import_modules
from ..profiles.motosleep import configuration_words


def register_services(hass: HomeAssistant) -> None:
    from ..services import (
        DEVICE_IDS,
        SIDE_FIELD,
        _call_targets,
        _capture_command_admission,
        _command_targets,
        _preflight_and_execute,
    )

    async def configure(call: ServiceCall) -> None:
        if not call.data["confirmed"]:
            raise invalid("confirmation_required", action="configure the MotoSleep receiver")
        name = call.data[ATTR_NAME]
        try:
            configuration_words(name)
        except ValueError as error:
            raise invalid("motosleep_invalid_configuration") from error
        targets = _call_targets(call)
        if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
            raise invalid("one_bed_only")
        admissions = [_capture_command_admission(parent, side) for parent, side in targets]
        await async_import_modules(hass, "beds.motosleep")
        from .motosleep import MotoSleepController

        await _preflight_and_execute(
            targets,
            MotoSleepController,
            lambda bed: bed.configure_receiver(name),
            supported=lambda bed: bed.supports_receiver_configuration,
            admissions=admissions,
        )

    hass.services.async_register(
        DOMAIN,
        "motosleep_configure_receiver",
        configure,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_NAME): cv.string,
                vol.Required("confirmed"): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
