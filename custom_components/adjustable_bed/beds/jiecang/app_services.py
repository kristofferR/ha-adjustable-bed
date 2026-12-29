"""Jiecang app alarm and wake actions."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...paired_coordinator import PairedBedCoordinator
from ...services import (
    ATTR_FOOT_LEVEL,
    ATTR_HEAD_LEVEL,
    ATTR_PRESET,
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _execute_preflighted,
    _family_command,
    _LiveCommandChecks,
    _preflight_capability,
    _preflight_each,
    _release_preflighted,
)

if TYPE_CHECKING:
    from ...paired_coordinator import BedChild
    from ..base import BedController

SERVICE_JIECANG_WAKE = "jiecang_wake"
SERVICE_JIECANG_STOP_WAKE = "jiecang_stop_wake"
JIECANG_WAKE_PRESETS = ("flat", "zero_g", "anti_snore", "memory_1", "memory_2", "yoga")


async def handle_jiecang_wake(call: ServiceCall) -> None:
    """Start the app's wake routine with its preset and massage levels."""
    targets = _call_targets(call)
    admissions = [_capture_command_admission(coordinator, side) for coordinator, side in targets]
    await async_import_modules(call.hass, "beds.jiecang.controller", "beds.jiecang.dreamask")
    from .controller import JiecangProfileController
    from .dreamask import DreamaskController

    preset = call.data[ATTR_PRESET]
    head_level = call.data[ATTR_HEAD_LEVEL]
    foot_level = call.data[ATTR_FOOT_LEVEL]
    def needs_live(controller: BedController) -> bool:
        return isinstance(controller, DreamaskController) and controller.wake_requires_live_capabilities(
            preset, head_level, foot_level,
        )

    def validate_options(_child: BedChild, controller: BedController) -> None:
        if isinstance(controller, DreamaskController):
            controller.validate_wake(preset, head_level, foot_level)

    links = _LiveCommandChecks(
        targets, needs_live, validate_options, sequential_error="dreamask_wake_sequential",
    )

    async def validate(child: BedChild, controller: BedController) -> None:
        if not isinstance(controller, JiecangProfileController) or not controller.supports_wake_routine:
            raise invalid("feature_not_supported", device_name=child.name, feature="this action")
        controller.validate_wake_massage(head_level, foot_level)
        if isinstance(controller, DreamaskController) and needs_live(controller):
            await controller.async_validate_wake(preset, head_level, foot_level)
            links.record(child, controller)
        elif preset == "yoga":
            raise invalid("option_unavailable")

    async def wake(controller: JiecangProfileController) -> None:
        await links.execute(controller, run_wake)

    async def run_wake(controller: BedController) -> None:
        await controller.execute_wake_routine(preset=preset, head_level=head_level, foot_level=foot_level)

    preflighted = await _preflight_each(
        targets, validate, require_live=needs_live, retain_sequential_link=needs_live,
    )
    try:
        links.require_current()
    except BaseException:
        await _release_preflighted(preflighted)
        raise
    await _execute_preflighted(
        targets,
        preflighted,
        _family_command(JiecangProfileController, wake),
        cancel_running=True,
        resource=None,
        admissions=admissions,
    )


async def handle_jiecang_stop_wake(call: ServiceCall) -> None:
    """Stop active wake massage without changing the stored clock alarm."""
    targets = _call_targets(call)
    await async_import_modules(call.hass, "beds.jiecang.controller")
    from .controller import JiecangProfileController

    preflighted = await _preflight_capability(
        targets,
        JiecangProfileController,
        lambda controller: controller.supports_wake_routine,
    )
    stop = _family_command(JiecangProfileController, lambda controller: controller.stop_wake_routine())
    try:
        results = await asyncio.gather(
            *(
                bed.async_stop_motor(stop, "*", side=side, stream_member=False)
                if isinstance(bed, PairedBedCoordinator)
                else bed.async_stop_motor(stop, "*", stream_member=False)
                for bed, side in targets
            ),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result
    finally:
        await _release_preflighted(preflighted)


def async_register_jiecang_app_services(hass: HomeAssistant) -> None:
    """Register the Jiecang app alarm and wake actions."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_JIECANG_WAKE,
        handle_jiecang_wake,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Optional(ATTR_PRESET, default="flat"): vol.In(JIECANG_WAKE_PRESETS),
                vol.Optional(ATTR_HEAD_LEVEL, default=0): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=3)
                ),
                vol.Optional(ATTR_FOOT_LEVEL, default=0): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=3)
                ),
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_JIECANG_STOP_WAKE,
        handle_jiecang_stop_wake,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                **SIDE_FIELD,
            }
        ),
    )
