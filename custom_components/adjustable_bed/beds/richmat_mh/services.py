"""Richmat MH app aroma and light colour actions (Revive, Best Mattress, Blvd Home, HARMONY, Idealbed)."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from contextlib import suppress
from datetime import time
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...alarm import AlarmRequest
from ...const import DOMAIN, RUF_RICHMAT_APPS
from ...errors import invalid
from ...import_executor import async_import_modules
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _AlarmWriteStopped,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _defer_target_capability_reloads,
    _execute_preflighted,
    _family_command,
    _LiveCheck,
    _LiveCommandChecks,
    _preflight_and_execute,
    _preflight_each,
    _release_preflighted,
    _Selection,
)
from ..base import controller_as

if TYPE_CHECKING:
    from ...services import BedChild, BedTarget, _CommandAdmission
    from ..base import BedController
    from .controller import RichmatMhController

SERVICE_RICHMAT_MH_AROMA = "richmat_mh_aroma"
SERVICE_RICHMAT_MH_LIGHT_COLOR = "richmat_mh_light_color"
SERVICE_WSILVER_FIXED_ALARM = "wsilver_countdown_alarm"

_AROMA_FIELDS: dict[vol.Marker, object] = {
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("mode2_startup_minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
    vol.Required("mode3_startup_minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
    vol.Required("mode3_pause_hours"): vol.All(vol.Coerce(int), vol.Range(min=1, max=12)),
}
_AROMA_FIELDS.update(SIDE_FIELD.items())
AROMA_SCHEMA = vol.Schema(_AROMA_FIELDS)
_LIGHT_COLOR_FIELDS: dict[vol.Marker, object] = {
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("rgb_color"): vol.All(
        vol.ExactSequence((cv.byte, cv.byte, cv.byte)), vol.Coerce(tuple)
    ),
}
_LIGHT_COLOR_FIELDS.update(SIDE_FIELD.items())
LIGHT_COLOR_SCHEMA = vol.Schema(_LIGHT_COLOR_FIELDS)
WSILVER_FIXED_ALARM_SCHEMA = vol.Schema({
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("slot"): vol.All(vol.Coerce(int), vol.Range(min=1, max=3)),
    vol.Optional("time"): cv.time,
    **SIDE_FIELD,
})


async def _controller_class(call: ServiceCall) -> type[RichmatMhController]:
    """Load the controller off the event loop when an action first needs it."""
    await async_import_modules(call.hass, "beds.richmat_mh.controller")
    from .controller import RichmatMhController

    return RichmatMhController


async def _execute_link_checked(
    targets: list[tuple[BedTarget, str]],
    admissions: list[_CommandAdmission],
    links: _LiveCommandChecks,
    check: Callable[[BedChild, BedController], None],
    program: Callable[[BedController], Coroutine[Any, Any, None]],
) -> None:
    live = _LiveCheck(check, links)
    async with _defer_target_capability_reloads(targets):
        preflighted = await _preflight_each(
            targets, live.preflight,
            require_live=links.requires_live,
            retain_sequential_link=lambda controller: bool(links.linked_receivers) or links.requires_live(controller),
            use_ready_link=bool(links.linked_receivers), linked_receivers=links.linked_receivers,
        )
        try:
            links.require_current()
        except BaseException:
            await _release_preflighted(preflighted)
            raise
        await _execute_preflighted(
            targets, preflighted, live.command(targets, program),
            resource="configuration", admissions=admissions,
        )


async def _configuration_action(
    call: ServiceCall,
    program: Callable[[RichmatMhController], Coroutine[Any, Any, None]],
    supported: Callable[[RichmatMhController], bool],
) -> None:
    targets = _call_targets(call)
    admissions = [_capture_command_admission(parent, side, ("configuration",)) for parent, side in targets]
    controller_type = await _controller_class(call)
    receivers = [child for parent, side in targets for child in _command_targets(parent, side)]
    if not any(RUF_RICHMAT_APPS.get(child.bed_type) == "wsilver2" for child in receivers):
        await _preflight_and_execute(
            targets, controller_type, program, supported=supported, admissions=admissions,
        )
        return

    def check(target: BedChild, controller: BedController) -> None:
        family = controller_as(controller, controller_type)
        if family is None or not supported(family):
            raise invalid("feature_not_supported", device_name=target.name, feature="this action")

    links = _LiveCommandChecks(targets, call.service, check, linked_receivers=receivers)
    await _execute_link_checked(targets, admissions, links, check, _family_command(controller_type, program))


async def handle_richmat_mh_aroma(call: ServiceCall) -> None:
    """Write the aroma page's three timing sliders as the app does on release."""
    async def program(controller: RichmatMhController) -> None:
        await controller.richmat_mh_aroma(
            call.data["mode2_startup_minutes"],
            call.data["mode3_startup_minutes"],
            call.data["mode3_pause_hours"],
        )

    await _configuration_action(
        call, program, lambda controller: controller.supports_richmat_mh_aroma,
    )


async def handle_richmat_mh_light_color(call: ServiceCall) -> None:
    """Write the LED or button-light page's colour (one 10-byte frame)."""
    rgb: tuple[int, int, int] = call.data["rgb_color"]

    async def program(controller: RichmatMhController) -> None:
        await controller.set_light_color(rgb)

    await _configuration_action(
        call, program, lambda controller: controller.supports_richmat_mh_light_color,
    )


async def handle_wsilver_countdown_alarm(call: ServiceCall) -> None:
    """Set or clear the separate countdown on a W.Silver AMRN."""
    targets = _call_targets(call)
    selection = _Selection.capture(targets)
    admissions = [_capture_command_admission(parent, side, ("configuration",)) for parent, side in targets]
    at: time | None = call.data.get("time")
    if at is not None and (at.second or at.microsecond):
        raise invalid("alarm_time_whole_minutes")
    alarm = AlarmRequest(
        enabled=at is not None,
        hour=at.hour if at is not None else 0,
        minute=at.minute if at is not None else 0,
        slot=call.data["slot"],
        reference_time=dt_util.now(),
        time_provided=at is not None,
    )
    await async_import_modules(call.hass, "beds.ruf_richmat.controller")
    from ..ruf_richmat.controller import RufRichmatController

    def check(target: BedChild, controller: BedController) -> None:
        if not isinstance(controller, RufRichmatController) or not controller.supports_wsilver_fixed_alarm:
            raise invalid("feature_not_supported", device_name=target.name, feature="this alarm")

    async def program(controller: BedController) -> None:
        assert isinstance(controller, RufRichmatController)
        await controller.set_wsilver_fixed_alarm(alarm)

    def admit_selection() -> None:
        selection.require_unchanged(call)
        if selection.stopped():
            raise _AlarmWriteStopped

    links = _LiveCommandChecks(
        targets, lambda ctrl: isinstance(ctrl, RufRichmatController), check,
        validate_selection=admit_selection,
    )
    with suppress(_AlarmWriteStopped):
        await _execute_link_checked(targets, admissions, links, check, program)


def async_register_richmat_mh_services(hass: HomeAssistant) -> None:
    """Register the Richmat MH configuration actions."""
    hass.services.async_register(
        DOMAIN, SERVICE_RICHMAT_MH_AROMA, handle_richmat_mh_aroma, schema=AROMA_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_RICHMAT_MH_LIGHT_COLOR, handle_richmat_mh_light_color,
        schema=LIGHT_COLOR_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, SERVICE_WSILVER_FIXED_ALARM, handle_wsilver_countdown_alarm,
        schema=WSILVER_FIXED_ALARM_SCHEMA,
    )
