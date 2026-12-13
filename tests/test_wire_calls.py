"""The call is the plan, including typed arguments and stateful prerequisites."""

from __future__ import annotations

import asyncio
import datetime
import json
from dataclasses import asdict, replace
from types import SimpleNamespace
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


async def test_sonicsleep_alarm_retains_days_without_mutating_the_recorded_call() -> None:
    from custom_components.adjustable_bed.beds.sonicsleep.controller import Request

    controller = SimpleNamespace(execute_request=AsyncMock())
    data = {"operation": "new", "hour": 7, "minute": 15, "days": [1, 3, 5]}
    call = {"service": "sonicsleep.request", "data": data}
    await calls.resolve(controller, call, FakeClock().local_start)(controller)
    controller.execute_request.assert_awaited_once_with(
        Request("new", hour=7, minute=15, days=(1, 3, 5)),
    )
    assert data["days"] == [1, 3, 5]


async def test_hush_request_restores_tuple_fields_without_mutating_the_plan() -> None:
    from custom_components.adjustable_bed.beds.casper_base.protocol import Request

    controller = SimpleNamespace(async_execute_casper_base_request=AsyncMock())
    for request in (
        Request("repeat_alarm", hour=6, minute=45, days=(1, 7), mode="Flat"),
        Request("rgb_color", rgb=(17, 34, 51)),
    ):
        data = json.loads(json.dumps(asdict(request)))
        call = {"service": "hush_base.request", "data": data}
        await calls.resolve(controller, call, FakeClock().local_start)(controller)
        controller.async_execute_casper_base_request.assert_awaited_with(request)
        assert data["days"] == list(request.days) and data["rgb"] == list(request.rgb)


async def test_goodvibe_alarm_binds_local_time_again_for_each_instant() -> None:
    from custom_components.adjustable_bed.beds.goodvibe.services import Request

    controller = SimpleNamespace(async_execute_goodvibe_request=AsyncMock())
    call = {"service": "goodvibe.request", "data": {
        "operation": "repeat", "local_time": [7, 15], "weekdays": {"tuple": [0, 6]}, "enabled": True,
    }}
    original = json.dumps(call)
    for second in (False, True):
        start = FakeClock(second=second).local_start
        await calls.resolve(controller, call, start)(controller)
        controller.async_execute_goodvibe_request.assert_awaited_with(
            Request("repeat", when=start.replace(hour=7, minute=15, second=0, microsecond=0),
                    weekdays=(0, 6), enabled=True),
        )
    assert json.dumps(call) == original


async def test_l2motion_sync_keeps_explicit_confirmation_separate_from_wired() -> None:
    from custom_components.adjustable_bed.beds.bedgear.controller import Request

    controller = SimpleNamespace(configure=AsyncMock())
    for wired, confirm in ((False, True), (True, False)):
        call = {"service": "l2motion.sync_mode", "data": {"wired": wired, "confirm": confirm}}
        await calls.resolve(controller, call, FakeClock().local_start)(controller)
        controller.configure.assert_awaited_with(Request(operation="sync_mode", wired=wired, confirm=confirm))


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


async def test_initial_lease_deadline_is_visible_before_the_first_write() -> None:
    from custom_components.adjustable_bed.command_scheduler import current_command_context
    from tests.hold_lease_wire import run_lease, virtual_clock

    cancel = asyncio.Event()
    coordinator = SimpleNamespace(cancel_command=cancel, command_scheduler=SimpleNamespace(token=object()))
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


async def test_silent_motor_stop_is_recorded_and_runs_after_cancellation() -> None:
    from scripts import wire_snapshot
    from tests.hold_lease_wire import virtual_clock

    cancel = asyncio.Event()
    events = []

    async def move(controller, up, duration_ms):
        try:
            await cancel.wait()
        finally:
            events.append("cancelled")

    async def release(controller):
        assert cancel.is_set()
        events.append("released")

    motor = MotorControlSpec("back", "back", AsyncMock(), AsyncMock(), release, timed_move_fn=move)
    controller = SimpleNamespace(
        execution=ExecutionCapabilities(hold="stream", max_hold_ms=7500),
        held_control_options=(), motor_control_specs=[motor], supports_stop_all=False,
        auto_stops_on_idle=True, stop_all=AsyncMock(),
        _coordinator=SimpleNamespace(cancel_command=cancel, command_scheduler=SimpleNamespace(token=object())),
    )
    expire, stop = calls.leases(controller, None, timed=True).values()
    assert "stop" not in expire and stop["stop"] == calls.cover("back", "stop")
    with virtual_clock() as clock:
        recorder = wire_snapshot.Recorder(clock)
        await wire_snapshot._operation(controller, recorder, clock, json.loads(json.dumps(stop)))(controller)
    assert events == ["cancelled", "released"]
    controller.stop_all.assert_not_called()
