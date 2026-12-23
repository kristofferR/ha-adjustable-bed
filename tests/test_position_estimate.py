"""Calibrated travel-time estimates and saved positions (#601)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, call

import pytest
from bleak.exc import BleakError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import position_estimate as pe
from custom_components.adjustable_bed.beds.base import BedController
from custom_components.adjustable_bed.beds.entity_specs import ControllerMotorHoldSpec
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.position_estimate import (
    EstimateReason,
    EstimateState,
    MotorEstimate,
)

LEFT = "AA:BB:CC:DD:EE:01"
RIGHT = "AA:BB:CC:DD:EE:02"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(pe, "_clock", clock)
    return clock


def controller(hass: HomeAssistant, address: str, entry_id: str = "entry") -> Any:
    """A controller whose physical coordinator resolves to an estimate."""
    held = ControllerMotorHoldSpec(up_control="back_up", down_control="back_down")
    return SimpleNamespace(
        _coordinator=SimpleNamespace(
            hass=hass, entry=SimpleNamespace(entry_id=entry_id), address=address
        ),
        estimated_position_motor_groups={
            "back": ("back",),
            "legs": ("legs",),
            "back_legs": ("back", "legs"),
            "pillow": (),
        },
        estimated_movement_requires_delivery=False,
        motor_control_specs=(SimpleNamespace(key="back", hold=held),),
        client=SimpleNamespace(is_connected=True),
        requires_disconnected_transport=False,
    )


async def calibrated(
    hass: HomeAssistant,
    beds: tuple[tuple[str, str | None], ...] = ((LEFT, None),),
) -> pe.PositionEstimates:
    manager = await pe.async_setup_position_estimates(hass, "entry", beds)
    for bed in manager.beds.values():
        bed.configure({"back": (20.0, 10.0), "legs": (10.0, 8.0)})
        bed.set_reference()
    return manager


def moving(clock: Clock, seconds: float, error: BaseException | None = None) -> Callable:
    async def command(_controller: object) -> None:
        clock.now += seconds
        if error is not None:
            raise error

    return command


def test_travel_uses_separate_raise_and_lower_times() -> None:
    estimate = MotorEstimate(up_s=20.0, down_s=10.0, percent=0.0, confirmed=True)
    estimate.travel("up", 5.0)
    assert estimate.percent == 25.0
    estimate.travel("down", 1.0)
    assert estimate.percent == 15.0
    estimate.travel("up", 60.0)
    assert estimate.percent == 100.0
    estimate.travel("down", 60.0)
    assert estimate.percent == 0.0
    assert estimate.moves_since_reference == 4


def test_plan_converts_the_distance_with_its_direction_time() -> None:
    estimate = MotorEstimate(up_s=20.0, down_s=10.0, percent=40.0, confirmed=True)
    assert estimate.plan(60.0) == ("up", 4.0)
    assert estimate.plan(10.0) == ("down", 3.0)
    assert estimate.plan(40.0) is None
    assert MotorEstimate(up_s=20.0, down_s=10.0).plan(50.0) is None


def test_states() -> None:
    assert MotorEstimate().state is EstimateState.NOT_CALIBRATED
    assert MotorEstimate(up_s=1.0, down_s=1.0).state is EstimateState.UNKNOWN
    assert MotorEstimate(up_s=1.0, down_s=1.0, percent=5.0).state is EstimateState.UNCONFIRMED
    tracking = MotorEstimate(up_s=1.0, down_s=1.0, percent=5.0, confirmed=True)
    assert tracking.state is EstimateState.TRACKING


async def test_tracked_moves_follow_direction_and_combined_motors(
    hass: HomeAssistant, clock: Clock
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    ctrl = controller(hass, LEFT)

    await pe.track_motor_command(hass, "back", "up", moving(clock, 5.0))(ctrl)
    await pe.track_motor_command(hass, "back_legs", "up", moving(clock, 2.0))(ctrl)
    await pe.track_motor_command(hass, "back", "down", moving(clock, 1.0))(ctrl)

    assert bed.motors["back"].percent == pytest.approx(25.0 + 10.0 - 10.0)
    assert bed.motors["legs"].percent == pytest.approx(20.0)
    assert bed.tracking(["back", "legs"])


@pytest.mark.parametrize("direction_sent", [False, True])
async def test_cancelled_delivery_tracked_move_credits_only_started_travel(
    hass: HomeAssistant, clock: Clock, direction_sent: bool
) -> None:
    from custom_components.adjustable_bed.command_scheduler import (
        _CURRENT_COMMAND_CONTEXT,
        CommandContext,
        CommandKind,
        note_frame_written,
    )

    manager = await calibrated(hass)
    ctrl = controller(hass, LEFT)
    ctrl.estimated_movement_requires_delivery = True
    context = CommandContext(
        object(), asyncio.Event(), 0, "back", CommandKind.COMMAND, None, frozenset({"back"})
    )

    async def move(_controller: BedController) -> None:
        if direction_sent:
            note_frame_written(context.cancel_event)
        clock.now += 2.0
        note_frame_written(asyncio.Event())  # Cleanup STOP does not count.
        raise asyncio.CancelledError

    command = pe.track_motor_command(hass, "back", "up", move)
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        with pytest.raises(asyncio.CancelledError):
            await command(ctrl)
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    back = manager.beds[LEFT].motors["back"]
    assert back.percent == (10.0 if direction_sent else 0.0)
    assert back.state is EstimateState.TRACKING


async def test_a_failed_release_after_a_cancelled_move_is_not_travel(
    hass: HomeAssistant, clock: Clock
) -> None:
    """STOP cancelled the move but the release failed: the stop time measures nothing."""
    manager = await calibrated(hass)
    ctrl = controller(hass, LEFT)

    async def cancelled_move(_controller: object) -> None:
        async with BedController.releasing(ctrl, AsyncMock(side_effect=BleakError("lost"))):
            clock.now += 2.0
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await pe.track_motor_command(hass, "back", "up", cancelled_move)(ctrl)
    back = manager.beds[LEFT].motors["back"]
    assert back.state is EstimateState.UNKNOWN
    assert back.reason is EstimateReason.FAILED_MOVE


async def test_a_failed_release_after_a_finished_move_fails_the_move(
    hass: HomeAssistant, clock: Clock
) -> None:
    manager = await calibrated(hass)
    ctrl = controller(hass, LEFT)

    async def move(_controller: object) -> None:
        async with BedController.releasing(ctrl, AsyncMock(side_effect=BleakError("lost"))):
            clock.now += 2.0

    with pytest.raises(BleakError):
        await pe.track_motor_command(hass, "back", "up", move)(ctrl)
    assert manager.beds[LEFT].motors["back"].state is EstimateState.UNKNOWN


async def test_stop_mid_move_keeps_tracking_at_the_stop_time(
    hass: HomeAssistant, clock: Clock
) -> None:
    manager = await calibrated(hass)
    command = pe.track_motor_command(
        hass, "back", "up", moving(clock, 4.0, asyncio.CancelledError())
    )
    with pytest.raises(asyncio.CancelledError):
        await command(controller(hass, LEFT))
    back = manager.beds[LEFT].motors["back"]
    assert back.state is EstimateState.TRACKING
    assert back.percent == pytest.approx(20.0)


async def test_failed_write_is_never_reported_as_travel(hass: HomeAssistant, clock: Clock) -> None:
    manager = await calibrated(hass)
    command = pe.track_motor_command(hass, "back", "up", moving(clock, 4.0, BleakError("lost")))
    with pytest.raises(BleakError):
        await command(controller(hass, LEFT))
    back = manager.beds[LEFT].motors["back"]
    assert back.state is EstimateState.UNKNOWN
    assert back.reason is EstimateReason.FAILED_MOVE
    # The legs did not move and stay tracking.
    assert manager.beds[LEFT].motors["legs"].state is EstimateState.TRACKING


async def test_connection_loss_mid_move_makes_it_unknown(hass: HomeAssistant, clock: Clock) -> None:
    manager = await calibrated(hass)
    ctrl = controller(hass, LEFT)

    async def dropped(_controller: object) -> None:
        clock.now += 3.0
        pe.notify_connection_lost(ctrl._coordinator)

    await pe.track_motor_command(hass, "back", "up", dropped)(ctrl)
    back = manager.beds[LEFT].motors["back"]
    assert back.state is EstimateState.UNKNOWN
    assert back.reason is EstimateReason.CONNECTION_LOST
    # A disconnect while idle changes nothing.
    pe.notify_connection_lost(ctrl._coordinator)
    assert manager.beds[LEFT].motors["legs"].state is EstimateState.TRACKING


async def test_reference_set_during_a_move_is_not_shifted(
    hass: HomeAssistant, clock: Clock
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]

    async def referenced(_controller: object) -> None:
        clock.now += 4.0
        bed.set_reference(["back"])

    await pe.track_motor_command(hass, "back", "up", referenced)(controller(hass, LEFT))
    assert bed.motors["back"].percent == 0.0


async def test_hardware_presets_and_untracked_controls_invalidate(
    hass: HomeAssistant, clock: Clock
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    ctrl = controller(hass, LEFT)
    preset = AsyncMock()

    await pe.invalidate_on_command(hass, preset)(ctrl)
    preset.assert_awaited_once_with(ctrl)
    assert bed.motors["back"].reason is EstimateReason.HARDWARE_PRESET
    assert bed.motors["legs"].state is EstimateState.UNKNOWN

    bed.set_reference()
    await pe.track_held_control(hass, "memory_1", AsyncMock())(ctrl)
    assert bed.motors["back"].reason is EstimateReason.HARDWARE_PRESET

    bed.set_reference()
    await pe.track_motor_command(hass, "tilt", "up", AsyncMock())(ctrl)
    assert bed.motors["back"].reason is EstimateReason.UNTRACKED_MOVE

    # An independent actuator leaves the estimates alone.
    bed.set_reference()
    await pe.track_motor_command(hass, "pillow", "up", AsyncMock())(ctrl)
    assert bed.tracking(["back", "legs"])


async def test_held_motor_control_is_tracked(hass: HomeAssistant, clock: Clock) -> None:
    manager = await calibrated(hass)
    await pe.track_held_control(hass, "back_down", moving(clock, 1.0))(controller(hass, LEFT))
    # From flat, lowering clamps at 0% and keeps tracking.
    assert manager.beds[LEFT].motors["back"].state is EstimateState.TRACKING
    await pe.track_held_control(hass, "back_up", moving(clock, 2.0))(controller(hass, LEFT))
    assert manager.beds[LEFT].motors["back"].percent == pytest.approx(10.0)


async def test_unknown_or_unconfirmed_moves_never_become_tracking(
    hass: HomeAssistant, clock: Clock
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    bed.invalidate(EstimateReason.REMOTE, ["back"])
    await pe.track_motor_command(hass, "back", "down", moving(clock, 60.0))(controller(hass, LEFT))
    # Elapsed time alone never proves arrival at flat.
    assert bed.motors["back"].state is EstimateState.UNKNOWN


async def test_paired_sides_are_estimated_independently(hass: HomeAssistant, clock: Clock) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    shared = pe.track_motor_command(hass, "back", "up", moving(clock, 2.0))
    await shared(controller(hass, LEFT))
    manager.beds[RIGHT].configure({"back": (10.0, 10.0), "legs": (10.0, 8.0)})
    await shared(controller(hass, RIGHT))
    assert manager.beds[LEFT].motors["back"].percent == pytest.approx(10.0)
    assert manager.beds[RIGHT].motors["back"].percent == pytest.approx(20.0)
    manager.beds[RIGHT].invalidate(EstimateReason.REMOTE)
    assert manager.beds[LEFT].tracking(["back", "legs"])


async def test_wrappers_only_run_the_command_without_estimates(hass: HomeAssistant) -> None:
    command, ctrl = AsyncMock(), controller(hass, LEFT)
    for wrapped in (
        pe.track_motor_command(hass, "back", "up", command),
        pe.track_held_control(hass, "back_up", command),
        pe.track_motor_command(None, "back", "up", command),
        pe.invalidate_on_command(hass, command),
    ):
        await wrapped(ctrl)
    assert command.await_args_list == [call(ctrl)] * 4


async def test_restart_restores_an_unconfirmed_estimate(
    hass: HomeAssistant, hass_storage: dict[str, Any], clock: Clock
) -> None:
    manager = await calibrated(hass)
    await pe.track_motor_command(hass, "back", "up", moving(clock, 8.4))(controller(hass, LEFT))
    await manager._stores[LEFT].async_save(manager._stored(manager.beds[LEFT]))
    pe._registry(hass).clear()

    restored = await pe.async_setup_position_estimates(hass, "entry", ((LEFT, None),))
    back = restored.beds[LEFT].motors["back"]
    assert back.state is EstimateState.UNCONFIRMED
    assert back.reason is EstimateReason.RESTART
    assert back.percent == pytest.approx(42.0)
    assert (back.up_s, back.down_s) == (20.0, 10.0)
    with pytest.raises(ServiceValidationError):
        restored.save_position("Reading", restored.beds.values(), button=False)

    restored.beds[LEFT].confirm_unchanged()
    assert restored.beds[LEFT].tracking(["back", "legs"])


async def test_entry_reload_keeps_confirmation(hass: HomeAssistant) -> None:
    await calibrated(hass)
    await pe.async_unload_position_estimates(hass, "entry")
    reloaded = await pe.async_setup_position_estimates(hass, "entry", ((LEFT, None),))
    assert reloaded.beds[LEFT].tracking(["back", "legs"])

    # A Home Assistant restart has no session, so it is unconfirmed again.
    await pe.async_unload_position_estimates(hass, "entry")
    hass.data[DOMAIN].pop(pe._SESSION_KEY)
    restarted = await pe.async_setup_position_estimates(hass, "entry", ((LEFT, None),))
    assert restarted.beds[LEFT].state("back") is EstimateState.UNCONFIRMED


async def test_moved_positions_keep_the_other_side_in_place_and_their_order_on_reload(
    hass: HomeAssistant,
) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    left, right = manager.beds[LEFT], manager.beds[RIGHT]
    both = manager.save_position("Both", [left, right], button=False)
    first = manager.save_position("Left one", [left], button=False)
    other = manager.save_position("Right", [right], button=False)
    second = manager.save_position("Left two", [left], button=False)

    # On the left side only left positions trade places; the rest stay put.
    manager.move_position(second, {"left"}, later=False)
    assert manager.positions == [both, second, other, first]
    manager.move_position(second, {"left"}, later=False)
    assert manager.positions == [both, second, other, first]
    # The whole bed moves among every position.
    manager.move_position(other, {"left", "right"}, later=False)
    assert manager.positions == [both, other, second, first]

    # Each address stores only its part; read side by side, the left list would
    # come first. The stored places restore the order.
    await pe.async_unload_position_estimates(hass, "entry")
    reloaded = await pe.async_setup_position_estimates(
        hass, "entry", ((LEFT, "left"), (RIGHT, "right"))
    )
    assert [item.name for item in reloaded.positions] == ["Both", "Right", "Left two", "Left one"]

    # Separated beds keep the places they had in the pair, so combining them
    # again restores the order across both sides.
    for address in (LEFT, RIGHT):
        await pe.async_unload_position_estimates(hass, "entry")
        await pe.async_setup_position_estimates(hass, "entry", ((address, None),))
    await pe.async_unload_position_estimates(hass, "entry")
    again = await pe.async_setup_position_estimates(
        hass, "entry", ((LEFT, "left"), (RIGHT, "right"))
    )
    assert [item.name for item in again.positions] == ["Both", "Right", "Left two", "Left one"]


async def test_a_move_made_while_separated_survives_combining_again(
    hass: HomeAssistant,
) -> None:
    sides = ((LEFT, "left"), (RIGHT, "right"))
    manager = await calibrated(hass, sides)
    manager.save_position("Both", manager.beds.values(), button=False)
    manager.save_position("Right", [manager.beds[RIGHT]], button=False)
    await pe.async_unload_position_estimates(hass, "entry")

    # Separated, the right bed moves its own position before the shared one.
    right = await pe.async_setup_position_estimates(hass, "entry", ((RIGHT, None),))
    right.move_position(right.position("Right"), {pe.STANDALONE_KEY}, later=False)
    await pe.async_unload_position_estimates(hass, "entry")

    combined = await pe.async_setup_position_estimates(hass, "entry", sides)
    assert [item.name for item in combined.positions] == ["Right", "Both"]


async def test_first_beta_store_moves_to_each_bed(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A per-entry store from the first v5 betas is split per bed without loss."""
    legacy = pe.entry_storage_key("entry")
    hass_storage[legacy] = {
        "version": 1,
        "key": legacy,
        "data": {
            "beds": {
                LEFT: {"back": {"up_s": 20.0, "down_s": 10.0, "percent": 30.0}},
                RIGHT: {"legs": {"up_s": 10.0, "down_s": 8.0, "percent": 50.0}},
            },
            "positions": [
                {
                    "id": "reading",
                    "name": "Reading",
                    "button": True,
                    "targets": {"left": {"back": 30.0}, "right": {"legs": 50.0}},
                },
                {"id": "tv", "name": "TV", "button": False, "targets": {"right": {"legs": 10.0}}},
            ],
        },
    }

    manager = await pe.async_setup_position_estimates(
        hass, "entry", ((LEFT, "left"), (RIGHT, "right"))
    )

    assert legacy not in hass_storage
    assert manager.beds[LEFT].motors["back"].percent == 30.0
    assert manager.beds[RIGHT].motors["legs"].up_s == 10.0
    assert [(p.id, p.name, p.button, p.targets) for p in manager.positions] == [
        ("reading", "Reading", True, {"left": {"back": 30.0}, "right": {"legs": 50.0}}),
        ("tv", "TV", False, {"right": {"legs": 10.0}}),
    ]
    assert hass_storage[pe.storage_key(RIGHT)]["data"]["positions"][1] == {
        "id": "tv",
        "name": "TV",
        "button": False,
        "targets": {"legs": 10.0},
    }


async def test_combined_beds_keep_their_own_parts_and_ids(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Parts merge only when they are one position; a clashing id is replaced and remembered."""

    def store(address: str, *parts: dict[str, Any]) -> None:
        hass_storage[pe.storage_key(address)] = {
            "version": pe.STORAGE_VERSION,
            "key": pe.storage_key(address),
            "data": {"motors": {}, "positions": list(parts)},
        }

    store(
        LEFT,
        {"id": "both", "name": "TV", "button": True, "targets": {"back": 10.0}},
        {"id": "x", "name": "Reading", "button": True, "targets": {"back": 20.0}},
    )
    store(
        RIGHT,
        {"id": "both", "name": "TV", "button": True, "targets": {"back": 30.0}},
        {"id": "x", "name": "Read", "button": False, "targets": {"back": 40.0}},
        {"id": "y", "name": "Reading", "button": True, "targets": {"back": 50.0}},
    )
    manager = await pe.async_setup_position_estimates(
        hass, "entry", ((LEFT, "left"), (RIGHT, "right"))
    )

    tv, reading, read, right_reading = manager.positions
    assert tv.targets == {"left": {"back": 10.0}, "right": {"back": 30.0}}
    assert (reading.id, reading.targets) == ("x", {"left": {"back": 20.0}})
    assert (read.name, read.targets) == ("Read", {"right": {"back": 40.0}})
    assert read.id != "x" and manager.renamed_ids == {read.id: (RIGHT, "x")}
    # Until a change saves it, a later load (a retried setup) derives the same id.
    pe._registry(hass).clear()
    again = await pe.async_setup_position_estimates(
        hass, "entry", ((LEFT, "left"), (RIGHT, "right"))
    )
    assert again.renamed_ids == {read.id: (RIGHT, "x")}
    assert right_reading.id == "y"
    # The same name on both sides: a side tells them apart; keeping a name is no clash.
    assert manager.position("Reading", {"right"}) is right_reading
    manager.rename_position(reading, "Reading", button=False)
    assert reading.button is False


async def test_each_bed_button_follows_its_own_part(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Combined rows keep their bed's address and stored id, also after a new id."""
    from homeassistant.helpers import entity_registry as er
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.position_estimate_entities import (
        _async_adopt_position_buttons,
    )

    for address, name in ((LEFT, "Reading"), (RIGHT, "Read")):
        hass_storage[pe.storage_key(address)] = {
            "version": pe.STORAGE_VERSION,
            "key": pe.storage_key(address),
            "data": {
                "motors": {},
                "positions": [{"id": "x", "name": name, "button": True, "targets": {"back": 1.0}}],
            },
        }
    entry = MockConfigEntry(domain=DOMAIN, entry_id="entry")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    rows = {
        address: registry.async_get_or_create(
            "button", DOMAIN, f"{address}_saved_position_x", config_entry=entry
        ).entity_id
        for address in (LEFT, RIGHT)
    }
    manager = await pe.async_setup_position_estimates(
        hass, "entry", ((LEFT, "left"), (RIGHT, "right"))
    )
    pair = SimpleNamespace(device_info={}, entity_unique_id=lambda key: f"pair_{key}")

    _async_adopt_position_buttons(hass, entry, pair, manager)

    read = manager.positions[1]
    left_row, right_row = registry.async_get(rows[LEFT]), registry.async_get(rows[RIGHT])
    assert left_row is not None and left_row.unique_id == "pair_saved_position_x"
    assert right_row is not None and right_row.unique_id == f"pair_saved_position_{read.id}"


async def test_one_side_positions_name_the_id_each_bed_stores(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A separating pair finds each one-side position's bed and stored id, also a renamed one."""
    for address, name in ((LEFT, "Reading"), (RIGHT, "Read")):
        hass_storage[pe.storage_key(address)] = {
            "version": pe.STORAGE_VERSION,
            "key": pe.storage_key(address),
            "data": {
                "motors": {},
                "positions": [{"id": "x", "name": name, "button": True, "targets": {"back": 1.0}}],
            },
        }
    beds = ((LEFT, "left"), (RIGHT, "right"))
    renamed = next(
        iter((await pe.async_setup_position_estimates(hass, "entry", beds)).renamed_ids)
    )

    assert await pe.async_one_side_positions(hass, "entry", beds) == {
        "x": (LEFT, "x"),
        renamed: (RIGHT, "x"),
    }


async def test_saved_positions_lifecycle(hass: HomeAssistant, clock: Clock) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    bed.motors["back"].percent = 42.0
    position = manager.save_position("  Reading ", [bed], button=True)
    assert (position.name, position.targets) == ("Reading", {"bed": {"back": 42.0, "legs": 0.0}})
    with pytest.raises(ServiceValidationError):
        manager.save_position("reading", [bed], button=False)
    assert manager.position("READING") is position
    assert manager.position(position.id) is position

    manager.rename_position(position, "Read", button=False)
    bed.motors["legs"].percent = 20.0
    manager.update_position(position)
    assert (position.name, position.button) == ("Read", False)
    assert position.targets == {"bed": {"back": 42.0, "legs": 20.0}}

    manager.delete_position(position)
    with pytest.raises(ServiceValidationError):
        manager.position("Read")


async def test_recall_moves_each_motor_for_its_calculated_time(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    bed.motors["legs"].percent = 50.0
    position = pe.SavedPosition("p1", "Reading", True, {"bed": {"back": 30.0, "legs": 25.0}})
    hass.data[DOMAIN]["entry"] = parent = object()
    moves: list[tuple[str, str, int]] = []

    async def timed_move(targets, motor, direction, duration_ms) -> None:
        assert targets == [(parent, "both")]
        moves.append((motor, direction, duration_ms))
        bed.motors[motor].travel(direction, duration_ms / 1000)

    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    await pe.async_recall_position(hass, manager, position)
    assert moves == [("back", "up", 6000), ("legs", "down", 2000)]
    assert bed.motors["back"].percent == pytest.approx(30.0)


async def test_a_move_too_short_to_time_counts_as_arrived(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """5% of a one-second motor is below the shortest move: nothing moves, no error."""
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    bed.configure({"back": (pe.MIN_TRAVEL_S, pe.MIN_TRAVEL_S)})
    bed.set_reference()
    hass.data[DOMAIN]["entry"] = object()
    timed_move = AsyncMock()
    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)

    assert await pe.async_move_bed(hass, manager, bed, {"back": 5.0})
    timed_move.assert_not_awaited()


async def test_recall_reports_a_stopped_move_and_skips_the_rest(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    position = pe.SavedPosition("p1", "TV", True, {"bed": {"back": 60.0, "legs": 50.0}})
    hass.data[DOMAIN]["entry"] = object()
    moves: list[str] = []

    async def stopped(_targets, motor, direction, duration_ms) -> None:
        moves.append(motor)
        bed.motors[motor].travel(direction, duration_ms / 2000)

    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", stopped)
    with pytest.raises(HomeAssistantError) as err:
        await pe.async_recall_position(hass, manager, position)
    assert err.value.translation_key == "saved_position_not_reached"
    assert moves == ["back"]
    assert bed.motors["back"].state is EstimateState.TRACKING


@pytest.mark.parametrize(
    ("legs_and_back", "tracked_s", "reached", "solo_moves"),
    [
        # Stopped or replaced just before its time was up: nothing finishes alone.
        ({"back": 50.0, "legs": 40.0}, 3.85, False, []),
        # Ran its time plus overhead: the back finishes, the legs are not nudged back.
        ({"back": 50.0, "legs": 40.0}, 4.15, True, [("back", "up", 5850)]),
        # Both needed the same time: neither is nudged back.
        ({"back": 20.0, "legs": 40.0}, 4.15, True, []),
        # Carried further past than a recall tolerates: reported, not corrected.
        ({"back": 20.0, "legs": 40.0}, 4.25, False, []),
    ],
)
async def test_a_combined_step_must_run_its_time_before_a_motor_finishes_alone(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    legs_and_back: dict[str, float],
    tracked_s: float,
    reached: bool,
    solo_moves: list[tuple[str, str, int]],
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    together = ControllerMotorHoldSpec(up_control="back_legs_up", down_control="back_legs_down")
    hass.data[DOMAIN]["entry"] = SimpleNamespace(
        capability_controller=SimpleNamespace(
            estimated_position_motor_groups={"back_legs": ("back", "legs")},
            motor_control_specs=(SimpleNamespace(key="back_legs", hold=together),),
        )
    )
    moves: list[tuple[str, str, int]] = []

    async def hold(_targets, control, duration_ms) -> None:
        assert (control, duration_ms) == ("back_legs_up", 4000)
        for motor in ("back", "legs"):
            bed.motors[motor].travel("up", tracked_s)

    async def timed_move(_targets, motor, direction, duration_ms) -> None:
        moves.append((motor, direction, duration_ms))
        bed.motors[motor].travel(direction, duration_ms / 1000)

    monkeypatch.setattr("custom_components.adjustable_bed.services._hold_targets", hold)
    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)

    assert await pe.async_move_bed(hass, manager, bed, legs_and_back) is reached
    assert moves == solo_moves
    assert bed.tracking(["back", "legs"])


async def test_both_sides_recall_is_blocked_while_one_side_is_unknown(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    both = manager.save_position("Reading", manager.beds.values(), button=True)
    left_only = manager.save_position("Snore", [manager.beds[LEFT]], button=False)
    assert set(both.targets) == {"left", "right"}
    assert set(left_only.targets) == {"left"}
    manager.beds[RIGHT].invalidate(EstimateReason.REMOTE)
    timed_move = AsyncMock()
    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    hass.data[DOMAIN]["entry"] = object()

    with pytest.raises(ServiceValidationError) as err:
        await pe.async_recall_position(hass, manager, both)
    assert err.value.translation_key == "position_estimate_not_tracking"
    timed_move.assert_not_awaited()
    # A left-only position still works; it is already there, so nothing moves.
    await pe.async_recall_position(hass, manager, left_only)
    timed_move.assert_not_awaited()


async def test_match_side_moves_one_side_to_the_other_sides_estimate(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    left, right = manager.beds[LEFT], manager.beds[RIGHT]
    right.motors["back"].percent = 40.0
    right.motors["legs"].percent = 20.0
    hass.data[DOMAIN]["entry"] = parent = object()
    moves: list[tuple[str, str, int]] = []

    async def timed_move(targets, motor, direction, duration_ms) -> None:
        assert targets == [(parent, "left")]
        moves.append((motor, direction, duration_ms))
        left.motors[motor].travel(direction, duration_ms / 1000)

    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    await pe.async_match_side(hass, manager, left, right)
    assert moves == [("back", "up", 8000), ("legs", "up", 2000)]
    assert left.motors["back"].percent == pytest.approx(40.0)
    assert right.motors["back"].percent == 40.0

    # An unknown side cannot be copied.
    right.invalidate(EstimateReason.REMOTE)
    with pytest.raises(ServiceValidationError) as err:
        await pe.async_match_side(hass, manager, left, right)
    assert err.value.translation_key == "position_estimate_not_tracking"


async def test_lower_to_flat_runs_past_full_travel_and_keeps_unknown(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    bed.invalidate(EstimateReason.REMOTE)
    hass.data[DOMAIN]["entry"] = object()
    timed_move = AsyncMock()
    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    await pe.async_lower_to_flat(hass, manager, [bed], ["legs"])
    assert [call.args[1:] for call in timed_move.await_args_list] == [("legs", "down", 10600)]
    assert bed.state("legs") is EstimateState.UNKNOWN


def test_octo_and_richmat_declare_their_estimated_motors() -> None:
    from custom_components.adjustable_bed.beds.base import BedController
    from custom_components.adjustable_bed.beds.casper_base.catalog import PRODUCTS
    from custom_components.adjustable_bed.beds.casper_base.controller import CasperBaseController
    from custom_components.adjustable_bed.beds.octo.controller import (
        OctoController,
        OctoStar2Controller,
    )
    from custom_components.adjustable_bed.beds.richmat.controller import RichmatController
    from custom_components.adjustable_bed.beds.rmcontrol.controller import RmcontrolController

    def groups(cls: type[BedController], keys: tuple[str, ...], **extra: object) -> object:
        stub = SimpleNamespace(
            motor_control_specs=tuple(SimpleNamespace(key=k) for k in keys), **extra
        )
        prop = cls.estimated_position_motor_groups
        assert isinstance(prop, property) and prop.fget is not None
        return prop.fget(stub)

    max_ = PRODUCTS["caspermax"]
    assert groups(OctoController, ("tv_lift",)) == {"tv_lift": ("tv_lift",)}
    assert groups(OctoController, ("back", "legs", "back_legs")) == {
        "back": ("back",),
        "legs": ("legs",),
        "back_legs": ("back", "legs"),
    }
    assert groups(OctoStar2Controller, ("back", "legs", "head", "feet", "back_legs")) == {
        "back": ("back",),
        "legs": ("legs",),
        "back_legs": ("back", "legs"),
        "head": ("back",),
        "feet": ("legs",),
    }
    assert groups(RichmatController, ("head", "feet", "head_feet", "pillow")) == {
        "head": ("head",),
        "feet": ("feet",),
        "head_feet": ("head", "feet"),
        "pillow": (),
    }
    assert groups(CasperBaseController, ("back", "legs", "head", "lumbar"), product=max_) == {
        "back": ("back",),
        "legs": ("legs",),
        "head": ("head",),
        "lumbar": (),
    }
    assert groups(CasperBaseController, ("back", "legs", "head_feet", "motor_3"), product=max_) == {
        "back": ("back",),
        "legs": ("legs",),
        "head_feet": ("back", "legs"),
        "motor_3": (),
    }
    assert groups(RmcontrolController, ("head", "feet")) == {}
    assert groups(BedController, ("back", "legs")) == {}


async def test_recall_refuses_while_a_tracked_move_runs(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plan from an unsettled estimate would be wrong; nothing moves."""
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    hass.data[DOMAIN]["entry"] = object()
    bed.begin_move(("back",))
    timed_move = AsyncMock()
    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    with pytest.raises(ServiceValidationError) as err:
        await pe.async_move_bed(hass, manager, bed, {"back": 50.0})
    assert err.value.translation_key == "position_estimate_moving"
    timed_move.assert_not_awaited()


async def test_a_side_left_unknown_stops_the_other_side(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    position = manager.save_position("Reading", manager.beds.values(), button=False)
    for bed in manager.beds.values():
        bed.motors["back"].percent = 50.0
    hass.data[DOMAIN]["entry"] = object()
    stopped: list[str | None] = []

    async def timed_move(targets, motor, _direction, _ms) -> None:
        if targets[0][1] == "left":
            # A swallowed release failure: no exception, but the estimate is unknown.
            manager.beds[LEFT].invalidate(EstimateReason.FAILED_MOVE, [motor])
            return
        await asyncio.Event().wait()

    async def stop(_hass: object, _manager: object, bed: pe.BedEstimate) -> None:
        stopped.append(bed.side)

    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    monkeypatch.setattr(pe, "async_stop_bed", stop)
    with pytest.raises(HomeAssistantError) as err:
        await pe.async_recall_position(hass, manager, position)
    assert err.value.translation_key == "position_estimate_move_failed"
    assert stopped == ["right"]


async def test_cancelling_a_recall_drains_every_side(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    position = manager.save_position("Reading", manager.beds.values(), button=False)
    for bed in manager.beds.values():
        bed.motors["back"].percent = 50.0
    hass.data[DOMAIN]["entry"] = object()
    cleaned: list[str] = []
    started = asyncio.Event()

    async def timed_move(targets, _motor, _direction, _ms) -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned.append(targets[0][1])

    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    recall = asyncio.create_task(pe.async_recall_position(hass, manager, position))
    await started.wait()
    recall.cancel()
    with pytest.raises(asyncio.CancelledError):
        await recall
    assert sorted(cleaned) == ["left", "right"]


async def test_a_failed_side_stops_the_other_side(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    position = manager.save_position("Reading", manager.beds.values(), button=False)
    for bed in manager.beds.values():
        bed.motors["back"].percent = 50.0
    hass.data[DOMAIN]["entry"] = object()
    stopped: list[str | None] = []

    async def timed_move(targets, _motor, _direction, _ms) -> None:
        if targets[0][1] == "left":
            raise BleakError("write failed")
        await asyncio.Event().wait()

    async def stop(_hass: object, _manager: object, bed: pe.BedEstimate) -> None:
        stopped.append(bed.side)

    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    monkeypatch.setattr(pe, "async_stop_bed", stop)
    with pytest.raises(BleakError):
        await pe.async_recall_position(hass, manager, position)
    assert stopped == ["right"]


async def test_stop_during_lower_both_ends_the_whole_request(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = await calibrated(hass, ((LEFT, "left"), (RIGHT, "right")))
    parent = SimpleNamespace(command_scheduler=SimpleNamespace(stop_epoch=0))
    hass.data[DOMAIN]["entry"] = parent
    moved: list[str] = []

    async def timed_move(targets, motor, _direction, _ms) -> None:
        moved.append(f"{targets[0][1]}:{motor}")
        parent.command_scheduler.stop_epoch += 1  # the user pressed STOP

    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    await pe.async_lower_to_flat(hass, manager, manager.beds.values())
    assert moved == ["left:back"]


async def test_untracked_preset_hook_makes_estimates_unknown(hass: HomeAssistant) -> None:
    manager = await calibrated(hass)
    bed = manager.beds[LEFT]
    pe.notify_untracked_preset(
        SimpleNamespace(hass=hass, entry=SimpleNamespace(entry_id="entry"), address=LEFT)
    )
    assert bed.state("back") is EstimateState.UNKNOWN
    assert bed.state("legs") is EstimateState.UNKNOWN
