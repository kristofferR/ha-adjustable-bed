"""Actions for the MLILY 1.0.3 LED and aromatherapy accessories."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...import_executor import async_import_modules
from ...services import DEVICE_IDS, SIDE_FIELD, _call_targets, _preflight_and_execute

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from homeassistant.core import HomeAssistant, ServiceCall

    from .controller import MlilyClassicController


_LED_SCHEMA = vol.Schema({
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("rgb_color"): vol.All(vol.ExactSequence((cv.byte, cv.byte, cv.byte)), vol.Coerce(tuple)),
    **SIDE_FIELD,
})
_AROMA_SCHEMA = vol.Schema({
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("mode_2_minutes"): vol.All(cv.positive_int, vol.Range(min=1, max=60)),
    vol.Required("mode_3_minutes"): vol.All(cv.positive_int, vol.Range(min=1, max=60)),
    vol.Required("pause_hours"): vol.All(cv.positive_int, vol.Range(min=1, max=12)),
    **SIDE_FIELD,
})


async def _apply(call: ServiceCall, command: Callable[[MlilyClassicController], Awaitable[None]]) -> None:
    await async_import_modules(call.hass, "beds.mlily_classic.controller")
    from .controller import MlilyClassicController

    await _preflight_and_execute(_call_targets(call), MlilyClassicController, command, admit=True)


async def _set_led_color(call: ServiceCall) -> None:
    await _apply(call, lambda ctrl: ctrl.set_led_color(call.data["rgb_color"]))


async def _set_aroma_timers(call: ServiceCall) -> None:
    times = (call.data["mode_2_minutes"], call.data["mode_3_minutes"], call.data["pause_hours"])
    await _apply(call, lambda ctrl: ctrl.set_aroma_timers(times))


def async_register_mlily_classic_settings(hass: HomeAssistant) -> None:
    hass.services.async_register(DOMAIN, "mlily_classic_set_led_color", _set_led_color, schema=_LED_SCHEMA)
    hass.services.async_register(DOMAIN, "mlily_classic_set_aroma_timers", _set_aroma_timers, schema=_AROMA_SCHEMA)
