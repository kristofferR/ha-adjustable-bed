"""Sleep Assist Pro settings that take product parameters or a Flat delay."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...codec import sleep_assist_pro as codec
from ...codec import sleep_assistant
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
)

if TYPE_CHECKING:
    from .sleep_assist_pro import SleepAssistProController


async def _apply(
    call: ServiceCall,
    command: Callable[[SleepAssistProController], Awaitable[None]],
) -> None:
    targets = _call_targets(call)
    admissions = [
        _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
    ]
    await async_import_modules(call.hass, "beds.keeson.sleep_assist_pro")
    from .sleep_assist_pro import SleepAssistProController

    await _preflight_and_execute(
        targets,
        SleepAssistProController,
        command,
        supported=lambda controller: controller.profile.route == "p3",
        admissions=admissions,
    )


async def timed_flat(call: ServiceCall) -> None:
    minutes = call.data["minutes"]
    await _apply(call, lambda bed: bed.set_timed_flat(minutes))


async def anti_snore_hours(call: ServiceCall) -> None:
    await _setting(call, sleep_assistant.anti_hours(call.data["start_hour"], call.data["end_hour"]))


async def anti_snore_parameters(call: ServiceCall) -> None:
    data = call.data
    await _setting(
        call,
        codec.anti_snore_parameters(
            data["level"],
            data["intensity"],
            data["samples"],
            data["period"],
            data["movement"],
        ),
    )


async def motion_parameters(call: ServiceCall) -> None:
    data = call.data
    if not data["confirmed"]:
        raise invalid("confirmation_required", action="change the bed's movement settings")
    await _setting(
        call,
        sleep_assistant.bed_calibration(
            data["lift_time"],
            data["lift_speed"],
            data["down_time"],
            data["down_speed"],
        ),
    )


async def _setting(call: ServiceCall, frame: bytes) -> None:
    await _apply(call, lambda bed: bed.write_bed_setting(frame))


def register_services(hass: HomeAssistant) -> None:
    target = {vol.Required(CONF_DEVICE_ID): DEVICE_IDS, **SIDE_FIELD}
    byte = vol.All(int, vol.Range(min=0, max=255))
    word = vol.All(int, vol.Range(min=0, max=65535))
    hour = vol.All(int, vol.Range(min=-1, max=23))
    services = (
        ("timed_flat", timed_flat, {vol.Required("minutes"): vol.In(range(0, 121, 20))}),
        (
            "anti_snore_hours",
            anti_snore_hours,
            {
                vol.Required("start_hour"): hour,
                vol.Required("end_hour"): hour,
            },
        ),
        (
            "anti_snore_parameters",
            anti_snore_parameters,
            {
                vol.Required("level"): vol.All(int, vol.Range(min=0, max=3)),
                **{
                    vol.Required(key): byte
                    for key in ("intensity", "samples", "period", "movement")
                },
            },
        ),
        (
            "motion_parameters",
            motion_parameters,
            {
                vol.Required("lift_time"): word,
                vol.Required("lift_speed"): byte,
                vol.Required("down_time"): word,
                vol.Required("down_speed"): byte,
                vol.Optional("confirmed", default=False): bool,
            },
        ),
    )
    for name, handler, fields in services:
        hass.services.async_register(
            DOMAIN, f"sleep_assist_pro_{name}", handler, schema=vol.Schema({**target, **fields})
        )
