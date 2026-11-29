"""Direct mood-light color for Froli's verified RGB remotes."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN
from ...import_executor import async_import_modules


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        DEVICE_IDS,
        SIDE_FIELD,
        _call_targets,
        _invalid,
        _preflight_and_execute,
        _whole_number,
    )

    async def set_mood_color(call: ServiceCall) -> None:
        await async_import_modules(hass, "beds.vibradorm.app")
        from .app import VibradormAppController

        def validate(controller: VibradormAppController) -> None:
            if controller.profile.app_profile != "froli" or not controller.profile.rgb:
                raise _invalid("feature_not_supported", device_name="This bed", feature="direct RGB color")

        color = call.data["rgb_color"]
        await _preflight_and_execute(
            _call_targets(call),
            VibradormAppController,
            lambda controller: controller.set_mood_color((color[0], color[1], color[2])),
            validate=validate,
            cancel_running=True,
            resource="*",
            admit=True,
        )

    hass.services.async_register(
        DOMAIN,
        "vibradorm_set_mood_color",
        set_mood_color,
        schema=vol.Schema({
            vol.Required("device_id"): DEVICE_IDS,
            **SIDE_FIELD,
            vol.Required("rgb_color"): vol.ExactSequence(
                [vol.All(_whole_number, vol.Range(min=0, max=255))] * 3
            ),
        }),
    )
