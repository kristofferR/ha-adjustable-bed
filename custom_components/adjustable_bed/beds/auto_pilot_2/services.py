"""One local mattress. No enrollment, identifiers or persistent personal data."""

from __future__ import annotations

import math

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse

from ...codec import auto_pilot_2 as wire
from ...const import DOMAIN
from ...errors import failed, invalid
from ...import_executor import async_import_modules
from ...profiles import auto_pilot_2 as app
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)

GUIDED = ("prepare", "guided_levels", "guided_fine", "back", "lateral", "finish")
FINAL = ("save", "discard", "restore")
CONFIRMED = ("configure", "rotate", "calibrate_sensors", *GUIDED, *FINAL)
OPERATIONS = (
    "status",
    "pressures",
    "stop_pressures",
    "firmness",
    "stop_firmness",
    "fine",
    *CONFIRMED,
)


def _quantity(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise vol.Invalid("Invalid quantity")
    return float(value)


_BYTE = vol.All(_whole_number, vol.Range(min=0, max=255))
_WORD = vol.All(_whole_number, vol.Range(min=0, max=65535))
_MEASUREMENT = vol.All(_quantity, vol.Range(min=0, min_included=False, max=6553.5))
_LEVELS = vol.All([_BYTE], vol.Length(min=1, max=4))
_PRESSURES = vol.All([_quantity], vol.Length(min=4, max=4))
_PERSON = {
    vol.Required("weight"): _MEASUREMENT,
    vol.Required("height"): _MEASUREMENT,
    vol.Optional("age"): _BYTE,
    vol.Optional("sex"): vol.All(str, vol.Strip, vol.Lower, vol.In(("male", "female"))),
    vol.Optional("chambers"): vol.All([_WORD], vol.Length(min=1, max=12)),
}
_PROFILE = {
    vol.Required("owned"): bool,
    vol.Required("calibrated"): bool,
    vol.Optional("identified"): bool,
    vol.Optional("override"): bool,
    vol.Required("effective"): _PRESSURES,
    vol.Required("baseline"): _PRESSURES,
    vol.Optional("current"): _PRESSURES,
    vol.Optional("effective_levels"): _LEVELS,
    vol.Optional("baseline_levels"): _LEVELS,
    vol.Optional("initial"): vol.In(app.LEVELS),
}


async def handle(call: ServiceCall) -> ServiceResponse:
    data = call.data
    op = data["operation"]
    if op in CONFIRMED and data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="change mattress settings or calibration")
    if op in ("prepare", "finish", *FINAL) and data.get("empty") is not True:
        raise invalid("auto_pilot_2_empty")
    if op in GUIDED and data.get("eligible") is not True:
        raise invalid("auto_pilot_2_stage")
    if (
        op == "firmness"
        and "firmness" not in data
        or op in ("fine", "guided_fine")
        and not {"shoulder", "lumbar"} <= data.keys()
        or op in ("configure", "rotate")
        and not data.get("people")
        or op in FINAL
        and not data.get("profiles")
        or op in ("rotate", "calibrate_sensors", "status", "stop_pressures")
        and "mattress_side" in data
    ):
        raise invalid("auto_pilot_2_options")

    targets = _call_targets(call)
    if sum(len(_command_targets(parent, side)) for parent, side in targets) != 1:
        raise invalid("one_bed_only")
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.auto_pilot_2.controller")
    from .controller import AutoPilotController
    from .controls import SIDE
    from .events import Waiter

    result: ServiceResponse = {}
    pending: AutoPilotController | None = None
    stopped: Waiter | None = None

    def validate(bed: AutoPilotController) -> None:
        nonlocal pending
        side = bed.selection(data.get("mattress_side"))
        if (
            op
            in (*GUIDED, *FINAL, "firmness", "stop_firmness", "fine", "pressures", "stop_pressures")
            and not bed.profile.firmness
            or op in GUIDED
            and bed.layout.targets(side) != (side,)
            or op in ("configure", "rotate")
            and not bed.profile.setup
            or op == "calibrate_sensors"
            and not bed.profile.sensors
        ):
            raise invalid("auto_pilot_2_options")
        if op == "stop_firmness":
            pending = bed

    def stop() -> None:
        nonlocal stopped
        if pending:
            stopped = pending.request_stop(data.get("mattress_side"))

    async def execute(bed: AutoPilotController) -> None:
        if op == "stop_firmness":
            if stopped is None:
                result["result"] = "idle"
            elif not stopped.submitted:
                result["result"] = "cancelled"
            elif stopped.stop_sent:
                result["result"] = "sent"
            else:
                raise failed("auto_pilot_2_stop")
            return
        validate(bed)
        side = bed.selection(data.get("mattress_side"))
        if "mattress_side" in data:
            bed.choose(SIDE, wire.SIDES[side])
        if op == "status":
            result.update(bed.status())
        elif op == "pressures":
            await bed.pressures(side)
        elif op == "stop_pressures":
            await bed.stop_pressures()
        elif op == "calibrate_sensors":
            await bed.calibrate_sensors()
        elif op in ("configure", "rotate"):
            await bed.configure(side, data["people"], rotate=op == "rotate")
        elif op == "firmness":
            await bed.apply(side, data["firmness"], data.get("offsets"))
        elif op == "fine":
            await bed.fine(side, data["shoulder"], data["lumbar"])
        elif op in GUIDED:
            result.update(
                await bed.guided(
                    side, op, data.get("levels"), data.get("shoulder", 0), data.get("lumbar", 0)
                )
            )
        elif op in FINAL:
            result.update(await bed.finalize(side, op, data["profiles"]))
        if not result:
            result["result"] = "done"

    await _preflight_and_execute(
        targets,
        AutoPilotController,
        execute,
        validate=validate,
        resource="*",
        admissions=admissions,
        prepare=stop if op == "stop_firmness" else None,
    )
    return result


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "auto_pilot_2",
        handle,
        schema=vol.Schema(
            {
                vol.Required("device_id"): DEVICE_IDS,
                vol.Required("operation"): vol.In(OPERATIONS),
                vol.Optional("mattress_side"): vol.In(wire.SIDES),
                vol.Optional("people"): {vol.In(wire.SIDES): _PERSON},
                vol.Optional("profiles"): {vol.In(wire.SIDES): _PROFILE},
                vol.Optional("firmness"): vol.In(app.LEVELS),
                vol.Optional("offsets"): {
                    vol.In((*wire.SIDES, "default")): {vol.In(app.LEVELS): _quantity}
                },
                vol.Optional("levels"): _LEVELS,
                vol.Optional("shoulder"): vol.All(_whole_number, vol.Range(min=-5, max=5)),
                vol.Optional("lumbar"): vol.All(_whole_number, vol.Range(min=-5, max=5)),
                vol.Optional("eligible"): bool,
                vol.Optional("confirmed"): bool,
                vol.Optional("empty"): bool,
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.ONLY,
    )
