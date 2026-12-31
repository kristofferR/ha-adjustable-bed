"""Service registration for the Adjustable Bed integration.

Handlers live here as module-level functions rather than closures so they can be
read, tested, and type-checked independently of integration setup. Each one
recovers Home Assistant from ``call.hass``.

Every motion service is *sided*: a paired (Dual Bed) target fans out to one or
both sides, while a single bed behaves exactly as it always has.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import importlib
import logging
import math
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Coroutine,
    Iterable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import TYPE_CHECKING, Any, Final, cast

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import (
    async_get_device_and_config_entry,
    async_register_admin_service,
    async_register_platform_entity_service,
)
from homeassistant.util import dt as dt_util

from .adapter import select_adapter
from .alarm import (
    ALARM_LIGHT_COLORS,
    ALARM_LIGHT_EFFECTS,
    ALARM_MASSAGE_MODES,
    ALARM_SOUNDS,
    ALARM_WRITE_ADMISSION,
    MASSAGE_ZONES,
    MATTRESS_SIDES,
    WAKE_ACTIONS,
    AlarmCapability,
    AlarmError,
    AlarmRequest,
)
from .alarm import OPTIONAL_FIELDS as ALARM_OPTIONAL_FIELDS
from .alarm import WEEKDAYS as ALARM_WEEKDAYS
from .app_profiles import pair_profile
from .bed_traits import bed_type_has_position_feedback
from .beds.base import BedController, controller_as, end_movement
from .beds.entity_specs import POSITION_UNIT_DEGREES, POSITION_UNIT_PERCENT
from .command_scheduler import (
    ALL_COMMAND_RESOURCES,
    PAIRED_CHECKED_LINK_STOPS,
    CommandKind,
    HoldClaim,
    HoldLease,
    HoldWindow,
    StaleHoldLease,
    check_first_frame,
    command_resources,
    current_command_context,
    held_movement_intent,
)
from .command_target import (
    CommandTargets,
    capture_command_targets,
    command_target_scope,
    require_single_command_target,
)
from .const import (
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_ASKONA,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_BEST_MATTRESS_POWER,
    BED_TYPE_BOBPOWERBASE,
    BED_TYPE_CISLEEP,
    BED_TYPE_COMFORTBASE_ORE,
    BED_TYPE_DEWERT_SMART_REMOTE,
    BED_TYPE_DUNLOPILLO_OFFLINE,
    BED_TYPE_EASY_REST,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_HARLEQUIN,
    BED_TYPE_HASTENS,
    BED_TYPE_HEKA,
    BED_TYPE_HILDING_ANDERS,
    BED_TYPE_HOMELINK,
    BED_TYPE_HUGEL,
    BED_TYPE_KEESON,
    BED_TYPE_LANGJUE,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LINAK,
    BED_TYPE_MEMBERS_MARK,
    BED_TYPE_MINAMOTO,
    BED_TYPE_MINDCLOUD,
    BED_TYPE_NISCO_BASE,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_QPLUS_APP,
    BED_TYPE_SERTA_MP_REMOTE,
    BED_TYPE_SLEEP_NUMBER_MCR,
    BED_TYPE_SLEEPYS_ELITE_APP,
    BED_TYPE_SMARTREST,
    BED_TYPE_SOFTIDE,
    BED_TYPE_SOLACE,
    BED_TYPE_STARCODE_M1X12,
    BED_TYPE_SUTA_INTRETECH,
    BED_TYPE_SVANE,
    BED_TYPE_SYMPHONY,
    BED_TYPE_ULTRAMATIC_SMART_BED,
    BED_TYPE_VMATBASIC,
    BED_TYPE_YUNZHIMIAN,
    BED_TYPE_ZSERIES,
    CONF_BED_TYPE,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    DEFAULT_MOTOR_COUNT,
    DOMAIN,
    LINAK_VARIANT_BED_CONTROL_6_2,
    LINAK_VARIANT_TEMPUR_RELAX,
    OKIN_GATEWAY_APP_TYPES,
    OKIN_KEY_REMOTE_BED_TYPES,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
    SOLACE_VARIANT_HOMEKOBO,
    SOLACE_VARIANT_MOTION_FLEX,
)
from .const import (
    TIMED_MOVE_MOTOR_OPTIONS as TIMED_MOVE_MOTOR_OPTIONS,
)
from .coordinator import AdjustableBedCoordinator
from .download import register_download
from .entity_runtime import controller_side_scope
from .errors import BedNotConnectedError, invalid, rejected
from .execution import HOLD_CEILING_MS
from .import_executor import async_import_modules
from .paired_coordinator import (
    BedChild,
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
    SingleAddressSideCoordinator,
)
from .paired_devices import side_identifier
from .paired_topology import (
    PairedSideError,
    ready_disconnected_transport,
)
from .pairing import is_paired, pair_member_addresses
from .position_estimate import (
    invalidate_on_command,
    track_held_control,
    track_motor_command,
    track_stream_member,
)
from .profile_id import entry_profile_id, profile_route
from .profiles.bobpowerbase import PRESETS as BOB_PRESETS
from .profiles.ff_frame import resolve_solace_profile
from .profiles.hugel import EXECUTION as HUGEL_EXECUTION
from .profiles.smartrest import EXECUTION as SMARTREST_EXECUTION
from .runtime_data import loaded_runtime
from .support_logs import async_setup_support_logs

if TYPE_CHECKING:
    from homeassistant.helpers.entity import Entity

    from .beds.entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec
    from .beds.limoss.remote import LimossRemoteController
    from .beds.svane.controller import SvaneHoldAdmission
    from .command_scheduler import CommandContext, CommandHandle, PairedHoldAdmission
    from .paired_coordinator import ConcurrentHoldGroup
    from .paired_topology import SequentialCycle

# Bed service modules build their errors with this name.
_invalid = invalid
_LOGGER = logging.getLogger(__name__)

# A service target: a single bed's coordinator, or a paired bed's parent.
BedTarget = BedChild | PairedBedCoordinator
# (target, physical side) pairs connected purely to validate a call, so a failed
# pre-flight can hand them back their idle timer.
PreflightedSides = list[tuple[BedTarget, BedChild]]


@dataclass(frozen=True, slots=True)
class _CommandAdmission:
    """Command ownership captured before a service preflight can await."""

    resources: frozenset[str]
    expected_pair_generations: dict[str, tuple[int, ...]]
    expected_stop_epochs: dict[str, int]
    command_targets: CommandTargets
    # Standalone scheduler generations are checked separately from route snapshots.
    expected_replacement_generation: int | None = field(default=None, compare=False)


def _capture_command_admission(
    coordinator: BedTarget,
    side: str,
    resources: Collection[str] = ALL_COMMAND_RESOURCES,
    *,
    split_both: bool = False,
) -> _CommandAdmission:
    """Capture the selected physical owners before live validation/connect waits."""
    scope = command_resources(*resources)
    if isinstance(coordinator, PairedBedCoordinator):
        targets = (
            coordinator.targets_for(side, split_both=True)
            if split_both
            else coordinator.targets_for(side)
        )
        if coordinator.is_bed_control_pair() and any(
            resource == "*" or resource.startswith("motor:") for resource in scope
        ):
            targets = coordinator.targets_for(SIDE_BOTH)
        pair_generations = {
            target_side: coordinator.pair_cancel_generation(target_side, scope)
            for target_side, _child in targets
        }
    else:
        targets = [(SIDE_BOTH, coordinator)]
        pair_generations = {}

    stop_epochs: dict[str, int] = {}
    for target_side, child in targets:
        stop_epochs[target_side] = child.stop_epoch
    return _CommandAdmission(
        scope, pair_generations, stop_epochs, capture_command_targets(child for _, child in targets)
    )


# Service names
SERVICE_GOTO_PRESET = "goto_preset"
SERVICE_GENERATE_SUPPORT_BUNDLE = "generate_support_bundle"
SERVICE_SAVE_PRESET = "save_preset"
SERVICE_SET_POSITION = "set_position"
SERVICE_SET_POSITIONS = "set_positions"
SERVICE_STOP_ALL = "stop_all"
SERVICE_TIMED_MOVE = "timed_move"
SERVICE_HOLD_CONTROL = "hold_control"
SERVICE_RENAME = "rename"
SERVICE_SYNC_CLOCK = "sync_clock"
SERVICE_SET_ALARM = "set_alarm"
ATTR_SLOT = "slot"

# Service call attributes
ATTR_PRESET = "preset"
ATTR_MOTOR = "motor"
ATTR_POSITION = "position"
ATTR_POSITIONS = "positions"
ATTR_TARGET_ADDRESS = "target_address"
ATTR_CAPTURE_DURATION = "capture_duration"
ATTR_INCLUDE_LOGS = "include_logs"
ATTR_DIRECTION = "direction"
ATTR_DURATION_MS = "duration_ms"
ATTR_HOLD_OWNER = "hold_owner"
ATTR_HOLD_GENERATION = "hold_generation"
ATTR_HOLD_CANCELLED = "hold_cancelled"
ATTR_DURATION = "duration"
ATTR_SIDE = "side"
ATTR_FIRST_MOTOR = "first_motor"
ATTR_FIRST_DIRECTION = "first_direction"
ATTR_SECOND_MOTOR = "second_motor"
ATTR_SECOND_DIRECTION = "second_direction"
ATTR_NAME = "name"
ATTR_ACTIONS = "actions"
ATTR_ACTION = "action"
ATTR_ENABLED = "enabled"
ATTR_TIME = "time"
ATTR_WEEKDAYS = "weekdays"
ATTR_MASSAGE = "massage"
ATTR_SOUND = "sound"
ATTR_MINUTES = "minutes"
ATTR_CONTROL = "control"
ATTR_HEAD_LEVEL = "head_level"
ATTR_FOOT_LEVEL = "foot_level"


POSITION_MOTOR_OPTIONS = (
    "back",
    "legs",
    "head",
    "feet",
    "lumbar",
    "pillow",
    "left_back",
    "right_back",
    "left_legs",
    "right_legs",
)


# Default capture duration for diagnostics (seconds)
DEFAULT_CAPTURE_DURATION = 120

# Bound for the best-effort pre-capture log probe. Generous for a local stat,
# short enough that a stalled mount cannot delay the capture noticeably.
_LOG_PROBE_TIMEOUT = 5.0

# hass.data key: notification id -> tokens of the invocations that raised it.
_LOG_NOTICE_OWNERS = f"{DOMAIN}_log_notice_owners"
MIN_CAPTURE_DURATION = 10
MAX_CAPTURE_DURATION = 300

# Timed move duration limits (milliseconds)
MIN_TIMED_MOVE_DURATION_MS = 100
MAX_TIMED_MOVE_DURATION_MS = 30000  # 30 seconds max
# A renewable hold (#483) lasts each call's lease within these bounds. The
# ceiling also bounds one hold in total: it never streams past it, however
# often it is renewed.
MIN_HOLD_LEASE_MS = MIN_TIMED_MOVE_DURATION_MS
MAX_HOLD_LEASE_MS = HOLD_CEILING_MS
HOLD_LEASE_FIELDS = {
    vol.Inclusive(ATTR_HOLD_OWNER, "hold_lease"): vol.All(
        cv.string, vol.Length(min=1, max=64)
    ),
    vol.Inclusive(ATTR_HOLD_GENERATION, "hold_lease"): vol.All(
        vol.Coerce(int), vol.Range(min=0, max=2**53)
    ),
}


# Optional left/right/both target (paired beds). No default: when omitted, a call
# that targets one side's child device acts on just that side, otherwise it falls
# back to 'both' - so single-bed automations are unchanged.
SIDE_FIELD = {vol.Optional(ATTR_SIDE): vol.In([SIDE_LEFT, SIDE_RIGHT, SIDE_BOTH])}
# One or more target devices, for actions that act on every selected bed.
DEVICE_IDS = vol.All(cv.ensure_list, vol.Length(min=1))


def local_datetime(value: object) -> datetime:
    """A date and time; one without a zone, as the action form sends it, is local time."""
    when = cv.datetime(value)
    return when if when.tzinfo else when.replace(tzinfo=dt_util.get_default_time_zone())


def _resolve_sided_target(
    hass: HomeAssistant, device_id: str
) -> tuple[BedTarget, str | None] | None:
    """Resolve (coordinator, inferred_side) for a sided service target.

    ``inferred_side`` is the left/right of a targeted paired child sub-device
    (matched by its MAC identifier), or ``None`` for a single bed or the
    paired parent device. Lets a caller targeting one side's device act on
    just that side without passing ``side`` explicitly. ``SIDE_BOTH`` marks a
    device of a paired entry that is neither a side nor the pair itself.
    """
    selected = dr.async_get(hass).async_get(device_id)
    # HA's validation helper accepts full devices only. Validate a native
    # child's parent, then retain the child for side routing.
    validation_id = (
        selected.parent_device_id if isinstance(selected, dr.ChildDeviceEntry) else device_id
    )
    device, entry = async_get_device_and_config_entry(hass, DOMAIN, validation_id)
    if isinstance(selected, dr.ChildDeviceEntry):
        device = selected
    coordinator = loaded_runtime(hass, entry.entry_id)
    if coordinator is None:
        return None
    inferred_side: str | None = None
    if isinstance(coordinator, PairedBedCoordinator):
        identifiers = {value.upper() for domain, value in device.identifiers if domain == DOMAIN}
        for side in coordinator.children:
            if side_identifier(coordinator, side)[1].upper() in identifiers:
                inferred_side = side
                break
        parent_identifiers = coordinator.device_info.identifiers
        is_parent = isinstance(parent_identifiers, set) and any(
            domain == DOMAIN and value.upper() in identifiers
            for domain, value in parent_identifiers
        )
        if inferred_side is None and not is_parent:
            inferred_side = SIDE_BOTH
    return coordinator, inferred_side


def _resolve_sided_targets(
    hass: HomeAssistant,
    device_ids: list[str],
    explicit_side: str | None,
    *,
    problems: list[BaseException] | None = None,
    exact_side: bool = False,
) -> tuple[list[tuple[BedTarget, str]], list[str]]:
    """Group sided-service targets by coordinator, merging inferred sides.

    Targeting both of a pair's child devices (or the parent) in one call
    collapses to a single ``both`` fan-out - preserving the both-failure
    contract - instead of two separate side commands. Each coordinator
    appears once in first-seen order. Returns (targets, missing_device_ids).

    With ``problems`` (STOP), nothing raises: a device that cannot be resolved
    is recorded there and skipped. An invalid side is widened to the whole bed
    for stop requests, or skipped when an exact side is required for lease release.
    """
    ordered: list[int] = []
    by_key: dict[int, tuple[BedTarget, set[str | None]]] = {}
    missing: list[str] = []
    for device_id in device_ids:
        try:
            resolved = _resolve_sided_target(hass, device_id)
        except Exception as err:
            if problems is None:
                raise
            problems.append(err)
            continue
        if resolved is None:
            if problems is not None:
                problems.append(
                    _missing_device_error(device_id)
                    if exact_side
                    else invalid("devices_not_found", device_ids=device_id)
                )
            missing.append(device_id)
            continue
        coordinator, inferred_side = resolved
        problem: ServiceValidationError | None = None
        if inferred_side == SIDE_BOTH:
            problem = invalid("side_unavailable")
        elif inferred_side is not None and explicit_side not in (None, inferred_side):
            problem = invalid(
                "side_selection_conflict", inferred_side=inferred_side, side=explicit_side
            )
        if problem is not None:
            if problems is None:
                raise problem
            problems.append(problem)
            if exact_side:
                continue
            inferred_side = SIDE_BOTH
        key = id(coordinator)
        if key not in by_key:
            by_key[key] = (coordinator, set())
            ordered.append(key)
        by_key[key][1].add(inferred_side)

    targets: list[tuple[BedTarget, str]] = []
    for key in ordered:
        coordinator, sides = by_key[key]
        if SIDE_BOTH in sides:
            # Only a STOP whose side could not be honoured gets here.
            side = SIDE_BOTH
        elif explicit_side is not None:
            side = explicit_side
        elif sides == {SIDE_LEFT}:
            side = SIDE_LEFT
        elif sides == {SIDE_RIGHT}:
            side = SIDE_RIGHT
        else:
            # parent device (None), both children, or a mix -> whole bed.
            side = SIDE_BOTH
        targets.append((coordinator, side))
    if problems is None:
        require_single_command_target(child for parent, side in targets for child in _command_targets(parent, side))
    return targets, missing


def _whole_number(value: object) -> int:
    """Accept a whole number, also as 2.0 or "2"; reject Booleans and fractions."""
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        # YAML accepts .inf and .nan, which have no whole-number value.
        or (isinstance(value, float) and not math.isfinite(value))
        or value != int(value)
    ):
        raise invalid("whole_number_required", value=value)
    return int(value)


def _validation_error(err: ValueError) -> ServiceValidationError:
    """Turn a controller's rejection into a validation error, translated where it can be."""
    key = getattr(err, "translation_key", None)
    if key is None:
        return rejected(err)
    return invalid(key, **(getattr(err, "translation_placeholders", None) or {}))


def _missing_device_error(device_id: str) -> ServiceValidationError:
    """Build the error for a service target that resolved to no bed."""
    return invalid("device_not_found", device_id=device_id)


def _get_support_bundle_target_from_device(
    hass: HomeAssistant, device_id: str
) -> tuple[str, BedChild | None, ConfigEntry] | None:
    """Resolve support-bundle target details from a device registry ID."""
    selected = dr.async_get(hass).async_get(device_id)
    validation_id = (
        selected.parent_device_id if isinstance(selected, dr.ChildDeviceEntry) else device_id
    )
    device, entry = dr.async_get_device_and_config_entry_for_domain(
        hass, validation_id, domain=DOMAIN
    )
    if isinstance(selected, dr.ChildDeviceEntry):
        device = selected
    if device is None or entry is None:
        return None
    entry_id = entry.entry_id
    address = entry.data.get(CONF_ADDRESS)
    if not isinstance(address, str) and is_paired(entry.data):
        # Paired entries keep addresses only in pair_children. Resolve to
        # the targeted child sub-device's MAC (else the first member) so
        # the bundle can still capture BLE/GATT for that side by address.
        members = pair_member_addresses(entry.data)
        device_macs = {ident[1].upper() for ident in device.identifiers if ident[0] == DOMAIN}
        address = next((m for m in members if m in device_macs), None)
        if address is None and members:
            # The synthetic parent device (pair_id identifier) covers both
            # sides; a bundle is per-address, so make the user pick one
            # side's device instead of silently capturing only the first.
            raise invalid("bundle_needs_side_for_paired", device_name=entry.title)
    if not isinstance(address, str):
        return None

    coordinator: BedChild | None = None
    stored = loaded_runtime(hass, entry_id)
    if isinstance(stored, PairedBedCoordinator):
        # Reuse the matching live child coordinator so the bundle pauses
        # and reuses its connection instead of opening a second BLE link
        # (single-connection beds can't take two).
        for child in stored.children.values():
            if child.address.upper() == address.upper():
                coordinator = child
                break
    else:
        coordinator = cast("BedChild | None", stored)
    return address, coordinator, entry


def _require_disconnected_transport_ready(target: BedChild, controller: BedController) -> None:
    """Refuse a controller whose selected non-central transport cannot take commands."""
    if controller.requires_disconnected_transport and not controller.disconnected_transport_ready:
        raise invalid(
            "pairlink_not_ready",
            device_name=target.name,
        )


async def _get_controller_for_service(
    coordinator: BedChild,
) -> BedController:
    """Return an active controller for service validation/execution.

    Service calls may arrive while the coordinator is idle-disconnected and
    controller is None. Reconnect first so capability checks don't fail with
    a false "not supported" error.
    """
    controller = coordinator.controller
    if controller is not None:
        _require_disconnected_transport_ready(coordinator, controller)
        return controller

    capability_controller = coordinator.capability_controller
    if capability_controller is not None and capability_controller.requires_disconnected_transport:
        _require_disconnected_transport_ready(coordinator, capability_controller)
        return capability_controller

    if getattr(coordinator, "has_failed_hold_release", False) is True:
        raise BedNotConnectedError("bed_stop_unconfirmed")

    if coordinator.pairlink_peripheral:
        raise invalid(
            "pairlink_not_ready",
            device_name=coordinator.name,
        )

    _LOGGER.debug(
        "No active controller for %s during service call; attempting reconnect",
        coordinator.name,
    )
    connected = await coordinator.async_ensure_connected(reset_timer=False)
    controller = coordinator.controller
    if not connected or controller is None:
        raise invalid(
            "bed_unavailable",
            device_name=coordinator.name,
        )
    return controller


async def _validation_controller(
    coordinator: BedTarget,
    target: BedChild,
    preflighted: PreflightedSides,
    *,
    admit: Callable[[], None] | None = None,
) -> BedController:
    """Return a controller for capability VALIDATION without opening a BLE link
    when avoidable.

    Prefer the side's ``capability_controller`` - the live controller, or a
    client-free one minted from config/snapshot - so we read capabilities
    without connecting. That matters for single-connection (Octo) pairs: the
    preflight validates EVERY targeted side before commanding any, and
    connecting each side to validate would momentarily hold two BLE links,
    which the sequential profile must never do. An unresolved Tempur mask needs
    live authentication recovery through the parent's inspection path, which
    owns the connection topology. Otherwise connect only when no capability
    controller exists, tracking that side for release on failure.
    """
    controller = target.capability_controller
    if controller is not None:
        _require_disconnected_transport_ready(target, controller)
    if target.bed_type == BED_TYPE_LINAK:
        if controller is None:
            deferred_tempur = (
                profile_route(entry_profile_id(target.entry.data)).variant == LINAK_VARIANT_TEMPUR_RELAX
            )
        else:
            # The existing controller has already loaded its family module.
            from .beds.linak.controller import LinakController
            from .beds.linak.protocol import LinakProfile

            deferred_tempur = (
                isinstance(controller, LinakController)
                and controller._profile is LinakProfile.TEMPUR_RELAX
                and not controller.controller_entity_discovery_complete
            )
        if deferred_tempur:
            recovered: BedController | None = None

            async def prepare(live: BedController) -> BedController:
                await live.prepare_for_movement()
                return live

            async def inspect(child: BedChild) -> None:
                nonlocal recovered
                recovered = await child.async_execute_controller_query(
                    prepare, skip_disconnect=True,
                )

            preflighted.append((coordinator, target))
            if isinstance(coordinator, PairedBedCoordinator):
                # The topology releases a sequential side before the next
                # receiver connects, including links opened for discovery.
                await coordinator.async_inspect_child_operation(
                    inspect, side=_child_side(coordinator, SIDE_BOTH, target),
                    resource="configuration",
                )
            else:
                await inspect(target)
            if recovered is None:
                raise invalid("action_stopped")
            return recovered
    if controller is not None:
        return controller
    if isinstance(coordinator, PairedBedCoordinator) and _pair_mode(coordinator) == PAIR_CONNECTION_MODE_SEQUENTIAL:
        async with coordinator.async_own_link(target, admit=admit):
            if admit is not None:
                admit()
            controller = await _get_controller_for_service(target)
    else:
        controller = await _get_controller_for_service(target)
    preflighted.append((coordinator, target))
    return controller


def _primary_app_targets(
    targets: list[tuple[BedTarget, str]], feature: str = "favorites",
) -> list[tuple[BedTarget, str]]:
    """Honor the app profile's primary-owned actions without mirroring them."""
    def owns_primary(child: BedChild) -> bool:
        if child.bed_type != BED_TYPE_LINAK:
            return False
        if getattr(child, "entry", None) is None:
            return False
        route = profile_route(entry_profile_id(child.entry.data))
        policy = pair_profile(route.bed_type, route.variant)
        return policy is not None and feature in policy.primary_features

    return [
        (parent, SIDE_LEFT if side == SIDE_BOTH and isinstance(parent, PairedBedCoordinator)
         and all(owns_primary(child) for child in parent.children.values()) else side)
        for parent, side in targets
    ]


def _command_targets(coordinator: BedTarget, side: str) -> list[BedChild]:
    """Return the per-side coordinators a sided command must validate.

    For a paired bed this is the child coordinator(s) for ``side``; the
    caller validates each (pre-flight all sides before commanding any) and
    then executes via the paired coordinator's fan-out. For a single bed,
    ``left``/``right`` is rejected and ``both`` maps to the one controller.
    """
    if isinstance(coordinator, PairedBedCoordinator):
        if side == SIDE_BOTH:
            return list(coordinator.children.values())
        child = coordinator.child_for_side(side)
        if child is None:
            raise invalid("side_not_available", side=side)
        return [child]

    if side != SIDE_BOTH:
        raise invalid("side_not_supported")
    return [coordinator]


async def _execute_sided(
    coordinator: BedTarget,
    side: str,
    command_fn: Callable[[BedController], Coroutine[Any, Any, None]],
    *,
    cancel_running: bool = True,
    skip_disconnect: bool = False,
    resource: str | None = None,
    resources: Collection[str] | None = None,
    admission: _CommandAdmission | None = None,
    expected_stop_epoch: int | None = None,
    expected_pair_generations: Mapping[str, tuple[int, ...]] | None = None,
    expected_stop_epochs: Mapping[str, int] | None = None,
    lease: HoldLease | None = None,
    inspection: bool = False,
    read_positions_after_operation: bool = True,
    expected_controller: BedController | None = None,
) -> None:
    """Run a command on the targeted side(s).

    A paired bed fans out (with the both-failure stop-the-other contract); a
    single bed runs exactly as before. A ``lease`` makes it a renewable hold.
    """
    if admission is not None:
        expected_pair_generations = admission.expected_pair_generations
        expected_stop_epochs = admission.expected_stop_epochs
        expected_stop_epoch = admission.expected_stop_epochs.get(SIDE_BOTH)
    with command_target_scope(admission.command_targets if admission is not None else None):
        if inspection:
            await _execute_sided_inspection(
                coordinator, side, command_fn, resource, expected_stop_epoch,
                expected_pair_generations, expected_stop_epochs,
            )
            return
        extra_kwargs: dict[str, Any] = {}
        if not read_positions_after_operation:
            extra_kwargs["read_positions_after_operation"] = False
        if expected_controller is not None:
            extra_kwargs["expected_controller"] = expected_controller
        if isinstance(coordinator, PairedBedCoordinator):
            await coordinator.async_execute_controller_command(
                command_fn,
                side=side,
                cancel_running=cancel_running,
                skip_disconnect=skip_disconnect,
                resource=resource,
                resources=resources,
                expected_pair_generations=expected_pair_generations,
                expected_stop_epochs=expected_stop_epochs,
                lease=lease,
                **extra_kwargs,
            )
        else:
            if (
                isinstance(coordinator, AdjustableBedCoordinator)
                and admission is not None
                and admission.expected_replacement_generation is not None
            ):
                def unreplaced() -> bool:
                    return (
                        coordinator.command_replacement_generation(admission.resources)
                        == admission.expected_replacement_generation
                    )

                if not unreplaced():
                    return
                # Recheck under the scheduler lock before replacing any work.
                extra_kwargs["admit_if"] = unreplaced
            await coordinator.async_execute_controller_command(
                command_fn,
                cancel_running=cancel_running,
                skip_disconnect=skip_disconnect,
                resource=resource,
                resources=resources,
                expected_stop_epoch=expected_stop_epoch,
                lease=lease,
                **extra_kwargs,
            )


async def _execute_sided_inspection(
    coordinator: BedTarget,
    side: str,
    command_fn: Callable[[BedController], Coroutine[Any, Any, None]],
    resource: str | None,
    expected_stop_epoch: int | None,
    expected_pair_generations: Mapping[str, tuple[int, ...]] | None,
    expected_stop_epochs: Mapping[str, int] | None,
) -> None:
    """Serialize a maintenance write without replacing movement or bypassing STOP."""
    if isinstance(coordinator, PairedBedCoordinator):
        async def inspect(child: BedChild) -> None:
            await child.async_execute_controller_inspection(command_fn, resource=resource)

        await coordinator.async_inspect_child_operation(
            inspect, side=side, resource=resource,
            expected_pair_generations=expected_pair_generations,
            expected_stop_epochs=expected_stop_epochs,
        )
    else:
        await coordinator.async_execute_controller_command(
            command_fn, cancel_running=False, resource=resource,
            kind=CommandKind.INSPECTION, read_positions_after_operation=False,
            expected_stop_epoch=expected_stop_epoch,
        )


async def _execute_sided_translated(
    coordinator: BedTarget,
    side: str,
    command_fn: Callable[[BedController], Coroutine[Any, Any, None]],
    **kwargs: Any,
) -> None:
    """Run ``_execute_sided``, surfacing a combined bed's one translated side error.

    A combined bed wraps each side's failure in one combined error. When only
    one thing failed and it is a request the user can correct, raise that error
    instead, with the combined one as cause. More failures keep the combined
    error, which names each one.
    """
    try:
        await _execute_sided(coordinator, side, command_fn, **kwargs)
    except PairedSideError as err:
        [*errors] = err.side_errors.values()
        if (
            len(errors) == 1
            and isinstance(errors[0], ServiceValidationError)
            and errors[0].translation_key
        ):
            raise errors[0] from err
        raise


@dataclass(slots=True)
class _LiveCheck:
    """A preflight check, run again on any controller it has not checked.

    Preflight may check a cached or offline controller, and the one that
    connects can differ. A side the writing controller rejects is refused
    with that controller's own reason instead of being written.
    """

    check: Callable[[BedChild, BedController], None]
    live_links: _LiveCommandChecks | None = None
    checked: list[BedController] = field(default_factory=list)

    def preflight(self, target: BedChild, controller: BedController) -> None:
        self.check(target, controller)
        if self.live_links is not None:
            self.live_links.record(target, controller)
        self.checked.append(controller)

    def command(
        self,
        targets: Sequence[tuple[BedTarget, str]],
        command: Callable[[BedController], Coroutine[Any, Any, None]],
    ) -> Callable[[BedController], Coroutine[Any, Any, None]]:
        physical = [
            target for parent, side in targets for target in _command_targets(parent, side)
        ]

        async def run(controller: BedController) -> None:
            if all(controller is not checked for checked in self.checked):
                # The scheduler has already bound a combined bed's side.
                target = next(
                    (item for item in physical if item.controller is controller), physical[0]
                )
                try:
                    self.check(target, controller)
                except ValueError as err:
                    # The same rejection preflight would have shown.
                    raise _validation_error(err) from err
            if self.live_links is not None:
                await self.live_links.execute(controller, command)
            else:
                await command(controller)

        return run


@dataclass(frozen=True, slots=True)
class _CheckedReceiverGeneration:
    value: int


def _ready_connection_generation(child: BedChild) -> int | None:
    receiver = child.inner if isinstance(child, SingleAddressSideCoordinator) else child
    return receiver.ready_connection_generation


class _LiveCommandChecks:
    """Keep live option checks valid until each physical receiver starts writing."""

    def __init__(
        self, targets: Sequence[tuple[BedTarget, str]], action: str | Callable[[BedController], bool],
        validate: Callable[[BedChild, BedController], object],
        *,
        sequential_error: str = "live_capabilities_sequential",
        linked_receivers: Collection[BedChild] = (),
        validate_selection: Callable[[], None] | None = None,
        on_submission: Callable[[bool], None] | None = None,
    ) -> None:
        self.action = action
        self.validate = validate
        self.sequential_error = sequential_error
        self.linked_receivers = frozenset(linked_receivers)
        self.validate_selection = validate_selection
        self.on_submission = on_submission
        self.pending: dict[BedChild, tuple[BedController, object]] = {}
        self.prerequisites: dict[BedController, Callable[[], None]] = {}
        self.shared_pairs: dict[BedChild, BedTarget] = {}
        by_parent: dict[PairedBedCoordinator, set[BedChild]] = {}
        for parent, side in targets:
            if isinstance(parent, PairedBedCoordinator):
                by_parent.setdefault(parent, set()).update(_command_targets(parent, side))
        for parent, group in by_parent.items():
            if len(group) > 1 and len({child.operation_identity for child in group}) > 1:
                self.shared_pairs.update((child, parent) for child in group)
        for child in self.shared_pairs:
            if self.requires_receiver(child):
                self._require_retainable(child)

    def requires_live(self, controller: BedController | None) -> bool:
        if not isinstance(controller, BedController):
            return False
        if isinstance(self.action, str):
            return controller.command_capabilities_require_live(self.action) is True
        return self.action(controller)

    def requires_receiver(self, child: BedChild) -> bool:
        return child in self.linked_receivers or self.requires_live(child.capability_controller)

    def _require_retainable(self, child: BedChild) -> None:
        if (parent := self.shared_pairs.get(child)) is not None and _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL:
            raise invalid(self.sequential_error)

    def record(self, child: BedChild, controller: BedController) -> None:
        if child in self.linked_receivers or self.requires_live(controller):
            self._require_retainable(child)
            if self.requires_live(controller):
                session = controller.command_capability_session
                if session is None:
                    raise _bed_changed()
            else:
                # Static peers are checked on a ready link, even though they
                # do not use its notifications to decide which slots exist.
                generation = _ready_connection_generation(child)
                if generation is None or child.controller is not controller:
                    raise _bed_changed()
                session = _CheckedReceiverGeneration(generation)
            self.pending[child] = (controller, session)

    def require_current(self) -> None:
        if self.validate_selection is not None:
            self.validate_selection()
        for child, (controller, session) in self.pending.items():
            self._require_retainable(child)
            if child.controller is not controller or not child.is_connected:
                raise _bed_changed()
            if isinstance(session, _CheckedReceiverGeneration):
                if _ready_connection_generation(child) != session.value:
                    raise _bed_changed()
            elif controller.command_capability_session is not session:
                raise _bed_changed()
            try:
                with controller_side_scope(child):
                    self.validate(child, controller)
                    if (check := self.prerequisites.get(controller)) is not None:
                        check()
            except ValueError as err:
                raise _validation_error(err) from err

    def require_writer(self, controller: BedController) -> None:
        if self.requires_live(controller) and not any(
            active is controller for active, _session in self.pending.values()
        ):
            raise _bed_changed()

    def finished(self, controller: BedController) -> None:
        for child, (active, _session) in tuple(self.pending.items()):
            if active is controller:
                del self.pending[child]

    async def execute(
        self, controller: BedController,
        command: Callable[[BedController], Awaitable[None]],
    ) -> None:
        self.require_current()
        self.require_writer(controller)
        if self.pending or self.validate_selection is not None:
            def admit() -> None:
                self.require_current()
                self.prerequisites.pop(controller, None)

            with check_first_frame(admit, on_submission=self.on_submission):
                await command(controller)
        else:
            await command(controller)
        self.finished(controller)


def _memory_command_checks(
    targets: Sequence[tuple[BedTarget, str]], validate: Callable[[BedChild, BedController], object],
    *,
    slot: int,
    saving: bool = False,
    linked: Collection[BedChild] = (),
    validate_selection: Callable[[], None] | None = None,
) -> _LiveCommandChecks:
    """Prepare both physical receivers when either slot depends on a live report."""
    def requires_live(controller: BedController) -> bool:
        return controller.memory_slot_requires_live(slot, saving=saving) is True

    linked_receivers = set(linked)
    for parent, side in targets:
        group = _command_targets(parent, side)
        if len({child.operation_identity for child in group}) > 1 and any(
            (controller := child.capability_controller) is not None
            and requires_live(controller)
            for child in group
        ):
            linked_receivers.update(group)
    return _LiveCommandChecks(
        targets, requires_live, validate, linked_receivers=linked_receivers, validate_selection=validate_selection,
    )


def _bed_changed() -> ServiceValidationError:
    return invalid("bed_changed")


def _pair_mode(parent: BedTarget) -> str | None:
    return parent.connection_mode if isinstance(parent, PairedBedCoordinator) else None


@dataclass(frozen=True, slots=True)
class _ConcurrentHold:
    parent: PairedBedCoordinator
    side: str
    child: AdjustableBedCoordinator
    admission: _CommandAdmission
    hold: PairedHoldAdmission


@dataclass(frozen=True, slots=True)
class _OutgoingHolds:
    """Capture the Softide holds whose cleanup must finish before a replacement moves."""

    sequential: list[tuple[PairedBedCoordinator, str, _CommandAdmission, SequentialCycle]]
    direct: list[tuple[AdjustableBedCoordinator, CommandHandle]]
    concurrent: list[_ConcurrentHold]
    groups: tuple[ConcurrentHoldGroup, ...]

    @classmethod
    def capture(
        cls,
        targets: Sequence[tuple[BedTarget, str]],
        admissions: Iterable[tuple[tuple[BedTarget, str], _CommandAdmission]],
    ) -> _OutgoingHolds:
        # Keep the cycles even when another receiver needs a connection to
        # discover its capabilities. An outgoing hold can settle during preflight.
        paired_admissions = tuple(admissions)
        groups = {
            group: (parent, admission)
            for (parent, side), admission in paired_admissions
            if isinstance(parent, PairedBedCoordinator)
            for target_side, _ in parent.targets_for(side)
            if target_side in admission.expected_stop_epochs
            for group in parent.concurrent_hold_groups(target_side)
        }
        # Selecting either side of an outgoing Both replaces that whole admission.
        concurrent = [
            _ConcurrentHold(parent, side, child, admission, hold)
            for group, (parent, admission) in groups.items()
            for side, (child, hold) in group.members.items()
        ]
        tracked_handles = {id(outgoing.hold.handle) for outgoing in concurrent}
        return cls(
            [
                (parent, side, admission, cycle)
                for (parent, side), admission in paired_admissions
                if isinstance(parent, PairedBedCoordinator)
                and _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL
                and side in admission.expected_stop_epochs
                for cycle in parent.sequential_hold_cycles(side)
            ],
            [
                (child, active)
                for parent, side in targets
                if _pair_mode(parent) != PAIR_CONNECTION_MODE_SEQUENTIAL
                for child in _command_targets(parent, side)
                if isinstance(child, AdjustableBedCoordinator) and child.bed_type == BED_TYPE_SOFTIDE
                for active in child.command_scheduler.held_commands()
                if id(active) not in tracked_handles
            ],
            concurrent,
            tuple(groups),
        )

    def __bool__(self) -> bool:
        return bool(self.sequential or self.direct or self.concurrent)

    @staticmethod
    def _require_session(child: BedChild, context: CommandContext, side: str | None = None) -> BedController:
        controller = child.controller
        if controller is None or controller.command_capability_session is None:
            raise _bed_changed()
        if context.hold_session_is_current is None or not context.hold_session_is_current():
            error = BedNotConnectedError("bed_stop_unconfirmed")
            if side is not None:
                raise PairedSideError("hold control", {side: error})
            raise error
        return controller

    @staticmethod
    def _require_release_result(result: BaseException | None) -> None:
        if isinstance(result, asyncio.CancelledError):
            raise invalid("action_stopped")
        if result is not None:
            raise result

    def _handles(self) -> list[tuple[AdjustableBedCoordinator, CommandHandle]]:
        return self.direct + [
            (outgoing.child, handle)
            for outgoing in self.concurrent
            if (handle := outgoing.hold.handle) is not None
        ]

    def _check_direct(self) -> None:
        for group in self.groups:
            if group.committed and group.finished.done():
                self._require_release_result(group.finished.result())
        for outgoing in self.concurrent:
            if (cycle := outgoing.hold.sequential_cycle) is not None and cycle.finished.done():
                self._require_release_result(cycle.finished.result())
        for child, outgoing in self._handles():
            if outgoing.future.cancelled():
                raise invalid("action_stopped")
            if outgoing.future.done():
                # Requests that failed while preparing the link owned no release.
                if outgoing.context.hold_session_is_current is not None:
                    outgoing.future.result()
            elif outgoing.context.hold_session_is_current is not None:
                self._require_session(child, outgoing.context)

    async def release_sequential(
        self,
        require_admission: Callable[[], None],
        validate: Callable[[BedChild, BedController], None],
    ) -> None:
        if not self.sequential:
            return
        require_admission()
        self._check_direct()
        for parent, side, _, cycle in self.sequential:
            if cycle.finished.done():
                self._require_release_result(cycle.finished.result())
                continue
            child = parent.children[side]
            if (
                parent.sequential_cycle is cycle
                and isinstance(child, AdjustableBedCoordinator)
                and (active := child.command_scheduler.active) is not None
                and active.context.hold_lane_cancel is cycle.replaced
                and not active.future.done() and active.context.hold_session_is_current is not None
            ):
                controller = self._require_session(child, active.context, side)
                try:
                    with controller_side_scope(child):
                        validate(child, controller)
                except ValueError as err:
                    raise _validation_error(err) from err
        for parent, side, admission, cycle in self.sequential:
            if not cycle.finished.done():
                parent.cancel_sequential_hold_for_replacement(
                    cycle, side, admission.resources,
                    expected_generations=admission.expected_pair_generations,
                    expected_stop_epochs=admission.expected_stop_epochs,
                )
        await asyncio.wait([cycle.finished for _, _, _, cycle in self.sequential])
        require_admission()
        for _, _, _, cycle in self.sequential:
            self._require_release_result(cycle.finished.result())

    async def release_direct(self, require_admission: Callable[[], None]) -> None:
        if not self.direct and not self.concurrent:
            return
        require_admission()
        self._check_direct()
        handles = self._handles()
        cycles = []
        for outgoing in self.concurrent:
            outgoing.hold.replaced = True
            if (cycle := outgoing.hold.sequential_cycle) is not None and not cycle.finished.done():
                outgoing.parent.cancel_sequential_hold_for_replacement(
                    cycle, outgoing.side, outgoing.admission.resources,
                    expected_generations=outgoing.admission.expected_pair_generations,
                    expected_stop_epochs=outgoing.admission.expected_stop_epochs,
                )
                cycles.append(cycle.finished)
        for child, active in handles:
            child.command_scheduler.replace_hold(active)
        # Prepared reservations can be retired before the pair reaches commit.
        # After commit, pair-level STOP cleanup can outlive the child handles.
        pending = [
            *(active.future for _, active in handles),
            *cycles,
            *(group.finished for group in self.groups if group.committed),
        ]
        if pending:
            await asyncio.wait(pending)
        # A failed group STOP also advances the peer's stop epoch. Report
        # the side that failed before checking for unrelated replacements.
        self._check_direct()
        require_admission()


def _softide_hold_intent(children: Collection[BedChild]) -> contextlib.AbstractContextManager[None]:
    schedulers = [
        child.command_scheduler for child in children
        if isinstance(child, AdjustableBedCoordinator) and child.bed_type == BED_TYPE_SOFTIDE
    ]
    return held_movement_intent(schedulers) if schedulers else contextlib.nullcontext()


def _child_side(parent: BedTarget, side: str, child: BedChild) -> str:
    """Return the side that runs ``child`` on its own."""
    if not isinstance(parent, PairedBedCoordinator):
        return side
    return next(name for name, item in parent.children.items() if item is child)


def _stop_marks(
    targets: Sequence[tuple[BedTarget, str]], children: Sequence[Sequence[BedChild]]
) -> tuple[int, ...]:
    """Counters that only a STOP advances, for every selected side.

    Commands preempting each other never move them, so a call can tell a
    user's STOP apart from its own earlier steps.
    """
    marks: list[int] = []
    for (parent, side), group in zip(targets, children, strict=True):
        if isinstance(parent, PairedBedCoordinator):
            sides = (SIDE_LEFT, SIDE_RIGHT) if side == SIDE_BOTH else (side,)
            marks.extend(parent.stop_count(name) for name in sides)
            marks.extend(child.stop_epoch for child in group)
        else:
            marks.append(parent.stop_epoch)
    return tuple(marks)


@dataclass(frozen=True, slots=True)
class _Selection:
    """The physical sides a call selected, captured before its first await."""

    targets: tuple[tuple[BedTarget, str], ...]
    children: tuple[tuple[BedChild, ...], ...]
    modes: tuple[str | None, ...]
    stops: tuple[int, ...]
    primary_feature: str | None = None
    check_batch: Callable[[], None] | None = None
    app_targets: tuple[tuple[BedChild, str], ...] = ()

    @classmethod
    def capture(
        cls, targets: Sequence[tuple[BedTarget, str]], *, primary_feature: str | None = None,
        confirm_target: bool = False,
    ) -> _Selection:
        children = tuple(tuple(_command_targets(parent, side)) for parent, side in targets)
        # A receiver can address two sides through one unchanged Save button.
        app_targets = tuple(
            (child, target) for group in children for child in group
            if isinstance(controller := child.capability_controller, BedController)
            and (target := controller.memory_confirmation_target) is not None
        ) if confirm_target else ()
        return cls(
            tuple(targets),
            children,
            tuple(_pair_mode(parent) for parent, _ in targets),
            _stop_marks(targets, children),
            primary_feature,
            app_targets=app_targets,
        )

    def stopped(self) -> bool:
        """Return whether a STOP reached any selected side since the capture."""
        return _stop_marks(self.targets, self.children) != self.stops

    def require_running(self) -> None:
        if self.stopped():
            raise invalid("action_stopped")
        for child, target in self.app_targets:
            controller = child.capability_controller
            if controller is None or controller.memory_confirmation_target != target:
                raise _bed_changed()
        if self.check_batch is not None:
            self.check_batch()

    def require_unchanged(self, call: ServiceCall, *, check_mode: bool = True) -> None:
        """Refuse changed targets. Read-only queries can allow a topology fallback."""
        try:
            current = _call_targets(call)
            if self.primary_feature is not None:
                current = _primary_app_targets(current, self.primary_feature)
        except ServiceValidationError as err:
            raise _bed_changed() from err
        self.require_targets(current, check_mode=check_mode)

    def require_targets(
        self, current: Sequence[tuple[BedTarget, str]], *, check_mode: bool = True,
    ) -> None:
        """Confirm the destination sides and topology still match the original selection."""
        try:
            children = [tuple(_command_targets(parent, side)) for parent, side in current]
        except ServiceValidationError as err:
            raise _bed_changed() from err
        same = (
            len(current) == len(self.targets)
            and all(
                parent is old_parent and side == old_side
                for (parent, side), (old_parent, old_side) in zip(
                    current, self.targets, strict=True
                )
            )
            and all(
                len(group) == len(old)
                and all(child is old_child for child, old_child in zip(group, old, strict=True))
                for group, old in zip(children, self.children, strict=True)
            )
            and (not check_mode or tuple(_pair_mode(parent) for parent, _ in current) == self.modes)
        )
        if not same:
            raise _bed_changed()


@contextlib.asynccontextmanager
async def _defer_target_capability_reloads(
    targets: Sequence[tuple[BedTarget, str]],
) -> AsyncGenerator[None]:
    """Keep the selected runtimes, including both sides of a pair, through a service."""
    receivers: dict[int, AdjustableBedCoordinator] = {}
    for parent, side in targets:
        children = parent.children.values() if isinstance(parent, PairedBedCoordinator) else _command_targets(parent, side)
        for child in children:
            receiver = child.inner if isinstance(child, SingleAddressSideCoordinator) else child
            if isinstance(receiver, AdjustableBedCoordinator):
                receivers[id(receiver)] = receiver
    async with contextlib.AsyncExitStack() as transaction:
        for receiver in receivers.values():
            await transaction.enter_async_context(receiver.async_defer_capability_reload())
        yield


async def _release_preflighted(preflighted: PreflightedSides) -> None:
    """Give every bed/side connected during a failed pre-flight a normal idle
    disconnect, so a validation abort doesn't leave a BLE link open with no
    idle timer (the command finalizer that would reset it never ran). Applies
    to single beds too, not just paired sides - both reconnect with
    reset_timer=False during validation."""
    for _coordinator, target in preflighted:
        if target.is_connected:
            with contextlib.suppress(Exception):
                await target.async_ensure_connected(reset_timer=True)


def _operation_marks(
    preflighted: PreflightedSides,
) -> list[tuple[AdjustableBedCoordinator, int]]:
    """Each preflight bed's link with its operation count, taken before the writes."""
    links = (
        target.inner if isinstance(target, SingleAddressSideCoordinator) else target
        for _, target in preflighted
    )
    return [(link, link.command_scheduler.operation_generation) for link in links]


def _resume_unwritten(marks: list[tuple[AdjustableBedCoordinator, int]]) -> None:
    """Start the idle timer again on a preflight link whose write never ran.

    A write skipped, for example after STOP, leaves the link with no timer.
    Any operation that did run on the bed started its own timer, and a newer
    batch may have paused it since, so such a bed is left alone.
    """
    for target, generation in marks:
        if target.command_scheduler.operation_generation == generation:
            target.resume_disconnect_timer()


@contextlib.asynccontextmanager
async def _side_validation(
    parent: BedTarget,
    coordinator: BedChild,
    preflighted: PreflightedSides,
) -> AsyncGenerator[BedController]:
    """Yield one side's validation controller, bound to that side.

    Release a bed reconnected for a per-motor service if validation fails.
    _get_controller_for_service reconnects with reset_timer=False; without
    this an invalid set_position/timed_move would leave the BLE link open
    with no idle timer (the preset preflight path already guards this way)."""
    try:
        controller = await _validation_controller(parent, coordinator, preflighted)
        with controller_side_scope(coordinator):
            yield controller
    except ServiceValidationError:
        if coordinator.is_connected:
            with contextlib.suppress(Exception):
                await coordinator.async_ensure_connected(reset_timer=True)
        raise


def _plan_key(target: BedChild) -> int:
    """Stable per-side key for a validated plan (a proxy shares its child's identity)."""
    return target.operation_identity


def _timed_move_resource(target: BedChild, motor: str) -> str:
    """Read the selected motor's existing scheduler resource without awaiting."""
    controller = target.capability_controller
    if controller is not None:
        with controller_side_scope(target):
            spec = next(
                (item for item in controller.motor_control_specs if item.key == motor),
                None,
            )
        if spec is not None:
            return spec.scheduler_resource or f"motor:{spec.position_key or spec.key}"
        if isinstance(controller, BedController) and (resource := controller.pending_motor_resource(motor)):
            return resource
    return f"motor:{motor}"


def _held_control_resource(target: BedChild, control: str) -> str | None:
    """The motor a held control moves, where a motor on one side replaces the other side's."""
    if not isinstance(target, SingleAddressSideCoordinator):
        return None
    controller = target.capability_controller
    if controller is None or controller.sides_share_motor_timer is not True:
        return None
    return next(
        (
            spec.scheduler_resource or f"motor:{spec.position_key or spec.key}"
            for spec in controller.motor_control_specs
            if spec.hold is not None
            and control in (spec.hold.up_control, spec.hold.down_control)
        ),
        None,
    )


def _capture_hold_admissions(
    targets: list[tuple[BedTarget, str]], control: str
) -> list[_CommandAdmission]:
    """Capture each target under the resource its hold then runs on, or it looks overtaken."""
    admissions: list[_CommandAdmission] = []
    for coordinator, side in targets:
        admission = _capture_command_admission(
            coordinator,
            side,
            {
                _held_control_resource(target, control) or "*"
                for target in _command_targets(coordinator, side)
            },
        )
        if isinstance(coordinator, AdjustableBedCoordinator) and (
            len(targets) > 1 or coordinator.bed_type == BED_TYPE_SOFTIDE
        ):
            admission = dataclasses.replace(
                admission,
                expected_replacement_generation=coordinator.command_replacement_generation(
                    admission.resources
                ),
            )
        admissions.append(admission)
    return admissions


def _require_preset_slot(target: BedChild, controller: BedController, preset: int) -> None:
    """Reject a memory preset beyond the controller's slot count."""
    slot_count = controller.memory_slot_count
    if preset > slot_count:
        raise invalid("invalid_preset_number", device_name=target.name, max_preset=str(slot_count), requested_preset=str(preset))


async def handle_goto_preset(call: ServiceCall) -> None:
    """Handle goto_preset service call with sided all-target preflight."""
    from .beds.limoss.remote_services import (
        _limoss_remote_reload_transaction,
        _preflight_live_limoss_remote,
    )

    hass = call.hass
    preset = call.data[ATTR_PRESET]
    device_ids = call.data.get(CONF_DEVICE_ID, [])
    explicit_side = call.data.get(ATTR_SIDE)
    duration = call.data.get(ATTR_DURATION)
    # None keeps each controller's own recall gesture.
    hold_ms = None if duration is None else int(duration * 1000)

    _LOGGER.info(
        "Service goto_preset called: preset=%d, hold_ms=%s (side=%s)",
        preset,
        hold_ms,
        explicit_side,
    )

    targets, missing = _resolve_sided_targets(hass, device_ids, explicit_side)
    if missing:
        raise _missing_device_error(missing[0])

    targets = _primary_app_targets(targets)

    def check(target: BedChild, controller: BedController) -> None:
        if not controller.supports_memory_presets:
            raise invalid("memory_presets_not_supported", device_name=target.name)
        _require_preset_slot(target, controller, preset)
        if hold_ms is not None and not controller.supports_memory_recall_duration(preset):
            raise invalid("preset_duration_not_supported", device_name=target.name)
        try:
            controller.validate_memory_recall(preset)
        except ValueError as error:
            raise rejected(error) from error

    async def recall(controller: BedController) -> None:
        if hold_ms is None:
            await controller.preset_memory(preset)
        else:
            await controller.recall_memory(preset, hold_ms=hold_ms)

    admissions = [_capture_command_admission(coordinator, side) for coordinator, side in targets]
    async with _limoss_remote_reload_transaction(targets):
        await _preflight_live_limoss_remote(
            targets, lambda ctrl: ctrl.validate_memory_recall(preset)
        )
        # Validate the preset on EVERY targeted side before moving any bed, so a
        # multi-target call never half-executes.
        links = _memory_command_checks(targets, check, slot=preset)
        live = _LiveCheck(check, links)
        preflighted = await _preflight_each(
            targets, live.preflight, require_live=links.requires_live, retain_sequential_link=links.requires_live,
            linked_receivers=links.linked_receivers,
        )
        command = invalidate_on_command(hass, live.command(targets, recall))
        # Every target validated - now move them. If one bed's command fails,
        # release the still-connected preflighted beds that never ran (and so
        # never reset their idle timer) before propagating.
        try:
            links.require_current()
        except BaseException:
            await _release_preflighted(preflighted)
            raise
        await _execute_preflighted(
            targets, preflighted, command, cancel_running=True, resource=None, admissions=admissions,
        )


async def handle_save_preset(call: ServiceCall) -> None:
    """Handle save_preset service call with sided all-target preflight."""
    hass = call.hass
    preset = call.data[ATTR_PRESET]
    confirmed = call.data.get("confirmed") is True
    device_ids = call.data.get(CONF_DEVICE_ID, [])
    explicit_side = call.data.get(ATTR_SIDE)

    _LOGGER.info("Service save_preset called: preset=%d (side=%s)", preset, explicit_side)

    targets, missing = _resolve_sided_targets(hass, device_ids, explicit_side)
    if missing:
        raise _missing_device_error(missing[0])
    await async_save_preset(targets, preset, confirmed=confirmed, call=call)


def solace_save_can_reroute(child: BedChild) -> bool:
    """Could this receiver switch to a confirmation-only profile on reconnect?"""
    return child.bed_type == BED_TYPE_SOLACE and child.entry.data.get(CONF_PROTOCOL_VARIANT) in (
        None, "auto", SOLACE_VARIANT_HOMEKOBO,
    )


async def _check_sequential_solace_save(
    child: AdjustableBedCoordinator, preset: int, *, confirmed: bool,
) -> None:
    """Check the peer's advertised route without disconnecting the active side.

    Opening the peer just for preflight clears the active side's selected-slot
    report, which changes a Clear into a Save. The actual writer is checked too.
    """
    data = child.entry.data
    device = (await select_adapter(child.hass, child.address, data.get(CONF_PREFERRED_ADAPTER))).device
    if device is None:
        raise invalid("bed_unavailable", device_name=child.name)
    route = resolve_solace_profile(
        device.name or child.ble_device_name,
        homekobo=data.get(CONF_PROTOCOL_VARIANT) == SOLACE_VARIANT_HOMEKOBO,
    )
    if route.key == "motion_flex":
        raise invalid("live_capabilities_sequential" if confirmed else "button_confirmation_required")
    if not route.presets or preset > route.memory_slots:
        raise invalid("option_unavailable")


@contextlib.asynccontextmanager
async def _hold_save_connections(
    targets: Sequence[tuple[BedTarget, str]],
) -> AsyncGenerator[set[BedChild]]:
    """Keep checked links through the last save, even when another operation finishes."""
    # Sequential pairs switch under their own one-link guard.
    retained = {
        child for parent, side in targets if _pair_mode(parent) != PAIR_CONNECTION_MODE_SEQUENTIAL
        for child in _command_targets(parent, side)
    }
    with contextlib.ExitStack() as held:
        for child in retained:
            held.enter_context(child.hold_command_connection())
        yield retained


async def async_save_preset(
    targets: list[tuple[BedTarget, str]],
    preset: int,
    *,
    confirmed: bool,
    call: ServiceCall | None = None,
    button_selection: _Selection | None = None,
) -> None:
    """Preflight and save a standard slot for actions and combined buttons."""
    from .beds.limoss.remote_services import (
        _limoss_remote_reload_transaction,
        _preflight_live_limoss_remote,
    )

    targets = _primary_app_targets(targets)
    admissions = [_capture_command_admission(coordinator, side) for coordinator, side in targets]
    selection = button_selection or _Selection.capture(
        targets, primary_feature="favorites", confirm_target=confirmed,
    )
    multi_receiver = len({child.operation_identity for group in selection.children for child in group}) > 1

    def may_save_motionflex(child: BedChild) -> bool:
        return solace_save_can_reroute(child) or (
            child.bed_type == BED_TYPE_SOLACE
            and child.entry.data.get(CONF_PROTOCOL_VARIANT) == SOLACE_VARIANT_MOTION_FLEX
        )

    target_groups = tuple(zip(targets, selection.children, strict=True))
    # A cached Common route can become MotionFlex as soon as it reconnects.
    routed = {
        child for _, group in target_groups
        for child in group if multi_receiver and solace_save_can_reroute(child)
    }
    # One side selected alongside another bed can retain its own live link.
    linked = {
        child for (parent, _), group in target_groups
        if len(group) == 1 or _pair_mode(parent) != PAIR_CONNECTION_MODE_SEQUENTIAL
        for child in group if child in routed
    }
    # Take the one-link lane for the first writer before checking the peer.
    # The peer may advertise its new name only after the old link closes.
    first_writers = {
        group[0] for _, group in target_groups
        if any(child in routed and child not in linked for child in group[1:])
    }
    # A confirmed action needs the same reachability check as a button batch.
    # Sequential links cannot be held together. Solace checks its peer's route
    # separately so switching sides does not discard the selected-slot report.
    probe: set[BedChild] = set()
    motionflex = False
    batch = confirmed and multi_receiver and button_selection is None
    for (parent, _), group in target_groups:
        mode = _pair_mode(parent)
        if any(may_save_motionflex(child) for child in group):
            motionflex = True
            if (
                confirmed and mode == PAIR_CONNECTION_MODE_CONCURRENT
                and len({child.operation_identity for child in group}) > 1
            ):
                linked.update(group)
        elif batch and mode == PAIR_CONNECTION_MODE_SEQUENTIAL:
            probe.update(group)
        elif batch:
            linked.update(group)
    guard_selection = button_selection is not None or bool(selection.app_targets) or batch or motionflex and (
        multi_receiver or confirmed and any(isinstance(parent, PairedBedCoordinator) for parent, _ in targets)
    )

    def check_selection() -> None:
        selection.require_running()
        if call is not None:
            selection.require_unchanged(call)
        elif button_selection is not None:
            selection.require_targets(targets)

    def check(target: BedChild, controller: BedController) -> None:
        if not controller.supports_memory_programming:
            raise invalid("memory_programming_not_supported", device_name=target.name)
        _require_preset_slot(target, controller, preset)
        if not controller.is_memory_slot_programmable(preset):
            raise invalid("feature_not_supported", device_name=target.name, feature=f"Memory {preset}")
        if controller.memory_programming_requires_confirmation is True and not confirmed:
            raise invalid("button_confirmation_required")
        controller.validate_memory_programming(preset)

    def validate_remote_slot(controller: LimossRemoteController) -> None:
        if (
            not controller.supports_memory_programming
            or not 1 <= preset <= controller.memory_slot_count
        ):
            raise ValueError("This remote cannot save to that memory position. Choose another position")

    if button_selection is not None:
        check_selection()
    # Learning a new name can reload a pair and advance its STOP epoch
    # while another selected bed still needs its write.
    async with (
        _limoss_remote_reload_transaction(targets),
        _defer_target_capability_reloads(targets) if guard_selection else contextlib.nullcontext(),
        _hold_save_connections(targets) if batch else contextlib.nullcontext(),
    ):
        await _preflight_live_limoss_remote(targets, validate_remote_slot)

        # Validate that every targeted side can program this slot before
        # programming any, so a multi-target call never half-executes.
        links = _memory_command_checks(
            targets, check, slot=preset, saving=True, linked=linked,
            validate_selection=check_selection if guard_selection else None,
        )
        live = _LiveCheck(check, links)

        async def check_peer_route(target: BedChild) -> bool:
            if (
                target in routed and target not in linked and target not in first_writers
                and isinstance(target, AdjustableBedCoordinator) and not target.is_connected
            ):
                await _check_sequential_solace_save(target, preset, confirmed=confirmed)
                return True
            return False

        async def preflight(target: BedChild, controller: BedController) -> None:
            await check_peer_route(target)
            live.preflight(target, controller)
            if controller.command_capabilities_require_live("memory_save") is True and (
                check_slot := await controller.prepare_memory_programming(preset)
            ) is not None:
                links.prerequisites[controller] = check_slot

        preflighted = await _preflight_each(
            targets, preflight, require_live=links.requires_live, retain_sequential_link=lambda _: True,
            linked_receivers=links.linked_receivers | first_writers | probe,
            check_uncached=check_peer_route,
            admit_retained_link=check_selection if guard_selection else None,
        )

        async def save(controller: BedController) -> None:
            if confirmed and controller.memory_programming_requires_confirmation is True:
                await controller.program_memory_confirmed(preset)
            else:
                await controller.program_memory(preset)

        # A Stop during ordinary save_preset preflight cancels the whole call
        # without starting a writer. Save-or-clear and button calls report it.
        if batch and not motionflex and selection.stopped():
            _resume_unwritten(_operation_marks(preflighted))
            return
        program = live.command(targets, save)
        # Every target validated - now program them. Release any
        # still-connected preflighted bed that never ran if one fails.
        try:
            links.require_current()
        except BaseException:
            await _release_preflighted(preflighted)
            raise
        await _execute_preflighted(
            targets, preflighted, program, resource=None, admissions=admissions, translate_side_errors=True,
        )


async def _prepare_linked_motor(pair: PairedBedCoordinator, links: _LiveCommandChecks) -> None:
    """Connect and check each receiver while the pair owns both reserved lanes."""
    async def prepare(child: BedChild) -> None:
        if not await child.async_ensure_connected(reset_timer=False) or (controller := child.controller) is None:
            raise invalid("bed_unavailable", device_name=child.name)
        if controller.requires_connection_reset:
            raise _bed_changed()
        with controller_side_scope(child):
            links.validate(child, controller)
            links.record(child, controller)

    children = pair.targets_for(SIDE_BOTH)
    outcomes = await asyncio.gather(*(prepare(child) for _, child in children), return_exceptions=True)
    errors = {
        side: result for (side, _), result in zip(children, outcomes, strict=True)
        if isinstance(result, BaseException)
    }
    if len(errors) == 1:
        raise next(iter(errors.values()))
    if errors:
        raise PairedSideError("motor readiness", errors)
    links.require_current()


async def async_press_paired_motor(
    pair: PairedBedCoordinator, motor: str, direction: str, resource: str,
    press: Callable[[BedController], Coroutine[Any, Any, None]],
) -> None:
    """Admit a model-gated Both press only while every checked receiver is current."""
    targets: list[tuple[BedTarget, str]] = [(pair, SIDE_BOTH)]
    admission = _capture_command_admission(pair, SIDE_BOTH, (resource,))

    def check(target: BedChild, controller: BedController) -> None:
        if not controller.normal_controls_available or not any(
            spec.key == motor
            and (direction == "up" or not spec.opens_only)
            and (spec.available_fn is None or spec.available_fn(controller))
            for spec in controller.shown_motor_control_specs
        ):
            raise invalid("feature_not_supported", device_name=target.name, feature=motor)
        controller.validate_live_motor()

    children = {child for _, child in pair.targets_for(SIDE_BOTH)}
    if len(children) == 1:
        child = next(iter(children))

        async def move_one(controller: BedController) -> None:
            check(child, controller)
            with check_first_frame(lambda: check(child, controller)):
                await press(controller)

        await _execute_sided_translated(pair, SIDE_BOTH, move_one, resource=resource, admission=admission)
        return
    if isinstance(pair, SingleAddressPairedCoordinator):
        raise invalid("single_command_target_required")

    links = _LiveCommandChecks(targets, lambda _controller: True, check)

    async def move(child: BedChild) -> None:
        async def checked(controller: BedController) -> None:
            await links.execute(controller, press)

        await child.async_execute_controller_command(checked, resource=resource)

    with command_target_scope(admission.command_targets):
        await pair.async_run_child_operation(
            "motor press", move, resource=resource,
            expected_pair_generations=admission.expected_pair_generations,
            expected_stop_epochs=admission.expected_stop_epochs,
            prepare_linked=partial(_prepare_linked_motor, pair, links),
        )


@contextlib.asynccontextmanager
async def async_confirmed_save_batch(
    selections: Sequence[_Selection],
) -> AsyncGenerator[Callable[[], None] | None]:
    """Reach each selected receiver before letting any button overwrite a position."""
    targets = [target for selection in selections for target in selection.targets]
    receivers = {child for selection in selections for group in selection.children for child in group}
    if len({child.operation_identity for child in receivers}) < 2:
        yield None
        return

    def check_selection() -> None:
        for selection in selections:
            selection.require_running()
            selection.require_targets(selection.targets)

    check_selection()
    async with _hold_save_connections(targets) as retained:
        links = _LiveCommandChecks(
            targets, lambda _: False, lambda _child, _controller: None,
            linked_receivers=retained, validate_selection=check_selection,
        )
        preflighted = await _preflight_each(
            targets, links.record, inspection=True, linked_receivers=receivers,
            admit_retained_link=check_selection, use_ready_link=True,
        )
        # A ready sequential side can have its timer paused without a hold.
        marks = _operation_marks([item for item in preflighted if item[1] not in retained])
        try:
            links.require_current()
            yield links.require_current
        finally:
            _resume_unwritten(marks)


async def async_press_prepared_buttons(
    actions: Sequence[tuple[BedTarget, str, ControllerButtonSpec]],
    selections: Sequence[_Selection],
) -> None:
    """Admit child-button saves as one selection before sending any setting frame."""
    targets = [(parent, side) for parent, side, _ in actions]
    if any(selection.targets != (target,) for selection, target in zip(selections, targets, strict=True)):
        raise _bed_changed()

    def require_running() -> None:
        for selection in selections:
            selection.require_running()

    require_running()
    children = [selection.children[0][0] for selection in selections]
    if len({child.operation_identity for child in children}) != len(children):
        raise invalid("confirmed_live_button_targets")
    requested = dict(zip(children, (spec for _, _, spec in actions), strict=True))
    admissions = [_capture_command_admission(parent, side) for parent, side in targets]
    ready: dict[BedController, ControllerButtonSpec] = {}

    def check(child: BedChild, controller: BedController) -> ControllerButtonSpec:
        spec = requested[child]
        for active in controller.controller_button_specs:
            if (
                active.key == spec.key and active.requires_confirmation
                and active.confirmation_key == spec.confirmation_key
                and active.prepare_combined_fn is not None
                and controller.controller_button_available(active.key)
            ):
                controller.validate_button_press(active.key)
                return active
        raise invalid("not_supported_by_bed", feature=spec.name)

    links = _LiveCommandChecks(
        targets, lambda _: True, check, validate_selection=require_running,
    )

    async def preflight(child: BedChild, controller: BedController) -> None:
        spec = check(child, controller)
        assert spec.prepare_combined_fn is not None
        links.prerequisites[controller] = await spec.prepare_combined_fn(controller)
        links.record(child, controller)
        ready[controller] = spec

    preflighted = await _preflight_each(
        targets, preflight, require_live=links.requires_live, retain_sequential_link=links.requires_live,
    )

    async def press(controller: BedController) -> None:
        async def write(active: BedController) -> None:
            spec = ready[active]
            await (spec.confirmed_press_fn or spec.press_fn)(active)

        await links.execute(controller, write)

    await _execute_preflighted(
        targets, preflighted, press, resource=None, cancel_running=True,
        admissions=admissions, translate_side_errors=True,
    )


async def _cancel_held_button(entity: Entity, _call: ServiceCall) -> None:
    from .button import ControllerActionButton, PairedBedGestureReleaseButton

    if not isinstance(entity, (ControllerActionButton, PairedBedGestureReleaseButton)):
        raise invalid("held_cancel_unavailable")
    await entity.async_cancel_hold()


# Beds whose app has no Stop command: Stop can cancel what waits, nothing more. Some of
# their models have motors, and those can stop.
_NO_STOP_COMMAND: Final = {
    BED_TYPE_AI_MATTRESS: "ai_mattress_stop_unavailable",
    BED_TYPE_CISLEEP: "yzm_p1_stop_unavailable",
    BED_TYPE_YUNZHIMIAN: "yzm_p1_stop_unavailable",
    BED_TYPE_MINDCLOUD: "yzm_p1_stop_unavailable",
    "ibedflex": "ibedflex_stop_unavailable",
    "sleepyq": "sleepyq_stop_unavailable",
    "saatva_solaire": "solaire_stop_unavailable",
}


async def handle_stop_all(call: ServiceCall) -> None:
    """Handle stop_all service call."""
    hass = call.hass
    device_ids = call.data.get(CONF_DEVICE_ID, [])
    explicit_side = call.data.get(ATTR_SIDE)

    _LOGGER.info("Service stop_all called (side=%s)", explicit_side)

    owner = call.data.get(ATTR_HOLD_OWNER)

    # Attempt every valid STOP or release before surfacing target errors.
    problems: list[BaseException] = []
    targets, _missing = _resolve_sided_targets(
        hass, device_ids, explicit_side, problems=problems, exact_side=owner is not None
    )

    async def _stop_one(coordinator: BedTarget, side: str) -> None:
        if owner is not None:
            results = await asyncio.gather(
                *(
                    child.async_release_hold(
                        owner,
                        call.data[ATTR_HOLD_GENERATION],
                        cancelled=call.data.get(ATTR_HOLD_CANCELLED, False),
                    )
                    for child in _command_targets(coordinator, side)
                ),
                return_exceptions=True,
            )
            problems.extend(result for result in results if isinstance(result, BaseException))
            return

        try:
            _command_targets(coordinator, side)
        except ServiceValidationError as err:
            # A side this bed does not have stops the whole bed.
            problems.append(err)
            side = SIDE_BOTH
        if isinstance(coordinator, PairedBedCoordinator):
            await coordinator.async_stop_command(side=side)
        else:
            await coordinator.async_stop_command()
            controller = coordinator.capability_controller
            if (error := _NO_STOP_COMMAND.get(coordinator.bed_type)) is not None and (
                controller is None or not controller.supports_stop_all
            ):
                # The scheduler has cancelled queued work. No packet can stop a submitted target.
                raise invalid(error)

    results = await asyncio.gather(
        *(_stop_one(coordinator, side) for coordinator, side in targets),
        return_exceptions=True,
    )
    problems.extend(r for r in results if isinstance(r, BaseException))
    if problems:
        raise problems[0]


async def _set_position_plan(
    parent: BedTarget,
    coordinator: BedChild,
    preflighted: PreflightedSides,
    motor: str,
    position: float,
) -> dict[str, Any]:
    """Validate one physical side and return its seek configuration."""
    async with _side_validation(parent, coordinator, preflighted) as controller:
        if controller.position_validation_requires_connection is True:
            # Capability snapshots describe axes, but cannot validate live
            # locks or clearance. A sequential pair owns one child link here.
            plan: dict[str, Any] | None = None

            async def check(live: BedController) -> None:
                nonlocal plan
                await live.async_validate_linked_readiness()
                try:
                    plan = _position_config(coordinator, live, motor, position)
                except ValueError as error:
                    raise _validation_error(error) from error

            preflighted.append((parent, coordinator))
            await _execute_sided(
                parent, _child_side(parent, SIDE_BOTH, coordinator), check,
                cancel_running=False, skip_disconnect=True, resource="configuration",
            )
            if plan is None:
                raise _bed_changed()
            return plan
        return _position_config(coordinator, controller, motor, position)


def _position_config(
    coordinator: BedChild, controller: BedController, motor: str, position: float
) -> dict[str, Any]:
    """Check one motor target against ``controller`` and return its seek configuration."""
    # Bed type / motor count come from the coordinator's own entry (the
    # child's ChildEntryView for a paired-side target - children aren't in
    # hass.data, so don't scan it).
    entry = coordinator.entry
    bed_type = entry.data.get(CONF_BED_TYPE)
    motor_count = entry.data.get(CONF_MOTOR_COUNT, DEFAULT_MOTOR_COUNT)
    protocol_variant = entry.data.get(CONF_PROTOCOL_VARIANT)
    supports_direct_position_control = controller.supports_direct_position_control

    # Validate bed supports position feedback. Q-Plus's MX layout and an Okin
    # UUID receiver without the position characteristic report none; M1X12 and
    # the Elite app's control boxes without a target offer no slider.
    if (
        not bed_type_has_position_feedback(bed_type, protocol_variant)
        or (
            bed_type in (BED_TYPE_QPLUS_APP, BED_TYPE_OKIN_UUID, BED_TYPE_SUTA_INTRETECH)
            and not controller.supports_position_feedback
        )
        or (
            bed_type in (
                BED_TYPE_BEST_MATTRESS_POWER, BED_TYPE_MEMBERS_MARK,
                BED_TYPE_SLEEPYS_ELITE_APP, BED_TYPE_STARCODE_M1X12,
            )
            and not controller.position_number_specs
        )
    ) and not supports_direct_position_control:
        raise invalid("position_feedback_not_supported", device_name=coordinator.name)

    # Validate angle sensing is enabled
    if coordinator.disable_angle_sensing:
        raise invalid("angle_sensing_disabled", device_name=coordinator.name)

    # Define motor configurations.
    # Direct setters with percentage sliders (BOX25 and others) and
    # setters with their own native bounds target their position sliders.
    # For Keeson/Ergomotion: only head and feet are valid, they map to back/legs keys.
    # For standard beds: based on motor_count (2=back/legs, 3=+head, 4=+feet).
    specs = controller.position_number_specs
    # A percentage bed with no sliders (for example articulation disabled)
    # keeps an empty axis set rather than falling back to generic motors.
    percentage_targets = controller.reports_percentage_position is True or (
        bool(specs)
        and all(spec.native_unit_of_measurement == POSITION_UNIT_PERCENT for spec in specs)
    )
    motor_configs: dict[str, dict[str, Any]]
    # Q-Plus reports back/legs only, within its pulse tables. Nisco Base's one
    # product with positions reports percentages. SUTA (Intretech) reports only
    # the axes its position_number_specs declare.
    if bed_type in (
        BED_TYPE_ASKONA,
        BED_TYPE_HEKA,
        BED_TYPE_SLEEP_NUMBER_MCR,
        BED_TYPE_SERTA_MP_REMOTE,
        BED_TYPE_QPLUS_APP,
        BED_TYPE_NISCO_BASE,
        BED_TYPE_SUTA_INTRETECH,
        "active_sleep",
        BED_TYPE_MEMBERS_MARK,
    ) or (
        percentage_targets and (supports_direct_position_control or not specs)
    ):
        motor_configs = {
            spec.position_key: {
                "position_key": spec.position_key,
                "move_up_fn": spec.open_fn,
                "move_down_fn": spec.close_fn,
                "move_stop_fn": spec.stop_fn,
                "max_value": spec.native_max_value,
                "unit": spec.native_unit_of_measurement,
            }
            for spec in specs
        }
        valid_motors = set(motor_configs)
    elif bed_type == BED_TYPE_KEESON:
        # Keeson only has head and feet motors
        valid_motors = {"head", "feet"}
        motor_configs = {
            "head": {
                "position_key": "back",  # Maps to "back" in position_data
                "move_up_fn": lambda ctrl: ctrl.move_head_up(),
                "move_down_fn": lambda ctrl: ctrl.move_head_down(),
                "move_stop_fn": lambda ctrl: ctrl.move_head_stop(),
                "max_value": 100.0,  # Percentage
            },
            "feet": {
                "position_key": "legs",  # Maps to "legs" in position_data
                "move_up_fn": lambda ctrl: ctrl.move_feet_up(),
                "move_down_fn": lambda ctrl: ctrl.move_feet_down(),
                "move_stop_fn": lambda ctrl: ctrl.move_feet_stop(),
                "max_value": 100.0,  # Percentage
            },
        }
    else:
        # Standard beds: motor availability depends on motor_count
        motor_configs = {
            "back": {
                "position_key": "back",
                "move_up_fn": lambda ctrl: ctrl.move_back_up(),
                "move_down_fn": lambda ctrl: ctrl.move_back_down(),
                "move_stop_fn": lambda ctrl: ctrl.move_back_stop(),
                "max_value": coordinator.get_max_angle("back"),  # Degrees
                "min_motors": 2,
            },
            "legs": {
                "position_key": "legs",
                "move_up_fn": lambda ctrl: ctrl.move_legs_up(),
                "move_down_fn": lambda ctrl: ctrl.move_legs_down(),
                "move_stop_fn": lambda ctrl: ctrl.move_legs_stop(),
                "max_value": coordinator.get_max_angle("legs"),  # Degrees
                "min_motors": 2,
            },
            "head": {
                "position_key": "head",
                "move_up_fn": lambda ctrl: ctrl.move_head_up(),
                "move_down_fn": lambda ctrl: ctrl.move_head_down(),
                "move_stop_fn": lambda ctrl: ctrl.move_head_stop(),
                "max_value": coordinator.get_max_angle("head"),  # Degrees
                "min_motors": 3,
            },
            "feet": {
                "position_key": "feet",
                "move_up_fn": lambda ctrl: ctrl.move_feet_up(),
                "move_down_fn": lambda ctrl: ctrl.move_feet_down(),
                "move_stop_fn": lambda ctrl: ctrl.move_feet_stop(),
                "max_value": coordinator.get_max_angle("feet"),  # Degrees
                "min_motors": 4,
            },
        }
        if bed_type == BED_TYPE_LINAK:
            valid_motors = {spec.position_key for spec in controller.position_number_specs}
        else:
            # Filter standard beds to motors enabled by their configured count.
            valid_motors = {
                motor
                for motor, config in motor_configs.items()
                if motor_count >= config.get("min_motors", 2)
            }

    # Validate motor is valid for this bed
    if motor not in valid_motors:
        raise invalid("invalid_motor_for_bed_type", motor=motor, device_name=coordinator.name, valid_motors=", ".join(sorted(valid_motors)))

    config = motor_configs[motor]
    max_value = config["max_value"]

    # Validate position is in range
    if position < 0 or position > max_value:
        unit = config.get("unit") or (
            POSITION_UNIT_PERCENT
            if controller.reports_percentage_position is True
            else POSITION_UNIT_DEGREES
        )
        raise invalid("invalid_position_range", position=str(position), motor=motor, max_value=str(max_value), unit=unit)

    controller.validate_position_request(str(config["position_key"]), position)
    return {**config, "combine_targets": controller.supports_combined_position_control is True}


async def handle_set_position(call: ServiceCall) -> None:
    """Handle set_position service call with sided all-target preflight."""
    hass = call.hass
    device_ids = call.data.get(CONF_DEVICE_ID, [])
    motor = call.data[ATTR_MOTOR]
    position = call.data[ATTR_POSITION]
    explicit_side = call.data.get(ATTR_SIDE)

    _LOGGER.info(
        "Service set_position called: motor=%s, position=%.1f%% (side=%s)",
        motor,
        position,
        explicit_side,
    )
    await _execute_position_requests(
        hass,
        device_ids,
        explicit_side,
        [(motor, position)],
    )


async def handle_set_positions(call: ServiceCall) -> None:
    """Handle an all-preflighted list of motor position targets."""
    hass = call.hass
    device_ids = call.data.get(CONF_DEVICE_ID, [])
    explicit_side = call.data.get(ATTR_SIDE)
    requests = [
        (str(item[ATTR_MOTOR]), float(item[ATTR_POSITION])) for item in call.data[ATTR_POSITIONS]
    ]
    motors = [motor for motor, _ in requests]
    if len(motors) != len(set(motors)):
        raise invalid(
            "duplicate_motor_positions"
        )
    _LOGGER.info(
        "Service set_positions called: motors=%s (side=%s)",
        ", ".join(motors),
        explicit_side,
    )
    await _execute_position_requests(hass, device_ids, explicit_side, requests)


async def _execute_position_requests(
    hass: HomeAssistant,
    device_ids: list[str],
    explicit_side: str | None,
    requests: list[tuple[str, float]],
) -> None:
    """Preflight every requested axis and then execute the complete plan."""
    targets, missing = _resolve_sided_targets(hass, device_ids, explicit_side)
    if missing:
        raise _missing_device_error(missing[0])

    # A STOP pressed while preflight connects or checks keeps every bed still.
    selection = _Selection.capture(targets)
    preflighted: PreflightedSides = []
    plans: dict[tuple[int, str], dict[str, Any]] = {}
    try:
        for coordinator, side in targets:
            for target in _command_targets(coordinator, side):
                for motor, position in requests:
                    plans[(_plan_key(target), motor)] = await _set_position_plan(
                        coordinator, target, preflighted, motor, position
                    )
    except ServiceValidationError:
        await _release_preflighted(preflighted)
        raise

    def resources(target: BedChild) -> tuple[str, ...]:
        return tuple(
            f"motor:{plans[(_plan_key(target), motor)]['position_key']}" for motor, _ in requests
        )

    def checked_configs(
        target: BedChild, controller: BedController
    ) -> dict[str, dict[str, Any]] | None:
        configs: dict[str, dict[str, Any]] = {}
        with controller_side_scope(target):
            for motor, position in requests:
                configs[motor] = _position_config(target, controller, motor, position)
        for motor, _ in requests:
            checked = plans[(_plan_key(target), motor)]
            if any(configs[motor].get(key) != checked.get(key) for key in _CHECKED_SEEK_FIELDS):
                raise _bed_changed()
        return None if selection.stopped() else configs

    async def recheck(target: BedChild) -> dict[str, dict[str, Any]] | None:
        """Check the complete plan on the live controller before moving."""
        controller = await _get_controller_for_service(target)
        preflighted.append((target, target))
        return checked_configs(target, controller)

    async def seek(target: BedChild, motor: str, position: float) -> None:
        # Seek only what preflight checked, on the controller that moves the bed.
        configs = await recheck(target)
        if configs is None:
            return
        config = configs[motor]
        await target.async_seek_position(
            position_key=cast(str, config["position_key"]),
            target_angle=position,
            move_up_fn=config["move_up_fn"],
            move_down_fn=config["move_down_fn"],
            move_stop_fn=config["move_stop_fn"],
        )

    def seek_all(
        stop_epochs: Mapping[int, int],
    ) -> Callable[[BedChild], Coroutine[Any, Any, None]]:
        async def run(target: BedChild) -> None:
            async def check_all() -> None:
                await recheck(target)

            # Every axis is checked before the first one moves.
            operations: list[Callable[[], Coroutine[Any, Any, None]]] = [check_all]
            if len(requests) > 1 and plans[(_plan_key(target), requests[0][0])]["combine_targets"]:
                async def combined(controller: BedController) -> None:
                    configs = checked_configs(target, controller)
                    if configs is None:
                        return
                    await controller.set_motor_positions({
                        configs[motor]["position_key"]: controller.angle_to_native_position(
                            configs[motor]["position_key"], position
                        )
                        for motor, position in requests
                    })

                operations.append(
                    lambda: target.async_execute_controller_command(
                        combined, resources=resources(target)
                    )
                )
            else:
                for motor, position in requests:

                    async def operation(
                        motor: str = motor,
                        position: float = position,
                    ) -> None:
                        await seek(target, motor, position)

                    operations.append(operation)

            await target.async_execute_command_group(
                operations,
                resources=resources(target),
                expected_stop_epoch=stop_epochs.get(id(target)),
            )

        return run

    try:
        for coordinator, side in targets:
            if selection.stopped():
                await _release_preflighted(preflighted)
                return
            # Captured with no await since the STOP check above.
            if isinstance(coordinator, PairedBedCoordinator):
                split_both = side == SIDE_BOTH and coordinator.splits_both_seek() is True
                pair_targets = (
                    coordinator.targets_for(side, split_both=True)
                    if split_both
                    else coordinator.targets_for(side)
                )
                group = {
                    item
                    for target in _command_targets(coordinator, side)
                    for item in resources(target)
                }
                admission = _capture_command_admission(
                    coordinator, side, group, split_both=split_both
                )
                run_kwargs: dict[str, Any] = {}
                if split_both:
                    run_kwargs["split_both"] = True
                await coordinator.async_run_child_operation(
                    "set positions",
                    seek_all({id(child): child.stop_epoch for _, child in pair_targets}),
                    side=side,
                    resources=group,
                    expected_pair_generations=admission.expected_pair_generations,
                    expected_stop_epochs=admission.expected_stop_epochs,
                    **run_kwargs,
                )
            else:
                await seek_all({id(coordinator): coordinator.stop_epoch})(coordinator)
    except Exception:
        await _release_preflighted(preflighted)
        raise
    if selection.stopped():
        await _release_preflighted(preflighted)


# A seek runs only when the live controller plans the same axis and range.
_CHECKED_SEEK_FIELDS: Final = ("position_key", "max_value", "unit", "combine_targets")


async def _timed_move_plan(
    parent: BedTarget,
    coordinator: BedChild,
    preflighted: PreflightedSides,
    motor: str,
    direction: str,
    duration_ms: int,
    svane_admission: SvaneHoldAdmission | None = None,
    *,
    hold_lease: bool = False,
    shared_motors: set[int] | None = None,
) -> tuple[Callable[[BedController], Coroutine[Any, Any, None]], int, int, str]:
    """Validate one physical side and build its timed command."""
    async with _side_validation(parent, coordinator, preflighted) as controller:
        motor_specs = {
            spec.key: spec
            for spec in controller.motor_control_specs
            if direction == "up" or not spec.opens_only
        }
        valid_motors = set(motor_specs)

        # Validate motor is valid for this bed
        if motor not in valid_motors:
            raise invalid("invalid_motor_for_bed_type", motor=motor, device_name=coordinator.name, valid_motors=", ".join(sorted(valid_motors)))

        spec = motor_specs[motor]
        if hold_lease:
            control = (
                spec.hold.up_control if direction == "up" else spec.hold.down_control
            ) if spec.hold is not None else None
            _require_hold_execution(coordinator, controller, control)
            duration_ms = _hold_ceiling(controller, duration_ms)
        try:
            controller.validate_timed_movement(motor, direction, duration_ms)
        except ValueError as err:
            raise rejected(err) from err

        if (
            shared_motors is not None
            and isinstance(coordinator, SingleAddressSideCoordinator)
            and spec.shared_across_sides
        ):
            shared_motors.add(_plan_key(coordinator))

        if coordinator.bed_type == BED_TYPE_SVANE:
            # The factory imported the Svane controller module, off the event loop.
            from .beds.svane.controller import SvaneController
            from .beds.svane.services import _preflight_live_svane

            if isinstance(controller, SvaneController):
                svane_admission = svane_admission or controller.prepare_svane_hold_admission()
                if (parent, coordinator) not in preflighted:
                    preflighted.append((parent, coordinator))
                await _preflight_live_svane(
                    parent,
                    coordinator,
                    svane_admission,
                    f"{'head' if motor == 'back' else 'feet'}_{direction}",
                    duration_ms,
                )

        resource = spec.scheduler_resource or f"motor:{spec.position_key or spec.key}"
        if (native_timed_move := spec.timed_move_fn) is not None:
            async def native_move(ctrl: BedController) -> None:
                await ctrl.prepare_for_movement()
                await native_timed_move(ctrl, direction == "up", duration_ms)

            tracked = track_motor_command(
                getattr(coordinator, "hass", None), motor, direction, native_move
            )
            return tracked, 1, 0, resource

        # The explicit app profile's direction is a held route. timed_move has
        # an elapsed duration, so delegate its bounded window and release to
        # the controller instead of treating one press frame as a full move.
        hold_control = None
        if coordinator.bed_type == BED_TYPE_SLEEPYS_ELITE_APP and spec.hold is not None:
            hold_control = (
                spec.hold.up_control if direction == "up" else spec.hold.down_control
            )
            try:
                controller.validate_hold_control(hold_control, duration_ms)
            except ValueError as err:
                raise rejected(err) from err

        move_fn = spec.open_fn if direction == "up" else spec.close_fn
        stop_fn = spec.stop_fn
        hold_spec = spec.hold
        hold_control = (
            hold_spec.up_control
            if hold_spec is not None and direction == "up"
            else hold_spec.down_control
            if hold_spec is not None
            else None
        )

        if hold_control is not None:
            if hold_control not in controller.held_control_options:
                # The bed declares a motor it cannot hold: it has no such timed move.
                raise invalid(
                    "invalid_motor_for_bed_type",
                    motor=motor,
                    device_name=coordinator.name,
                    valid_motors=", ".join(sorted(valid_motors - {motor})),
                )
            try:
                controller.validate_hold_control(hold_control, duration_ms)
            except ValueError as err:
                raise rejected(err) from err

        # Preserve the controller's repeat planning and cadence. An elapsed
        # ceiling below also bounds slow acknowledged writes and proxy latency.
        if hold_spec is not None:
            calculated_repeat_count = 1
            pulse_delay_ms = 0
        else:
            _, pulse_delay_ms = controller.motor_pulse_settings()
            if pulse_delay_ms <= 0:
                _LOGGER.warning(
                    "Invalid motor_pulse_delay_ms (%d) for device %s, using default 100ms",
                    pulse_delay_ms,
                    coordinator.name,
                )
                pulse_delay_ms = 100  # DEFAULT_MOTOR_PULSE_DELAY_MS
            calculated_repeat_count = controller.timed_move_repeat_count(
                duration_ms, pulse_delay_ms
            )

        _LOGGER.debug(
            "Timed move: duration=%dms, pulse_delay=%dms, repeat_count=%d",
            duration_ms,
            pulse_delay_ms,
            calculated_repeat_count,
        )

        async def held_movement(ctrl: BedController, _control: str | None = hold_control) -> None:
            assert _control is not None
            await ctrl.hold_control(_control, duration_ms)

        # Only the movement itself is timed: hold start and release delays and
        # the STOP cleanup around it are not travel. Single-address side views
        # carry no hass and are never estimated.
        estimate_hass = getattr(coordinator, "hass", None)
        tracked_hold = track_motor_command(estimate_hass, motor, direction, held_movement)
        tracked_move = track_motor_command(estimate_hass, motor, direction, move_fn)

        # Bind closure variables as defaults to avoid late-binding bugs
        async def timed_movement(
            ctrl: BedController,
            *,
            _move_fn: Callable[..., Coroutine[Any, Any, None]] = tracked_move,
            _held: Callable[..., Coroutine[Any, Any, None]] = tracked_hold,
            _stop_fn: Callable[..., Coroutine[Any, Any, None]] = stop_fn,
            _hold_control: str | None = hold_control,
            _hold_spec: ControllerMotorHoldSpec | None = hold_spec,
        ) -> None:
            """Execute movement for specified duration, always sending stop."""
            with contextlib.ExitStack() as admission_scope:
                if svane_admission is not None:
                    admission_scope.enter_context(svane_admission.activate(ctrl))
                if (
                    _hold_spec is not None
                    and _hold_control is not None
                    and coordinator.bed_type != BED_TYPE_SLEEPYS_ELITE_APP
                ):
                    await ctrl.prepare_for_movement()
                    if _hold_spec.start_delay_ms:
                        await asyncio.sleep(_hold_spec.start_delay_ms / 1000)
                    await _held(ctrl)
                    if _hold_spec.release_delay_ms:
                        await asyncio.sleep(_hold_spec.release_delay_ms / 1000)
                    return
                # This runs on the command lane, after any queue wait or connection setup.
                receiver = (
                    coordinator.inner if isinstance(coordinator, SingleAddressSideCoordinator) else coordinator
                )
                client = ctrl.client
                generation = receiver.connection_generation
                gatt_services = client.services if client is not None and client.is_connected else None

                async def release_on_origin() -> None:
                    if (
                        receiver.connection_generation == generation
                        and ctrl.client is client
                        and (client is None or client.is_connected and client.services is gatt_services)
                    ):
                        await end_movement(lambda: _stop_fn(ctrl))

                controller_timed_out = False
                travel_expired = False
                fallback_released = False
                try:
                    await ctrl.prepare_for_movement()
                    if _hold_control is not None:
                        await _held(ctrl)
                    else:
                        deadline = asyncio.timeout(duration_ms / 1000)
                        try:
                            async with deadline:
                                try:
                                    await _move_fn(ctrl)
                                except TimeoutError:
                                    # Controller cleanup can time out while responding
                                    # to our cancellation; that is still a real failure.
                                    controller_timed_out = True
                                    raise
                        except TimeoutError:
                            if controller_timed_out or not deadline.expired():
                                raise
                            travel_expired = True
                finally:
                    # Release is outside the movement ceiling. Keep the wire lane
                    # until it settles even if the caller is cancelled during STOP.
                    context = current_command_context()
                    # Leave a completed controller release for its admitted
                    # external STOP owner to consume after this wrapper returns.
                    if ctrl.timed_move_owns_release is not True and (context is None or not context.cleanup_stop_sent):
                        writes_before = context.write_count if context is not None else 0
                        stop_task = asyncio.create_task(release_on_origin())
                        try:
                            await asyncio.shield(stop_task)
                        except asyncio.CancelledError:
                            await stop_task
                            raise
                        # A skipped fallback (for example on a replaced link)
                        # cannot recover a failed controller release.
                        fallback_released = context is not None and context.write_count > writes_before
                if travel_expired and context is not None and not fallback_released:
                    context.raise_if_release_failed()

        return (
            timed_movement,
            calculated_repeat_count,
            pulse_delay_ms,
            resource,
        )


def _hold_lease(call: ServiceCall, action: str, duration_ms: int) -> HoldLease | None:
    """Return the call's renewable hold lease, or None for a finite move."""
    owner = call.data.get(ATTR_HOLD_OWNER)
    if owner is None:
        return None
    if not MIN_HOLD_LEASE_MS <= duration_ms <= MAX_HOLD_LEASE_MS:
        raise invalid(
            "hold_lease_duration",
            min=MIN_HOLD_LEASE_MS,
            max=MAX_HOLD_LEASE_MS,
        )
    return HoldLease(
        owner=owner,
        generation=call.data[ATTR_HOLD_GENERATION],
        action=action,
        duration_s=duration_ms / 1000,
    )


def _hold_ceiling(controller: BedController, duration_ms: int) -> int:
    """Bound a renewable hold by its mode's ceiling: latched beds move until STOP."""
    return min(duration_ms, controller.execution.hold_ceiling_ms or duration_ms)


def _require_hold_execution(
    target: BedChild,
    controller: BedController,
    control: str | None = None,
) -> None:
    """Allow a lease only where the controller declares an open-ended hold.

    ``control`` names a ``hold_control`` control; None is a motor route. A hold
    scoped to some controls refuses the others exactly as an undeclared one.
    """
    if controller.execution.hold_for(control) is None:
        raise invalid(
            "hold_renewal_not_supported",
            device_name=target.name,
        )


async def _async_with_hold_lease(
    targets: list[tuple[BedTarget, str]],
    lease: HoldLease,
    resource_for: Callable[[BedChild], str | None],
    start: Callable[[], Awaitable[None]],
) -> None:
    """Renew a live hold of this generation, or start one (#483).

    A renewal writes no frame and never starts motion on a side whose hold has
    ended. A generation that has ended everywhere is refused. A new hold
    reserves its generation before preflight, so renewals that arrive meanwhile
    extend the reservation and a STOP before admission ends it.
    """
    if len(targets) != 1:
        raise invalid("hold_one_bed")
    _require_hold_topology(targets)
    coordinator, side = targets[0]
    if (isinstance(coordinator, PairedBedCoordinator) and side == SIDE_BOTH
            and coordinator.connection_mode == PAIR_CONNECTION_MODE_SEQUENTIAL):
        raise invalid(
            "hold_needs_concurrent",
        )
    # Key every claim by the target that executes the command: a native
    # single-address Both runs once on its combined side view.
    executing = (
        list({id(child): child for _, child in coordinator.targets_for(side)}.values())
        if isinstance(coordinator, PairedBedCoordinator)
        else _command_targets(coordinator, side)
    )
    if len(executing) > 1 and isinstance(coordinator, PairedBedCoordinator) and not coordinator.supports_simultaneous_side_holds:
        raise invalid(
            "hold_select_side"
        )
    physical = [(target, resource_for(target)) for target in executing]
    if (
        isinstance(coordinator, PairedBedCoordinator)
        and not isinstance(coordinator, SingleAddressPairedCoordinator)
        and len(executing) > 1
        and coordinator.connection_mode != PAIR_CONNECTION_MODE_CONCURRENT
    ):
        raise invalid(
            "hold_needs_concurrent",
        )
    claims = [
        target.claim_hold_lease(lease, resource=resource, reserve=False)
        for target, resource in physical
    ]
    if HoldClaim.RENEW in claims:
        for (target, resource), claim in zip(physical, claims, strict=True):
            if claim is HoldClaim.RENEW:
                target.claim_hold_lease(lease, resource=resource)
        return
    if HoldClaim.STALE in claims:
        raise invalid("hold_ended")
    if any(
        (controller := target.capability_controller) is not None
        and not controller.command_start_allowed((resource or "*",))
        for target, resource in physical
    ):
        return
    modes = {
        controller.execution.hold
        for target, _resource in physical
        if (controller := target.capability_controller) is not None
    }
    if len(modes) > 1:
        raise invalid(
            "hold_modes_differ"
        )
    for target, resource in physical:
        target.claim_hold_lease(lease, resource=resource)
    try:
        await start()
    except StaleHoldLease as err:
        raise rejected(err) from err
    finally:
        for target, resource in physical:
            target.release_hold_claim(lease, resource=resource)


async def handle_timed_move(call: ServiceCall) -> None:
    """Handle timed_move service call with sided all-target preflight."""
    hass = call.hass
    device_ids = call.data.get(CONF_DEVICE_ID, [])
    motor = call.data[ATTR_MOTOR]
    direction = call.data[ATTR_DIRECTION]
    duration_ms = call.data[ATTR_DURATION_MS]
    explicit_side = call.data.get(ATTR_SIDE)

    _LOGGER.info(
        "Service timed_move called: motor=%s, direction=%s, duration_ms=%d (side=%s)",
        motor,
        direction,
        duration_ms,
        explicit_side,
    )
    targets, missing = _resolve_sided_targets(hass, device_ids, explicit_side)
    if missing:
        raise _missing_device_error(missing[0])

    lease = _hold_lease(call, direction, duration_ms)
    if lease is None:
        await _async_timed_move(targets, motor, direction, duration_ms)
        return
    await _async_with_hold_lease(
        targets,
        lease,
        lambda target: _timed_move_resource(target, motor),
        # The lease ends the hold; the ceiling only bounds it in total.
        lambda: _async_timed_move(targets, motor, direction, MAX_HOLD_LEASE_MS, lease=lease),
    )


async def _async_timed_move(
    targets: list[tuple[BedTarget, str]],
    motor: str,
    direction: str,
    duration_ms: int,
    *,
    lease: HoldLease | None = None,
) -> None:
    """Share the bounded service path with declared-hold entity fallbacks."""
    with contextlib.ExitStack() as connection_holds:
        await _run_timed_move(targets, motor, direction, duration_ms, lease, connection_holds)


async def _run_timed_move(
    targets: list[tuple[BedTarget, str]], motor: str, direction: str, duration_ms: int,
    lease: HoldLease | None, connection_holds: contextlib.ExitStack,
) -> None:
    selection = _Selection.capture(targets)
    # Resolve each selected motor resource from any offline capability
    # controller before preflight can connect or wait. The scheduler and pair
    # snapshots then reject a STOP or replacement that overtakes this event.
    command_admissions: dict[tuple[int, str], _CommandAdmission] = {}
    replacements: dict[BedChild, tuple[frozenset[str], int]] = {}
    pair_replacements: dict[tuple[PairedBedCoordinator, str], _CommandAdmission] = {}
    for coordinator, side in targets:
        physical_resources = {
            _timed_move_resource(target, motor)
            for target in _command_targets(coordinator, side)
        }
        admission = _capture_command_admission(coordinator, side, physical_resources)
        command_admissions[(id(coordinator), side)] = admission
        if isinstance(coordinator, AdjustableBedCoordinator):
            replacements[coordinator] = (
                admission.resources, coordinator.command_replacement_generation(admission.resources),
            )
        elif isinstance(coordinator, PairedBedCoordinator):
            pair_replacements[coordinator, side] = admission

    outgoing_holds = _OutgoingHolds.capture(targets, pair_replacements.items())
    svane_controllers = [
        (target, controller)
        for parent, side in targets
        for target in _command_targets(parent, side)
        if target.bed_type == BED_TYPE_SVANE
        and (controller := target.capability_controller) is not None
    ]
    svane_admissions: dict[int, SvaneHoldAdmission] = {}
    if svane_controllers:
        # The factory imported the Svane controller module, off the event loop.
        from .beds.svane.controller import SvaneController

        svane_admissions = {
            _plan_key(target): controller.prepare_svane_hold_admission()
            for target, controller in svane_controllers
            if isinstance(controller, SvaneController)
        }
    preflighted: PreflightedSides = []
    plans: dict[
        int,
        tuple[Callable[[BedController], Coroutine[Any, Any, None]], int, int, str],
    ] = {}
    stop_epoch_by_target: dict[int, int] = {}
    shared_motors: set[int] = set()

    def require_unreplaced() -> bool:
        if any(
            isinstance(target, AdjustableBedCoordinator)
            and target.command_replacement_generation(resources) != generation
            for target, (resources, generation) in replacements.items()
        ) or any(
            parent.pair_cancel_generation(side, admission.resources) != generation
            for (parent, _), admission in pair_replacements.items()
            for side, generation in admission.expected_pair_generations.items()
        ):
            raise invalid("action_stopped")
        return True

    def require_admission() -> None:
        if selection.stopped():
            raise invalid("action_stopped")
        require_unreplaced()

    def validate_motor_layout(target: BedChild, controller: BedController) -> None:
        available = {
            spec.key for spec in controller.motor_control_specs if direction == "up" or not spec.opens_only
        }
        if motor not in available:
            raise invalid(
                "invalid_motor_for_bed_type", motor=motor, device_name=target.name,
                valid_motors=", ".join(sorted(available)),
            )
        limit = _hold_ceiling(controller, duration_ms) if lease is not None else duration_ms
        controller.validate_timed_movement(motor, direction, limit)

    def validate_motor(target: BedChild, controller: BedController) -> None:
        require_admission()
        validate_motor_layout(target, controller)
        controller.validate_live_motor()

    linked_pairs = {
        parent
        for parent, side in targets
        if isinstance(parent, PairedBedCoordinator)
        and not isinstance(parent, SingleAddressPairedCoordinator)
        and side == SIDE_BOTH
        and len(parent.children) > 1
        and any(
            isinstance(controller := child.capability_controller, BedController)
            and controller.motor_press_requires_live(motor, direction) is True
            for child in _command_targets(parent, side)
        )
    }
    # A single linked pair can do the initial check under its movement
    # reservation. A batch must finish those checks before dispatching any group.
    deferred_pairs = linked_pairs if len(targets) == 1 else set()
    links = _LiveCommandChecks(
        targets, lambda controller: controller.timed_movement_requires_live(motor, direction) is True, validate_motor,
        linked_receivers={child for parent in linked_pairs for child in _command_targets(parent, SIDE_BOTH)},
    )
    live_targets: list[tuple[BedTarget, str]] = []
    held_receivers: set[int] = set()
    for parent, side in targets:
        if parent in deferred_pairs and side == SIDE_BOTH:
            continue
        for target in _command_targets(parent, side):
            if not links.requires_receiver(target):
                continue
            live_targets.append((parent, _child_side(parent, side, target)))
            if target.operation_identity not in held_receivers:
                connection_holds.enter_context(target.hold_command_connection())
                held_receivers.add(target.operation_identity)

    async def plan(parent: BedTarget, target: BedChild) -> None:
        target_key = _plan_key(target)
        plans[target_key] = await _timed_move_plan(
            parent, target, preflighted, motor, direction, duration_ms,
            svane_admissions.get(target_key), hold_lease=lease is not None, shared_motors=shared_motors,
        )

    def require_resources(parent: BedTarget, side: str, admission: _CommandAdmission) -> None:
        actual = {plans[_plan_key(target)][3] for target in _command_targets(parent, side)}
        if actual != admission.resources:
            raise _bed_changed()

    async def prepare_linked(parent: PairedBedCoordinator) -> None:
        # The reservation owns this pair's generation now. Keep checking the
        # other targets and the receiver sessions already checked for the batch.
        pair_replacements.pop((parent, SIDE_BOTH), None)
        if parent in deferred_pairs:
            await _prepare_linked_motor(parent, links)
            for target in _command_targets(parent, SIDE_BOTH):
                await plan(parent, target)
            require_resources(parent, SIDE_BOTH, command_admissions[(id(parent), SIDE_BOTH)])
        links.require_current()

    try:
        if live_targets:
            preflighted.extend(await _preflight_each(
                live_targets, links.record, require_live=lambda _controller: True,
                retain_sequential_link=lambda _controller: True,
                use_ready_link=True,
            ))
            links.require_current()
        for coordinator, side in targets:
            deferred = coordinator in deferred_pairs and side == SIDE_BOTH
            command_admission = command_admissions[(id(coordinator), side)]
            for target in _command_targets(coordinator, side):
                target_key = _plan_key(target)
                if isinstance(coordinator, PairedBedCoordinator):
                    target_side = next(
                        target_side
                        # A one-address bed runs Both through a view of its own, not these children.
                        for target_side, child in coordinator.children.items()
                        if child is target
                    )
                else:
                    target_side = SIDE_BOTH
                if target_side in command_admission.expected_stop_epochs:
                    stop_epoch_by_target[target_key] = command_admission.expected_stop_epochs[
                        target_side
                    ]
                if deferred:
                    if (controller := target.capability_controller) is not None:
                        with controller_side_scope(target):
                            if controller.pending_motor_resource(motor) is None:
                                validate_motor_layout(target, controller)
                    continue
                await plan(coordinator, target)
                if target not in links.pending and (controller := target.capability_controller) is not None:
                    links.record(target, controller)
            if not deferred:
                require_resources(coordinator, side, command_admission)
        links.require_current()
        if outgoing_holds:
            await outgoing_holds.release_sequential(require_admission, validate_motor)
            await outgoing_holds.release_direct(require_admission)
            links.require_current()
        elif not links.pending and not deferred_pairs:
            replacements.clear()
            pair_replacements.clear()
    except Exception, asyncio.CancelledError:
        await _release_preflighted(preflighted)
        raise

    # #516: merge into one stream only on a standalone bed whose controller
    # declares this motor concurrent. Paired topologies run each side inside a
    # prepared reservation, where a streamer cannot start, so they stay serial.
    physical = [
        target for coordinator, side in targets for target in _command_targets(coordinator, side)
    ]
    streamed = not any(
        isinstance(coordinator, PairedBedCoordinator) for coordinator, _ in targets
    ) and all(
        not isinstance(target, SingleAddressSideCoordinator)
        and (resources := target.stream_resources()) is not None
        and plans[_plan_key(target)][3] in resources
        for target in physical
    )

    completed_shared_motors: set[int] = set()

    async def move(target: BedChild) -> None:
        require_unreplaced()
        if lease is not None:
            # Slot fallback can happen after preflight, before topology dispatch.
            _require_hold_topology(targets)
        target_key = _plan_key(target)
        if target_key in completed_shared_motors:
            return
        command, pulse_count, pulse_delay_ms, resource = plans[target_key]
        if streamed:
            assert not isinstance(target, SingleAddressSideCoordinator)
            replacements.pop(target, None)
            svane_admission = svane_admissions.get(_plan_key(target))
            if svane_admission is not None and svane_admission.released(
                "head" if motor == "back" else "feet"
            ):
                # svane_release_axis arrived during preflight: admit no motion,
                # and give the link preflight opened its normal idle disconnect.
                if target.is_connected:
                    with contextlib.suppress(Exception):
                        await target.async_ensure_connected(reset_timer=True)
                return
            # Timed from the member's first write to its retirement, like the
            # serial move's own span; a renewal never starts a new move.
            tracker = track_stream_member(
                getattr(target, "hass", None), target.capability_controller, motor, direction
            )
            await target.async_execute_stream_member(
                motor=motor,
                resource=resource,
                action=direction,
                duration_s=lease.duration_s if lease is not None else duration_ms / 1000,
                ceiling_s=duration_ms / 1000 if lease is not None else None,
                lease=lease,
                expected_stop_epoch=stop_epoch_by_target.get(_plan_key(target)),
                on_wire=tracker.started if tracker is not None else None,
                on_left=tracker.finished if tracker is not None else None,
            )
            return

        async def admitted_move(controller: BedController) -> None:
            # Admission itself advances this receiver's counter. The pending
            # receivers still have to match before the first frame.
            replacements.pop(target, None)
            await links.execute(controller, command)

        if isinstance(target, AdjustableBedCoordinator) and target in replacements:
            await target.async_execute_controller_command(
                admitted_move,
                resource=resource,
                pulse_count=pulse_count,
                pulse_delay_ms=pulse_delay_ms,
                expected_stop_epoch=stop_epoch_by_target.get(_plan_key(target)),
                lease=lease,
                admit_if=require_unreplaced,
            )
        elif lease is not None:
            await target.async_execute_controller_command(
                admitted_move,
                resource=resource,
                pulse_count=pulse_count,
                pulse_delay_ms=pulse_delay_ms,
                expected_stop_epoch=stop_epoch_by_target.get(_plan_key(target)),
                lease=lease,
            )
        else:
            await target.async_execute_controller_command(
                admitted_move,
                resource=resource,
                pulse_count=pulse_count,
                pulse_delay_ms=pulse_delay_ms,
                expected_stop_epoch=stop_epoch_by_target.get(_plan_key(target)),
            )
        if target_key in shared_motors:
            completed_shared_motors.add(target_key)

    unwritten = _operation_marks(preflighted) if links.pending else []
    try:
        for coordinator, side in targets:
            admission = command_admissions[(id(coordinator), side)]
            with (
                command_target_scope(admission.command_targets),
                _softide_hold_intent(_command_targets(coordinator, side)),
            ):
                if isinstance(coordinator, PairedBedCoordinator):
                    async def move_child(
                        target: BedChild, *, parent: PairedBedCoordinator = coordinator, selected_side: str = side,
                    ) -> None:
                        # The pair already checked and advanced its own admission.
                        pair_replacements.pop((parent, selected_side), None)
                        await move(target)

                    require_unreplaced()
                    await coordinator.async_run_child_operation(
                        "timed move",
                        move_child,
                        side=side,
                        resources=admission.resources,
                        expected_pair_generations=admission.expected_pair_generations,
                        expected_stop_epochs=admission.expected_stop_epochs,
                        reserve_bed_control_peer=True,
                        prepare_linked=(
                            partial(prepare_linked, coordinator)
                            if coordinator in linked_pairs and side == SIDE_BOTH else None
                        ),
                    )
                else:
                    await move(coordinator)
    except Exception, asyncio.CancelledError:
        await _release_preflighted(preflighted)
        raise
    _resume_unwritten(unwritten)


async def _preflight_each(
    targets: list[tuple[BedTarget, str]],
    check: Callable[[BedChild, BedController], Awaitable[None] | None],
    *,
    inspection: bool = False,
    require_live: Callable[[BedController], bool] | None = None,
    retain_sequential_link: Callable[[BedController], bool] | None = None,
    admit_retained_link: Callable[[], None] | None = None,
    use_ready_link: bool = False,
    linked_receivers: Collection[BedChild] = (),
    check_uncached: Callable[[BedChild], Awaitable[bool]] | None = None,
) -> PreflightedSides:
    """Check every physical target before executing the requested command.

    A ``ValueError`` from ``check`` becomes a ``ServiceValidationError``; any
    failure releases the sides connected only for validation. ``require_live``
    runs that check through the side's scheduler, connecting when needed, and
    keeps the checked link up until its write or ``_release_preflighted``.
    ``linked_receivers`` also prepares peers whose own capabilities are static.
    ``inspection`` keeps live checks and reconnects from preempting another command.
    A caller that needs the same sequential link must select only one side of
    that pair and opt out of the usual disconnect at the end of the check.
    A check that only reads already reported state can opt to use a ready link
    immediately, so a replacing command need not wait for active movement.
    A successful ``check_uncached`` validates
    an unresolved peer without taking the first writer's link. The command
    must recheck the actual controller before writing.
    """
    preflighted: PreflightedSides = []
    try:
        for coordinator, side in targets:
            for target in _command_targets(coordinator, side):
                if check_uncached is not None and target.capability_controller is None and await check_uncached(target):
                    continue
                controller = await _validation_controller(coordinator, target, preflighted, admit=admit_retained_link)
                live = target in linked_receivers or (require_live is not None and require_live(controller))
                retained_pair = (
                    coordinator
                    if live
                    and retain_sequential_link is not None
                    and retain_sequential_link(controller)
                    and isinstance(coordinator, PairedBedCoordinator)
                    and _pair_mode(coordinator) == PAIR_CONNECTION_MODE_SEQUENTIAL
                    else None
                )
                ready_link = False
                # A sequential cycle closes its link on exit. Check the next
                # session under the topology's exclusive link lane.
                if (
                    retained_pair is None and live and use_ready_link
                    and controller is target.controller and not controller.requires_connection_reset
                ):
                    ready_link = _ready_connection_generation(target) is not None
                if not ready_link and (controller.requires_connection_reset is True or live):
                    checked = False

                    async def check_live(
                        live: BedController, *, current_target: BedChild = target
                    ) -> None:
                        nonlocal checked
                        with controller_side_scope(current_target):
                            if (pending := check(current_target, live)) is not None:
                                await pending
                        checked = True

                    preflighted.append((coordinator, target))
                    if retained_pair is not None:
                        stop_epoch = target.stop_epoch if admit_retained_link is not None else None
                        async with retained_pair.async_own_link(target, admit=admit_retained_link):
                            if admit_retained_link is not None:
                                admit_retained_link()
                            await target.async_execute_controller_command(
                                check_live, cancel_running=False, skip_disconnect=True,
                                resource="configuration",
                                kind=CommandKind.INSPECTION if inspection else CommandKind.COMMAND,
                                read_positions_after_operation=not inspection,
                                expected_stop_epoch=stop_epoch,
                            )
                        if admit_retained_link is not None:
                            admit_retained_link()
                    else:
                        await _execute_sided(
                            coordinator, _child_side(coordinator, SIDE_BOTH, target), check_live,
                            cancel_running=False, skip_disconnect=True, resource="configuration",
                            inspection=inspection,
                        )
                    if not checked:
                        raise _bed_changed()
                    if live or inspection:
                        # The check can start the bed's release timer. In Release mode
                        # the link would drop while the next bed is checked or
                        # written, and a failed reconnect would leave the batch
                        # half-done. The bed's own write starts the timer again.
                        target.pause_disconnect_timer()
                    continue
                if ready_link:
                    preflighted.append((coordinator, target))
                    target.pause_disconnect_timer()
                with controller_side_scope(target):
                    if (pending := check(target, controller)) is not None:
                        await pending
    except (ServiceValidationError, ValueError) as err:
        await _release_preflighted(preflighted)
        if isinstance(err, ValueError):
            raise _validation_error(err) from err
        raise
    except BaseException:
        await _release_preflighted(preflighted)
        raise
    return preflighted


async def _preflight_capability[T](
    targets: list[tuple[BedTarget, str]],
    interface: type[T],
    supported: Callable[[T], bool] | None = None,
    validate: Callable[[T], None] | None = None,
    *,
    require_live: bool = False,
) -> PreflightedSides:
    """Validate a family capability on every physical target before any write.

    A target supports the action when its controller implements ``interface``
    and, if given, ``supported`` accepts it.
    """

    def check(target: BedChild, controller: BedController) -> None:
        family = controller_as(controller, interface)
        if family is None or (supported is not None and not supported(family)):
            raise invalid(
                "feature_not_supported",
                device_name=target.name,
                feature="this action",
            )
        if validate is not None:
            validate(family)

    def needs_live(controller: BedController) -> bool:
        return controller_as(controller, interface) is not None

    return await _preflight_each(
        targets, check, require_live=needs_live if require_live else None
    )


def _family_command[T](
    interface: type[T], command: Callable[[T], Awaitable[None]]
) -> Callable[[BedController], Coroutine[Any, Any, None]]:
    """Adapt a family command to the scheduler; a ``ValueError`` is a validation error."""

    async def execute(controller: BedController) -> None:
        family = controller_as(controller, interface)
        if family is None:
            raise invalid(
                "feature_not_supported",
                device_name=controller._coordinator.name,
                feature="this action",
            )
        try:
            await command(family)
        except ValueError as err:
            raise _validation_error(err) from err

    return execute


async def _preflight_and_execute[T](
    targets: list[tuple[BedTarget, str]],
    interface: type[T],
    command: Callable[[T], Awaitable[None]],
    *,
    supported: Callable[[T], bool] | None = None,
    validate: Callable[[T], None] | None = None,
    require_live: bool = False,
    cancel_running: bool = False,
    skip_disconnect: bool = False,
    resource: str | None = "configuration",
    admit: bool = False,
    admissions: Sequence[_CommandAdmission | None] | None = None,
    prepare: Callable[[], None] | None = None,
) -> None:
    """Preflight every physical target, then run ``command`` on each in turn.

    A ``ValueError`` from validation or the command becomes a
    ``ServiceValidationError``. Any failure or cancellation hands the links
    opened only for validation back to their idle timer. ``require_live`` checks
    the active connection through the scheduler. ``admit`` lets a STOP
    pressed during the preflight cancel the command. ``admissions`` can carry
    snapshots captured before a lazy import awaits. ``prepare`` publishes
    synchronous ingress input after the complete batch passes validation and
    its captured STOP generations still match, before queued execution.
    """
    if admissions is None:
        admissions = [
            _capture_command_admission(
                coordinator, side, ALL_COMMAND_RESOURCES if resource is None else (resource,)
            )
            if admit
            else None
            for coordinator, side in targets
        ]
    preflighted = await _preflight_capability(
        targets, interface, supported, validate, require_live=require_live
    )
    if prepare is not None:
        try:
            # An ingress update may affect an already running operation. Admit
            # the complete batch before publishing it, with no await between
            # the owner/STOP checks and the synchronous update.
            if all(
                admission is not None
                and _capture_command_admission(parent, side, admission.resources) == admission
                for (parent, side), admission in zip(targets, admissions, strict=True)
            ):
                prepare()
        except BaseException:
            await _release_preflighted(preflighted)
            raise
    await _execute_preflighted(
        targets,
        preflighted,
        _family_command(interface, command),
        cancel_running=cancel_running,
        skip_disconnect=skip_disconnect,
        resource=resource,
        admissions=admissions,
    )


async def _execute_preflighted(
    targets: list[tuple[BedTarget, str]],
    preflighted: PreflightedSides,
    command_fn: Callable[[BedController], Coroutine[Any, Any, None]],
    *,
    cancel_running: bool = False,
    skip_disconnect: bool = False,
    resource: str | None = "configuration",
    resources: Collection[str] | None = None,
    admissions: Sequence[_CommandAdmission | None] | None = None,
    translate_side_errors: bool = False,
    expected_controllers: Mapping[tuple[BedTarget, str], BedController] | None = None,
) -> None:
    """Run a preflighted command on each target in turn.

    Afterwards, or on any failure or cancellation, the links preflight opened
    or checked get their idle timer back, including one whose write never ran.
    A target with an expected controller must use its preflighted live link.
    """
    execute = _execute_sided_translated if translate_side_errors else _execute_sided
    marks = _operation_marks(preflighted)
    try:
        for index, (coordinator, side) in enumerate(targets):
            expected = expected_controllers.get((coordinator, side)) if expected_controllers else None
            write = partial(execute, expected_controller=expected) if expected is not None else execute
            await write(
                coordinator,
                side,
                command_fn,
                cancel_running=cancel_running,
                skip_disconnect=skip_disconnect,
                resource=resource,
                resources=resources,
                admission=None if admissions is None else admissions[index],
            )
    except BaseException:
        await _release_preflighted(preflighted)
        raise
    _resume_unwritten(marks)


def _paired_yoga_guards(
    links: _LiveCommandChecks, generations: Mapping[BedChild, int],
) -> tuple[Callable[[], None] | None, dict[str, Callable[[], Awaitable[None]]]]:
    """Check Yoga reports and keep abort cleanup on each admitted receiver's link."""
    from .beds.jiecang.app import JiecangAppController
    from .errors import PairedCapabilityRefused

    checked: list[tuple[BedChild, JiecangAppController, object, int]] = []
    original_stops: dict[str, Callable[[], Awaitable[None]]] = {}
    for child, (controller, session) in links.pending.items():
        if not isinstance(controller, JiecangAppController):
            continue
        generation = generations[child]
        checked.append((child, controller, session, generation))
        original_stops[child.address] = partial(controller.stop_on_checked_link, session, generation)
    if len(checked) != 2:
        return None, original_stops

    def links_are_current() -> bool:
        return all(
            child.controller is controller and controller.command_capability_session is session
            and _ready_connection_generation(child) == generation
            and controller.reported_preset_yoga is not None
            for child, controller, session, generation in checked
        )

    refused = False

    def check() -> None:
        nonlocal refused
        if links_are_current() and (refused or any(
            controller.reported_preset_yoga is False for _, controller, _, _ in checked
        )):
            refused = True
            raise PairedCapabilityRefused(links_are_current)

    return check, original_stops


def _can_check_sequential_yoga(pair: PairedBedCoordinator) -> bool:
    from .beds.jiecang.app import JiecangAppController
    from .profiles.jiecang import DREAMASK, DREAMASK_V2, DREAMHD, DREAMOTION

    released_profiles = (DREAMASK, DREAMASK_V2, DREAMHD, DREAMOTION)

    return all(
        (controller := child.capability_controller) is not None
        and (
            not controller.command_capabilities_require_live("yoga")
            or isinstance(controller, JiecangAppController) and controller.profile in released_profiles
        )
        for child in pair.children.values()
    )


async def async_execute_live_checked_button(
    pair: PairedBedCoordinator,
    action: str,
    validate: Callable[[BedController], None],
    command: Callable[[BedController], Coroutine[Any, Any, None]],
    *,
    resource: str | None,
    cancel_running: bool,
    memory_slot: int | None = None,
) -> None:
    """Run a report-gated combined button through the profile's link checks."""
    targets: list[tuple[BedTarget, str]] = [(pair, SIDE_BOTH)]
    resources = ALL_COMMAND_RESOURCES if resource is None else (resource,)
    admission = _capture_command_admission(pair, SIDE_BOTH, resources)
    if action == "yoga" and _pair_mode(pair) == PAIR_CONNECTION_MODE_SEQUENTIAL and _can_check_sequential_yoga(pair):
        # These released apps check each receiver on the link the sequential
        # cycle just opened. Only routes that need both live reports preflight both.
        async def press_on_current_link(controller: BedController) -> None:
            validate(controller)
            with check_first_frame(lambda: validate(controller)):
                await command(controller)

        await _execute_sided_translated(
            pair, SIDE_BOTH, press_on_current_link, resource=resource,
            cancel_running=cancel_running, admission=admission,
        )
        return

    check_yoga: Callable[[], None] | None = None

    def check(_child: BedChild, controller: BedController) -> None:
        if check_yoga is not None:
            check_yoga()
        validate(controller)

    links = (
        _memory_command_checks(targets, check, slot=memory_slot)
        if action == "memory" and memory_slot is not None else _LiveCommandChecks(
            targets, action, check,
            linked_receivers=_command_targets(pair, SIDE_BOTH) if action.startswith("button:") else (),
        )
    )
    live = _LiveCheck(check, links)
    generations: dict[BedChild, int] = {}

    def preflight(child: BedChild, controller: BedController) -> None:
        live.preflight(child, controller)
        if action == "yoga" and child in links.pending:
            if (generation := _ready_connection_generation(child)) is None:
                raise _bed_changed()
            generations[child] = generation

    preflighted = await _preflight_each(
        targets, preflight, require_live=links.requires_live,
        retain_sequential_link=links.requires_live, use_ready_link=True,
        linked_receivers=links.linked_receivers,
    )
    check_yoga, original_stops = _paired_yoga_guards(links, generations) if action == "yoga" else (None, {})
    stop_scope = PAIRED_CHECKED_LINK_STOPS.set(original_stops)
    try:
        await _execute_preflighted(
            targets, preflighted, live.command(targets, command),
            resource=resource, cancel_running=cancel_running, admissions=[admission],
            translate_side_errors=True,
        )
    finally:
        PAIRED_CHECKED_LINK_STOPS.reset(stop_scope)


def _call_targets(call: ServiceCall) -> list[tuple[BedTarget, str]]:
    """Resolve a sided call's targets, rejecting a device with no configured bed."""
    targets, missing = _resolve_sided_targets(
        call.hass, call.data[CONF_DEVICE_ID], call.data.get(ATTR_SIDE)
    )
    if missing:
        raise _missing_device_error(missing[0])
    return targets


def _profile_route(
    targets: list[tuple[BedTarget, str]], routes: dict[str, str], action: str
) -> str | None:
    """Return the dedicated route shared by every physical target, else None.

    Some profiles validate and release through their own live session, so a
    call cannot mix them with beds that use the generic route.
    """
    selected = {
        routes.get(target.bed_type)
        for coordinator, side in targets
        for target in _command_targets(coordinator, side)
    }
    if len(selected) > 1:
        raise invalid("mixed_profile_targets", action=action)
    return next(iter(selected), None)


async def handle_name_memory(call: ServiceCall) -> None:
    """Edit a receiver's app-local favorite label through the shared API."""
    targets = _primary_app_targets(_call_targets(call))
    slot = call.data[ATTR_PRESET]
    name = call.data.get(ATTR_NAME)

    def check(controller: BedController) -> None:
        if not 1 <= slot <= controller.memory_slot_count:
            raise ValueError("Choose an available favorite")

    await _preflight_and_execute(
        targets, BedController, lambda controller: (controller.name_memory(slot, name)
            if name is not None else controller.forget_memory(slot)),
        supported=lambda controller: controller.supports_memory_naming,
        validate=check, cancel_running=False, resource="configuration",
    )


# DewertOkin apps whose settings page renames the receiver on a separate connection.
_SETTINGS_PAGE_RENAME: Final = frozenset({
    BED_TYPE_DEWERT_SMART_REMOTE,
    BED_TYPE_HASTENS,
    BED_TYPE_HILDING_ANDERS,
    BED_TYPE_OKIN_REMOTE_BTS,
})


async def handle_rename(call: ServiceCall) -> None:
    """Write a new Bluetooth name to every targeted controller that supports it."""
    # The other family action modules load with the services, this one does not.
    await async_import_modules(call.hass, "beds.vmatbasic.services")
    from .beds.furnimove.services import _rename_furnimove
    from .beds.vmatbasic.services import _rename_vmatbasic

    name = call.data[ATTR_NAME]
    targets = _call_targets(call)
    route = _profile_route(
        targets,
        {
            BED_TYPE_DUNLOPILLO_OFFLINE: "dunlopillo",
            BED_TYPE_FURNIMOVE: "furnimove",
            BED_TYPE_VMATBASIC: "vmatbasic",
            **{bed_type: bed_type for bed_type in _SETTINGS_PAGE_RENAME},
        },
        SERVICE_RENAME,
    )
    if route in ("dunlopillo", "furnimove"):
        await _rename_furnimove(call, targets, name, dunlopillo=route == "dunlopillo")
        return
    if route in _SETTINGS_PAGE_RENAME:
        from .coordinator import AdjustableBedCoordinator

        physical = [target for parent, side in targets for target in _command_targets(parent, side)]
        if len(physical) != 1 or not isinstance(physical[0], AdjustableBedCoordinator):
            raise invalid("one_bed_only")
        # Each app renames on its own settings connection, not the command link.
        module = f"beds.{route}"
        await async_import_modules(call.hass, "beds.okin_remote_bts", module)
        await importlib.import_module(f".{module}", __package__).async_rename_receiver(
            physical[0], name
        )
        return
    if route == "vmatbasic":
        await async_import_modules(call.hass, "beds.vmatbasic.controller")
        await _rename_vmatbasic(targets, name)
        return

    disconnect: set[int] = set()

    def check(target: BedChild, controller: BedController) -> None:
        if not controller.supports_device_rename:
            raise invalid("device_rename_not_supported", device_name=target.name)
        # Each app has its own name rule; reject before any target writes.
        controller.validate_device_rename(name)

    live = _LiveCheck(check)

    def preflight(target: BedChild, controller: BedController) -> None:
        live.preflight(target, controller)
        if controller.disconnects_after_rename:
            disconnect.add(id(target))

    preflighted = await _preflight_each(
        targets, preflight, require_live=lambda c: c.device_rename_needs_live_validation,
    )
    async def write_name(controller: BedController) -> None:
        await controller.rename_device(name)

    rename = live.command(targets, write_name)
    marks = _operation_marks(preflighted)
    try:
        for parent, side in targets:
            for target in _command_targets(parent, side):
                controller = target.capability_controller
                if isinstance(controller, BedController):
                    await controller.prepare_device_rename(name)
        for coordinator, side in targets:
            await _execute_sided_translated(
                coordinator, side, rename, cancel_running=False, resource="configuration"
            )
            for target in _command_targets(coordinator, side):
                if id(target) in disconnect:
                    await target.async_disconnect(reason="intentional")
    except Exception, asyncio.CancelledError:
        await _release_preflighted(preflighted)
        raise
    _resume_unwritten(marks)


def _leggett_integer(value: object) -> int:
    """Reject fractional or Boolean values before timer parameters are sent."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise vol.Invalid("Value must be a whole number")
    return value


def _hold_seconds(value: object) -> Decimal:
    """Accept bounded seconds that convert exactly to whole milliseconds."""
    try:
        duration = Decimal(str(value))
    except InvalidOperation as err:
        raise vol.Invalid("Duration must be a number of seconds") from err
    if not duration.is_finite() or not Decimal("0.1") <= duration <= 60:
        raise vol.Invalid("Duration must be between 0.1 and 60 seconds")
    milliseconds = int(duration * 1000)
    if duration != Decimal(milliseconds) / 1000:
        raise vol.Invalid("Duration must resolve to whole milliseconds")
    return duration


def _overlapping_controls(bed_type: str) -> Collection[str]:
    """Held motor controls that may run together on this app's receiver."""
    if bed_type == BED_TYPE_DEWERT_SMART_REMOTE:
        from .profiles.dewert_smart_remote import PROFILE

        return PROFILE.keys
    if bed_type in OKIN_KEY_REMOTE_BED_TYPES:
        from .profiles.flex_remote import CONCURRENT_CONTROLS

        return CONCURRENT_CONTROLS
    if bed_type in OKIN_GATEWAY_APP_TYPES:
        from .profiles.okin_gateway_apps import PROFILES

        return PROFILES[bed_type].concurrent_controls
    return ()


async def handle_hold_control(call: ServiceCall) -> None:
    """Hold one controller-declared control, then run its protocol release."""
    targets = _call_targets(call)
    if str(call.data[ATTR_CONTROL]).startswith("memory_"):
        targets = _primary_app_targets(targets)
    elif call.data[ATTR_CONTROL] == "home":
        targets = _primary_app_targets(targets, "home")
    from .beds.limoss.remote_services import _hold_limoss_remote
    from .beds.richmat_classic.profiles import current_control_name
    from .beds.svane.services import _hold_svane

    control = current_control_name(call.data[ATTR_CONTROL])
    admissions = _capture_hold_admissions(targets, control)
    duration_ms = int(call.data[ATTR_DURATION] * 1000)
    route = _profile_route(
        targets,
        {BED_TYPE_SVANE: "svane", BED_TYPE_LIMOSS_REMOTE: "limoss_remote"},
        SERVICE_HOLD_CONTROL,
    )
    lease = _hold_lease(call, control, duration_ms)
    if (
        len(targets) == 1 and isinstance(targets[0][0], AdjustableBedCoordinator)
        and control in _overlapping_controls(targets[0][0].bed_type)
    ):
        motor, _, direction = control.rpartition("_")
        if lease is None:
            await _async_timed_move(targets, motor, direction, duration_ms)
        else:
            await _async_with_hold_lease(
                targets, lease, lambda target: _timed_move_resource(target, motor),
                lambda: _async_timed_move(targets, motor, direction, MAX_HOLD_LEASE_MS, lease=lease),
            )
        return
    if lease is not None:
        if control.startswith("goodvibe_") and control.removeprefix("goodvibe_") in BOB_PRESETS and any(
            child.bed_type == BED_TYPE_BOBPOWERBASE
            for parent, side in targets for child in _command_targets(parent, side)
        ):
            raise invalid("control_hold_renewal_not_supported")
        _require_hold_topology(targets)
        if route == "svane" or control == "floor_hold":
            raise invalid(
                "control_hold_renewal_not_supported",
            )
        if route is None and _windowed_press(targets, lease, control):
            await _async_hold_window(
                call.hass,
                targets,
                lease,
                lambda window: _hold_targets(
                    targets, control, HOLD_CEILING_MS, admissions=admissions, window=window
                ),
            )
            return
        held = lease
        await _async_with_hold_lease(
            targets,
            held,
            lambda target: _held_control_resource(target, control),
            (
                lambda: _hold_limoss_remote(
                    call, control, MAX_HOLD_LEASE_MS, targets=targets, lease=held
                )
            )
            if route == "limoss_remote"
            else lambda: _hold_targets(targets, control, MAX_HOLD_LEASE_MS, lease=held, admissions=admissions),
        )
        return
    if route == "svane":
        await _hold_svane(call, control, duration_ms)
    elif route == "limoss_remote":
        await _hold_limoss_remote(call, control, duration_ms)
    elif control == "floor_hold" and any(
        target.bed_type == BED_TYPE_VMATBASIC
        for coordinator, side in targets
        for target in _command_targets(coordinator, side)
    ):
        await async_import_modules(call.hass, "beds.vmatbasic.controller", "beds.vmatbasic.services")
        from .beds.vmatbasic.services import _hold_vmatbasic_floor

        await _hold_vmatbasic_floor(targets, control, duration_ms)
    else:
        await _hold_targets(
            targets, control, duration_ms, admissions=admissions,
            confirmed=call.data.get("confirmed") is True,
        )


def _declares_hold(targets: list[tuple[BedTarget, str]], control: str) -> bool:
    """Whether every executing target declares a renewable hold on ``control``."""
    def declares(target: BedChild) -> bool:
        if (controller := target.capability_controller) is not None:
            return controller.execution.hold_for(control) is not None
        if target.bed_type == BED_TYPE_HUGEL:
            # The explicit profile's controls remain fixed on a cold connection.
            return HUGEL_EXECUTION.hold_for(control) is not None
        if target.bed_type == BED_TYPE_SMARTREST:
            return SMARTREST_EXECUTION.hold_for(control) is not None
        return (
            target.bed_type == BED_TYPE_LINAK
            and profile_route(entry_profile_id(target.entry.data)).variant in {
                LINAK_VARIANT_TEMPUR_RELAX, LINAK_VARIANT_BED_CONTROL_6_2,
            }
        )

    executing = [
        target
        for coordinator, side in targets
        for target in _command_targets(coordinator, side)
    ]
    return bool(executing) and all(map(declares, executing))


def _windowed_press(
    targets: list[tuple[BedTarget, str]], lease: HoldLease, control: str
) -> bool:
    """Route a press once, so its renewals follow it when capabilities change.

    A press of a control the bed declares no renewable hold for takes a window;
    the rest take the scheduler lease. A Good Vibe memory save, for one, makes
    its control a sustained press the moment it lands.
    """
    if len(targets) != 1:
        return not _declares_hold(targets, control)
    coordinator, side = targets[0]
    press = coordinator.hold_windows.get(side, lease.owner)
    if press is not None and press.generation >= lease.generation:
        return press.windowed
    if _declares_hold(targets, control):
        coordinator.hold_windows.remember(
            side,
            lease.owner,
            HoldWindow(control, lease.generation, math.inf, windowed=False, ended=True),
        )
        return False
    return True


async def _async_hold_window(
    hass: HomeAssistant,
    targets: list[tuple[BedTarget, str]],
    lease: HoldLease,
    run: Callable[[HoldWindow], Awaitable[None]],
) -> None:
    """Hold a control that declares no renewable hold until its renewals stop.

    The hold is the bounded one ``hold_control`` always runs, so the bed gets
    the same frames. A renewal (same owner, generation and control) only moves
    the deadline and writes nothing. When the deadline passes, the commands
    this press started are cancelled as a STOP cancels them, so each runs its
    release, and nothing else is touched; one not yet started never starts.
    """
    if len(targets) != 1:
        raise invalid("hold_one_bed")
    coordinator, side = targets[0]
    now = asyncio.get_running_loop().time()
    window = coordinator.hold_windows.get(side, lease.owner)
    if window is not None and window.generation >= lease.generation:
        if window.generation > lease.generation or window.control not in (None, lease.action):
            raise invalid("hold_ended")
        # A renewal in flight when the hold ended moves nothing.
        if not window.ended and not window.expired:
            window.deadline = now + lease.duration_s
        return
    window = HoldWindow(lease.action, lease.generation, now + lease.duration_s)
    coordinator.hold_windows.remember(side, lease.owner, window)
    # A dropped caller (a closed dashboard) must not take the deadline with it.
    task = hass.async_create_background_task(
        _run_hold_window(window, run), "adjustable_bed hold window"
    )
    await asyncio.shield(task)


async def _run_hold_window(
    window: HoldWindow, run: Callable[[HoldWindow], Awaitable[None]]
) -> None:
    loop = asyncio.get_running_loop()
    hold = asyncio.ensure_future(run(window))
    try:
        while not hold.done():
            remaining = window.deadline - loop.time()
            if remaining <= 0:
                _LOGGER.debug("Held %s stopped renewing; ending its hold", window.control)
                window.cancel()
                break
            await asyncio.wait((hold,), timeout=remaining)
        await asyncio.wait((hold,))
        if not hold.cancelled():
            hold.result()
    except asyncio.CancelledError:
        # Shutdown or unload: the hold must not outlive its deadline keeper.
        hold.cancel()
        raise
    finally:
        window.ended = True


def _require_held_control(
    target: BedChild, controller: BedController, control: str
) -> None:
    """Reject a control the target's controller does not declare, listing valid ones."""
    options = controller.held_control_options
    if not options:
        raise invalid("held_controls_not_supported", device_name=target.name)
    if any(
        spec.key == control and spec.enforce_confirmation
        for spec in controller.controller_button_specs
    ):
        # A hold carries no confirmation.
        raise invalid("button_confirmation_required")
    if control not in options:
        raise invalid("held_control_not_supported", device_name=target.name, control=control, valid_controls=", ".join(options))


def _require_hold_topology(targets: list[tuple[BedTarget, str]]) -> None:
    """A sequential link cannot sustain Both, before any lease reservation."""
    if any(
        isinstance(coordinator, PairedBedCoordinator)
        and side == SIDE_BOTH
        and coordinator.connection_mode == "sequential"
        for coordinator, side in targets
    ):
        raise invalid(
            "hold_needs_concurrent",
        )


async def _hold_targets(
    targets: list[tuple[BedTarget, str]],
    control: str,
    duration_ms: int,
    *,
    lease: HoldLease | None = None,
    admissions: Sequence[_CommandAdmission] | None = None,
    window: HoldWindow | None = None,
    confirmed: bool = False,
) -> None:
    """Preflight the whole selection before starting any held write sequence."""
    children = [child for parent, side in targets for child in _command_targets(parent, side)]
    bob_batch = len(children) > 1 and any(child.bed_type == BED_TYPE_BOBPOWERBASE for child in children)
    bounded_catalog = lease is None and all(
        child.bed_type == BED_TYPE_BOBPOWERBASE or (
            child.bed_type == BED_TYPE_LINAK
            and profile_route(entry_profile_id(child.entry.data)).variant == LINAK_VARIANT_TEMPUR_RELAX
        )
        for child in children
    )
    if not bounded_catalog:
        _require_hold_topology(targets)
    shared_receivers: set[int] = set()

    def validate_request(target: BedChild, controller: BedController) -> None:
        _require_held_control(target, controller, control)
        if lease is not None:
            _require_hold_execution(target, controller, control)
        # An explicitly capped lease uses its execution ceiling at validation
        # and dispatch. Finite requests keep their requested duration.
        duration = (
            _hold_ceiling(controller, duration_ms)
            if lease is not None and controller.execution.max_hold_ms is not None
            else duration_ms
        )
        controller.validate_hold_control(control, duration)
        if not confirmed and controller.hold_control_requires_confirmation(control, duration) is True:
            raise invalid("confirmation_required", action="save the preset")

    def check(target: BedChild, controller: BedController) -> None:
        validate_request(target, controller)
        if isinstance(target, SingleAddressSideCoordinator) and any(
            spec.shared_across_sides
            and spec.hold is not None
            and control in (spec.hold.up_control, spec.hold.down_control)
            for spec in controller.motor_control_specs
        ):
            shared_receivers.add(_plan_key(target))

    # A STOP during any per-side capability/connect wait owns the event that
    # was current when the user pressed. Capture before _preflight_each awaits.
    if admissions is None:
        admissions = _capture_hold_admissions(targets, control)
    receivers = {getattr(child, "operation_identity", id(child)) for child in children}
    submitted_holds = 0
    checked_links: dict[int, tuple[BedController, object, int]] = {}
    checked_routes: dict[int, str] = {}
    pending_replacements: dict[int, tuple[BedChild, frozenset[str], int]] = {
        id(parent): (parent, admission.resources, generation)
        for (parent, _), admission in zip(targets, admissions, strict=True)
        if isinstance(parent, AdjustableBedCoordinator)
        and (generation := admission.expected_replacement_generation) is not None
    }
    pending_admissions = {
        (parent, side): admission
        for (parent, side), admission in zip(targets, admissions, strict=True)
        if bob_batch or isinstance(parent, PairedBedCoordinator)
    }
    outgoing_holds = _OutgoingHolds.capture(targets, pending_admissions.items())
    selection = (
        _Selection.capture(targets) if bob_batch or len(receivers) > 1 or outgoing_holds else None
    )
    call_task = asyncio.current_task()
    if bob_batch:
        for child in children:
            if id(child) not in pending_replacements:
                scope = command_resources(_held_control_resource(child, control) or "motor:*")
                pending_replacements[id(child)] = (
                    child, scope, child.command_replacement_generation(scope),
                )

    def receiver(child: BedChild) -> AdjustableBedCoordinator:
        return child.inner if isinstance(child, SingleAddressSideCoordinator) else child

    def remember_link(child: BedChild, controller: BedController) -> None:
        if (session := controller.command_capability_session) is None:
            raise _bed_changed()
        checked_links[id(child)] = (controller, session, receiver(child).connection_generation)

    def check_live(child: BedChild, controller: BedController) -> None:
        live.preflight(child, controller)
        if bob_batch and child.bed_type == BED_TYPE_BOBPOWERBASE:
            remember_link(child, controller)
            from .beds.goodvibe.controller import GoodVibeController

            if isinstance(child, AdjustableBedCoordinator) and isinstance(controller, GoodVibeController):
                checked_routes[child.operation_identity] = "right" if controller.choices.side == 1 else "left"

    def require_pending_admissions() -> None:
        if (selection is not None and selection.stopped()) or any(
            child.command_replacement_generation(scope) != generation
            for child, scope, generation in pending_replacements.values()
        ):
            raise invalid("action_stopped")
        if any(
            _capture_command_admission(parent, side, admission.resources) != admission
            for (parent, side), admission in pending_admissions.items()
        ):
            raise invalid("action_stopped")

    def require_batch() -> None:
        # A held movement that has started keeps its own STOP and release.
        # Bob also needs its route checks at the delayed preset-save threshold.
        if selection is None or (
            not bob_batch and (submitted_holds or links is None or not links.pending)
        ):
            return
        require_pending_admissions()
        if not bob_batch:
            return
        for (parent, side), group, mode in zip(
            selection.targets, selection.children, selection.modes, strict=True,
        ):
            if _pair_mode(parent) != mode or tuple(map(id, _command_targets(parent, side))) != tuple(map(id, group)):
                raise _bed_changed()
            for child in group:
                if (link := checked_links.get(id(child))) is None:
                    continue
                controller, session, generation = link
                owner = receiver(child)
                if owner.connection_generation != generation:
                    raise _bed_changed()
                if (
                    child.controller is controller and controller.command_capability_session is session
                    and (child.is_connected or mode == PAIR_CONNECTION_MODE_SEQUENTIAL)
                ):
                    continue
                if (
                    mode != PAIR_CONNECTION_MODE_SEQUENTIAL or child.is_connected
                    or owner.last_disconnect_reason != "sequential_switch"
                ):
                    raise _bed_changed()

    def requires_live(controller: BedController) -> bool:
        # A Bob receiver's framing and ability to address Right can change
        # when it reconnects. Check the live link before writing to any bed.
        return controller.held_control_options_require_live is True or (
            bob_batch and controller._coordinator.bed_type == BED_TYPE_BOBPOWERBASE
        ) or (links is not None and links.requires_live(controller))

    def note_submission(submitted: bool) -> None:
        nonlocal submitted_holds
        submitted_holds += 1 if submitted else -1

    def check_live_hold(target: BedChild, controller: BedController) -> None:
        check(target, controller)
        require_batch()

    completed_shared_receivers: set[int] = set()

    links = (
        _LiveCommandChecks(targets, "hold", check_live_hold, on_submission=note_submission)
        if len(receivers) > 1 or outgoing_holds else None
    )
    live = _LiveCheck(check, links)

    async def hold_checked(controller: BedController) -> None:
        # Automatic link-slot fallback may have changed topology after admission.
        if not bounded_catalog:
            _require_hold_topology(targets)
        if window is not None:
            # Renewals stopped before this command began: start nothing.
            if window.lapsed:
                return
            if (context := current_command_context()) is not None:
                window.commands.append(context)
        if bob_batch and selection is not None:
            for (parent, _), group in zip(selection.targets, selection.children, strict=True):
                if not isinstance(parent, PairedBedCoordinator):
                    continue
                cycle = parent.sequential_cycle
                if cycle is None or cycle.task is not call_task or not parent.cycle_is_current(cycle):
                    continue
                for child in group:
                    if (link := checked_links.get(id(child))) is None or link[0] is controller:
                        continue
                    owner = receiver(child)
                    if (
                        child.controller is controller and owner.connection_creator_task is cycle.task
                        and owner.connection_generation == link[2] + 1
                    ):
                        # The one-link topology reopened this side itself. The
                        # live check above already validated the new controller.
                        remember_link(child, controller)
            require_batch()
        # A live hold already runs require_batch in the first-frame check.
        check_bob = bob_batch and not (links is not None and links.pending)
        with check_first_frame(require_batch) if check_bob else contextlib.nullcontext():
            await controller.hold_control(
                control, duration_ms if lease is None else _hold_ceiling(controller, duration_ms)
            )

    connection_holds = contextlib.ExitStack()
    preflighted: PreflightedSides = []

    async def preflight(selected: list[tuple[BedTarget, str]]) -> None:
        preflighted.extend(await _preflight_each(
            selected, check_live, require_live=requires_live,
            inspection=True, use_ready_link=True,
            retain_sequential_link=links.requires_live if links is not None else None,
            admit_retained_link=require_pending_admissions,
        ))

    try:
        if selection is not None:
            # Hold the receivers through preflight and dispatch. An older
            # command finishing in the meantime can rearm a paused idle timer.
            for owner in dict.fromkeys(receiver(child) for child in children):
                connection_holds.enter_context(owner.hold_command_connection())
        replacing_targets = {(parent, side) for parent, side, _, _ in outgoing_holds.sequential}
        await preflight(
            [target for target in targets if target not in replacing_targets] if replacing_targets else targets
        )
        if replacing_targets and (window is None or not window.lapsed):
            # Check the other receivers before ending a valid hold. Then validate
            # the replacement on the fresh link after the old cycle releases it.
            if links is not None:
                links.require_current()
            await outgoing_holds.release_sequential(
                require_batch if bob_batch else require_pending_admissions, validate_request,
            )
            await preflight([target for target in targets if target in replacing_targets])
        if links is not None:
            links.require_current()
        if (outgoing_holds.direct or outgoing_holds.concurrent) and (window is None or not window.lapsed):
            # Only retire the remaining holds once every selected link has passed
            # validation, including any sequential sides reopened above.
            await outgoing_holds.release_direct(require_pending_admissions)
            if links is not None:
                links.require_current()
        if replacing_targets:
            require_pending_admissions()
        hold = live.command(targets, hold_checked)
        for (coordinator, side), admission in zip(targets, admissions, strict=True):
            require_batch()
            if window is not None and window.lapsed:
                # Renewals stopped during preflight: never replace another command.
                break
            group = _command_targets(coordinator, side)
            if bob_batch or isinstance(coordinator, PairedBedCoordinator):
                pending_admissions.pop((coordinator, side), None)
            if checked_routes:
                admission = dataclasses.replace(
                    admission,
                    command_targets=CommandTargets(
                        {**admission.command_targets.selected, **checked_routes},
                        admission.command_targets.supports,
                    ),
                )
            for child in group:
                # Its own scheduler now owns cancellation for the side being
                # dispatched. Keep observing peers that have not been admitted.
                pending_replacements.pop(id(child), None)
            if isinstance(coordinator, SingleAddressPairedCoordinator) and any(
                _plan_key(target) in shared_receivers
                for target in group
            ):
                stop_epochs = {
                    id(child): admission.expected_stop_epochs.get(target_side)
                    for target_side, child in coordinator.targets_for(side)
                }

                async def hold_shared(
                    target: BedChild,
                    _stop_epochs: dict[int, int | None] = stop_epochs,
                ) -> None:
                    receiver = _plan_key(target)
                    # Skip the duplicate before its scheduler can reconnect the receiver.
                    if receiver in completed_shared_receivers:
                        return
                    await target.async_execute_controller_command(
                        track_held_control(getattr(target, "hass", None), control, hold),
                        cancel_running=True,
                        expected_stop_epoch=_stop_epochs[id(target)],
                        lease=lease,
                    )
                    if receiver in shared_receivers:
                        completed_shared_receivers.add(receiver)

                await coordinator.async_run_child_operation(
                    "hold control",
                    hold_shared,
                    side=side,
                    expected_pair_generations=admission.expected_pair_generations,
                    expected_stop_epochs=admission.expected_stop_epochs,
                )
                for child in group:
                    checked_links.pop(id(child), None)
                continue
            with _softide_hold_intent(group):
                await _execute_sided(
                    coordinator,
                    side,
                    track_held_control(getattr(coordinator, "hass", None), control, hold),
                    cancel_running=True,
                    resource=_held_control_resource(group[0], control),
                    admission=admission,
                    lease=lease,
                )
            for child in group:
                checked_links.pop(id(child), None)
    except (Exception, asyncio.CancelledError):
        await _release_preflighted(preflighted)
        raise
    else:
        # A stale scheduler admission is a normal no-op after STOP, so restore
        # the idle deadline on links opened during preflight on either path.
        await _release_preflighted(preflighted)
    finally:
        connection_holds.close()


def _alarm_request(call: ServiceCall) -> AlarmRequest:
    """Build the call's one alarm request, captured against one local time."""
    data = call.data
    enabled = data[ATTR_ENABLED]
    alarm_time = data.get(ATTR_TIME)
    if enabled and alarm_time is None:
        raise invalid("alarm_time_required")
    if alarm_time is not None and (alarm_time.second or alarm_time.microsecond):
        raise invalid("alarm_time_whole_minutes")
    optional = {name: data[name] for name in ALARM_OPTIONAL_FIELDS if name in data}
    if "weekdays" in optional:
        optional["weekdays"] = tuple(sorted({ALARM_WEEKDAYS.index(day) for day in optional["weekdays"]}))
    return AlarmRequest(
        enabled=enabled,
        hour=alarm_time.hour if alarm_time is not None else 0,
        minute=alarm_time.minute if alarm_time is not None else 0,
        reference_time=dt_util.now(),
        time_provided=alarm_time is not None,
        slot_provided=ATTR_SLOT in data,
        **optional,
    )


def _check_alarm(
    device_name: str, controller: BedController, alarm: AlarmRequest, given: Collection[str]
) -> AlarmRequest:
    """Validate one physical target's alarm and return it with its defaults filled in."""
    capability = controller.alarm_capability
    if capability is None:
        raise invalid("alarm_not_supported", device_name=device_name)
    if capability.requires_slot and "slot" not in given:
        raise invalid("alarm_slot_required", device_name=device_name)
    for name in given:
        if not capability.accepts(name):
            raise invalid("alarm_option_not_supported", device_name=device_name, option=name)
    wake_action = alarm.wake_action if "wake_action" in given else None
    if wake_action is not None and wake_action not in capability.wake_actions:
        raise invalid("alarm_wake_action_not_supported", device_name=device_name, wake_action=wake_action, wake_actions=", ".join(capability.wake_actions))
    schedule = alarm.enabled or (alarm.time_provided and capability.writes_disabled_schedule)
    if (
        schedule
        and capability.requires_wake_action
        and wake_action is None
        and "mattress_side" not in given
    ):
        raise invalid("alarm_wake_action_required", device_name=device_name)
    limits = (
        ("slot", alarm.slot, capability.first_slot, capability.slots),
        ("head_massage_level", alarm.head_massage_level, 0, capability.massage_levels),
        ("foot_massage_level", alarm.foot_massage_level, 0, capability.massage_levels),
        ("massage_intensity", alarm.massage_intensity, 1, capability.massage_intensities),
        *((axis, getattr(alarm, axis), low, high) for axis, low, high in capability.position_limits),
    )
    for name, value, low, high in limits:
        if name == "slot" and capability.live_slots:
            continue  # The controller admits the exact identity during check_alarm.
        if name in given and not low <= value <= high:
            raise invalid("alarm_value_out_of_range", device_name=device_name, option=name, min=str(low), max=str(high))
    if "massage_duration" in given and alarm.massage_duration not in capability.massage_durations:
        raise invalid("alarm_massage_duration_not_supported", device_name=device_name, durations=", ".join(map(str, capability.massage_durations)))
    if "duration" in given and alarm.duration not in capability.durations:
        raise invalid("alarm_duration_not_supported", durations=", ".join(map(str, capability.durations)))
    if "sleep_timer" in given and alarm.sleep_timer not in capability.sleep_timers:
        raise invalid("alarm_sleep_timer_not_supported", device_name=device_name, durations=", ".join(map(str, capability.sleep_timers)))
    if "massage_zone" in given and alarm.massage_zone not in capability.massage_zones:
        raise invalid("alarm_massage_zone_not_supported", device_name=device_name, zone=str(alarm.massage_zone))
    if "mattress_side" in given and alarm.mattress_side not in capability.mattress_sides:
        raise invalid("alarm_mattress_side_not_supported", device_name=device_name, mattress_side=str(alarm.mattress_side))
    if "sound" in given and alarm.sound not in capability.sounds:
        raise invalid("alarm_sound_not_supported", device_name=device_name, sound=alarm.sound)
    for name, value, choices in (
        ("light_effect", alarm.light_effect, capability.light_effects),
        ("light_color", alarm.light_color, capability.light_colors),
        ("massage_mode", alarm.massage_mode, capability.massage_modes),
        ("light_duration", alarm.light_duration, capability.light_durations),
    ):
        if name in given and value not in choices:
            raise invalid("alarm_option_not_supported", device_name=device_name, option=name)
    resolved = _with_bed_defaults(alarm, capability, given)
    if (
        schedule
        and resolved.wake_action in capability.confirm_actions
        and not resolved.confirm_custom_position
    ):
        raise invalid("alarm_confirmation_required", device_name=device_name)
    controller.validate_alarm(resolved)
    return resolved


def _with_bed_defaults(
    alarm: AlarmRequest, capability: AlarmCapability, given: Collection[str]
) -> AlarmRequest:
    """Fill in the bed's own default for each choice the caller left out."""
    defaults: dict[str, object] = {}
    # A mattress topper alarm has no wake action, so none is filled in for it.
    bed_alarm = "mattress_side" not in given
    for name, choices in (
        ("wake_action", capability.wake_actions if bed_alarm else ()),
        ("sound", capability.sounds),
        ("massage_duration", capability.massage_durations),
        ("massage_zone", capability.massage_zones if capability.default_massage_zone else ()),
    ):
        if name not in given and choices:
            defaults[name] = choices[0]
    if "massage_intensity" not in given:
        zone = defaults.get("massage_zone", alarm.massage_zone)
        intensity = next(
            (level for name, level in capability.massage_zone_default_intensities if name == zone),
            capability.default_massage_intensity,
        )
        if intensity is not None:
            defaults["massage_intensity"] = intensity
    return dataclasses.replace(alarm, **defaults) if defaults else alarm


# Values of set_alarm fields that ask nothing of the bed.
_ALARM_NOTHING: Final[dict[str, object]] = {
    ATTR_WEEKDAYS: [],
    ATTR_MASSAGE: False,
    "light": False,
    "gentle_wake": False,
}


async def handle_set_alarm(call: ServiceCall) -> None:
    """Validate one alarm on every physical target, then write it to each."""
    alarm = _alarm_request(call)
    # No repeat days, no massage and no light ask nothing of a bed without
    # those options, so a bed is not refused for them.
    given = [
        name
        for name in ALARM_OPTIONAL_FIELDS
        if name in call.data
        and (name not in _ALARM_NOTHING or call.data[name] != _ALARM_NOTHING[name])
    ]
    targets = _primary_app_targets(_call_targets(call), "alarm")

    route = _profile_route(
        targets,
        {
            BED_TYPE_ZSERIES: "zseries",
            "betterliving2": "betterliving2",
            BED_TYPE_SYMPHONY: "symphony",
            BED_TYPE_ULTRAMATIC_SMART_BED: "ultramatic",
        },
        SERVICE_SET_ALARM,
    )
    if route == "betterliving2":
        from .beds.keeson.betterliving2_services import set_alarm

        await set_alarm(call, alarm, given)
        return
    if route == "ultramatic":
        # Its fenced A/AB/B plans capture every target before their first await.
        from .beds.ultramatic.services import set_ultramatic_alarm

        await set_ultramatic_alarm(call, alarm, given)
        return
    if route == "symphony":
        # Symphony reads the current alarm table live before rewriting one side.
        from .beds.symphony.services import set_symphony_alarm

        await set_symphony_alarm(call, alarm, given)
        return
    if route == "zseries":
        zseries = _Selection.capture(targets, primary_feature="alarm")
        await async_import_modules(call.hass, "beds.serenity.services")
        from .beds.serenity.services import _execute_zseries_alarm

        # Z-Series alarms exist only after a live manufacturer read. The options
        # are checked on every target, connecting where needed, before anything
        # is scheduled.
        def admit_zseries() -> None:
            zseries.require_unchanged(call)
            if zseries.stopped():
                raise _AlarmWriteStopped

        async def write_zseries(controller: BedController) -> None:
            request = _check_alarm(controller._coordinator.name, controller, alarm, given)
            with contextlib.suppress(_AlarmWriteStopped), check_first_frame(admit_zseries):
                await controller.configure_alarm(request)

        def check_zseries(controller: BedController) -> None:
            _check_alarm(controller._coordinator.name, controller, alarm, given)

        await _execute_zseries_alarm(
            call, write_zseries, validate=check_zseries, stopped=zseries.stopped
        )
        return

    selection = _Selection.capture(targets, primary_feature="alarm")
    alarm_targets = [child for group in selection.children for child in group]
    if any(child.bed_type == BED_TYPE_MINAMOTO for child in alarm_targets) and len(
        {_plan_key(child) for child in alarm_targets}
    ) > 1:
        # Minamoto checks the sibling slot and receiver on the link that writes.
        raise invalid("single_command_target_required")
    # ComfortBase ORE uses intensity alone. Even an explicit false would conflict with an
    # intensity supplied to this call. Reject it before preparing any target.
    if ATTR_MASSAGE in call.data:
        for group in selection.children:
            for child in group:
                if child.bed_type == BED_TYPE_COMFORTBASE_ORE:
                    raise invalid("alarm_option_not_supported", device_name=child.name, option=ATTR_MASSAGE)
    # Each physical side's scheduling and any options that need a live read.
    plans: dict[int, AlarmCapability] = {}
    live_capabilities: set[int] = set()
    prepared_records: dict[int, tuple[int, int]] = {}

    def validate_alarm(target: BedChild, controller: BedController) -> AlarmRequest:
        request = _check_alarm(target.name, controller, alarm, given)
        if (identity := prepared_records.get(id(target))) is not None:
            request = dataclasses.replace(request, record_identity=identity)
            if controller.alarm_record_identity(request) != identity:
                raise _bed_changed()
        return request

    # Released sequential pairs require Yoga in both saved capability snapshots,
    # on both preparation links and again at each write. Never relax the first
    # check for a missing report: it would admit new partial writes.
    sequential_yoga = [
        child for (parent, side), group in zip(selection.targets, selection.children, strict=True)
        if alarm.wake_action == "yoga" and side == SIDE_BOTH and isinstance(parent, PairedBedCoordinator)
        and _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL and _can_check_sequential_yoga(parent)
        for child in group
    ]

    def alarm_needs_live(controller: BedController) -> bool:
        return controller.command_capabilities_require_live("alarm") is True or (
            alarm.wake_action == "yoga" and controller.command_capabilities_require_live("yoga") is True
            and not any(child.capability_controller is controller for child in sequential_yoga)
        )

    links = _LiveCommandChecks(targets, alarm_needs_live, validate_alarm)

    async def check(target: BedChild, controller: BedController) -> None:
        if controller.alarm_capability_requires_live is True:
            await controller.async_prepare_alarm_capability()
        if links.requires_live(controller):
            identity = await controller.prepare_alarm_capability(alarm)
            if identity is not None:
                prepared_records[id(target)] = identity
        capability = controller.alarm_capability
        if capability is None:
            raise invalid("alarm_not_supported", device_name=target.name)
        needs_live_massage = alarm.massage and capability.massage_requires_live_check
        options = [name for name in given if name != ATTR_MASSAGE] if needs_live_massage else given
        _check_alarm(target.name, controller, alarm, options)
        if needs_live_massage:
            live_capabilities.add(id(target))
        if not alarm.enabled and capability.time_to_turn_off and ATTR_TIME not in call.data:
            raise invalid("alarm_time_required_to_turn_off", device_name=target.name)
        plans[id(target)] = capability
        links.record(target, controller)

    langjue_addresses = {
        child.address
        for children in selection.children
        for child in children
        if child.bed_type == BED_TYPE_LANGJUE
    }
    async with contextlib.AsyncExitStack() as transaction:
        await transaction.enter_async_context(_defer_target_capability_reloads(selection.targets))

        if langjue_addresses:
            await async_import_modules(call.hass, "beds.langjue")
            from .beds.langjue import reserve_alarm_receivers

            transaction.enter_context(reserve_alarm_receivers(call.hass, langjue_addresses))

        preflighted = await _preflight_each(
            targets, check,
            require_live=lambda controller: (
                controller.alarm_capability_requires_live is True or links.requires_live(controller)
            ),
            retain_sequential_link=links.requires_live,
        )
        try:
            finished = await _write_checked_alarms(
                call, selection, plans, live_capabilities, alarm, given, links,
                validate_alarm, prepared_records,
            )
        except BaseException:
            await _release_preflighted(preflighted)
            raise
        if not finished:
            # STOP won: hand the links opened for the check back to their idle timer.
            await _release_preflighted(preflighted)


@dataclass(frozen=True, slots=True)
class _CheckedSession:
    """The checked alarm request and its receiver session."""

    controller: BedController
    generation: object
    request: AlarmRequest


class _AlarmWriteStopped(Exception):
    """A selected bed received STOP before the setting was submitted."""


def _connection_generation(child: BedChild) -> object:
    """Return the side's connection generation; each new connection advances it."""
    return None if isinstance(child, SingleAddressSideCoordinator) else child.connection_generation


async def _write_checked_alarms(
    call: ServiceCall,
    selection: _Selection,
    plans: Mapping[int, AlarmCapability],
    live_capabilities: Collection[int],
    alarm: AlarmRequest,
    given: Collection[str],
    links: _LiveCommandChecks,
    validate_prepared: Callable[[BedChild, BedController], AlarmRequest],
    prepared_records: Mapping[int, tuple[int, int]],
) -> bool:
    """Prepare every side, verify the whole selection, then write each target.

    Every write verifies the whole selection again once it owns its link.
    Returns False when a STOP ended the call early: one before the first
    write leaves every bed unwritten, one during the writes skips the rest.
    """
    call_task = asyncio.current_task()
    groups = list(zip(selection.targets, selection.children, strict=True))
    sessions: dict[int, _CheckedSession] = {}
    if not selection.stopped():
        links.require_current()
        sessions.update({
            id(child): _CheckedSession(
                controller, _connection_generation(child), validate_prepared(child, controller),
            )
            for child, (controller, _session) in links.pending.items()
        })
    same_cycle = {
        id(child): child.bed_type
        for (parent, _), group in groups
        if _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL
        for child in group
        if child.bed_type in (BED_TYPE_LANGJUE, BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS)
    }
    if same_cycle and sum(map(len, selection.children)) > 1:
        # These receivers must be written on the link that checked their records.
        if BED_TYPE_LANGJUE in same_cycle.values():
            raise invalid("langjue_alarm_sequential")
        raise invalid("single_command_target_required")

    # Beds that read their stored alarms, and every side of a combined bed, are
    # prepared on a live link before anything is written.
    multiple_receivers = len({child.operation_identity for _, group in groups for child in group}) > 1

    def check_table(plan: AlarmCapability) -> bool:
        return plan.live_check or (multiple_receivers and plan.batch_live_check)

    prepare: list[tuple[BedTarget, str, BedChild]] = []
    for (parent, side), group in groups:
        combined = len({child.operation_identity for child in group}) > 1
        for child in group:
            if id(child) not in sessions and id(child) not in same_cycle and (
                id(child) in live_capabilities or check_table(plans[id(child)]) or combined
            ) and all(
                child is not other for _, _, other in prepare
            ):
                prepare.append((parent, _child_side(parent, side, child), child))

    def step(
        run: Callable[[BedController, AlarmCapability], Awaitable[None]],
    ) -> Callable[[BedController], Coroutine[Any, Any, None]]:
        async def execute(controller: BedController) -> None:
            capability = controller.alarm_capability
            if capability is None:
                raise AlarmError(
                    "alarm_lost", "This bed no longer reports an alarm; reload it and try again"
                )
            await run(controller, capability)

        return _family_command(BedController, execute)

    async def prepare_side(parent: BedTarget, side: str, child: BedChild) -> None:
        plan = plans[id(child)]

        async def check_live(controller: BedController, _capability: AlarmCapability) -> None:
            if id(child) in live_capabilities:
                await controller.prepare_alarm_capability(alarm)
            request = _check_alarm(child.name, controller, alarm, given)
            if check_table(plan):
                await controller.check_alarm(request)
            # Fixed-capacity slots can still need a reported-record stamp.
            identity = controller.alarm_record_identity(request)
            if plan.live_slots and request.mattress_side is None and identity is None:
                raise _bed_changed()
            sessions[id(child)] = _CheckedSession(
                controller,
                _connection_generation(child),
                dataclasses.replace(request, record_identity=identity),
            )

        # One side at a time, and a read never preempts movement: a failed
        # check is not a reason to stop anything.
        await _execute_alarm_step(parent, side, step(check_live), plan, cancel_running=False)

    def require_record(child: BedChild, session: _CheckedSession) -> None:
        identity = session.request.record_identity
        if identity is not None:
            with controller_side_scope(child):
                if session.controller.alarm_record_identity(session.request) != identity:
                    raise _bed_changed()

    def unchanged(skip: Collection[int]) -> bool:
        """Verify every selected side; False when a STOP reached one.

        ``skip`` holds sides already written, or writing now, whose link this
        call may have changed itself.
        """
        selection.require_unchanged(call)
        if selection.stopped():
            return False
        links.require_current()
        for (parent, _side), group in groups:
            sequential = _pair_mode(parent) == PAIR_CONNECTION_MODE_SEQUENTIAL
            for child in group:
                session = sessions.get(id(child))
                if session is None or id(child) in skip:
                    continue
                if _connection_generation(child) != session.generation:
                    raise _bed_changed()
                if child.is_connected or ready_disconnected_transport(child):
                    require_record(child, session)
                    continue
                # A sequential pair releases each side after its check.
                if sequential and child.last_disconnect_reason == "sequential_switch":
                    continue
                raise _bed_changed()
        return True

    def require_write_session(
        parent: BedTarget, group: tuple[BedChild, ...], controller: BedController
    ) -> BedChild:
        """Return the side writing on ``controller``, if it writes on its checked session."""
        checked = [item for item in group if id(item) in sessions]
        owner = next(
            (item for item in checked if sessions[id(item)].controller is controller), None
        )
        if owner is not None or not checked:
            return owner or next(
                (item for item in group if item.controller is controller), group[0]
            )
        # Only the sequential cycle of this call may open a new session.
        child = next((item for item in checked if item.controller is controller), None)
        cycle = parent.sequential_cycle if isinstance(parent, PairedBedCoordinator) else None
        if (
            child is not None
            and cycle is not None
            and cycle.task is call_task
            and isinstance(parent, PairedBedCoordinator)
            and parent.cycle_is_current(cycle)
            and not isinstance(child, SingleAddressSideCoordinator)
            and child.connection_creator_task is cycle.task
            and _connection_generation(child)
            == cast("int", sessions[id(child)].generation) + 1
        ):
            return child
        raise _bed_changed()

    written: set[int] = set()
    stopped = False

    def write(
        parent: BedTarget, group: tuple[BedChild, ...]
    ) -> Callable[[BedController], Coroutine[Any, Any, None]]:
        async def configure(controller: BedController, _capability: AlarmCapability) -> None:
            nonlocal stopped
            child = require_write_session(parent, group, controller)
            skip = {*written, id(child)}
            # Verify the whole selection again once this side owns its link.
            if stopped or not unchanged(skip):
                stopped = True
                return
            links.require_writer(controller)
            needs_live_options = id(child) in live_capabilities
            if needs_live_options:
                await controller.prepare_alarm_capability(alarm)
                if not unchanged({*written, id(child)}):
                    stopped = True
                    return
            # Check the request again on the controller that actually writes.
            request = _check_alarm(child.name, controller, alarm, given)
            # The writing controller verifies its own stamp when applying it.
            if (
                (session := sessions.get(id(child))) is not None
                and (identity := session.request.record_identity) is not None
            ):
                request = dataclasses.replace(request, record_identity=identity)
            if id(child) in same_cycle:
                await controller.check_alarm(request)
                request = dataclasses.replace(
                    request, record_identity=controller.alarm_record_identity(request)
                )
            if _capability.live_slots and request.mattress_side is None and request.record_identity is None:
                raise _bed_changed()
            # A live check read this side's own session too, so verify it with the others.
            admitted = written if needs_live_options else skip

            def admit_first_setting() -> None:
                if not unchanged(admitted):
                    raise _AlarmWriteStopped

            def submitted_setting(submitted: bool) -> None:
                # A receiver may refresh its prepared list immediately after this write.
                if submitted:
                    written.add(id(child))
                    links.finished(controller)
                else:
                    written.discard(id(child))
                    links.record(child, controller)

            try:
                with (
                    check_first_frame(
                        admit_first_setting,
                        on_submission=submitted_setting if id(child) in prepared_records else None,
                    ) as admit,
                    ALARM_WRITE_ADMISSION.set(admit),
                ):
                    await controller.configure_alarm(request)
            except _AlarmWriteStopped:
                stopped = True
                return
            written.add(id(child))
            links.finished(controller)

        return step(configure)

    async def check_linked(_controller: BedController, _capability: AlarmCapability) -> None:
        # The topology checks all reserved receivers before invoking this callback.
        return None

    with contextlib.ExitStack() as held:
        # Keep checked links up until written, whatever the idle setting.
        for _, _, child in prepare:
            held.enter_context(child.hold_command_connection())
        for (parent, side), group in groups:
            if len(group) > 1 and any(child.bed_type == BED_TYPE_LANGJUE for child in group):
                if selection.stopped():
                    return False
                await _execute_alarm_step(
                    parent, side, step(check_linked), plans[id(group[0])], cancel_running=False
                )
        for parent, side, child in prepare:
            if selection.stopped():
                return False
            await prepare_side(parent, side, child)
        if any(id(child) not in sessions for _, _, child in prepare):
            return False

        for (parent, side), group in groups:
            if not unchanged(written):
                return False
            await _execute_alarm_step(parent, side, write(parent, group), plans[id(group[0])])
            if stopped:
                return False
            written.update(id(child) for child in group)
    return True


async def _execute_alarm_step(
    parent: BedTarget,
    side: str,
    command: Callable[[BedController], Coroutine[Any, Any, None]],
    plan: AlarmCapability,
    *,
    cancel_running: bool | None = None,
) -> None:
    """Run one alarm step, owning the STOP state current right now."""
    resources = ALL_COMMAND_RESOURCES if plan.resource is None else (plan.resource,)
    await _execute_sided_translated(
        parent,
        side,
        command,
        cancel_running=plan.cancel_running if cancel_running is None else cancel_running,
        resource=plan.resource,
        admission=_capture_command_admission(parent, side, resources),
    )


async def handle_sync_clock(call: ServiceCall) -> None:
    """Synchronize each targeted device clock to Home Assistant's local time."""
    targets = _call_targets(call)

    async def sync(controller: BedController) -> None:
        await controller.sync_clock()

    def once(
        command: Callable[[BedController], Coroutine[Any, Any, None]],
    ) -> Callable[[BedController], Coroutine[Any, Any, None]]:
        synced: set[int] = set()

        async def sync_once(controller: BedController) -> None:
            # Both sides of a one-receiver bed share its coordinator and clock.
            receiver = id(controller._coordinator)
            if receiver not in synced:
                await command(controller)
                synced.add(receiver)

        return sync_once

    if _profile_route(targets, {BED_TYPE_ZSERIES: "zseries"}, SERVICE_SYNC_CLOCK):
        await async_import_modules(call.hass, "beds.serenity.services")
        from .beds.serenity.services import _execute_zseries_alarm

        # Z-Series clocks live on the alarm page, gated by a live manufacturer read.
        await _execute_zseries_alarm(call, once(sync))
        return

    def check(target: BedChild, controller: BedController) -> None:
        if not controller.supports_clock_sync:
            raise invalid("clock_sync_not_supported", device_name=target.name)

        controller.validate_clock_sync()

    admissions = [
        _capture_command_admission(coordinator, side, ("configuration",))
        for coordinator, side in targets
    ]
    links = _LiveCommandChecks(targets, "clock", check)
    live = _LiveCheck(check, links)
    async with _defer_target_capability_reloads(targets):
        preflighted = await _preflight_each(
            targets, live.preflight,
            require_live=links.requires_live, retain_sequential_link=links.requires_live,
        )
        command = once(live.command(targets, sync))
        unwritten = _operation_marks(preflighted)
        try:
            links.require_current()
            for (coordinator, side), admission in zip(targets, admissions, strict=True):
                inspection = any(
                    child.bed_type in {BED_TYPE_EASY_REST, BED_TYPE_HARLEQUIN}
                    for child in _command_targets(coordinator, side)
                )
                await _execute_sided_translated(
                    coordinator,
                    side,
                    command,
                    cancel_running=False,
                    resource="configuration",
                    admission=admission,
                    inspection=inspection,
                )
        except Exception, asyncio.CancelledError:
            await _release_preflighted(preflighted)
            raise
        _resume_unwritten(unwritten)


# English text of the support-bundle notifications, used when no translation loads.
_NOTICES: Final = {
    "support_bundle_ready_title": "Adjustable bed: support bundle ready",
    "support_bundle_ready_message": (
        "[**Download the support bundle**]({url})\n\n"
        "Bluetooth messages captured: {count}, over {seconds} seconds.\n\n"
        "Next, attach the file to your bug report or bed support request. The download "
        "link works for one hour or until Home Assistant restarts; the file stays saved "
        "at `{path}`."
    ),
    "support_bundle_warnings": "**While capturing:**",
    "support_bundle_no_logs_title": "Adjustable bed: this bundle will have no logs",
    "support_bundle_no_logs_message": (
        "The capture is running anyway, so you will still get a bundle with the Bluetooth details."
    ),
    "support_bundle_timeout_title": "Adjustable bed: support bundle timed out",
    "support_bundle_timeout_message": (
        "The capture for {address} did not finish within {seconds} seconds. Move the bed "
        "closer to its Bluetooth adapter or proxy, then run the action again."
    ),
    "support_bundle_failed_title": "Adjustable bed: support bundle failed",
    "support_bundle_failed_message": (
        "The support bundle for {address} could not be created. Check the Home Assistant "
        "log for details, then run the action again."
    ),
}


async def _notice(hass: HomeAssistant, key: str, **placeholders: object) -> str:
    """Return one support-bundle notification text in the user's language."""
    from homeassistant.helpers.translation import async_get_translations

    translations = await async_get_translations(
        hass, hass.config.language, "exceptions", {DOMAIN}
    )
    template = translations.get(f"component.{DOMAIN}.exceptions.{key}.message", _NOTICES[key])
    return template.format(**placeholders)


async def handle_generate_support_bundle(call: ServiceCall) -> None:
    """Handle generate_support_bundle service call."""
    hass = call.hass
    from homeassistant.components.persistent_notification import (
        async_create,
        async_dismiss,
    )

    # support_bundle imports support_report.
    await async_import_modules(hass, "support_bundle")
    from .support_bundle import generate_support_bundle, save_support_bundle
    from .support_report import async_check_log_file, build_missing_log_notice

    device_ids = call.data.get(CONF_DEVICE_ID, [])
    target_address = call.data.get(ATTR_TARGET_ADDRESS)
    capture_duration = call.data.get(ATTR_CAPTURE_DURATION, DEFAULT_CAPTURE_DURATION)
    include_logs = call.data.get(ATTR_INCLUDE_LOGS, True)

    address: str | None = None
    coordinator: BedChild | None = None
    entry: ConfigEntry | None = None
    selected_device_id: str | None = None

    if target_address:
        from .config_flow import is_valid_mac_address

        address = str(target_address).upper().replace("-", ":")
        if not is_valid_mac_address(address):
            raise invalid("invalid_mac_address", address=str(target_address))
        _LOGGER.info(
            "Generating support bundle for unconfigured device at %s",
            address,
        )
    elif device_ids:
        if len(device_ids) > 1:
            raise invalid("multiple_device_targets_not_supported")
        # str() narrows the untyped service-call value for the str-typed parameter
        selected_device_id = str(device_ids[0])
        target = _get_support_bundle_target_from_device(hass, selected_device_id)
        if target is not None:
            address, coordinator, entry = target
            # By address only: the device name is typed text the bundle leaves out.
            _LOGGER.info("Generating support bundle for configured device at %s", address)
        else:
            raise _missing_device_error(selected_device_id)
    else:
        raise invalid("missing_target")

    assert address is not None

    if any(
        candidate.data.get(CONF_BED_TYPE) == BED_TYPE_HOMELINK
        and candidate.data.get(CONF_ADDRESS) == address
        for candidate in hass.config_entries.async_entries(DOMAIN)
    ):
        raise invalid("homelink_capture")

    # Probe the log file before capturing. The capture runs for minutes, and a
    # bundle without logs is missing the evidence that matters most for
    # connection problems, so warn while the user can still fix it and re-run
    # rather than only telling them afterwards (issue #385).
    log_notification_id = f"adjustable_bed_support_bundle_logs_{address.replace(':', '_').lower()}"
    # Only retract a notice this invocation still owns. The id is
    # address-stable on purpose, so a later run can clear a stale warning left
    # by an earlier one; per-invocation ids would lose that. The cost is that
    # overlapping captures share the id, so record who raised it last and let
    # only that invocation retract it. A later capture that re-raises the notice
    # takes ownership, and the earlier one then leaves it alone.
    log_notice_token = object()
    owns_log_notice = False
    # What the probe concluded, kept so the finished-bundle notice can repeat the
    # guidance even when the capture itself reports something else (an empty file
    # comes back as "empty", not "unavailable") or never read the log at all.
    probe_reason: str | None = None
    probe_error: str | None = None
    if include_logs:
        try:
            # O_NONBLOCK does not make regular-file I/O asynchronous, so a
            # stalled network or FUSE mount can still block the open. This probe
            # runs before the capture's own timeout, so bound it here or the
            # service could hang without ever starting or reporting. The
            # executor thread stays blocked either way, but the service does not.
            log_check = await asyncio.wait_for(async_check_log_file(hass), _LOG_PROBE_TIMEOUT)
        except TimeoutError:
            # Inconclusive, not proof of a wedged path: Home Assistant's shared
            # executor can be saturated enough that the job never started. Say
            # nothing and change nothing - the capture performs its own read and
            # reports what it actually found. Disabling logs here would drop them
            # from a minutes-long capture over a five-second queue delay.
            _LOGGER.warning(
                "Timed out checking whether %s is readable; capturing anyway",
                hass.config.path("home-assistant.log"),
            )
            log_check = None
        if log_check is not None:
            if log_check["available"]:
                # A previous run may have warned about missing logs, and that
                # warning is address-stable, so it would otherwise sit there
                # contradicting a bundle that does contain logs. Only clear it
                # when no capture still owns it: another logless capture may be
                # running right now and its warning is not stale.
                if not hass.data.get(_LOG_NOTICE_OWNERS, {}).get(log_notification_id):
                    async_dismiss(hass, log_notification_id)
            else:
                probe_reason = log_check["reason"]
                probe_error = log_check["error"]
                _LOGGER.warning(
                    "Support bundle for %s will not include logs: %s (%s)",
                    address,
                    log_check["path"],
                    probe_reason,
                )
                async_create(
                    hass,
                    build_missing_log_notice(log_check["reason"], log_check["error"], future=True)
                    + "\n\n"
                    + await _notice(hass, "support_bundle_no_logs_message"),
                    title=await _notice(hass, "support_bundle_no_logs_title"),
                    notification_id=log_notification_id,
                )
                hass.data.setdefault(_LOG_NOTICE_OWNERS, {}).setdefault(
                    log_notification_id, set()
                ).add(log_notice_token)
                owns_log_notice = True

    try:
        report = await asyncio.wait_for(
            generate_support_bundle(
                hass,
                address=address,
                capture_duration=capture_duration,
                include_logs=include_logs,
                coordinator=coordinator,
                entry=entry,
                device_id=selected_device_id,
            ),
            timeout=capture_duration + 120,
        )
        filepath = await hass.async_add_executor_job(
            save_support_bundle,
            hass,
            report,
            address,
        )

        download_url = register_download(hass, filepath)
        notification_count = len(report.get("notifications", []))
        evidence = report.get("evidence", {})
        evidence_warnings = evidence.get("warnings", [])
        warning_summary = ""
        if evidence_warnings:
            warning_summary = "\n\n" + await _notice(hass, "support_bundle_warnings") + "\n" + "\n".join(
                f"- {warning}" for warning in evidence_warnings
            )

        # A bundle without logs usually cannot explain why a command failed, and
        # the user only learns that after a maintainer asks for a second one. Say
        # it up front, at the moment they still have the bed in front of them.
        # The capture is the authority: it actually read the file, so a log that
        # appeared or filled up during the window really is usable whatever the
        # probe saw beforehand. The one carry-over is a file the probe measured
        # as empty, which the capture reports as "empty" rather than
        # "unavailable" but which is still unusable.
        log_status = evidence.get("log_capture_status")
        logs_missing = include_logs and (
            log_status == "unavailable" or (log_status == "empty" and probe_reason == "empty_file")
        )
        logging_notice = ""
        if logs_missing:
            log_error = evidence.get("log_capture_error") or probe_error
            _LOGGER.warning(
                "Support bundle for %s was generated without logs: %s",
                address,
                log_error or "the Home Assistant log file could not be read",
            )
            logging_notice = "\n\n" + build_missing_log_notice(
                evidence.get("log_capture_reason") or probe_reason, log_error
            )

        async_create(
            hass,
            await _notice(
                hass,
                "support_bundle_ready_message",
                url=download_url,
                path=filepath,
                count=notification_count,
                seconds=capture_duration,
            )
            + logging_notice
            + warning_summary,
            title=await _notice(hass, "support_bundle_ready_title"),
            notification_id=f"adjustable_bed_support_bundle_{address.replace(':', '_').lower()}",
        )
        _LOGGER.info("Support bundle saved to %s", filepath)
    except TimeoutError:
        _LOGGER.exception(
            "Support bundle generation timed out after %d seconds for %s",
            capture_duration + 120,
            address,
        )
        async_create(
            hass,
            await _notice(
                hass,
                "support_bundle_timeout_message",
                address=address,
                seconds=capture_duration + 120,
            ),
            title=await _notice(hass, "support_bundle_timeout_title"),
            notification_id=f"adjustable_bed_support_bundle_error_{address.replace(':', '_').lower()}",
        )
        raise
    except Exception:
        _LOGGER.exception("Failed to generate support bundle for %s", address)
        async_create(
            hass,
            await _notice(hass, "support_bundle_failed_message", address=address),
            title=await _notice(hass, "support_bundle_failed_title"),
            notification_id=f"adjustable_bed_support_bundle_error_{address.replace(':', '_').lower()}",
        )
        raise
    finally:
        # Whatever happened, the capture is no longer running, so the
        # pre-capture notice must not keep claiming that it is. A finally also
        # covers cancellation: CancelledError inherits from BaseException, so an
        # automation stopped mid-capture would skip an except Exception handler
        # and strand the notice forever.
        owners = hass.data.get(_LOG_NOTICE_OWNERS, {}).get(log_notification_id)
        if owns_log_notice and owners is not None:
            owners.discard(log_notice_token)
            # Retract only once the last overlapping logless capture is done,
            # so a short one finishing first cannot pull the notice out from
            # under a longer one that is still running without logs.
            if not owners:
                hass.data[_LOG_NOTICE_OWNERS].pop(log_notification_id, None)
                async_dismiss(hass, log_notification_id)


def _import_service_registrars() -> tuple[Callable[[HomeAssistant], None], ...]:
    """Import the family action modules, which import this one, in the import executor."""
    from .beds.adaptiq.services import register_services as register_adaptiq_services
    from .beds.ai_bed.services import register_services as register_ai_bed_services
    from .beds.ai_mattress.services import register_services as register_ai_mattress_services
    from .beds.air_pedic.services import register_services as register_air_pedic_services
    from .beds.aireloom_adapt.services import register_services as register_aireloom_adapt_services
    from .beds.ambient.services import async_register_ambient_services
    from .beds.ar_connect.services import register_services as register_ar_connect_services
    from .beds.auto_pilot_2.services import register_services as register_auto_pilot_2_services
    from .beds.baseremote.services import register_services as register_baseremote_services
    from .beds.bedgear.services import async_register_bedgear_services
    from .beds.bedtech.services import register_services as register_bedtech_services
    from .beds.best_mattress_power.services import (
        register_services as register_best_mattress_services,
    )
    from .beds.bryte.services import register_services as register_bryte_services
    from .beds.casper_base.services import async_register_casper_base_services
    from .beds.cheerssleep.services import register_services as register_cheerssleep_services
    from .beds.cnzxa.services import register_services as register_cnzxa_services
    from .beds.comfort_enhancement3.services import register_services as register_apex_services
    from .beds.customatic.services import async_register_customatic_services
    from .beds.customatic_demo.services import (
        register_services as register_customatic_demo_services,
    )
    from .beds.dorsal.services import register_services as register_dorsal_services
    from .beds.doublesleep.services import async_register_doublesleep_services
    from .beds.dreamsense.flexx_services import async_register_flexx_services
    from .beds.dreamsense.services import async_register_dreamsense_services
    from .beds.enso2.services import register_services as register_enso2_services
    from .beds.ergobq.services import register_services as register_ergobq_services
    from .beds.fitbed.services import register_services as register_fitbed_services
    from .beds.fsm_relax.services import async_register_fsm_relax_services
    from .beds.furnimove.services import async_register_furnimove_services
    from .beds.ghostbed_topper.services import (
        register_services as register_ghostbed_topper_services,
    )
    from .beds.glamour.services import register_services as register_glamour_services
    from .beds.gmmotor.services import async_register_gmmotor_services
    from .beds.gmmotors_302.services import register_services as register_gmmotors_302_services
    from .beds.goodvibe.services import async_register_goodvibe_services
    from .beds.heka.services import register_services as register_heka_services
    from .beds.hjbed.services import async_register_hjbed_services
    from .beds.ibedflex.services import register_services as register_ibedflex_services
    from .beds.ifit.services import register_services as register_ifit_services
    from .beds.instant_comfort.services import (
        register_services as register_instant_comfort_services,
    )
    from .beds.jiecang.app_services import async_register_jiecang_app_services
    from .beds.kaidi.comfy_services import async_register_comfy_services
    from .beds.kaidi.floyd_services import async_register_floyd_services
    from .beds.kaidi.rize_services import async_register_rize_services
    from .beds.keeson.agingplace_services import register_services as register_agingplace_services
    from .beds.keeson.askona_services import register_services as register_askona_services
    from .beds.keeson.betterliving2_services import (
        register_services as register_betterliving2_services,
    )
    from .beds.keeson.ergosportive_services import (
        register_services as register_ergosportive_services,
    )
    from .beds.keeson.sleep_assist_pro_services import (
        register_services as register_sleep_assist_pro_services,
    )
    from .beds.keeson.somos_services import register_services as register_somos_services
    from .beds.king_care.services import register_services as register_king_care_services
    from .beds.kingsdown.services import register_services as register_kingsdown_services
    from .beds.leggett.okin_services import async_register_leggett_okin_services
    from .beds.leisi.services import register_services as register_leisi_services
    from .beds.limoss.remote_services import async_register_limoss_remote_services
    from .beds.linak.services import async_register_linak_services
    from .beds.linx.services import register_services as register_linx_services
    from .beds.logicdata.app_services import async_register_logicdata_app_services
    from .beds.majestichome.services import async_register_majestichome_services
    from .beds.medeli_lace.services import register_services as register_medeli_lace_services
    from .beds.meise_motion.services import register_services as register_meise_motion_services
    from .beds.mianchong.services import register_services as register_mianchong_services
    from .beds.mlily_classic.services import async_register_mlily_classic_settings
    from .beds.mlily_remote.services import register_services as register_mlily_remote_services
    from .beds.mline.services import register_services as register_mline_services
    from .beds.moteck_bed_control.services import (
        register_services as register_moteck_bed_control_services,
    )
    from .beds.motion_bed.services import async_register_motion_bed_services
    from .beds.motionflex.services import async_register_motionflex_services
    from .beds.motomotion.services import async_register_motomotion_services
    from .beds.motosleep_services import register_services as register_motosleep_services
    from .beds.myside.services import register_services as register_myside_services
    from .beds.n32_motion_bed.services import register_services as register_n32_services
    from .beds.octo.services import async_register_octo_services
    from .beds.okimiki.services import register_services as register_okimiki_services
    from .beds.onlysnore.services import register_services as register_onlysnore_services
    from .beds.ormatek_smartbed.services import (
        register_services as register_ormatek_smartbed_services,
    )
    from .beds.personal_comfort.services import (
        register_services as register_personal_comfort_services,
    )
    from .beds.relax_remote.services import register_services as register_relax_remote_services
    from .beds.reverie.services import async_register_reverie_services
    from .beds.richmat.aeroflex_services import async_register_aeroflex_aroma
    from .beds.richmat.avocado_services import async_register_avocado_alarm
    from .beds.richmat.jerome_services import async_register_jerome_repeat_alarm
    from .beds.richmat.smart_base_services import async_register_aroma_timers
    from .beds.richmat_app.services import async_register_richmat_app_services
    from .beds.richmat_classic.homezone_services import async_register_homezone_services
    from .beds.richmat_classic.innova_control_services import async_register_innova_control_services
    from .beds.richmat_classic.jerome_services import async_register_jerome_services
    from .beds.richmat_classic.lp2_services import async_register_lp2_services
    from .beds.richmat_classic.resource_services import async_register_resource_bed_services
    from .beds.richmat_classic.rise_services import async_register_richmat_rise_services
    from .beds.richmat_classic.services import async_register_richmat_classic_services
    from .beds.richmat_classic.sleepfunction_services import async_register_sleepfunction_services
    from .beds.richmat_legacy.services import async_register_richmat_legacy_services
    from .beds.richmat_mh.app_services import (
        register_services as register_mh_app_services,
    )
    from .beds.richmat_mh.services import async_register_richmat_mh_services
    from .beds.rmcontrol.services import async_register_rmcontrol_services
    from .beds.sensai.services import register_services as register_sensai_services
    from .beds.shus.services import register_services as register_shus_services
    from .beds.sinca_comfort.services import register_services as register_sinca_comfort_services
    from .beds.sleep_number.services import async_register_sleep_number_services
    from .beds.sleeptracker.services import async_register_sleeptracker_services
    from .beds.sleepyq.services import register_services as register_sleepyq_services
    from .beds.smart_mattress_pro.services import (
        register_services as register_smart_mattress_pro_services,
    )
    from .beds.smartlife.services import register_services as register_smartlife_services
    from .beds.sonicsleep.services import async_register_sonicsleep_services
    from .beds.stagehands.services import register_services as register_stagehands_services
    from .beds.starcode.accessory_group import register_group_services
    from .beds.stareep.services import register_services as register_stareep_services
    from .beds.superior_sleep.services import register_services as register_superior_sleep_services
    from .beds.suta.services import register_services as register_suta_services
    from .beds.suta_intretech.services import (
        async_register_suta_intretech_services,
    )
    from .beds.suta_king_koil.services import register_services as register_suta_king_koil_services
    from .beds.svane.services import async_register_svane_services
    from .beds.symphony.services import register_services as register_symphony_sense_services
    from .beds.taly.services import register_services as register_taly_services
    from .beds.thrivesleep.services import register_services as register_thrivesleep_services

    # Ultramatic registers no action of its own; set_alarm uses this module.
    from .beds.ultramatic import services as _ultramatic_alarm  # noqa: F401
    from .beds.vibradorm.services import register_services as register_vibradorm_services
    from .beds.yzm_p1.services import register_services as register_yzm_p1_services
    from .position_estimate_services import async_register_position_estimate_services

    return (
        register_vibradorm_services,
        register_best_mattress_services,
        register_thrivesleep_services,
        async_register_ambient_services,
        async_register_bedgear_services,
        register_mline_services,
        register_meise_motion_services,
        register_smartlife_services,
        register_king_care_services,
        register_ghostbed_topper_services,
        register_sleepyq_services,
        register_sinca_comfort_services,
        register_air_pedic_services,
        register_kingsdown_services,
        register_mianchong_services,
        register_instant_comfort_services,
        register_personal_comfort_services,
        async_register_mlily_classic_settings,
        register_mlily_remote_services,
        register_bedtech_services,
        register_adaptiq_services,
        register_aireloom_adapt_services,
        register_ibedflex_services,
        register_auto_pilot_2_services,
        register_bryte_services,
        register_ergobq_services,
        register_ar_connect_services,
        register_medeli_lace_services,
        register_leisi_services,
        register_linx_services,
        register_ifit_services,
        register_somos_services,
        register_cheerssleep_services,
        register_relax_remote_services,
        register_enso2_services,
        register_gmmotors_302_services,
        register_symphony_sense_services,
        register_moteck_bed_control_services,
        register_motosleep_services,
        async_register_motion_bed_services,
        async_register_casper_base_services,
        async_register_gmmotor_services,
        async_register_richmat_mh_services,
        register_mh_app_services,
        async_register_position_estimate_services,
        async_register_richmat_classic_services,
        async_register_homezone_services,
        async_register_innova_control_services,
        async_register_sleepfunction_services,
        async_register_lp2_services,
        async_register_jerome_services,
        async_register_avocado_alarm,
        async_register_jerome_repeat_alarm,
        async_register_aroma_timers,
        async_register_aeroflex_aroma,
        register_baseremote_services,
        async_register_resource_bed_services,
        async_register_flexx_services,
        async_register_dreamsense_services,
        async_register_motionflex_services,
        register_n32_services,
        async_register_richmat_legacy_services,
        async_register_richmat_rise_services,
        async_register_motomotion_services,
        async_register_hjbed_services,
        register_myside_services,
        async_register_richmat_app_services,
        async_register_goodvibe_services,
        register_okimiki_services,
        async_register_rmcontrol_services,
        async_register_sleep_number_services,
        register_dorsal_services,
        async_register_doublesleep_services,
        async_register_sleeptracker_services,
        async_register_reverie_services,
        async_register_linak_services,
        async_register_sonicsleep_services,
        async_register_majestichome_services,
        register_ai_bed_services,
        register_suta_services,
        register_stagehands_services,
        async_register_suta_intretech_services,
        register_suta_king_koil_services,
        async_register_leggett_okin_services,
        async_register_floyd_services,
        async_register_rize_services,
        async_register_comfy_services,
        async_register_octo_services,
        async_register_customatic_services,
        async_register_furnimove_services,
        async_register_fsm_relax_services,
        async_register_limoss_remote_services,
        register_apex_services,
        register_ormatek_smartbed_services,
        register_betterliving2_services,
        register_agingplace_services,
        register_sleep_assist_pro_services,
        register_ergosportive_services,
        register_askona_services,
        register_onlysnore_services,
        register_taly_services,
        register_cnzxa_services,
        register_smart_mattress_pro_services,
        register_fitbed_services,
        register_glamour_services,
        register_heka_services,
        register_ai_mattress_services,
        register_sensai_services,
        register_stareep_services,
        register_shus_services,
        register_customatic_demo_services,
        async_register_logicdata_app_services,
        async_register_jiecang_app_services,
        async_register_svane_services,
        register_group_services,
        register_superior_sleep_services,
        register_yzm_p1_services,
    )


async def async_register_services(hass: HomeAssistant) -> None:
    """Register the Adjustable Bed services (idempotent)."""
    registrars = await hass.async_add_import_executor_job(_import_service_registrars)
    async_setup_support_logs(hass)
    if hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET):
        return  # Services already registered

    for register in registrars:
        register(hass)
    async_register_platform_entity_service(
        hass,
        DOMAIN,
        "cancel_hold",
        entity_domain="button",
        func=_cancel_held_button,
        schema={},
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GOTO_PRESET,
        handle_goto_preset,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_PRESET): vol.All(_whole_number, vol.Range(min=1)),
                vol.Optional(ATTR_DURATION): _hold_seconds,
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SAVE_PRESET,
        handle_save_preset,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_PRESET): vol.All(_whole_number, vol.Range(min=1)),
                vol.Optional("confirmed"): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_STOP_ALL,
        handle_stop_all,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                **SIDE_FIELD,
                **HOLD_LEASE_FIELDS,
                vol.Optional(ATTR_HOLD_CANCELLED): cv.boolean,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_POSITION,
        handle_set_position,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_MOTOR): vol.In(POSITION_MOTOR_OPTIONS),
                # No max cap here - per-motor validation handles bed-specific limits
                vol.Required(ATTR_POSITION): vol.All(vol.Coerce(float), vol.Range(min=0)),
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_POSITIONS,
        handle_set_positions,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_POSITIONS): vol.All(
                    [
                        {
                            vol.Required(ATTR_MOTOR): vol.In(POSITION_MOTOR_OPTIONS),
                            vol.Required(ATTR_POSITION): vol.All(
                                vol.Coerce(float), vol.Range(min=0)
                            ),
                        }
                    ],
                    vol.Length(min=1, max=4),
                ),
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_TIMED_MOVE,
        handle_timed_move,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_MOTOR): vol.All(cv.string, vol.Length(min=1)),
                vol.Required(ATTR_DIRECTION): vol.In(["up", "down"]),
                vol.Required(ATTR_DURATION_MS): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_TIMED_MOVE_DURATION_MS, max=MAX_TIMED_MOVE_DURATION_MS),
                ),
                **SIDE_FIELD,
                **HOLD_LEASE_FIELDS,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RENAME,
        handle_rename,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                # Each target's controller applies its app's own name rule.
                vol.Required(ATTR_NAME): cv.string,
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN, "name_memory", handle_name_memory,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required(ATTR_PRESET): vol.All(_whole_number, vol.Range(min=1, max=255)),
            vol.Required(ATTR_NAME): cv.string,
            **SIDE_FIELD,
        }),
    )
    hass.services.async_register(
        DOMAIN, "forget_memory", handle_name_memory,
        schema=vol.Schema({
            vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
            vol.Required(ATTR_PRESET): vol.All(_whole_number, vol.Range(min=1, max=255)),
            **SIDE_FIELD,
        }),
    )
    hold_fields = {
        vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
        vol.Required(ATTR_DURATION): _hold_seconds,
        **SIDE_FIELD,
    }
    hass.services.async_register(
        DOMAIN,
        SERVICE_HOLD_CONTROL,
        handle_hold_control,
        # Each target's controller declares its valid controls.
        schema=vol.Schema(
            {
                **hold_fields,
                **HOLD_LEASE_FIELDS,
                vol.Required(ATTR_CONTROL): cv.string,
                vol.Optional("confirmed"): cv.boolean,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_ALARM,
        handle_set_alarm,
        # Each target's controller declares which of these its alarm accepts.
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): DEVICE_IDS,
                vol.Required(ATTR_ENABLED): cv.boolean,
                vol.Optional(ATTR_TIME): cv.time,
                vol.Optional(ATTR_WEEKDAYS): vol.All(cv.ensure_list, [vol.In(ALARM_WEEKDAYS)]),
                vol.Optional(ATTR_SLOT): vol.All(_whole_number, vol.Range(min=0, max=255)),
                vol.Optional("wake_action"): vol.In(WAKE_ACTIONS),
                vol.Optional(ATTR_MASSAGE): cv.boolean,
                vol.Optional("head_massage_level"): vol.All(_whole_number, vol.Range(min=0, max=10)),
                vol.Optional("foot_massage_level"): vol.All(_whole_number, vol.Range(min=0, max=10)),
                vol.Optional("head_position"): vol.All(_whole_number, vol.Range(min=0, max=100)),
                vol.Optional("foot_position"): vol.All(_whole_number, vol.Range(min=0, max=100)),
                vol.Optional("lumbar_position"): vol.All(_whole_number, vol.Range(min=-100, max=100)),
                vol.Optional("massage_intensity"): vol.All(_whole_number, vol.Range(min=1, max=10)),
                vol.Optional("massage_duration"): vol.All(_whole_number, vol.Range(min=1, max=120)),
                vol.Optional("sleep_timer"): vol.All(_whole_number, vol.Range(min=1, max=120)),
                vol.Optional("duration"): vol.All(_whole_number, vol.Range(min=1, max=120)),
                vol.Optional("massage_zone"): vol.In(MASSAGE_ZONES),
                vol.Optional("mattress_side"): vol.In(MATTRESS_SIDES),
                vol.Optional(ATTR_SOUND): vol.In(ALARM_SOUNDS),
                vol.Optional("light"): cv.boolean,
                vol.Optional("light_effect"): vol.In(ALARM_LIGHT_EFFECTS),
                vol.Optional("light_color"): vol.In(ALARM_LIGHT_COLORS),
                vol.Optional("massage_mode"): vol.In(ALARM_MASSAGE_MODES),
                vol.Optional("light_duration"): vol.All(_whole_number, vol.Range(min=1, max=60)),
                vol.Optional("confirm_custom_position"): cv.boolean,
                vol.Optional("confirm_slot_overwrite"): cv.boolean,
                vol.Optional("gentle_wake"): cv.boolean,
                **SIDE_FIELD,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_CLOCK,
        handle_sync_clock,
        schema=vol.Schema({vol.Required(CONF_DEVICE_ID): DEVICE_IDS, **SIDE_FIELD}),
    )
    # Admin only: it captures any address and writes a file anyone can download.
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_GENERATE_SUPPORT_BUNDLE,
        handle_generate_support_bundle,
        schema=vol.Schema(
            {
                vol.Exclusive(CONF_DEVICE_ID, "target"): vol.All(cv.ensure_list, vol.Length(min=1)),
                vol.Exclusive(ATTR_TARGET_ADDRESS, "target"): cv.string,
                vol.Optional(ATTR_CAPTURE_DURATION, default=DEFAULT_CAPTURE_DURATION): vol.All(
                    vol.Coerce(int),
                    vol.Range(min=MIN_CAPTURE_DURATION, max=MAX_CAPTURE_DURATION),
                ),
                vol.Optional(ATTR_INCLUDE_LOGS, default=True): cv.boolean,
            }
        ),
    )

    _LOGGER.debug("Registered Adjustable Bed services")
