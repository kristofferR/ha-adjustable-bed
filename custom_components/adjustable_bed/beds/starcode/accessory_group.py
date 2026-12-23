"""AdjustableM5X5's main plus up to three independently addressed lifts.

Members are AdjustableM5X5 bed entries or ELEVATE accessories, which keep their
released ``star_elevate`` bed type and controller.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Generator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from inspect import unwrap
from typing import cast

import voluptuous as vol
from homeassistant.const import CONF_ADDRESS, CONF_DEVICE_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_get_device_and_config_entry

from ...command_scheduler import more_commands_follow
from ...const import (
    BED_TYPE_STAR_ELEVATE,
    BED_TYPE_STARCODE_M1X12,
    BED_TYPE_STARCODE_M5X5,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_STARCODE_LIFT_ENTRIES,
    CONF_STARCODE_M5X5_PROFILE,
    DOMAIN,
    STAR_ELEVATE_VARIANT_M1X12,
    STARCODE_GROUP_BED_TYPES,
)
from ...coordinator import AdjustableBedCoordinator
from ...errors import failed, invalid
from ...pairing import is_paired
from ...runtime_data import loaded_runtime
from ..base import BedController, controller_as
from ..family_actions import StarcodeGroupMember
from .m5x5_protocol import PROFILES

_LOGGER = logging.getLogger(__name__)

_OPERATIONS = f"{DOMAIN}_starcode_group_operations"
_GROUP_DISPATCH: ContextVar[bool] = ContextVar("starcode_group_dispatch", default=False)
type GroupTasks = dict[str, set[asyncio.Task[object]]]


def _is_m5x5_group_member(data: Mapping[str, object]) -> bool:
    """Keep the preexisting M5X5 group roster stable."""
    return data.get(CONF_BED_TYPE) == BED_TYPE_STAR_ELEVATE or (
        data.get(CONF_BED_TYPE) == BED_TYPE_STARCODE_M5X5
        and data.get(CONF_STARCODE_M5X5_PROFILE) in PROFILES
    )


@dataclass
class _CleanupStopScope:
    releases_hold: bool
    active: bool = True


_GROUP_CLEANUP: ContextVar[_CleanupStopScope | None] = ContextVar("starcode_group_cleanup", default=None)


def releases_group_hold() -> bool:
    """Whether this STOP only lets go of a held group movement, which the app never interrupts."""
    scope = _GROUP_CLEANUP.get()
    return scope is not None and scope.active and scope.releases_hold


def _tasks(hass: HomeAssistant, *, cleanup: bool = False) -> GroupTasks:
    key = f"{_OPERATIONS}_cleanup" if cleanup else _OPERATIONS
    return cast(GroupTasks, hass.data.setdefault(key, {}))


def _stop_epochs(hass: HomeAssistant) -> dict[str, int]:
    return cast(dict[str, int], hass.data.setdefault(f"{_OPERATIONS}_stop_epochs", {}))


def cancel_group_operations(
    hass: HomeAssistant, entry_id: str, *, invalidate_admission: bool = True
) -> None:
    """Cancel retained delayed writes on STOP, unload and configuration edits."""
    cleanup_scope = _GROUP_CLEANUP.get()
    if invalidate_admission and (cleanup_scope is None or not cleanup_scope.active):
        epochs = _stop_epochs(hass)
        epochs[entry_id] = epochs.get(entry_id, 0) + 1
    current = asyncio.current_task()
    for task in tuple(_tasks(hass).get(entry_id, ())):
        if task is not current and not task.done():
            task.cancel()


def validate_lift_entries(
    hass: HomeAssistant,
    main_data: Mapping[str, object],
    entries: object,
    *,
    main_entry_id: str | None = None,
) -> tuple[str, ...]:
    """Validate offline identity and the app's bed classes or ELEVATE in either slot."""
    is_m1x12_main = main_data.get(CONF_BED_TYPE) == BED_TYPE_STARCODE_M1X12
    max_entries = 2 if is_m1x12_main else 3
    if (
        not isinstance(entries, (tuple, list))
        or len(entries) > max_entries
        or any(not isinstance(v, str) for v in entries)
    ):
        raise ValueError(f"Select at most {max_entries} independently configured lift beds")
    result: list[str] = []
    addresses = {str(main_data.get(CONF_ADDRESS, "")).upper()}
    for entry_id in entries:
        if entry_id in result or entry_id == main_entry_id:
            raise ValueError("The main and each lift must be distinct")
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            raise ValueError("Each lift must be set up as an Adjustable M5X5 bed or an ELEVATE lift")
        if is_m1x12_main:
            if entry.data.get(CONF_BED_TYPE) != BED_TYPE_STAR_ELEVATE:
                raise ValueError("M1X12 groups can include only ELEVATE accessories")
            if entry.data.get(CONF_PROTOCOL_VARIANT) != STAR_ELEVATE_VARIANT_M1X12:
                raise ValueError(
                    "Reconfigure this ELEVATE entry as Adjustable Comfort M1X12 ELEVATE first"
                )
        elif not _is_m5x5_group_member(entry.data):
            raise ValueError("Each lift must be set up as an Adjustable M5X5 bed or an ELEVATE lift")
        address = str(entry.data.get(CONF_ADDRESS, "")).upper()
        if not address or address in addresses:
            raise ValueError("Each group member must have a distinct Bluetooth address")
        # A one-main/multiple-lifts layout is separate from paired Left/Right ownership.
        if is_paired(entry.data):
            raise ValueError("Paired entries cannot become independently addressed lifts")
        addresses.add(address)
        result.append(entry_id)
    return tuple(result)


def lift_choices(
    hass: HomeAssistant,
    main_entry_id: str | None = None,
    *,
    main_data: Mapping[str, object] | None = None,
) -> dict[str, str]:
    is_m1x12_main = (main_data or {}).get(CONF_BED_TYPE) == BED_TYPE_STARCODE_M1X12
    return {
        entry.entry_id: entry.title
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.entry_id != main_entry_id
        and (
            entry.data.get(CONF_BED_TYPE) == BED_TYPE_STAR_ELEVATE
            if is_m1x12_main
            else _is_m5x5_group_member(entry.data)
        )
    }


def _resolve(hass: HomeAssistant, entry_id: str) -> AdjustableBedCoordinator:
    value = loaded_runtime(hass, entry_id)
    if not isinstance(value, AdjustableBedCoordinator):
        raise invalid("bed_not_loaded")
    if value.bed_type not in STARCODE_GROUP_BED_TYPES:
        raise invalid("lifts_not_configured")
    return value


def _controller(controller: BedController | None) -> StarcodeGroupMember:
    member = controller_as(controller, StarcodeGroupMember)
    if member is None or not member.ready:
        raise ConnectionError("An AdjustableM5X5 group member is not ready")
    return member


async def _interrupt(controller: BedController) -> None:
    await _controller(controller).interrupt()


@contextmanager
def _group_dispatch() -> Generator[None]:
    """Suppress cross-interrupt only inside this scheduled group command."""
    token = _GROUP_DISPATCH.set(True)
    try:
        # The group sends each member's frames on its own schedule.
        with more_commands_follow():
            yield
    finally:
        _GROUP_DISPATCH.reset(token)


async def _flat(controller: BedController) -> None:
    _controller(controller)
    with _group_dispatch():
        await controller.preset_flat()


async def _up(controller: BedController) -> None:
    with _group_dispatch():
        await _controller(controller).move_both_up()


async def _down(controller: BedController) -> None:
    with _group_dispatch():
        await _controller(controller).move_both_down()


async def _preflight(
    targets: Sequence[AdjustableBedCoordinator], admitted: list[AdjustableBedCoordinator]
) -> None:
    for target in targets:
        if not await target.async_ensure_connected():
            raise ConnectionError("An AdjustableM5X5 group member could not connect")
        admitted.append(target)
        if target.controller is None:
            raise ConnectionError("An AdjustableM5X5 group member has no controller")
        _controller(target.controller)


def _not_stopped(failures: Sequence[tuple[str, BaseException]]) -> Exception:
    """One error naming each bed of the group that did not stop, and why."""
    return failed(
        "lifts_not_stopped",
        reasons="; ".join(f"{name}: {str(error) or type(error).__name__}" for name, error in failures),
    )


async def _stop_failures(
    targets: Sequence[AdjustableBedCoordinator], *, scope: _CleanupStopScope | None = None
) -> list[tuple[str, BaseException]]:
    # Safety STOP tasks inherit this invocation's context, unlike retained command workers.
    token = _GROUP_CLEANUP.set(scope)
    try:
        results = await asyncio.gather(
            *(target.async_stop_command() for target in targets), return_exceptions=True
        )
    finally:
        if scope is not None:
            scope.active = False
        _GROUP_CLEANUP.reset(token)
    # A member's STOP that was cancelled (its session was replaced) did not stop it either;
    # cancelling this task still raises out of gather().
    return [
        (target.name, result)
        for target, result in zip(targets, results, strict=True)
        if isinstance(result, BaseException)
    ]


async def _stop(targets: Sequence[AdjustableBedCoordinator], scope: _CleanupStopScope) -> None:
    if failures := await _stop_failures(targets, scope=scope):
        raise _not_stopped(failures)


def _conflicting_entry_ids(source: AdjustableBedCoordinator) -> tuple[str, ...]:
    configured = source.entry.data.get(CONF_STARCODE_LIFT_ENTRIES, ())
    other_ids = (
        [entry_id for entry_id in configured if isinstance(entry_id, str)]
        if isinstance(configured, (tuple, list))
        else []
    )
    for entry in source.hass.config_entries.async_entries(DOMAIN):
        if source.entry.entry_id in entry.data.get(CONF_STARCODE_LIFT_ENTRIES, ()):
            other_ids.append(entry.entry_id)
    return tuple(
        dict.fromkeys(entry_id for entry_id in other_ids if entry_id != source.entry.entry_id)
    )


async def prepare_individual_command(
    source: AdjustableBedCoordinator,
    command: Callable[[BedController], Awaitable[None]] | None,
) -> bool:
    """Settle old group STOPs before an ordinary command owns its scheduler lane."""
    if command is not None and unwrap(command) in (_interrupt, _flat, _up, _down):
        return False
    hass = source.hass
    source_id = source.entry.entry_id
    current = asyncio.current_task()
    if not any(
        task is not current and not task.done()
        for cleanup in (False, True)
        for task in _tasks(hass, cleanup=cleanup).get(source_id, ())
    ):
        return False
    other_ids = _conflicting_entry_ids(source)
    ids = (source_id, *other_ids)
    for entry_id in ids:
        cancel_group_operations(hass, entry_id)
    epochs = tuple(_stop_epochs(hass).get(entry_id, 0) for entry_id in ids)
    try:
        await _settle_previous_groups(hass, ids)
    except Exception as error:
        # Cleanup attempts every admitted member; unavailable peers remain best-effort.
        _LOGGER.debug("Previous AdjustableM5X5 group cleanup failed: %s", error)
    if (
        epochs != tuple(_stop_epochs(hass).get(entry_id, 0) for entry_id in ids)
        or other_ids != _conflicting_entry_ids(source)
        or loaded_runtime(hass, source_id) is not source
    ):
        raise asyncio.CancelledError("The AdjustableM5X5 individual admission was cancelled")
    return True


async def interrupt_conflicting_group(source: AdjustableBedCoordinator) -> None:
    """Ordinary main motion interrupts lifts; ordinary lift motion interrupts its main."""
    if _GROUP_DISPATCH.get():
        return
    hass = source.hass
    cancel_group_operations(hass, source.entry.entry_id)
    other_ids = _conflicting_entry_ids(source)
    # Invalidate every related admission before yielding, even for unloaded peers.
    for entry_id in other_ids:
        cancel_group_operations(hass, entry_id)
    for entry_id in other_ids:
        try:
            target = _resolve(hass, entry_id)
            _controller(target.controller)
            await target.async_execute_controller_command(
                _interrupt, read_positions_after_operation=False
            )
        except Exception as error:
            # Individual controls depend on their own link, unlike a dedicated group action.
            _LOGGER.debug("Could not interrupt AdjustableM5X5 peer %s: %s", entry_id, error)


async def _stop_configured_group(
    hass: HomeAssistant, main_entry_id: str, lift_entries: object
) -> None:
    """Cancel first, then attempt every reachable target before reporting failures."""
    failures: list[tuple[str, BaseException]] = []

    def title(entry_id: str) -> str:
        entry = hass.config_entries.async_get_entry(entry_id)
        return entry.title if entry is not None else entry_id

    ids = [main_entry_id]
    if isinstance(lift_entries, (tuple, list)):
        for entry_id in lift_entries:
            if isinstance(entry_id, str):
                if entry_id not in ids:
                    ids.append(entry_id)
            else:
                failures.append((title(main_entry_id), invalid("lifts_not_configured")))
    else:
        failures.append((title(main_entry_id), invalid("lifts_not_configured")))
    epochs = _stop_epochs(hass)
    for entry_id in ids:
        epochs[entry_id] = epochs.get(entry_id, 0) + 1
        cancel_group_operations(hass, entry_id)
    reachable: list[AdjustableBedCoordinator] = []
    for entry_id in ids:
        try:
            reachable.append(_resolve(hass, entry_id))
        except ServiceValidationError as error:
            failures.append((title(entry_id), error))
    failures.extend(await _stop_failures(reachable))
    if failures:
        raise _not_stopped(failures)


async def _settle_previous_groups(hass: HomeAssistant, ids: Sequence[str]) -> None:
    """Drain prior cleanup without letting a cancelled waiter cancel its STOPs."""
    current = asyncio.current_task()
    while True:
        prior = {
            task
            for cleanup in (False, True)
            for entry_id in ids
            for task in _tasks(hass, cleanup=cleanup).get(entry_id, ())
            if task is not current and not task.done()
        }
        if not prior:
            return
        for entry_id in ids:
            cancel_group_operations(hass, entry_id, invalidate_admission=False)
        results = await asyncio.shield(asyncio.gather(*prior, return_exceptions=True))
        failures = [result for result in results if isinstance(result, Exception)]
        if failures:
            raise ExceptionGroup("Previous AdjustableM5X5 group cleanup failed", failures)


def _configured_lifts(hass: HomeAssistant, main: AdjustableBedCoordinator) -> tuple[str, ...]:
    try:
        return validate_lift_entries(
            hass,
            main.entry.data,
            main.entry.data.get(CONF_STARCODE_LIFT_ENTRIES, []),
            main_entry_id=main.entry.entry_id,
        )
    except ValueError as error:  # A lift was deleted or set up as another bed.
        raise invalid("lifts_not_configured") from error


async def run_group(main: AdjustableBedCoordinator, action: str) -> None:
    """Preflight all four possible addresses before admitting any group writes."""
    if action not in ("up", "down", "flat", "stop"):
        raise ValueError("Use up, down, flat or stop")
    hass = main.hass
    if action == "stop":
        await _stop_configured_group(
            hass, main.entry.entry_id, main.entry.data.get(CONF_STARCODE_LIFT_ENTRIES, [])
        )
        return
    ids = _configured_lifts(hass, main)
    if not ids:
        raise invalid("lifts_not_configured")
    lifts = tuple(_resolve(hass, entry_id) for entry_id in ids)
    targets = (main, *lifts)
    target_ids = (main.entry.entry_id, *ids)
    epochs = tuple(_stop_epochs(hass).get(entry_id, 0) for entry_id in target_ids)

    def require_admission() -> None:
        if epochs != tuple(_stop_epochs(hass).get(entry_id, 0) for entry_id in target_ids):
            raise asyncio.CancelledError("An AdjustableM5X5 STOP cancelled admission")
        if ids != _configured_lifts(hass, main) or any(loaded_runtime(hass, t.entry.entry_id) is not t for t in targets):
            raise asyncio.CancelledError("The AdjustableM5X5 selection changed before admission")

    def owned(command: Callable[[BedController], Awaitable[None]]):
        @wraps(command)
        async def dispatch(controller: BedController) -> None:
            require_admission()
            await command(controller)

        return dispatch

    await _settle_previous_groups(hass, target_ids)
    require_admission()
    task = asyncio.current_task()
    if task is None:
        raise RuntimeError("Group operations require a retained task")
    retained = cast(asyncio.Task[object], task)
    for target in targets:
        _tasks(hass).setdefault(target.entry.entry_id, set()).add(retained)
    admitted: list[AdjustableBedCoordinator] = []
    completed = False
    connections = ExitStack()
    try:
        for target in targets:
            connections.enter_context(target.hold_command_connection())
        await _preflight(targets, admitted)
        require_admission()
        sessions = tuple(
            (
                _controller(target.controller),
                target.client,
                _controller(target.controller).session_generation,
            )
            for target in targets
        )
        # Interruption is distinct from a held operation's release/STOP frame.
        for target in targets:
            await target.async_execute_controller_command(
                owned(_interrupt), read_positions_after_operation=False
            )
        if action == "flat":
            await main.async_execute_controller_command(
                owned(_flat), read_positions_after_operation=False
            )
            await asyncio.sleep(1.6)
            require_admission()
            if any(
                target.controller is not controller
                or target.client is not client
                or not controller.ready
                or controller.session_generation != generation
                for target, (controller, client, generation) in zip(targets, sessions, strict=True)
            ):
                raise asyncio.CancelledError("An AdjustableM5X5 group session changed")
            command = _flat
        else:
            command = _up if action == "up" else _down
        try:
            async with asyncio.TaskGroup() as running:
                for target in lifts:
                    running.create_task(
                        target.async_execute_controller_command(
                            owned(command), read_positions_after_operation=False
                        )
                    )
        except ExceptionGroup as group:
            # A lift set up as another bed meanwhile is the user's to fix: say so plainly.
            configured, other = group.split(ServiceValidationError)
            if configured is not None and other is None:
                first: BaseException = configured
                while isinstance(first, BaseExceptionGroup):
                    first = first.exceptions[0]
                raise first from group
            raise
        completed = True
    finally:
        for target in targets:
            _tasks(hass, cleanup=True).setdefault(target.entry.entry_id, set()).add(retained)
            members = _tasks(hass).get(target.entry.entry_id)
            if members is not None:
                members.discard(retained)
                if not members:
                    _tasks(hass).pop(target.entry.entry_id, None)
        try:
            if not completed or action != "flat":
                await _stop(admitted, _CleanupStopScope(releases_hold=action != "flat"))
        finally:
            connections.close()
            for target in targets:
                members = _tasks(hass, cleanup=True).get(target.entry.entry_id)
                if members is not None:
                    members.discard(retained)
                    if not members:
                        _tasks(hass, cleanup=True).pop(target.entry.entry_id, None)


async def handle_group(call: ServiceCall) -> None:
    _, entry = async_get_device_and_config_entry(call.hass, DOMAIN, call.data[CONF_DEVICE_ID])
    if entry.data.get(CONF_BED_TYPE) not in STARCODE_GROUP_BED_TYPES:
        raise invalid("action_for_other_beds", beds="StarCode beds")
    if call.data["action"] == "stop":
        await _stop_configured_group(
            call.hass, entry.entry_id, entry.data.get(CONF_STARCODE_LIFT_ENTRIES, [])
        )
        return
    await run_group(_resolve(call.hass, entry.entry_id), call.data["action"])


def register_group_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "starcode_move_lifts",
        handle_group,
        schema=vol.Schema(
            {
                vol.Required(CONF_DEVICE_ID): cv.string,
                vol.Required("action"): vol.In(("up", "down", "flat", "stop")),
            }
        ),
    )
