"""Capture app-local routing choices before a command waits for its wire lane."""

from collections.abc import Generator, Iterable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

from .bed_traits import bed_traits
from .beds.base import BedController
from .const import BED_TYPE_LINAK, CONF_LINAK_SUPPORT_ENTRY, LINAK_VARIANT_BED_CONTROL_6_2
from .errors import invalid
from .runtime_data import EntryRuntime, loaded_runtime


class CommandTargetOwner(Protocol):
    @property
    def operation_identity(self) -> int: ...

    @property
    def capability_controller(self) -> BedController | None: ...


@dataclass(frozen=True, slots=True)
class SupportAdmission:
    entry_id: str | None
    receiver: EntryRuntime | None = None
    stop_epoch: int | None = None


@dataclass(frozen=True, slots=True)
class CommandTargets:
    selected: Mapping[int, str]
    supports: Mapping[int, SupportAdmission]


_targets: ContextVar[CommandTargets | None] = ContextVar("bed_command_targets", default=None)


def command_targets_allowed(owners: Iterable[CommandTargetOwner]) -> bool:
    """Whether this physical selection satisfies every app's recipient limit."""
    owners = tuple(owners)
    identities = {getattr(owner, "operation_identity", id(owner)) for owner in owners}
    if len(identities) <= 1:
        return True
    for owner in owners:
        controller = owner.capability_controller
        if isinstance(controller, BedController):
            required = controller.requires_single_command_target
        else:
            data = getattr(getattr(owner, "entry", None), "data", {})
            required = bed_traits(getattr(owner, "bed_type", None), data.get("protocol_variant")).single_command_target
        if required is True:
            return False
    return True


def require_single_command_target(owners: Iterable[CommandTargetOwner]) -> None:
    """Apply an app's physical-recipient limit before any lane is preempted."""
    if not command_targets_allowed(owners):
        raise invalid("single_command_target_required")


def capture_command_targets(owners: Iterable[CommandTargetOwner]) -> CommandTargets:
    """Keep an earlier admission through pair reservations and reconnects."""
    captured = _targets.get()
    result: dict[int, str] = {}
    supports: dict[int, SupportAdmission] = {}
    for owner in owners:
        identity = getattr(owner, "operation_identity", id(owner))
        target = captured.selected.get(identity) if captured is not None else None
        if target is None:
            controller = getattr(owner, "capability_controller", None)
            target = (
                controller.selected_command_target
                if isinstance(controller, BedController)
                else None
            )
        if target is not None:
            result[identity] = target
        if captured is not None and identity in captured.supports:
            supports[identity] = captured.supports[identity]
        elif (support := _capture_support(owner)) is not None:
            supports[identity] = support
    return CommandTargets(result, supports)


def _capture_support(owner: CommandTargetOwner) -> SupportAdmission | None:
    entry = getattr(owner, "entry", None)
    if (
        getattr(owner, "bed_type", None) != BED_TYPE_LINAK or entry is None
        or entry.data.get("protocol_variant") != LINAK_VARIANT_BED_CONTROL_6_2
    ):
        return None
    selected = getattr(entry, "options", {}).get(CONF_LINAK_SUPPORT_ENTRY, entry.data.get(CONF_LINAK_SUPPORT_ENTRY))
    if not isinstance(selected, str) or selected == "none":
        return SupportAdmission(None)
    hass = getattr(owner, "hass", None)
    runtime = loaded_runtime(hass, selected) if hass is not None else None
    return SupportAdmission(selected, runtime, getattr(runtime, "stop_epoch", None))


def admitted_command_target(owner: CommandTargetOwner) -> str | None:
    captured = _targets.get()
    return captured.selected.get(getattr(owner, "operation_identity", id(owner))) if captured is not None else None


def admitted_support(owner: CommandTargetOwner) -> SupportAdmission | None:
    captured = _targets.get()
    return captured.supports.get(getattr(owner, "operation_identity", id(owner))) if captured is not None else None


@contextmanager
def command_target_scope(targets: CommandTargets | None) -> Generator[None]:
    if targets is None:
        yield
        return
    token = _targets.set(targets)
    try:
        yield
    finally:
        _targets.reset(token)
