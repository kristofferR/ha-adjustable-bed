"""Zone firmness, side copy and the user code of one iBedFLEX, BlueTec, Rezet or NGmatt mattress."""

from __future__ import annotations

from typing import Final

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.service import async_register_admin_service

from ...const import DOMAIN
from ...errors import invalid
from ...import_executor import async_import_modules
from ...profiles import ibedflex as app
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
    _whole_number,
)
from ..heka.services import PrivateSettingsSchema

_BYTE: Final = vol.All(_whole_number, vol.Range(min=1, max=255))


def _code(value: object) -> str:
    if not isinstance(value, str) or not app.valid_code(value):
        raise vol.Invalid("four digits")
    return value


_OPTIONS: Final = {
    "set_zones": vol.Schema(
        {
            vol.Optional("mattress_side"): vol.In(("left", "right", "both")),
            vol.Required("levels"): vol.All([vol.In(app.LEVELS)], vol.Length(min=2, max=6)),
            vol.Inclusive("weight", "body"): _BYTE,
            vol.Inclusive("height", "body"): _BYTE,
        }
    ),
    "copy_side": vol.Schema({vol.Required("mattress_side"): vol.In(("left", "right"))}),
    "set_user_code": vol.Schema({vol.Required("user_code"): _code}),
    "reset_user_code": vol.Schema({}),
}


async def handle(call: ServiceCall) -> None:
    operation = call.data["operation"]
    if operation.endswith("_user_code") and call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action="change the user code")
    try:
        options = _OPTIONS[operation](
            dict(call.data["settings"].values)
        )
    except vol.Invalid as err:
        # The message must not repeat a private value.
        raise invalid("ibedflex_settings") from err
    targets = _call_targets(call)
    if len(targets) != 1 or len(children := _command_targets(*targets[0])) != 1:
        raise invalid("single_command_target_required")
    admission = _capture_command_admission(*targets[0], ("configuration",))
    await async_import_modules(call.hass, "beds.ibedflex.controller", "beds.ibedflex.code")
    from .code import save_code
    from .controller import IBedFlex

    def side(bed: IBedFlex) -> str:
        sides = bed.profile.layout.sides
        chosen = options.get("mattress_side")
        if chosen is None and len(sides) == 1:
            return sides[0]
        if chosen not in sides:
            raise invalid("aireloom_adapt_options")
        return chosen

    def validate(bed: IBedFlex) -> None:
        if operation == "set_zones":
            if not bed.profile.model.firmness:
                raise invalid("ibedflex_no_firmness")
            side(bed)
            if len(options["levels"]) != bed.profile.model.zones:
                raise invalid("ibedflex_zones", count=bed.profile.model.zones)
        elif operation == "copy_side" and not bed.copies_sides:
            raise invalid("ibedflex_copy")

    done = False

    async def run(bed: IBedFlex) -> None:
        nonlocal done
        validate(bed)
        if operation == "set_zones":
            levels = tuple(app.LEVELS.index(level) for level in options["levels"])
            body = (options["weight"], options["height"]) if "weight" in options else None
            await bed.set_firmness(side(bed), levels + levels[-1:] * (app.ZONES - len(levels)), body)
        elif operation == "copy_side":
            await bed.copy_side(options["mattress_side"])
        elif operation == "set_user_code":
            await bed.set_code(options["user_code"])
        else:
            await bed.reset_code()
        done = True

    await _preflight_and_execute(
        targets, IBedFlex, run, validate=validate, require_live=True, admissions=[admission]
    )
    if done and operation.endswith("_user_code"):
        entry = call.hass.config_entries.async_get_entry(children[0].entry.entry_id)
        if entry is not None:
            save_code(call.hass, entry, options.get("user_code", ""))


def register_services(hass: HomeAssistant) -> None:
    async_register_admin_service(
        hass,
        DOMAIN,
        "ibedflex_mattress",
        handle,
        schema=PrivateSettingsSchema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("operation"): vol.In(tuple(_OPTIONS)),
                vol.Optional("confirmed"): bool,
                vol.Optional("settings"): dict,
                **SIDE_FIELD,
            }
        ),
    )
