"""What follows a pressed Stop, on the real coordinator and a simulated star or BOX25 bed."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from freezegun import freeze_time
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import services
from custom_components.adjustable_bed.beds.base import CONTROLLER_GESTURE_RELEASE
from custom_components.adjustable_bed.beds.running_position import RunningPosition
from custom_components.adjustable_bed.beds.starcode import accessory_group
from custom_components.adjustable_bed.beds.starcode.m1x12 import StarcodeM1X12Controller
from custom_components.adjustable_bed.button import PairedBedStopButton, _button_entities_for
from custom_components.adjustable_bed.command_scheduler import (
    PAIRED_CLEANUP_STOP,
    current_command_context,
)
from custom_components.adjustable_bed.const import (
    CONF_PAIR_ID,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
    PairedSideProxy,
    SingleAddressPairedCoordinator,
)
from custom_components.adjustable_bed.paired_devices import child_device_info
from scripts import wire_inputs, wire_snapshot
from tests.test_stop_running_position import (
    BOX25_INTERRUPT,
    LIFT_INTERRUPT,
    LONG_HEAD_UP,
    LONG_STOP,
    STAR_INTERRUPT,
    STAR_RESET,
    STAR_STOP,
    WORD_HEAD_UP,
    WORD_STOP,
    flat,
    head_up,
)

pytestmark = pytest.mark.usefixtures("mock_coordinator_connected")


@dataclass
class Live:
    coordinator: AdjustableBedCoordinator
    frames: list[bytes]
    clock: wire_snapshot.FakeClock

    async def sent(self, action: Any) -> list[bytes]:
        """Return the key frames an action sends, without wakes and status queries."""
        self.frames.clear()
        await action
        await asyncio.sleep(2)
        return [frame for frame in self.frames if len(frame) > 4]


@contextlib.asynccontextmanager
async def live(
    hass: HomeAssistant, scenario_id: str, *, maker: bytes = b"okin", **entry_data: Any
) -> AsyncGenerator[Live]:
    scenario, layout = wire_inputs.case(scenario_id)
    with freeze_time(wire_snapshot.FROZEN_NOW, real_asyncio=True) as frozen:
        clock = wire_snapshot.FakeClock(frozen)
        with (
            wire_snapshot.deterministic_process_state(scenario.bcrypt_salt, memory_store=False),
            wire_snapshot.virtual_time(clock),
        ):
            client: Any = wire_snapshot.FakeClient(
                wire_snapshot.Recorder(clock), layout, scenario.replies
            )
            data = {
                **wire_snapshot._entry_data(scenario),
                "address": "AA:BB:CC:DD:EE:FF",
                "bed_type": scenario.bed_type,
                "name": "Bed",
                "connection_mode": "always",
                "protocol_variant": scenario.protocol_variant or "auto",
                **entry_data,
            }
            entry = MockConfigEntry(domain=DOMAIN, unique_id=data["address"], data=data)
            entry.add_to_hass(hass)
            bed = Live(AdjustableBedCoordinator(hass, entry), [], clock)
            read, write = client.read_gatt_char, client.write_gatt_char

            async def reading(char: Any, **kwargs: Any) -> bytes:
                if "00002a29" in str(getattr(char, "uuid", char)).lower():
                    return maker
                try:
                    return bytes(await read(char, **kwargs))
                except ValueError:
                    raise BleakError("not readable") from None

            async def writing(char: Any, frame: bytes, *args: Any, **kwargs: Any) -> None:
                bed.frames.append(bytes(frame))
                await write(char, frame, *args, **kwargs)

            async def connect(*_args: Any, **_kwargs: Any) -> Any:
                client.is_connected = True
                return client

            client.read_gatt_char, client.write_gatt_char = reading, writing
            with patch(
                "custom_components.adjustable_bed.coordinator_connection.establish_connection",
                side_effect=connect,
            ):
                try:
                    assert await bed.coordinator.async_connect()
                    yield bed
                finally:
                    await bed.coordinator.async_shutdown()


# Beds whose pressed Stop ends with the app's interrupt.
BEDS = [
    pytest.param(scenario, options, stop, interrupt, id=name)
    for name, scenario, options, stop, interrupt in (
        ("m5x5", "starcode_m5x5", {"maker": b"star"}, STAR_STOP, STAR_INTERRUPT),
        ("m1x12", "starcode_m1x12", {"maker": b"star"}, STAR_STOP, STAR_INTERRUPT),
        (
            "sleepys-star", "sleepys_box25:box25_star", {"maker": b"star"},
            STAR_STOP, STAR_RESET,
        ),
        ("sleepys-box25", "sleepys_box25:box25_legacy", {}, WORD_STOP, BOX25_INTERRUPT),
        ("elite-star", "sleepys_elite_app:box25_star", {}, STAR_STOP, STAR_RESET),
        (
            "elite-box25", "sleepys_elite_app:box25_star", {"sleepys_elite_selector": "BOX25"},
            WORD_STOP, BOX25_INTERRUPT,
        ),
        (
            "lumbar", "adjustable_lumbar:adjustable_lumbar_star", {"maker": b"STAR"},
            STAR_STOP, STAR_INTERRUPT,
        ),
        ("adjustable", "adjustable_bed:adjustable_bed_star_5a", {}, STAR_STOP, STAR_INTERRUPT),
        ("lift", "star_elevate", {}, STAR_STOP, LIFT_INTERRUPT),
        ("sealy", "sealy_posturematic", {}, STAR_STOP, STAR_INTERRUPT),
        (
            "m1x12-lift", "star_elevate:adjustable_comfort_m1x12", {}, STAR_STOP, LIFT_INTERRUPT,
        ),
    )
]


async def disconnect(bed: AdjustableBedCoordinator) -> None:
    await bed.async_disconnect("intentional", serialize_with_commands=True)


async def poll_then_idle(bed: AdjustableBedCoordinator) -> None:
    with contextlib.suppress(NotImplementedError):
        await bed.async_execute_controller_command(lambda ctrl: ctrl.read_positions())
    await bed.async_disconnect("idle_timeout", serialize_with_commands=True)


async def let_go(bed: AdjustableBedCoordinator) -> None:
    token = CONTROLLER_GESTURE_RELEASE.set(True)
    try:
        await bed.async_stop_command()
    finally:
        CONTROLLER_GESTURE_RELEASE.reset(token)


async def group_cleanup(bed: AdjustableBedCoordinator) -> None:
    await accessory_group._stop([bed], accessory_group._CleanupStopScope(releases_hold=True))


async def cancelled(bed: AdjustableBedCoordinator, movement: Any, after_s: float) -> None:
    """A movement cancelled before its first key still runs its release."""

    async def move(controller: Any) -> None:
        asyncio.get_running_loop().call_later(after_s, bed.cancel_command.set)
        await asyncio.sleep(0)
        await movement(controller)

    await bed.async_execute_controller_command(move)


async def cancelled_move(bed: AdjustableBedCoordinator) -> None:
    await cancelled(bed, head_up, 0.02)


async def cancelled_preset(bed: AdjustableBedCoordinator) -> None:
    await cancelled(bed, flat, 0)


@pytest.mark.parametrize(
    ("scenario", "options", "stop", "interrupt", "after"),
    [
        pytest.param(*bed.values, after, id=f"{bed.id}-{after.__name__}")
        for bed in BEDS
        for after in (
            disconnect, poll_then_idle, let_go, group_cleanup, cancelled_move, cancelled_preset
        )
        # Only the StarCode beds and lifts move in a group.
        if after is not group_cleanup or str(bed.values[0]).startswith("star")
    ],
)
async def test_no_ordinary_stop_follows_the_interrupt(
    hass: HomeAssistant,
    scenario: str,
    options: dict[str, Any],
    stop: bytes,
    interrupt: bytes,
    after: Callable[[AdjustableBedCoordinator], Any],
) -> None:
    """Had the first STOP got lost, that one would start the position that still waits."""
    async with live(hass, scenario, **options) as bed:
        coordinator = bed.coordinator
        await coordinator.async_execute_controller_command(flat)
        stopped = await bed.sent(coordinator.async_stop_command())
        assert (stopped[0], stopped[-1]) == (stop, interrupt)
        sent = await bed.sent(after(coordinator))
        # Some of these movements get their first key out, which then needs its release.
        assert sent[:1] != [stop] or sent[-1] == interrupt
        if coordinator.is_connected:
            # A pressed Stop always goes out, and a later key gets its own release.
            assert (await bed.sent(coordinator.async_stop_command()))[0] == stop
            moved = await bed.sent(coordinator.async_execute_controller_command(head_up))
            assert moved[-1] == stop


@pytest.mark.parametrize("scenario", ["mline", "sinca_comfort", "ultramatic_smart_bed", "smart_sleep"])
async def test_a_stop_whose_tapped_key_never_got_its_release_fails(
    hass: HomeAssistant, scenario: str
) -> None:
    async with live(hass, scenario) as bed:
        await bed.coordinator.async_execute_controller_command(flat)
        client: Any = bed.coordinator.client
        write = client.write_gatt_char

        async def writing(*args: Any, **kwargs: Any) -> None:
            await write(*args, **kwargs)
            if len(bed.frames) == 2:
                asyncio.get_running_loop().call_later(0.02, setattr, client, "is_connected", False)

        client.write_gatt_char = writing
        bed.frames.clear()
        with pytest.raises((BedNotConnectedError, ConnectionError)):
            await bed.coordinator.async_stop_command()
        assert len(bed.frames) == 2 and bed.frames[0] == bed.frames[1]


async def test_a_release_that_sends_nothing_keeps_the_note_of_the_tap(hass: HomeAssistant) -> None:
    """The scheduler blames an interrupted movement's release if a Stop wrote nothing."""
    async with live(hass, "mline") as bed:
        wrote: list[bool] = []

        async def tap_then_nothing(controller: Any) -> None:
            await controller.write_command(bytes.fromhex("05020000000100"))
            await controller._let_go(AsyncMock())
            context = current_command_context()
            assert context is not None
            wrote.append(context.wrote)

        await bed.coordinator.async_execute_controller_command(tap_then_nothing)
        assert wrote == [True]


@pytest.mark.parametrize("scenario", ["starcode_m5x5", "starcode_m1x12"])
async def test_a_disconnect_without_a_stop_keeps_its_release(
    hass: HomeAssistant, scenario: str
) -> None:
    async with live(hass, scenario, maker=b"star") as bed:
        await bed.coordinator.async_execute_controller_command(flat)
        assert await bed.sent(disconnect(bed.coordinator)) == [STAR_STOP]


@pytest.mark.parametrize(
    "action",
    [
        lambda ctrl: ctrl.set_brightness(3),
        lambda ctrl: ctrl.set_massage_timer(10),
        lambda ctrl: (
            ctrl.light_mode(1)
            if isinstance(ctrl, StarcodeM1X12Controller)
            else ctrl.lights_cycle()
        ),
    ],
    ids=["brightness", "massage", "light"],
)
@pytest.mark.parametrize("scenario", ["starcode_m5x5", "starcode_m1x12"])
async def test_only_a_light_or_massage_key_that_went_out_gets_a_release(
    hass: HomeAssistant, scenario: str, action: Any
) -> None:
    async with live(hass, scenario, maker=b"star") as bed:
        await bed.sent(bed.coordinator.async_stop_command())
        assert await bed.sent(cancelled(bed.coordinator, action, 0.02)) == []
        key, *_, release = await bed.sent(bed.coordinator.async_execute_controller_command(action))
        assert key != release == STAR_STOP


async def test_a_stop_during_a_disconnect_opens_a_new_link(hass: HomeAssistant) -> None:
    async with live(hass, "sleeptone:box24") as bed:
        coordinator = bed.coordinator
        client: Any = coordinator.client
        closing, stop_notify = asyncio.Event(), client.stop_notify

        async def close_slowly(*args: Any) -> None:
            closing.set()
            await asyncio.sleep(0.5)
            await stop_notify(*args)

        client.stop_notify = close_slowly
        await coordinator.async_execute_controller_command(flat)
        disconnecting = asyncio.create_task(disconnect(coordinator))
        await closing.wait()
        assert await bed.sent(coordinator.async_stop_command()) == [WORD_HEAD_UP, WORD_STOP]
        await disconnecting


@pytest.mark.parametrize("scenario", ["starcode_m5x5", "starcode_m1x12"])
async def test_the_light_cycle_key_is_no_memory_recall(hass: HomeAssistant, scenario: str) -> None:
    """On a legacy box both are the same bytes."""
    async with live(hass, scenario) as bed:
        coordinator = bed.coordinator
        # Not even while the key goes out: a pair would drop the other side's move.
        seen: list[float | None] = []
        submitted = RunningPosition._frame_submitted

        def frame_submitted(ctrl: RunningPosition, frame: bytes) -> None:
            submitted(ctrl, frame)
            seen.append(coordinator.position_started_at)

        with patch.object(RunningPosition, "_frame_submitted", frame_submitted):
            cycled = await bed.sent(
                coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_cycle())
            )
        assert set(seen) == {None}
        recalled = await bed.sent(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_memory(2))
        )
        assert coordinator.position_started_at is not None
        assert cycled[0] == recalled[0]


@pytest.mark.parametrize("target", [5, 40])
async def test_a_move_to_a_position_ends_with_a_release(hass: HomeAssistant, target: int) -> None:
    """The seek overshoots 40 and reverses. Nobody presses Stop."""
    async with live(hass, "starcode_m5x5", maker=b"star") as bed:
        coordinator = bed.coordinator
        readings = AsyncMock(side_effect=[20.0, 10.0, 5.0] if target == 5 else [20.0, 60.0, 50.0, 40.0])
        with patch.object(coordinator, "_async_read_seek_position", readings):
            sent = await bed.sent(
                coordinator.async_seek_position(
                    "back",
                    target,
                    lambda ctrl: ctrl.move_back_up(),
                    lambda ctrl: ctrl.move_back_down(),
                    lambda ctrl: ctrl.move_back_stop(),
                )
            )
        assert STAR_INTERRUPT not in sent
        assert sent[-1] == STAR_STOP


async def test_a_timed_move_ends_with_a_release(hass: HomeAssistant) -> None:
    async with live(hass, "starcode_m5x5", maker=b"star") as bed:
        coordinator = bed.coordinator
        motor = coordinator.controller.motor_control_specs[0].key
        move, *_ = await services._timed_move_plan(coordinator, coordinator, [], motor, "up", 500)
        sent = await bed.sent(coordinator.async_execute_controller_command(move))
        assert STAR_INTERRUPT not in sent
        assert sent[-1] == STAR_STOP


async def test_a_one_address_pairs_cleanup_only_lets_go(hass: HomeAssistant) -> None:
    """Its STOP runs in the command worker, which here an ordinary command created."""
    async with live(hass, "sleepys_box25:box25_star", maker=b"star", pair_id="pair") as bed:
        pair = SingleAddressPairedCoordinator(hass, bed.coordinator.entry, bed.coordinator)
        side: Any = pair.child_for_side(SIDE_LEFT)
        finish = asyncio.Event()

        async def busy(_controller: Any) -> None:
            await finish.wait()

        async def stop(*, cleanup: bool) -> None:
            finish.clear()
            running = asyncio.create_task(bed.coordinator.async_execute_controller_command(busy))
            await asyncio.sleep(0.1)
            token = PAIRED_CLEANUP_STOP.set({} if cleanup else None)
            stopping = asyncio.create_task(side.async_stop_command(cancel_running=False))
            PAIRED_CLEANUP_STOP.reset(token)
            await asyncio.sleep(0.1)
            finish.set()
            await asyncio.gather(running, stopping)

        assert await bed.sent(stop(cleanup=True)) == [STAR_STOP]
        assert await bed.sent(stop(cleanup=False)) == [STAR_STOP, STAR_INTERRUPT]


E6_HEAD_UP = "e6fe16010000000004"


@pytest.mark.parametrize("after", ["preempted", "closed"])
@pytest.mark.parametrize(
    ("scenario", "tap"),
    [
        ("konfurt", E6_HEAD_UP),
        ("movita", E6_HEAD_UP),
        ("enso", "e5fe160100000005"),
        ("dynasty_base_a", E6_HEAD_UP),
        ("ormatek:okin15:new:ffe", E6_HEAD_UP),
        ("dunlopillo:d1", "e5fe160100000005"),
        ("comfortbase:madrid", E6_HEAD_UP),
        ("jd_jingzao", "04020000000100"),
        ("myisense", "e5fe160100000005"),
        ("mattresspoint", "05020000000100"),
        ("morpheus", "05020000000100"),
        ("sleeptime", "05020000000101"),
        ("suta_intretech:legacy_900i", "0100000040"),
    ],
)
async def test_a_stop_during_or_after_a_recall_presses_a_motor_key(
    hass: HomeAssistant, scenario: str, tap: str, after: str
) -> None:
    """Also when it interrupts the recall itself, and when the link has closed since."""
    async with live(hass, scenario) as bed:
        bed.coordinator.cache_capability_controller()  # As entry setup does.
        key = bytes.fromhex(tap)
        recall = asyncio.create_task(bed.coordinator.async_execute_controller_command(flat))
        if after == "closed":
            await recall
            await disconnect(bed.coordinator)
        else:
            async with asyncio.timeout(5):
                while bed.coordinator.position_started_at is None:
                    await asyncio.sleep(0.01)
        assert key in await bed.sent(bed.coordinator.async_stop_command())
        await recall


@pytest.mark.parametrize("scope", ("all", "motor"))
@pytest.mark.parametrize("replacement_ready", (False, True), ids=("down", "reconnected"))
async def test_admitted_lumbar_stop_does_not_reconnect_to_a_different_table(
    hass: HomeAssistant, scope: str, replacement_ready: bool
) -> None:
    async with live(hass, "adjustable_lumbar:adjustable_lumbar_star", maker=b"STAR") as bed:
        coordinator = bed.coordinator
        client = coordinator.client
        assert client is not None
        bed.frames.clear()

        async with coordinator._command_lock:
            if scope == "all":
                stop = coordinator.admit_stop_command()
            else:
                stop = asyncio.create_task(
                    coordinator.async_stop_motor(lambda ctrl: ctrl.move_lumbar_stop(), "*")
                )
                await asyncio.sleep(0)
            # The next GATT discovery will classify this link as P1.
            client.read_gatt_char = AsyncMock(return_value=b"STAR\x00")
            client.is_connected = False
            if replacement_ready:
                assert await coordinator.async_connect()
                assert coordinator.controller.table == "25_42_02"
                bed.frames.clear()

        with pytest.raises(BedNotConnectedError):
            await stop
        assert bed.frames == []
        assert coordinator.is_connected is replacement_ready


async def test_lumbar_stop_after_handoff_interrupts_the_ongoing_preset(
    hass: HomeAssistant,
) -> None:
    async with live(
        hass, "adjustable_lumbar:adjustable_lumbar_star", maker=b"STAR", connection_mode="release"
    ) as bed:
        coordinator = bed.coordinator
        coordinator.cache_capability_controller()  # As entry setup does.
        await coordinator.async_execute_controller_command(flat)
        await disconnect(coordinator)
        assert not coordinator.is_connected
        assert coordinator.stop_opens_link
        assert await bed.sent(coordinator.async_stop_command()) == [
            STAR_STOP,
            STAR_INTERRUPT,
            STAR_STOP,
            STAR_INTERRUPT,
        ]


async def test_lumbar_cleanup_never_reopens_a_released_link(hass: HomeAssistant) -> None:
    async with live(hass, "adjustable_lumbar:adjustable_lumbar_star", maker=b"STAR") as bed:
        coordinator = bed.coordinator
        await coordinator.async_execute_controller_command(flat)
        await disconnect(coordinator)
        bed.frames.clear()

        with pytest.raises(BedNotConnectedError):
            await let_go(coordinator)

        token = PAIRED_CLEANUP_STOP.set({})
        try:
            with pytest.raises(BedNotConnectedError):
                await coordinator.async_stop_command()
        finally:
            PAIRED_CLEANUP_STOP.reset(token)
        assert bed.frames == []
        assert not coordinator.is_connected


@contextlib.asynccontextmanager
async def _lumbar_pair(
    hass: HomeAssistant, bed: Live, mode: str = PAIR_CONNECTION_MODE_SEQUENTIAL
) -> AsyncGenerator[tuple[PairedBedCoordinator, AsyncMock]]:
    left = bed.coordinator
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "lumbar-pair-stop"})
    entry.add_to_hass(hass)
    right_entry = MockConfigEntry(
        domain=DOMAIN,
        data={**left.entry.data, "address": "AA:BB:CC:DD:EE:77", "name": "Right bed"},
    )
    right_entry.add_to_hass(hass)
    right = AdjustableBedCoordinator(hass, right_entry)
    pair = PairedBedCoordinator(
        hass,
        entry,
        {SIDE_LEFT: left, SIDE_RIGHT: right},
        connection_mode=mode,
    )
    registry = dr.async_get(hass)
    registry.async_get_or_create_from_info(config_entry_id=entry.entry_id, device_info=pair.device_info)
    registry.async_get_or_create_child_from_info(
        config_entry_id=entry.entry_id, device_info=child_device_info(pair, SIDE_LEFT)
    )
    scenario, layout = wire_inputs.case("adjustable_lumbar:adjustable_lumbar_star")
    right_client = wire_snapshot.FakeClient(wire_snapshot.Recorder(bed.clock), layout, scenario.replies)
    right_client.address = right.address
    right_client.read_gatt_char = AsyncMock(return_value=b"STAR")
    right_write = AsyncMock(wraps=right_client.write_gatt_char)
    right_client.write_gatt_char = right_write

    async def connect_right(*_args, **_kwargs):
        if mode == PAIR_CONNECTION_MODE_SEQUENTIAL:
            assert not left.is_connected
        right_client.is_connected = True
        return right_client

    left.cache_capability_controller()
    try:
        with patch.object(right, "_async_establish_connection", side_effect=connect_right):
            yield pair, right_write
    finally:
        await pair.async_shutdown()


async def _pair_lumbar_stop(hass: HomeAssistant, pair: PairedBedCoordinator, scope: str) -> None:
    if scope == "all":
        await PairedBedStopButton(pair).async_press()
        return
    proxy = PairedSideProxy(pair, pair.children[SIDE_LEFT], SIDE_LEFT)
    if scope == "side":
        button = next(
            entity for entity in _button_entities_for(hass, proxy)
            if entity.unique_id == proxy.entity_unique_id("stop")
        )
        await button.async_press()
        return
    cover = next(
        entity for entity in _cover_entities_for(hass, proxy) if entity.entity_description.key == "head"
    )
    with patch.object(cover, "async_write_ha_state"):
        await cover.async_stop_cover()


@pytest.mark.parametrize("scope", ("all", "side", "motor"))
@pytest.mark.parametrize("mode", (PAIR_CONNECTION_MODE_CONCURRENT, PAIR_CONNECTION_MODE_SEQUENTIAL))
async def test_paired_lumbar_stop_binds_before_waiting_for_the_lane(
    hass: HomeAssistant, scope: str, mode: str
) -> None:
    async with live(hass, "adjustable_lumbar:adjustable_lumbar_star", maker=b"STAR") as bed:
        left = bed.coordinator
        async with _lumbar_pair(hass, bed, mode) as (pair, _):
            await left.async_execute_controller_command(flat)
            assert left.position_may_run
            client = left.client
            assert client is not None
            bed.frames.clear()
            async with pair._connection_mode_transition_lock, left._command_lock:
                stop = asyncio.create_task(_pair_lumbar_stop(hass, pair, scope), eager_start=True)
                assert not stop.done()
                client.read_gatt_char = AsyncMock(return_value=b"STAR\x00")
                client.is_connected = False

            with pytest.raises(PairedSideError) as raised:
                await stop
            assert isinstance(raised.value.side_errors[SIDE_LEFT], BedNotConnectedError)
            assert bed.frames == []
            assert not left.is_connected


@pytest.mark.parametrize("scope", ("all", "side", "motor"))
@pytest.mark.parametrize("mode", (PAIR_CONNECTION_MODE_CONCURRENT, PAIR_CONNECTION_MODE_SEQUENTIAL))
async def test_fresh_paired_lumbar_stop_after_link_loss(
    hass: HomeAssistant, scope: str, mode: str
) -> None:
    async with live(
        hass, "adjustable_lumbar:adjustable_lumbar_star", maker=b"STAR", connection_mode="release"
    ) as bed:
        left = bed.coordinator
        async with _lumbar_pair(hass, bed, mode) as (pair, right_write):
            client = left.client
            assert client is not None
            write = client.write_gatt_char
            motion = bytes.fromhex("5A 01 03 10 30 00 A5")

            async def drop_after_move(char, frame, **kwargs):
                await write(char, frame, **kwargs)
                if frame == motion:
                    client.is_connected = False
                    left._on_disconnect(client)

            client.write_gatt_char = drop_after_move
            bed.frames.clear()
            with pytest.raises((BedNotConnectedError, PairedSideError)):
                await pair.async_execute_controller_command(head_up, side=SIDE_LEFT, resource="*")
            assert bed.frames == [motion]
            assert not left.is_connected and not left.position_may_run
            client.write_gatt_char = write

            stop = [STAR_STOP, STAR_INTERRUPT, STAR_STOP, STAR_INTERRUPT]
            assert await bed.sent(_pair_lumbar_stop(hass, pair, scope)) == stop
            right_keys = [call.args[1] for call in right_write.await_args_list if len(call.args[1]) > 4]
            assert right_keys == (stop if scope == "all" else [])
            if mode == PAIR_CONNECTION_MODE_SEQUENTIAL:
                assert not left.is_connected and not pair.children[SIDE_RIGHT].is_connected


@pytest.mark.parametrize("scope", ("all", "motor"))
@pytest.mark.parametrize(
    ("manufacturer", "expected"),
    (
        (b"STAR", [STAR_STOP, STAR_INTERRUPT, STAR_STOP, STAR_INTERRUPT]),
        (b"STAR\x00", [LONG_HEAD_UP, LONG_STOP, LONG_STOP]),
    ),
    ids=("p2", "rebound-p1"),
)
async def test_fresh_paired_lumbar_stop_can_reopen_a_released_preset(
    hass: HomeAssistant, scope: str, manufacturer: bytes, expected: list[bytes]
) -> None:
    async with live(hass, "adjustable_lumbar:adjustable_lumbar_star", maker=b"STAR") as bed:
        left = bed.coordinator
        async with _lumbar_pair(hass, bed) as (pair, _):
            client = left.client
            assert client is not None
            await pair.async_execute_controller_command(flat, side=SIDE_LEFT)
            assert not left.is_connected and left.stop_opens_link
            client.read_gatt_char = AsyncMock(return_value=manufacturer)
            assert await bed.sent(_pair_lumbar_stop(hass, pair, scope)) == expected
            assert not left.is_connected


@pytest.mark.parametrize("scope", ("all", "motor"))
async def test_paired_lumbar_stop_preempts_motion_and_settles_before_sequential_release(
    hass: HomeAssistant, scope: str
) -> None:
    async with live(hass, "adjustable_lumbar:adjustable_lumbar_star", maker=b"STAR") as bed:
        left = bed.coordinator
        async with _lumbar_pair(hass, bed) as (pair, _):
            client = left.client
            assert client is not None
            write = client.write_gatt_char
            moved = asyncio.Event()
            resume = asyncio.Event()
            head = bytes.fromhex("5A 01 03 10 30 00 A5")

            async def blocked_after_head(char, frame, **kwargs):
                await write(char, frame, **kwargs)
                if frame == head:
                    moved.set()
                    await resume.wait()

            client.write_gatt_char = blocked_after_head
            bed.frames.clear()
            move = asyncio.create_task(
                pair.async_execute_controller_command(head_up, side=SIDE_LEFT, resource="*")
            )
            async with asyncio.timeout(2):
                await moved.wait()
            stop = asyncio.create_task(_pair_lumbar_stop(hass, pair, scope), eager_start=True)
            resume.set()
            await asyncio.gather(move, stop)
            assert bed.frames == [
                head,
                STAR_STOP,
                STAR_STOP,
                STAR_STOP,
                STAR_INTERRUPT,
                STAR_STOP,
                STAR_INTERRUPT,
            ]
            assert not left.is_connected
