"""Structured, product-gated RMControl alarm and snore configuration actions."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN, PAIR_CONNECTION_MODE_SEQUENTIAL
from ...errors import invalid
from ...import_executor import async_import_modules
from ...paired_coordinator import SingleAddressSideCoordinator
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    BedChild,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _execute_preflighted,
    _family_command,
    _LiveCommandChecks,
    _pair_mode,
    _preflight_and_execute,
    _preflight_each,
    _release_preflighted,
    _Selection,
)
from .alarm_list import remembered_alarm_list, select_alarm_rows

if TYPE_CHECKING:
    from ..base import BedController
    from .controller import RmcontrolController
    from .current import Rmcontrol2141Controller
    from .protocol import RepeatAlarm

_ANTI_SNORE_VALUE = vol.All(vol.Coerce(int), vol.Range(min=0, max=255))


def _anti_snore_value(value: object) -> int | float:
    coerced = _ANTI_SNORE_VALUE(value)
    # Preserve numeric input for the profile check, including fractional values.
    return value if isinstance(value, (float, bool)) else coerced


_ANTI_SNORE_FIELDS: dict[vol.Marker, object] = {
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("operation"): vol.In(("switch", "configure", "query")),
    vol.Optional("enabled"): cv.boolean,
    vol.Optional("mode"): vol.In(("count", "time")),
    vol.Optional("value"): _anti_snore_value,
}
_ANTI_SNORE_FIELDS.update(SIDE_FIELD.items())
ANTI_SNORE_SCHEMA = vol.Schema(_ANTI_SNORE_FIELDS)
_ALARM_LIST_FIELDS: dict[vol.Marker, object] = {
    vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
    vol.Required("operation"): vol.In(("query", "toggle", "delete")),
    vol.Optional("slot"): vol.All(int, vol.Range(min=1, max=7)),
    vol.Optional("occurrence"): vol.All(int, vol.Range(min=1)),
    vol.Optional("enabled"): cv.boolean,
    vol.Optional("confirm", default=False): cv.boolean,
}
_ALARM_LIST_FIELDS.update(SIDE_FIELD.items())
ALARM_LIST_SCHEMA = vol.Schema(_ALARM_LIST_FIELDS)


async def _execute(
    call: ServiceCall,
    supported: Callable[[RmcontrolController], bool],
    command: Callable[[RmcontrolController], Awaitable[None]],
    validate: Callable[[RmcontrolController], None] | None = None,
) -> None:
    await async_import_modules(call.hass, "beds.rmcontrol.controller")
    from .controller import RmcontrolController

    await _preflight_and_execute(
        _call_targets(call),
        RmcontrolController,
        command,
        supported=supported,
        validate=validate,
        require_live=True,
        skip_disconnect=call.data["operation"] == "query",
    )


def _require(call: ServiceCall, *fields: str) -> None:
    for field in fields:
        if field not in call.data:
            raise invalid("field_required", field=field)


async def handle_rmcontrol_anti_snore(call: ServiceCall) -> None:
    """Keep intervention count/duration configuration separate from enabling it."""
    operation = call.data["operation"]
    if operation == "switch":
        _require(call, "enabled")
    elif operation == "configure":
        _require(call, "mode", "value")

    async def control(controller: RmcontrolController) -> None:
        if operation == "switch":
            await controller.rmcontrol_anti_snore_switch(call.data["enabled"])
        elif operation == "configure":
            value = call.data["value"]
            controller.validate_anti_snore_config(call.data["mode"], value)
            await controller.rmcontrol_anti_snore_config(call.data["mode"], int(value))
        else:
            await controller.rmcontrol_query_anti_snore()

    def validate(controller: RmcontrolController) -> None:
        if operation == "configure":
            controller.validate_anti_snore_config(call.data["mode"], call.data["value"])

    await _execute(
        call, lambda controller: controller.supports_rmcontrol_anti_snore, control, validate
    )


async def handle_rmcontrol_alarm_list(call: ServiceCall) -> None:
    """Read the repeat-alarm list or operate on one reported row."""
    operation = call.data["operation"]
    if operation != "query":
        _require(call, "slot")
    if operation == "toggle":
        _require(call, "enabled")
    if operation == "delete":
        if "occurrence" in call.data:
            raise invalid("rmcontrol_alarm_delete_slot")
        if not call.data["confirm"]:
            raise invalid("confirmation_required", action="delete all alarms in the selected slot")

    targets = _call_targets(call)
    selection = _Selection.capture(targets)
    admissions = [
        _capture_command_admission(parent, side, ("configuration",)) for parent, side in targets
    ]
    slot = call.data.get("slot", 0)
    occurrence = call.data.get("occurrence")
    enabled = call.data.get("enabled") if operation == "toggle" else None
    records: dict[BedChild, tuple[RepeatAlarm, ...]] = {}
    sequential: set[BedChild] = set()
    if operation != "query":
        for parent, side in targets:
            children = _command_targets(parent, side)
            if _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL:
                if len({child.operation_identity for child in children}) > 1:
                    raise invalid("live_capabilities_sequential")
                sequential.update(children)
            for child in children:
                receiver = child.inner if isinstance(child, SingleAddressSideCoordinator) else child
                records[child] = select_alarm_rows(
                    remembered_alarm_list(receiver), slot, occurrence, enabled
                )
    await async_import_modules(call.hass, "beds.rmcontrol.current")
    from .current import Rmcontrol2141Controller

    def needs_live(controller: BedController) -> bool:
        return isinstance(controller, Rmcontrol2141Controller)

    def require_selection() -> None:
        selection.require_unchanged(call, check_mode=operation != "query")
        selection.require_running()

    if operation == "query":

        async def query(controller: Rmcontrol2141Controller) -> None:
            require_selection()
            if not controller.supports_rmcontrol_repeat_alarm:
                raise controller.not_supported("repeat alarms")
            await controller.rmcontrol_query_alarms()

        await _execute_preflighted(
            targets,
            [],
            _family_command(Rmcontrol2141Controller, query),
            admissions=admissions,
            translate_side_errors=True,
        )
        return

    def check_record(child: BedChild, controller: BedController) -> None:
        if isinstance(controller, Rmcontrol2141Controller):
            controller.require_alarm_list_selection(
                slot, occurrence, enabled, records[child], controller.command_capability_session
            )

    links = _LiveCommandChecks(
        targets, needs_live, check_record, validate_selection=require_selection
    )

    async def validate(child: BedChild, controller: BedController) -> None:
        if (
            not isinstance(controller, Rmcontrol2141Controller)
            or not controller.supports_rmcontrol_repeat_alarm
        ):
            raise invalid("feature_not_supported", device_name=child.name, feature="repeat alarms")
        links.record(child, controller)
        session = controller.command_capability_session
        try:
            if not controller.alarm_list_has_reply:
                if not await controller.refresh_alarm_list():
                    raise invalid("rmcontrol_alarm_query_no_reply")
            check_record(child, controller)
        except ServiceValidationError:
            if child in sequential:
                receiver = child.inner if isinstance(child, SingleAddressSideCoordinator) else child
                with suppress(Exception):
                    await receiver.async_disconnect(
                        "sequential_switch",
                        expected_session=lambda: (
                            receiver.controller is controller
                            and controller.command_capability_session is session
                        ),
                    )
            raise

    async def change_record(controller: Rmcontrol2141Controller) -> None:
        await controller.change_alarm_list_record(
            slot, occurrence, enabled, on_delivered=partial(links.finished, controller)
        )

    command = _family_command(Rmcontrol2141Controller, change_record)

    async def control(controller: BedController) -> None:
        await links.execute(controller, command)

    require_selection()
    for child in records:
        controller = child.controller
        if (
            isinstance(controller, Rmcontrol2141Controller)
            and controller.command_capability_session is not None
            and controller.alarm_list_has_reply
        ):
            check_record(child, controller)
    preflighted = await _preflight_each(
        targets,
        validate,
        require_live=needs_live,
        retain_sequential_link=needs_live,
    )
    try:
        links.require_current()
    except BaseException:
        await _release_preflighted(preflighted)
        raise
    await _execute_preflighted(
        targets,
        preflighted,
        control,
        admissions=admissions,
        translate_side_errors=True,
    )


def async_register_rmcontrol_services(hass: HomeAssistant) -> None:
    """Register the two configuration actions alongside the integration services."""
    hass.services.async_register(
        DOMAIN, "rmcontrol_anti_snore", handle_rmcontrol_anti_snore, schema=ANTI_SNORE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        "rmcontrol_alarm_list",
        handle_rmcontrol_alarm_list,
        schema=ALARM_LIST_SCHEMA,
    )
