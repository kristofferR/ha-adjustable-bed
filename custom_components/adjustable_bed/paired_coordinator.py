"""Paired-bed coordinator (Dual Bed 4.0).

A thin parent that owns the two per-side child coordinators behind one uniform
side-routing API (``left`` / ``right`` / ``both``). It holds **no BleakClient of
its own** — every per-link invariant (command lock, cancel/STOP, idle/reconnect
timers, keepalive) lives unchanged in the children.

The parent is a facade over one topology strategy (``paired_topology``), chosen
by the physical layout and connection mode. The strategy owns target admission,
locking, prepare/commit, connection switching and STOP fan-out, including the
partial-failure contract: if one side fails, every started side is stopped and
a single aggregated error is raised.

Children are injected (built from child descriptors in production, recording
doubles in tests), so this module never imports the heavy coordinator and is
fully unit-testable. See ``docs/design/dual-bed-4.0-plan.md``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import (
    AsyncGenerator,
    Callable,
    Collection,
    Coroutine,
    Generator,
    Mapping,
)
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import ChildDeviceInfo, DeviceInfo

from .app_profiles import pair_profile
from .bed_traits import bed_traits
from .beds.base import CONTROLLER_GESTURE_RELEASE, BedController
from .beds.cancellation import settled
from .beds.remacro.discovery import remacro_side_lacks_global_stop
from .command_scheduler import (
    ALL_COMMAND_RESOURCES,
    PAIRED_CLEANUP_STOP,
    CommandHandle,
    CommandKind,
    HoldClaim,
    HoldLease,
    HoldWindows,
    PairedCleanupStop,
    PairedHoldAdmission,
    command_resources,
    resources_overlap,
    track_paired_hold_admissions,
)
from .command_target import (
    capture_command_targets,
    command_target_scope,
    command_targets_allowed,
    require_single_command_target,
)
from .const import (
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_BEDTECH,
    BED_TYPE_EASY_REST,
    BED_TYPE_GMMOTOR,
    BED_TYPE_GOODVIBE,
    BED_TYPE_KEESON,
    BED_TYPE_LINAK,
    BED_TYPE_MALOUF_APP,
    BED_TYPE_MEISE_MOTION,
    BED_TYPE_MLILY,
    BED_TYPE_MLILY_CLASSIC,
    BED_TYPE_MOTOMOTION,
    BED_TYPE_MOVITA,
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    BED_TYPE_SECRET_MOTIONBED,
    BED_TYPE_SKYE_NIGHTSTAND,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SUTA_INTRETECH,
    BED_TYPE_XPBASE,
    CONF_BED_TYPE,
    CONF_PAIR_ID,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    DEFAULT_PAIR_CONNECTION_MODE,
    DOMAIN,
    LINAK_VARIANT_BED_CONTROL_6_2,
    PAIR_CONNECTION_MODE_AUTO,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    PAIR_SIDES,
    PURPLE_SMART_BASE_CHOICES,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from .entity_runtime import ControllerCommand, EntityRuntime, EntityRuntimeView
from .errors import BedNotConnectedError, invalid
from .paired_devices import child_device_info
from .paired_topology import (
    BED_CONTROL_PASSIVE_SIDE,
    ConcurrentTwoLinkTopology,
    ConnectionModeChanged,
    PairAdmission,
    PairedSideError,
    PairTarget,
    PairTopology,
    SequentialCycle,
    SequentialTwoLinkTopology,
    SingleLinkSideAwareTopology,
    linked_readiness_required,
)
from .position_seek import SeekOutcome, SeekResult
from .profile_id import entry_profile_id, profile_route
from .profiles import skye_nightstand, svenson

if TYPE_CHECKING:
    from bleak import BleakClient

    from .coordinator import AdjustableBedCoordinator
    from .paired_topology import LinkedPreparation

_LOGGER = logging.getLogger(__name__)

# Single-address protocols that publish side-prefixed position keys
# (``left_<axis>`` / ``right_<axis>``) on the shared coordinator so Left and
# Right feedback never collide.
_SIDE_PREFIXED_POSITION_BED_TYPES: Final = frozenset(
    {BED_TYPE_SLEEP_NUMBER, BED_TYPE_SUTA_INTRETECH}
)

CommandFn = ControllerCommand

type BedChild = AdjustableBedCoordinator | SingleAddressSideCoordinator


@contextlib.contextmanager
def _bed_control_passive_side(side: str | None) -> Generator[None]:
    token = BED_CONTROL_PASSIVE_SIDE.set(side)
    try:
        yield
    finally:
        BED_CONTROL_PASSIVE_SIDE.reset(token)


@dataclass(frozen=True, slots=True)
class _ConcurrentReleaseStop:
    operation_generation: int
    task: asyncio.Task[None]


@dataclass(frozen=True, slots=True, eq=False)
class ConcurrentHoldGroup:
    """The reservations and final cleanup of one concurrent pair admission."""

    members: dict[str, tuple[AdjustableBedCoordinator, PairedHoldAdmission]]
    finished: asyncio.Future[BaseException | None]

    @property
    def committed(self) -> bool:
        """Whether a linked command crossed its all-receiver commit barrier."""
        return len(self.members) > 1 and all(
            (handle := hold.handle) is not None and handle.prepared and handle.commit.is_set()
            for _, hold in self.members.values()
        )


__all__ = [
    "BedChild",
    "PairedBedCoordinator",
    "PairedSideError",
    "PairedSideProxy",
    "SingleAddressPairedCoordinator",
    "SingleAddressSideCoordinator",
    "entity_runtimes",
]


class PairedBedCoordinator:
    """Routes left/right/both commands across two child coordinators."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        children: Mapping[str, BedChild],
        *,
        connection_mode: str | None = None,
    ) -> None:
        self.hass = hass
        self.entry = entry
        self._pair_id: str = entry.data[CONF_PAIR_ID]
        self._name: str = entry.data.get("name", "Adjustable Bed")
        # Ordered {side: child}, left first. A side may be absent only in
        # degraded/test setups; normally both are present (a disconnected child
        # is still present, just not is_connected).
        self._children: dict[str, BedChild] = {
            side: children[side] for side in PAIR_SIDES if side in children
        }
        if not self._children:
            raise ValueError("PairedBedCoordinator requires at least one child")
        # Separate receivers retain their standalone connection lifecycles. Auto
        # starts concurrent and falls back to sequential at runtime when a real
        # adapter-slot exhaustion error proves that both links cannot coexist.
        # A caller's explicit mode never changes automatically.
        raw_mode = connection_mode or DEFAULT_PAIR_CONNECTION_MODE
        self._automatic_connection_mode = raw_mode == PAIR_CONNECTION_MODE_AUTO
        if self._automatic_connection_mode:
            raw_mode = PAIR_CONNECTION_MODE_CONCURRENT
        # Keep a public STOP from selecting concurrent targets while automatic
        # fallback is disconnecting those same children before switching modes.
        self._connection_mode_transition_lock = asyncio.Lock()
        self._concurrent_release_stops: dict[BedChild, _ConcurrentReleaseStop] = {}
        self._concurrent_holds: list[ConcurrentHoldGroup] = []
        self._admission = PairAdmission()
        # Held-control presses live and die with this runtime: a reload starts clean.
        self.hold_windows = HoldWindows()
        self._lanes, self._sequential = self._build_topologies()
        self._connection_mode = raw_mode
        self._connection_state_callbacks: set[Callable[[bool], None]] = set()
        self._child_unsubs: list[Callable[[], None]] = []
        self._wire_child_connection_callbacks()

    def _build_topologies(
        self,
    ) -> tuple[ConcurrentTwoLinkTopology | SingleLinkSideAwareTopology, SequentialTwoLinkTopology | None]:
        """Return the lane topology and, for two links, the sequential one.

        Both exist for two-link pairs so automatic fallback, and the lanes it
        quiesces, survive a mode change.
        """
        return ConcurrentTwoLinkTopology(self), SequentialTwoLinkTopology(self)

    # ------------------------------------------------------------------ identity
    @property
    def pair_id(self) -> str:
        return self._pair_id

    @property
    def name(self) -> str:
        return self._name

    @property
    def connection_mode(self) -> str:
        return self._connection_mode

    @property
    def _connection_mode(self) -> str:
        return self._mode

    @_connection_mode.setter
    def _connection_mode(self, mode: str) -> None:
        if mode == PAIR_CONNECTION_MODE_SEQUENTIAL and self._sequential is None:
            raise ValueError("A single-link pair has no sequential connection mode")
        self._mode = mode

    @property
    def _topology(self) -> PairTopology:
        """The strategy that routes the next command, from the current mode."""
        if self._mode == PAIR_CONNECTION_MODE_SEQUENTIAL and self._sequential is not None:
            return self._sequential
        return self._lanes

    def _adopt_connection_mode(self, mode: str) -> None:
        """Switch strategies after automatic fallback and announce the result."""
        self._connection_mode = mode
        self._on_child_connection_change(self.is_connected)

    @property
    def sides(self) -> tuple[str, ...]:
        """Sides that have a child, in stable order."""
        return tuple(self._children)

    @property
    def children(self) -> dict[str, BedChild]:
        return dict(self._children)

    def child_for_side(self, side: str) -> BedChild | None:
        return self._children.get(side)

    @contextlib.asynccontextmanager
    async def async_capability_reload_guard(self) -> AsyncGenerator[None]:
        """Wait for every side to become idle before reloading the pair."""
        targets = list(self._children.items())
        async with contextlib.AsyncExitStack() as stack:
            await stack.enter_async_context(self._topology.capability_reload_guard(targets))
            for _, child in targets:
                await stack.enter_async_context(child.async_command_operation_guard())
            yield

    @contextlib.asynccontextmanager
    async def async_own_link(
        self, child: BedChild, *, admit: Callable[[], None] | None = None,
    ) -> AsyncGenerator[None]:
        """Keep a one-link pair's lane while ``child`` opens a connection of its own.

        A sequential pair releases its other side first and starts no cycle until
        the caller's connection has closed. Other topologies give each side a link.
        Optional admission runs under the sequential lane before switching links.
        """
        if self._sequential is not None and self._topology is self._sequential:
            async with self._sequential.own_link(child, admit=admit):
                yield
        else:
            if admit is not None:
                admit()
            yield

    async def async_remove_child(self, side: str) -> None:
        """Drop a side whose standalone entry could not be absorbed safely."""
        child = self._children.pop(side, None)
        if child is None:
            return
        # Rebuild the aggregate connection callbacks without the removed child.
        for unsubscribe in self._child_unsubs:
            unsubscribe()
        self._child_unsubs.clear()
        self._wire_child_connection_callbacks()
        await child.async_shutdown()

    @property
    def is_connected(self) -> bool:
        """True if *any* side is connected (a half-available pair is usable)."""
        return any(child.is_connected for child in self._children.values())

    @property
    def device_info(self) -> DeviceInfo:
        """Synthetic parent device; each side is a child device of it."""
        first = next(iter(self._children.values()))
        return DeviceInfo(
            identifiers={(DOMAIN, self._pair_id)},
            name=self._name,
            manufacturer=first.device_info.as_dict().get("manufacturer"),
            model="Adjustable Bed (paired)",
        )

    def entity_unique_id(self, key: str) -> str:
        """Return a stable unique id for a combined parent entity."""
        return f"{self._pair_id}_{key}"

    # ------------------------------------------------------------------ admission
    # Services capture and revalidate pair ownership around their own preflight.
    def targets_for(self, side: str, *, split_both: bool = False) -> list[PairTarget]:
        return self._topology.targets_for(side, split_both=split_both)

    def is_bed_control_pair(self) -> bool:
        return len(self._children) == 2 and all(
            child.bed_type == BED_TYPE_LINAK
            and not isinstance(child, SingleAddressSideCoordinator)
            and getattr(child, "entry", None) is not None
            and profile_route(entry_profile_id(child.entry.data)).variant == LINAK_VARIANT_BED_CONTROL_6_2
            for child in self._children.values()
        )

    def splits_both_seek(self) -> bool:
        """Whether a combined ``both`` position seek must run each side independently."""
        return False

    def pair_cancel_generation(self, side: str, resources: Collection[str]) -> tuple[int, ...]:
        return self._admission.generation(side, self._topology.command_scope(resources))

    def stop_count(self, side: str) -> int:
        """Return how many STOPs this pair has accepted for ``side``."""
        return self._admission.stop_count[side]

    @property
    def supports_simultaneous_side_holds(self) -> bool:
        """Whether Both can execute one shared lease without serial side waits."""
        executing = list({id(child): child for _, child in self.targets_for(SIDE_BOTH)}.values())
        if not command_targets_allowed(executing):
            return False
        return len(executing) <= 1 or (
            self.connection_mode == PAIR_CONNECTION_MODE_CONCURRENT
            and len({child.operation_identity for child in executing}) == len(executing)
        )

    def pair_admission_was_cancelled(
        self,
        targets: Collection[PairTarget],
        resources: Collection[str],
        entry_cancel: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int] | None,
    ) -> bool:
        return self._admission.admission_was_cancelled(
            targets, resources, entry_cancel, expected_stop_epochs
        )

    @property
    def sequential_cycle(self) -> SequentialCycle | None:
        """Return the one-link command cycle running on this pair, if any."""
        return self._sequential.cycle if self._sequential is not None else None

    def cycle_is_current(self, cycle: SequentialCycle) -> bool:
        """Return whether no STOP or newer command on its sides has cancelled ``cycle``."""
        return cycle.matches(self._admission)

    def sequential_hold_cycles(self, side: str) -> tuple[SequentialCycle, ...]:
        """Return admitted hold cycles for a sequential side, including queued ones."""
        return self._sequential.held_cycles(side) if self._sequential is not None else ()

    def concurrent_hold_groups(self, side: str) -> tuple[ConcurrentHoldGroup, ...]:
        """Snapshot each admission that includes this side, even during preparation."""
        return tuple(group for group in self._concurrent_holds if side in group.members)

    @contextlib.contextmanager
    def _track_concurrent_holds(self, targets: list[PairTarget]) -> Generator[None]:
        from .coordinator import AdjustableBedCoordinator

        members = {
            side: (child, PairedHoldAdmission())
            for side, child in targets
            if isinstance(child, AdjustableBedCoordinator) and child.command_scheduler.hold_requested
        }
        if not members:
            yield
            return
        group = ConcurrentHoldGroup(members, asyncio.get_running_loop().create_future())
        self._concurrent_holds.append(group)
        error = None
        try:
            with track_paired_hold_admissions({
                child.command_scheduler: hold for child, hold in members.values()
            }):
                yield
        except BaseException as err:
            error = err
            raise
        finally:
            self._concurrent_holds.remove(group)
            group.finished.set_result(error)

    def cancel_sequential_hold_for_replacement(
        self, cycle: SequentialCycle, side: str, resources: frozenset[str], *,
        expected_generations: Mapping[str, tuple[int, ...]],
        expected_stop_epochs: Mapping[str, int],
    ) -> None:
        """Check pair admission before ending one selected side's outgoing hold."""
        if side not in PAIR_SIDES or not isinstance(
            topology := self._topology, SequentialTwoLinkTopology,
        ):
            return
        targets = topology.targets_for(side)
        scope = topology.command_scope(resources)
        if self._admission.admission_was_cancelled(
            targets, scope, expected_generations, expected_stop_epochs,
        ):
            raise invalid("action_stopped")
        topology.cancel_hold(cycle, targets[0], scope)

    def is_admitted_child(self, child: BedChild) -> bool:
        """Return whether ``child`` belongs to the command this pair admitted last."""
        return child in self._admission.active_children

    def locked_target_sides(
        self, targets: Collection[PairTarget]
    ) -> contextlib.AbstractAsyncContextManager[None]:
        """Lock selected side lanes in stable order (Reverie comfort reservations)."""
        return self._lanes.locked_target_sides(targets)

    # ------------------------------------------------------------------ commands
    async def async_execute_controller_command(
        self,
        command_fn: CommandFn,
        *,
        side: str = SIDE_BOTH,
        cancel_running: bool = True,
        skip_disconnect: bool = False,
        resource: str | None = None,
        resources: Collection[str] | None = None,
        expected_pair_generations: Mapping[str, tuple[int, ...]] | None = None,
        expected_stop_epochs: Mapping[str, int] | None = None,
        lease: HoldLease | None = None,
        read_positions_after_operation: bool = True,
        expected_controller: BedController | None = None,
    ) -> None:
        """Run ``command_fn`` on the targeted side(s) with the both-failure contract.

        A ``lease`` gives each physical side its own hold with that owner and
        generation, so one renewal renews both.
        """
        if resource is not None and resources is not None:
            raise ValueError("Pass resource or resources, not both")
        cancel_running = cancel_running or self._topology.shared_command_timer
        targets_by_child = {
            id(child): target_side for target_side, child in self.targets_for(side)
        }
        extra_kwargs: dict[str, Any] = {}
        if expected_controller is not None:
            extra_kwargs["expected_controller"] = expected_controller
        if not read_positions_after_operation:
            extra_kwargs["read_positions_after_operation"] = False

        async def op(child: BedChild) -> None:
            target_side = targets_by_child[id(child)]
            expected_stop_epoch = (
                expected_stop_epochs.get(target_side)
                if expected_stop_epochs is not None
                else None
            )
            if lease is not None:
                await child.async_execute_controller_command(
                    command_fn,
                    cancel_running=cancel_running,
                    skip_disconnect=skip_disconnect,
                    resource=resource,
                    resources=resources,
                    expected_stop_epoch=expected_stop_epoch,
                    lease=lease,
                    **extra_kwargs,
                )
            elif expected_stop_epoch is None:
                await child.async_execute_controller_command(
                    command_fn,
                    cancel_running=cancel_running,
                    skip_disconnect=skip_disconnect,
                    resource=resource,
                    resources=resources,
                    **extra_kwargs,
                )
            else:
                await child.async_execute_controller_command(
                    command_fn,
                    cancel_running=cancel_running,
                    skip_disconnect=skip_disconnect,
                    resource=resource,
                    resources=resources,
                    expected_stop_epoch=expected_stop_epoch,
                    **extra_kwargs,
                )

        await self._run(
            "command",
            side,
            op,
            cancel_running=cancel_running,
            resource=resource,
            resources=resources,
            expected_pair_generations=expected_pair_generations,
            expected_stop_epochs=expected_stop_epochs,
            expected_controller=expected_controller,
            reserve_bed_control_peer=True,
        )

    async def async_seek_position(
        self,
        position_key: str,
        target_angle: float,
        move_up_fn: CommandFn,
        move_down_fn: CommandFn,
        move_stop_fn: CommandFn,
        *,
        side: str = SIDE_BOTH,
    ) -> None:
        """Seek a target position on the targeted side(s)."""

        async def op(child: BedChild) -> None:
            await child.async_seek_position(
                position_key, target_angle, move_up_fn, move_down_fn, move_stop_fn
            )

        await self._run("seek", side, op, resource=f"motor:{position_key}")

    async def async_execute_controller_inspection(
        self, inspect_fn: CommandFn, *, side: str = SIDE_BOTH, resource: str | None = None
    ) -> None:
        """Run an inspection through the topology that owns the targeted receiver."""
        async def op(child: BedChild) -> None:
            await child.async_execute_controller_inspection(inspect_fn, resource=resource)

        await self.async_inspect_child_operation(op, side=side, resource=resource)

    async def async_run_child_operation(
        self,
        action: str,
        operation: Callable[
            [BedChild], Coroutine[Any, Any, None]
        ],
        *,
        side: str = SIDE_BOTH,
        cancel_running: bool = True,
        resource: str | None = None,
        resources: Collection[str] | None = None,
        expected_pair_generations: Mapping[str, tuple[int, ...]] | None = None,
        expected_stop_epochs: Mapping[str, int] | None = None,
        split_both: bool = False,
        reserve_bed_control_peer: bool = False,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        """Run a child-specific operation with the paired failure contract."""
        if resource is not None and resources is not None:
            raise ValueError("Pass resource or resources, not both")
        await self._run(
            action,
            side,
            operation,
            cancel_running=cancel_running,
            resource=resource,
            resources=resources,
            expected_pair_generations=expected_pair_generations,
            expected_stop_epochs=expected_stop_epochs,
            split_both=split_both,
            reserve_bed_control_peer=reserve_bed_control_peer,
            prepare_linked=prepare_linked,
        )

    def require_persistent_command_connection(self, child: BedChild, error_key: str) -> None:
        """Use the current strategy, including automatic fallback, for admission."""
        from .errors import BedNotConnectedError

        targets = [(side, target) for side, target in self.children.items() if target is child]
        if not targets:
            raise BedNotConnectedError
        self._topology.check_admission(targets, persistent_link_error=error_key)

    async def async_inspect_child_operation(
        self,
        operation: Callable[[BedChild], Coroutine[Any, Any, None]],
        *,
        side: str = SIDE_BOTH,
        resource: str | None = None,
        expected_pair_generations: Mapping[str, tuple[int, ...]] | None = None,
        expected_stop_epochs: Mapping[str, int] | None = None,
    ) -> None:
        """Reserve routed query work without replacing an active command.

        The callback must only inspect. STOP, ownership and connection topology
        admission remain the same as for a paired operation.
        """
        await self._run(
            "inspection", side, operation, cancel_running=False, resource=resource,
            expected_pair_generations=expected_pair_generations,
            expected_stop_epochs=expected_stop_epochs,
            reservation_kind=CommandKind.INSPECTION,
        )

    async def _run(
        self,
        action: str,
        side: str,
        op: Callable[[BedChild], Coroutine[Any, Any, None]],
        *,
        cancel_running: bool = True,
        resource: str | None = None,
        resources: Collection[str] | None = None,
        expected_pair_generations: Mapping[str, tuple[int, ...]] | None = None,
        expected_stop_epochs: Mapping[str, int] | None = None,
        reservation_kind: CommandKind = CommandKind.GROUP,
        split_both: bool = False,
        expected_controller: BedController | None = None,
        reserve_bed_control_peer: bool = False,
        prepare_linked: LinkedPreparation | None = None,
    ) -> None:
        if resource is not None and resources is not None:
            raise ValueError("Pass resource or resources, not both")
        command_scope = (
            command_resources(*resources)
            if resources is not None
            else command_resources(resource or "*")
        )
        topology = self._topology
        command_scope = topology.command_scope(command_scope)
        targets = (
            topology.targets_for(side, split_both=True)
            if split_both
            else topology.targets_for(side)
        )
        passive_side = None
        if (
            reserve_bed_control_peer and side in PAIR_SIDES and cancel_running
            and self.is_bed_control_pair()
            and any(key == "*" or key.startswith("motor:") for key in command_scope)
        ):
            if self.connection_mode != PAIR_CONNECTION_MODE_CONCURRENT:
                raise invalid("hold_needs_concurrent")
            passive_side = SIDE_RIGHT if side == SIDE_LEFT else SIDE_LEFT
            targets = topology.targets_for(SIDE_BOTH)
        command_targets = capture_command_targets(child for _, child in targets)
        require_single_command_target(child for _, child in targets)
        if cancel_running and any(
            isinstance(controller := child.capability_controller, BedController)
            and not controller.command_start_allowed(command_scope)
            for _, child in targets
        ):
            return
        target_sides = [target_side for target_side, _ in targets]
        if prepare_linked is not None:
            topology.check_admission(targets, persistent_link_error="live_capabilities_sequential")
        else:
            topology.check_admission(targets)

        admission = self._admission
        if expected_pair_generations is not None and any(
            (target_side != passive_side or target_side in expected_pair_generations)
            and expected_pair_generations.get(target_side)
            != admission.generation(target_side, command_scope)
            for target_side in target_sides
        ):
            return
        if not admission.stop_epochs_match(targets, expected_stop_epochs):
            return

        # Preempt: invalidate any OLDER movement still queued on a lane AND
        # cancel the in-flight command on THIS command's own target sides, so a
        # reverse wins instead of waiting out the pulse window or letting a stale
        # queued movement run first. Both the cancel and the counter bump are
        # per-side for independent banks; a receiver declaring one shared timer
        # invalidates both sides of that physical stream.
        if cancel_running:
            cancel_targets = topology.cancellation_targets(targets)
            cancel_sides = {target_side for target_side, _ in cancel_targets}
            for target_side, _child in cancel_targets:
                admission.bump(target_side, command_scope)
            target_children = {child for _, child in cancel_targets}
            # The topology decides whether an overlapping active group or cycle
            # is preempted as a whole or left to finish while this one waits.
            # When sides have independent scopes, deduplicate by wrapper id so
            # single-address left/right wrappers each cancel their own scope;
            # on a shared command timer, one physical cancel covers both sides.
            active_group = admission.active_group_targets
            if active_group:
                group_overlaps = any(
                    active_side in cancel_sides for active_side, _ in active_group
                )
                group_children = list(
                    {
                        (
                            active_child.operation_identity
                            if topology.shared_command_timer
                            else id(active_child)
                        ): active_child
                        for _, active_child in active_group
                    }.values()
                )
            else:
                group_overlaps = any(
                    child in target_children for child in admission.active_children
                )
                group_children = list(admission.active_children)
            if group_overlaps and topology.preempts_active(command_scope):
                cancel_scope = admission.active_group_resources or command_scope
                for child in group_children:
                    child.request_command_cancel(resources=cancel_scope)
            if (
                not topology.shared_command_timer
                and len({id(child) for _, child in targets}) > 1
            ):
                # Multi-target operations with side-scoped resources (such as
                # split-Both seeks or non-native Both fan-out) may run one side
                # before touching the other, so preempt overlapping in-flight
                # single-side operations up front. Single-target replacements
                # defer to their child scheduler to preserve queue bypass, and
                # shared-timer receivers cancel both sides on the first write.
                cancelled_singles: set[int] = set()
                for active_side, active_child, active_resources in list(
                    admission.active_single_targets.values()
                ):
                    if (
                        active_side in cancel_sides
                        and resources_overlap(active_resources, command_scope)
                        and id(active_child) not in cancelled_singles
                    ):
                        cancelled_singles.add(id(active_child))
                        active_child.request_command_cancel(resources=command_scope)
        entry_cancel = {s: admission.generation(s, command_scope) for s in target_sides}

        skye = (
            skye_nightstand.PairCommand(tuple(self._children.values()), len(targets) == 2)
            if any(child.bed_type == BED_TYPE_SKYE_NIGHTSTAND for _, child in targets)
            else None
        )

        async def bound(child: BedChild) -> None:
            with command_target_scope(command_targets), skye_nightstand.PAIR_COMMAND.set(skye):
                if passive_side is not None and child is self._children[passive_side]:
                    from .beds.linak.bed_control import BedControlController

                    async def peer(controller: BedController) -> None:
                        if not isinstance(controller, BedControlController):
                            raise BedNotConnectedError
                        await controller.passive_release()

                    await child.async_execute_controller_command(
                        peer, cancel_running=cancel_running, resources=command_scope,
                        read_positions_after_operation=False,
                    )
                else:
                    await op(child)

        track_holds = (
            self._track_concurrent_holds(targets)
            if isinstance(topology, ConcurrentTwoLinkTopology) and reservation_kind is not CommandKind.INSPECTION
            else contextlib.nullcontext()
        )
        with track_holds:
            if (reservation_kind is not CommandKind.INSPECTION and cancel_running
                    and any(resource == "*" or resource.startswith("motor:") for resource in command_scope)):
                await self._async_prepare_primary_flags(targets)
            try:
                with _bed_control_passive_side(passive_side):
                    await topology.run(
                        action,
                        targets,
                        bound,
                        cancel_running=cancel_running,
                        resources=command_scope,
                        entry_cancel=entry_cancel,
                        expected_stop_epochs=expected_stop_epochs,
                        reservation_kind=reservation_kind,
                        expected_controller=expected_controller,
                        prepare_linked=prepare_linked,
                    )
            except ConnectionModeChanged:
                # Queued in concurrent mode, admitted after automatic fallback: run
                # on the one-link path with the STOP ownership captured above.
                if prepare_linked is not None:
                    raise invalid("live_capabilities_sequential") from None
                if len(targets) > 1 and linked_readiness_required(targets):
                    raise ValueError(
                        "This linked profile requires concurrent ready physical receivers"
                    ) from None
                if self._sequential is None:
                    raise
                await self._sequential.run(
                    action,
                    targets,
                    bound,
                    cancel_running=cancel_running,
                    resources=command_scope,
                    entry_cancel=entry_cancel,
                    expected_stop_epochs=expected_stop_epochs,
                    reservation_kind=reservation_kind,
                    expected_controller=expected_controller,
                )

    async def _async_prepare_primary_flags(self, targets: list[PairTarget]) -> None:
        """Resolve a peer-dependent motor/STOP policy through the owning topology."""
        if not any(side == SIDE_RIGHT for side, _ in targets):
            return
        primary = self._children.get(SIDE_LEFT)
        right = self._children[SIDE_RIGHT]
        if right.bed_type != BED_TYPE_LINAK:
            return
        route = profile_route(entry_profile_id(right.entry.data)) if getattr(right, "entry", None) is not None else None
        policy = pair_profile(route.bed_type, route.variant) if route is not None else None
        if primary is not None and policy is not None and policy.ordered_pair and (
            primary.capability_controller is None
            or not primary.capability_controller.controller_entity_discovery_complete
        ):
            async def inspect_primary(child: BedChild) -> None:
                async def ready(controller: BedController) -> None:
                    await controller.prepare_for_movement()
                await child.async_execute_controller_query(ready, skip_disconnect=True)
            await self.async_inspect_child_operation(inspect_primary, side=SIDE_LEFT, resource="configuration")

    async def async_stop_command(self, *, side: str = SIDE_BOTH) -> None:
        """Stop the targeted side(s); never let one side's failure skip another."""
        if self.is_bed_control_pair():
            side = SIDE_BOTH
        targets = self._topology.cancellation_targets(self.targets_for(side))
        if side in (SIDE_BOTH, SIDE_RIGHT) and not CONTROLLER_GESTURE_RELEASE.get():
            both = self.targets_for(SIDE_BOTH)
            if len(both) == 2 and all(child.bed_type == BED_TYPE_SECRET_MOTIONBED for _, child in both):
                # The app mirrors explicit STOP even when ordinary writes target the second bed.
                targets = sorted(both, key=lambda target: target[0] != SIDE_RIGHT)
        # Bump EVERY targeted side's counter first so a movement still queued on
        # a lane for that side drops instead of starting after this stop,
        # including a side that gets no STOP frame below.
        for target_side, _ in targets:
            self._admission.note_stop(target_side, command_resources("*"))
        # A Remacro side without a global STOP frame only has its running
        # movement cancelled, which sends that axis's release STOP; it is never
        # reconnected for a frame it cannot take.
        for _target_side, child in targets:
            if remacro_side_lacks_global_stop(child):
                child.request_command_cancel()
        targets = [
            (target_side, child)
            for target_side, child in targets
            if not remacro_side_lacks_global_stop(child)
        ]
        await self._async_stop_targets(targets, ALL_COMMAND_RESOURCES, "*")

    def _admit_concurrent_release_stops(
        self, targets: list[PairTarget], lifetime: contextlib.ExitStack,
    ) -> tuple[list[PairTarget], dict[str, asyncio.Task[None]], dict[str, BaseException]]:
        """Share each submitted Dr Oz release until its admitting paired STOP finishes."""
        concurrent = isinstance(self._topology, ConcurrentTwoLinkTopology)
        remaining: list[PairTarget] = []
        tasks: dict[str, asyncio.Task[None]] = {}
        errors: dict[str, BaseException] = {}
        for side, child in targets:
            if isinstance(child, SingleAddressSideCoordinator) or child.bed_type != BED_TYPE_MALOUF_APP:
                remaining.append((side, child))
                continue
            existing = self._concurrent_release_stops.get(child)
            if (
                existing is not None
                and existing.operation_generation == child.command_scheduler.operation_generation
            ):
                tasks[side] = existing.task
            elif concurrent and child.has_active_dr_oz_release() is True:
                generation = child.command_scheduler.operation_generation
                try:
                    lifetime.enter_context(child.hold_command_connection())
                    with command_target_scope(capture_command_targets((child,))):
                        task = child.admit_stop_command(current_link_only=True)
                except Exception as err:
                    errors[side] = err
                else:
                    admitted = _ConcurrentReleaseStop(generation, task)
                    self._concurrent_release_stops[child] = admitted
                    lifetime.callback(self._forget_concurrent_release_stop, child, admitted)
                    tasks[side] = task
            else:
                remaining.append((side, child))
        return remaining, tasks, errors

    def _forget_concurrent_release_stop(
        self, child: BedChild, admitted: _ConcurrentReleaseStop,
    ) -> None:
        if self._concurrent_release_stops.get(child) is admitted:
            del self._concurrent_release_stops[child]

    async def _async_stop_targets(
        self, targets: list[PairTarget], resources: Collection[str], resource: str,
        stop_fn: CommandFn | None = None,
    ) -> None:
        """Reserve original-link releases, then fan out to the remaining targets."""
        active_stop = None
        if isinstance(topology := self._topology, SequentialTwoLinkTopology):
            active_stop = topology.admit_active_stop(targets, resource, stop_fn)
            if active_stop is not None:
                targets.remove(active_stop[0])

        with contextlib.ExitStack() as lifetime:
            # Capture the movement before cancellation or the transition lock can drain it.
            targets, original_stops, errors = self._admit_concurrent_release_stops(targets, lifetime)
            self._cancel_before_stop(targets, resources if stop_fn is not None else None)
            command_targets = capture_command_targets(child for _, child in targets)

            async def stop() -> None:
                with command_target_scope(command_targets):
                    pending, link_stops, failures = self._admit_session_bound_stops(targets, resources)
                errors.update(failures)
                try:
                    if not CONTROLLER_GESTURE_RELEASE.get():
                        await self._async_prepare_primary_flags(pending)
                    with command_target_scope(command_targets):
                        pending, admitted, failures = self._admit_sequential_stops(pending, resources)
                        errors.update(failures)
                        if active_stop is not None:
                            errors.update(await active_stop[1])
                        await self._collect_admitted_stops(admitted, errors)
                        if pending:
                            async with self._connection_mode_transition_lock:
                                if stop_fn is None:
                                    errors.update(await self._topology.explicit_stop_children(pending))
                                else:
                                    errors.update(await self._topology.stop_motor(pending, stop_fn, resource))
                finally:
                    await self._collect_admitted_stops(link_stops | original_stops, errors)

            await settled(stop(), eager_start=True)
        if errors:
            raise PairedSideError("stop", errors)

    def _admit_session_bound_stops(
        self, targets: list[PairTarget], resources: Collection[str]
    ) -> tuple[list[PairTarget], dict[str, asyncio.Task[None]], dict[str, BaseException]]:
        """Bind these STOPs to the receiver session before any pair wait."""
        remaining: list[PairTarget] = []
        tasks: dict[str, asyncio.Task[None]] = {}
        errors: dict[str, BaseException] = {}
        preset_stops: dict[tuple[str, str | None], asyncio.Task[None]] = {}
        for side, child in targets:
            physical = child.inner if isinstance(child, SingleAddressSideCoordinator) else child
            if (
                child.bed_type == BED_TYPE_BEDTECH
                and physical.position_started_at is not None
                and physical.binds_stop_to_connected_preset
            ):
                logical_side = child.controller_side
                key = (physical.address, logical_side)
                try:
                    if key not in preset_stops:
                        preset_stops[key] = physical.admit_stop_command(side=logical_side)
                    tasks[side] = preset_stops[key]
                except Exception as err:
                    errors[side] = err
                continue
            if isinstance(child, SingleAddressSideCoordinator) or (
                child.bed_type not in (
                    BED_TYPE_ADJUSTABLE_BED,
                    BED_TYPE_ADJUSTABLE_LUMBAR,
                    BED_TYPE_EASY_REST,
                    BED_TYPE_MEISE_MOTION,
                    BED_TYPE_MLILY_CLASSIC,
                    BED_TYPE_NORDIC_ERGO,
                    BED_TYPE_XPBASE,
                    BED_TYPE_SECRET_MOTIONBED,
                )
                and not (
                    child.bed_type == BED_TYPE_RICHMAT_CLASSIC_APPS
                    and child.entry.data.get(CONF_PROTOCOL_VARIANT) == svenson.APP
                )
                and not (
                    child.bed_type == BED_TYPE_KEESON
                    and child.entry.data.get(CONF_PROTOCOL_VARIANT) in PURPLE_SMART_BASE_CHOICES
                )
            ):
                remaining.append((side, child))
                continue
            try:
                if child.is_connected and not child.stop_opens_link:
                    tasks[side] = child.admit_stop_command(
                        current_link_only=child.bed_type != BED_TYPE_MLILY_CLASSIC, resources=resources
                    )
                elif child.reconnect_for_explicit_stop:
                    remaining.append((side, child))
                else:
                    child.request_command_cancel(resources=resources)
            except Exception as err:
                errors[side] = err
        return remaining, tasks, errors

    def _admit_sequential_stops(
        self, targets: list[PairTarget], resources: Collection[str]
    ) -> tuple[list[PairTarget], dict[str, asyncio.Task[None]], dict[str, BaseException]]:
        """Admit opted-in child STOPs in the same turn as the pair's STOP epoch."""
        if self._topology is not self._sequential:
            return targets, {}, {}
        remaining: list[PairTarget] = []
        tasks: dict[str, asyncio.Task[None]] = {}
        errors: dict[str, BaseException] = {}
        for side, child in targets:
            controller = child.controller
            if (
                not isinstance(child, SingleAddressSideCoordinator)
                and (
                    (child.bed_type == BED_TYPE_MOVITA and child.is_connected)
                    or (
                        child in self._admission.active_children
                        and (
                            child.bed_type == BED_TYPE_MOVITA
                            or (
                                child.is_connected
                                and controller is not None
                                and controller.sequential_stop_on_current_link is True
                            )
                        )
                        and (active := child.command_scheduler.active) is not None
                        and not active.future.done()
                    )
                )
            ):
                try:
                    tasks[side] = child.admit_stop_command(current_link_only=True, resources=resources)
                except Exception as err:
                    errors[side] = err
            else:
                remaining.append((side, child))
        return remaining, tasks, errors

    @staticmethod
    async def _collect_admitted_stops(
        tasks: dict[str, asyncio.Task[None]], errors: dict[str, BaseException]
    ) -> None:
        if tasks:
            results = await asyncio.gather(*tasks.values(), return_exceptions=True)
            for side, result in zip(tasks, results, strict=True):
                if isinstance(result, BaseException):
                    errors[side] = result

    def _cancel_before_stop(
        self, targets: Collection[PairTarget], resources: Collection[str] | None = None
    ) -> None:
        """Release the command owner before STOP waits for a connection lane."""
        if self.connection_mode == PAIR_CONNECTION_MODE_SEQUENTIAL and any(
            getattr(child, "reconnect_for_explicit_stop",
                    getattr(child.capability_controller, "reconnect_for_explicit_stop", False)) is True
            for _side, child in targets
        ):
            # A released receiver's STOP needs the one link even when the
            # current cycle belongs to the other side. Invalidate older work
            # queued anywhere on this lane before it can overtake safety STOP.
            for side, child in self._children.items():
                self._admission.bump(side, command_resources("*"))
                if child in self._admission.active_children:
                    child.request_command_cancel()
        elif self._connection_mode_transition_lock.locked():
            for _side, child in targets:
                child.request_command_cancel(resources=resources)

    async def _stop_children(
        self,
        targets: list[PairTarget],
        *,
        original_stops: Mapping[str, PairedCleanupStop] | None = None,
    ) -> dict[str, BaseException]:
        """Send cleanup STOP through the current topology, collecting failures."""
        token = PAIRED_CLEANUP_STOP.set(original_stops or {})
        try:
            return await self._topology.stop_children(targets)
        finally:
            PAIRED_CLEANUP_STOP.reset(token)

    async def async_stop_motor(
        self,
        stop_fn: CommandFn,
        resource: str,
        *,
        side: str,
        stream_member: bool = True,
    ) -> None:
        """Stop one motor on the side(s) at once, never behind another motor (#516).

        Like a side STOP, this bypasses the side lanes: on each receiver it
        pre-empts the motion holding that side's writer, then runs ``stop_fn``.
        """
        del stream_member  # paired topologies never stream
        if self.is_bed_control_pair():
            side = SIDE_BOTH
        targets = self._topology.cancellation_targets(self.targets_for(side))
        # A movement for this motor still queued on a side lane drops.
        for target_side, _ in targets:
            self._admission.note_stop(
                target_side, self._topology.command_scope(command_resources(resource))
            )

        # Like an ordinary motor STOP, preempt any motion holding the writer.
        scope = command_resources("motor:*" if resource.startswith("motor:") else resource)
        await self._async_stop_targets(targets, scope, resource, stop_fn)

    # ------------------------------------------------------------------ lifecycle
    async def async_connect(self) -> bool:
        """Connect children that are ready for ordinary control."""
        return await self._async_connect_children()

    async def _async_connect_children(self, *, started_local_sides: Collection[str] = ()) -> bool:
        """Connect children, retaining local servers explicitly started by setup."""
        return await self._topology.connect_children(started_local_sides=started_local_sides)

    async def async_disconnect(self, reason: str = "intentional") -> None:
        await asyncio.gather(
            *(child.async_disconnect(reason) for child in self._children.values()),
            return_exceptions=True,
        )

    async def async_shutdown(self) -> None:
        for unsub in self._child_unsubs:
            unsub()
        self._child_unsubs.clear()
        local_children: list[BedChild] = []
        central_children: list[BedChild] = []
        for child in self._children.values():
            controller = child.controller or child.capability_controller
            if controller is not None and controller.requires_disconnected_transport:
                local_children.append(child)
            else:
                central_children.append(child)
        # Setup starts local servers in side order; unwind their adapter/profile
        # ownership in reverse, including when a later child's startup fails.
        for child in reversed(local_children):
            try:
                await child.async_shutdown()
            except Exception:
                _LOGGER.exception("Could not shut down paired local transport")
        await asyncio.gather(
            *(child.async_shutdown() for child in central_children),
            return_exceptions=True,
        )

    def consume_internal_entry_update(self, entry: ConfigEntry) -> bool:
        """Let the side that changed bond state claim the parent entry update.

        A separate-address pair persists a child's runtime bond markers by
        updating the one real parent entry. The update listener therefore sees
        this wrapper, not the child that armed the internal-update marker.
        Forwarding the check prevents a successful verification or confirmed
        removal from unnecessarily reloading and disconnecting both sides.
        """
        # Each parent write queues its own listener invocation. Consume exactly
        # one marker per pass so concurrent child writes can each claim theirs.
        return any(
            child.consume_internal_entry_update(entry)
            for child in self._children.values()
        )

    # --------------------------------------------------- connection-state relay
    def _wire_child_connection_callbacks(self) -> None:
        for child in self._children.values():
            self._child_unsubs.append(
                child.register_connection_state_callback(
                    self._on_child_connection_change
                )
            )

    def _on_child_connection_change(self, _connected: bool, /) -> None:
        aggregate = self.is_connected
        for callback_fn in list(self._connection_state_callbacks):
            try:
                callback_fn(aggregate)
            except Exception as err:
                _LOGGER.warning("Paired connection state callback error: %s", err)

    def register_connection_state_callback(
        self, callback_fn: Callable[[bool], None]
    ) -> Callable[[], None]:
        """Register for aggregate (any-side) connection-state changes."""
        self._connection_state_callbacks.add(callback_fn)

        def unregister() -> None:
            self._connection_state_callbacks.discard(callback_fn)

        return unregister


# The resource motors of both sides have in common on a receiver with one motor timer.
_SHARED_MOTOR_TIMER: Final = "motor_timer"


class SingleAddressSideCoordinator(EntityRuntimeView):
    """Logical left/right coordinator view over one physical BLE coordinator."""

    def __init__(
        self,
        inner: AdjustableBedCoordinator,
        side: str,
        hydration_owner: SingleAddressPairedCoordinator,
    ) -> None:
        self._single_inner = inner
        self._single_side = side
        self._single_hydration_owner = hydration_owner
        self._single_position_data: dict[str, float] = {}
        self.hold_windows = HoldWindows()
        self._single_position_callbacks: set[Callable[[dict[str, float]], None]] = set()
        self._single_unregister_position_callback: Callable[[], None] | None = None
        # Sleep Number and SUTA (Intretech) report explicitly side-owned axes.
        if inner.bed_type in _SIDE_PREFIXED_POSITION_BED_TYPES:
            self._single_unregister_position_callback = inner.register_position_callback(
                lambda _positions: self._sync_position_state()
            )

    @property
    def inner(self) -> AdjustableBedCoordinator:
        """Return the physical coordinator this side view runs on."""
        return self._single_inner

    @property
    def _entity_source(self) -> EntityRuntime:
        return self._single_inner

    def async_command_operation_guard(self) -> contextlib.AbstractAsyncContextManager[None]:
        return self._single_inner.async_command_operation_guard()

    def async_connection_operation_guard(
        self,
    ) -> contextlib.AbstractAsyncContextManager[
        Callable[[str], Coroutine[object, object, bool]]
    ]:
        return self._single_inner.async_connection_operation_guard()

    def cache_capability_controller(self) -> None:
        return self._single_inner.cache_capability_controller()

    def consume_internal_entry_update(self, entry: ConfigEntry) -> bool:
        return self._single_inner.consume_internal_entry_update(entry)

    async def async_connect(self) -> bool:
        return await self._single_inner.async_connect()

    async def async_shutdown(self) -> None:
        return await self._single_inner.async_shutdown()

    async def async_wait_prepared_command(self, handle: CommandHandle) -> None:
        return await self._single_inner.async_wait_prepared_command(handle)

    def commit_prepared_command(self, handle: CommandHandle) -> None:
        return self._single_inner.commit_prepared_command(handle)

    async def async_wait_prepared_command_result(self, handle: CommandHandle) -> None:
        return await self._single_inner.async_wait_prepared_command_result(handle)

    async def async_abort_prepared_command(self, handle: CommandHandle) -> None:
        return await self._single_inner.async_abort_prepared_command(handle)

    @property
    def command_timing(self) -> dict[str, object]:
        return self._single_inner.command_timing

    def get_max_angle(self, motor: str) -> float:
        return self._single_inner.get_max_angle(motor)

    @property
    def observed_ble_device_name(self) -> str | None:
        return self._single_inner.observed_ble_device_name

    @property
    def client(self) -> BleakClient | None:
        return self._single_inner.client

    @property
    def pairing_supported(self) -> bool | None:
        return self._single_inner.pairing_supported

    @property
    def connection_history(self) -> dict[str, object]:
        return self._single_inner.connection_history

    @property
    def pairing_diagnostics(self) -> dict[str, object]:
        return self._single_inner.pairing_diagnostics

    @property
    def adapter_details(self) -> dict[str, object]:
        return self._single_inner.adapter_details

    @property
    def command_trace(self) -> list[dict[str, object]]:
        return self._single_inner.command_trace

    @property
    def connection_attempt_details(self) -> list[dict[str, object]]:
        return self._single_inner.connection_attempt_details

    @property
    def refused_outside_pairing_window(self) -> bool:
        return self._single_inner.refused_outside_pairing_window

    @property
    def connection_attempt_count(self) -> int:
        return self._single_inner.connection_attempt_count

    def pause_disconnect_timer(self) -> None:
        return self._single_inner.pause_disconnect_timer()

    def hold_command_connection(self) -> contextlib.AbstractContextManager[None]:
        return self._single_inner.hold_command_connection()

    def resume_disconnect_timer(self) -> None:
        return self._single_inner.resume_disconnect_timer()

    async def async_start_notify_for_diagnostics(self) -> None:
        return await self._single_inner.async_start_notify_for_diagnostics()

    def set_raw_notify_callback(self, callback: Callable[[str, bytes], None] | None) -> None:
        return self._single_inner.set_raw_notify_callback(callback)

    def __hash__(self) -> int:
        return hash(id(self._single_inner))

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SingleAddressSideCoordinator) and (
            self._single_inner is other._single_inner
        )

    @property
    def side(self) -> str:
        return self._single_side

    @property
    def entity_side(self) -> str:
        """Logical side exposed to entity state and the Lovelace card."""
        return self._single_side

    @property
    def operation_identity(self) -> int:
        """Shared key used by preflight plans for left/right/native-both views."""
        return id(self._single_inner)

    @property
    def stop_epoch(self) -> int:
        return self._single_inner.stop_epoch

    @property
    def pairlink_peripheral(self) -> bool:
        return self._single_inner.pairlink_peripheral

    @property
    def position_data(self) -> dict[str, float]:
        return dict(self._single_position_data)

    def _sync_position_state(self) -> None:
        if self._single_inner.bed_type == BED_TYPE_KEESON:
            # Legacy P1 feedback cannot identify which half reported a position.
            return
        positions = self._single_inner.position_data
        if self._single_inner.bed_type in _SIDE_PREFIXED_POSITION_BED_TYPES:
            prefix = f"{self._single_side}_"
            positions = {
                key.removeprefix(prefix): value
                for key, value in positions.items()
                if key.startswith(prefix)
            }
        if positions == self._single_position_data:
            return
        self._single_position_data.clear()
        self._single_position_data.update(positions)
        for callback_fn in list(self._single_position_callbacks):
            callback_fn(dict(self._single_position_data))

    def _unregister_inner_position_callback(self) -> None:
        """Release the physical coordinator's position relay."""
        unregister = self._single_unregister_position_callback
        if unregister is not None:
            unregister()
            self._single_unregister_position_callback = None

    def register_position_callback(
        self, callback_fn: Callable[[dict[str, float]], None]
    ) -> Callable[[], None]:
        self._single_position_callbacks.add(callback_fn)
        if self._single_position_data:
            callback_fn(dict(self._single_position_data))

        def unregister() -> None:
            self._single_position_callbacks.discard(callback_fn)

        return unregister

    @property
    def controller(self) -> BedController | None:
        return self._single_inner.controller

    @property
    def capability_controller(self) -> BedController | None:
        return self._single_inner.capability_controller

    @property
    def controller_side(self) -> str:
        """Logical side bound to calls on the shared controller."""
        return self._single_side

    def entity_unique_id(self, key: str) -> str:
        suffix = f"_{self._single_side}"
        sided_key = key if key.endswith(suffix) else f"{key}{suffix}"
        return f"{self._single_inner.address}_{sided_key}"

    def _scoped_command_resources(
        self,
        resource: str | None = None,
        resources: Collection[str] | None = None,
    ) -> frozenset[str]:
        """Namespace scheduler resources by logical side on the shared link."""
        if resource is not None and resources is not None:
            raise ValueError("Pass resource or resources, not both")
        raw_resources = (
            command_resources(*resources)
            if resources is not None
            else command_resources(resource or "*")
        )
        controller = self.capability_controller
        if controller is not None and controller.commands_share_timer is True:
            return command_resources("*")
        sides = PAIR_SIDES if self._single_side == SIDE_BOTH else (self._single_side,)
        scoped = frozenset(
            f"side:{side}:{item}" for side in sides for item in raw_resources
        )
        if (
            controller is not None
            and controller.sides_share_motor_timer is True
            and any(item.startswith("motor:") for item in raw_resources)
        ):
            scoped |= {_SHARED_MOTOR_TIMER}
        return scoped

    def request_command_cancel(
        self,
        resource: str | None = None,
        *,
        resources: Collection[str] | None = None,
    ) -> None:
        """Cancel only this logical side's resources on the shared scheduler."""
        self._single_inner.request_command_cancel(
            resources=self._scoped_command_resources(resource, resources)
        )

    def command_replacement_generation(self, resources: frozenset[str]) -> int:
        """Read replacing admissions that affect this logical side."""
        return self._single_inner.command_replacement_generation(
            self._scoped_command_resources(resources=resources)
        )

    async def async_prepare_command_operation(
        self,
        operation: Callable[[], Coroutine[Any, Any, None]],
        *,
        resource: str | None = None,
        resources: Collection[str] | None = None,
        **kwargs: Any,
    ) -> CommandHandle:
        """Reserve this logical side without colliding with the other side."""
        return await self._single_inner.async_prepare_command_operation(
            operation,
            resources=self._scoped_command_resources(resource, resources),
            **kwargs,
        )

    async def async_execute_controller_command(
        self,
        command_fn: CommandFn,
        cancel_running: bool = True,
        skip_disconnect: bool = False,
        *,
        resource: str | None = None,
        resources: Collection[str] | None = None,
        pulse_count: int | None = None,
        pulse_delay_ms: int | None = None,
        group_id: str | None = None,
        kind: CommandKind = CommandKind.COMMAND,
        read_positions_after_operation: bool = True,
        expected_stop_epoch: int | None = None,
        lease: HoldLease | None = None,
        expected_controller: BedController | None = None,
    ) -> None:
        side_feedback = self._single_inner.bed_type in _SIDE_PREFIXED_POSITION_BED_TYPES
        read_after_bound = side_feedback and read_positions_after_operation

        async def bound(controller: BedController) -> None:
            with controller.side_scope(self._single_side):
                await command_fn(controller)
                if (
                    read_after_bound
                    and not self._single_inner.disable_angle_sensing
                    and not self._single_inner.cancel_command.is_set()
                ):
                    # Read under the same command lock and side binding. An unbound
                    # background read would query the default side after this returns.
                    if self._single_side == SIDE_BOTH:
                        for read_side in PAIR_SIDES:
                            if self._single_inner.cancel_command.is_set():
                                break
                            with controller.side_scope(read_side):
                                await self._single_inner._async_read_positions(controller)
                    else:
                        await self._single_inner._async_read_positions(controller)

        if side_feedback:
            read_positions_after_operation = False
        await self._single_inner.async_execute_controller_command(
            bound,
            cancel_running=cancel_running,
            skip_disconnect=skip_disconnect,
            pulse_count=pulse_count,
            pulse_delay_ms=pulse_delay_ms,
            group_id=group_id,
            kind=kind,
            read_positions_after_operation=read_positions_after_operation,
            expected_stop_epoch=expected_stop_epoch,
            resources=self._scoped_command_resources(resource, resources),
            lease=lease,
            expected_controller=expected_controller,
        )
        self._sync_position_state()

    async def async_execute_controller_inspection(
        self, inspect_fn: CommandFn, *, resource: str | None = None
    ) -> None:
        await self.async_execute_controller_command(
            inspect_fn, cancel_running=False, resource=resource,
            kind=CommandKind.INSPECTION, read_positions_after_operation=False,
        )

    def claim_hold_lease(
        self,
        lease: HoldLease,
        *,
        resource: str | None = None,
        resources: Collection[str] | None = None,
        reserve: bool = True,
    ) -> HoldClaim:
        """Claim a hold lease on this logical side's resources."""
        return self._single_inner.claim_hold_lease(
            lease, resources=self._scoped_command_resources(resource, resources), reserve=reserve
        )

    def release_hold_claim(
        self,
        lease: HoldLease,
        *,
        resource: str | None = None,
        resources: Collection[str] | None = None,
    ) -> None:
        """End this logical side's unadmitted hold reservation."""
        self._single_inner.release_hold_claim(
            lease, resources=self._scoped_command_resources(resource, resources)
        )

    async def async_release_hold(
        self, owner: str, generation: int, *, cancelled: bool = False
    ) -> None:
        controller = self.controller
        with (
            controller.side_scope(self._single_side)
            if controller is not None
            else contextlib.nullcontext()
        ):
            await self._single_inner.async_release_hold(
                owner,
                generation,
                resources=self._scoped_command_resources(None, None),
                cancelled=cancelled,
            )

    async def async_execute_command_group(
        self,
        operations: Collection[Callable[[], Coroutine[Any, Any, None]]],
        *,
        resources: Collection[str],
        **kwargs: Any,
    ) -> None:
        """Run a logical-side command group on side-scoped resources."""
        await self._single_inner.async_execute_command_group(
            operations,
            resources=self._scoped_command_resources(resources=resources),
            **kwargs,
        )

    async def async_execute_controller_query[T](
        self, query_fn: Callable[[BedController], Coroutine[object, object, T]],
        cancel_running: bool = False, skip_disconnect: bool = False,
        preemptible: bool = True, run_if: Callable[[], bool] | None = None,
    ) -> T:
        async def bound(controller: BedController) -> T:
            with controller.side_scope(self._single_side):
                return await query_fn(controller)

        result = await self._single_inner.async_execute_controller_query(
            bound, cancel_running, skip_disconnect, preemptible, run_if
        )
        self._sync_position_state()
        return result

    async def async_seek_position(
        self,
        position_key: str,
        target_angle: float,
        move_up_fn: CommandFn,
        move_down_fn: CommandFn,
        move_stop_fn: CommandFn,
    ) -> None:
        controller = self.capability_controller
        direct = False
        if controller is not None:
            with controller.side_scope(self._single_side):
                direct = controller.supports_direct_position_control
        if direct:

            async def set_direct(bound: BedController) -> None:
                native = bound.angle_to_native_position(position_key, target_angle)
                await bound.set_motor_position(position_key, native)
                self._single_inner._record_seek_result(
                    SeekResult(
                        position_key=f"{self._single_side}:{position_key}",
                        target=target_angle,
                        outcome=SeekOutcome.DIRECT_SET,
                        final_angle=None,
                        final_direction=None,
                        duration=0.0,
                    )
                )

            await self.async_execute_controller_command(
                set_direct,
                resource=f"motor:{position_key}",
            )
            return

        def bind(fn: CommandFn) -> CommandFn:
            async def bound(controller: BedController) -> None:
                with controller.side_scope(self._single_side):
                    await fn(controller)

            return bound

        side_prefixed = self._single_inner.bed_type in _SIDE_PREFIXED_POSITION_BED_TYPES
        feedback_key = (
            f"{self._single_side}_{position_key}"
            if side_prefixed and self._single_side in PAIR_SIDES
            else None
        )
        await self._single_inner.async_seek_position(
            position_key,
            target_angle,
            bind(move_up_fn),
            bind(move_down_fn),
            bind(move_stop_fn),
            resources=self._scoped_command_resources(
                resource=f"motor:{position_key}"
            ),
            side=self._single_side,
            feedback_key=feedback_key,
        )
        self._sync_position_state()

    async def async_read_initial_positions(self) -> None:
        if self._single_inner.disable_angle_sensing:
            return

        async def read(controller: BedController) -> None:
            with controller.side_scope(self._single_side):
                await controller.prepare_for_position_read()
                await controller.read_positions(self._single_inner.motor_count)

        await self._single_inner.async_execute_controller_query(
            read, skip_disconnect=True
        )
        self._sync_position_state()

    async def async_pause_position_hydration(self) -> None:
        """Pause both physical and logical hydration through the paired owner."""
        await self._single_hydration_owner.async_pause_position_hydration()

    def resume_position_hydration(self) -> None:
        """Resume both physical and logical hydration through the paired owner."""
        self._single_hydration_owner.resume_position_hydration()

    def _end_other_side_hold(self) -> None:
        """Release the shared lane for this side's STOP, where the controller asks for it.

        The STOP keeps its own side's resources, so a later press on the other
        side cannot replace it.
        """
        controller = self.capability_controller
        if controller is not None and controller.side_stop_ends_other_hold is True:
            self._single_inner.request_command_cancel(resources=[
                f"side:{side}:motor:*" for side in PAIR_SIDES if side != self._single_side
            ])

    @staticmethod
    def _as_called(stop: CommandFn) -> CommandFn:
        """Keep what the caller's STOP is: a pressed one, a gesture's end or a pair's cleanup.

        It can run in a scheduler worker that an older call created.
        """
        gesture, cleanup = CONTROLLER_GESTURE_RELEASE.get(), PAIRED_CLEANUP_STOP.get()

        async def run(controller: BedController) -> None:
            gesture_token = CONTROLLER_GESTURE_RELEASE.set(gesture)
            cleanup_token = PAIRED_CLEANUP_STOP.set(cleanup)
            try:
                await stop(controller)
            finally:
                PAIRED_CLEANUP_STOP.reset(cleanup_token)
                CONTROLLER_GESTURE_RELEASE.reset(gesture_token)

        return run

    async def async_stop_command(
        self, *, cancel_running: bool = True, **_kwargs: Any
    ) -> None:
        if cancel_running:
            self.request_command_cancel()
            self._end_other_side_hold()

        async def stop(controller: BedController) -> None:
            with controller.side_scope(self._single_side):
                await controller.stop_all()

        await self._single_inner.async_execute_controller_command(
            self._as_called(stop),
            cancel_running=False,
            resources=self._scoped_command_resources(),
            kind=CommandKind.STOP,
        )

    async def async_stop_motor(
        self, stop_fn: CommandFn, resource: str, *, stream_member: bool = True
    ) -> None:
        """Stop one motor of this side at once (#516).

        Both sides share the receiver's scheduler, so this is a queued STOP: it
        pre-empts this side's motion only, never the other side's, and leaves
        the shared STOP epoch alone. A controller can opt into ending a hold on
        the other side first.
        """
        del stream_member  # one-address sides never stream
        self._end_other_side_hold()
        await self.async_execute_controller_command(
            self._as_called(stop_fn), resource=resource, kind=CommandKind.STOP
        )


class SingleAddressPairedCoordinator(PairedBedCoordinator):
    """Paired surface backed by one coordinator and one physical BLE link."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        inner: AdjustableBedCoordinator,
    ) -> None:
        self._single_inner = inner
        self._single_native_both = entry.data.get(CONF_BED_TYPE) not in {BED_TYPE_SLEEP_NUMBER, BED_TYPE_MOTOMOTION}
        if entry.data.get(CONF_BED_TYPE) == BED_TYPE_GMMOTOR:
            from .beds.gmmotor.profiles import load_profile

            # Some exact products admit left/right but no native Both choice.
            # The parent then runs the two admitted side frames on one link.
            self._single_native_both = 2 in load_profile(entry.data.get(CONF_PRODUCT_TYPE, "")).sides
        if entry.data.get(CONF_BED_TYPE) == BED_TYPE_GOODVIBE:
            from .beds.goodvibe.catalog import PRODUCTS

            product = PRODUCTS.get(entry.data.get(CONF_PROTOCOL_VARIANT, ""))
            self._single_native_both = product is not None and 2 in product.sides
        if entry.data.get(CONF_BED_TYPE) == BED_TYPE_MLILY:
            from .profiles.mlily_choices import NATIVE_BOTH_PROFILES

            self._single_native_both = entry.data.get(CONF_PROTOCOL_VARIANT, "") in NATIVE_BOTH_PROFILES
        self._single_position_hydration_task: asyncio.Task[None] | None = None
        self._single_position_hydration_pause_count = 0
        children = {
            SIDE_LEFT: SingleAddressSideCoordinator(inner, SIDE_LEFT, self),
            SIDE_RIGHT: SingleAddressSideCoordinator(inner, SIDE_RIGHT, self),
        }
        self._single_both = SingleAddressSideCoordinator(inner, SIDE_BOTH, self)
        self._single_side_coordinators = (*children.values(), self._single_both)
        super().__init__(
            hass,
            entry,
            children,
            connection_mode=PAIR_CONNECTION_MODE_CONCURRENT,
        )

    @property
    def inner(self) -> AdjustableBedCoordinator:
        """Return the one physical coordinator both sides run on."""
        return self._single_inner

    @property
    def is_connected(self) -> bool:
        return self._single_inner.is_connected

    @property
    def device_info(self) -> DeviceInfo:
        return self._single_inner.device_info

    def entity_unique_id(self, key: str) -> str:
        return f"{self._single_inner.address}_{key}"

    def _build_topologies(self) -> tuple[SingleLinkSideAwareTopology, None]:
        native_both = self._single_native_both and bed_traits(
            self.entry.data.get(CONF_BED_TYPE, ""), self.entry.data.get(CONF_PROTOCOL_VARIANT)
        ).single_address_native_both
        return SingleLinkSideAwareTopology(self, native_both=native_both), None

    async def async_connect(self) -> bool:
        return await self._single_inner.async_connect()

    def splits_both_seek(self) -> bool:
        return self._single_inner.bed_type in _SIDE_PREFIXED_POSITION_BED_TYPES

    async def async_seek_position(
        self,
        position_key: str,
        target_angle: float,
        move_up_fn: CommandFn,
        move_down_fn: CommandFn,
        move_stop_fn: CommandFn,
        *,
        side: str = SIDE_BOTH,
    ) -> None:
        """Seek each logical side independently when feedback is side-scoped."""

        async def op(child: BedChild) -> None:
            await child.async_seek_position(
                position_key, target_angle, move_up_fn, move_down_fn, move_stop_fn
            )

        split_both = side == SIDE_BOTH and self.splits_both_seek()
        await self._run(
            "seek",
            side,
            op,
            resource=f"motor:{position_key}",
            split_both=split_both,
        )

    def _on_child_connection_change(self, connected: bool) -> None:
        super()._on_child_connection_change(connected)
        if not connected:
            task = self._single_position_hydration_task
            if task is not None and not task.done():
                task.cancel()
            return
        if self._single_inner.bed_type not in _SIDE_PREFIXED_POSITION_BED_TYPES:
            return
        self._schedule_single_position_hydration()

    def _schedule_single_position_hydration(self) -> None:
        """Refresh logical sides unless diagnostics currently own the BLE link."""
        if self._single_position_hydration_pause_count:
            return
        previous_task = self._single_position_hydration_task
        if previous_task is not None and not previous_task.done():
            previous_task.cancel()
        else:
            previous_task = None
        self._single_position_hydration_task = self.entry.async_create_background_task(
            self.hass,
            self._async_hydrate_logical_positions(previous_task),
            name=f"adjustable_bed_single_address_position_hydration_{self.entry.entry_id}",
        )

    async def _async_hydrate_logical_positions(
        self, previous_task: asyncio.Task[None] | None = None
    ) -> None:
        """Refresh each logical side without mixing same-named position axes."""
        current_task = asyncio.current_task()
        retry_after_preemption = False
        try:
            if previous_task is not None:
                try:
                    await previous_task
                except asyncio.CancelledError:
                    if current_task is not None and current_task.cancelling():
                        raise
            # The inner coordinator schedules an unbound read during connect.
            # Replace it with side-bound reads for protocols whose two logical
            # sides report the same axis names.
            await self._single_inner._async_cancel_position_hydration()
            if current_task is not None and current_task.cancelling():
                raise asyncio.CancelledError
            results = await asyncio.gather(
                *(
                    child.async_read_initial_positions()
                    for child in self._children.values()
                ),
                return_exceptions=True,
            )
            for side, result in zip(self._children, results, strict=True):
                if isinstance(result, asyncio.CancelledError):
                    retry_after_preemption = True
                if isinstance(result, BaseException):
                    _LOGGER.debug(
                        "Single-address position hydration failed for %s side: %s",
                        side,
                        result,
                    )
        finally:
            if self._single_position_hydration_task is current_task:
                self._single_position_hydration_task = None
            if (
                retry_after_preemption
                and (current_task is None or not current_task.cancelling())
                and not self._single_position_hydration_pause_count
                and self._single_inner.is_connected
                and self._single_inner.bed_type in _SIDE_PREFIXED_POSITION_BED_TYPES
            ):
                self._schedule_single_position_hydration()

    async def _async_cancel_single_position_hydration(self) -> None:
        """Cancel and await logical-side hydration."""
        task = self._single_position_hydration_task
        try:
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    current_task = asyncio.current_task()
                    if current_task is not None and current_task.cancelling():
                        raise
        finally:
            if self._single_position_hydration_task is task:
                self._single_position_hydration_task = None

    async def async_pause_position_hydration(self) -> None:
        """Pause physical and logical hydration during diagnostics."""
        self._single_position_hydration_pause_count += 1
        await self._single_inner.async_pause_position_hydration()
        await self._async_cancel_single_position_hydration()

    def resume_position_hydration(self) -> None:
        """Resume physical and logical hydration after diagnostics."""
        if self._single_position_hydration_pause_count == 0:
            return
        self._single_position_hydration_pause_count -= 1
        self._single_inner.resume_position_hydration()
        if (
            self._single_position_hydration_pause_count == 0
            and self._single_inner.is_connected
            and self._single_inner.bed_type in _SIDE_PREFIXED_POSITION_BED_TYPES
        ):
            self._schedule_single_position_hydration()

    async def async_disconnect(self, reason: str = "intentional") -> None:
        await self._single_inner.async_disconnect(reason)

    @contextlib.asynccontextmanager
    async def async_transport_operation(
        self, operation: str, *, proxy_disconnect_timeout: float | None = None,
    ) -> AsyncGenerator[None]:
        """Hold the one physical link still for a whole transport operation.

        This surface keeps the entry's own address, so it is offered the bond
        actions. The locks and the link both live on the inner coordinator, so
        the gate has to be its gate rather than a second one that guards
        nothing.
        """
        gate = (
            self._single_inner.async_transport_operation(operation, proxy_disconnect_timeout=proxy_disconnect_timeout)
            if proxy_disconnect_timeout is not None
            else self._single_inner.async_transport_operation(operation)
        )
        async with gate:
            yield

    def apply_confirmed_bond_removal(self) -> None:
        """Clear the bond state held by the coordinator that owns the link."""
        self._single_inner.apply_confirmed_bond_removal()

    def begin_internal_bond_update(
        self,
        bond_established: bool,
        *,
        marker_unreliable: bool | None = None,
    ) -> None:
        """Tag the next bond write on the coordinator that owns the link."""
        self._single_inner.begin_internal_bond_update(
            bond_established,
            marker_unreliable=marker_unreliable,
        )

    async def async_shutdown(self) -> None:
        # Suppress reconnect-driven hydration before awaiting cancellation:
        # connection callbacks can otherwise replace the task being drained.
        self._single_position_hydration_pause_count += 1
        for unsub in self._child_unsubs:
            unsub()
        self._child_unsubs.clear()
        try:
            await self._async_cancel_single_position_hydration()
        finally:
            try:
                # Also drain any task queued by a callback that was already in
                # flight when shutdown disabled future scheduling.
                await self._async_cancel_single_position_hydration()
            finally:
                for side_coordinator in self._single_side_coordinators:
                    side_coordinator._unregister_inner_position_callback()
                await self._single_inner.async_shutdown()

    def _wire_child_connection_callbacks(self) -> None:
        self._child_unsubs.append(
            self._single_inner.register_connection_state_callback(
                self._on_child_connection_change
            )
        )


class PairedSideProxy(EntityRuntimeView):
    """A child coordinator as seen by its per-side entities, with writes routed
    through the parent so they take the pair command lock.

    Per-side cover/button/number/switch entities are built against this proxy:
    reads and identity (device, unique_id, controller, positions, listeners)
    come straight from the wrapped child, while movement/command writes go
    through the parent with this side. That way a side command waits for an
    in-flight whole-bed command instead of starting concurrently and
    desyncing the pair. (Connect/disconnect stay per-child — they're connection
    management, not motion, and don't need the pair lock.)
    """

    def __init__(
        self,
        parent: PairedBedCoordinator,
        child: BedChild,
        side: str,
    ) -> None:
        """Wrap ``child`` (on ``side``) with writes routed through ``parent``."""
        self._pair_parent = parent
        self._pair_child = child
        self._pair_side = side

    @property
    def _entity_source(self) -> EntityRuntime:
        return self._pair_child

    @property
    def device_info(self) -> ChildDeviceInfo:
        return child_device_info(self._pair_parent, self._pair_side)

    @property
    def entity_side(self) -> str:
        return self._pair_side

    async def async_execute_controller_command(
        self, command_fn: ControllerCommand, *, cancel_running: bool = True,
        skip_disconnect: bool = False, resource: str | None = None,
        resources: Collection[str] | None = None,
        expected_controller: BedController | None = None,
    ) -> None:
        """Route entity commands through the parent safety contract."""
        await self._pair_parent.async_execute_controller_command(
            command_fn, side=self._pair_side, cancel_running=cancel_running,
            skip_disconnect=skip_disconnect, resource=resource, resources=resources,
            expected_controller=expected_controller,
        )

    async def async_execute_controller_inspection(
        self, inspect_fn: ControllerCommand, *, resource: str | None = None
    ) -> None:
        await self._pair_parent.async_execute_controller_inspection(
            inspect_fn, side=self._pair_side, resource=resource
        )

    async def async_seek_position(
        self, position_key: str, target_angle: float,
        move_up_fn: ControllerCommand, move_down_fn: ControllerCommand,
        move_stop_fn: ControllerCommand,
    ) -> None:
        await self._pair_parent.async_seek_position(
            position_key, target_angle, move_up_fn, move_down_fn, move_stop_fn,
            side=self._pair_side,
        )

    async def async_stop_command(self) -> None:
        await self._pair_parent.async_stop_command(side=self._pair_side)

    async def async_stop_motor(
        self, stop_fn: ControllerCommand, resource: str, *, stream_member: bool = True
    ) -> None:
        await self._pair_parent.async_stop_motor(
            stop_fn, resource, side=self._pair_side, stream_member=stream_member
        )


def entity_runtimes(
    coordinator: AdjustableBedCoordinator | PairedBedCoordinator,
) -> tuple[EntityRuntime, ...]:
    """Build entity views with the same identity and routing on every platform."""
    if isinstance(coordinator, PairedBedCoordinator):
        return tuple(
            PairedSideProxy(coordinator, child, side)
            for side, child in coordinator.children.items()
        )
    return (coordinator,)
