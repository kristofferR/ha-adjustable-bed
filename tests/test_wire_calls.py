"""The call is the plan, including typed arguments and stateful prerequisites."""

from __future__ import annotations

import asyncio
import datetime
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock

import pytest

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.entity_specs import MotorControlSpec
from custom_components.adjustable_bed.codec.ar_connect import Routine
from custom_components.adjustable_bed.execution import ExecutionCapabilities
from scripts import wire_calls as calls
from scripts.wire_snapshot import FakeClock


async def test_typed_arguments_survive_json_and_follow_the_selected_local_clock() -> None:
    utc = FakeClock().local_start
    second = FakeClock(second=True).local_start
    steps = ((255, 0, 0, 0), (0, 255, 0, 0))
    routine = Routine(True, "sleep", 22, 45, 5, weekdays=("Mon", "Thu"))
    request = AlarmRequest(enabled=True, weekdays=(1, 5), reference_time=utc)
    raw = calls.method("apply", steps, routine, request, when=utc.replace(tzinfo=None))
    data = json.loads(json.dumps(calls.encode(raw, utc)))
    controller = SimpleNamespace(apply=AsyncMock())
    await calls.resolve(controller, data, second)(controller)
    controller.apply.assert_awaited_once_with(
        steps, routine, replace(request, reference_time=second), when=second.replace(tzinfo=None)
    )
    assert second.date() != second.astimezone(datetime.UTC).date()
    with pytest.raises(ValueError, match="start of this capture"):
        calls.encode(raw, second)


async def test_alarm_identity_is_read_after_validation_not_when_binding_the_plan() -> None:
    start = FakeClock().local_start
    request = AlarmRequest(enabled=True, reference_time=start)
    data = json.loads(json.dumps(calls.encode(calls.live_alarm(request), start)))
    identity = None

    async def check(arg):
        nonlocal identity
        assert arg == request
        identity = (1, 7)

    controller = SimpleNamespace(
        check_alarm=check, alarm_record_identity=lambda _: identity, configure_alarm=AsyncMock(),
    )
    execute = calls.resolve(controller, data, start)
    assert identity is None
    await execute(controller)
    controller.configure_alarm.assert_awaited_once_with(replace(request, record_identity=(1, 7)))


async def test_timed_stop_keeps_the_spec_key_direction_and_duration() -> None:
    move = AsyncMock()
    controller = SimpleNamespace(motor_control_specs=[SimpleNamespace(key="lift", timed_move_fn=move)])
    stop = calls.stop(calls.timed_move("lift", False, 770), scheduled=True, after_s=0.125)
    assert stop["stop_after_ms"] == 125 and stop["scheduled"]
    await calls.resolve(controller, stop["move"], FakeClock().local_start)(controller)
    move.assert_awaited_once_with(controller, False, 770)


def test_native_lease_keeps_the_motor_ceiling_distinct_from_the_lease_deadline() -> None:
    motor = SimpleNamespace(key="back", timed_move_fn=AsyncMock())
    controller = SimpleNamespace(
        execution=ExecutionCapabilities(hold="stream", max_hold_ms=7500),
        held_control_options=(), motor_control_specs=[motor], supports_stop_all=True,
    )
    expire, stop = calls.leases(controller, None, timed=True).values()
    assert expire["move"] == stop["move"] == calls.timed_move("back", False, 7500)
    assert (expire["ceiling_ms"], expire["end_after_ms"], stop["end_after_ms"]) == (7500, 2000, 1375)
    assert "stop" not in stop
    motor.timed_move_fn = None
    with pytest.raises(ValueError, match="no native timed move"):
        calls.leases(controller, None, timed=True)
    controller.held_control_options = ("head_up", "head_down")
    expire, stop = calls.leases(controller, None, control="head_down").values()
    assert expire["move"] == stop["move"] == calls.method("hold_control", "head_down", 7500)
    with pytest.raises(ValueError, match="invalid renewable control"):
        calls.leases(controller, None, control="legs_down")
    controller.execution = ExecutionCapabilities()
    with pytest.raises(ValueError, match="renewable motor"):
        calls.leases(controller, None, timed=True)


async def test_pulsed_cover_uses_the_recorded_ceiling_and_restores_tap_settings_on_failure() -> None:
    from scripts import wire_snapshot
    from tests.hold_lease_wire import virtual_clock

    scheduler = SimpleNamespace(token=object(), stop_epoch=0)
    coordinator = SimpleNamespace(
        command_scheduler=scheduler, cancel_command=asyncio.Event(), motor_pulse_count=10, motor_pulse_delay_ms=100,
    )

    async def move(ctrl):
        assert (coordinator.motor_pulse_count, coordinator.motor_pulse_delay_ms) == (61, 125)
        raise RuntimeError("write failed")

    motor = MotorControlSpec("back", "back", AsyncMock(), move, AsyncMock())
    controller = SimpleNamespace(
        _coordinator=coordinator, execution=ExecutionCapabilities(hold="stream", max_hold_ms=7500),
        held_control_options=(), motor_control_specs=[motor], motor_pulse_settings=lambda: (10, 125),
        timed_move_repeat_count=lambda duration, delay: duration // delay + 1,
    )
    call = calls.leases(controller, None, pulse=True)["lease:expire"]
    assert call["pulse_lease"] and call["move"] == calls.cover("back", "close")
    controller.execution = ExecutionCapabilities(hold="stream")
    with virtual_clock() as clock:
        run = wire_snapshot._operation(controller, wire_snapshot.Recorder(clock), clock, call)
        with pytest.raises(RuntimeError, match="write failed"):
            await run(controller)
    assert (coordinator.motor_pulse_count, coordinator.motor_pulse_delay_ms) == (10, 100)


async def test_initial_lease_deadline_is_visible_before_the_first_write() -> None:
    from custom_components.adjustable_bed.command_scheduler import current_command_context
    from tests.hold_lease_wire import run_lease, virtual_clock

    cancel = asyncio.Event()
    coordinator = SimpleNamespace(cancel_command=cancel, command_scheduler=SimpleNamespace(token=object(), stop_epoch=0))
    controller = SimpleNamespace(_coordinator=coordinator)

    async def move(_controller: object) -> None:
        context = current_command_context()
        assert context is not None
        assert context.hold_deadline == asyncio.get_running_loop().time() + 2
        await cancel.wait()

    with virtual_clock() as clock:
        await run_lease(
            controller, SimpleNamespace(events=[]), clock, move,
            end_after_s=2, end="expire", lease_s=2, drain_s=0, require_active=True,
        )


@pytest.mark.parametrize(
    ("ending", "duration", "error"),
    [
        ("expire", 2.0, None),
        ("expire", 1.999, "finished before the lease ended"),
        ("stop", 2.0, "finished before the lease ended"),
        ("expire", 2.0, "write failed"),
    ],
)
async def test_self_ending_hold_must_reach_the_renewed_expiry(
    ending: Literal["expire", "stop"],
    duration: float,
    error: str | None,
) -> None:
    from tests.hold_lease_wire import run_lease, virtual_clock

    scheduler = SimpleNamespace(token=object(), stop_epoch=0)
    coordinator = SimpleNamespace(cancel_command=asyncio.Event(), command_scheduler=scheduler)
    controller = SimpleNamespace(_coordinator=coordinator)

    async def move(_controller: object) -> None:
        await asyncio.sleep(duration)
        if error == "write failed":
            raise RuntimeError(error)

    with virtual_clock() as clock:
        probe = run_lease(
            controller,
            SimpleNamespace(events=[]),
            clock,
            move,
            end_after_s=2,
            end=ending,
            lease_s=1.2,
            renew_after_s=0.8,
            drain_s=0,
            require_active=True,
        )
        if error:
            with pytest.raises(RuntimeError, match=error):
                await probe
        else:
            assert await probe == (2.0, 0)


@pytest.mark.parametrize("cancel_only", [False, True])
async def test_failed_lease_cleanup_surfaces_before_returning(cancel_only: bool) -> None:
    from tests.hold_lease_wire import run_lease, virtual_clock

    scheduler = SimpleNamespace(token=object(), stop_epoch=0)
    coordinator = SimpleNamespace(cancel_command=asyncio.Event(), command_scheduler=scheduler)
    controller = SimpleNamespace(_coordinator=coordinator, stop_all=AsyncMock())

    async def move(_controller: object) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            raise RuntimeError("cleanup failed")

    with virtual_clock() as clock, pytest.raises(RuntimeError, match="cleanup failed"):
        await run_lease(
            controller, SimpleNamespace(events=[]), clock, move,
            end_after_s=0.002, end="stop", drain_s=0, leased=False, cancel_only=cancel_only,
        )
    assert controller.stop_all.await_count == (0 if cancel_only else 1)
    assert scheduler.stop_epoch == (0 if cancel_only else 1)


async def test_silent_motor_stop_is_recorded_and_runs_after_cancellation() -> None:
    from custom_components.adjustable_bed.command_scheduler import (
        CommandKind,
        current_command_context,
    )
    from scripts import wire_snapshot
    from tests.hold_lease_wire import virtual_clock

    cancel = asyncio.Event()
    events = []

    scheduler = SimpleNamespace(token=object(), stop_epoch=7)
    owner = None

    async def move(controller, up, duration_ms):
        nonlocal owner
        owner = current_command_context()
        assert owner is not None and owner.admitted_stop_epoch == scheduler.stop_epoch == 7
        try:
            await cancel.wait()
        finally:
            assert scheduler.stop_epoch == 8
            events.append("cancelled")

    async def release(controller):
        context = current_command_context()
        assert context is not None and context.kind is CommandKind.STOP
        assert owner is not None and context.preempted_contexts == (owner,)
        assert context.admitted_stop_epoch == scheduler.stop_epoch == 8
        assert not context.cancel_event.is_set()
        assert cancel.is_set()
        events.append("released")

    motor = MotorControlSpec("back", "back", AsyncMock(), AsyncMock(), release, timed_move_fn=move)
    controller = SimpleNamespace(
        execution=ExecutionCapabilities(hold="stream", max_hold_ms=7500),
        held_control_options=(), motor_control_specs=[motor], supports_stop_all=False,
        auto_stops_on_idle=True, stop_all=AsyncMock(),
        _coordinator=SimpleNamespace(cancel_command=cancel, command_scheduler=scheduler),
    )
    expire, stop = calls.leases(controller, None, timed=True).values()
    assert "stop" not in expire and stop["stop"] == calls.cover("back", "stop")
    with virtual_clock() as clock:
        recorder = wire_snapshot.Recorder(clock)
        await wire_snapshot._operation(controller, recorder, clock, json.loads(json.dumps(stop)))(controller)
    assert events == ["cancelled", "released"]
    controller.stop_all.assert_not_called()
