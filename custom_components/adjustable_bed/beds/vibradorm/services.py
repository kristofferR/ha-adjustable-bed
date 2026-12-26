"""Actions specific to Vibradorm app profiles."""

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
        _capture_command_admission,
        _invalid,
        _preflight_and_execute,
        _whole_number,
    )

    async def apply_lattoflex_position(call: ServiceCall) -> None:
        targets = _call_targets(call)
        admissions = [
            _capture_command_admission(coordinator, side, ("motor:*",))
            for coordinator, side in targets
        ]
        await async_import_modules(hass, "beds.vibradorm.lattoflex")
        from ...profiles.lattoflex import drawing_targets
        from .lattoflex import LattoflexController

        position = drawing_targets(
            call.data["head"], call.data["back"], call.data["legs"], call.data["feet"], call.data["bed_height"],
        )
        await _preflight_and_execute(
            targets,
            LattoflexController,
            lambda controller: controller.apply_drawing(position, call.data["duration_ms"]),
            supported=lambda controller: controller.supports_preset_flat,
            cancel_running=True,
            resource="motor:*",
            admit=True,
            admissions=admissions,
        )

    hass.services.async_register(
        DOMAIN,
        "lattoflex_apply_position",
        apply_lattoflex_position,
        schema=vol.Schema({
            vol.Required("device_id"): DEVICE_IDS,
            **{vol.Required(axis): vol.All(_whole_number, vol.Range(min=0, max=100))
               for axis in ("head", "back", "legs", "feet", "bed_height")},
            vol.Optional("duration_ms", default=1000): vol.All(
                _whole_number, vol.Range(min=100, max=30000)
            ),
        }),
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
