"""The app's existing-alarm Confirm operation, without an inferred delete meaning."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...errors import invalid
from ...import_executor import async_import_modules

_SUNDAY_FIRST_WEEKDAYS = (
    "sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
)


def _weekday_sunday_zero(value: object) -> int:
    from ...services import _whole_number

    if isinstance(value, str) and value.lower() in _SUNDAY_FIRST_WEEKDAYS:
        return _SUNDAY_FIRST_WEEKDAYS.index(value.lower())
    number = _whole_number(value)
    if not 0 <= number <= 6:
        raise vol.Invalid("weekday must be 0..6 or a weekday name")
    return number


async def handle_confirm(call: ServiceCall) -> None:
    if call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="confirm the King Koil alarm")
    from ...services import (
        _call_targets,
        _capture_command_admission,
        _command_targets,
        _execute_preflighted,
        _family_command,
        _release_preflighted,
        _validation_controller,
    )

    targets = _call_targets(call)
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.suta_king_koil.controller")
    from .controller import KingKoilController

    days, hour, minute = call.data["weekdays"], call.data["hour"], call.data["minute"]
    preflighted = []
    try:
        for parent, side in targets:
            for child in _command_targets(parent, side):
                if not isinstance(child.capability_controller, KingKoilController):
                    raise invalid("action_for_other_beds", beds="King Koil (SUTA) beds")
        for parent, side in targets:
            for child in _command_targets(parent, side):
                controller = await _validation_controller(parent, child, preflighted)
                if not isinstance(controller, KingKoilController):
                    raise invalid("bed_changed")
                if not controller.protocol_diagnostics["date_raw"]:
                    raise invalid("suta_king_koil_calibrate")
        await _execute_preflighted(
            targets,
            preflighted,
            _family_command(
                KingKoilController,
                lambda controller: controller.alarm_operation("DA", days, hour, minute),
            ),
            admissions=admissions,
        )
    finally:
        await _release_preflighted(preflighted)


def register_services(hass: HomeAssistant) -> None:
    from ...const import DOMAIN
    from ...services import DEVICE_IDS, SIDE_FIELD, _whole_number

    hass.services.async_register(
        DOMAIN,
        "suta_king_koil_confirm_alarm",
        handle_confirm,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("weekdays"): vol.All(
                    [_weekday_sunday_zero], vol.Length(min=1, max=7)
                ),
                vol.Required("hour"): vol.All(_whole_number, vol.Range(min=0, max=23)),
                vol.Required("minute"): vol.All(_whole_number, vol.Range(min=0, max=59)),
                vol.Required("confirmed"): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
