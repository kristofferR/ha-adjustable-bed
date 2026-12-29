"""Linak combined-motion and alarm actions."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall

from ...command_scheduler import PAIRED_SESSION_BOUND_ABORTS
from ...const import (
    BED_TYPE_LINAK,
    DOMAIN,
    LINAK_VARIANT_AA_CONTROL_MY_BED,
    LINAK_VARIANT_BED_CONTROL_6_2,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from ...errors import invalid
from ...import_executor import async_import_modules
from ...paired_coordinator import BedChild, PairedBedCoordinator
from ...profile_id import entry_profile_id, profile_route
from ...services import (
    ATTR_DURATION_MS,
    ATTR_FIRST_DIRECTION,
    ATTR_FIRST_MOTOR,
    ATTR_SECOND_DIRECTION,
    ATTR_SECOND_MOTOR,
    DEVICE_IDS,
    MAX_TIMED_MOVE_DURATION_MS,
    MIN_TIMED_MOVE_DURATION_MS,
    SIDE_FIELD,
    _call_targets,
    _capture_command_admission,
    _execute_preflighted,
    _preflight_each,
    _release_preflighted,
)
from ..base import BedController

SERVICE_LINAK_MOVE_SIMULTANEOUS = "linak_move_simultaneously"
LINAK_MOTOR_OPTIONS = ("base", "feet", "head", "legs", "back")
LINAK_DIRECTION_OPTIONS = ("up", "down")


async def handle_linak_move_simultaneously(call: ServiceCall) -> None:
    """Drive two sections with one native combined-motion command."""
    sections = frozenset(call.data.get("sections", ()))
    first_motor = call.data.get(ATTR_FIRST_MOTOR, "back")
    second_motor = call.data.get(ATTR_SECOND_MOTOR, "legs")
    first_up = call.data.get(ATTR_FIRST_DIRECTION, call.data.get("direction")) == "up"
    second_up = call.data.get(ATTR_SECOND_DIRECTION, call.data.get("direction")) == "up"
    duration_ms = call.data[ATTR_DURATION_MS]
    if first_motor == second_motor:
        raise invalid("motors_must_differ")
    targets = _call_targets(call)
    aa_primary_by_secondary: dict[str, BedChild] = {}
    routed_pairs: dict[str, dict[str, tuple[str, ...]]] = {}
    routed_groups: list[dict[str, tuple[str, ...]]] = []
    routed_axes = sections or frozenset({first_motor, second_motor})
    for pair, side in targets:
        if side != SIDE_BOTH or not isinstance(pair, PairedBedCoordinator):
            continue
        primary, secondary = pair.child_for_side(SIDE_LEFT), pair.child_for_side(SIDE_RIGHT)
        if primary is None or secondary is None or any(
            child.bed_type != BED_TYPE_LINAK for child in (primary, secondary)
        ):
            continue
        variants = {profile_route(entry_profile_id(child.entry.data)).variant for child in (primary, secondary)}
        if variants == {LINAK_VARIANT_BED_CONTROL_6_2}:
            if primary.address == secondary.address or pair.connection_mode != "concurrent":
                raise invalid("hold_needs_concurrent")
            axes_by_receiver: dict[str, tuple[str, ...]] = {primary.address: (), secondary.address: ()}
            routed_groups.append(axes_by_receiver)
            routed_pairs.update(dict.fromkeys(axes_by_receiver, axes_by_receiver))
        elif not sections and variants == {LINAK_VARIANT_AA_CONTROL_MY_BED}:
            if primary.address == secondary.address:
                raise invalid("feature_not_supported", device_name=primary.name, feature="moving two motors together")
            aa_primary_by_secondary[secondary.address] = primary

    session_bound_receivers: set[str] = set()

    async def check(target: BedChild, controller: BedController) -> None:
        if isinstance(controller, BedControlController):
            controller.validate_selected_sections(routed_axes)
        if isinstance(controller, LinakController):
            await controller.prepare_simultaneous_movement()
        live_axes = await controller.async_read_group_axes() if isinstance(controller, BedControlController) else None
        if (member_axes := routed_pairs.get(target.address)) is not None:
            if not isinstance(controller, BedControlController):
                raise invalid("feature_not_supported", device_name=target.name, feature="selected-section movement")
            controller.validate_simultaneous_directions(first_up, second_up)
            assert live_axes is not None
            member_axes[target.address] = live_axes
            session_bound_receivers.add(target.address)
            return
        if target.address in aa_primary_by_secondary:
            if not isinstance(controller, LinakController) or controller._profile is not LinakProfile.AA_CONTROL_MY_BED:
                raise invalid("feature_not_supported", device_name=target.name, feature="moving two motors together")
            controller.validate_simultaneous_directions(first_up, second_up)
            session_bound_receivers.add(target.address)
            return
        if not sections and (len(live_axes) < 2 if live_axes is not None else not controller.supports_simultaneous_movement):
            raise invalid(
                "feature_not_supported",
                device_name=target.name,
                feature="moving two motors together",
            )
        if sections and (
            not isinstance(controller, LinakController)
            or controller._profile not in {
                LinakProfile.CARPE_DIEM, LinakProfile.TEMPUR_RELAX, LinakProfile.BED_CONTROL_6_2,
            }
        ):
            raise invalid(
                "feature_not_supported",
                device_name=target.name,
                feature="selected-section movement",
            )
        unavailable = routed_axes - set(live_axes if live_axes is not None else controller.simultaneous_movement_axes)
        if unavailable:
            axes = ", ".join(sorted(unavailable))
            raise invalid(
                "feature_not_supported", device_name=target.name, feature=f"moving {axes} together"
            )
        if isinstance(controller, LinakController):
            controller.validate_simultaneous_directions(first_up, second_up)
            if controller.binds_grouped_abort_to_session:
                session_bound_receivers.add(target.address)

    async def move(controller: BedController) -> None:
        if isinstance(controller, BedControlController):
            address = controller._coordinator.address
            if (member_axes := routed_pairs.get(address)) is not None:
                await controller.move_routed_sections(
                    routed_axes, first_up, duration_ms, expected_axes=frozenset(member_axes[address]),
                )
                return
        if sections and isinstance(controller, LinakController):
            await controller.move_selected_sections(sections, first_up, duration_ms)
            return
        if isinstance(controller, LinakController):
            primary = aa_primary_by_secondary.get(controller._coordinator.address)
            if primary is not None:
                owner = primary.capability_controller
                if not isinstance(owner, LinakController) or owner._profile is not LinakProfile.AA_CONTROL_MY_BED:
                    raise invalid("feature_not_supported", device_name=primary.name, feature="moving two motors together")
                await controller.move_aa_grouped(first_motor, second_motor, first_up, duration_ms, axes_owner=owner)
                return
        await controller.move_simultaneously(
            first_motor,
            first_up,
            second_motor,
            second_up,
            duration_ms,
        )

    resources = tuple(
        f"motor:{'bed_height' if motor == 'base' else motor}"
        for motor in (sorted(sections) if sections else (first_motor, second_motor))
    )
    admissions = [
        _capture_command_admission(coordinator, side, resources) for coordinator, side in targets
    ]
    await async_import_modules(call.hass, "beds.linak.controller", "beds.linak.bed_control")
    from .bed_control import BedControlController
    from .controller import LinakController
    from .protocol import LinakProfile

    preflighted = await _preflight_each(
        targets, check, require_live=lambda controller: isinstance(controller, BedControlController),
    )
    for member_axes in routed_groups:
        if missing := routed_axes - {axis for axes in member_axes.values() for axis in axes}:
            await _release_preflighted(preflighted)
            raise invalid(
                "feature_not_supported", device_name=next(iter(member_axes)),
                feature=f"moving {', '.join(sorted(missing))} together",
            )
    abort_scope = PAIRED_SESSION_BOUND_ABORTS.set(frozenset(session_bound_receivers))
    try:
        await _execute_preflighted(
            targets,
            preflighted,
            move,
            cancel_running=True,
            resource=None,
            resources=resources,
            admissions=admissions,
            translate_side_errors=True,
        )
    finally:
        PAIRED_SESSION_BOUND_ABORTS.reset(abort_scope)


def async_register_linak_services(hass: HomeAssistant) -> None:
    """Register the Linak combined-motion and alarm actions."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_LINAK_MOVE_SIMULTANEOUS,
        handle_linak_move_simultaneously,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_FIRST_MOTOR): vol.In(LINAK_MOTOR_OPTIONS),
                vol.Required(ATTR_FIRST_DIRECTION): vol.In(LINAK_DIRECTION_OPTIONS),
                vol.Required(ATTR_SECOND_MOTOR): vol.In(LINAK_MOTOR_OPTIONS),
                vol.Required(ATTR_SECOND_DIRECTION): vol.In(LINAK_DIRECTION_OPTIONS),
                vol.Required(ATTR_DURATION_MS): vol.All(
                    vol.Coerce(int),
                    vol.Range(
                        min=MIN_TIMED_MOVE_DURATION_MS,
                        max=MAX_TIMED_MOVE_DURATION_MS,
                    ),
                ),
                **SIDE_FIELD,
            }
        ),
    )

    hass.services.async_register(
        DOMAIN,
        "linak_move_sections",
        handle_linak_move_simultaneously,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required("sections"): vol.All(
                    [vol.In(LINAK_MOTOR_OPTIONS)], vol.Length(min=1, max=5)
                ),
                vol.Required("direction"): vol.In(LINAK_DIRECTION_OPTIONS),
                vol.Required(ATTR_DURATION_MS): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_TIMED_MOVE_DURATION_MS, max=MAX_TIMED_MOVE_DURATION_MS),
                ),
                **SIDE_FIELD,
            }
        ),
    )
