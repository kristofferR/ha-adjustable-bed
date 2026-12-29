"""BedTech's app sleeper selector, including the two-receiver shared-foot layout."""

from __future__ import annotations

import asyncio
import re

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...const import BED_TYPE_BEDTECH, DOMAIN, SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT
from ...errors import invalid, rejected
from ...import_executor import async_import_modules
from ...paired_coordinator import PairedBedCoordinator, SingleAddressSideCoordinator
from ...profiles.bedtech import AUDIO_ACTIONS
from ...services import (
    DEVICE_IDS,
    SIDE_FIELD,
    BedChild,
    BedTarget,
    PreflightedSides,
    _call_targets,
    _capture_command_admission,
    _command_targets,
    _execute_sided,
    _release_preflighted,
    _validation_controller,
)
from ..base import BedController
from .routing import APP_ACTION_CHOICES, app_side

_PUBLIC_ACTIONS = {
    re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", action).lower(): action
    for action in APP_ACTION_CHOICES
}


async def handle_app_command(call: ServiceCall) -> None:
    """Validate every receiver before executing an app action on its selected sleepers."""
    action = call.data["action"]
    sleeper = call.data.get("sleeper")
    if action.endswith("Save") and not call.data["confirm"]:
        raise invalid("button_confirmation_required")
    targets = [
        (coordinator, side, _capture_command_admission(coordinator, side))
        for coordinator, side in _call_targets(call)
    ]
    await async_import_modules(call.hass, "beds.bedtech.controller", "beds.bedtech.bt9000")
    from .bt9000 import BT9000Controller
    from .controller import BedTechController

    def bedtech(controller: BedController) -> BedTechController | BT9000Controller:
        if not isinstance(controller, (BedTechController, BT9000Controller)):
            raise ValueError("This action requires the BedTech app")
        return controller

    preflighted: PreflightedSides = []

    async def validate_target(
        coordinator: BedTarget, child: BedChild,
    ) -> BedTechController | BT9000Controller:
        if action != "stop":
            return bedtech(await _validation_controller(coordinator, child, preflighted))
        if child.bed_type != BED_TYPE_BEDTECH:
            raise ValueError("This action requires the BedTech app")
        if child.capability_controller is None:
            physical = child.inner if isinstance(child, SingleAddressSideCoordinator) else child
            await physical.async_prime_offline_controller()
        controller = child.capability_controller
        if controller is None:
            raise invalid("bed_unavailable", device_name=child.name)
        return bedtech(controller)

    plans = []
    try:
        for coordinator, target_side, admission in targets:
            controllers = [
                await validate_target(coordinator, child)
                for child in _command_targets(coordinator, target_side)
            ]
            models = {controller.model for controller in controllers}
            if len(models) != 1 or not all(controller.app_model for controller in controllers):
                raise ValueError(
                    "Set the same bed model on every receiver in Reconfigure, then try again"
                )
            model = controllers[0].model
            bt9000_default = sleeper is None and isinstance(controllers[0], BT9000Controller)
            parent_stop = bt9000_default and target_side == SIDE_BOTH and action == "stop"
            if parent_stop:
                logical = SIDE_BOTH
            elif bt9000_default:
                logical = SIDE_LEFT if target_side == SIDE_BOTH else target_side
                if (
                    action in AUDIO_ACTIONS and target_side == SIDE_BOTH
                    and isinstance(coordinator, PairedBedCoordinator)
                    and SIDE_LEFT not in coordinator.children
                ):
                    logical = SIDE_RIGHT
            else:
                logical = app_side(model, sleeper if sleeper is not None else 3, action)
            selected = logical
            if target_side != SIDE_BOTH and selected != target_side:
                raise ValueError(
                    "The sleeper you chose is on the other side of the bed. Target that side instead"
                )
            stop_side = None
            if not isinstance(coordinator, PairedBedCoordinator):
                if not controllers[0].supports_single_address_pairing and selected == SIDE_RIGHT:
                    raise ValueError("The second sleeper needs a second receiver. Combine both receivers into one bed first")
                if controllers[0].supports_single_address_pairing and selected != SIDE_BOTH:
                    stop_side = selected
                selected = SIDE_BOTH
            elif (
                selected == SIDE_BOTH and not parent_stop
                and not {SIDE_LEFT, SIDE_RIGHT} <= coordinator.children.keys()
            ):
                raise invalid("side_not_available", side=SIDE_BOTH)
            for child in _command_targets(coordinator, selected):
                controller = await validate_target(coordinator, child)
                with controller.side_scope(logical):
                    controller.validate_app_action(action)
            plans.append((coordinator, selected, logical, stop_side, admission))
        if action == "stop":
            results = await asyncio.gather(
                *(
                    coordinator.async_stop_command(side=selected)
                    if isinstance(coordinator, PairedBedCoordinator)
                    else coordinator.async_stop_command(side=stop_side)
                    for coordinator, selected, _logical, stop_side, _admission in plans
                ),
                return_exceptions=True,
            )
            for result in results:
                if isinstance(result, BaseException):
                    raise result
            return

        for coordinator, selected, logical, _stop_side, admission in plans:
            async def scoped(controller: BedController, logical: str = logical) -> None:
                bed = bedtech(controller)
                with bed.side_scope(logical):
                    await bed.app_action(action)

            await _execute_sided(coordinator, selected, scoped, admission=admission)
    except (ValueError, NotImplementedError, TypeError) as err:
        raise rejected(err) from err
    finally:
        await _release_preflighted(preflighted)


def register_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "bedtech_app_command",
        handle_app_command,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                # Public choices are snake_case; the app's camelCase names still work.
                vol.Required("action"): vol.All(
                    vol.In((*_PUBLIC_ACTIONS, *APP_ACTION_CHOICES)),
                    lambda action: _PUBLIC_ACTIONS.get(action, action),
                ),
                vol.Optional("sleeper"): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=5)
                ),
                vol.Optional("confirm", default=False): bool,
                **SIDE_FIELD,
            }
        ),
    )
