"""Explicit, administrator-only HEKA actions. Health data stays in the response."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from ...const import DOMAIN, PAIR_CONNECTION_MODE_SEQUENTIAL
from ...errors import invalid
from ...import_executor import async_import_modules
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
from . import setup

_BOUND: Final = ("bind", "check_clock", "read_report", "clear_report", "monitor")
_GROUP: Final = ("scene", "activate", "prepare", "calibrate", "exchange", "resume")
ACTIONS: Final = (
    *_BOUND,
    *_GROUP,
    "lock",
    "unlock",
    "profile",
    "lumbar",
    "temperature",
    "study",
    "status",
)
_BYTE = vol.All(_whole_number, vol.Range(min=0, max=255))
_PROFILE = vol.All([vol.All(_whole_number, vol.Range(min=1, max=255))], vol.Length(min=3, max=3))
_OPTIONS = vol.Schema(
    {
        vol.Optional("scene"): vol.In(("display", "home")),
        vol.Optional("left"): _PROFILE,
        vol.Optional("right"): _PROFILE,
        vol.Optional("same_profile"): bool,
        vol.Optional("child"): {
            vol.Required("gender"): vol.In(("male", "female")),
            vol.Required("birth_year"): _whole_number,
            vol.Required("height"): _BYTE,
            vol.Required("weight"): _BYTE,
        },
        vol.Optional("lumbar"): vol.All(
            [vol.All(_whole_number, vol.Range(min=0))],
            vol.Length(min=5, max=5),
        ),
        vol.Optional("production_date"): cv.date,
        vol.Optional("study_side"): vol.All(_whole_number, vol.In((0, 1))),
        vol.Optional("confirm_adjustment"): bool,
        vol.Optional("companion_ready"): bool,
        vol.Optional("allow_invalid_clock"): bool,
        vol.Optional("calibrate_before_clear"): bool,
        vol.Optional("samples"): vol.All(_whole_number, vol.Range(min=1, max=60)),
    }
)


_SCENE = {"scene", "left", "right", "same_profile", "child"}
_ALLOWED = {
    "bind": {"companion_ready"},
    "read_report": {"companion_ready", "allow_invalid_clock"},
    "clear_report": {"calibrate_before_clear"},
    "monitor": {"companion_ready", "samples"},
    "scene": _SCENE,
    "activate": _SCENE,
    "prepare": _SCENE,
    "exchange": {"left", "right"},
    "profile": {"left", "right", "same_profile"},
    "study": {"study_side", "confirm_adjustment"},
    "lumbar": {"lumbar"},
    "temperature": {"production_date"},
}


@dataclass(frozen=True, slots=True, repr=False)
class _PrivateSettings:
    values: Mapping[str, Any]


class PrivateSettingsSchema(vol.Schema):
    """Keep settings off the call_service event, including on admin rejection."""

    def __call__(self, data: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        # HA fires the original input after validation, then passes the separate
        # schema result to the admin handler. Remove settings before either logs.
        raw = dict(data)
        data.pop("settings", None)
        validated = super().__call__(raw, **kwargs)
        validated["settings"] = _PrivateSettings(validated.get("settings", {}))
        return validated


async def handle(call: ServiceCall) -> ServiceResponse:
    action = call.data["operation"]
    options = dict(call.data["settings"].values)
    if options.keys() - _ALLOWED.get(action, set()):
        raise invalid("heka_settings")
    if call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="run this mattress operation")
    if action in ("bind", "monitor", "read_report") and options.get("companion_ready") is not True:
        raise invalid("heka_binding")
    targets = _call_targets(call)
    if len(targets) != 1:
        raise invalid("one_bed_only")
    parent, side = targets[0]
    selected = _command_targets(parent, side)
    both = _command_targets(parent, "both")
    if len(selected) != 1 and action not in (*_GROUP, "profile"):
        raise invalid("single_command_target_required")
    if action in _GROUP and len(selected) != len(both):
        raise invalid("heka_settings")
    paired = len(both) == 2 and action in (*_GROUP, "profile", "study")
    if (
        paired
        and isinstance(parent, PairedBedCoordinator)
        and parent.connection_mode == PAIR_CONNECTION_MODE_SEQUENTIAL
    ):
        raise invalid("heka_settings")

    admission = _capture_command_admission(parent, side, ("configuration",))
    await async_import_modules(call.hass, "beds.heka.controller")
    from .controller import Mattress

    receivers = [child.controller for child in (both if paired else selected)]
    if any(not isinstance(c, Mattress) for c in receivers):
        raise invalid("heka_receiver")
    beds = [c for c in receivers if isinstance(c, Mattress)]
    links = {bed: bed.live() for bed in beds}
    if paired and (
        {bed.profile.secondary for bed in beds} != {True, False}
        or any(not bed.profile.ordinary for bed in beds)
        or len({bed.address for bed in beds}) != 2
    ):
        raise invalid("heka_settings")
    primary = next((bed for bed in beds if not bed.profile.secondary), beds[0])
    if paired:
        options["_primary_left"] = primary.profile.model == "al"
        options["_primary_ac"] = primary.profile.model == "ac"
    v7 = bool(primary.firmware and primary.firmware.v7)
    ready = asyncio.Barrier(2) if paired and len(selected) == 2 else None
    result: dict[str, Any] = {}

    def validate(bed: Mattress) -> None:
        if bed not in links:
            raise invalid("heka_receiver")
        bed.check(links[bed])
        if action in _BOUND:
            if action != "bind" and not bed.supports_clock_sync:
                raise invalid("heka_binding")
        else:
            setup.validate(bed, action, options, paired=paired, v7=v7)

    async def run(bed: Mattress) -> None:
        key = "secondary" if bed.profile.secondary else "primary"
        try:
            validate(bed)
            if ready:
                async with asyncio.timeout(10):
                    await ready.wait()
            result[key] = await bed.operation(
                action, options, paired=paired, v7=v7, ready=ready, links=tuple(links.values())
            )
        except (TimeoutError, asyncio.BrokenBarrierError) as err:
            raise invalid("heka_reply") from err
        finally:
            if ready and key not in result:
                await ready.abort()

    await _preflight_and_execute(targets, Mattress, run, validate=validate, admissions=[admission])
    if len(result) != len(selected):
        raise invalid("heka_cancelled")
    return result


def register_services(hass: HomeAssistant) -> None:
    async_register_admin_service(
        hass,
        DOMAIN,
        "heka_mattress",
        handle,
        schema=PrivateSettingsSchema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("operation"): vol.In(ACTIONS),
                vol.Required("confirmed"): bool,
                vol.Optional("settings"): _OPTIONS,
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
