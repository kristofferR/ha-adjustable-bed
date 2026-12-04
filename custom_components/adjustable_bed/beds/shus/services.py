"""Explicit SHUS schedule and firmness-gauge actions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...alarm import WEEKDAYS
from ...const import BED_TYPE_SHUS, DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles import shus as app
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)

if TYPE_CHECKING:
    from ...services import BedChild, BedTarget
    from .controller import ShusController

_INFLATION = "shus_set_inflation"
_GAUGE = "shus_run_firmness_gauge"
_CANCEL_GAUGE = "shus_cancel_firmness_gauge"
_MATTRESS_SIDES = ("left", "right")


def _target(call: ServiceCall) -> tuple[tuple[BedTarget, str], BedChild]:
    targets = _call_targets(call)
    if len(targets) != 1:
        raise invalid("single_command_target_required")
    [target] = targets
    receivers = _command_targets(*target)
    if len(receivers) != 1:
        raise invalid("single_command_target_required")
    [receiver] = receivers
    if receiver.bed_type != BED_TYPE_SHUS:
        raise invalid("feature_not_supported", device_name=receiver.name, feature="this action")
    return target, receiver


async def _set_inflation(call: ServiceCall) -> None:
    target, _receiver = _target(call)
    admission = _capture_command_admission(*target, ("configuration",))
    await async_import_modules(call.hass, "beds.shus.controller")
    from .controller import ShusController, weekday_mask

    enabled = call.data["enabled"]
    hour, minute = call.data.get("hour"), call.data.get("minute")
    weekdays = tuple(WEEKDAYS.index(day) for day in call.data.get("weekdays", ()))
    if (hour is None) != (minute is None) or enabled and hour is None:
        raise invalid("shus_schedule_time")
    if enabled:
        weekday_mask(weekdays)

    await _preflight_and_execute(
        [target],
        ShusController,
        lambda bed: bed.set_inflation(enabled=enabled, hour=hour, minute=minute, weekdays=weekdays),
        admissions=[admission],
    )


async def _run_gauge(call: ServiceCall) -> None:
    if call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="run the SHUS firmness gauge")
    target, _receiver = _target(call)
    admission = _capture_command_admission(*target, ("configuration",))
    await async_import_modules(call.hass, "beds.shus.controller")
    from .controller import ShusController

    def validate(bed: ShusController) -> None:
        if bed.layout is not app.Layout.ONE:
            raise invalid("shus_layout_required")

    side = _MATTRESS_SIDES.index(call.data["mattress_side"])
    await _preflight_and_execute(
        [target],
        ShusController,
        lambda bed: bed.run_gauge(side, call.data["level"]),
        validate=validate,
        admissions=[admission],
    )


async def _cancel_gauge(call: ServiceCall) -> None:
    _target_pair, receiver = _target(call)
    # Cancellation must reach the current routine without waiting for its lane.
    controller = receiver.controller
    if controller is None:
        return
    from .controller import ShusController

    if isinstance(controller, ShusController):
        controller.cancel_gauge()


def register_services(hass: HomeAssistant) -> None:
    """Register the explicit SHUS actions."""
    hass.services.async_register(
        DOMAIN,
        _INFLATION,
        _set_inflation,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("enabled"): cv.boolean,
                vol.Optional("hour"): vol.All(_whole_number, vol.Range(min=0, max=23)),
                vol.Optional("minute"): vol.All(_whole_number, vol.Range(min=0, max=59)),
                vol.Optional("weekdays"): [vol.In(WEEKDAYS)],
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        _GAUGE,
        _run_gauge,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("mattress_side"): vol.In(_MATTRESS_SIDES),
                vol.Required("level"): vol.All(_whole_number, vol.In(app.GAUGE_TARGETS)),
                vol.Required("confirmed"): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        _CANCEL_GAUGE,
        _cancel_gauge,
        schema=vol.Schema({vol.Required(CONF_DEVICE_ID): DEVICE_IDS, **SIDE_FIELD}),
    )
