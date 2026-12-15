"""Run a family controller's leased hold on virtual time and record its wire (#483).

The wire-snapshot tool (``scripts/wire_snapshot.py``) builds each scenario's real
controller on its stored GATT layout with a recording client and a virtual
clock. Here the hold runs inside a leased ``CommandContext``, as the scheduler
binds it, and ends the way the coordinator ends one: lease expiry sets the
cancel event and lets the operation finish; STOP also cancels the operation
task, then runs the requested STOP with the interrupted command's context.
A cancellation-only probe omits that second step.
Timing is exact, and no real timer is awaited.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import sys
from collections.abc import Awaitable, Callable, Generator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

# ``hold_control`` loads this module in the import executor on its first call.
# That runs on real time, which the virtual clock cannot see, so the first hold
# of a test process would start late. Loading it here covers every test that
# takes its clock from this module.
import custom_components.adjustable_bed.beds.vmatbasic.services  # noqa: F401
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    ALL_COMMAND_RESOURCES,
    CommandContext,
    CommandKind,
    CommandOutcome,
    HoldLease,
)
from custom_components.adjustable_bed.execution import HOLD_CEILING_MS
from scripts import wire_inputs

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "wire_snapshot.py"
End = Literal["expire", "stop"]


def _tool() -> Any:
    module = sys.modules.get("wire_snapshot")
    if module is None:
        spec = importlib.util.spec_from_file_location("wire_snapshot", SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return module


@contextlib.contextmanager
def virtual_clock() -> Generator[Any]:
    """The harness's virtual clock alone, for scheduler tests with fake drivers.

    ``asyncio`` sleeps, waits, timeouts and the loop's clock and timers run on
    it; the clock advances only to the earliest pending deadline.
    """
    tool = _tool()
    clock = tool.FakeClock()
    with tool.virtual_time(clock):
        yield clock


@dataclass(frozen=True)
class Write:
    at_ms: int
    """Virtual milliseconds since the hold started."""
    data: bytes


@dataclass(frozen=True)
class HeldWire:
    held: tuple[Write, ...]
    """Writes before the lease expired or STOP arrived."""
    after: tuple[Write, ...]
    """Writes after it: the release, and for STOP the explicit stop."""
    ended_ms: int
    profile_key: str
    """The key of the controller's profile, which names its frozen vectors."""
    pulse_count: int
    """The entry's configured pulse count, which a finite move would send."""


async def run_lease(
    controller: Any,
    recorder: Any,
    clock: Any,
    move: Callable[[Any], Awaitable[None]],
    *,
    end_after_s: float,
    end: End,
    drain_s: float,
    leased: bool = True,
    pulse_ceiling_ms: int | None = None,
    lease_s: float = 1,
    renew_after_s: float = 0,
    require_active: bool = False,
    action: str = "up",
    resource: str = "motor:back",
    stop: Callable[[Any], Awaitable[None]] | None = None,
    cancel_only: bool = False,
) -> tuple[float, int]:
    """Drive a lease on an open session. Return end time and the release boundary."""
    coordinator = controller._coordinator
    cancel = coordinator.cancel_command
    cancel.clear()
    context = CommandContext(
        scheduler_token=coordinator.command_scheduler.token,
        cancel_event=cancel,
        admitted_stop_epoch=coordinator.command_scheduler.stop_epoch,
        intent_id="lease",
        kind=CommandKind.HOLD if leased else CommandKind.COMMAND,
        group_id=None,
        resources=frozenset({resource}),
        lease=HoldLease(owner="card", generation=1, action=action, duration_s=lease_s)
        if leased
        else None,
    )
    if renew_after_s:
        if not leased or not 0 < renew_after_s < min(lease_s, end_after_s):
            raise ValueError("lease must still be active when renewed")
        if end == "expire" and abs(lease_s + renew_after_s - end_after_s) > 1e-6:
            raise ValueError("expiry must follow the renewed deadline")
    if leased:
        # The scheduler binds the initial deadline before the operation runs.
        context.hold_deadline = asyncio.get_running_loop().time() + lease_s
    if pulse_ceiling_ms is not None:
        _count, delay_ms = controller.motor_pulse_settings()
        context.pulse_delay_ms = delay_ms
        context.pulse_count = controller.timed_move_repeat_count(
            pulse_ceiling_ms, delay_ms
        )
        # The real coordinator reads these from the command context.
        coordinator.motor_pulse_count = context.pulse_count
        coordinator.motor_pulse_delay_ms = delay_ms
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        task = asyncio.ensure_future(move(controller))
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    if renew_after_s:
        # The scheduler updates the same live command context on renewal.
        await asyncio.sleep(renew_after_s)
        context.hold_deadline = asyncio.get_running_loop().time() + lease_s
    done, _ = await asyncio.wait({task}, timeout=end_after_s - renew_after_s)
    if require_active and done:
        await task
        # A controller can stop itself at the renewed deadline on the same
        # virtual tick as the timeout. A STOP must still preempt a live task.
        if not (
            end == "expire"
            and renew_after_s
            and asyncio.get_running_loop().time() == context.hold_deadline
        ):
            raise RuntimeError("held operation finished before the lease ended")
    ended = clock.elapsed
    split = len(recorder.events)
    if end == "expire":
        # The scheduler's expiry: the cancel event alone.
        context.cancel_reason = CommandOutcome.EXPIRED
        cancel.set()
        try:
            await asyncio.wait_for(task, 10)
        except asyncio.CancelledError:
            # A controller may raise on its cancel event, as the
            # scheduler accepts; only a real cancellation propagates.
            if not task.cancelled():
                raise
    else:
        if not cancel_only:
            coordinator.command_scheduler.stop_epoch += 1
        context.cancel_reason = CommandOutcome.STOPPED
        cancel.set()
        task.cancel()
        # Only cancellation is expected. A failed write or cleanup must
        # fail the probe, including when this route has no STOP callback.
        try:
            await asyncio.wait({task})
            if not task.cancelled():
                task.result()
        finally:
            if not cancel_only:
                await _admitted_stop(controller, context, stop, preempted=not done)
    # Let delayed release frames go out.
    await asyncio.sleep(drain_s)
    return ended, split


async def _admitted_stop(
    controller: Any,
    owner: CommandContext,
    stop: Callable[[Any], Awaitable[None]] | None,
    *,
    preempted: bool,
) -> None:
    """Let STOP see any release proof recorded by the interrupted operation."""
    context = CommandContext(
        scheduler_token=owner.scheduler_token,
        cancel_event=asyncio.Event(),
        admitted_stop_epoch=controller._coordinator.command_scheduler.stop_epoch,
        intent_id="stop",
        kind=CommandKind.STOP,
        group_id=None,
        resources=owner.resources if stop is not None else ALL_COMMAND_RESOURCES,
        preempted_contexts=(owner,) if preempted else (),
    )
    with _CURRENT_COMMAND_CONTEXT.set(context):
        if stop is not None:
            await stop(controller)
        else:
            await controller.stop_all()


async def leased_hold(
    scenario_id: str,
    move: Callable[[Any], Awaitable[None]],
    *,
    end_after_s: float,
    end: End,
    leased: bool = True,
    entry_data: Mapping[str, Any] | None = None,
    variant: str | None = None,
    timed_move: bool = False,
) -> HeldWire:
    """Hold ``move`` on scenario ``scenario_id`` and end it after ``end_after_s``.

    ``entry_data`` and ``variant`` reach a route the snapshot has no scenario
    for, on that scenario's GATT layout. ``timed_move`` gives the command the
    pulse plan a leased ``timed_move`` gives it: repeats at the controller's
    own interval for the whole hold ceiling.
    """
    from freezegun import freeze_time

    tool = _tool()
    scenario, layout = wire_inputs.case(scenario_id)
    if entry_data or variant:
        scenario = replace(
            scenario,
            entry_data={**scenario.entry_data, **(entry_data or {})},
            protocol_variant=variant or scenario.protocol_variant,
            layout_id=scenario.layout_id or scenario.id,
        )
    baseline = asyncio.all_tasks()
    try:
        with freeze_time(tool.FROZEN_NOW, real_asyncio=True) as frozen:
            clock = tool.FakeClock(frozen)
            recorder = tool.Recorder(clock)
            with tool.deterministic_process_state(
                scenario.bcrypt_salt, memory_store=scenario.environment.get("memory_store", False)
            ), tool.virtual_time(clock):
                scenario, client = tool.capture_client(scenario, recorder, layout)
                controller = await tool._build(scenario, client)
                await tool._connect(controller, recorder, clock)
                recorder.events.clear()
                clock.begin_phase()
                # STOP interrupts a live lease. A zero-length probe only inspects setup.
                lease_s = end_after_s if end == "expire" and end_after_s else end_after_s + 1
                ended, split = await run_lease(
                    controller, recorder, clock, move, end_after_s=end_after_s,
                    end=end, leased=leased, lease_s=lease_s,
                    pulse_ceiling_ms=HOLD_CEILING_MS if timed_move else None,
                    drain_s=tool.DRAIN_WINDOW_S,
                )
                coordinator = controller._coordinator
                pulse_count = coordinator.motor_pulse_count
                profile_key = getattr(getattr(controller, "profile", None), "key", "")
                events = [
                    (index, Write(round(at * 1000), data))
                    for index, (at, _uuid, kind, data) in enumerate(recorder.events)
                    if kind not in ("notify", "unnotify", "read", "pair")
                ]
    finally:
        strays = [t for t in asyncio.all_tasks() if t not in baseline and t is not asyncio.current_task()]
        for stray in strays:
            stray.cancel()
        await asyncio.gather(*strays, return_exceptions=True)
    return HeldWire(
        held=tuple(write for index, write in events if index < split),
        after=tuple(write for index, write in events if index >= split),
        ended_ms=round(ended * 1000),
        profile_key=profile_key,
        pulse_count=pulse_count,
    )


def intervals(writes: tuple[Write, ...]) -> set[int]:
    """Distinct gaps between consecutive writes, in virtual milliseconds."""
    return {b.at_ms - a.at_ms for a, b in zip(writes, writes[1:], strict=False)}
