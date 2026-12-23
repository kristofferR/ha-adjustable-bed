"""Explicit complete edits for a single Bryte mattress, with separate mattress-side addressing.

The actions serve both mattress generations. Each controller refuses what its
mattress has no request for.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...codec.bryte import Side
from ...const import BED_TYPE_BRYTE, DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules

if TYPE_CHECKING:
    from ..base import BedController


CONTROLS = (
    "refresh",
    "stop_motion",
    "stop_wake",
    "stop_surface",
    "package",
    "restart",
    "reset_side",
    "reset",
    "bed_info",
    "occupied",
    "empty",
    "rebalance",
    "disable_rebalancing",
    "max_heat",
    "heat",
    "cool",
    "max_cool",
    "automatic",
    "temperature_off",
    "warmer",
    "cooler",
    "adjustment_off",
    "resume_temperature",
    "wave",
    "check_sensors",
    "check_air",
    "check_temperature",
    "stop_checks",
)
CHECKS = ("check_sensors", "check_air", "check_temperature")
CONFIRM = (
    "restart",
    "reset_side",
    "reset",
    "occupied",
    "empty",
    "rebalance",
    "disable_rebalancing",
    *CHECKS,
)


def preview_resource(side: Side) -> str:
    suffix = "*" if side == Side.BOTH else side.name.lower()
    return f"bryte_preview:{suffix}"


def _text(value: str, *, limit: int = 255) -> str:
    if not value.strip() or len(value.encode()) > limit:
        raise vol.Invalid(f"Use 1–{limit} bytes of text")
    return value


def _level(value: object) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 25.5:
        raise vol.Invalid("Invalid accentuation")
    return float(value)


def register_services(hass: HomeAssistant) -> None:
    from ...paired_coordinator import PairedBedCoordinator
    from ...services import (
        DEVICE_IDS,
        SIDE_FIELD,
        _call_targets,
        _capture_command_admission,
        _command_targets,
        _preflight_and_execute,
        _whole_number,
    )

    def number(low: int, high: int):
        return vol.All(_whole_number, vol.Range(min=low, max=high))

    day = {
        vol.Required("day"): number(1, 7),
        vol.Optional("wake", default=65535): vol.Any(65535, number(0, 1439)),
        vol.Optional("bed", default=65535): vol.Any(65535, number(0, 1439)),
    }
    text = vol.All(str, _text)
    schemas = {
        "bryte_firmness": {
            vol.Required("mode"): vol.In(("preview", "restore", "save", "equalize", "accentuate")),
            vol.Optional("zones"): vol.All([number(0, 100)], vol.Length(min=8, max=8)),
            vol.Optional("target"): number(0, 100),
            vol.Optional("level"): _level,
            vol.Optional("code"): vol.All(str, partial(_text, limit=245)),
        },
        "bryte_timeline": {
            vol.Required("operation"): vol.In(("start", "stop")),
            vol.Optional("content_id"): vol.All(str, vol.Match(r"^[!-~]{1,65535}$")),
            vol.Optional("device"): vol.All(str, vol.Match(r"^[!-~]{1,255}$")),
            vol.Optional("timeline", default=""): str,
            vol.Optional("duration", default=0): number(0, 65535),
        },
        "bryte_preferences": {
            vol.Optional("bed_name"): text,
            vol.Optional("time_zone"): text,
            vol.Optional("profile"): text,
            vol.Optional("privacy"): cv.boolean,
            vol.Optional("country"): text,
            vol.Optional("adaptive"): cv.boolean,
            vol.Optional("mode"): vol.In(("zones", "equalize", "accentuate")),
            vol.Optional("wake_assist"): cv.boolean,
            vol.Optional("wake_surface"): vol.In(("none", "wave")),
            vol.Optional("offset"): vol.All(_whole_number, vol.In((0, 5, 10))),
            vol.Optional("days"): [day],
        },
        "bryte_control": {
            vol.Required("action"): vol.In(CONTROLS),
            vol.Optional("minutes"): number(5, 30),
        },
    }

    async def handle(call: ServiceCall) -> None:
        data = dict(call.data)
        side = Side[data.pop("surface").upper()]
        for key in ("device_id", "side"):
            data.pop(key, None)
        confirmed = data.pop("confirmed", False)
        action = data.get("action")
        if (
            action in CONFIRM
            or call.service == "bryte_preferences"
            or (call.service == "bryte_firmness" and data["mode"] != "preview")
        ) and confirmed is not True:
            raise invalid(
                "confirmation_required", action="change saved mattress settings or run maintenance"
            )
        if call.service == "bryte_firmness":
            mode = data["mode"]
            if (
                ("zones" not in data and mode in ("preview", "save"))
                or (("target" in data) != (mode in ("equalize", "accentuate")))
                or (("level" in data) != (mode == "accentuate"))
                or ("zones" in data and mode in ("equalize", "accentuate"))
                or ("code" in data and mode not in ("preview", "restore"))
            ):
                raise invalid("bryte_firmness")
        if call.service == "bryte_preferences" and (
            not data or ("profile" in data and "privacy" not in data)
        ):
            raise invalid("bryte_preferences")
        if (
            call.service == "bryte_timeline"
            and data["operation"] == "start"
            and not data.get("content_id")
        ):
            raise invalid("bryte_content")
        if ("minutes" in data) != (action == "wave"):
            raise invalid("bryte_wave_minutes")
        if side != Side.BOTH and (
            action in ("reset", "restart", *CHECKS) or "bed_name" in data or "time_zone" in data
        ):
            raise invalid("bryte_whole")
        targets = _call_targets(call)
        children = [child for c, s in targets for child in _command_targets(c, s)]
        if len(children) != 1:
            raise invalid("one_bed_only")
        # STOP owns a scheduler barrier. A later preview must wait for its frame.
        if action == "stop_surface":
            child = children[0]
            if child.bed_type != BED_TYPE_BRYTE:
                raise invalid(
                    "feature_not_supported", device_name=child.name, feature="this action"
                )

            async def stop(controller: BedController) -> None:
                # Import only once the scheduler has the live controller.
                from .controller import BryteController

                if not isinstance(controller, BryteController):
                    raise invalid(
                        "feature_not_supported", device_name=child.name, feature="this action"
                    )
                await controller.control(side, "stop_surface")

            parent, selected = targets[0]
            if isinstance(parent, PairedBedCoordinator):
                await parent.async_stop_motor(stop, preview_resource(side), side=selected)
            else:
                await parent.async_stop_motor(stop, preview_resource(side), stream_member=False)
            return
        preview = call.service == "bryte_firmness" and data["mode"] == "preview"
        resource = preview_resource(side) if preview else "configuration"
        admissions = [_capture_command_admission(c, s, (resource,)) for c, s in targets]
        await async_import_modules(hass, "beds.bryte.base")
        from .base import BryteMattress

        async def execute(ctrl: BryteMattress) -> None:
            if call.service == "bryte_firmness":
                await ctrl.firmness(
                    side,
                    data["mode"],
                    data.get("zones", ()),
                    target=data.get("target", 50),
                    level=data.get("level"),
                    code=data.get("code", "default"),
                )
            elif call.service == "bryte_preferences":
                await ctrl.preferences(side, data)
            elif call.service == "bryte_control":
                await ctrl.control(side, data["action"], minutes=data.get("minutes", 0))
            elif data["operation"] == "stop":
                await ctrl.stop_motion(side, device=data.get("device", ""))
            else:
                await ctrl.play(
                    side,
                    data["content_id"],
                    data["duration"],
                    data["timeline"],
                    data.get("device", ""),
                )

        await _preflight_and_execute(
            targets,
            BryteMattress,
            execute,
            cancel_running=preview,
            resource=resource,
            admissions=admissions,
        )

    for name, fields in schemas.items():
        hass.services.async_register(
            DOMAIN,
            name,
            handle,
            schema=vol.Schema(
                {
                    vol.Required("device_id"): DEVICE_IDS,
                    **SIDE_FIELD,
                    vol.Required("surface"): vol.In(("left", "right", "both")),
                    **(
                        {vol.Optional("confirmed", default=False): bool}
                        if name != "bryte_timeline"
                        else {}
                    ),
                    **fields,
                }
            ),
        )
