"""Device-scoped command admission for adjustable beds.

The scheduler deliberately treats controller operations as opaque. It orders
them, scopes replacement to the resources they control, and provides an atomic
prepare/commit gate for paired coordinators, but it never slices or interleaves
protocol coroutines. Protocol-specific concurrency can be added behind a
different execution strategy once its wire behaviour is proven.

A held intent (``CommandKind.HOLD``, #483) also carries a lease: an owner, a
generation and a monotonic deadline. Renewing a live lease replaces its
deadline without touching the wire. When the deadline passes, the scheduler
cancels the hold through its own cancel event, so the controller runs the same
cleanup a STOP or replacement would. A generation that has ended is never
admitted or renewed again, and leases live only in memory.

The merged-stream strategy (#516) is the one exception to opaque operations.
It is used only for motors a controller declares in
``ExecutionCapabilities.concurrent``. One streamer per device owns the wire as
a single ``CommandKind.STREAM`` intent, and holds and timed moves on disjoint
motors join it as members. Each tick the controller composes the live members
into its frames; a member that ends gets its own cleanup, and the last one out
runs the profile release.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Collection, Coroutine, Generator, Mapping
from contextvars import Context, ContextVar, Token, copy_context
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol
from uuid import uuid4

from .errors import BedNotConnectedError

if TYPE_CHECKING:
    from .beds.base import BedController
    from .paired_topology import SequentialCycle

_LOGGER = logging.getLogger(__name__)

ALL_COMMAND_RESOURCES: Final = frozenset({"*"})
MAX_RECENT_COMMAND_RECORDS: Final = 20
# Ended lease generations are remembered so a late renewal cannot restart a
# hold. Live and reserved leases are never evicted.
MAX_HOLD_LEASE_RECORDS: Final = 128


class CommandKind(StrEnum):
    """Broad command category used by diagnostics and future strategies."""

    COMMAND = "command"
    SEEK = "seek"
    GROUP = "group"
    INSPECTION = "inspection"
    STOP = "stop"
    HOLD = "hold"
    STREAM = "stream"
    SAFETY = "safety"
    """A bounded safety sequence survives ordinary replacement, but never STOP."""


class CommandState(StrEnum):
    """Lifecycle state of an admitted command."""

    QUEUED = "queued"
    PREPARED = "prepared"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class CommandOutcome(StrEnum):
    """Terminal result of a command handle."""

    COMPLETED = "completed"
    REPLACED = "replaced"
    STOPPED = "stopped"
    RELEASED = "released"
    CALLER_CANCELLED = "caller_cancelled"
    GROUP_ABORTED = "group_aborted"
    SHUTDOWN = "shutdown"
    TIMEOUT = "timeout"
    FAILED = "failed"
    EXPIRED = "expired"
    DISCONNECTED = "disconnected"


class PreparedCommandInvalidated(RuntimeError):
    """Raised when a linked command loses its reservation before completion."""


class PairedFramesEnded(Exception):
    """One side of a linked hold finished or reached its frame deadline."""


class PairedFrameWriter(Protocol):
    """Run one write in the linked frame order with an optional wait deadline."""

    def __call__(
        self, write: Callable[[], Awaitable[None]], *, deadline: float | None = None,
    ) -> Awaitable[None]: ...


class StaleHoldLease(RuntimeError):
    """Raised when a hold names a generation that has ended or been superseded."""


class HoldClaim(StrEnum):
    """What a hold lease request may do on one device."""

    RENEW = "renew"
    """A live or reserved lease of this generation takes the new deadline."""
    START = "start"
    """No live lease of this generation exists; a new hold may be admitted."""
    STALE = "stale"
    """The generation has ended, was superseded, or names another action."""


@dataclass(frozen=True, slots=True)
class HoldLease:
    """One caller's claim on a held motion, renewable until it ends."""

    owner: str
    generation: int
    action: str
    """The held motion within the resources, such as a direction or control."""
    duration_s: float
    """How long the hold lasts after this request unless renewed again."""

    def __post_init__(self) -> None:
        if not self.owner or not self.action:
            raise ValueError("A hold lease needs an owner and an action")
        if isinstance(self.generation, bool) or self.generation < 0:
            raise ValueError("A hold lease generation must be a non-negative integer")
        if not self.duration_s > 0:
            raise ValueError("A hold lease must last a positive duration")


@dataclass(slots=True)
class HoldWindow:
    """One press's hold of a control, and the route its renewals follow."""

    control: str | None
    generation: int
    deadline: float
    windowed: bool = True
    ended: bool = False
    expired: bool = False
    # The commands this press started, one per physical side.
    commands: list[CommandContext] = field(default_factory=list)

    @property
    def lapsed(self) -> bool:
        """Whether renewals stopped, even before the deadline keeper notices."""
        return self.expired or asyncio.get_running_loop().time() >= self.deadline

    def cancel(self) -> None:
        """End this press and let its admitted commands release their links."""
        self.expired = True
        for context in self.commands:
            if context.active and not context.cancel_event.is_set():
                context.request_cancel(CommandOutcome.STOPPED)


class HoldWindows:
    """One bed's presses keyed by side, owner and generation.

    Ended presses are remembered, bounded, so a late renewal of an ended press
    never starts motion again. A reloaded bed gets a new runtime and starts empty.
    """

    __slots__ = ("_presses",)
    ENDED_KEPT: Final = 64

    def __init__(self) -> None:
        self._presses: OrderedDict[tuple[str, str, int], HoldWindow] = OrderedDict()

    def get(self, side: str, owner: str) -> HoldWindow | None:
        """Return this scope's latest press."""
        return next(
            (press for key, press in reversed(self._presses.items()) if key[:2] == (side, owner)),
            None,
        )

    def release(self, side: str, owner: str, generation: int) -> None:
        """Release this generation, including a start still on its way to admission."""
        if (press := self._presses.get((side, owner, generation))) is not None:
            if not press.ended:
                press.cancel()
            return
        latest = self.get(side, owner)
        if latest is None or generation > latest.generation:
            self.remember(side, owner, HoldWindow(None, generation, 0.0, ended=True))

    def remember(self, side: str, owner: str, press: HoldWindow) -> None:
        key = (side, owner, press.generation)
        for prior, previous in tuple(self._presses.items()):
            if prior[:2] == key[:2] and prior != key and previous.ended:
                del self._presses[prior]
        self._presses[key] = press
        self._presses.move_to_end(key)
        ended = [k for k, w in self._presses.items() if w.ended]
        for stale in ended[: max(0, len(ended) - self.ENDED_KEPT)]:
            del self._presses[stale]


@dataclass(slots=True, eq=False)
class _LeaseRecord:
    """Scheduler-side state of one owner's lease on one resource set."""

    generation: int
    action: str
    resources: frozenset[str]
    deadline: float
    reserved_at: float
    handle: CommandHandle | None = None
    member: StreamMember | None = None
    ended: bool = False
    timer: asyncio.TimerHandle | None = None
    ceiling: float | None = None
    """Event-loop time no renewal can extend the running hold past."""


@dataclass(slots=True, eq=False)
class StreamMember:
    """One motor's held or timed motion inside a merged stream (#516)."""

    motor: str
    """The controller's motor key, for composing frames."""
    resource: str
    """The scheduler resource this member owns; one member per resource."""
    action: str
    """The direction or control being held."""
    deadline: float
    """Event-loop time at which the member ends unless its lease is renewed."""
    duration_s: float | None = None
    """A timed move's budget, counted from its first written tick, like the
    serial path's budget after connection. ``deadline`` applies until then."""
    lease: HoldLease | None = None
    ceiling: float | None = None
    """Event-loop time no renewal can extend the member past."""
    outcome: CommandOutcome | None = None
    error: BaseException | None = None
    cleanup_error: BaseException | None = None
    """The release result for scoped STOP, independent of the movement result."""
    done: asyncio.Event = field(default_factory=asyncio.Event)
    on_wire: Callable[[], None] | None = None
    """Called once, as the first write carrying this member starts."""
    on_left: Callable[[float | None], None] | None = None
    """Called once when the member settles, if it reached the wire: the
    seconds from its first write to its retirement, or None when it failed."""
    wire_started: float | None = None
    left_at: float | None = None

    def settle(self) -> None:
        """Resolve the caller and report how long the motion ran."""
        if self.done.is_set():
            return
        self.done.set()
        if self.on_left is None or self.wire_started is None:
            return
        failed = self.error is not None or self.outcome is CommandOutcome.FAILED
        left_at = self.left_at if self.left_at is not None else asyncio.get_running_loop().time()
        try:
            self.on_left(None if failed else max(0.0, left_at - self.wire_started))
        except Exception:
            _LOGGER.exception("Stream member timing observer failed")


class StreamReleaseRequired(Exception):
    """A member's cleanup could not send a reduced frame and needs a full release."""


class StreamCleanupDeferred(Exception):
    """Defer cleanup to a survivor mask or full release.

    A driver using this must count the survivor mask as a command frame
    only after its write succeeds.
    """


class StreamDriver(Protocol):
    """What a merged stream needs from a controller that composes members."""

    @property
    def stream_tick_s(self) -> float:
        """Refresh interval of the composed frames."""
        ...

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        """Write one composed refresh carrying every live member."""
        ...

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...]
    ) -> None:
        """Clean up one member, defer to a survivor write, or require full release."""
        ...

    async def release_stream(self) -> None:
        """Run the profile release after the last member has ended."""
        ...


StreamRunner = Callable[[Callable[[StreamDriver], Awaitable[None]]], Awaitable[None]]
"""Runs the stream body with the live controller, inside the device's wire lane."""


class _MergedStream:
    """One streamer that owns the wire for members on disjoint motors."""

    def __init__(self, scheduler: DeviceCommandScheduler, resources: frozenset[str]) -> None:
        self.scheduler = scheduler
        self.resources = resources
        self.members: dict[str, StreamMember] = {}
        self.ending: deque[StreamMember] = deque()
        self.handle: CommandHandle | None = None
        self.membership_changed = False
        self.wake = asyncio.Event()
        self.closing = False
        self.awaiting_cleanup: list[StreamMember] = []
        self.cleaning: StreamMember | None = None

    @property
    def accepting(self) -> bool:
        handle = self.handle
        return (
            handle is not None
            and not self.closing
            and not handle.future.done()
            and not handle.context.cancel_event.is_set()
        )

    def join(self, member: StreamMember) -> None:
        previous = self.members.get(member.resource)
        if previous is not None:
            # Same-motor replacement is atomic: the stream never looks empty.
            self.retire(previous, CommandOutcome.REPLACED, close_if_empty=False)
        self.members[member.resource] = member
        self.membership_changed = True
        self.wake.set()

    def retire(
        self, member: StreamMember, outcome: CommandOutcome, *, close_if_empty: bool = True
    ) -> None:
        """Remove a live member; its cleanup runs on the streamer's next pass.

        Removing the last member closes admission at once, whoever removed it,
        so a newcomer starts a fresh stream behind this one's release.
        """
        if self.members.get(member.resource) is not member:
            return
        del self.members[member.resource]
        member.outcome = outcome
        now = asyncio.get_running_loop().time()
        if member.left_at is None:
            # An expired member stopped moving at its deadline, however late
            # the streamer noticed; an interrupted write stamped it already.
            member.left_at = min(now, member.deadline) if outcome is CommandOutcome.EXPIRED else now
        self.ending.append(member)
        self.scheduler._end_member_lease(member)
        self.membership_changed = True
        if close_if_empty and not self.members:
            self.closing = True
        self.wake.set()

    def abandon(self, outcome: CommandOutcome, error: BaseException | None = None) -> None:
        """Resolve every member still waiting, with the stream's failure if any."""
        cleaning = (self.cleaning,) if self.cleaning is not None else ()
        for member in (*self.members.values(), *self.ending, *cleaning, *self.awaiting_cleanup):
            if member.done.is_set():
                continue
            member.outcome = member.outcome or outcome
            if error is not None and member.error is None:
                member.error = error
            self.scheduler._end_member_lease(member)
            member.settle()
        self.members.clear()
        self.ending.clear()
        self.scheduler._forget_stream(self)

    async def run(self, context: CommandContext, runner: StreamRunner) -> None:
        try:
            await runner(lambda driver: self._stream(context, driver))
        except asyncio.CancelledError:
            self.abandon(context.cancel_reason or CommandOutcome.CALLER_CANCELLED)
            raise
        except BaseException as err:
            # A connection, tick or release failure reaches every member it ended.
            self.abandon(CommandOutcome.FAILED, err)
            raise
        else:
            # A runner that returned without running the body (preempted while
            # waiting for the link) ends its members as cancelled.
            self.abandon(context.cancel_reason or CommandOutcome.STOPPED)

    def _stamp_live(self) -> None:
        """Stop the travel clock of every live member (idempotent)."""
        stopped_at = asyncio.get_running_loop().time()
        for member in self.members.values():
            if member.left_at is None:
                # A member whose deadline passed while the streamer was busy
                # stopped moving at that deadline.
                member.left_at = min(stopped_at, member.deadline)

    async def _clock_on_stop(self, cancel_event: asyncio.Event) -> None:
        # STOP or replacement stops every member's travel at once, whatever
        # the streamer is awaiting: a write unwinding or a member's cleanup.
        await cancel_event.wait()
        self._stamp_live()

    async def _stream(self, context: CommandContext, driver: StreamDriver) -> None:
        loop = asyncio.get_running_loop()
        next_tick = loop.time()
        failure: BaseException | None = None
        clock = asyncio.ensure_future(self._clock_on_stop(context.cancel_event))
        try:
            while True:
                # Cleanup awaits the wire, so recheck deadlines until none is
                # overdue: an expired member must never reach another tick.
                while True:
                    now = loop.time()
                    deadline = getattr(driver, "stream_deadline", None)
                    for member in tuple(self.members.values()):
                        if deadline is not None and deadline <= now:
                            member.deadline = min(member.deadline, deadline)
                        if member.deadline <= now:
                            self.retire(member, CommandOutcome.EXPIRED)
                    if not self.ending:
                        break
                    if not self.members:
                        # Close before yielding to the cleanup task, so a ready
                        # newcomer cannot join a stream that is ending.
                        self.closing = True
                    await _settled(self._clean_up(driver))
                if not self.members or context.cancel_event.is_set():
                    break
                self.wake.clear()
                if self.membership_changed or loop.time() >= next_tick:
                    self.membership_changed = False
                    members = tuple(self.members.values())
                    # A timed move's budget starts as its first write starts,
                    # like the serial path's timeout around its write loop.
                    started = loop.time()
                    for member in members:
                        if member.duration_s is not None:
                            member.deadline = started + member.duration_s
                            member.duration_s = None
                        if member.wire_started is None:
                            member.wire_started = started
                            if member.on_wire is not None:
                                try:
                                    member.on_wire()
                                except Exception:
                                    _LOGGER.exception("Stream member timing observer failed")
                    await self._write_tick(driver, members, context)
                    # Fixed rate from each write's start, so a slow link does not
                    # stretch the refresh period past a watchdog. A write that
                    # overruns its slot is followed at once, never by a burst.
                    next_tick = started + driver.stream_tick_s
                if self.membership_changed:
                    continue
                earliest = min(member.deadline for member in self.members.values())
                if (deadline := getattr(driver, "stream_deadline", None)) is not None:
                    earliest = min(earliest, deadline)
                timeout = max(0.0, min(next_tick, earliest) - loop.time())
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(timeout):
                        await _first_set(self.wake, context.cancel_event)
        except BaseException as err:
            failure = err
            raise
        finally:
            if context.cancel_event.is_set():
                self._stamp_live()  # the watcher may not have run yet
            clock.cancel()
            # STOP, replacement, shutdown or a failure: every member ends here,
            # each with its own cleanup, then the profile release. New members
            # start a fresh stream behind this one.
            self.closing = True
            outcome = (
                CommandOutcome.FAILED
                if failure is not None and not isinstance(failure, asyncio.CancelledError)
                else context.cancel_reason or CommandOutcome.STOPPED
            )
            for member in tuple(self.members.values()):
                self.retire(member, outcome)
            if outcome is CommandOutcome.FAILED and failure is not None:
                # Members retired just before the failure have not settled yet;
                # the failure is theirs too.
                for member in (*self.ending, *self.awaiting_cleanup):
                    if not member.done.is_set():
                        member.outcome = CommandOutcome.FAILED
                        member.error = member.error or failure
            # A STOP arriving now cancels this task; the cleanup and release
            # still finish before the wire lane is handed on.
            await _settled(self._close(driver, context))

    async def _write_tick(
        self,
        driver: StreamDriver,
        members: tuple[StreamMember, ...],
        context: CommandContext,
    ) -> None:
        """Write one composed tick, abandoning it once a member in it ends.

        Deadlines and lease expiry keep running while the write is in flight;
        a write that outlives a member's deadline, or a member stopped
        meanwhile, is cancelled as the serial path's timeout cancels its write.
        """
        loop = asyncio.get_running_loop()
        frames_before = context.frames_written
        tick = asyncio.ensure_future(driver.write_stream_tick(members))
        ours = False
        stopping = False
        try:
            while not tick.done():
                live = [m for m in members if self.members.get(m.resource) is m]
                overdue = [m for m in live if m.deadline <= loop.time()]
                # Retire at the interruption, before the write unwinds, so the
                # unwinding never counts as travel.
                for member in overdue:
                    self.retire(member, CommandOutcome.EXPIRED)
                if context.cancel_event.is_set():
                    stopping = True
                    break
                if overdue or len(live) < len(members):
                    break
                self.wake.clear()
                timeout = max(0.0, min(m.deadline for m in live) - loop.time())
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(timeout):
                        await _first_set_or_done(tick, self.wake, context.cancel_event)
        except asyncio.CancelledError:
            stopping = True  # STOP preempted the streamer task itself
            raise
        finally:
            # The STOP watcher in _stream also stamps; stamping here as well
            # covers a streamer cancelled without its cancel event.
            stamp_stopped = self._stamp_live
            if not tick.done():
                if stopping or context.cancel_event.is_set():
                    stamp_stopped()
                ours = True
                tick.cancel()
            # Never hand the wire on while this write is still running, even
            # when a STOP cancels the streamer meanwhile. A STOP arriving
            # during the unwinding still stops the clock at once.
            interrupted = False
            while not tick.done():
                try:
                    if context.cancel_event.is_set():
                        stamp_stopped()
                        await asyncio.wait({tick})
                    else:
                        await _first_set_or_done(tick, context.cancel_event)
                except asyncio.CancelledError:
                    interrupted = True
                    stamp_stopped()
            # A failed write outranks the STOP that cancelled the streamer:
            # its members must report the failure, not a clean stop.
            error = None if tick.cancelled() else tick.exception()
            if error is not None:
                raise error
            if interrupted:
                raise asyncio.CancelledError
        if not tick.cancelled():
            self._settle_survivor_cleanup(context, frames_before)
        elif not ours:
            # Something under the write cancelled it: the frame's fate is
            # unknown, so the stream fails and every member is cleaned up.
            raise RuntimeError("A stream write was cancelled")

    def _settle_survivor_cleanup(self, context: CommandContext, frames_before: int) -> None:
        # An admission skip may return normally. Require a completed write
        # before treating the survivor mask as a receipt for a scoped STOP.
        if not self.closing and context.frames_written > frames_before:
            for member in self.awaiting_cleanup:
                member.settle()
            self.awaiting_cleanup.clear()

    async def _close(self, driver: StreamDriver, context: CommandContext) -> None:
        try:
            await self._clean_up(driver)
        finally:
            release_error: BaseException | None = None
            try:
                await driver.release_stream()
            except BaseException as err:
                release_error = err
                for member in self.awaiting_cleanup:
                    member.error = member.error or err
                    member.outcome = CommandOutcome.FAILED
                raise
            finally:
                # The last members out return after the release, as a
                # serial move returns after its STOP.
                for member in self.awaiting_cleanup:
                    member.cleanup_error = (
                        None if context.cleanup_stop_sent else release_error or member.cleanup_error
                    )
                    member.settle()

    async def _clean_up(self, driver: StreamDriver) -> None:
        """Run every ending member's cleanup, then raise the first failure."""
        first_error: BaseException | None = None
        while self.ending:
            handle = self.handle
            context = handle.context if handle is not None else None
            if context is not None and context.cancel_event.is_set():
                # STOP, replacement or shutdown ends every member: no reduced
                # frame may carry a motor that is about to stop.
                for live in tuple(self.members.values()):
                    self.retire(live, context.cancel_reason or CommandOutcome.STOPPED)
            if not self.members:
                # Last ones out: newcomers queue behind this release instead
                # of joining while it is under way.
                self.closing = True
            member = self.ending.popleft()
            # Held until finalized, so no exit path can lose its caller.
            self.cleaning = member
            cancelled = False
            deferred = False
            frames_before = context.frames_written if context is not None else 0
            try:
                await driver.end_stream_member(member, tuple(self.members.values()))
            except StreamCleanupDeferred:
                deferred = True
            except StreamReleaseRequired:
                # The reduced frame never reached the wire. Retire survivors
                # and settle every pending STOP from the full release.
                now = asyncio.get_running_loop().time()
                cancel_reason = context.cancel_reason if context is not None else None
                for live in tuple(self.members.values()):
                    outcome = CommandOutcome.EXPIRED if live.deadline <= now else (
                        cancel_reason or CommandOutcome.STOPPED
                    )
                    self.retire(live, outcome)
            except asyncio.CancelledError as err:
                # An awaited write was cancelled under the cleanup: the cleanup
                # did not complete, which is a failure for this member.
                task = asyncio.current_task()
                cancelled = task is not None and task.cancelling() > 0
                failure = RuntimeError(f"{member.motor} cleanup was cancelled")
                failure.__cause__ = err
                member.cleanup_error = failure
                member.error = failure
                member.outcome = CommandOutcome.FAILED
                first_error = first_error or failure
            except Exception as err:
                member.cleanup_error = err
                member.error = err
                member.outcome = CommandOutcome.FAILED
                first_error = first_error or err
            else:
                if context is not None:
                    self._settle_survivor_cleanup(context, frames_before)
            finally:
                self.cleaning = None
                needs_release = not self.members or first_error is not None
                if needs_release:
                    self.closing = True
                if needs_release or deferred:
                    self.awaiting_cleanup.append(member)
                else:
                    member.settle()
            if cancelled:
                raise asyncio.CancelledError
        if first_error is not None:
            raise first_error


async def _settled(cleanup: Coroutine[Any, Any, None]) -> None:
    """Finish ``cleanup`` even when the caller is cancelled meanwhile."""
    task = asyncio.ensure_future(cleanup)
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(task)
        if not task.cancelled():
            task.exception()  # members already carry a cleanup failure
        raise


async def _first_set_or_done(task: asyncio.Future[None], *events: asyncio.Event) -> None:
    waiters = [asyncio.ensure_future(event.wait()) for event in events]
    try:
        await asyncio.wait({task, *waiters}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)


async def _first_set(*events: asyncio.Event) -> None:
    waiters = [asyncio.ensure_future(event.wait()) for event in events]
    try:
        await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for waiter in waiters:
            waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)


@dataclass(slots=True)
class CommandContext:
    """Task-local state for one controller operation."""

    scheduler_token: object
    cancel_event: asyncio.Event
    admitted_stop_epoch: int
    intent_id: str
    kind: CommandKind
    group_id: str | None
    resources: frozenset[str]
    pulse_count: int | None = None
    pulse_delay_ms: int | None = None
    cancel_reason: CommandOutcome | None = None
    # Input timing belongs to the request, even when the writer is busy.
    admitted_monotonic: float = field(default_factory=lambda: time.monotonic(), init=False)
    # A protocol cleanup frame belongs to the operation that is leaving the
    # lane. The immediately admitted replacement can use this acknowledgement
    # to avoid sending a duplicate STOP after it acquires the lane.
    preempted_contexts: tuple[CommandContext, ...] = ()
    # An admitted hold owns release even if cancellation prevents its first write.
    hold_owns_release: bool = False
    cleanup_stop_sent: bool = False
    cleanup_stop_session: tuple[int, object] | None = None
    # The movement's own link was lost, and a new one it opened took its STOP.
    cleanup_stop_relinked: bool = False
    # A controller with per-motor releases may narrow the cleanup proof to
    # a resource on the original still-current connection.
    cleanup_covers_motor: Callable[[str], bool] | None = field(default=None, repr=False)
    # Snapshot the toggled action before preemption and any reconnect so the
    # incoming request can end that action without starting it again.
    active_action_key: str | None = None
    replaced_action_key: str | None = None
    # The session that started the hold must still own its release before reversal.
    hold_session_is_current: Callable[[], bool] | None = field(default=None, repr=False)
    hold_intent: bool = False
    on_hold_start: Callable[[], None] | None = field(default=None, repr=False)
    hold_lane_cancel: asyncio.Event | None = field(default=None, repr=False)
    hold_cleanup_error: Exception | None = field(default=None, repr=False)
    # A submitted movement can restrict an explicit STOP to its originating link.
    capture_original_stop: Callable[[], Callable[[], Awaitable[None]] | None] | None = field(
        default=None, repr=False
    )
    # A submitted linked frame can bind abort cleanup to its actual wire session.
    paired_abort_stop: CommandOperation | None = field(default=None, repr=False)
    # The admitted session covers preparation failures. Once the operation
    # starts, its actual session owns ordinary abort cleanup.
    paired_abort_at_commit: Callable[[], bool] | None = field(default=None, repr=False)
    paired_abort_at_start: Callable[[], bool] | None = field(default=None, repr=False)
    paired_frame: PairedFrameWriter | None = field(default=None, repr=False)
    finish_paired_frames: Callable[[], Coroutine[object, object, None]] | None = field(default=None, repr=False)
    active: bool = True
    defer_disconnect: bool = False
    lease: HoldLease | None = None
    hold_deadline: float | None = None
    """Event-loop time at which a held command's lease expires, if any."""
    hold_reserved_at: float | None = None
    """First press on the loop clock, before queueing, connection and renewals."""
    hold_preparation_started_at: float | None = None
    """When an opt-in hold started preparing its first link."""
    hold_connection_attempt_started: bool = False
    bounded_after_lease: bool = False
    """A controller-owned finite operation may outlast an ordinary hold lease."""
    # Wire admission can see a pending task cancellation before the scheduler
    # caller resumes and signals cancel_event.
    caller_is_cancelling: Callable[[], bool] | None = field(default=None, repr=False)
    cancel_generation: int = 0
    discard_queued_motion: bool = field(default=False, init=False)
    """Once preempted, already queued movement must never resume."""
    cancellation_started_at: float | None = field(default=None, init=False)
    """Monotonic time when the command first ended, before any in-flight I/O settled."""
    _cancel_changed: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    # Frames this operation handed to the bed, and frames a cancellation
    # stopped it from sending; together they say what reached the bed.
    frames_written: int = 0
    frames_skipped: int = 0
    # A write can reach GATT even if its await fails before counting delivery.
    frame_submitted: bool = False
    # No release or STOP has gone out since the operation's last own frame.
    awaits_release: bool = False
    # The first release that failed in an operation that ended cancelled.
    release_error: Exception | None = field(default=None, repr=False)
    # A STOP for this command's own motors ended it, so that one reports whether
    # the bed was told to stop. Another side's or motor's STOP does not.
    stop_reports_release: bool = False
    # Includes cleanup writes, even if cancellation interrupted the first command frame.
    write_count: int = 0

    @property
    def wrote(self) -> bool:
        """Any frame went out for this operation, its own or not."""
        return self.write_count > 0

    def raise_if_release_failed(self) -> None:
        """Report a failed release unless an admitted STOP owns its result."""
        if self.release_error is not None and not self.stop_reports_release:
            raise self.release_error

    def start_hold(self, action: str, session_is_current: Callable[[], bool]) -> None:
        """Bind a controller's hold and notify the lane that owns this command."""
        self.active_action_key = action
        self.hold_session_is_current = session_is_current
        if self.on_hold_start is not None:
            self.on_hold_start()

    def cleanup_stop_matches(self, generation: int, session: object | None) -> bool:
        """Check delivery and any session identity recorded by the writer."""
        recorded = self.cleanup_stop_session
        return self.cleanup_stop_sent and (
            recorded is None or (recorded[0] == generation and recorded[1] is session)
        )

    def request_cancel(self, outcome: CommandOutcome) -> None:
        """Distinguish repeated cancellations of this exact resource admission."""
        if self.cancellation_started_at is None:
            now = asyncio.get_running_loop().time()
            deadline = self.hold_deadline
            # A late expiry callback must not move the release deadline.
            self.cancellation_started_at = (
                min(now, deadline)
                if deadline is not None and not self.bounded_after_lease
                else now
            )
        self.cancel_generation += 1
        self.cancel_reason = outcome
        if outcome not in (
            CommandOutcome.RELEASED, CommandOutcome.EXPIRED, CommandOutcome.CALLER_CANCELLED,
        ):
            self.discard_queued_motion = True
        self.cancel_event.set()
        self._cancel_changed.set()
        self._cancel_changed = asyncio.Event()

    def invalidate_hold_preparation(self) -> None:
        """Retire this gesture if its initial transport attempt is lost."""
        if (
            self.active
            and self.hold_preparation_started_at is not None
            and self.cancel_reason in (None, CommandOutcome.RELEASED)
        ):
            self.request_cancel(CommandOutcome.DISCONNECTED)

    def cancel_event_after(self, generation: int) -> asyncio.Event:
        """Signal the next cancellation after an observed generation.

        A normal hold expiry leaves ``cancel_event`` set. Follow-up work can
        still stop immediately when a later STOP or replacement arrives.
        """
        if self.cancel_generation > generation:
            already_cancelled = asyncio.Event()
            already_cancelled.set()
            return already_cancelled
        return self._cancel_changed


CommandOperation = Callable[[CommandContext], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class CommandIntent:
    """A unit of requested bed behaviour."""

    operation: CommandOperation
    resources: frozenset[str] = ALL_COMMAND_RESOURCES
    kind: CommandKind = CommandKind.COMMAND
    replacement_key: str | None = None
    cancel_running: bool = True
    group_id: str | None = None
    pulse_count: int | None = None
    pulse_delay_ms: int | None = None
    lease: HoldLease | None = None
    admit_if: Callable[[], bool] | None = None
    intent_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if (self.lease is None) != (self.kind is not CommandKind.HOLD):
            raise ValueError("A HOLD intent carries a lease, and only a HOLD intent does")


@dataclass(frozen=True, slots=True)
class CommandRecord:
    """Immutable terminal snapshot of one admitted command."""

    intent_id: str
    kind: CommandKind
    group_id: str | None
    resources: tuple[str, ...]
    scheduler_strategy: str
    stop_epoch: int
    invalidated_stop_epoch: int | None
    admitted_at: datetime
    started_at: datetime | None
    finished_at: datetime
    outcome: CommandOutcome
    queue_wait_seconds: float
    active_duration_seconds: float | None

    def as_dict(self) -> dict[str, Any]:
        """Return the shared JSON shape used by diagnostics and support bundles."""
        return {
            "intent_id": self.intent_id,
            "kind": self.kind.value,
            "group_id": self.group_id,
            "resources": list(self.resources),
            "scheduler_strategy": self.scheduler_strategy,
            "stop_epoch": self.stop_epoch,
            "invalidated_stop_epoch": self.invalidated_stop_epoch,
            "admitted_at": self.admitted_at.isoformat(),
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat(),
            "outcome": self.outcome.value,
            "queue_wait_seconds": self.queue_wait_seconds,
            "active_duration_seconds": self.active_duration_seconds,
        }


@dataclass(slots=True)
class CommandHandle:
    """Observable state for one admitted intent."""

    intent: CommandIntent
    context: CommandContext
    future: asyncio.Future[None]
    prepared: bool
    state: CommandState = CommandState.QUEUED
    outcome: CommandOutcome | None = None
    admitted_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    started_monotonic: float | None = None
    finished_at: datetime | None = None
    finished_monotonic: float | None = None
    invalidated_stop_epoch: int | None = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    commit: asyncio.Event = field(default_factory=asyncio.Event)
    lease_record: _LeaseRecord | None = None
    stream: _MergedStream | None = None


@dataclass(slots=True, eq=False)
class PairedHoldAdmission:
    """An admitted pair side and its eventual physical hold."""

    handle: CommandHandle | None = None
    replaced: bool = False
    sequential_cycle: SequentialCycle | None = None


_CURRENT_COMMAND_CONTEXT: ContextVar[CommandContext | None] = ContextVar(
    "adjustable_bed_command_context", default=None
)
_HOLD_INTENT: ContextVar[Mapping[object, PairedHoldAdmission | None] | None] = ContextVar(
    "adjustable_bed_hold_intent", default=None
)
_HOLD_START: ContextVar[tuple[object, Callable[[], None], asyncio.Event] | None] = ContextVar(
    "adjustable_bed_hold_start", default=None
)
@contextlib.contextmanager
def held_movement_intent(schedulers: Collection[DeviceCommandScheduler]) -> Generator[None]:
    """Declare the physical schedulers that will admit a controller-owned hold."""
    token = _HOLD_INTENT.set(dict.fromkeys(scheduler.token for scheduler in schedulers))
    try:
        yield
    finally:
        _HOLD_INTENT.reset(token)


@contextlib.contextmanager
def track_paired_hold_admissions(
    admissions: Mapping[DeviceCommandScheduler, PairedHoldAdmission],
) -> Generator[None]:
    """Carry pair admission through the handoff to each physical scheduler."""
    intent = dict(_HOLD_INTENT.get() or {})
    intent.update((scheduler.token, admission) for scheduler, admission in admissions.items())
    token = _HOLD_INTENT.set(intent)
    try:
        yield
    finally:
        _HOLD_INTENT.reset(token)


@dataclass(frozen=True, slots=True)
class PairedCleanupStop:
    """A controller-owned release or a guard for ordinary STOP on its original link."""

    operation: Callable[[], Awaitable[None]] | None = None
    session_is_live: Callable[[], bool] | None = None


# None denotes an explicit STOP; an empty mapping denotes ordinary paired cleanup.
PAIRED_CLEANUP_STOP: ContextVar[Mapping[str, PairedCleanupStop] | None] = ContextVar(
    "paired_cleanup_stop", default=None
)
# These receivers may only send an abort release registered by the operation.
PAIRED_SESSION_BOUND_ABORTS: ContextVar[frozenset[str]] = ContextVar(
    "paired_session_bound_aborts", default=frozenset()
)
# STOP callbacks captured before a paired command, valid only on its checked links.
PAIRED_CHECKED_LINK_STOPS: ContextVar[Mapping[str, Callable[[], Awaitable[None]]] | None] = ContextVar(
    "paired_checked_link_stops", default=None,
)


def capture_caller_cancellation() -> Callable[[], bool]:
    """Observe new cancel requests before the caller can propagate cancellation."""
    task = asyncio.current_task()
    initial_requests = task.cancelling() if task is not None else 0

    def cancelling() -> bool:
        return task is not None and task.cancelling() > initial_requests

    return cancelling


def current_command_context() -> CommandContext | None:
    """Return the command context bound to the current task, if any."""
    context = _CURRENT_COMMAND_CONTEXT.get()
    return context if context is None or context.active else None


_MORE_COMMANDS_FOLLOW: ContextVar[bool] = ContextVar(
    "adjustable_bed_more_commands_follow", default=False
)


@contextlib.contextmanager
def more_commands_follow(more: bool = True) -> Generator[None]:
    """Mark that a sequence still has frames to send after the commands in this block.

    A controller must then not wait on the bed after its own frames, or the
    rest of the sequence starts late.
    """
    token = _MORE_COMMANDS_FOLLOW.set(more)
    try:
        yield
    finally:
        _MORE_COMMANDS_FOLLOW.reset(token)


def sequence_continues() -> bool:
    """Return whether more commands of the same sequence follow the current one."""
    context = current_command_context()
    return _MORE_COMMANDS_FOLLOW.get() or (context is not None and context.defer_disconnect)


class Delivery(StrEnum):
    """What of a command reached the bed."""

    SENT = "sent"
    """Nothing was held back: it ran uncancelled, or was cancelled after its last frame."""
    PARTIAL = "partial"
    """Some frames went out and a later one was held back (or it failed after one)."""
    NONE = "none"
    """No frame went out, and it was cancelled, failed, or held its frame back."""


# The command whose link this task is preparing (connect, startup,
# authentication): its writes here are not that command's frames.
_PREPARING_LINK: ContextVar[CommandContext | None] = ContextVar(
    "adjustable_bed_preparing_link", default=None
)


@contextlib.contextmanager
def command_frames_not_counted() -> Generator[None]:
    """Send link preparation (connect, startup, session join, PIN) uncounted.

    Names the running command in this task's context, so only its preparation
    is uncounted: a task started meanwhile that runs another command (a
    scheduler worker) counts normally, and so do the command's own frames sent
    from a task started outside the preparation. A task the preparation starts
    (a shielded startup write) inherits the mark: its writes are preparation too.
    """
    token = _PREPARING_LINK.set(current_command_context())
    try:
        yield
    finally:
        _PREPARING_LINK.reset(token)


def _preparing_link(context: CommandContext) -> bool:
    return _PREPARING_LINK.get() is context


_FRAMES_COUNTED: ContextVar[bool] = ContextVar("adjustable_bed_frames_counted", default=False)


@contextlib.contextmanager
def command_frames_counted() -> Generator[None]:
    """Count frames the command sends with an event of their own (STOP cannot stop them)."""
    token = _FRAMES_COUNTED.set(True)
    try:
        yield
    finally:
        _FRAMES_COUNTED.reset(token)


def note_frame_submitted(cancel_event: asyncio.Event) -> None:
    """Record a command frame before awaiting its GATT write."""
    if (context := _frame_owner(cancel_event)) is not None:
        context.frame_submitted = True


def note_frame_written(cancel_event: asyncio.Event | None) -> None:
    """Record that a frame of the running command was handed to the bed.

    ``cancel_event`` is the event the write was gated on. Only the command's
    own event counts: a STOP or release frame sent with a fresh event during
    cleanup is not the command's frame, and neither is link preparation.
    """
    context = current_command_context()
    if context is None or _preparing_link(context):
        return
    context.write_count += 1
    context.awaits_release = _frame_owner(cancel_event) is not None
    if context.awaits_release:
        context.frames_written += 1


def _frame_owner(cancel_event: asyncio.Event | None) -> CommandContext | None:
    """Return the running command when a write gated on ``cancel_event`` is its own frame."""
    context = current_command_context()
    if (
        context is not None
        and (cancel_event is context.cancel_event or _FRAMES_COUNTED.get())
        and not _preparing_link(context)
    ):
        return context
    return None


@dataclass(slots=True)
class _FirstFrameCheck:
    check: Callable[[], object]
    # The command this check is for. A STOP started from its task is another one.
    command: CommandContext | None
    on_submission: Callable[[bool], None] | None
    pending: bool = True

    def __call__(self) -> None:
        try:
            self.check()
        except BaseException:
            note_frame_skipped()
            raise

    def admit(self) -> None:
        self()
        self.pending = False

    def reject(self) -> None:
        self.pending = True
        self.note_submission(False)

    def note_submission(self, submitted: bool) -> None:
        if self.on_submission is not None:
            self.on_submission(submitted)


# One object per block, so every task the command starts sees when it is spent.
_FIRST_FRAME_CHECK: ContextVar[_FirstFrameCheck | None] = ContextVar(
    "adjustable_bed_first_frame_check", default=None
)
_GATT_FIRST_FRAME: ContextVar[_FirstFrameCheck | None] = ContextVar(
    "adjustable_bed_gatt_first_frame", default=None
)


@contextlib.contextmanager
def check_first_frame(
    check: Callable[[], object], *, on_submission: Callable[[bool], None] | None = None
) -> Generator[Callable[[], None]]:
    """Run ``check`` right before the first of the command's own frames sent in this block.

    ``check`` raises to hold the frame back. Once a frame has passed, the ones
    after it always go out, so a setting is never left half written. Writes
    that are not the command's frames (a STOP, a release, a keep-alive, a
    query) are never checked: see ``note_frame_written``. Yields the same check
    for a controller to run itself before one of those.
    ``on_submission`` observes submission and a definitive transport rejection.
    """
    first = _FirstFrameCheck(check, current_command_context(), on_submission)
    token = _FIRST_FRAME_CHECK.set(first)
    try:
        yield first
    finally:
        # A task that outlives the block keeps this object in its context.
        first.check = lambda: None
        first.on_submission = None
        _FIRST_FRAME_CHECK.reset(token)


def admit_frame(cancel_event: asyncio.Event | None) -> None:
    """Hold back a frame that ``check_first_frame`` refuses.

    Controllers that write directly call this under their write lock, right
    before ``write_gatt_char``, with the event they give ``note_frame_written``.
    """
    if (first := _claim_first_frame(cancel_event)) is not None:
        first.note_submission(True)


def _claim_first_frame(cancel_event: asyncio.Event | None) -> _FirstFrameCheck | None:
    first = _FIRST_FRAME_CHECK.get()
    if first is None or not first.pending:
        return None
    command = _frame_owner(cancel_event)
    if command is not None and command is first.command:
        first.admit()
        return first
    return None


@contextlib.contextmanager
def gatt_frame_admission(
    cancel_event: asyncio.Event | None, *, counted: bool
) -> Generator[None]:
    """Bind the consumed admission to this GATT operation, including its native retries."""
    first = _claim_first_frame(cancel_event) if counted else None
    token = _GATT_FIRST_FRAME.set(first)
    try:
        yield
    finally:
        _GATT_FIRST_FRAME.reset(token)


def submit_gatt_first_frame() -> None:
    """Record the first frame at the GATT dispatch boundary."""
    if (first := _GATT_FIRST_FRAME.get()) is not None:
        first.note_submission(True)


def reject_gatt_first_frame() -> None:
    """Restore admission when the transport definitively rejected this attempt."""
    if (first := _GATT_FIRST_FRAME.get()) is not None:
        first.reject()


def readmit_gatt_first_frame() -> None:
    """Check a rejected first frame again before submitting its retry."""
    if (first := _GATT_FIRST_FRAME.get()) is not None and first.pending:
        first.admit()
        first.note_submission(True)


def recheck_next_frame() -> None:
    """Check the next frame too: the ones sent so far only prepared for it.

    For a command that sends a clock or a wake frame, and then its setting.
    """
    if (first := _FIRST_FRAME_CHECK.get()) is not None:
        first.pending = True


def recheck_rejected_first_frame(cancel_event: asyncio.Event) -> None:
    """Restore admission for a controller that retries its first GATT write."""
    first = _FIRST_FRAME_CHECK.get()
    command = _frame_owner(cancel_event)
    if first is not None and not first.pending and command is not None and first.command is command:
        first.reject()


def note_write_not_counted() -> None:
    """Declare a write that is not the running command's frame.

    For writes that only prepare the link (wake, handshake, subscription),
    cleanup frames, and writers whose caller counts the frame. Every write must
    say which it is (tests/test_frame_delivery_guard.py).
    """
    if (context := current_command_context()) is not None and not _preparing_link(context):
        context.write_count += 1
        context.awaits_release = False


def note_frame_skipped() -> None:
    """Record, inside a command, that a frame of it was held back.

    Whatever held it back: STOP, a replacing command, or the controller ending
    the operation itself (a deadline, a reply). Never for a frame the command
    did not need to send.
    """
    context = current_command_context()
    if context is not None and not _preparing_link(context):
        context.frames_skipped += 1


def note_release_failed(error: Exception) -> None:
    """Record a release that failed while its movement was already ending.

    A cancelled movement stays cancelled, so the coordinator reports this error
    in its place, unless a STOP was admitted: that one sends its own frames and
    reports them. Releasing a hold sends no other STOP, so nobody else would
    know. A movement that failed by itself reports its own error instead.
    """
    if (context := current_command_context()) is not None:
        context.release_error = context.release_error or error


def _delivery_since(
    context: CommandContext | None,
    written: int,
    skipped: int,
    ending: Literal["returned", "cancelled", "failed"],
) -> Delivery:
    """What a step that started at ``written``/``skipped`` delivered.

    ``ending`` is how the step ended: ``returned``, ``cancelled`` (it raised
    ``CancelledError``) or ``failed`` (any other error).
    """
    if context is None:
        return Delivery.SENT if ending == "returned" else Delivery.NONE
    sent = context.frames_written > written
    if ending == "failed":
        # A failed step reached the bed at most in part, STOP or not.
        return Delivery.PARTIAL if sent else Delivery.NONE
    if context.frames_skipped > skipped:
        # A frame was held back: by STOP, a replacing command, or the
        # controller itself (a deadline, a reply that ended the operation).
        return Delivery.PARTIAL if sent else Delivery.NONE
    if ending == "returned" and not context.cancel_event.is_set():
        # Uncancelled and nothing held back, also when it chose to send nothing.
        return Delivery.SENT
    # Cancelled, by STOP or a replacing command, with nothing held back.
    return Delivery.SENT if sent else Delivery.NONE


@contextlib.contextmanager
def delivered(show: Callable[[Delivery], None]) -> Generator[None]:
    """Run one step of a command, then ``show`` what of it reached the bed.

    The only way to read delivery (tests/test_frame_delivery_guard.py), so it is
    always settled, also when the step raises: a step cancelled after its frame
    went out was still sent, one that failed with any other error after a frame
    was sent in part.
    The exception still propagates.
    """
    context = current_command_context()
    written = context.frames_written if context is not None else 0
    skipped = context.frames_skipped if context is not None else 0
    try:
        yield
    except asyncio.CancelledError:
        # Cancellation ends the step; what it sent before that still counts.
        show(_delivery_since(context, written, skipped, "cancelled"))
        raise
    except BaseException:
        show(_delivery_since(context, written, skipped, "failed"))
        raise
    show(_delivery_since(context, written, skipped, "returned"))


def _link_gone(controller: BedController) -> bool:
    return not controller.requires_disconnected_transport and (
        (client := controller.client) is None or not client.is_connected
    )


def _lost_movement(
    controller: BedController, context: CommandContext
) -> BedNotConnectedError | None:
    """The error of a movement whose link went before it began, or before its release."""
    if not _link_gone(controller):
        return None
    if context.awaits_release:
        return BedNotConnectedError("bed_lost_during_movement")
    # The bed got at most a frame that prepares it, such as a mode key.
    return None if context.frames_written else BedNotConnectedError()


def fail_on_lost_release(
    movement: Callable[[BedController], Coroutine[Any, Any, None]],
) -> Callable[[BedController], Coroutine[Any, Any, None]]:
    """Fail a movement whose link dropped before it began or before its release went out.

    Many controllers skip the release once the link it belongs to is gone, so
    the movement would otherwise look finished, or stopped.
    """

    async def checked(controller: BedController) -> None:
        context = current_command_context()
        if context is None or _link_gone(controller):
            await movement(controller)  # Nothing to lose; it finds that out itself.
            return
        try:
            await movement(controller)
            if (lost := _lost_movement(controller, context)) is not None:
                raise lost
        except asyncio.CancelledError:
            if (lost := _lost_movement(controller, context)) is not None:
                context.release_error = lost
            raise
        except Exception as error:
            if context.cancel_event.is_set() and not context.cleanup_stop_sent:
                # It had already been told to end, so its release is what failed.
                context.release_error = context.release_error or error
            raise

    return checked


def copy_context_without_command() -> Context:
    """Keep tracing and HA context, without a parent's command reservation."""
    context = copy_context()
    context.run(_CURRENT_COMMAND_CONTEXT.set, None)
    return context


def command_resources(*resources: str) -> frozenset[str]:
    """Normalize a resource declaration, defaulting to the whole command link."""
    normalized = frozenset(resource for resource in resources if resource)
    return normalized or ALL_COMMAND_RESOURCES


def _consume_failure(future: asyncio.Future[None]) -> None:
    if not future.cancelled():
        future.exception()


async def _await_command_completion(future: asyncio.Future[None]) -> None:
    # A cancelled waiter must leave the command running without an abandoned
    # shield that can report a later cleanup error (CPython #156321).
    if not future.done():
        await asyncio.wait((future,))
    future.result()


def _clamp(deadline: float, ceiling: float | None) -> float:
    return deadline if ceiling is None else min(deadline, ceiling)


def _strategy(handle: CommandHandle) -> str:
    return "merged_stream" if handle.stream is not None else "serial_opaque"


def _motion_scope(resources: Collection[str]) -> frozenset[str]:
    """Every motor of each motor resource's bed or side: ``motor:back`` is ``motor:*``.

    A motor-scoped STOP pre-empts motion on any motor in this scope, since one
    writer serves them all. ``side:left:motor:back`` stays on its side.
    """
    scope = set()
    for resource in resources:
        prefix, marker, motor = resource.rpartition("motor:")
        if marker and motor and (not prefix or prefix.endswith(":")):
            scope.add(f"{prefix}motor:*")
    return frozenset(scope)


def _holds_motion_within(active: Collection[str], stop: Collection[str]) -> bool:
    """Whether ``active`` drives motion in the STOP's bed or side.

    Work confined to the other side of a one-address pair is never pre-empted.
    A native Both move also drives this side in the same frame, so it is, and
    ends on both sides, as overlapping replacement and a side STOP end it.
    """
    return _resources_overlap(active, _motion_scope(stop))


def resources_overlap(left: Collection[str], right: Collection[str]) -> bool:
    """Return whether two resource scopes overlap."""
    if "*" in left or "*" in right:
        return True

    def matches(pattern: str, resource: str) -> bool:
        return pattern.endswith(":*") and resource.startswith(pattern[:-1])

    return any(
        left_resource == right_resource
        or matches(left_resource, right_resource)
        or matches(right_resource, left_resource)
        for left_resource in left
        for right_resource in right
    )


_resources_overlap = resources_overlap


class DeviceCommandScheduler:
    """Serialize opaque operations for one physical command channel."""

    strategy_name: Final = "serial_opaque"

    def __init__(self, name: str, *, preserve_unrelated_on_stop: bool = False) -> None:
        self._name = name
        self._preserve_unrelated_on_stop = preserve_unrelated_on_stop
        self._token = object()
        self._lock = asyncio.Lock()
        self._queue: deque[CommandHandle] = deque()
        self._active: CommandHandle | None = None
        self._operation_generation = 0
        self._replacement_counts: dict[str, int] = {}
        self._active_stops: dict[str, tuple[CommandHandle, asyncio.Task[None]]] = {}
        self._recent_records: deque[CommandRecord] = deque(maxlen=MAX_RECENT_COMMAND_RECORDS)
        self._worker: asyncio.Task[None] | None = None
        self._stop_epoch = 0
        self._stop_barrier = asyncio.Event()
        self._stop_barrier.set()
        self._closed = False
        self._stop_admission_suspended = False
        self._leases: OrderedDict[tuple[str, frozenset[str]], _LeaseRecord] = OrderedDict()
        self._superseded_leases: dict[tuple[str, int, frozenset[str]], _LeaseRecord] = {}
        self._streams: dict[frozenset[str], _MergedStream] = {}

    @property
    def token(self) -> object:
        """Identity used to recognize safe scheduler re-entry."""
        return self._token

    @property
    def has_pending(self) -> bool:
        """Return whether another command is queued behind the active one."""
        return bool(self._queue)

    @property
    def stop_epoch(self) -> int:
        return self._stop_epoch

    @property
    def has_pending_stop(self) -> bool:
        """Return whether the newest admitted STOP still owns its barrier."""
        return not self._stop_barrier.is_set()

    @property
    def has_admitted_stops(self) -> bool:
        """Return whether any admitted STOP still owns its operation."""
        return bool(self._active_stops)

    @contextlib.contextmanager
    def suspend_stop_admission(self) -> Generator[None]:
        """Prevent a new STOP from taking ownership during physical disconnect."""
        self._stop_admission_suspended = True
        try:
            yield
        finally:
            self._stop_admission_suspended = False

    @property
    def recent_records(self) -> tuple[CommandRecord, ...]:
        """Return the bounded immutable terminal history."""
        return tuple(self._recent_records)

    @property
    def active(self) -> CommandHandle | None:
        """Return the command currently running, if any."""
        return self._active

    @property
    def hold_requested(self) -> bool:
        """Return whether the caller intends to admit a hold on this scheduler."""
        intent = _HOLD_INTENT.get()
        return intent is not None and self._token in intent

    @property
    def paired_hold_admission(self) -> PairedHoldAdmission | None:
        intent = _HOLD_INTENT.get()
        return intent.get(self._token) if intent is not None else None

    def held_commands(self) -> tuple[CommandHandle, ...]:
        """Snapshot admitted holds, including those queued or preparing a link."""
        return tuple(
            handle
            for handle in (self._active, *self._queue)
            if handle is not None and not handle.future.done()
            and (handle.context.hold_intent or handle.context.hold_session_is_current is not None)
        )

    @property
    def operation_generation(self) -> int:
        """Identify the latest operation committed or started without preparation."""
        return self._operation_generation

    def replacement_generation(self, resources: Collection[str]) -> int:
        """Snapshot replacing admissions that overlap these resources."""
        return sum(
            count for resource, count in self._replacement_counts.items()
            if _resources_overlap((resource,), resources)
        )

    def _note_replacement(self, resources: Collection[str]) -> None:
        for resource in resources:
            self._replacement_counts[resource] = self._replacement_counts.get(resource, 0) + 1

    @property
    def diagnostics(self) -> dict[str, object]:
        """Return a bounded snapshot suitable for integration diagnostics."""
        active_handles = [handle for handle, _task in self._active_stops.values()]
        if self._active is not None:
            active_handles.append(self._active)
        active = active_handles[0] if active_handles else None
        return {
            "strategy": self.strategy_name,
            "stop_epoch": self._stop_epoch,
            "queue_depth": len(self._queue),
            "active_intent_id": active.intent.intent_id if active else None,
            "active_kind": active.intent.kind.value if active else None,
            "active_group_id": active.intent.group_id if active else None,
            "active_resources": sorted(active.intent.resources) if active else [],
            "active_state": active.state if active else None,
            "active_age_seconds": (
                round(time.monotonic() - active.started_monotonic, 3)
                if active is not None and active.started_monotonic is not None
                else None
            ),
            "active_intents": [self._active_diagnostics(handle) for handle in active_handles],
            "recent_records": [record.as_dict() for record in self._recent_records],
        }

    def _active_diagnostics(self, handle: CommandHandle) -> dict[str, object]:
        now = time.monotonic()
        return {
            "intent_id": handle.intent.intent_id,
            "kind": handle.intent.kind.value,
            "group_id": handle.intent.group_id,
            "resources": sorted(handle.intent.resources),
            "scheduler_strategy": _strategy(handle),
            "stop_epoch": handle.context.admitted_stop_epoch,
            "state": handle.state.value,
            "admitted_at": handle.admitted_at.isoformat(),
            "started_at": (
                handle.started_at.isoformat() if handle.started_at is not None else None
            ),
            "queue_wait_seconds": round(
                (handle.started_monotonic or now) - handle.context.admitted_monotonic, 3
            ),
            "active_duration_seconds": (
                round(now - handle.started_monotonic, 3)
                if handle.started_monotonic is not None
                else None
            ),
            "hold_generation": (
                handle.context.lease.generation if handle.context.lease is not None else None
            ),
            "hold_remaining_seconds": (
                round(handle.context.hold_deadline - asyncio.get_running_loop().time(), 3)
                if handle.context.hold_deadline is not None
                else None
            ),
        }

    async def execute(
        self, intent: CommandIntent, *, expected_stop_epoch: int | None = None
    ) -> None:
        """Admit an ordinary intent and wait for its terminal result.

        A HOLD intent whose lease renews the live hold returns at once: the
        live hold keeps running with the new deadline.
        """
        handle = await self.enqueue(intent, expected_stop_epoch=expected_stop_epoch)
        if handle.intent is not intent:
            return
        try:
            await _await_command_completion(handle.future)
        except asyncio.CancelledError:
            await self.cancel(handle, CommandOutcome.CALLER_CANCELLED)
            raise

    async def enqueue(
        self,
        intent: CommandIntent,
        *,
        prepared: bool = False,
        expected_stop_epoch: int | None = None,
    ) -> CommandHandle:
        """Admit an intent and return its handle without waiting for execution.

        A HOLD intent that renews a live hold of its generation returns that
        live handle instead; one naming an ended generation raises
        ``StaleHoldLease``.
        """
        if intent.lease is not None and prepared:
            raise ValueError("A held command cannot join a prepared group")
        handle = self._new_handle(
            intent,
            prepared=prepared,
            admitted_stop_epoch=expected_stop_epoch,
        )
        paired_hold = (
            self.paired_hold_admission
            if handle.context.hold_intent and intent.kind is not CommandKind.INSPECTION
            and (prepared or handle.context.hold_lane_cancel is not None)
            else None
        )

        async with self._lock:
            if self._closed:
                raise BedNotConnectedError
            if expected_stop_epoch is not None and expected_stop_epoch != self._stop_epoch:
                self._finish_locked(
                    handle,
                    CommandOutcome.STOPPED,
                    invalidated_stop_epoch=self._stop_epoch,
                )
                return handle
            if (
                paired_hold is not None and paired_hold.replaced
                or handle.context.hold_lane_cancel is not None and handle.context.hold_lane_cancel.is_set()
            ):
                self._finish_locked(handle, CommandOutcome.REPLACED)
                return handle
            if intent.admit_if is not None and not intent.admit_if():
                self._finish_locked(handle, CommandOutcome.REPLACED)
                return handle
            if intent.lease is not None:
                live = self._bind_lease_locked(handle, intent.lease)
                if live is not None:
                    return live
                if handle.future.done():
                    return handle
            self._admit_locked(handle)
            if paired_hold is not None:
                paired_hold.handle = handle
        return handle

    def _admit_locked(self, handle: CommandHandle) -> None:
        replaces_active = False
        if handle.intent.cancel_running:
            if handle.intent.kind not in (CommandKind.STOP, CommandKind.STREAM):
                self._note_replacement(handle.intent.resources)
            active = self._active
            if active is not None and self._handles_conflict(active, handle):
                handle.context.preempted_contexts = (active.context,)
                if not active.context.cancel_event.is_set():
                    handle.context.replaced_action_key = active.context.active_action_key
            replaces_active = self._replace_conflicts_locked(handle)
        active = self._active
        if (
            handle.intent.kind is CommandKind.STOP
            and not replaces_active
            and active is not None
            and not active.future.done()
            and _holds_motion_within(active.intent.resources, handle.intent.resources)
        ):
            # A queued STOP never waits behind another motor's motion on its
            # bed or side either (#516): that command's cleanup, then this.
            handle.context.preempted_contexts = (active.context,)
            active.context.request_cancel(CommandOutcome.STOPPED)
            replaces_active = True
        # A replacement for the operation currently owning the link must be
        # next after that operation's cleanup. Otherwise an older,
        # unrelated prepared group can sit in front of a motor STOP/reverse
        # and prevent the replacement from ever reaching the active motor.
        if replaces_active:
            self._queue.appendleft(handle)
        else:
            self._queue.append(handle)
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(
                self._run(), name=f"adjustable_bed_commands_{self._name}"
            )

    # ---------------------------------------------------------- merged stream
    async def execute_stream_member(
        self,
        member: StreamMember,
        resources: Collection[str],
        runner: StreamRunner,
        *,
        expected_stop_epoch: int | None = None,
    ) -> CommandOutcome | None:
        """Join ``member`` to the live stream over ``resources``, or start one.

        ``resources`` are the controller's concurrent motors. A member on a
        motor that already streams replaces it. Returns the member's outcome,
        or None when a lease renewed the live member instead; raises the
        member's cleanup failure.
        """
        stream_resources = command_resources(*resources)
        if member.resource not in stream_resources:
            raise ValueError(f"{member.resource} is not a concurrent resource")
        async with self._lock:
            if self._closed:
                raise BedNotConnectedError
            if expected_stop_epoch is not None and expected_stop_epoch != self._stop_epoch:
                return CommandOutcome.STOPPED
            if member.lease is not None:
                bound = self._bind_member_lease(member)
                if bound == "renewed":
                    return None
                if bound == "expired":
                    return CommandOutcome.EXPIRED
            self._note_replacement((member.resource,))
            stream = self._streams.get(stream_resources)
            if stream is None or not stream.accepting:
                stream = _MergedStream(self, stream_resources)
                self._streams[stream_resources] = stream

                async def operation(context: CommandContext) -> None:
                    await stream.run(context, runner)

                handle = self._new_handle(
                    CommandIntent(operation, resources=stream_resources, kind=CommandKind.STREAM),
                    prepared=False,
                )
                handle.stream = stream
                # The stream outlives its first caller. A cancelled caller only
                # retires its own member, below.
                handle.context.caller_is_cancelling = None
                stream.handle = handle
                # Members carry the failure; nobody awaits the streamer itself.
                handle.future.add_done_callback(_consume_failure)
                stream.join(member)
                self._admit_locked(handle)
            else:
                stream.join(member)
        try:
            await member.done.wait()
        except asyncio.CancelledError:
            stream.retire(member, CommandOutcome.CALLER_CANCELLED)
            raise
        if member.error is not None:
            raise member.error
        return member.outcome

    def _bind_member_lease(self, member: StreamMember) -> str:
        """Bind a member to its lease: "bound", "renewed" (a live hold) or "expired"."""
        assert member.lease is not None
        key = (member.lease.owner, frozenset({member.resource}))
        record = self._leases.get(key)
        claim = self._classify_lease(record, member.lease)
        if claim is HoldClaim.STALE:
            raise StaleHoldLease(
                f"Hold generation {member.lease.generation} of {member.lease.owner!r} has ended"
            )
        if (
            claim is HoldClaim.RENEW
            and record is not None
            and (record.member is not None or record.handle is not None)
        ):
            self._set_lease_deadline(record, member.lease)
            return "renewed"
        if record is None or claim is HoldClaim.START:
            record = self._new_lease_record(key, member.lease)
        if record.timer is not None:
            # The streamer enforces member deadlines itself.
            record.timer.cancel()
            record.timer = None
        if record.deadline <= asyncio.get_running_loop().time():
            # Reserved, then waited out its lease before admission.
            self._end_lease(record)
            return "expired"
        record.member = member
        member.deadline = _clamp(record.deadline, member.ceiling)
        return "bound"

    def _end_member_lease(self, member: StreamMember) -> None:
        if member.lease is None:
            return
        record = self._leases.get((member.lease.owner, frozenset({member.resource})))
        if record is not None and record.member is member:
            self._end_lease(record)

    def _forget_stream(self, stream: _MergedStream) -> None:
        if self._streams.get(stream.resources) is stream:
            del self._streams[stream.resources]

    def stream_owns(self, resources: Collection[str]) -> bool:
        """Return whether an accepting stream owns any of ``resources``.

        True even when that motor's member already ended, so a repeated motor
        STOP stays member-scoped instead of replacing the whole stream.
        """
        return any(
            stream.accepting and _resources_overlap(stream.resources, resources)
            for stream in self._streams.values()
        )

    def _stop_stream_members(self, resources: Collection[str], stop_epoch: int) -> None:
        """End only the members a motor-scoped STOP names.

        A stream still queued keeps its other members: it is re-admitted at
        this STOP's epoch, or finished without writing once it has none left.
        """
        for stream in tuple(self._streams.values()):
            for member in tuple(stream.members.values()):
                if _resources_overlap((member.resource,), resources):
                    stream.retire(member, CommandOutcome.STOPPED)
            handle = stream.handle
            if handle is None or handle.started_at is not None or handle.future.done():
                continue
            # Nothing reached the wire yet, so there is nothing to clean up.
            while stream.ending:
                stream.ending.popleft().settle()
            if stream.members:
                handle.context.admitted_stop_epoch = stop_epoch
            elif handle in self._queue:
                self._queue.remove(handle)
                self._finish_locked(
                    handle, CommandOutcome.STOPPED, invalidated_stop_epoch=stop_epoch
                )

    def admit_stop(
        self,
        operation: CommandOperation,
        resources: Collection[str] = ALL_COMMAND_RESOURCES,
        *,
        group_id: str | None = None,
    ) -> asyncio.Task[None]:
        """Invalidate matching work and synchronously start a safety STOP.

        The STOP needs the one writer at once, so it also pre-empts motion on
        any other motor of its bed or side (#516): the in-flight write and that
        command's own cleanup finish, then the STOP's frames go out, ahead of
        anything queued. A merged stream that owns a stopped motor keeps the
        writer and ends only that member.
        """
        if self._closed or self._stop_admission_suspended:
            raise BedNotConnectedError
        normalized_resources = command_resources(*resources)
        active = self._active
        overlaps = active is not None and _resources_overlap(
            active.intent.resources, normalized_resources
        )
        holds_motion = (
            active is not None
            and not overlaps
            and _holds_motion_within(active.intent.resources, normalized_resources)
        )
        preempted_contexts = (
            (active.context,) if active is not None and (overlaps or holds_motion) else ()
        )
        if active is not None and overlaps:
            active.context.stop_reports_release = True
        stop_epoch = self.request_stop(normalized_resources)
        if active is not None and holds_motion and not active.future.done():
            active.context.request_cancel(CommandOutcome.STOPPED)
            active.invalidated_stop_epoch = stop_epoch
        return self._start_admitted_stop(
            operation, normalized_resources, stop_epoch=stop_epoch,
            group_id=group_id, preempted_contexts=preempted_contexts,
        )

    def admit_stop_cleanup(
        self, operation: CommandOperation, resources: Collection[str] = ALL_COMMAND_RESOURCES,
    ) -> asyncio.Task[None]:
        """Track release of a cancelled command whose caller still owns the lane."""
        if self._closed:
            raise BedNotConnectedError
        return self._start_admitted_stop(operation, command_resources(*resources))

    def _start_admitted_stop(
        self, operation: CommandOperation, resources: frozenset[str], *,
        stop_epoch: int | None = None, group_id: str | None = None,
        preempted_contexts: tuple[CommandContext, ...] = (),
    ) -> asyncio.Task[None]:
        handle = self._new_handle(
            CommandIntent(
                operation,
                resources=resources,
                kind=CommandKind.STOP,
                cancel_running=False,
                group_id=group_id,
            ),
            prepared=False,
            admitted_stop_epoch=stop_epoch,
        )
        handle.context.preempted_contexts = preempted_contexts
        task = asyncio.create_task(
            self._execute_admitted_stop(handle, stop_epoch),
            name=f"adjustable_bed_stop_{self._name}",
            eager_start=False,
        )
        self._active_stops[handle.intent.intent_id] = (handle, task)
        return task

    async def _execute_admitted_stop(self, handle: CommandHandle, stop_epoch: int | None) -> None:
        """Execute a synchronously admitted STOP outside the ordinary queue."""
        self._mark_started(handle)
        token: Token[CommandContext | None] = _CURRENT_COMMAND_CONTEXT.set(handle.context)
        try:
            await handle.intent.operation(handle.context)
            if not handle.context.wrote:
                # The movement's own release was all there was to tell the bed.
                for owner in handle.context.preempted_contexts:
                    if owner.stop_reports_release and owner.release_error is not None:
                        raise owner.release_error
        except asyncio.CancelledError:
            outcome = CommandOutcome.SHUTDOWN if self._closed else CommandOutcome.CALLER_CANCELLED
            self._finish(handle, outcome)
            raise
        except TimeoutError as err:
            self._finish(handle, CommandOutcome.TIMEOUT, error=err)
            handle.future.exception()
            raise
        except Exception as err:
            self._finish(handle, CommandOutcome.FAILED, error=err)
            handle.future.exception()
            raise
        else:
            self._finish(handle, CommandOutcome.COMPLETED)
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
            self._active_stops.pop(handle.intent.intent_id, None)
            if stop_epoch is not None:
                self.finish_stop(stop_epoch)

    @contextlib.contextmanager
    def track_hold_start(
        self, callback: Callable[[], None], lane_cancel: asyncio.Event,
    ) -> Generator[None]:
        """Track holds admitted on this scheduler from the current lane."""
        token = _HOLD_START.set((self._token, callback, lane_cancel))
        try:
            yield
        finally:
            _HOLD_START.reset(token)

    def _new_handle(
        self,
        intent: CommandIntent,
        *,
        prepared: bool,
        admitted_stop_epoch: int | None = None,
    ) -> CommandHandle:
        loop = asyncio.get_running_loop()
        hold_start = _HOLD_START.get()
        if hold_start is not None and hold_start[0] is not self._token:
            hold_start = None
        context = CommandContext(
            scheduler_token=self._token,
            cancel_event=asyncio.Event(),
            admitted_stop_epoch=(
                self._stop_epoch if admitted_stop_epoch is None else admitted_stop_epoch
            ),
            intent_id=intent.intent_id,
            kind=intent.kind,
            group_id=intent.group_id,
            resources=intent.resources,
            pulse_count=intent.pulse_count,
            pulse_delay_ms=intent.pulse_delay_ms,
            lease=intent.lease,
            hold_intent=self.hold_requested,
            on_hold_start=hold_start[1] if hold_start is not None else None,
            hold_lane_cancel=hold_start[2] if hold_start is not None else None,
        )
        handle = CommandHandle(
            intent=intent,
            context=context,
            future=loop.create_future(),
            prepared=prepared,
        )
        if not prepared:
            context.caller_is_cancelling = capture_caller_cancellation()
            handle.commit.set()
        return handle

    async def wait_ready(self, handle: CommandHandle) -> None:
        """Wait until a prepared command owns the head of its device queue."""
        try:
            await asyncio.shield(handle.ready.wait())
        except asyncio.CancelledError:
            await self.cancel(handle, CommandOutcome.CALLER_CANCELLED)
            raise
        if handle.state is not CommandState.PREPARED:
            raise PreparedCommandInvalidated(
                f"Prepared command {handle.intent.intent_id} was {handle.outcome}"
            )

    def commit(self, handle: CommandHandle) -> None:
        """Release a prepared command from READY into execution."""
        if handle.state is CommandState.PREPARED and not handle.commit.is_set():
            # The group owner commits its reservations. The enqueue tasks may
            # already have finished by the time the group can send a frame.
            handle.context.caller_is_cancelling = capture_caller_cancellation()
            self._operation_generation += 1
            handle.commit.set()

    async def wait_prepared_result(self, handle: CommandHandle) -> None:
        """Wait for a linked member and reject non-success terminal outcomes."""
        try:
            await _await_command_completion(handle.future)
        except asyncio.CancelledError:
            await self.cancel(handle, CommandOutcome.CALLER_CANCELLED)
            raise
        # A lease running out is how a held member normally ends.
        if handle.outcome not in (CommandOutcome.COMPLETED, CommandOutcome.EXPIRED):
            raise PreparedCommandInvalidated(
                f"Prepared command {handle.intent.intent_id} was {handle.outcome}"
            )

    async def cancel(
        self, handle: CommandHandle, outcome: CommandOutcome = CommandOutcome.GROUP_ABORTED
    ) -> None:
        """Invalidate one handle and wait for active cleanup when necessary."""
        handle.context.request_cancel(outcome)
        async with self._lock:
            if handle in self._queue:
                self._queue.remove(handle)
                self._finish_locked(handle, outcome)
        # Cleanup can fail just before a cancelled caller starts draining it.
        # Observe that failure even if the future has already settled.
        with contextlib.suppress(asyncio.CancelledError):
            await _await_command_completion(handle.future)

    def request_cancel(
        self,
        resources: Collection[str] = ALL_COMMAND_RESOURCES,
        *,
        outcome: CommandOutcome = CommandOutcome.REPLACED,
    ) -> None:
        """Synchronously invalidate matching active and queued commands."""
        self._cancel_matching(
            resources,
            outcome=outcome,
            invalidated_stop_epoch=(
                self._stop_epoch
                if outcome in {CommandOutcome.STOPPED, CommandOutcome.SHUTDOWN}
                else None
            ),
        )

    def replace_hold(self, handle: CommandHandle) -> None:
        """End one captured hold without cancelling any newer queued command."""
        if handle.future.done():
            return
        if not handle.context.cancel_event.is_set():
            handle.context.request_cancel(CommandOutcome.REPLACED)
        if handle in self._queue:
            self._queue.remove(handle)
            self._finish_locked(handle, handle.context.cancel_reason or CommandOutcome.REPLACED)

    def request_stop(self, resources: Collection[str] = ALL_COMMAND_RESOURCES) -> int:
        """Invalidate matching work and advance the monotonic STOP epoch."""
        self._stop_barrier.clear()
        self._stop_epoch += 1
        self._end_leases_overlapping(resources)
        # A motor-scoped STOP ends only its stream member; a side or bed-wide
        # STOP cancels the whole streamer below.
        wide = self._is_wide(resources)
        if not wide:
            self._stop_stream_members(resources, self._stop_epoch)
        self._cancel_matching(
            resources,
            outcome=CommandOutcome.STOPPED,
            invalidated_stop_epoch=self._stop_epoch,
            spare_streams=not wide,
        )
        if self._preserve_unrelated_on_stop and "*" not in resources:
            # The worker may already have taken the next ticket to wait at
            # the barrier. Carry only current, unaffected work across it.
            for handle in (self._active, *self._queue):
                if (
                    handle is not None
                    and handle.started_at is None
                    and handle.context.admitted_stop_epoch == self._stop_epoch - 1
                    and not _resources_overlap(handle.intent.resources, resources)
                ):
                    handle.context.admitted_stop_epoch = self._stop_epoch
        return self._stop_epoch

    @staticmethod
    def _is_wide(resources: Collection[str]) -> bool:
        return any(item == "*" or item.endswith(":*") for item in resources)

    def finish_stop(self, stop_epoch: int) -> None:
        """Release commands only after the newest STOP operation finishes."""
        if stop_epoch == self._stop_epoch:
            self._stop_barrier.set()

    async def async_shutdown(self) -> None:
        """Invalidate every command and drain the worker during entry unload."""
        self._closed = True
        self._stop_barrier.set()
        self._stop_epoch += 1
        for record in self._leases.values():
            self._end_lease(record)
        self._cancel_matching(
            ALL_COMMAND_RESOURCES,
            outcome=CommandOutcome.SHUTDOWN,
            invalidated_stop_epoch=self._stop_epoch,
        )
        worker = self._worker
        if worker is not None and not worker.done():
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker

        # STOP is admitted outside the ordinary worker so it can preempt an
        # active command. It is still scheduler-owned and must settle before
        # coordinator teardown disconnects the BLE link.
        await self.async_drain_admitted_stops()

    async def async_drain_admitted_stops(self) -> None:
        """Settle STOPs, including new admissions while the drain waits."""
        while self._active_stops:
            stop_drain = asyncio.gather(
                *(task for _handle, task in self._active_stops.values()), return_exceptions=True
            )
            try:
                await asyncio.shield(stop_drain)
            except asyncio.CancelledError:
                await stop_drain
                raise

    async def async_wait_for_stop_settlement(self) -> None:
        """Wait for the STOP barrier and every still-admitted STOP to settle."""
        while self.has_pending_stop or self._active_stops:
            await self._stop_barrier.wait()
            await self.async_drain_admitted_stops()

    # ------------------------------------------------------------ hold leases
    def claim_hold(
        self, lease: HoldLease, resources: Collection[str], *, reserve: bool = True
    ) -> HoldClaim:
        """Classify a hold request without awaiting, and apply it.

        ``RENEW`` replaces the live or reserved lease's deadline and writes no
        frame. ``START`` reserves the generation (unless ``reserve`` is False)
        so concurrent requests renew the reservation and a STOP before
        admission ends it. ``STALE`` changes nothing.
        """
        if self._closed:
            return HoldClaim.STALE
        normalized = command_resources(*resources)
        key = (lease.owner, normalized)
        record = self._leases.get(key)
        claim = self._classify_lease(record, lease)
        if claim is HoldClaim.RENEW and record is not None:
            self._set_lease_deadline(record, lease)
        elif claim is HoldClaim.START and reserve:
            self._new_lease_record(key, lease)
        return claim

    def release_hold_claim(self, lease: HoldLease, resources: Collection[str]) -> None:
        """End a reservation that was never admitted, for example after preflight failed."""
        record = self._leases.get((lease.owner, command_resources(*resources)))
        if record is not None and record.generation == lease.generation and record.handle is None:
            self._end_lease(record)

    def end_holds(self, outcome: CommandOutcome) -> None:
        """End every hold and reservation now, without replay, for example on disconnect."""
        for record in tuple(self._leases.values()):
            self._expire_record(record, outcome)
        # A superseded generation can still be running after a newer one
        # replaced its record; reach it through its handle.
        for handle in (self._active, *self._queue):
            if handle is not None and handle.lease_record is not None:
                self._expire_record(handle.lease_record, outcome)

        for stream in tuple(self._streams.values()):
            handle = stream.handle
            if handle is not None and not handle.future.done():
                handle.context.request_cancel(outcome)
                if handle in self._queue:
                    self._queue.remove(handle)
                    self._finish_locked(handle, outcome)

    async def async_release_hold(
        self,
        owner: str,
        generation: int,
        *,
        resources: Collection[str] | None = None,
        on_release: Callable[[], bool | None] | None = None,
        require_stop_ack: bool = False,
    ) -> None:
        """Release this exact lease and, where required, check its cleanup receipt."""
        handles: list[CommandHandle] = []
        members: list[StreamMember] = []
        records = [
            record
            for (record_owner, _resources), record in self._leases.items()
            if (record_owner, record.generation) == (owner, generation)
        ]
        records.extend(
            record
            for (record_owner, record_generation, _scope), record in self._superseded_leases.items()
            if (record_owner, record_generation) == (owner, generation)
            and (require_stop_ack or record.member is not None)
        )
        for record in records:
            if resources is not None and not _resources_overlap(record.resources, resources):
                continue
            expired = record.deadline <= asyncio.get_running_loop().time()
            if record.member is not None:
                if not record.ended:
                    self._expire_record(
                        record, CommandOutcome.EXPIRED if expired else CommandOutcome.STOPPED,
                    )
                # Expiry retires the member before its original cleanup settles.
                members.append(record.member)
                continue
            if record.ended or expired:
                if not record.ended:
                    self._expire_record(record, CommandOutcome.EXPIRED)
                if require_stop_ack and record.handle is not None:
                    handles.append(record.handle)
                continue
            outcome = CommandOutcome.STOPPED
            if (
                on_release is not None
                and record.handle is self._active
                and self._active is not None
                and not self._active.context.cancel_event.is_set()
            ):
                release = on_release()
                if release is False:
                    self._end_lease(record)
                    continue
                if release is True:
                    outcome = CommandOutcome.RELEASED
            self._expire_record(record, outcome)
            if record.handle is not None:
                handles.append(record.handle)
        for handle in handles:
            if require_stop_ack:
                # The write's result belongs to the hold caller. A scoped STOP
                # succeeds only from the cleanup receipt for this exact hold.
                await asyncio.wait((handle.future,))
                context = handle.context
                if context.hold_owns_release and not context.cleanup_stop_sent:
                    raise BedNotConnectedError("bed_stop_unconfirmed") from (
                        context.hold_cleanup_error or handle.future.exception()
                    )
            else:
                await _await_command_completion(handle.future)
        for member in members:
            await member.done.wait()
            error = member.cleanup_error
            if isinstance(error, BedNotConnectedError) and error.translation_key == "bed_stop_unconfirmed":
                raise error
            if require_stop_ack and error is not None:
                raise BedNotConnectedError("bed_stop_unconfirmed") from error

    def _classify_lease(self, record: _LeaseRecord | None, lease: HoldLease) -> HoldClaim:
        if (
            record is not None
            and not record.ended
            and record.deadline <= asyncio.get_running_loop().time()
        ):
            # The timer callback may not have run yet; a late renewal must
            # not revive an overdue lease.
            self._expire_record(record, CommandOutcome.EXPIRED)
        if record is None or lease.generation > record.generation:
            return HoldClaim.START
        if (
            lease.generation < record.generation
            or record.ended
            or record.action != lease.action
            or (record.handle is not None and record.handle.context.cancel_event.is_set())
            or (record.member is not None and record.member.outcome is not None)
        ):
            return HoldClaim.STALE
        return HoldClaim.RENEW

    def _new_lease_record(self, key: tuple[str, frozenset[str]], lease: HoldLease) -> _LeaseRecord:
        previous = self._leases.pop(key, None)
        if previous is not None:
            if (handle := previous.handle) is None:
                self._end_lease(previous)
            if previous.member is not None or (
                handle is not None and (not handle.future.done() or handle.context.hold_owns_release)
            ):
                # A newer press can overtake the old scoped STOP. Keep its
                # original handle or stream member and cleanup receipt.
                self._superseded_leases[lease.owner, previous.generation, previous.resources] = previous
        record = _LeaseRecord(
            generation=lease.generation,
            action=lease.action,
            resources=key[1],
            deadline=0.0,
            reserved_at=asyncio.get_running_loop().time(),
        )
        self._leases[key] = record
        self._set_lease_deadline(record, lease)
        self._prune_leases()
        return record

    def _prune_leases(self) -> None:
        excess = len(self._leases) - MAX_HOLD_LEASE_RECORDS
        if excess > 0:
            settled = [
                key for key, record in self._leases.items()
                if record.ended
                and (record.handle is None or record.handle.future.done())
                and (record.member is None or record.member.done.is_set())
            ]
            for key in settled[:excess]:
                del self._leases[key]
        excess = len(self._superseded_leases) - MAX_HOLD_LEASE_RECORDS
        if excess > 0:
            settled_superseded = [
                key for key, record in self._superseded_leases.items()
                if (record.handle is not None and record.handle.future.done())
                or (record.member is not None and record.member.done.is_set())
            ]
            for key in settled_superseded[:excess]:
                del self._superseded_leases[key]

    def bound_hold(self, context: CommandContext, ceiling_s: float) -> None:
        """Start the running hold's ceiling: it ends ``ceiling_s`` from now at the latest.

        The ceiling is clock time, so per-write latency in the controller's
        refresh cannot stretch a renewed hold past it (#483). It ends the hold
        as lease expiry does, and the controller's release still runs.
        """
        handle = self._active
        if handle is None or handle.context is not context:
            return
        record = handle.lease_record
        if (
            record is None
            or record.ended
            or record.member is not None
            or record.ceiling is not None
        ):
            return
        record.ceiling = asyncio.get_running_loop().time() + ceiling_s
        if record.deadline > record.ceiling:
            record.deadline = record.ceiling
            self._arm_lease_timer(record)

    def _set_lease_deadline(self, record: _LeaseRecord, lease: HoldLease) -> None:
        loop = asyncio.get_running_loop()
        record.deadline = _clamp(loop.time() + lease.duration_s, record.ceiling)
        self._arm_lease_timer(record)

    def _arm_lease_timer(self, record: _LeaseRecord) -> None:
        loop = asyncio.get_running_loop()
        if record.timer is not None:
            record.timer.cancel()
            record.timer = None
        if record.member is not None:
            # Wake the streamer to recompute its wait; no frame is written.
            record.member.deadline = _clamp(record.deadline, record.member.ceiling)
            stream = next(
                (
                    s
                    for s in self._streams.values()
                    if s.members.get(record.member.resource) is record.member
                ),
                None,
            )
            if stream is not None:
                stream.wake.set()
            return
        record.timer = loop.call_at(record.deadline, self._on_lease_deadline, record)
        if record.handle is not None:
            record.handle.context.hold_deadline = record.deadline

    def _on_lease_deadline(self, record: _LeaseRecord) -> None:
        record.timer = None
        if not record.ended:
            self._expire_record(record, CommandOutcome.EXPIRED)

    def _expire_record(self, record: _LeaseRecord, outcome: CommandOutcome) -> None:
        """End a lease and cancel its hold; the controller's cleanup still runs."""
        handle = record.handle
        self._end_lease(record)
        if record.member is not None:
            for stream in tuple(self._streams.values()):
                stream.retire(record.member, outcome)
            return
        if handle is None or handle.future.done():
            return
        if outcome is CommandOutcome.EXPIRED and handle.context.bounded_after_lease:
            return
        # Expiry is a normal end only until an explicit cancellation wins.
        # Its timer can run after STOP while controller cleanup still owns the lane.
        if outcome is CommandOutcome.EXPIRED and handle.context.cancel_event.is_set():
            return
        handle.context.request_cancel(outcome)
        if handle in self._queue:
            self._queue.remove(handle)
            self._finish_locked(handle, outcome)

    def _end_lease(self, record: _LeaseRecord) -> None:
        record.ended = True
        if record.timer is not None:
            record.timer.cancel()
            record.timer = None

    def _end_leases_overlapping(self, resources: Collection[str]) -> None:
        """A STOP ends reservations it overlaps, so their admission cannot follow it."""
        for record in tuple(self._leases.values()):
            if record.handle is None and _resources_overlap(record.resources, resources):
                self._end_lease(record)

    def _bind_lease_locked(self, handle: CommandHandle, lease: HoldLease) -> CommandHandle | None:
        """Attach an admitted hold to its lease, or renew the live one."""
        key = (lease.owner, handle.intent.resources)
        record = self._leases.get(key)
        claim = self._classify_lease(record, lease)
        if claim is HoldClaim.STALE:
            raise StaleHoldLease(f"Hold generation {lease.generation} of {lease.owner!r} has ended")
        if claim is HoldClaim.RENEW and record is not None and record.handle is not None:
            self._set_lease_deadline(record, lease)
            return record.handle
        if record is None or claim is HoldClaim.START:
            record = self._new_lease_record(key, lease)
        record.handle = handle
        handle.lease_record = record
        handle.context.hold_reserved_at = record.reserved_at
        handle.context.hold_deadline = record.deadline
        if record.deadline <= asyncio.get_running_loop().time():
            # Reserved, then waited out its lease before admission.
            self._end_lease(record)
            self._finish_locked(handle, CommandOutcome.EXPIRED)
        return None

    def bind_hold_inline(
        self, context: CommandContext, lease: HoldLease, resources: Collection[str]
    ) -> bool:
        """Make the running reservation that owns ``context`` the held command.

        Paired groups run each side inside a prepared reservation, so a held
        start there binds its lease to that reservation instead of queueing a
        nested command. Returns False when there is nothing to run: the call
        renewed a live hold, or its reservation already expired.
        """
        handle = self._active
        if handle is None or handle.context is not context:
            raise ValueError("A held command can only bind to the running reservation")
        key = (lease.owner, command_resources(*resources))
        record = self._leases.get(key)
        claim = self._classify_lease(record, lease)
        if claim is HoldClaim.STALE:
            raise StaleHoldLease(f"Hold generation {lease.generation} of {lease.owner!r} has ended")
        if claim is HoldClaim.RENEW and record is not None and record.handle is not None:
            self._set_lease_deadline(record, lease)
            return False
        if record is None or claim is HoldClaim.START:
            record = self._new_lease_record(key, lease)
        if record.deadline <= asyncio.get_running_loop().time():
            self._end_lease(record)
            return False
        record.handle = handle
        handle.lease_record = record
        context.lease = lease
        context.hold_reserved_at = record.reserved_at
        context.hold_deadline = record.deadline
        return True

    def _replace_conflicts_locked(self, incoming: CommandHandle) -> bool:
        """Cancel conflicts and report whether the active handle was replaced."""
        active = self._active
        replaces_active = False
        if (
            active is not None
            and self._handles_conflict(active, incoming)
            and (
                active.intent.kind is not CommandKind.SAFETY
                or incoming.intent.kind is CommandKind.STOP
            )
        ):
            replaces_active = True
            # A streamer already ending at a STOP keeps that reason for its members.
            if active.stream is None or not active.context.cancel_event.is_set():
                active.context.request_cancel(CommandOutcome.REPLACED)

        for queued in tuple(self._queue):
            if (
                queued.intent.kind is CommandKind.SAFETY
                and incoming.intent.kind is not CommandKind.STOP
            ):
                continue
            if not self._handles_conflict(queued, incoming):
                continue
            self._queue.remove(queued)
            queued.context.request_cancel(CommandOutcome.REPLACED)
            self._finish_locked(queued, CommandOutcome.REPLACED)
        return replaces_active

    @staticmethod
    def _handles_conflict(existing: CommandHandle, incoming: CommandHandle) -> bool:
        existing_key = existing.intent.replacement_key
        incoming_key = incoming.intent.replacement_key
        if existing_key is not None and incoming_key is not None:
            return existing_key == incoming_key or _resources_overlap(
                existing.intent.resources, incoming.intent.resources
            )
        return _resources_overlap(existing.intent.resources, incoming.intent.resources)

    def _cancel_matching(
        self,
        resources: Collection[str],
        *,
        outcome: CommandOutcome,
        invalidated_stop_epoch: int | None = None,
        spare_streams: bool = False,
    ) -> None:
        active = self._active
        if (
            active is not None
            and _resources_overlap(active.intent.resources, resources)
            and not (spare_streams and active.stream is not None)
            and not (
                outcome is CommandOutcome.REPLACED and active.intent.kind is CommandKind.SAFETY
            )
        ):
            active.context.request_cancel(outcome)
            active.invalidated_stop_epoch = invalidated_stop_epoch
        for queued in tuple(self._queue):
            if (
                not _resources_overlap(queued.intent.resources, resources)
                or (spare_streams and queued.stream is not None)
                or (outcome is CommandOutcome.REPLACED and queued.intent.kind is CommandKind.SAFETY)
            ):
                continue
            self._queue.remove(queued)
            queued.context.request_cancel(outcome)
            self._finish_locked(
                queued,
                outcome,
                invalidated_stop_epoch=invalidated_stop_epoch,
            )

    async def _run(self) -> None:
        # These declarations belong to enqueue callers, not to commands started
        # by a worker that may live across several unrelated admissions.
        intent_token = _HOLD_INTENT.set(None)
        lane_token = _HOLD_START.set(None)
        try:
            while True:
                async with self._lock:
                    if not self._queue:
                        self._worker = None
                        return
                    handle = self._queue.popleft()
                    self._active = handle

                if (
                    handle.context.cancel_event.is_set()
                    or handle.context.admitted_stop_epoch != self._stop_epoch
                ):
                    self._finish(handle, handle.context.cancel_reason or CommandOutcome.STOPPED)
                    async with self._lock:
                        if self._active is handle:
                            self._active = None
                    continue

                while (
                    not self._stop_barrier.is_set()
                    and handle.context.admitted_stop_epoch == self._stop_epoch
                ):
                    await self._stop_barrier.wait()
                if (
                    handle.context.cancel_event.is_set()
                    or handle.context.admitted_stop_epoch != self._stop_epoch
                ):
                    self._finish(handle, handle.context.cancel_reason or CommandOutcome.STOPPED)
                    async with self._lock:
                        if self._active is handle:
                            self._active = None
                    continue

                if handle.prepared:
                    handle.state = CommandState.PREPARED
                    handle.ready.set()
                    committed = await self._wait_for_commit(handle)
                    if not committed:
                        self._finish(
                            handle,
                            handle.context.cancel_reason or CommandOutcome.GROUP_ABORTED,
                        )
                        async with self._lock:
                            if self._active is handle:
                                self._active = None
                        continue

                if (
                    handle.context.cancel_event.is_set()
                    or handle.context.admitted_stop_epoch != self._stop_epoch
                ):
                    self._finish(handle, handle.context.cancel_reason or CommandOutcome.STOPPED)
                    async with self._lock:
                        if self._active is handle:
                            self._active = None
                    continue

                if not handle.prepared:
                    self._operation_generation += 1
                self._mark_started(handle)
                token: Token[CommandContext | None] = _CURRENT_COMMAND_CONTEXT.set(handle.context)
                try:
                    await handle.intent.operation(handle.context)
                except asyncio.CancelledError:
                    worker_task = asyncio.current_task()
                    worker_cancelled = bool(worker_task is not None and worker_task.cancelling())
                    if not handle.context.cancel_event.is_set():
                        handle.context.request_cancel(
                            CommandOutcome.SHUTDOWN
                            if worker_cancelled
                            else CommandOutcome.CALLER_CANCELLED
                        )
                    self._finish(
                        handle,
                        handle.context.cancel_reason or CommandOutcome.CALLER_CANCELLED,
                    )
                    # A controller may raise CancelledError after observing its
                    # ticket event. That ends only this handle; the replacement
                    # queued behind it must still run. Re-raise solely when the
                    # scheduler worker task itself was externally cancelled.
                    if worker_cancelled:
                        raise
                except TimeoutError as err:
                    self._finish(handle, CommandOutcome.TIMEOUT, error=err)
                except Exception as err:
                    self._finish(handle, CommandOutcome.FAILED, error=err)
                else:
                    outcome = CommandOutcome.COMPLETED
                    if handle.context.cancel_event.is_set():
                        outcome = handle.context.cancel_reason or CommandOutcome.CALLER_CANCELLED
                    self._finish(
                        handle,
                        outcome,
                    )
                finally:
                    _CURRENT_COMMAND_CONTEXT.reset(token)
                    async with self._lock:
                        if self._active is handle:
                            self._active = None
        finally:
            active = self._active
            if active is not None and not active.future.done():
                self._finish(active, active.context.cancel_reason or CommandOutcome.SHUTDOWN)
            for queued in tuple(self._queue):
                self._queue.remove(queued)
                self._finish(queued, queued.context.cancel_reason or CommandOutcome.SHUTDOWN)
            self._worker = None
            _HOLD_START.reset(lane_token)
            _HOLD_INTENT.reset(intent_token)

    async def _wait_for_commit(self, handle: CommandHandle) -> bool:
        commit_task = asyncio.create_task(handle.commit.wait())
        cancel_task = asyncio.create_task(handle.context.cancel_event.wait())
        try:
            done, pending = await asyncio.wait(
                {commit_task, cancel_task}, return_when=asyncio.FIRST_COMPLETED
            )
            return commit_task in done and not handle.context.cancel_event.is_set()
        finally:
            for task in (commit_task, cancel_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(commit_task, cancel_task, return_exceptions=True)

    def _finish(
        self,
        handle: CommandHandle,
        outcome: CommandOutcome,
        *,
        error: BaseException | None = None,
        invalidated_stop_epoch: int | None = None,
    ) -> None:
        self._finish_locked(
            handle,
            outcome,
            error=error,
            invalidated_stop_epoch=invalidated_stop_epoch,
        )

    def _mark_started(self, handle: CommandHandle) -> None:
        handle.state = CommandState.ACTIVE
        handle.started_at = datetime.now(UTC)
        handle.started_monotonic = time.monotonic()

    def _finish_locked(
        self,
        handle: CommandHandle,
        outcome: CommandOutcome,
        *,
        error: BaseException | None = None,
        invalidated_stop_epoch: int | None = None,
    ) -> None:
        if handle.finished_at is not None:
            return
        if handle.lease_record is not None:
            self._end_lease(handle.lease_record)
        if handle.stream is not None and handle.started_at is None:
            handle.stream.abandon(outcome)
        if invalidated_stop_epoch is not None:
            handle.invalidated_stop_epoch = invalidated_stop_epoch
        finished_at = datetime.now(UTC)
        finished_monotonic = time.monotonic()
        handle.context.active = False
        handle.context.caller_is_cancelling = None
        handle.outcome = outcome
        handle.finished_at = finished_at
        handle.finished_monotonic = finished_monotonic
        handle.state = (
            CommandState.COMPLETED
            if outcome is CommandOutcome.COMPLETED
            else (
                CommandState.FAILED
                if outcome in {CommandOutcome.FAILED, CommandOutcome.TIMEOUT}
                else CommandState.CANCELLED
            )
        )
        handle.ready.set()
        started_monotonic = handle.started_monotonic
        queue_finished_monotonic = started_monotonic or finished_monotonic
        self._recent_records.append(
            CommandRecord(
                intent_id=handle.intent.intent_id,
                kind=handle.intent.kind,
                group_id=handle.intent.group_id,
                resources=tuple(sorted(handle.intent.resources)),
                scheduler_strategy=_strategy(handle),
                stop_epoch=handle.context.admitted_stop_epoch,
                invalidated_stop_epoch=handle.invalidated_stop_epoch,
                admitted_at=handle.admitted_at,
                started_at=handle.started_at,
                finished_at=finished_at,
                outcome=outcome,
                queue_wait_seconds=round(queue_finished_monotonic - handle.context.admitted_monotonic, 3),
                active_duration_seconds=(
                    round(finished_monotonic - started_monotonic, 3)
                    if started_monotonic is not None
                    else None
                ),
            )
        )
        if not handle.future.done():
            if error is not None:
                handle.future.set_exception(error)
            else:
                handle.future.set_result(None)
        if handle.lease_record is not None:
            self._prune_leases()
