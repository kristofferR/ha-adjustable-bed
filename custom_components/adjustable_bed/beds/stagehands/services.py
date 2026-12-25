"""Stagehands family actions."""

from __future__ import annotations

from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID, CONF_NAME
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...codec.stagehands import MAX_USER_NAME_BYTES
from ...const import BED_TYPE_STAGEHANDS, DOMAIN
from ...errors import invalid
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _command_targets,
    _execute_sided,
)

if TYPE_CHECKING:
    from ..base import BedController

SERVICE_STAGEHANDS_REGISTER_USER = "stagehands_register_user"


async def handle_stagehands_register_user(call: ServiceCall) -> None:
    """Write a registration user name (up to 32 UTF-8 bytes) to one Stagehands unit."""
    from .controller import StagehandsController

    raw_name = call.data[CONF_NAME]
    if not isinstance(raw_name, str):
        raise invalid("stagehands_invalid_user_name")
    cleaned = raw_name.strip()
    if not cleaned or len(cleaned.encode("utf-8")) > MAX_USER_NAME_BYTES:
        raise invalid("stagehands_invalid_user_name")

    targets = _call_targets(call)
    if len(targets) != 1:
        raise invalid("one_bed_only")
    coordinator, side = targets[0]
    physical_targets = _command_targets(coordinator, side)
    unique_receivers = list({target.operation_identity: target for target in physical_targets}.values())
    if len(unique_receivers) != 1:
        raise invalid("one_bed_only")
    if unique_receivers[0].bed_type != BED_TYPE_STAGEHANDS:
        raise invalid("action_for_other_beds", beds="Stagehands units")

    async def register(ctrl: BedController) -> None:
        if not isinstance(ctrl, StagehandsController):
            raise invalid("action_for_other_beds", beds="Stagehands units")
        await ctrl.register_user(cleaned)

    await _execute_sided(coordinator, side, register, cancel_running=False)


def register_services(hass: HomeAssistant) -> None:
    """Register Stagehands family actions."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_STAGEHANDS_REGISTER_USER,
        handle_stagehands_register_user,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(CONF_NAME): cv.string,
                **SIDE_FIELD,
            }
        ),
    )
