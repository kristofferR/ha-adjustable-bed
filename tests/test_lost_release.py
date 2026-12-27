"""A movement whose release never reached the bed must not look finished or stopped.

Nothing has told the bed to stop then, so the caller has to hear about it.
"""

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from bleak.exc import BleakError
from freezegun import freeze_time

from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    CommandKind,
    CommandOutcome,
    DeviceCommandScheduler,
    HoldLease,
    StreamMember,
    current_command_context,
    note_write_not_counted,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import (
    BedCommandTimedOutError,
    BedNotConnectedError,
)
from custom_components.adjustable_bed.position_estimate import (
    invalidate_on_command,
    track_held_control,
    track_motor_command,
)
from scripts import wire_inputs, wire_snapshot
from tests.error_helpers import raises_key

# Their controllers skip the release once the link it belongs to is gone.
SKIP_ON_LOST_LINK = ("alya", "banville", "cheerssleep", "enso2", "posh_lavish")
# One per way a controller ends a cancelled hold and its release.
CANCELLED = (
    "adjustable_lumbar",
    "easyctrl",
    "ergobq",
    "keeson:okin_seating",
    "limoss",
    "limoss_remote",
    "majestichome",
    "okimiki",
    "sleepys_elite_app",
    "vibradorm_app",
)


@asynccontextmanager
async def connected_bed(scenario_id: str) -> AsyncGenerator[tuple]:
    scenario, layout = wire_inputs.case(scenario_id)
    with freeze_time(wire_snapshot.FROZEN_NOW, real_asyncio=True) as frozen:
        clock = wire_snapshot.FakeClock(frozen)
        recorder = wire_snapshot.Recorder(clock)
        with (
            wire_snapshot.deterministic_process_state(scenario.bcrypt_salt, memory_store=False),
            wire_snapshot.virtual_time(clock),
        ):
            running = set(asyncio.all_tasks())
            scenario, client = wire_snapshot.capture_client(scenario, recorder, layout)
            controller = await wire_snapshot._build(scenario, client)
            await wire_snapshot._connect(controller, recorder, clock)
            await asyncio.sleep(1)
            scheduler = DeviceCommandScheduler("bed")
            try:
                yield controller, client, scheduler
            finally:
                await scheduler.async_shutdown()
                await wire_snapshot._cancel_strays(running)


def on_write(client, before: Callable[[bytes], None]) -> None:
    deliver = client.write_gatt_char

    async def write(char, data, response=None):
        before(bytes(data))
        await deliver(char, data, response)

    client.write_gatt_char = write


def runs(controller, scheduler, movement: Callable[..., Awaitable[None]]):
    """Run ``movement`` as the coordinator does, including how it cancels one."""

    async def operation(context) -> None:
        controller._coordinator.cancel_command = context.cancel_event
        await AdjustableBedCoordinator._async_wait_for_controller_operation(
            SimpleNamespace(_command_scheduler=scheduler),
            asyncio.create_task(movement(controller)),
            cancel_event=context.cancel_event,
            operation_name="movement",
            raise_on_cancel=False,
        )

    return operation


async def _stop_frame(_context) -> None:
    """A STOP that reached the bed with a frame of its own."""
    note_write_not_counted()


def hold_action(control, command):
    return track_held_control(None, control, command)


def motor(_control, command):
    return track_motor_command(None, "back", "up", command)


def held_button(_control, command):
    return invalidate_on_command(None, command, held=True)


async def hold(
    scenario_id: str, wrap=hold_action, *, drop: int | None = None
) -> tuple[list[bytes], BaseException | None]:
    """Hold a control for 0.4 s; the link drops as soon as ``drop`` frames are out."""
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        control = controller.held_control_options[0]
        sent: list[bytes] = []
        deliver = client.write_gatt_char

        async def write(char, data, response=None) -> None:
            sent.append(bytes(data))
            last = len(sent) == drop
            await deliver(char, data, response)
            if last:
                asyncio.get_running_loop().call_soon(setattr, client, "is_connected", False)

        client.write_gatt_char = write
        movement = wrap(control, lambda ctrl: ctrl.hold_control(control, 400))
        handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
        await asyncio.wait((handle.future,))
        return sent, handle.future.exception()


async def movement_frames(scenario_id: str) -> int:
    """How many movement frames an undisturbed hold writes before its release."""
    sent, error = await hold(scenario_id)
    assert error is None
    count = next(i for i, frame in enumerate(sent) if frame != sent[0])
    assert count
    return count


@pytest.mark.parametrize("scenario_id", SKIP_ON_LOST_LINK)
async def test_a_hold_whose_link_drops_before_its_release_fails(scenario_id: str) -> None:
    count = await movement_frames(scenario_id)
    sent, error = await hold(scenario_id, drop=count)
    assert len(sent) == count
    assert isinstance(error, BedNotConnectedError)
    assert error.translation_key == "bed_lost_during_movement"


@pytest.mark.parametrize("scenario_id", ["ar_connect", "hilding_anders", "richmat_thomas"])
async def test_stop_sends_a_release_that_failed(scenario_id: str) -> None:
    """These have no free-standing Stop frame, so theirs only sends an owed release."""
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        sent: list[bytes] = []
        failing = True

        def fail(data: bytes) -> None:
            sent.append(data)
            if failing and data != sent[0]:
                raise BleakError("lost")

        on_write(client, fail)
        movement = motor(None, lambda ctrl: ctrl.motor_control_specs[0].open_fn(ctrl))
        handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
        await asyncio.wait((handle.future,))
        assert isinstance(handle.future.exception(), BleakError)
        release = sent[-1]
        failing = False
        sent.clear()
        await controller.stop_all()
        assert sent and set(sent) == {release}
        sent.clear()
        await controller.stop_all()
        assert not sent


async def test_a_link_lost_before_the_first_movement_frame_is_reported() -> None:
    """This remote sends a mode key first; the bed never got the movement itself."""
    sent, error = await hold("zero_g:02", drop=1)
    assert len(sent) == 1
    assert isinstance(error, BedNotConnectedError)


def first_hold(controller, control: str | None):
    """Hold ``control``, or move the first motor."""
    if control is None:
        return motor(None, lambda ctrl: ctrl.motor_control_specs[0].open_fn(ctrl))
    controller._massage_on = True  # Starcode refuses a wave key without massage.
    return hold_action(control, lambda ctrl: ctrl.hold_control(control, 5000))


async def replace_hold(
    controller, client, scheduler, movement, *, fault: Callable[[], Awaitable[object]] | None = None
) -> SimpleNamespace:
    """Start another command just after the bed answered the hold's first frame.

    Each answer takes 30 ms. ``fault`` runs in place of the answers after the first.
    """
    result = SimpleNamespace(sent=[], answered=[])
    moving = asyncio.Event()
    deliver = client.write_gatt_char

    async def write(char, data, response=None) -> None:
        result.sent.append(bytes(data))
        await deliver(char, data, response)
        await asyncio.sleep(0.03)
        if fault is not None and moving.is_set():
            await fault()
        result.answered.append(bytes(data))
        moving.set()

    async def another_command(_context) -> None:
        """Replaces the hold, as the light button does."""

    client.write_gatt_char = write
    handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
    await moving.wait()
    await asyncio.sleep(0.005)
    started = asyncio.get_running_loop().time()
    other = await scheduler.enqueue(CommandIntent(another_command))
    await asyncio.wait_for(asyncio.wait((other.future,)), 5)
    result.waited = asyncio.get_running_loop().time() - started
    await asyncio.wait((handle.future,))
    result.error = handle.future.exception()
    return result


# Their controllers end a hold on the cancel event, so the cancellation meets the release.
@pytest.mark.parametrize(
    ("scenario_id", "control"),
    [
        ("doublesleep", None),
        ("ergomotion_4", "c049"),
        ("furnimove:dot:90167", None),
        ("komfyd", None),
        ("motion_bed", None),
        ("octo", None),
        ("okin_motionbed", None),
        ("qplus_app", None),
        ("rize:remedy_pro", None),
        ("serta_mp_remote", None),
        ("starcode_abm5_4", None),
        ("starcode_abm5_4:box25", "wave_up"),
    ],
)
async def test_a_replaced_hold_finishes_the_release_it_started(
    scenario_id: str, control: str | None
) -> None:
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        movement = first_hold(controller, control)
        result = await replace_hold(controller, client, scheduler, movement)
        assert result.answered[-1] != result.answered[0]
        assert result.error is None


async def test_emmas_remote_repeats_a_release_key_that_failed() -> None:
    async with connected_bed("emmas_remote") as (controller, client, scheduler):
        movement = first_hold(controller, None)
        result = await replace_hold(controller, client, scheduler, movement, fault=_write_fails)
        assert [frame.hex() for frame in result.sent[-2:]] == ["e5fe160000000006"] * 2


async def test_a_replaced_emmas_remote_hold_sends_both_of_its_zero_keys() -> None:
    async with connected_bed("emmas_remote") as (controller, client, scheduler):
        movement = first_hold(controller, None)
        result = await replace_hold(controller, client, scheduler, movement)
        assert [frame.hex() for frame in result.answered[-2:]] == ["e5fe160000000006"] * 2
        assert result.error is None


async def _never_answers() -> None:
    await asyncio.Event().wait()


async def _write_fails() -> None:
    raise BleakError("lost")


# Starcode asks for the massage state after this release.
@pytest.mark.parametrize(
    ("scenario_id", "control"), [("qplus_app", None), ("starcode_abm5_4:box25", "wave_up")]
)
@pytest.mark.parametrize(
    ("fault", "expected"),
    [(_never_answers, BedCommandTimedOutError), (_write_fails, BleakError)],
)
async def test_a_replaced_hold_reports_its_lost_release_and_sends_nothing_more(
    scenario_id: str, control: str | None, fault, expected: type[Exception]
) -> None:
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        movement = first_hold(controller, control)
        result = await replace_hold(controller, client, scheduler, movement, fault=fault)
        assert len(result.sent) == 2
        assert result.waited < 1
        assert isinstance(result.error, expected)


@pytest.mark.parametrize("wrap", [motor, held_button])
async def test_every_way_to_hold_reports_it(wrap) -> None:
    _sent, error = await hold("cheerssleep", wrap, drop=await movement_frames("cheerssleep"))
    assert isinstance(error, BedNotConnectedError)


@pytest.mark.parametrize("frames", [1, 2])
async def test_relax_motion_reports_a_link_lost_before_or_during_a_movement(frames: int) -> None:
    """Its first frame ends the previous movement; the second one starts this one."""
    async with connected_bed("relax_motion") as (controller, client, scheduler):
        sent: list[bytes] = []

        def drop() -> None:
            client.is_connected = False
            controller.on_disconnect()

        def record(frame: bytes) -> None:
            sent.append(frame)
            if len(sent) == frames:
                asyncio.get_running_loop().call_later(0.01, drop)

        on_write(client, record)
        movement = track_motor_command(None, "back", "up", controller.motor_control_specs[0].open_fn)
        handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
        await asyncio.wait((handle.future,))
        assert len(sent) == frames
        with raises_key("relax_motion_session"):
            handle.future.result()


# One per way a controller accounts for its release frame.
@pytest.mark.parametrize("scenario_id", ["cheerssleep", "auping", "banville", "smartbed", "superior_sleep"])
async def test_a_link_that_drops_after_the_release_is_no_failure(scenario_id: str) -> None:
    complete, error = await hold(scenario_id)
    assert error is None
    sent, error = await hold(scenario_id, drop=len(complete))
    assert sent == complete
    assert error is None


async def test_a_link_lost_between_repeats_keeps_the_first_write_error() -> None:
    async with connected_bed("motosleep") as (controller, client, _scheduler):

        def lose(_frame: bytes) -> None:
            asyncio.get_running_loop().call_soon(setattr, client, "is_connected", False)
            raise BleakError("first write lost")

        on_write(client, lose)
        with pytest.raises(BleakError, match="first write lost"):
            await controller.stop_all()


async def test_a_merged_stream_reports_a_link_lost_before_its_release() -> None:
    async with connected_bed("dandy_home") as (controller, client, scheduler):

        async def run(body) -> None:
            context = current_command_context()
            assert context is not None
            controller._coordinator.cancel_command = context.cancel_event
            await body(controller)

        def lose_link(_frame: bytes) -> None:
            asyncio.get_running_loop().call_later(0.01, setattr, client, "is_connected", False)

        on_write(client, lose_link)
        member = StreamMember(
            "back", "motor:back", "up", deadline=asyncio.get_running_loop().time() + 0.05
        )
        with pytest.raises(BedNotConnectedError):
            await scheduler.execute_stream_member(member, {"motor:back", "motor:legs"}, run)


async def test_a_stop_for_the_other_side_does_not_hide_a_lost_release() -> None:
    """On a one-link pair, the right side's Stop sends nothing for the left side's motor."""
    async with connected_bed("ergobq") as (controller, client, scheduler):
        let_go = False

        def lose_release(_frame: bytes) -> None:
            if let_go:
                raise BleakError("lost")

        on_write(client, lose_release)
        control = controller.held_control_options[0]
        movement = hold_action(control, lambda ctrl: ctrl.hold_control(control, 5000))
        handle = await scheduler.enqueue(
            CommandIntent(
                runs(controller, scheduler, movement),
                resources=frozenset({"left:motor:back"}),
                kind=CommandKind.HOLD,
                lease=HoldLease("card", 1, control, 5),
            )
        )
        await asyncio.sleep(0.65)
        await scheduler.admit_stop(_stop_frame, ("right:*",))
        assert not handle.future.done()
        let_go = True
        with pytest.raises(BleakError):
            await scheduler.async_release_hold("card", 1)


async def test_a_hold_that_a_disconnect_ends_before_it_began_is_reported() -> None:
    async with connected_bed("ai_bed") as (controller, client, scheduler):

        def lose_link(_frame: bytes) -> None:
            client.is_connected = False
            asyncio.get_running_loop().call_soon(scheduler.end_holds, CommandOutcome.DISCONNECTED)

        on_write(client, lose_link)
        control = controller.held_control_options[0]
        movement = hold_action(control, lambda ctrl: ctrl.hold_control(control, 5000))
        handle = await scheduler.enqueue(
            CommandIntent(
                runs(controller, scheduler, movement),
                kind=CommandKind.HOLD,
                lease=HoldLease("card", 1, control, 5),
            )
        )
        await asyncio.wait((handle.future,))
        assert isinstance(handle.future.exception(), BedNotConnectedError)


@pytest.mark.parametrize("fault", ["link", "write"])
async def test_a_stop_without_frames_of_its_own_reports_the_lost_release(fault: str) -> None:
    """AI Bed's Stop only ends the hold, whose own release is all the bed gets."""
    async with connected_bed("ai_bed") as (controller, client, scheduler):
        control = controller.held_control_options[0]
        movement = hold_action(control, lambda ctrl: ctrl.hold_control(control, 5000))
        handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))

        async def stop(_context) -> None:
            await asyncio.wait((handle.future,))
            await controller.stop_all()

        def lose_release(_frame: bytes) -> None:
            raise BleakError("lost")

        await asyncio.sleep(1)
        if fault == "link":
            client.is_connected = False
        else:
            on_write(client, lose_release)
        with pytest.raises((BedNotConnectedError, BleakError)):
            await scheduler.admit_stop(stop)
        handle.future.exception()


async def test_a_stop_that_arrives_as_a_lost_hold_settles_reports_it() -> None:
    """The hold ran its time, but its release was skipped on the lost link."""
    async with connected_bed("cheerssleep") as (controller, client, scheduler):
        control = controller.held_control_options[0]
        settling = asyncio.Event()

        async def movement(ctrl) -> None:
            await ctrl.hold_control(control, 400)
            settling.set()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.sleep(0.1)

        handle = await scheduler.enqueue(
            CommandIntent(runs(controller, scheduler, hold_action(control, movement)))
        )

        async def stop(_context) -> None:
            await asyncio.wait((handle.future,))

        await asyncio.sleep(0.2)
        client.is_connected = False
        await settling.wait()
        with pytest.raises(BedNotConnectedError):
            await scheduler.admit_stop(stop)


async def test_a_link_lost_before_anything_was_sent_is_reported() -> None:
    async with connected_bed("ai_bed") as (controller, client, scheduler):
        control = controller.held_control_options[0]

        movement = hold_action(control, lambda ctrl: ctrl.hold_control(control, 400))
        async with controller.ble_lock:
            handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
            await asyncio.sleep(0.1)  # Its first frame waits for the link.
            client.is_connected = False
        await asyncio.wait((handle.future,))
        assert isinstance(handle.future.exception(), BedNotConnectedError)


async def test_a_disconnect_does_not_hide_a_lost_release() -> None:
    """Disconnecting ends the movement like Stop does, but sends no Stop of its own."""
    async with connected_bed("ergobq") as (controller, client, scheduler):
        ending = False

        def lose_release(_frame: bytes) -> None:
            if ending:
                raise BleakError("lost")

        on_write(client, lose_release)
        control = controller.held_control_options[0]
        movement = hold_action(control, lambda ctrl: ctrl.hold_control(control, 5000))
        handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
        await asyncio.sleep(0.65)
        ending = True
        scheduler.finish_stop(scheduler.request_stop())
        await asyncio.wait((handle.future,))
        assert isinstance(handle.future.exception(), BleakError)


@pytest.mark.parametrize(
    ("scenario_id", "stop"), [*((bed, False) for bed in CANCELLED), ("ergobq", True)]
)
async def test_letting_go_reports_a_release_that_was_lost(scenario_id: str, stop: bool) -> None:
    """Letting go of a hold sends no STOP of its own. Pressing Stop does, and reports that one."""
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        let_go = False

        def lose_release(_frame: bytes) -> None:
            if let_go:
                raise BleakError("lost")

        on_write(client, lose_release)
        if controller.execution.hold is None:
            movement = track_motor_command(
                None, "back", "up", controller.motor_control_specs[0].open_fn
            )
            intent = CommandIntent(runs(controller, scheduler, movement))
        else:
            control = controller.held_control_options[0]
            movement = hold_action(control, lambda ctrl: ctrl.hold_control(control, 5000))
            intent = CommandIntent(
                runs(controller, scheduler, movement),
                kind=CommandKind.HOLD,
                lease=HoldLease("card", 1, control, 5),
            )
        handle = await scheduler.enqueue(intent)
        await asyncio.sleep(0.65)
        assert not handle.future.done()
        let_go = True
        if stop:
            await scheduler.admit_stop(_stop_frame)
        elif intent.lease is None:
            scheduler.request_cancel()
        else:
            with pytest.raises(BleakError):
                await scheduler.async_release_hold("card", 1)
        await asyncio.wait((handle.future,))
        assert isinstance(handle.future.exception(), BleakError) is not stop


@pytest.mark.parametrize(
    ("scenario_id", "release"),
    [
        ("dreamotion_smart", "f1f14e020000507e"),
        ("hjbed", "6e01006edd"),
        ("jiecang_app:comfort_motion:standard_2:g1", "f1f14e004e7e"),
        ("logicdata_app", "f1f14e004e7e"),
        ("mlily_remote", "6e01006edd"),
        ("motomotion:SOFA000006AD00H", b"$#000000000000000R\r".hex()),
    ],
)
async def test_a_new_command_does_not_cancel_the_pause_before_a_release(
    scenario_id: str, release: str
) -> None:
    """These wait before their release, and that wait was cancelled together with the movement."""
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        sent: list[str] = []
        on_write(client, lambda frame: sent.append(frame.hex()))
        movement = motor(None, lambda ctrl: ctrl.motor_control_specs[0].open_fn(ctrl))
        handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
        await asyncio.sleep(0.35)
        assert sent and release not in sent
        scheduler.request_cancel()
        cancelled = asyncio.get_running_loop().time()
        await asyncio.wait((handle.future,))
        assert sent[-1] == release
        # The next command, which may be Stop, waits for this.
        assert asyncio.get_running_loop().time() - cancelled <= 0.11


@pytest.mark.parametrize(
    "scenario_id", ["casper_base", "hush_base", "logicdata_app", "starcode_m1x12", "starcode_m5x5"]
)
async def test_a_new_command_in_the_pause_after_a_movement_keeps_its_release(
    scenario_id: str,
) -> None:
    async with connected_bed(scenario_id) as (controller, client, scheduler):
        sent: list[bytes] = []
        on_write(client, sent.append)

        async def move():
            movement = motor(None, lambda ctrl: ctrl.motor_control_specs[0].open_fn(ctrl))
            return await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))

        await asyncio.wait(((await move()).future,))
        release = sent[-1]
        moves = sent.index(release)
        await asyncio.sleep(1)
        sent.clear()
        handle = await move()
        while len(sent) < moves and not handle.future.done():
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.01)
        assert release not in sent
        scheduler.request_cancel()
        await asyncio.wait((handle.future,))
        assert release in sent
