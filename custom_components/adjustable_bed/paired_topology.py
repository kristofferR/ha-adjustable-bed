"""Topology strategies behind the paired-bed coordinator (#524).

``PairedBedCoordinator`` is the public facade. It composes one strategy per
physical topology, and that strategy owns target admission, locking,
prepare/commit, connection switching and STOP fan-out:

- ``ConcurrentTwoLinkTopology``: two receivers on two live links. Each side has
  its own lane, linked commands reserve both schedulers before either starts,
  and automatic mode can adopt sequential switching when one adapter slot
  cannot hold both links.
- ``SequentialTwoLinkTopology``: two receivers sharing one link lane. One side
  is connected, operated and disconnected before the next.
- ``SingleLinkSideAwareTopology``: one receiver serving logical left/right
  sides. A native Both stays one physical operation; otherwise the side frames
  run in turn on the one link.

Cancellation generations and the active group are shared by every strategy of
one pair (``PairAdmission``), so a command rerouted after a mode change keeps
the STOP ownership it captured. Child coordinators keep their BLE clients,
schedulers, authentication, timers and protocol controllers.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from abc import ABC, abstractmethod
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Coroutine,
    Generator,
    Mapping,
)
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from homeassistant.exceptions import HomeAssistantError

from .app_profiles import pair_profile
from .beds.cancellation import settled as settle_cancellation
from .command_scheduler import (
    PAIRED_CHECKED_LINK_STOPS,
    PAIRED_SESSION_BOUND_ABORTS,
    CommandHandle,
    CommandKind,
    CommandOutcome,
    CommandState,
    PairedCleanupStop,
    PairedFramesEnded,
    PreparedCommandInvalidated,
    command_resources,
    current_command_context,
    more_commands_follow,
    note_frame_skipped,
    resources_overlap,
)
from .const import (
    BED_TYPE_LINAK,
    BED_TYPE_MYISENSE,
    BED_TYPE_RIZE_AVIADA,
    BED_TYPE_SECRET_MOTIONBED,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    PAIR_SIDES,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from .errors import BedNotConnectedError, PairedCapabilityRefused, failed, invalid, keyed
from .profile_id import entry_profile_id, profile_route

if TYPE_CHECKING:
    from .beds.base import BedController
    from .beds.myisense.paired import Pair
    from .beds.secret_motionbed import SecretMotionBedPairOperation
    from .paired_coordinator import BedChild, PairedBedCoordinator, SingleAddressPairedCoordinator

_LOGGER = logging.getLogger(__name__)
BED_CONTROL_PASSIVE_SIDE: ContextVar[str | None] = ContextVar("bed_control_passive_side", default=None)

type PairTarget = tuple[str, BedChild]
type ChildOperation = Callable[[BedChild], Coroutine[Any, Any, None]]
type LinkedPreparation = Callable[[], Awaitable[None]]
type ChildCommand = Callable[[BedController], Coroutine[Any, Any, None]]
type ConnectionAttemptCursor = tuple[int | None, Mapping[str, object] | None]
type GuardedDisconnect = Callable[[str], Coroutine[Any, Any, bool | None]]


class ConnectionModeChanged(Exception):
    """Signal that a command queued in concurrent mode must be rerouted."""


class PairedSideError(HomeAssistantError):
    """A side-targeted paired command failed.

    Carries the per-side outcomes so the service layer can surface a clean,
    translated message. By the time this is raised, the coordinator has already
    stopped every started side.
    """

    def __init__(self, action: str, side_errors: Mapping[str, BaseException]) -> None:
        self.action = action
        self.side_errors = dict(side_errors)
        # Each side's own reason, cleanup failures included ("left (stop)").
        reasons = "; ".join(f"{side}: {error}" for side, error in sorted(side_errors.items()))
        message, keywords = keyed("pair_side_failed", reasons=reasons)
        super().__init__(message, **keywords)


def merge_stop_errors(
    errors: Mapping[str, BaseException],
    stop_errors: Mapping[str, BaseException],
) -> dict[str, BaseException]:
    """Merge command errors with cleanup-STOP failures under distinct keys, so a
    combined failure surfaces both — a dropped STOP can leave a side moving."""
    merged: dict[str, BaseException] = dict(errors)
    for side, err in stop_errors.items():
        reported = errors.get(side)
        # A STOP can pass on the failed release that its movement reported, as is or translated.
        if err is not reported and (reported is None or err is not reported.__cause__):
            merged.setdefault(f"{side} (stop)", err)
    return merged


class PairAdmission:
    """Cancellation generations and the active group shared by one pair.

    Preemption: STOP bumps a side's generation so a movement still queued for
    that side is dropped instead of starting after the stop. ``active_children``
    are the sides executing a group or sequential cycle, so a ``cancel_running``
    command can cancel them before queueing instead of waiting out the pulse
    window.
    """

    def __init__(self) -> None:
        self.cancel_counter: dict[str, int] = {SIDE_LEFT: 0, SIDE_RIGHT: 0}
        self.global_cancel_counter: dict[str, int] = {SIDE_LEFT: 0, SIDE_RIGHT: 0}
        self.resource_cancel_counter: dict[str, dict[str, int]] = {
            SIDE_LEFT: {},
            SIDE_RIGHT: {},
        }
        self.active_children: set[BedChild] = set()
        self.active_group_targets: list[PairTarget] = []
        self.active_group_resources: frozenset[str] = frozenset()
        self.active_single_targets: dict[int, tuple[str, BedChild, frozenset[str]]] = {}
        self._single_token: int = 0
        # Advanced by every STOP on a side and never by an ordinary command, so
        # a service can tell a STOP from its own preemption. A sequential side
        # that is already disconnected gets no STOP frame, so this is the only
        # trace such a STOP leaves.
        self.stop_count: dict[str, int] = {SIDE_LEFT: 0, SIDE_RIGHT: 0}

    def register_single(
        self, side: str, child: BedChild, resources: frozenset[str]
    ) -> int:
        """Track an active single-side operation so an overlapping group preempts it."""
        self._single_token += 1
        token = self._single_token
        self.active_single_targets[token] = (side, child, resources)
        return token

    def unregister_single(self, token: int | None) -> None:
        """Stop tracking a finished single-side operation."""
        if token is not None:
            self.active_single_targets.pop(token, None)

    def note_stop(self, side: str, resources: Collection[str]) -> None:
        """Record a STOP on ``side`` and invalidate its queued overlapping commands."""
        self.stop_count[side] += 1
        self.bump(side, resources)

    def bump(self, side: str, resources: Collection[str]) -> None:
        """Invalidate queued commands whose resources overlap a newer request."""
        self.cancel_counter[side] += 1
        if "*" in resources:
            self.global_cancel_counter[side] += 1
            return
        resource_counters = self.resource_cancel_counter[side]
        for resource in resources:
            resource_counters[resource] = resource_counters.get(resource, 0) + 1

    def generation(self, side: str, resources: Collection[str]) -> tuple[int, ...]:
        """Snapshot cancellation state relevant to queued resources.

        A bump on ``motor:*`` also invalidates a queued ``motor:feet``, and a
        bump on ``motor:feet`` a queued ``motor:*``. Counters only grow and
        keys are never removed, so a new overlapping key changes the length.
        """
        if "*" in resources:
            return (self.cancel_counter[side],)

        def overlaps(key: str) -> bool:
            return any(
                key == resource
                or (key.endswith(":*") and resource.startswith(key[:-1]))
                or (resource.endswith(":*") and key.startswith(resource[:-1]))
                for resource in resources
            )

        return (
            self.global_cancel_counter[side],
            *(
                count
                for key, count in sorted(self.resource_cancel_counter[side].items())
                if overlaps(key)
            ),
        )

    def was_cancelled(
        self,
        side: str,
        resources: Collection[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
    ) -> bool:
        """Return whether a newer overlapping command invalidated this request."""
        return self.generation(side, resources) != entry_cancel[side]

    @staticmethod
    def stop_epochs_match(
        targets: Collection[PairTarget],
        expected_stop_epochs: Mapping[str, int] | None,
    ) -> bool:
        """Check the physical STOP epochs captured before paired hold admission."""
        if expected_stop_epochs is None:
            return True
        for side, child in targets:
            expected_epoch = expected_stop_epochs.get(side)
            if expected_epoch is None:
                continue
            if child.stop_epoch != expected_epoch:
                return False
        return True

    def admission_was_cancelled(
        self,
        targets: Collection[PairTarget],
        resources: Collection[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None,
    ) -> bool:
        """Revalidate a linked request after it has waited for an admission lane."""
        return any(
            self.was_cancelled(side, resources, entry_cancel) for side, _child in targets
        ) or not self.stop_epochs_match(targets, expected_stop_epochs)


# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SequentialCycle:
    task: asyncio.Task[object] | None
    generations: tuple[tuple[str, tuple[int, ...]], ...]
    resources: frozenset[str]
    finished: asyncio.Future[BaseException | None]
    held_sides: set[str] = field(default_factory=set, compare=False, repr=False)
    replaced: asyncio.Event = field(default_factory=asyncio.Event, compare=False, repr=False)

    def matches(self, admission: PairAdmission) -> bool:
        return all(
            admission.generation(side, self.resources) == generation
            for side, generation in self.generations
        )


# Child capability probes shared by the strategies
# ---------------------------------------------------------------------------


def linked_readiness_required(targets: Collection[PairTarget]) -> bool:
    """Return whether a linked group needs every physical receiver live first."""
    return any(
        (controller := child.capability_controller) is not None
        and controller.requires_linked_live_readiness
        for _, child in targets
    )


def ready_disconnected_transport(child: BedChild) -> bool:
    """Recognize an explicitly selected, already-ready non-Bleak role."""
    controller = child.controller or child.capability_controller
    return (
        controller is not None
        and controller.requires_disconnected_transport
        and controller.disconnected_transport_ready
    )


def can_stop_without_reconnect(child: BedChild) -> bool:
    """Include receivers whose retained release must be checked even offline."""
    return (
        child.is_connected
        or getattr(child, "has_failed_hold_release", False) is True
        or ready_disconnected_transport(child)
    )


def selects_disconnected_transport(child: BedChild) -> bool:
    """Return whether a side is served by a local transport rather than Bleak."""
    controller = child.controller or child.capability_controller
    return controller is not None and controller.requires_disconnected_transport


def manual_disconnect_would_strand(child: BedChild) -> bool:
    """Return whether sequential switching is unsafe for this child."""
    controller = child.controller or child.capability_controller
    return controller is not None and controller.manual_disconnect_strands_connection


@contextlib.contextmanager
def hold_command_connections(targets: Collection[PairTarget]) -> Generator[None]:
    """Keep early-finishing sides available through combined action cleanup."""
    with contextlib.ExitStack() as stack:
        for _, child in targets:
            stack.enter_context(child.hold_command_connection())
        yield


async def safe_disconnect(
    side: str,
    child: BedChild,
    *,
    disconnect: GuardedDisconnect | None = None,
) -> bool:
    """Disconnect one side, swallowing failures. Returns True on success — a
    disconnect error must not mask the command outcome, but callers that rely
    on the link actually being down (sequential switching) check the result.

    The child returns False when Bleak reports that the physical link remains
    active after a failed disconnect. Older test doubles return None, which is
    treated as success for backward compatibility.
    """
    try:
        disconnect_fn = disconnect or child.async_disconnect
        releasing = disconnect_fn("sequential_switch")
        if (
            disconnect is None
            and (controller := child.controller) is not None
            and controller.sequential_stop_on_current_link is True
        ):
            disconnected = await settle_cancellation(releasing)
        else:
            disconnected = await releasing
    except Exception as err:
        _LOGGER.warning("Disconnect failed on %s side (%s): %s", side, child.address, err)
        return False
    return disconnected is not False and not child.is_connected


async def stop_targets(targets: list[PairTarget]) -> dict[str, BaseException]:
    """Send STOP to every target at once, collecting individual failures.

    Always attempts every side — a STOP failure on one must never prevent
    stopping another.
    """
    with hold_command_connections(targets):
        results = await asyncio.gather(
            *(child.async_stop_command() for _, child in targets),
            return_exceptions=True,
        )
    errors: dict[str, BaseException] = {}
    for (side, child), result in zip(targets, results, strict=True):
        if isinstance(result, BaseException):
            errors[side] = result
            _LOGGER.warning("STOP failed on %s side (%s): %s", side, child.address, result)
    return errors


async def stop_motor_targets(
    targets: list[PairTarget], stop_fn: ChildCommand, resource: str
) -> dict[str, BaseException]:
    """Stop one motor on every target, never letting one side skip another.

    Each receiver pre-empts the motion holding that side's writer, so the stop
    never waits behind another motor's move (#516).
    """
    with hold_command_connections(targets):
        results = await asyncio.gather(
            *(
                child.async_stop_motor(stop_fn, resource, stream_member=False)
                for _, child in targets
            ),
            return_exceptions=True,
        )
    errors: dict[str, BaseException] = {}
    for (side, child), result in zip(targets, results, strict=True):
        if isinstance(result, BaseException):
            errors[side] = result
            _LOGGER.warning("Motor STOP failed on %s side (%s): %s", side, child.address, result)
    return errors


# ---------------------------------------------------------------------------
# Connection-slot evidence for automatic fallback
# ---------------------------------------------------------------------------


def connection_attempts(child: BedChild) -> tuple[Mapping[str, object], ...]:
    """Return a child's structured connection attempts."""
    return tuple(child.connection_attempt_details)


def connection_attempt_cursor(child: BedChild) -> ConnectionAttemptCursor:
    """Return a stable cursor into a child's bounded attempt history."""
    attempts = connection_attempts(child)
    return (child.connection_attempt_count, attempts[-1] if attempts else None)


def connection_attempts_since(
    child: BedChild, cursor: ConnectionAttemptCursor
) -> tuple[Mapping[str, object], ...]:
    """Return attempts recorded after a cursor, despite deque eviction."""
    attempts = connection_attempts(child)
    previous_count, previous_tail = cursor
    if previous_tail is not None:
        for index in range(len(attempts) - 1, -1, -1):
            if attempts[index] is previous_tail:
                return attempts[index + 1 :]
    if previous_count is not None:
        added = max(0, child.connection_attempt_count - previous_count)
        if added == 0:
            return ()
        return attempts[-added:]
    return attempts


def _slot_exhausted_attempt(attempt: Mapping[str, object]) -> bool:
    """Return whether a failed attempt ran out of slots on a path that saw the receiver.

    The coordinator marks a slot error for a receiver no connectable scanner
    could see: that receiver was unreachable, so its link says nothing about
    whether both links fit on one adapter (#1182).
    """
    return (
        attempt.get("no_connectable_scanner") is not True
        and "connection slot" in str(attempt.get("error", "")).lower()
    )


def connection_slot_exhausted(
    child: BedChild,
    result: object,
    attempt_cursor: ConnectionAttemptCursor,
) -> bool:
    """Return whether this connect failed because its transport had no slot."""
    if result is True:
        return False
    if isinstance(result, BaseException) and "connection slot" in str(result).lower():
        return True
    return any(
        _slot_exhausted_attempt(attempt)
        for attempt in connection_attempts_since(child, attempt_cursor)
    )


def connection_slot_exhausted_sources(
    child: BedChild,
    result: object,
    attempt_cursor: ConnectionAttemptCursor,
) -> set[str]:
    """Return transports that reported slot exhaustion in this operation."""
    if result is True:
        return set()
    sources: set[str] = set()
    for attempt in connection_attempts_since(child, attempt_cursor):
        if not _slot_exhausted_attempt(attempt):
            continue
        source = attempt.get("actual_source") or attempt.get("selected_source")
        if isinstance(source, str) and source:
            sources.add(source)
    return sources


def shared_connection_slot_pressure(
    items: Collection[PairTarget],
    results: Mapping[str, object],
    attempt_cursors: Mapping[str, ConnectionAttemptCursor],
) -> bool:
    """Return whether a live sibling occupies an exhausted transport."""
    for failed_side, failed_child in items:
        result = results.get(failed_side)
        cursor = attempt_cursors.get(failed_side, (None, None))
        if failed_child.is_connected or not connection_slot_exhausted(
            failed_child, result, cursor
        ):
            continue
        exhausted_sources = connection_slot_exhausted_sources(failed_child, result, cursor)
        for live_side, live_child in items:
            if live_side == failed_side or not live_child.is_connected:
                continue
            if live_child.connection_source in exhausted_sources:
                return True
    return False


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------


class PairTopology(ABC):
    """Routing, locking and STOP fan-out for one physical pair topology."""

    def __init__(self, pair: PairedBedCoordinator) -> None:
        self._pair = pair
        self._admission = pair._admission

    @property
    def _children(self) -> dict[str, BedChild]:
        # Live view: a side the parent drops after setup leaves every strategy.
        return self._pair._children

    @property
    def shared_command_timer(self) -> bool:
        return False

    def command_scope(self, resources: Collection[str]) -> frozenset[str]:
        """A single-timer receiver has one replaceable stream across all sides."""
        return command_resources("*") if self.shared_command_timer else command_resources(*resources)

    def cancellation_targets(self, targets: list[PairTarget]) -> list[PairTarget]:
        return self.targets_for(SIDE_BOTH) if self.shared_command_timer else targets

    def targets_for(self, side: str, *, split_both: bool = False) -> list[PairTarget]:
        """Resolve a logical side to the children it reaches, left first."""
        del split_both
        if side not in (SIDE_LEFT, SIDE_RIGHT, SIDE_BOTH):
            raise ValueError(f"Unknown side {side!r}")
        if side in (SIDE_LEFT, SIDE_RIGHT) and side not in self._children:
            raise ValueError(f"Paired bed has no {side} side")
        if side == SIDE_BOTH:
            return [(s, self._children[s]) for s in PAIR_SIDES if s in self._children]
        return [(side, self._children[side])]

    def check_admission(self, targets: Collection[PairTarget], *, persistent_link_error: str | None = None) -> None:
        """Reject a request this topology can never execute."""
        del targets, persistent_link_error

    @abstractmethod
    def preempts_active(self, command_scope: frozenset[str]) -> bool:
        """Return whether a request overlapping the active children cancels them."""

    @abstractmethod
    def capability_reload_guard(
        self, targets: Collection[PairTarget]
    ) -> contextlib.AbstractAsyncContextManager[None]:
        """Hold every lane a capability reload must wait for."""

    @abstractmethod
    async def run(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        expected_controller: BedController | None = None,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        """Admit and execute one command on its target sides."""

    @abstractmethod
    async def stop_children(self, targets: list[PairTarget]) -> dict[str, BaseException]:
        """Send STOP to every target, collecting individual failures."""

    async def explicit_stop_children(self, targets: list[PairTarget]) -> dict[str, BaseException]:
        """Deliver the user's STOP, separately from command-failure cleanup."""
        return await self.stop_children(targets)

    async def stop_motor(
        self, targets: list[PairTarget], stop_fn: ChildCommand, resource: str
    ) -> dict[str, BaseException]:
        """Stop one motor on every target, collecting individual failures (#516)."""
        return await stop_motor_targets(targets, stop_fn, resource)

    @abstractmethod
    async def connect_children(self, *, started_local_sides: Collection[str] = ()) -> bool:
        """Connect the sides ready for ordinary control."""


class _SideLaneTopology(PairTopology):
    """Admission shared by topologies that give each logical side its own lane.

    Independent sides overlap. Linked groups serialize with each other but
    release the side lanes while waiting for the physical schedulers to become
    ready, so a command for the active motor can preempt.
    """

    def __init__(self, pair: PairedBedCoordinator) -> None:
        super().__init__(pair)
        self.side_locks = {side: asyncio.Lock() for side in PAIR_SIDES}
        self.group_lock = asyncio.Lock()

    def _is_active(self) -> bool:
        return self._pair._connection_mode == PAIR_CONNECTION_MODE_CONCURRENT

    def preempts_active(self, command_scope: frozenset[str]) -> bool:
        # A whole-bed command holds its lanes until BOTH children finish, so an
        # overlapping command preempts all of it. A command on disjoint
        # resources leaves the active group alone and waits its turn.
        active = self._admission.active_group_resources
        return (
            not active
            or "*" in active
            or "*" in command_scope
            or not command_scope.isdisjoint(active)
        )

    @contextlib.asynccontextmanager
    async def locked_target_sides(self, targets: Collection[PairTarget]) -> AsyncGenerator[None]:
        """Lock selected physical side lanes in stable order."""
        target_by_side = dict(targets)
        async with contextlib.AsyncExitStack() as stack:
            for side in PAIR_SIDES:
                if side in target_by_side:
                    await stack.enter_async_context(self.side_locks[side])
            yield

    def capability_reload_guard(
        self, targets: Collection[PairTarget]
    ) -> contextlib.AbstractAsyncContextManager[None]:
        return self.locked_target_sides(targets)

    async def run(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        expected_controller: BedController | None = None,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        """Run one lane command without connection-mode fallback."""
        if len(targets) == 1:
            target_side, child = targets[0]
            await self._run_single(
                action,
                target_side,
                child,
                op,
                cancel_running=cancel_running,
                resources=resources,
                reservation_kind=reservation_kind,
                entry_cancel=entry_cancel,
                expected_stop_epoch=(
                    expected_stop_epochs.get(target_side)
                    if expected_stop_epochs is not None
                    else None
                ),
            )
            return

        # Only one linked group may coordinate the device schedulers at a time.
        # The group itself briefly takes the side lanes for enqueue and takes
        # them again for commit/execution, but releases them while waiting for
        # READY so a command for the active motor can preempt.
        async with self.group_lock:
            if not self._is_active():
                raise ConnectionModeChanged
            if any(
                self._admission.was_cancelled(side, resources, entry_cancel)
                for side, _ in targets
            ):
                return

            self._admission.active_children = {child for _, child in targets}
            self._admission.active_group_targets = list(targets)
            self._admission.active_group_resources = resources
            try:
                with hold_command_connections(targets):
                    await self._run_linked(
                        action,
                        targets,
                        op,
                        cancel_running=cancel_running,
                        resources=resources,
                        entry_cancel=entry_cancel,
                        expected_stop_epochs=expected_stop_epochs,
                        reservation_kind=reservation_kind,
                        prepare_linked=prepare_linked,
                    )
            finally:
                self._admission.active_children = set()
                self._admission.active_group_targets = []
                self._admission.active_group_resources = frozenset()

    async def _run_single(
        self,
        action: str,
        side: str,
        child: BedChild,
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epoch: int | None = None,
        reservation_kind: CommandKind = CommandKind.GROUP,
    ) -> None:
        """Admit one side while tracking active single-side preemption scope."""
        del action
        admission = self._admission
        expected = {side: expected_stop_epoch} if expected_stop_epoch is not None else None
        handle: CommandHandle | None = None
        active_token: int | None = None
        async with self.side_locks[side]:
            if not self._is_active():
                raise ConnectionModeChanged
            if admission.was_cancelled(
                side, resources, entry_cancel
            ) or not admission.stop_epochs_match([(side, child)], expected):
                return
            if reservation_kind is CommandKind.INSPECTION:
                handle = await child.async_prepare_command_operation(
                    lambda: op(child), resources=resources, cancel_running=False,
                    kind=CommandKind.INSPECTION, group_id=uuid4().hex,
                    expected_stop_epoch=expected_stop_epoch,
                )
            elif expected_stop_epoch is None:
                handle = await child.async_prepare_command_operation(
                    lambda: op(child),
                    resources=resources,
                    cancel_running=cancel_running,
                    group_id=uuid4().hex,
                )
            else:
                handle = await child.async_prepare_command_operation(
                    lambda: op(child),
                    resources=resources,
                    cancel_running=cancel_running,
                    group_id=uuid4().hex,
                    expected_stop_epoch=expected_stop_epoch,
                )
            if reservation_kind is not CommandKind.INSPECTION:
                active_token = admission.register_single(side, child, resources)
        try:
            try:
                await child.async_wait_prepared_command(handle)
            except PreparedCommandInvalidated:
                await child.async_abort_prepared_command(handle)
                return
            except BaseException:
                await child.async_abort_prepared_command(handle)
                raise

            # Waiting behind an earlier prepared group must not retain this side
            # lane, because that group needs the lane to commit. Reacquire only for
            # the synchronous validation/commit transition.
            async with self.side_locks[side]:
                if not self._is_active():
                    await child.async_abort_prepared_command(handle)
                    raise ConnectionModeChanged
                try:
                    await child.async_wait_prepared_command(handle)
                    if admission.was_cancelled(
                        side, resources, entry_cancel
                    ) or not admission.stop_epochs_match([(side, child)], expected):
                        await child.async_abort_prepared_command(handle)
                        return
                except PreparedCommandInvalidated:
                    await child.async_abort_prepared_command(handle)
                    return
                except BaseException:
                    await child.async_abort_prepared_command(handle)
                    raise
                child.commit_prepared_command(handle)

            try:
                await child.async_wait_prepared_command_result(handle)
            except PreparedCommandInvalidated:
                # Replacement and STOP are successful cancellation outcomes for an
                # ordinary side command. Operation failures still arrive as their
                # original exception and continue to propagate.
                return
            except asyncio.CancelledError:
                await child.async_abort_prepared_command(handle)
                raise
        finally:
            admission.unregister_single(active_token)

    @abstractmethod
    async def _run_linked(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None = None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        """Run one command across several sides under the group lock."""


@contextlib.asynccontextmanager
async def _paired_frame_wait(deadline: float | None) -> AsyncGenerator[None]:
    timeout = asyncio.timeout_at(deadline)
    try:
        async with timeout:
            yield
    except TimeoutError:
        if timeout.expired():
            raise PairedFramesEnded from None
        raise


class _OrderedFrames:
    """Order each linked callback while both existing reservations own their links."""

    def __init__(self, sides: list[str], *, preserve_completed_rounds: bool = False) -> None:
        self.sides = sides
        self.turn = 0
        self.condition = asyncio.Condition()
        self.round = asyncio.get_running_loop().create_future()
        self.failure: BaseException | None = None
        self.preserve_completed_rounds = preserve_completed_rounds

    async def finish(self) -> None:
        """Wake peers waiting for frames that a finished side won't submit."""
        async with self.condition:
            if self.failure is None:
                self.failure = PairedFramesEnded()
                self.round.set_result(None)
                self.condition.notify_all()

    async def run(
        self, side: str, write: Callable[[], Awaitable[None]], *, cancel: asyncio.Event,
        deadline: float | None = None,
    ) -> None:
        frame = asyncio.create_task(self._run(side, write, deadline))
        cancelled = asyncio.create_task(cancel.wait())
        try:
            await asyncio.wait((frame, cancelled), return_when=asyncio.FIRST_COMPLETED)
            if cancel.is_set():
                frame.cancel()
            await frame
        finally:
            cancelled.cancel()
            if not frame.done():
                frame.cancel()
            await asyncio.gather(frame, cancelled, return_exceptions=True)

    async def _run(
        self, side: str, write: Callable[[], Awaitable[None]], deadline: float | None,
    ) -> None:
        started_write = False
        try:
            async with _paired_frame_wait(deadline), self.condition:
                await self.condition.wait_for(lambda: self.failure is not None or self.sides[self.turn] == side)
                if self.failure is not None:
                    raise self.failure
                completed = self.round
            # Settle this receiver's own write. The deadline bounds only the
            # wait for the peer to start or finish its part of the round.
            started_write = True
            await write()
            async with self.condition:
                if self.failure is not None:
                    raise self.failure
                self.turn += 1
                if self.turn == len(self.sides):
                    self.turn = 0
                    completed.set_result(None)
                    self.round = asyncio.get_running_loop().create_future()
                self.condition.notify_all()
            async with _paired_frame_wait(deadline):
                await asyncio.shield(completed)
            if self.failure is not None and not (
                self.preserve_completed_rounds and completed is not self.round
                and isinstance(self.failure, PairedFramesEnded)
            ):
                raise self.failure
        except BaseException as error:
            if not started_write:
                note_frame_skipped()
            async with self.condition:
                if self.failure is None or not self.preserve_completed_rounds:
                    self.failure = error
                if not self.round.done():
                    self.round.set_result(None)
                self.condition.notify_all()
            raise


class ConcurrentTwoLinkTopology(_SideLaneTopology):
    """Two receivers, each on its own live link."""

    async def run(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        expected_controller: BedController | None = None,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        attempt_cursors = {
            target_side: connection_attempt_cursor(child)
            for target_side, child in self._children.items()
        }
        try:
            await super().run(
                action,
                targets,
                op,
                cancel_running=cancel_running,
                resources=resources,
                entry_cancel=entry_cancel,
                expected_stop_epochs=expected_stop_epochs,
                reservation_kind=reservation_kind,
                expected_controller=expected_controller,
                prepare_linked=prepare_linked,
            )
        except ConnectionModeChanged:
            raise
        except Exception as err:
            await self.fallback_after_connection_slot_exhaustion(err, attempt_cursors)
            raise

    async def _run_linked(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None = None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        """Prepare every physical scheduler, then commit the linked command."""
        from .coordinator import AdjustableBedCoordinator

        admission = self._admission
        if admission.admission_was_cancelled(
            targets, resources, entry_cancel, expected_stop_epochs
        ):
            return
        group_id = uuid4().hex
        child_by_side = dict(targets)
        side_by_address = {child.address: side for side, child in targets}

        def error_side(side: str, error: BaseException) -> str:
            if isinstance(error, BedNotConnectedError) and error.receiver_address is not None:
                return side_by_address.get(error.receiver_address, side)
            return side

        def ordered_linak_variant(child: BedChild) -> str | None:
            if child.bed_type != BED_TYPE_LINAK:
                return None
            if getattr(child, "entry", None) is None:
                return None
            route = profile_route(entry_profile_id(child.entry.data))
            policy = pair_profile(route.bed_type, route.variant)
            return route.variant if policy is not None and policy.ordered_pair else None

        secret_pair = reservation_kind is not CommandKind.INSPECTION and all(
            child.bed_type == BED_TYPE_SECRET_MOTIONBED for _, child in targets
        )
        myisense_pair: Pair | None = None
        myisense_links = [
            (child, child.ready_connection_generation)
            for _, child in targets
            if child.bed_type == BED_TYPE_MYISENSE and isinstance(child, AdjustableBedCoordinator)
        ]
        linak_variants = {ordered_linak_variant(child) for _, child in targets}
        linak_ordered = len(linak_variants) == 1 and None not in linak_variants
        bed_control_drive = None
        if (
            reservation_kind is not CommandKind.INSPECTION
            and len(targets) > 1
            and linak_variants == {"bed_control_6_2"}
        ):
            from .beds.linak.bed_control import LINKED_DRIVE, BedControlDrive

            passive_side = BED_CONTROL_PASSIVE_SIDE.get()
            bed_control_drive = BedControlDrive(
                len(targets) - (passive_side is not None), passive_side=passive_side,
                first_address=targets[0][1].address if passive_side is None else None,
            )
        aviada_ordered = len(targets) == 2 and all(
            child.bed_type == BED_TYPE_RIZE_AVIADA for _, child in targets
        )
        frames = None
        if reservation_kind is not CommandKind.INSPECTION:
            if secret_pair:
                frames = _OrderedFrames([SIDE_RIGHT, SIDE_LEFT])
            elif linak_ordered and not (bed_control_drive and bed_control_drive.passive_side):
                frames = _OrderedFrames(
                    [side for side, _ in targets], preserve_completed_rounds=bed_control_drive is not None,
                )
            elif aviada_ordered:
                frames = _OrderedFrames([SIDE_LEFT, SIDE_RIGHT])
        secret_operation: SecretMotionBedPairOperation | None = None
        # One admitted gesture has one tap budget and cadence, owned by primary.
        pulse_plan: tuple[int, int] | None = None
        if frames is not None and not aviada_ordered:
            primary = targets[0][1]
            assert isinstance(primary, AdjustableBedCoordinator)
            pulse_plan = (primary.motor_pulse_count, primary.motor_pulse_delay_ms)
        prepared: dict[str, tuple[BedChild, CommandHandle]] = {}
        committed = False
        result_tasks: dict[str, asyncio.Task[None]] = {}

        async def finish_bed_control_side(side: str, child: BedChild) -> None:
            if bed_control_drive is None:
                return
            bed_control_drive.abort_before_ready()
            if bed_control_drive.passive_side != side:
                bed_control_drive.finished.set()
            if bed_control_drive.first_address == child.address:
                bed_control_drive.first_released.set()
            if frames is not None:
                await settle_cancellation(frames.finish())

        async def wait_for_side(side: str, child: BedChild, handle: CommandHandle) -> None:
            try:
                await child.async_wait_prepared_command_result(handle)
            except PreparedCommandInvalidated:
                if handle.outcome is not CommandOutcome.RELEASED:
                    raise
                # An ordinary touch-up ends the lease after its cleanup settles.
                if error := handle.context.release_error or handle.context.hold_cleanup_error:
                    raise error from None
            finally:
                # A STOP can retire a committed reservation before its
                # controller callback enters and registers cleanup.
                await finish_bed_control_side(side, child)

        def collect_enqueues(
            enqueue_tasks: Mapping[str, asyncio.Task[CommandHandle | None]],
        ) -> dict[str, BaseException]:
            """Recover every completed reservation, including during cancellation."""
            errors: dict[str, BaseException] = {}
            for side, task in enqueue_tasks.items():
                if not task.done() or task.cancelled():
                    continue
                try:
                    handle = task.result()
                except BaseException as err:
                    errors[side] = err
                else:
                    if handle is not None:
                        prepared[side] = (child_by_side[side], handle)
            return errors

        def is_expected_invalidation(side: str, error: BaseException | None) -> bool:
            return isinstance(error, PreparedCommandInvalidated) and (
                prepared[side][1].outcome in {CommandOutcome.REPLACED, CommandOutcome.STOPPED}
            )

        def refused_before_submission(errors: Collection[BaseException]) -> bool:
            return all(
                isinstance(error, PairedCapabilityRefused) and error.links_are_current()
                for error in errors
            ) and not any(
                handle.context.frame_submitted or handle.context.wrote for _, handle in prepared.values()
            )

        def cancel_linked_reservations() -> None:
            for _, handle in prepared.values():
                if not handle.future.done() and not handle.context.cancel_event.is_set():
                    handle.context.request_cancel(CommandOutcome.GROUP_ABORTED)

        async def stop_linked_children() -> dict[str, BaseException]:
            if PAIRED_CHECKED_LINK_STOPS.get():
                # The pair still owns both lanes. Cancel only its reservations
                # before running the checked releases under those same lanes.
                cancel_linked_reservations()

            async def stop_registered_session(handle: CommandHandle) -> None:
                # Read after taking the child command lane. Its operation may
                # register release while the abort is being admitted.
                if (stop := handle.context.paired_abort_stop) is not None:
                    await stop(handle.context)

            session_bound = PAIRED_SESSION_BOUND_ABORTS.get()
            original_stops: dict[str, PairedCleanupStop] = {}
            for child, handle in prepared.values():
                controller = child.capability_controller
                context = handle.context
                if child.address in session_bound or (
                    controller is not None and controller.paired_abort_requires_registered_stop
                ):
                    original_stops[child.address] = PairedCleanupStop(
                        operation=partial(stop_registered_session, handle)
                    )
                elif (stop := context.paired_abort_stop) is not None:
                    original_stops[child.address] = PairedCleanupStop(operation=partial(stop, context))
                elif (
                    session_is_live := context.paired_abort_at_start or context.paired_abort_at_commit
                ) is not None:
                    original_stops[child.address] = PairedCleanupStop(session_is_live=session_is_live)
            if original_stops:
                return await self._pair._stop_children(targets, original_stops=original_stops)
            return await self._pair._stop_children(targets)

        try:
            async with self.locked_target_sides(targets):
                if admission.admission_was_cancelled(
                    targets, resources, entry_cancel, expected_stop_epochs
                ):
                    return

                async def prepare_side(side: str, child: BedChild) -> CommandHandle | None:
                    async def dispatch() -> None:
                        if secret_operation is not None:
                            await secret_operation.run(partial(op, child))
                        elif myisense_pair is not None:
                            await myisense_pair.run(partial(op, child))
                        elif linak_ordered and frames is not None and resources == frozenset({"configuration"}):
                            context = current_command_context()
                            assert context is not None
                            writer = context.paired_frame
                            if bed_control_drive is not None:
                                # This reservation already orders the entire setting operation.
                                context.paired_frame = None
                            try:
                                await frames.run(side, lambda: op(child), cancel=context.cancel_event)
                            finally:
                                context.paired_frame = writer
                        else:
                            await op(child)

                    async def operate() -> None:
                        if bed_control_drive is None:
                            await dispatch()
                            return
                        token = LINKED_DRIVE.set(bed_control_drive)
                        try:
                            await dispatch()
                        finally:
                            LINKED_DRIVE.reset(token)
                            await finish_bed_control_side(side, child)

                    # STOP or newer side work may run before this task's first turn.
                    if admission.admission_was_cancelled(
                        targets, resources, entry_cancel, expected_stop_epochs
                    ):
                        return None
                    expected_stop_epoch = (
                        expected_stop_epochs.get(side)
                        if expected_stop_epochs is not None
                        else None
                    )
                    if reservation_kind is CommandKind.INSPECTION:
                        return await child.async_prepare_command_operation(
                            operate, resources=resources,
                            cancel_running=False, kind=CommandKind.INSPECTION,
                            group_id=group_id, expected_stop_epoch=expected_stop_epoch,
                        )
                    if expected_stop_epoch is None:
                        return await child.async_prepare_command_operation(
                            operate,
                            resources=resources,
                            cancel_running=cancel_running,
                            group_id=group_id,
                        )
                    return await child.async_prepare_command_operation(
                        operate,
                        resources=resources,
                        cancel_running=cancel_running,
                        group_id=group_id,
                        expected_stop_epoch=expected_stop_epoch,
                    )

                enqueue_tasks = {
                    side: asyncio.create_task(prepare_side(side, child))
                    for side, child in targets
                }
                try:
                    await asyncio.gather(*enqueue_tasks.values(), return_exceptions=True)
                except asyncio.CancelledError:
                    for task in enqueue_tasks.values():
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*enqueue_tasks.values(), return_exceptions=True)
                    collect_enqueues(enqueue_tasks)
                    raise
                enqueue_errors = collect_enqueues(enqueue_tasks)
                if enqueue_errors:
                    raise PairedSideError(action, enqueue_errors)
                if admission.admission_was_cancelled(
                    targets, resources, entry_cancel, expected_stop_epochs
                ) or any(task.result() is None for task in enqueue_tasks.values()):
                    return

            # Do not hold the side lanes while an older operation is ahead of a
            # group reservation. A newer replacement for that active resource
            # can now enter its child scheduler and run before this disjoint group.
            ready_tasks = {
                side: asyncio.create_task(child.async_wait_prepared_command(handle))
                for side, (child, handle) in prepared.items()
            }
            ready_results = await asyncio.gather(*ready_tasks.values(), return_exceptions=True)
            ready_errors: dict[str, BaseException] = {}
            ready_invalidated = False
            for side, result in zip(ready_tasks, ready_results, strict=True):
                if not isinstance(result, BaseException):
                    continue
                if is_expected_invalidation(side, result):
                    ready_invalidated = True
                else:
                    ready_errors[side] = result
            if ready_errors:
                raise PairedSideError(action, ready_errors)
            if ready_invalidated:
                return

            # Reacquire both lanes and revalidate reservations. From commit until
            # result/STOP cleanup completes, overlapping commands wait here.
            async with self.locked_target_sides(targets), contextlib.AsyncExitStack() as sessions:
                if admission.admission_was_cancelled(
                    targets, resources, entry_cancel, expected_stop_epochs
                ):
                    return
                revalidation_errors: dict[str, BaseException] = {}
                revalidation_invalidated = False
                for side, (child, handle) in prepared.items():
                    try:
                        await child.async_wait_prepared_command(handle)
                    except Exception as err:
                        if is_expected_invalidation(side, err):
                            revalidation_invalidated = True
                        else:
                            revalidation_errors[side] = err
                if revalidation_errors:
                    raise PairedSideError(action, revalidation_errors)
                if revalidation_invalidated or admission.admission_was_cancelled(
                    targets, resources, entry_cancel, expected_stop_epochs
                ):
                    for child, handle in prepared.values():
                        await child.async_abort_prepared_command(handle)
                    return

                if linked_readiness_required(targets):
                    await self._async_validate_linked_readiness(targets)
                    # STOP or replacement may invalidate a reservation while its
                    # receiver connects. Recheck before releasing either side.
                    for child, handle in prepared.values():
                        await child.async_wait_prepared_command(handle)
                    if admission.admission_was_cancelled(
                        targets, resources, entry_cancel, expected_stop_epochs
                    ):
                        for child, handle in prepared.values():
                            await child.async_abort_prepared_command(handle)
                        return

                    if len(myisense_links) == 2:
                        from .beds.myisense.paired import Pair

                        pending = False
                        for receiver, previous in myisense_links:
                            current = receiver.ready_connection_generation
                            if current is None:
                                raise BedNotConnectedError
                            pending |= current != previous
                        members = (
                            (child.controller, handle.context.cancel_event)
                            for child, handle in prepared.values()
                        )
                        myisense_pair = sessions.enter_context(Pair.admit(members, pending=pending))

                if prepare_linked is not None:
                    try:
                        await prepare_linked()
                    except Exception:
                        if admission.admission_was_cancelled(
                            targets, resources, entry_cancel, expected_stop_epochs,
                        ):
                            return
                        raise
                    if any(
                        handle.state is not CommandState.PREPARED or handle.context.cancel_event.is_set()
                        for _, handle in prepared.values()
                    ):
                        return

                if admission.admission_was_cancelled(
                    targets, resources, entry_cancel, expected_stop_epochs
                ):
                    return

                if secret_pair:
                    from .beds.secret_motionbed import SecretMotionBedPairOperation

                    secret_operation = sessions.enter_context(
                        SecretMotionBedPairOperation.admit(child.controller for _, child in targets)
                    )

                # No controller command coroutine has run before this point. Commit every
                # ready handle synchronously so neither side can observe a partial
                # group caused by another await between releases.
                for side, (child, handle) in prepared.items():
                    if pulse_plan is not None:
                        handle.context.pulse_count, handle.context.pulse_delay_ms = pulse_plan
                    if frames is not None:
                        handle.context.paired_frame = partial(frames.run, side, cancel=handle.context.cancel_event)
                        if aviada_ordered or bed_control_drive is not None:
                            handle.context.finish_paired_frames = frames.finish
                    child.commit_prepared_command(handle)
                committed = True

                result_tasks = {
                    side: asyncio.create_task(wait_for_side(side, child, handle))
                    for side, (child, handle) in prepared.items()
                }
                try:
                    await asyncio.wait(result_tasks.values(), return_when=asyncio.FIRST_EXCEPTION)
                    errors: dict[str, BaseException] = {}
                    expected_invalidations = False
                    for side, task in result_tasks.items():
                        if task.done() and not task.cancelled():
                            error = task.exception()
                            if is_expected_invalidation(side, error):
                                expected_invalidations = True
                            elif error is not None:
                                errors[error_side(side, error)] = error
                    if errors:
                        unwritten_refusal = refused_before_submission(errors.values())
                        if unwritten_refusal:
                            # Cancel these reservations before yielding. Neither checked receiver
                            # has a submitted frame to release.
                            cancel_linked_reservations()
                            stop_errors = {}
                        else:
                            stop_errors = await stop_linked_children()
                        if any(
                            not isinstance(error, PreparedCommandInvalidated)
                            for error in errors.values()
                        ):
                            # Settling the group can uncover another side's failure.
                            settled = await asyncio.gather(
                                *result_tasks.values(), return_exceptions=True
                            )
                            for side, result in zip(result_tasks, settled, strict=True):
                                if isinstance(result, Exception) and not isinstance(
                                    result, PreparedCommandInvalidated
                                ):
                                    errors.setdefault(error_side(side, result), result)
                            if unwritten_refusal and not refused_before_submission([
                                result for result in settled
                                if isinstance(result, BaseException) and not isinstance(result, PreparedCommandInvalidated)
                            ]):
                                stop_errors = await stop_linked_children()
                        raise PairedSideError(action, merge_stop_errors(errors, stop_errors))

                    if expected_invalidations:
                        settled = await asyncio.gather(
                            *result_tasks.values(), return_exceptions=True
                        )
                        late_errors = {
                            error_side(side, result): result
                            for side, result in zip(result_tasks, settled, strict=True)
                            if isinstance(result, BaseException)
                            and not is_expected_invalidation(side, result)
                        }
                        if late_errors:
                            stop_errors = await stop_linked_children()
                            raise PairedSideError(
                                action, merge_stop_errors(late_errors, stop_errors)
                            )
                    else:
                        await asyncio.gather(*result_tasks.values())
                except asyncio.CancelledError:
                    await stop_linked_children()
                    raise
                finally:
                    for task in result_tasks.values():
                        if not task.done():
                            task.cancel()
                    if result_tasks:
                        await asyncio.gather(*result_tasks.values(), return_exceptions=True)
        finally:
            if not committed:
                await asyncio.gather(
                    *(
                        child.async_abort_prepared_command(handle)
                        for child, handle in prepared.values()
                    ),
                    return_exceptions=True,
                )

    async def _async_validate_linked_readiness(self, targets: Collection[PairTarget]) -> None:
        from .coordinator import AdjustableBedCoordinator

        if not self._is_active():
            raise ValueError("Linked readiness cannot use sequential fallback")
        physical: dict[str, AdjustableBedCoordinator] = {}
        for side, child in targets:
            controller = child.capability_controller
            if (
                not isinstance(child, AdjustableBedCoordinator)
                or controller is None
                or controller.requires_linked_live_readiness is not True
            ):
                raise ValueError("Link only independently configured compatible physical receivers")
            physical[side] = child
        outcomes = await asyncio.gather(
            *(child.async_validate_linked_command_readiness() for child in physical.values()),
            return_exceptions=True,
        )
        errors = {
            side: outcome
            for side, outcome in zip(physical, outcomes, strict=True)
            if isinstance(outcome, BaseException)
        }
        if errors:
            raise PairedSideError("linked readiness", errors)
        if not self._is_active() or not all(child.is_connected for child in physical.values()):
            raise ConnectionError("Both linked receivers must remain concurrently connected")

    async def stop_children(self, targets: list[PairTarget]) -> dict[str, BaseException]:
        return await stop_targets(targets)

    async def connect_children(self, *, started_local_sides: Collection[str] = ()) -> bool:
        """Connect both links at once; automatic mode may adopt sequential switching."""
        pair = self._pair
        items = list(self._children.items())
        attempt_cursors = {side: connection_attempt_cursor(child) for side, child in items}

        async def connect_and_cache(side: str, child: BedChild) -> bool:
            if selects_disconnected_transport(child):
                # Startup owns a registered local server before any peer joins.
                # Command admission still requires authenticated readiness.
                connected = side in started_local_sides or ready_disconnected_transport(child)
            else:
                connected = await child.async_connect()
            if connected:
                # Cache as soon as this side completes. The other side may take
                # longer than this receiver's idle disconnect grace period.
                child.cache_capability_controller()
            return connected

        results = await asyncio.gather(
            *(connect_and_cache(side, child) for side, child in items), return_exceptions=True
        )
        results_by_side = {side: result for (side, _), result in zip(items, results, strict=True)}
        for (side, _), result in zip(items, results, strict=True):
            if isinstance(result, BaseException):
                _LOGGER.warning("Connect failed on %s side: %s", side, result)
        if pair._automatic_connection_mode and shared_connection_slot_pressure(
            items, results_by_side, attempt_cursors
        ):
            async with contextlib.AsyncExitStack() as stack:
                guarded_disconnects: dict[str, GuardedDisconnect] = {}
                for _, child in items:
                    await stack.enter_async_context(child.async_command_operation_guard())
                for side, child in items:
                    guarded_disconnects[side] = await stack.enter_async_context(
                        child.async_connection_operation_guard()
                    )

                if not shared_connection_slot_pressure(items, results_by_side, attempt_cursors):
                    return any(result is True for result in results)
                if any(manual_disconnect_would_strand(child) for _, child in items):
                    _LOGGER.warning(
                        "Automatic paired connection cannot fall back to sequential "
                        "mode because disconnecting a pairing-only receiver would "
                        "strand it; retaining the usable concurrent link"
                    )
                    return any(result is True for result in results)
                _LOGGER.warning(
                    "Automatic paired connection fell back to sequential mode because "
                    "the concurrent connect exhausted an adapter's connection slots"
                )
                for side, child in items:
                    if not child.is_connected:
                        continue
                    child.cache_capability_controller()
                    if not await safe_disconnect(
                        side, child, disconnect=guarded_disconnects[side]
                    ):
                        return True
                pair._adopt_connection_mode(PAIR_CONNECTION_MODE_SEQUENTIAL)
            return await pair._async_connect_children(started_local_sides=started_local_sides)
        return any(result is True for result in results)

    async def fallback_after_connection_slot_exhaustion(
        self,
        error: BaseException,
        attempt_cursors: Mapping[str, ConnectionAttemptCursor],
    ) -> None:
        """Adopt sequential mode after a command-time connection-slot failure.

        The failing command remains failed because another side may already have
        acted. The next command uses the safe one-link path.
        """
        pair = self._pair
        if not pair._automatic_connection_mode or not self._is_active():
            return

        items = list(self._children.items())
        side_errors = error.side_errors if isinstance(error, PairedSideError) else {}
        results = {side: side_errors.get(side, error) for side, _ in items}
        if not any(
            connection_slot_exhausted(
                child, results[side], attempt_cursors.get(side, (None, None))
            )
            for side, child in items
        ):
            return

        # Quiesce both parent lanes and child command lanes before changing the
        # connection contract or releasing a live link. This also rechecks the
        # pairing-only safety property after any in-flight reconnect completed.
        async with (
            pair._connection_mode_transition_lock,
            self.group_lock,
            self.locked_target_sides(items),
            contextlib.AsyncExitStack() as stack,
        ):
            guarded_disconnects: dict[str, GuardedDisconnect] = {}
            for _, child in items:
                await stack.enter_async_context(child.async_command_operation_guard())
            for side, child in items:
                guarded_disconnects[side] = await stack.enter_async_context(
                    child.async_connection_operation_guard()
                )

            if not self._is_active():
                return
            if not shared_connection_slot_pressure(items, results, attempt_cursors):
                return
            if any(manual_disconnect_would_strand(child) for _, child in items):
                _LOGGER.warning(
                    "Automatic paired command cannot fall back to sequential "
                    "mode because disconnecting a pairing-only receiver would "
                    "strand it; retaining the usable concurrent link"
                )
                return

            for side, child in items:
                if not child.is_connected:
                    continue
                child.cache_capability_controller()
                if not await safe_disconnect(side, child, disconnect=guarded_disconnects[side]):
                    _LOGGER.warning(
                        "Automatic paired command could not release the %s "
                        "side, so concurrent mode remains active",
                        side,
                    )
                    return

            pair._adopt_connection_mode(PAIR_CONNECTION_MODE_SEQUENTIAL)
            _LOGGER.warning(
                "Automatic paired connection fell back to sequential mode "
                "after a command reconnect exhausted an adapter's connection slots"
            )


@dataclass
class SequentialActiveSide:
    """The receiver currently operating on the sequential link."""

    target: PairTarget
    stop: asyncio.Task[dict[str, BaseException]] | None = None
    stop_owns_original_release: bool = False


class SequentialTwoLinkTopology(PairTopology):
    """Two receivers sharing one link lane: connect, operate, then disconnect.

    Controllers own movement cleanup. Explicit STOP can reopen a released
    receiver when its profile requires delivery after link loss.
    """

    def __init__(self, pair: PairedBedCoordinator) -> None:
        super().__init__(pair)
        # Orders connection switching; one command cycle owns the link lane.
        self.command_lock = asyncio.Lock()
        self._cycle: SequentialCycle | None = None
        self._cycles: list[SequentialCycle] = []
        self._active_side: SequentialActiveSide | None = None

    @property
    def cycle(self) -> SequentialCycle | None:
        """Return the command cycle that owns the link lane, if one runs."""
        return self._cycle

    def held_cycles(self, side: str) -> tuple[SequentialCycle, ...]:
        """Snapshot holds on a side before they can connect or start writing."""
        return tuple(cycle for cycle in self._cycles if side in cycle.held_sides and not cycle.finished.done())

    def cancel_hold(self, cycle: SequentialCycle, target: PairTarget, scope: frozenset[str]) -> None:
        """End one captured cycle without preempting a newer movement."""
        from .coordinator import AdjustableBedCoordinator

        if cycle.finished.done() or not resources_overlap(cycle.resources, scope):
            return
        side = self._active_side
        if self._cycle is cycle and side is not None and side.stop is not None:
            return
        cycle.replaced.set()
        if self._cycle is not cycle:
            # The cycle never owned the link, and the lane guard will skip it.
            cycle.finished.set_result(None)
            return
        child = target[1]
        if isinstance(child, AdjustableBedCoordinator) and side is not None and side.target == target:
            scheduler = child.command_scheduler
            for handle in scheduler.held_commands():
                if handle.context.hold_lane_cancel is cycle.replaced:
                    scheduler.replace_hold(handle)

    @contextlib.contextmanager
    def _track_cycle(self, cycle: SequentialCycle) -> Generator[None]:
        self._cycles.append(cycle)
        error: BaseException | None = None
        try:
            yield
        except BaseException as err:
            error = err
            raise
        finally:
            if not cycle.finished.done():
                # The result covers movement cleanup and release of the link.
                cycle.finished.set_result(error)
            self._cycles.remove(cycle)

    def check_admission(self, targets: Collection[PairTarget], *, persistent_link_error: str | None = None) -> None:
        if persistent_link_error is not None:
            raise invalid(persistent_link_error)
        if len(targets) > 1 and linked_readiness_required(targets):
            raise ValueError("This linked profile requires concurrent ready physical receivers")

    def preempts_active(self, command_scope: frozenset[str]) -> bool:
        # The cycle holds the one link lane until every side finishes, so any
        # request on an active side preempts the whole cycle.
        del command_scope
        return True

    def capability_reload_guard(
        self, targets: Collection[PairTarget]
    ) -> contextlib.AbstractAsyncContextManager[None]:
        del targets
        return self.command_lock

    async def run(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        expected_controller: BedController | None = None,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        if prepare_linked is not None:
            raise invalid("live_capabilities_sequential")
        from .coordinator import AdjustableBedCoordinator

        del cancel_running
        admission = self._admission
        cycle = SequentialCycle(
            asyncio.current_task(), tuple(entry_cancel.items()), resources,
            asyncio.get_running_loop().create_future(),
            {
                side for side, child in targets
                if isinstance(child, AdjustableBedCoordinator) and child.command_scheduler.hold_requested
            },
        )
        for _, child in targets:
            if (
                isinstance(child, AdjustableBedCoordinator)
                and (hold := child.command_scheduler.paired_hold_admission) is not None
            ):
                hold.sequential_cycle = cycle
                if hold.replaced:
                    cycle.replaced.set()
        async with contextlib.AsyncExitStack() as lane:
            lane.enter_context(self._track_cycle(cycle))
            await self._join_lane(lane)
            # A STOP (or newer command) bumped one of OUR target sides while we
            # waited — drop this now-stale movement instead of starting it right
            # after the safety stop.
            if cycle.replaced.is_set() or any(
                admission.was_cancelled(s, resources, entry_cancel) for s, _ in targets
            ) or not admission.stop_epochs_match(targets, expected_stop_epochs):
                return

            admission.active_children = {child for _, child in targets}
            admission.active_group_targets = list(targets)
            self._cycle = cycle
            try:
                await self._run_cycle(
                    action, targets, op, entry_cancel, resources, expected_controller, cycle
                )
            except asyncio.CancelledError:
                # Cancelling the child tasks does not send a STOP. Controllers
                # with session-bound releases already settled their own cleanup.
                await self._pair._stop_children([
                    (side, child) for side, child in targets
                    if (controller := child.capability_controller) is None
                    or not controller.paired_abort_requires_registered_stop
                ])
                raise
            finally:
                self._cycle = None
                admission.active_children = set()
                admission.active_group_targets = []

    async def _run_cycle(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        entry_cancel: Mapping[str, tuple[int, ...]],
        resources: frozenset[str],
        expected_controller: BedController | None,
        cycle: SequentialCycle,
    ) -> None:
        """Run each side in turn holding only ONE BLE link at a time: connect the
        side, run its op, then disconnect it before moving to the next.

        On failure the loop stops at the first failing side; every side that was
        connected is disconnected, so nothing is left connected.

        ``entry_cancel`` is the per-side cancel counter captured at command entry:
        a STOP (or newer command) bumps it, so before starting each side we re-check
        and abort the rest of the cycle — otherwise a STOP during side A would still
        let side B connect and move.
        """
        from .coordinator import AdjustableBedCoordinator

        errors: dict[str, BaseException] = {}

        def cycle_cancelled() -> bool:
            # A STOP / newer command for ANY targeted side supersedes the whole
            # cycle — checking only the side about to run would let a later side
            # connect after an earlier side of a both-cycle was already cancelled.
            return cycle.replaced.is_set() or any(
                self._admission.was_cancelled(s, resources, entry_cancel) for s, _ in targets
            )

        last_side = targets[-1][0]
        for side, child in targets:
            if cycle_cancelled():
                # A STOP / newer command landed mid-cycle — abort before
                # connecting this side (the earlier side already disconnected).
                break

            local_role = selects_disconnected_transport(child)
            if local_role and not ready_disconnected_transport(child):
                errors[side] = ConnectionError(f"{side} local transport is selected but not ready")
                break

            # A queued live-only action may neither switch sides nor open a link.
            if expected_controller is not None and (
                child.controller is not expected_controller or not child.is_connected
            ):
                errors[side] = BedNotConnectedError()
                break

            # One-link guard: release any OTHER side that is still connected (it
            # may have been connected out-of-band, e.g. a per-side diagnostic
            # Connect button) before opening this link, so we never hold two.
            if expected_controller is None and not await self._release_other_sides(child):
                errors[side] = failed("side_not_released", side="other")
                break
            if cycle_cancelled():
                break

            try:
                connected = local_role or expected_controller is not None or await child.async_connect()
            except Exception as err:
                errors[side] = err
                break
            if not connected:
                errors[side] = failed(
                    "side_pairing_window_closed"
                    if child.refused_outside_pairing_window
                    else "side_not_connected",
                    side=side,
                )
                break

            # A STOP (or newer command) may have landed WHILE we were connecting —
            # stop_children couldn't reach this side then (it wasn't connected
            # yet), so re-check now and bail (releasing the link) instead of
            # starting a motor command after the STOP was accepted.
            if cycle_cancelled():
                if not local_role and not await safe_disconnect(side, child):
                    # The post-cancel release raised — surface it; the one-link
                    # guard may have failed.
                    errors[side] = failed("side_not_released", side=side)
                break

            active_side = SequentialActiveSide((side, child))
            self._active_side = active_side
            op_error: BaseException | None = None
            track_hold = (
                child.command_scheduler.track_hold_start(partial(cycle.held_sides.add, side), cycle.replaced)
                if isinstance(child, AdjustableBedCoordinator)
                else contextlib.nullcontext()
            )
            try:
                with more_commands_follow(side != last_side), track_hold:
                    await op(child)
            except Exception as err:
                op_error = err
            finally:
                try:
                    # STOP owns any fallback on this link after the movement exits.
                    if (stop := active_side.stop) is not None:
                        async def wait_for_stop(task: asyncio.Task[dict[str, BaseException]]) -> None:
                            await task

                        await settle_cancellation(wait_for_stop(stop))
                finally:
                    # Repeated STOPs can still join the original release during teardown.
                    if not active_side.stop_owns_original_release:
                        self._active_side = None
                    try:
                        disconnected = local_role or await safe_disconnect(side, child)
                    finally:
                        self._active_side = None
            if op_error is not None or not disconnected:
                if op_error is not None:
                    errors[side] = op_error
                if not disconnected:
                    # The connection release failed too, so the link may
                    # still be live: its own entry, beside the command's reason.
                    key = side if op_error is None else f"{side} (disconnect)"
                    errors[key] = failed("side_not_released", side=side)
                break
        if errors:
            raise PairedSideError(action, errors)

    async def _join_lane(self, lane: contextlib.AsyncExitStack) -> None:
        # STOP reserves the transition lane first. Join the command lane
        # through that same gate so a queued STOP cannot be overtaken.
        # Release the gate before running: STOP must still preempt a cycle.
        if any(self._reconnects_for_stop(child) for child in self._children.values()):
            async with self._pair._connection_mode_transition_lock:
                await lane.enter_async_context(self.command_lock)
        else:
            await lane.enter_async_context(self.command_lock)

    @contextlib.asynccontextmanager
    async def own_link(
        self, child: BedChild, *, admit: Callable[[], None] | None = None,
    ) -> AsyncGenerator[None]:
        """Hold the one link lane for ``child``'s own connection, other sides released."""
        async with contextlib.AsyncExitStack() as lane:
            await self._join_lane(lane)
            if admit is not None:
                admit()
            if not await self._release_other_sides(child):
                raise failed("side_not_released", side="other")
            yield

    async def _release_other_sides(self, keep: BedChild) -> bool:
        """Disconnect every side except ``keep`` (the one-link guard before a
        sequential connect). Returns False if any disconnect failed, so the caller
        can abort rather than risk opening a second link."""
        ok = True
        for side, child in self._children.items():
            if child is not keep and child.is_connected:
                if not await safe_disconnect(side, child):
                    ok = False
        return ok

    async def stop_children(self, targets: list[PairTarget]) -> dict[str, BaseException]:
        """Settle STOP on live links, ready local transports and failed releases.

        Reopening released sides is reserved for explicit STOP and its profile
        policy, under the one-link guard.
        """
        return await stop_targets(
            [
                (side, child)
                for side, child in targets
                if can_stop_without_reconnect(child)
            ]
        )

    async def explicit_stop_children(self, targets: list[PairTarget]) -> dict[str, BaseException]:
        if any(self._reconnects_for_stop(child) for _, child in targets):
            for _, child in targets:
                if child in self._admission.active_children:
                    child.request_command_cancel()
            async with self.command_lock:
                return await self._stop_with_link_guard(targets, stop_targets)
        return await self.stop_children(targets)

    def admit_active_stop(
        self, targets: list[PairTarget], resource: str, stop_fn: ChildCommand | None = None,
    ) -> tuple[PairTarget, asyncio.Task[dict[str, BaseException]]] | None:
        """Reserve a STOP on the active side before the command loses its owner."""
        active = self._active_side
        if active is None or active.target not in targets:
            return None

        from .coordinator import AdjustableBedCoordinator

        side, child = active.target
        if not isinstance(child, AdjustableBedCoordinator):
            return None
        receiver_stop = stop_fn is not None and resource == "*"
        # A custom receiver STOP still sends its own frame after movement cleanup.
        original_release = not receiver_stop and (
            active.stop_owns_original_release or child.has_active_sequential_release()
        )
        if not original_release and (stop_fn is None or resource not in ("*", "motor:*")):
            return None
        if active.stop is not None:
            return None if receiver_stop else (active.target, active.stop)
        controller = child.controller
        if not original_release and (
            not child.is_connected
            or controller is None
            or (not receiver_stop and controller.stop_on_active_sequential_link is not True)
        ):
            return None

        async def stop() -> dict[str, BaseException]:
            try:
                with child.hold_command_connection():
                    if original_release:
                        await child.admit_stop_command(
                            current_link_only=True, resources=command_resources(resource),
                        )
                    else:
                        assert stop_fn is not None
                        await child.async_stop_motor(
                            stop_fn, resource, stream_member=False, require_current_link=True
                        )
            except (Exception, asyncio.CancelledError) as err:
                _LOGGER.warning("STOP failed on %s side (%s): %s", side, child.address, err)
                return {side: err}
            return {}

        # Capture the scheduler owner before the movement sees cancellation.
        active.stop_owns_original_release = original_release
        active.stop = asyncio.create_task(stop(), eager_start=True)
        return active.target, active.stop

    async def stop_motor(
        self, targets: list[PairTarget], stop_fn: ChildCommand, resource: str
    ) -> dict[str, BaseException]:
        """Cancel cycling work before delivering a scoped STOP.

        Custom receiver STOPs and opted-in sides can reconnect under the
        one-link guard. Other cycling sides keep their controller's own cleanup.
        """
        cycling = self._admission.active_children
        receiver_stop = resource == "*"
        scope = command_resources("motor:*" if resource.startswith("motor:") else resource)
        for _, child in targets:
            if child in cycling:
                child.request_command_cancel(resources=scope)
        idle = [
            (side, child) for side, child in targets
            if child not in cycling
            or receiver_stop
            or self._reconnects_for_stop(child)
            or getattr(child, "has_failed_hold_release", False) is True
        ]
        if receiver_stop or any(self._reconnects_for_stop(child) for _, child in idle):
            async def stop(items: list[PairTarget]) -> dict[str, BaseException]:
                return await stop_motor_targets(items, stop_fn, resource)

            async with self.command_lock:
                return await self._stop_with_link_guard(idle, stop, reconnect=receiver_stop)
        return await stop_motor_targets(
            [
                (side, child)
                for side, child in idle
                if can_stop_without_reconnect(child)
            ],
            stop_fn,
            resource,
        )

    @staticmethod
    def _reconnects_for_stop(child: BedChild) -> bool:
        configured = getattr(child, "reconnect_for_explicit_stop", None)
        if isinstance(configured, bool):
            return configured
        controller = child.capability_controller
        return getattr(controller, "reconnect_for_explicit_stop", False) is True

    async def _stop_with_link_guard(
        self,
        targets: list[PairTarget],
        stop: Callable[[list[PairTarget]], Coroutine[Any, Any, dict[str, BaseException]]],
        *,
        reconnect: bool = False,
    ) -> dict[str, BaseException]:
        """Deliver explicit STOPs without assuming a released link halted motion."""
        errors: dict[str, BaseException] = {}
        # A link that is still open takes its STOP before another side needs the lane.
        for side, child in sorted(targets, key=lambda target: not target[1].is_connected):
            reconnect_child = reconnect or self._reconnects_for_stop(child)
            if not (reconnect_child or can_stop_without_reconnect(child)):
                continue
            if reconnect_child and not await self._release_other_sides(child):
                errors[side] = failed("side_not_released", side="other")
                continue
            errors.update(await stop([(side, child)]))
            if reconnect_child and not await safe_disconnect(side, child):
                errors[f"{side} (disconnect)"] = failed("side_not_released", side=side)
        return errors

    async def connect_children(self, *, started_local_sides: Collection[str] = ()) -> bool:
        """Verify each side once, then release it; commands reconnect on demand.

        This is also where a capability snapshot is captured.
        """
        any_connected = False
        for side, child in list(self._children.items()):
            if selects_disconnected_transport(child):
                if side not in started_local_sides and not ready_disconnected_transport(child):
                    raise ConnectionError(f"{side} local transport is selected but not ready")
                child.cache_capability_controller()
                any_connected = True
                continue
            if not await self._release_other_sides(child):
                break
            try:
                connected = await child.async_connect()
            except Exception as err:
                _LOGGER.warning("Connect failed on %s side: %s", side, err)
                continue
            if connected:
                any_connected = True
                # Keep the just-discovered live controller as this side's
                # offline capability source BEFORE releasing the link, so its
                # per-side entities still build after this disconnect (which
                # drops the live controller).
                child.cache_capability_controller()
                if not await safe_disconnect(side, child):
                    # Releasing the just-verified side raised: opening the next
                    # side now could hold two links at once, which the single-
                    # connection profile must never do (the reference app
                    # strictly disconnects-before-connect and aborts on a
                    # genuine disconnect error). Stop verifying the rest — one
                    # side left up beats two — commands reconnect on demand.
                    _LOGGER.warning(
                        "Could not release %s side after verify; skipping the "
                        "remaining side(s) to keep a single BLE link",
                        side,
                    )
                    break
        return any_connected


class SingleLinkSideAwareTopology(_SideLaneTopology):
    """One receiver serving logical left and right sides on one link."""

    def __init__(self, pair: SingleAddressPairedCoordinator, *, native_both: bool) -> None:
        super().__init__(pair)
        self._single = pair
        self.native_both = native_both

    @property
    def shared_command_timer(self) -> bool:
        controller = self._single.inner.capability_controller
        return controller is not None and controller.commands_share_timer is True

    def targets_for(self, side: str, *, split_both: bool = False) -> list[PairTarget]:
        targets = super().targets_for(side)
        if side == SIDE_BOTH and self.native_both and not split_both:
            both = self._single._single_both
            return [(SIDE_LEFT, both), (SIDE_RIGHT, both)]
        return targets

    def _is_native_group(self, targets: Collection[PairTarget]) -> bool:
        return self.native_both and len({id(child) for _, child in targets}) == 1

    async def _run_linked(
        self,
        action: str,
        targets: list[PairTarget],
        op: ChildOperation,
        *,
        cancel_running: bool,
        resources: frozenset[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None = None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        """Serialize non-native both over the one physical command lock."""
        if prepare_linked is not None:
            raise invalid("single_command_target_required")
        del cancel_running
        admission = self._admission
        if not admission.stop_epochs_match(targets, expected_stop_epochs):
            return
        try:
            if self._is_native_group(targets):
                if admission.admission_was_cancelled(
                    targets, resources, entry_cancel, expected_stop_epochs
                ):
                    return
                await op(targets[0][1])
                return

            errors: dict[str, BaseException] = {}
            for side, child in targets:
                if any(
                    admission.was_cancelled(target_side, resources, entry_cancel)
                    for target_side, _ in targets
                ) or not admission.stop_epochs_match(targets, expected_stop_epochs):
                    return
                try:
                    with more_commands_follow(side != targets[-1][0]):
                        await op(child)
                except Exception as err:
                    errors[side] = err
                    break
            if errors:
                stop_targets = [
                    (side, self._children[side]) for side in PAIR_SIDES if side in self._children
                ]
                stop_errors = await self._pair._stop_children(stop_targets)
                raise PairedSideError(action, merge_stop_errors(errors, stop_errors))
        except asyncio.CancelledError:
            await self._pair._stop_children(targets)
            raise
        except Exception as err:
            if self._is_native_group(targets):
                stop_errors = await self._pair._stop_children([(SIDE_BOTH, targets[0][1])])
                raise PairedSideError(
                    action, merge_stop_errors({SIDE_BOTH: err}, stop_errors)
                ) from err
            raise

    async def stop_children(self, targets: list[PairTarget]) -> dict[str, BaseException]:
        from .paired_coordinator import SingleAddressSideCoordinator

        if self.native_both and len(targets) > 1 and len({id(child) for _, child in targets}) == 1:
            targets = [(SIDE_BOTH, targets[0][1])]
        elif len(targets) > 1 and all(
            isinstance(child, SingleAddressSideCoordinator) for _, child in targets
        ):
            # The logical sides share one scheduler. Cancel its existing work
            # once, then preserve and serialize both side-bound STOP writes.
            # Letting each wrapper cancel independently can remove the STOP that
            # the previous wrapper just queued.
            self._single.inner.request_command_cancel()
            errors: dict[str, BaseException] = {}
            for side, child in targets:
                assert isinstance(child, SingleAddressSideCoordinator)
                try:
                    await child.async_stop_command(cancel_running=False)
                except BaseException as err:
                    errors[side] = err
                    _LOGGER.warning(
                        "STOP failed on %s logical side (%s): %s",
                        side,
                        child.address,
                        err,
                    )
            return errors
        return await stop_targets(targets)

    async def connect_children(self, *, started_local_sides: Collection[str] = ()) -> bool:
        """Connect the one physical link shared by both logical sides."""
        del started_local_sides
        return await self._single.inner.async_connect()
