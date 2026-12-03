"""Save reported Askona angles locally and recall them through the live bed."""

from __future__ import annotations

from collections.abc import Mapping

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv

from ...app_state_store import app_state_slot, app_state_store
from ...const import BED_TYPE_ASKONA, DOMAIN
from ...errors import failed, invalid
from ...import_executor import async_import_modules
from ...profile_id import entry_profile_id, profile_route
from ...profiles.askona import PROFILES, AskonaProfile
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _preflight_and_execute,
)


def _saved_positions(
    state: Mapping[str, object], profile: AskonaProfile
) -> dict[str, tuple[int, int]]:
    records = state.get("positions")
    if not isinstance(records, dict):
        return {}
    positions: dict[str, tuple[int, int]] = {}
    for name, angles in records.items():
        if not isinstance(name, str) or not isinstance(angles, (tuple, list)) or len(angles) != 2:
            continue
        head, foot = angles
        if (
            type(head) is int
            and 0 <= head <= profile.max_head
            and type(foot) is int
            and 0 <= foot <= profile.max_foot
        ):
            positions[name] = (head, foot)
    return positions


async def handle_position(call: ServiceCall) -> ServiceResponse | None:
    targets = _call_targets(call)
    physical = [child for parent, side in targets for child in _command_targets(parent, side)]
    if len(physical) != 1:
        raise invalid("one_bed_only")
    child = physical[0]
    route = profile_route(entry_profile_id(child.entry.data))
    model = route.variant
    profile = PROFILES.get(model or "")
    if route.bed_type != BED_TYPE_ASKONA or profile is None or not profile.supports_custom_targets:
        raise invalid("askona_saved_position_unsupported")
    slot = app_state_slot(BED_TYPE_ASKONA, model)
    store = app_state_store(call.hass, child.address)
    operation = call.data["operation"]
    if operation == "list":
        if not call.return_response:
            return None
        positions = _saved_positions(await store.async_slot(slot), profile)
        return {
            "positions": [
                {"name": name, "back": head, "legs": foot}
                for name, (head, foot) in positions.items()
            ]
        }

    name = call.data.get("name", "").strip()
    if not 1 <= len(name) <= 40:
        raise invalid("saved_position_name_invalid")

    async def update(angles: tuple[int, int] | None) -> None:
        def apply(state: dict[str, object]) -> dict[str, object]:
            positions = _saved_positions(state, profile)
            if angles is None:
                if positions.pop(name, None) is None:
                    raise invalid("saved_position_not_found", position=name)
            else:
                positions[name] = angles
            return {**state, "positions": positions}

        try:
            await store.async_update_durable(slot, apply)
        except OSError as err:
            raise failed("askona_saved_position_store_failed") from err

    if operation == "delete":
        await update(None)
        return None
    if child.disable_angle_sensing:
        raise invalid("angle_sensing_disabled", device_name=child.name)

    parent, side = targets[0]
    admission = _capture_command_admission(parent, side)
    saved = None
    if operation == "recall":
        saved = _saved_positions(await store.async_slot(slot), profile).get(name)
        if saved is None:
            raise invalid("saved_position_not_found", position=name)
    await async_import_modules(call.hass, "beds.keeson.askona")
    from .askona import AskonaController

    captured = None

    async def execute(controller: AskonaController) -> None:
        nonlocal captured
        if saved is None:
            captured = controller.reported_target()
            return
        head, foot = saved
        await controller.set_motor_positions({"back": head, "legs": foot})

    await _preflight_and_execute(
        targets,
        AskonaController,
        execute,
        supported=lambda controller: controller.model == model,
        resource="*",
        admissions=[admission],
    )
    # The command lane owns the feedback snapshot. The store owns the local write.
    if captured is not None:
        await update(captured)
    return None


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "askona_position",
        handle_position,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("operation"): vol.In(("save", "recall", "list", "delete")),
                vol.Optional("name"): cv.string,
                **SIDE_FIELD,
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
