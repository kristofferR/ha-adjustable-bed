"""No movement frame goes out once its hold has ended."""

import asyncio

import pytest

from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    CommandKind,
    HoldLease,
)
from tests.test_lost_release import connected_bed, on_write, runs


@pytest.mark.parametrize("scenario_id", ["svane", "svane:svane_remote_jmc"])
async def test_a_hold_that_ends_while_a_read_has_the_link(scenario_id: str) -> None:
    """The next refresh is already waiting for the link when the lease runs out."""
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        sent: list[bytes] = []
        on_write(client, sent.append)
        handle = await scheduler.enqueue(
            CommandIntent(
                runs(controller, scheduler, lambda ctrl: ctrl.hold_control("head_up", 5000)),
                kind=CommandKind.HOLD,
                lease=HoldLease("card", 1, "head_up", 1),
            )
        )
        await asyncio.sleep(0.55)
        movement = set(sent)
        assert len(movement) == 1
        async with controller.ble_lock:
            sent.clear()
            await asyncio.sleep(0.6)
        await handle.future
        assert sent
        assert not movement & set(sent)


@pytest.mark.parametrize("scenario_id", ["svane", "svane:svane_remote_jmc"])
async def test_a_timed_hold_that_runs_out_while_a_read_has_the_link(scenario_id: str) -> None:
    async with connected_bed(scenario_id) as (controller, client, _scheduler):
        sent: list[bytes] = []
        on_write(client, sent.append)
        hold = asyncio.create_task(controller.hold_control("head_up", 1000))
        await asyncio.sleep(0.55)
        movement = set(sent)
        async with controller.ble_lock:
            sent.clear()
            await asyncio.sleep(0.6)
        await hold
        assert sent
        assert not movement & set(sent)


@pytest.mark.parametrize("scenario_id", ["svane", "svane:svane_remote_jmc"])
async def test_an_axis_let_go_while_its_first_frame_waits_never_starts(scenario_id: str) -> None:
    async with connected_bed(scenario_id) as (controller, client, _scheduler):
        sent: list[bytes] = []
        on_write(client, sent.append)
        await controller.hold_control("head_up", 300)
        movement = sent[0]
        sent.clear()
        async with controller.ble_lock:
            hold = asyncio.create_task(controller.hold_control("head_up", 1000))
            await asyncio.sleep(0.1)
            controller.request_svane_axis_release("head")
        await hold
        assert movement not in sent


@pytest.mark.parametrize("scenario_id", ["svane", "svane:svane_remote_jmc"])
async def test_letting_go_of_the_head_does_not_hold_back_the_feet(scenario_id: str) -> None:
    async with connected_bed(scenario_id) as (controller, client, _scheduler):
        sent: list[bytes] = []
        on_write(client, sent.append)
        await controller.hold_control("feet_up", 300)
        movement = next(frame for frame in sent if any(frame))
        sent.clear()
        hold = asyncio.create_task(controller.hold_control("feet_up", 190))
        async with controller.ble_lock:
            await asyncio.sleep(0.15)
            controller.request_svane_axis_release("head")
        await hold
        assert movement in sent


@pytest.mark.parametrize("control", ["head_up", "feet_up"])
@pytest.mark.parametrize("scenario_id", ["svane", "svane:svane_remote_jmc"])
async def test_a_hold_that_never_got_the_link_is_no_success(scenario_id: str, control: str) -> None:
    async with connected_bed(scenario_id) as (controller, _client, _scheduler):
        async with controller.ble_lock:
            hold = asyncio.create_task(controller.hold_control(control, 300))
            await asyncio.sleep(0.5)
        with pytest.raises(ValueError, match="Hold ended before"):
            await hold


async def test_feet_let_go_during_the_heads_release_are_no_failure() -> None:
    async with connected_bed("svane") as (controller, client, _scheduler):
        seen = False

        def release_feet(frame: bytes) -> None:
            nonlocal seen
            if not any(frame) and not seen:
                seen = True  # The head's own STOP, after the hold ran out.
                controller.request_svane_axis_release("feet")

        on_write(client, release_feet)
        hold = asyncio.create_task(controller.hold_control("head_up_feet_up", 190))
        await asyncio.sleep(0.05)
        async with controller.ble_lock:
            await asyncio.sleep(0.07)  # The feet's first frame waits until the time is up.
            controller.request_svane_axis_release("head")
            await asyncio.sleep(0.15)
        await hold
        assert seen
