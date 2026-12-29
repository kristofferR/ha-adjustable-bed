"""SUTA direct BED requests with STOP/ownership captured before lazy imports."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import config_validation as cv

from ...const import DOMAIN, SIDE_BOTH, SIDE_LEFT
from ...errors import invalid, rejected
from ...import_executor import async_import_modules

if TYPE_CHECKING:
    from ...paired_coordinator import BedChild
    from ..base import BedController

# The payload names the mattress or heating side: 1 left, 2 right.
_LOGICAL_SIDES = {"left": 1, "right": 2}


async def handle_request(call: ServiceCall) -> None:
    confirmation = {"reset_on": "reset the SUTA bed", "delete_alarm": "delete the SUTA alarm"}
    if (action := confirmation.get(call.data["action"])) and call.data.get("confirmed") is not True:
        raise invalid("confirmation_required", action=action)
    from ...services import (
        _call_targets,
        _capture_command_admission,
        _command_targets,
        _execute_preflighted,
        _family_command,
        _LiveCommandChecks,
        _preflight_each,
        _release_preflighted,
        invalidate_on_command,
    )

    targets = _call_targets(call)
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    await async_import_modules(call.hass, "beds.suta.controller")
    from ...paired_coordinator import PairedBedCoordinator
    from .controller import CLOCK_COMMAND, Request, SutaController, paired_panel_scope

    if call.data["action"] == CLOCK_COMMAND:
        raise invalid("clock_uses_sync_clock")
    logical = call.data.get("logical_side")
    request = Request(call.data["action"], call.data["suffix"], None if logical is None else _LOGICAL_SIDES[logical], call.data.get("value"))
    panels = {}
    for parent, side in targets:
        if side != SIDE_BOTH or not isinstance(parent, PairedBedCoordinator):
            continue
        # The Double panel uses the left receiver's layout, while its bytes go
        # to both admitted physical links. A side target still uses its own panel.
        primary = parent.child_for_side(SIDE_LEFT)
        if primary is None:
            primary = next(iter(parent.children.values()), None)
        if primary is None:
            continue
        controller = primary.capability_controller
        if isinstance(controller, SutaController) and controller.paired_panel:
            panel = controller.capture_paired_panel()
            panels.update((child.address, panel) for child in parent.children.values())
    def validate(_child: BedChild, controller: BedController) -> None:
        if not isinstance(controller, SutaController):
            raise invalid("bed_changed")
        with paired_panel_scope(panels):
            controller.validate_request(request)

    # Check every offline catalog before connecting any addressed receiver.
    with paired_panel_scope(panels):
        for parent, side in targets:
            for child in _command_targets(parent, side):
                controller = child.capability_controller
                if not isinstance(controller, SutaController):
                    raise invalid("action_for_other_beds", beds="SUTA Smart Home beds")
                try:
                    controller.validate_request(request, live=False)
                except ValueError as error:
                    raise rejected(error) from error

    if request.action in ("both_stop", "panel_stop"):
        async def run_stop(controller: SutaController) -> None:
            await controller.execute_request(request)

        # Admit every target before awaiting the wire. A receiver-wide STOP
        # also keeps the one-link guard for a sequential split bed.
        stop_fn = _family_command(SutaController, run_stop)
        with paired_panel_scope(panels):
            results = await asyncio.gather(
                *(
                    parent.async_stop_motor(stop_fn, "*", side=side, stream_member=False)
                    if isinstance(parent, PairedBedCoordinator)
                    else parent.async_stop_motor(stop_fn, "*", stream_member=False)
                    for parent, side in targets
                ),
                return_exceptions=True,
            )
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return

    links = _LiveCommandChecks(targets, request.action, validate)

    def check(child: BedChild, controller: BedController) -> None:
        validate(child, controller)
        links.record(child, controller)

    async def run(controller: SutaController) -> None:
        # The device lane can reuse a worker that was started by another request.
        with paired_panel_scope(panels):
            async def send(target: BedController) -> None:
                if not isinstance(target, SutaController):
                    raise invalid("bed_changed")
                await target.execute_request(request)

            row = controller.commands.get(request.action)
            command = (
                invalidate_on_command(call.hass, send)
                if row is not None and (row.kind == "motion" or row.text.startswith("AT+MODE="))
                else send
            )
            await links.execute(controller, command)

    preflighted = await _preflight_each(
        targets, check, require_live=links.requires_live, retain_sequential_link=links.requires_live,
    )
    try:
        links.require_current()
        await _execute_preflighted(
            targets, preflighted,
            _family_command(SutaController, run),
            admissions=admissions,
        )
    finally:
        await _release_preflighted(preflighted)


def register_services(hass: HomeAssistant) -> None:
    from ...services import DEVICE_IDS, SIDE_FIELD

    hass.services.async_register(
        DOMAIN, "suta", handle_request,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required("action"): str,
            vol.Optional("suffix", default=""): str,
            vol.Optional("logical_side"): vol.In(tuple(_LOGICAL_SIDES)),
            vol.Optional("value"): vol.Coerce(int),
            vol.Optional("confirmed", default=False): cv.boolean,
            **SIDE_FIELD,
        }),
    )
