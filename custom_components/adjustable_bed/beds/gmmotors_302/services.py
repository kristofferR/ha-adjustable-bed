"""Layout-numbered app keys and TE00 local recordings."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.gmmotors_302 import PLAYBACK
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
    _whole_number,
)


async def _handle(call: ServiceCall) -> None:
    targets = _call_targets(call)
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.gmmotors_302.controller")
    from .controller import GmBedController

    if call.service == "gmmotors_302_key":
        key = call.data["key"]

        def validate(controller: GmBedController) -> None:
            controller.validate_key(key)

        async def command(controller: GmBedController) -> None:
            await controller.press(key)
    else:
        operation = call.data["operation"]
        if operation in ("record", "clear") and call.data.get("confirmed") is not True:
            raise invalid("button_confirmation_required")

        def validate(controller: GmBedController) -> None:
            controller.validate_recording(operation, call.data["duration"])

        async def command(controller: GmBedController) -> None:
            await controller.recording(operation, call.data["duration"], call.data["gap"])

    await _preflight_and_execute(
        targets,
        GmBedController,
        command,
        validate=validate,
        # A live command used as a preflight would preempt the shared worker.
        # Check cached state here and revalidate in press/recording on the live link.
        resource="*",
        cancel_running=True,
        admissions=admissions,
    )


def register_services(hass: HomeAssistant) -> None:
    target = {vol.Required(CONF_DEVICE_ID): DEVICE_IDS}
    hass.services.async_register(
        DOMAIN,
        "gmmotors_302_key",
        _handle,
        vol.Schema({**target, vol.Required("key"): vol.All(_whole_number, vol.Range(min=1))}),
    )
    operations = (
        "record",
        "finish",
        "play",
        "pause",
        "stop",
        "clear",
        *(key for key in PLAYBACK if key != "stop"),
    )
    hass.services.async_register(
        DOMAIN,
        "gmmotors_302_recording",
        _handle,
        vol.Schema(
            {
                **target,
                vol.Required("operation"): vol.In(operations),
                vol.Optional("confirmed"): bool,
                vol.Optional("duration", default=0): vol.All(
                    _whole_number, vol.Range(min=0, max=65534)
                ),
                vol.Optional("gap", default=0): vol.All(_whole_number, vol.Range(min=0, max=65534)),
            }
        ),
    )
