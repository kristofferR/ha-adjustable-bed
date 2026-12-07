"""ErgoSportive actions with explicit bed settings and calibration inputs."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...codec import ergosportive_settings as settings
from ...codec import sleep_assistant as codec
from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles.ergosportive import FLAT_DELAYS
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _preflight_and_execute,
    _whole_number,
)

if TYPE_CHECKING:
    from .ergosportive import ErgoSportiveController

type Command = Callable[[ErgoSportiveController], Awaitable[None]]
# The app writes Low as 01 and High as 03. Replies use 03 for Low and 01 for High.
_LEVELS = ("off", "low", "medium", "high")
_CALIBRATION = ("calibrate_motion", "calibrate_magnitude", "calibrate_leave_bed")


def _command(data: Mapping[str, Any]) -> Command:
    operation = data["operation"]
    if operation in _CALIBRATION and not data.get("confirmed"):
        raise invalid("confirmation_required", action="change the bed's calibration")

    def require(*fields: str) -> None:
        if any(field not in data for field in fields):
            raise invalid("ergosportive_settings")

    match operation:
        case "timed_flat":
            require("minutes")
            return lambda bed: bed.set_timed_flat(data["minutes"])
        case "storage":
            require("enabled")
            if not data["enabled"] and not data.get("confirmed"):
                raise invalid("confirmation_required", action="turn off sleep data storage")
            return lambda bed: bed.set_storage(data["enabled"], data.get("storage_side", "both"))
        case "massage_timer":
            require("massage_zone", "massage_minutes")
            zone, minutes = data["massage_zone"], data["massage_minutes"]

            return lambda bed: bed.set_zone_massage_timer(zone, minutes)
        case "refresh_anti_snore":
            return lambda bed: bed.refresh_anti_snore(data.get("bed_layout", "single"))
        case "anti_snore_schedule":
            return lambda bed: bed.write_bed_settings((codec.anti_hours(),))
        case "calibrate_motion":
            require("lift_time", "lift_speed", "down_time", "down_speed")
            frame = codec.bed_calibration(
                data["lift_time"], data["lift_speed"], data["down_time"], data["down_speed"],
            )
        case "calibrate_magnitude":
            require("magnitude")
            frame = codec.gain("both", data["magnitude"])
        case "calibrate_leave_bed":
            require("queen_parameters", "king_parameters")
            frame = codec.out_of_bed(data["queen_parameters"], data["king_parameters"], opcode=0x74)
        case "anti_snore":
            require("level")
            level = _LEVELS.index(data["level"])
            angle = data.get("head_angle")
            fields = ("intensity", "samples", "period", "movement")
            if level:
                require(*fields)
            elif angle is not None:
                raise invalid("ergosportive_settings")
            frame = settings.sensitivity(level, *(data.get(field, 0) for field in fields))
            if angle is not None:
                layout = data.get("bed_layout", "single")
                movement = codec.bed_calibration(
                    settings.LIFT_TIMES[layout][angle - 5],
                    data.get("lift_speed", 50), data.get("down_time", 1800), data.get("down_speed", 50),
                )
                return lambda bed: bed.write_bed_settings(
                    (frame, movement), delay=2.5, angle_layout=layout, expects_clock=True,
                )
            return lambda bed: bed.write_bed_settings((frame,), expects_clock=True)
        case _:
            raise invalid("ergosportive_settings")
    return lambda bed: bed.write_bed_settings((frame,))


async def _apply(call: ServiceCall) -> None:
    command = _command(call.data)
    targets = _call_targets(call)
    # A massage timer may restart massage with a remote key, like a massage tap.
    resource = "*" if call.data["operation"] == "massage_timer" else "configuration"
    admissions = [
        _capture_command_admission(parent, side, (resource,)) for parent, side in targets
    ]
    await async_import_modules(call.hass, "beds.keeson.ergosportive")
    from .ergosportive import ErgoSportiveController

    data = call.data
    validate = (
        (lambda bed: bed.validate_massage_timer(data["massage_zone"], data["massage_minutes"]))
        if data["operation"] == "massage_timer"
        else None
    )
    await _preflight_and_execute(
        targets, ErgoSportiveController, command, admissions=admissions, validate=validate,
        resource=resource, cancel_running=resource == "*",
    )


def register_services(hass: HomeAssistant) -> None:
    byte = vol.All(_whole_number, vol.Range(min=0, max=255))
    word = vol.All(_whole_number, vol.Range(min=0, max=65535))
    hass.services.async_register(
        DOMAIN, "ergosportive_settings", _apply,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            **SIDE_FIELD,
            vol.Required("operation"): vol.In((
                "anti_snore", "anti_snore_schedule", "refresh_anti_snore", "calibrate_motion",
                "calibrate_magnitude", "calibrate_leave_bed", "storage", "timed_flat",
                "massage_timer",
            )),
            vol.Optional("massage_zone"): vol.In(("head", "feet", "all")),
            vol.Optional("massage_minutes"): vol.All(_whole_number, vol.Range(min=1, max=30)),
            vol.Optional("confirmed"): cv.boolean,
            vol.Optional("enabled"): cv.boolean,
            vol.Optional("minutes"): vol.All(_whole_number, vol.In(FLAT_DELAYS)),
            vol.Optional("storage_side"): vol.In(("left", "right", "both")),
            vol.Optional("bed_layout"): vol.In(settings.LIFT_TIMES),
            vol.Optional("level"): vol.In(_LEVELS),
            vol.Optional("head_angle"): vol.All(_whole_number, vol.Range(min=5, max=30)),
            **{vol.Optional(field): byte for field in (
                "intensity", "samples", "period", "movement", "lift_speed", "down_speed",
            )},
            vol.Optional("lift_time"): word,
            vol.Optional("down_time"): word,
            vol.Optional("magnitude"): vol.Match(r"^[0-9a-fA-F]{2}$"),
            vol.Optional("queen_parameters"): vol.Match(r"^[0-9a-fA-F]{16}$"),
            vol.Optional("king_parameters"): vol.Match(r"^[0-9a-fA-F]{16}$"),
        }),
    )
