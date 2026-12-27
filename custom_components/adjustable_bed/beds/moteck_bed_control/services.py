"""Set a position, massage and the light at once, as the app's reminders do."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN, SIDE_BOTH
from ...errors import invalid
from ...import_executor import async_import_modules
from ...paired_coordinator import SingleAddressPairedCoordinator
from ...profiles import moteck_bed_control as app
from ...services import (
    DEVICE_IDS,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
    _whole_number,
)

SERVICE_ROUTINE = "moteck_bed_control_routine"


async def handle(call: ServiceCall) -> None:
    data = call.data
    targets = _call_targets(call)
    if any(
        side != SIDE_BOTH and isinstance(parent, SingleAddressPairedCoordinator)
        for parent, side in targets
    ):
        raise invalid("moteck_bed_control_routine_side")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.moteck_bed_control.controller")
    from .controller import MoteckBedControlController

    async def run(bed: MoteckBedControlController) -> None:
        await bed.run_routine(
            position=data.get("position"), massage=data["massage"], level=data["level"],
            minutes=data["duration"], light=data["light"],
        )

    await _preflight_and_execute(
        targets, MoteckBedControlController, run,
        cancel_running=True, resource="*", admit=True, admissions=admissions,
    )


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        SERVICE_ROUTINE,
        handle,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Optional("position"): vol.In(app.POSITIONS),
                vol.Optional("massage", default="none"): vol.In(app.ROUTINE_MASSAGE),
                vol.Optional("level", default=1): vol.All(
                    _whole_number, vol.In(app.ROUTINE_LEVELS)
                ),
                vol.Optional("duration", default=10): vol.All(
                    _whole_number, vol.In(app.MASSAGE_MINUTES)
                ),
                # The frame always sets the light, so the caller chooses.
                vol.Required("light"): vol.In(app.ROUTINE_LIGHT),
            }
        ),
    )
