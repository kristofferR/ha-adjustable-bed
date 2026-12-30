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
    _execute_preflighted,
    _family_command,
    _LiveCheck,
    _LiveCommandChecks,
    _preflight_and_execute,
    _preflight_each,
)

if TYPE_CHECKING:
    from ...services import BedChild
    from ..base import BedController
    from .sleep_assist_pro import SleepAssistProController


async def _apply(
    call: ServiceCall,
    command: Callable[[SleepAssistProController], Awaitable[None]],
    *,
    single_target: bool = False,
    motion_setup: bool = False,
) -> None:
    targets = _call_targets(call)
    if single_target and len(targets) != 1:
        raise invalid("single_command_target_required")
    admissions = [
        _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
    ]
    await async_import_modules(call.hass, "beds.keeson.sleep_assist_pro")
    from .sleep_assist_pro import SleepAssistProController

    if motion_setup:
        def check(target: BedChild, controller: BedController) -> None:
            if not isinstance(controller, SleepAssistProController) or not controller.supports_motion_setup:
                raise invalid("feature_not_supported", device_name=target.name, feature="this action")
            controller.validate_motion_setup()

        links = _LiveCommandChecks(targets, lambda bed: isinstance(bed, SleepAssistProController), check)
        live = _LiveCheck(check, links)
        preflighted = await _preflight_each(
            targets, live.preflight, inspection=True, require_live=links.requires_live, use_ready_link=True,
        )
        await _execute_preflighted(
            targets, preflighted, live.command(targets, _family_command(SleepAssistProController, command)),
            admissions=admissions,
        )
        return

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
    settings = data["lift_time"], data["lift_speed"], data["down_time"], data["down_speed"]
    await _apply(
        call, lambda bed: bed.apply_motion_setup(settings, enable_recording=data["enable_recording"]),
        motion_setup=True,
    )


async def model_motion_parameters(call: ServiceCall) -> None:
    if not call.data["confirmed"]:
        raise invalid("confirmation_required", action="change the bed's movement settings")
    await _apply(
        call, lambda bed: bed.apply_motion_setup(None, enable_recording=call.data["enable_recording"]),
        single_target=True, motion_setup=True,
    )


async def set_sleep_recording(call: ServiceCall) -> None:
    enabled, confirmed = call.data["enabled"], call.data["confirmed"]
    if not enabled and not confirmed:
        raise invalid("confirmation_required", action="turn off sleep recording")
    await _apply(call, lambda bed: bed.set_sleep_recording(enabled, confirmed=confirmed))


async def apply_sleep_gain(call: ServiceCall) -> None:
    gain, confirmed = call.data["gain"], call.data["confirmed"]
    if not confirmed:
        raise invalid("confirmation_required", action="apply the bed's sleep sensing gain")
    await _apply(call, lambda bed: bed.apply_sleep_gain(gain, confirmed=confirmed), single_target=True)


async def apply_bed_leave(call: ServiceCall) -> None:
    queen, king, confirmed = (call.data[key] for key in ("queen", "king", "confirmed"))
    if not confirmed:
        raise invalid("confirmation_required", action="apply the bed's bed-exit settings")
    await _apply(
        call, lambda bed: bed.apply_bed_leave(queen, king, confirmed=confirmed), single_target=True,
    )


async def _setting(call: ServiceCall, frame: bytes) -> None:
    await _apply(call, lambda bed: bed.write_bed_setting(frame))


def register_services(hass: HomeAssistant) -> None:
    target = {vol.Required(CONF_DEVICE_ID): DEVICE_IDS}
    byte = vol.All(int, vol.Range(min=0, max=255))
    word = vol.All(int, vol.Range(min=0, max=65535))
    hour = vol.All(int, vol.Range(min=-1, max=23))
    confirmation = {vol.Optional("confirmed", default=False): bool}
    leave_group = vol.All(str, vol.Match(r"[0-9a-fA-F]{16}\Z"))
    sleep_settings = (
        ("set_sleep_recording", set_sleep_recording, {
            vol.Required("enabled"): bool, **confirmation,
        }),
        ("apply_sleep_gain", apply_sleep_gain, {
            vol.Required("gain"): vol.All(str, vol.Match(r"[0-9a-fA-F]{2}\Z")),
            **confirmation,
        }),
        ("apply_bed_leave", apply_bed_leave, {
            vol.Required("queen"): leave_group, vol.Required("king"): leave_group,
            **confirmation,
        }),
    )
    for name, handler, fields in sleep_settings:
        hass.services.async_register(
            DOMAIN, f"sleep_assist_pro_{name}", handler, schema=vol.Schema({**target, **fields})
        )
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
                vol.Optional("enable_recording", default=False): bool,
                **confirmation,
            },
        ),
    )
    for name, handler, fields in services:
        hass.services.async_register(
            DOMAIN, f"sleep_assist_pro_{name}", handler,
            schema=vol.Schema({**target, **SIDE_FIELD, **fields}),
        )
    hass.services.async_register(
        DOMAIN, "sleep_assist_pro_model_motion_parameters", model_motion_parameters,
        schema=vol.Schema({**target, **confirmation, vol.Optional("enable_recording", default=False): bool}),
    )
