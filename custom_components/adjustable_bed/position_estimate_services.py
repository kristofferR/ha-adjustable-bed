"""Actions for estimated positions and saved positions (#601)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN, SIDE_BOTH
from .errors import invalid
from .paired_coordinator import PairedBedCoordinator
from .position_estimate import (
    MAX_POSITION_NAME_LENGTH,
    BedEstimate,
    EstimateReason,
    PositionEstimates,
    SavedPosition,
    async_lower_to_flat,
    async_match_side,
    async_recall_position,
    position_estimates,
)
from .services import SIDE_FIELD, _missing_device_error, _resolve_sided_targets

SERVICE_SAVE_POSITION = "estimate_save_position"
SERVICE_RENAME_POSITION = "estimate_rename_position"
SERVICE_UPDATE_POSITION = "estimate_update_position"
SERVICE_DELETE_POSITION = "estimate_delete_position"
SERVICE_MOVE_POSITION = "estimate_move_position"
SERVICE_RECALL_POSITION = "estimate_recall_position"
SERVICE_SET_POSITION_REFERENCE = "estimate_set_reference"
SERVICE_CONFIRM_POSITION_UNCHANGED = "estimate_confirm_unchanged"
SERVICE_MARK_POSITION_UNKNOWN = "estimate_mark_unknown"
SERVICE_LOWER_TO_FLAT = "lower_to_flat"
SERVICE_MATCH_SIDE = "estimate_match_side"

ATTR_NAME = "name"
ATTR_POSITION = "position"
ATTR_CREATE_BUTTON = "create_button"
ATTR_MOTORS = "motors"
ATTR_DIRECTION = "direction"
ESTIMATED_MOTORS = ("back", "legs", "head", "feet", "tv_lift")

_DEVICE = {vol.Required(CONF_DEVICE_ID): vol.All(cv.ensure_list, vol.Length(min=1, max=1))}
_NAME = vol.All(cv.string, vol.Length(min=1, max=MAX_POSITION_NAME_LENGTH))
_MOTORS = {vol.Optional(ATTR_MOTORS): vol.All(cv.ensure_list, [vol.In(ESTIMATED_MOTORS)])}

BED_SCHEMA = vol.Schema({**_DEVICE, **SIDE_FIELD})
MOTORS_SCHEMA = vol.Schema({**_DEVICE, **SIDE_FIELD, **_MOTORS})
SAVE_SCHEMA = vol.Schema(
    {
        **_DEVICE,
        **SIDE_FIELD,
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional(ATTR_CREATE_BUTTON, default=True): cv.boolean,
    }
)
POSITION_SCHEMA = vol.Schema({**_DEVICE, **SIDE_FIELD, vol.Required(ATTR_POSITION): cv.string})
MOVE_SCHEMA = POSITION_SCHEMA.extend(
    {vol.Required(ATTR_DIRECTION): vol.In(("earlier", "later"))}
)
RENAME_SCHEMA = vol.Schema(
    {
        **_DEVICE,
        **SIDE_FIELD,
        vol.Required(ATTR_POSITION): cv.string,
        vol.Required(ATTR_NAME): _NAME,
        vol.Optional(ATTR_CREATE_BUTTON): cv.boolean,
    }
)


def _selection(
    call: ServiceCall, *, estimated: bool = True
) -> tuple[PositionEstimates, list[BedEstimate]]:
    """Resolve one bed device, and its side for a pair, to its beds.

    ``estimated`` keeps only beds with estimated motors and requires one.
    """
    targets, missing = _resolve_sided_targets(
        call.hass, call.data[CONF_DEVICE_ID], call.data.get("side")
    )
    if missing:
        raise _missing_device_error(missing[0])
    coordinator, side = targets[0]
    manager = position_estimates(call.hass, coordinator.entry.entry_id)
    if manager is None or (estimated and not manager.active):
        raise invalid("position_estimate_not_enabled")
    if isinstance(coordinator, PairedBedCoordinator) and side != SIDE_BOTH:
        beds = [bed for bed in manager.beds.values() if bed.side == side]
    else:
        beds = list(manager.beds.values())
    if not estimated:
        return manager, beds
    beds = [bed for bed in beds if bed.motors]
    if not beds:
        raise invalid("position_estimate_not_enabled")
    return manager, beds


def _selected_position(
    call: ServiceCall,
) -> tuple[PositionEstimates, SavedPosition, set[str]]:
    """A saved position must stay within the selected bed or side, whose keys come along."""
    manager, beds = _selection(call, estimated=False)
    keys = {bed.key for bed in beds}
    position = manager.position(call.data[ATTR_POSITION], keys)
    if not set(position.targets) <= keys:
        raise invalid("saved_position_other_side", position=position.name)
    return manager, position, keys


async def handle_save_position(call: ServiceCall) -> ServiceResponse:
    manager, beds = _selection(call)
    position = manager.save_position(
        call.data[ATTR_NAME], beds, button=call.data[ATTR_CREATE_BUTTON]
    )
    return {"position_id": position.id, "name": position.name}


async def handle_rename_position(call: ServiceCall) -> None:
    manager, position, _keys = _selected_position(call)
    manager.rename_position(
        position, call.data[ATTR_NAME], button=call.data.get(ATTR_CREATE_BUTTON)
    )


async def handle_update_position(call: ServiceCall) -> None:
    manager, position, _keys = _selected_position(call)
    manager.update_position(position)


async def handle_delete_position(call: ServiceCall) -> None:
    manager, position, _keys = _selected_position(call)
    manager.delete_position(position)


async def handle_move_position(call: ServiceCall) -> None:
    manager, position, keys = _selected_position(call)
    manager.move_position(position, keys, later=call.data[ATTR_DIRECTION] == "later")


async def handle_recall_position(call: ServiceCall) -> None:
    manager, position, _keys = _selected_position(call)
    await async_recall_position(call.hass, manager, position)


async def handle_set_position_reference(call: ServiceCall) -> None:
    _manager, beds = _selection(call)
    for bed in beds:
        bed.set_reference(call.data.get(ATTR_MOTORS))


async def handle_confirm_position_unchanged(call: ServiceCall) -> None:
    _manager, beds = _selection(call)
    for bed in beds:
        bed.confirm_unchanged()


async def handle_mark_position_unknown(call: ServiceCall) -> None:
    _manager, beds = _selection(call)
    for bed in beds:
        bed.invalidate(EstimateReason.REMOTE)


async def handle_lower_to_flat(call: ServiceCall) -> None:
    manager, beds = _selection(call)
    await async_lower_to_flat(call.hass, manager, beds, call.data.get(ATTR_MOTORS))


async def handle_match_side(call: ServiceCall) -> None:
    manager, beds = _selection(call)
    others = [bed for bed in manager.beds.values() if bed.motors and bed not in beds]
    if len(beds) != 1 or len(others) != 1:
        raise invalid("match_side_needs_one_side")
    await async_match_side(call.hass, manager, beds[0], others[0])


def async_register_position_estimate_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        SERVICE_SAVE_POSITION,
        handle_save_position,
        schema=SAVE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    handlers: tuple[tuple[str, Callable[[ServiceCall], Awaitable[None]], vol.Schema], ...] = (
        (SERVICE_RENAME_POSITION, handle_rename_position, RENAME_SCHEMA),
        (SERVICE_UPDATE_POSITION, handle_update_position, POSITION_SCHEMA),
        (SERVICE_DELETE_POSITION, handle_delete_position, POSITION_SCHEMA),
        (SERVICE_MOVE_POSITION, handle_move_position, MOVE_SCHEMA),
        (SERVICE_RECALL_POSITION, handle_recall_position, POSITION_SCHEMA),
        (SERVICE_SET_POSITION_REFERENCE, handle_set_position_reference, MOTORS_SCHEMA),
        (SERVICE_CONFIRM_POSITION_UNCHANGED, handle_confirm_position_unchanged, BED_SCHEMA),
        (SERVICE_MARK_POSITION_UNKNOWN, handle_mark_position_unknown, BED_SCHEMA),
        (SERVICE_LOWER_TO_FLAT, handle_lower_to_flat, MOTORS_SCHEMA),
        (SERVICE_MATCH_SIDE, handle_match_side, BED_SCHEMA),
    )
    for name, handler, schema in handlers:
        hass.services.async_register(DOMAIN, name, handler, schema=schema)
