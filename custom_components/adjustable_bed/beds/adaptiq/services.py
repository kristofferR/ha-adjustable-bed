"""Adaptiq Sleep profile actions for one physical mattress."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.adaptiq import BODIES, POSTURES
from .comfort import OPERATIONS, SLOT_ACTIONS


def register_services(hass: HomeAssistant) -> None:
    from ...services import (
        DEVICE_IDS,
        SIDE_FIELD,
        _call_targets,
        _capture_command_admission,
        _command_targets,
        _preflight_and_execute,
        _whole_number,
    )

    async def handle(call: ServiceCall) -> None:
        operation = call.data["operation"]
        replacing = "body" in call.data and operation != "preview_code"
        destructive = operation in (*SLOT_ACTIONS, "reset", "reset_zones", "import_code")
        if (replacing or destructive) and not call.data.get("confirmed"):
            raise invalid("confirmation_required", action="change the mattress profile")
        targets = _call_targets(call)
        if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
            raise invalid("one_bed_only")
        admissions = [
            _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
        ]
        await async_import_modules(hass, "beds.adaptiq.controller")
        from .controller import AdaptiqController

        options = {
            key: value
            for key, value in call.data.items()
            if key not in ("device_id", "side", "confirmed", "operation")
        }

        def validate(controller: AdaptiqController) -> None:
            # Reject bad imports before a reconnect can reapply an opted-in profile.
            controller.profile_plan(operation, **options)

        async def execute(controller: AdaptiqController) -> None:
            await controller.profile_action(operation, **options)

        await _preflight_and_execute(
            targets, AdaptiqController, execute, validate=validate, admissions=admissions
        )

    hass.services.async_register(
        DOMAIN,
        "adaptiq_profile",
        handle,
        schema=vol.Schema(
            {
                vol.Required("device_id"): DEVICE_IDS,
                vol.Required("operation"): vol.In(OPERATIONS),
                vol.Optional("posture"): vol.In(POSTURES),
                vol.Optional("body"): vol.In(BODIES),
                vol.Optional("weight_kg"): vol.All(_whole_number, vol.Range(min=0, max=2147483647)),
                vol.Optional("general"): vol.All(_whole_number, vol.Range(min=-5, max=5)),
                vol.Optional("adjustments"): vol.All(
                    [vol.All(_whole_number, vol.Range(min=-15, max=15))], vol.Length(min=5, max=5)
                ),
                vol.Optional("comfort_code"): str,
                vol.Optional("zone"): vol.All(_whole_number, vol.Range(min=1, max=5)),
                vol.Optional("level"): vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
                vol.Optional("enabled"): cv.boolean,
                vol.Optional("assigned"): cv.boolean,
                vol.Optional("reapply"): cv.boolean,
                vol.Optional("confirmed"): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
