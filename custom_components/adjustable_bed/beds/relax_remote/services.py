"""The password action of the RMT-Relax storage bed."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...services import DEVICE_IDS, SIDE_FIELD, _call_targets, _preflight_and_execute


async def handle_password(call: ServiceCall) -> None:
    targets = _call_targets(call)
    password, change = call.data["password"], call.data["change"]
    if change and call.data.get("password_confirmation") != password:
        raise invalid("relax_remote_password_confirmation")
    await async_import_modules(call.hass, "beds.relax_remote.controller")
    from .controller import RelaxRemoteController

    await _preflight_and_execute(
        targets,
        RelaxRemoteController,
        lambda controller: controller.send_password(password, change=change),
        supported=lambda controller: controller.profile.password,
        admit=True,
    )


def register_services(hass: HomeAssistant) -> None:
    password = vol.All(cv.string, vol.Match(r"^(?:[0-9]{6})?\Z"))
    hass.services.async_register(
        DOMAIN,
        "rmt_relax_password",
        handle_password,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("password"): password,
                vol.Optional("change", default=False): cv.boolean,
                vol.Optional("password_confirmation"): password,
                **SIDE_FIELD,
            }
        ),
    )
