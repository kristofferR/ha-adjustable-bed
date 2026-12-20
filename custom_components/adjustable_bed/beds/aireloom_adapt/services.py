"""A single mattress per call. Return private readings only to the caller."""

from __future__ import annotations

import asyncio

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse

from ...const import DOMAIN
from ...errors import failed, invalid
from ...import_executor import async_import_modules
from ...profiles import aireloom_adapt as app
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)

CONFIRMED = (
    "apply_profile",
    "stop_session",
    "correct",
    "erase",
    "quality_high",
    "quality_wait",
    "quality_compare",
    "quality_low",
)
OPERATIONS = ("status", "configuration", "measure", "download", *CONFIRMED)


async def handle(call: ServiceCall) -> ServiceResponse:
    data = call.data
    operation = data["operation"]
    if operation in CONFIRMED and data.get("confirmed") is not True:
        raise invalid(
            "confirmation_required", action="change the mattress or run the pressure test"
        )
    if operation == "erase" and (not data.get("archive") or data.get("saved") is not True):
        raise invalid("aireloom_adapt_archive")
    if operation.startswith("quality_") and data.get("empty") is not True:
        raise invalid("aireloom_adapt_empty")
    targets = _call_targets(call)
    if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.aireloom_adapt.controller")
    from .controller import AireloomAdaptController

    side = data.get("mattress_side")
    source = data.get("source", "manual")
    digits = data.get("levels", "")
    result: ServiceResponse = {}

    def validate(bed: AireloomAdaptController) -> None:
        if operation == "apply_profile":
            selected = bed.selection(side, source)
            try:
                app.levels(source, digits, selected)
            except ValueError:
                raise invalid("aireloom_adapt_options") from None
            if ("weight" in data) != ("height" in data) or (
                data.get("imperial")
                and source == "manual"
                and "weight" in data
                and "inches" not in data
            ):
                raise invalid("aireloom_adapt_options")
        elif operation in ("stop_session", "measure"):
            bed.selection(side)
        elif side is not None:
            raise invalid("aireloom_adapt_options")

    async def execute(bed: AireloomAdaptController) -> None:
        validate(bed)
        if operation == "apply_profile":
            result.update(
                await bed.apply_profile(
                    side,
                    source,
                    digits,
                    data.get("weight"),
                    data.get("height"),
                    data.get("imperial", False),
                    data.get("inches"),
                )
            )
        elif operation == "stop_session":
            result.update(await bed.stop_session(side))
        elif operation == "measure":
            result.update(await bed.measure(side))
        elif operation == "status":
            result.update(await bed.status())
        elif operation == "configuration":
            result.update(await bed.configuration())
        elif operation in ("download", "correct", "erase"):
            result.update(
                await bed.download(
                    correct=operation == "correct",
                    erase_saved=data["archive"] if operation == "erase" else None,
                )
            )
        else:
            result.update(await bed.quality(operation))
            await bed.release_test_link()

    if operation in ("quality_high", "quality_compare", "quality_low"):
        await asyncio.sleep(
            app.TEST_HIGH_SETUP_SECONDS if operation == "quality_high" else app.TEST_RESUME_SECONDS
        )
    await _preflight_and_execute(
        targets,
        AireloomAdaptController,
        execute,
        validate=validate,
        resource="*",
        admissions=admissions,
    )
    if not result:
        raise failed("aireloom_adapt_reply")
    return result


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "aireloom_adapt",
        handle,
        schema=vol.Schema(
            {
                vol.Required("device_id"): DEVICE_IDS,
                vol.Required("operation"): vol.In(OPERATIONS),
                vol.Optional("mattress_side"): vol.In(("left", "right", "both")),
                vol.Optional("source"): vol.In(app.SOURCES),
                vol.Optional("levels"): str,
                vol.Optional("weight"): vol.Coerce(float),
                vol.Optional("height"): vol.Coerce(float),
                vol.Optional("imperial"): bool,
                vol.Optional("inches"): vol.All(_whole_number, vol.Range(min=0, max=11)),
                vol.Optional("confirmed"): bool,
                vol.Optional("empty"): bool,
                vol.Optional("saved"): bool,
                vol.Optional("archive"): str,
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
