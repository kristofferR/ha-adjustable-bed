"""BOX3633 massage and light, as the Sleepy's app's 36 screens send them.

The frames are the frozen BOX3633 rows of the canonical route table; the order
and pauses are HomeController's adjust36Massage, turnOn36Massage,
turnOff36Massage, toggle36Light, turnOff36LightWithVoice and
adjust36LightBrightness in com.okin.bedding.sleepy 1.1.5.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.adjustable_bed.beds.sleepys.app import (
    MASSAGE_INTENSITY,
    MASSAGE_MODE,
    SleepysEliteAppController,
)
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    note_frame_written,
)
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    MASSAGE_ACTIVE,
    UNDER_BED_LIGHTS_ON,
)
from tests.state_helpers import state_writer
from tests.test_sleepys_elite_app import _controller, _VirtualClock

OFF = ("massageOff", "05 02 02 00 00 00 00")
STEADY = ("massageMode1", "08 02 00 00 00 00 00 08 00 00")
PULSE = ("massageMode2", "08 02 00 00 00 00 00 10 00 00")
WAVE = ("massageMode3", "08 02 00 00 00 00 00 20 00 00")
UP = ("meanwhileStrengthAdd", "05 02 00 00 0C 00 00")
DOWN = ("meanwhileStrengthReduce", "05 02 01 80 00 00 00")
STOP = ("stop", "05 02 00 00 00 00 00")
LIGHT = ("underbedLighting", "05 02 00 02 00 00 00")
BRIGHTER = ("lightAdd", "08 02 20 00 00 00 00 00 00 00")
DIMMER = ("lightReduce", "08 02 00 40 00 00 00 00 00 00")


def _box3633(
    state: dict[str, object] | None = None,
) -> tuple[SleepysEliteAppController, dict[str, object]]:
    """A connected BOX3633 controller over the coordinator state it publishes to."""
    controller = _controller("BOX3633", connected=True)
    state = {} if state is None else state
    controller._coordinator.controller_state = state
    controller._coordinator.handle_controller_state_updates = state_writer(state)
    return controller, state


def _recording(
    controller: SleepysEliteAppController, clock: _VirtualClock
) -> list[tuple[float, str, str]]:
    """Record each write as (milliseconds, builder, wire hex)."""
    writes: list[tuple[float, str, str]] = []

    async def write(route, **kwargs) -> None:
        writes.append((round(clock.now * 1000), route.builder, route.payload.hex(" ").upper()))
        note_frame_written(kwargs.get("cancel_event"))

    controller._write_route = write
    return writes


def _command(cancel: asyncio.Event) -> CommandContext:
    """A running command whose delivery decides what a step publishes."""
    return CommandContext(
        scheduler_token=object(),
        cancel_event=cancel,
        admitted_stop_epoch=0,
        intent_id="box3633",
        kind=CommandKind.COMMAND,
        group_id=None,
        resources=frozenset(),
    )


async def _run(controller: SleepysEliteAppController, clock: _VirtualClock, operation) -> None:
    with (
        patch.object(controller, "_monotonic", clock.monotonic),
        patch.object(controller, "_sleep", clock.sleep),
    ):
        await clock.run(operation())


async def test_massage_on_mode_level_and_off_follow_the_36_screen() -> None:
    controller, state = _box3633()
    clock = _VirtualClock()
    writes = _recording(controller, clock)

    # The on/off button starts the first mode alone, at level 3.
    await _run(controller, clock, controller.massage_on)
    assert [w[1:] for w in writes] == [STEADY]
    assert state == {MASSAGE_ACTIVE: True, MASSAGE_MODE: "steady", MASSAGE_INTENSITY: 3}

    # A level change restarts the running mode: massageOff, the mode at 300 ms,
    # then one combined step and STOP per level from 3, 200 ms apart.
    writes.clear()
    clock.now = 0.0
    await _run(controller, clock, lambda: controller.set_massage_intensity("all", 5))
    assert writes == [
        (0, *OFF),
        (300, *STEADY),
        (600, *UP),
        (800, *STOP),
        (1000, *UP),
        (1200, *STOP),
    ]

    # A mode button keeps the level; the running mode's own button does nothing.
    writes.clear()
    await _run(controller, clock, lambda: controller.set_massage_mode("wave"))
    assert [w[1:] for w in writes] == [OFF, WAVE, UP, STOP, UP, STOP]
    writes.clear()
    await _run(controller, clock, lambda: controller.set_massage_mode("wave"))
    assert writes == []

    writes.clear()
    await _run(controller, clock, lambda: controller.set_massage_intensity("all", 1))
    assert [w[1:] for w in writes] == [OFF, WAVE, DOWN, STOP, DOWN, STOP]

    # Level 0 ends in massageOff, after the app restarts the mode once more.
    writes.clear()
    await _run(controller, clock, lambda: controller.set_massage_intensity("all", 0))
    assert [w[1:] for w in writes] == [OFF, WAVE, OFF]
    assert state == {MASSAGE_ACTIVE: False, MASSAGE_MODE: None, MASSAGE_INTENSITY: 0}

    writes.clear()
    await _run(controller, clock, controller.massage_off)
    assert [w[1:] for w in writes] == [OFF]


async def test_from_off_a_mode_starts_at_level_3_and_a_level_starts_steady() -> None:
    controller, state = _box3633()
    clock = _VirtualClock()
    writes = _recording(controller, clock)

    await _run(controller, clock, lambda: controller.set_massage_mode("pulse"))
    assert [w[1:] for w in writes] == [OFF, PULSE]
    assert state == {MASSAGE_ACTIVE: True, MASSAGE_MODE: "pulse", MASSAGE_INTENSITY: 3}

    off, _ = _box3633()
    writes = _recording(off, clock)
    await _run(off, clock, lambda: off.set_massage_intensity("all", 2))
    assert [w[1:] for w in writes] == [OFF, STEADY, DOWN, STOP]
    writes.clear()
    await _run(off, clock, off.massage_off)
    await _run(off, clock, lambda: off.set_massage_intensity("all", 0))
    assert [w[1:] for w in writes] == [OFF, OFF]


async def test_the_next_connection_keeps_the_running_mode_and_level() -> None:
    """The coordinator builds a controller per connection; the massage it last sent stays."""
    first, state = _box3633()
    clock = _VirtualClock()
    _recording(first, clock)
    await _run(first, clock, lambda: first.set_massage_intensity("all", 5))

    second, _ = _box3633(state)
    writes = _recording(second, clock)
    assert state[MASSAGE_INTENSITY] == 5
    await _run(second, clock, lambda: second.set_massage_mode("pulse"))
    assert [w[1:] for w in writes] == [OFF, PULSE, UP, STOP, UP, STOP]


async def test_light_on_off_and_level_follow_the_36_screen() -> None:
    controller, state = _box3633()
    clock = _VirtualClock()
    writes = _recording(controller, clock)

    # On is the light button once, STOP 200 ms later. The button toggles, so a
    # light already sent on gets no second press.
    await _run(controller, clock, controller.lights_on)
    assert writes == [(0, *LIGHT), (200, *STOP)]
    assert state == {UNDER_BED_LIGHTS_ON: True}
    writes.clear()
    await _run(controller, clock, controller.lights_on)
    assert writes == []

    # Off holds the light button, refreshed every 100 ms, for 3 seconds.
    clock.now = 0.0
    await _run(controller, clock, controller.lights_off)
    assert [w[1:] for w in writes[:-1]] == [LIGHT] * 30
    assert [w[0] for w in writes[:-1]] == list(range(0, 3000, 100))
    assert writes[-1] == (3000, *STOP)
    assert state == {UNDER_BED_LIGHTS_ON: False}
    writes.clear()
    await _run(controller, clock, controller.lights_on)
    assert [w[1:] for w in writes] == [LIGHT, STOP]
    state.pop(UNDER_BED_LIGHTS_ON)

    # A level goes down five steps, then up to the level, 200 ms apart.
    writes.clear()
    clock.now = 0.0
    await _run(controller, clock, lambda: controller.set_light_level(2))
    assert [w[1:] for w in writes] == [DIMMER, STOP] * 5 + [BRIGHTER, STOP] * 2
    assert [w[0] for w in writes] == list(range(0, 2800, 200))
    assert state == {LIGHT_LEVEL: 2}

    with pytest.raises(ValueError):
        await controller.set_light_level(6)


async def test_stop_ends_a_sequence_releases_its_step_and_leaves_the_level_unknown() -> None:
    controller, state = _box3633()
    clock = _VirtualClock()
    writes = _recording(controller, clock)
    cancel = controller._coordinator.cancel_command
    release_events: list[asyncio.Event] = []
    record = controller._write_route

    async def write(route, **kwargs) -> None:
        await record(route, **kwargs)
        if route.builder == "stop":
            release_events.append(kwargs["cancel_event"])
        elif len(writes) == 3:
            cancel.set()  # Stop pressed right after the third step

    controller._write_route = write
    token = _CURRENT_COMMAND_CONTEXT.set(_command(cancel))
    try:
        await _run(controller, clock, lambda: controller.set_light_level(5))
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)

    assert [w[1:] for w in writes] == [DIMMER, STOP, DIMMER, STOP]
    assert release_events[-1] is not cancel
    assert state == {LIGHT_LEVEL: None}


async def test_a_cancelled_hold_releases_the_button_and_leaves_the_light_unknown() -> None:
    """A replacing command cancels the task mid-pause, not through the cancel event."""
    controller, state = _box3633()
    writes = _recording(controller, _VirtualClock())
    pauses = 0

    async def pause(*_args) -> bool:
        nonlocal pauses
        pauses += 1
        if pauses == 5:
            raise asyncio.CancelledError
        return True

    controller._wait_until_or_cancel = pause
    token = _CURRENT_COMMAND_CONTEXT.set(_command(controller._coordinator.cancel_command))
    try:
        with pytest.raises(asyncio.CancelledError):
            await controller.lights_off()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)

    assert [w[1:] for w in writes] == [LIGHT] * 5 + [STOP]
    assert state == {UNDER_BED_LIGHTS_ON: None}


async def test_stop_during_the_light_off_hold_releases_the_button() -> None:
    controller, _ = _box3633()
    clock = _VirtualClock()
    writes = _recording(controller, clock)
    cancel = controller._coordinator.cancel_command
    record = controller._write_route
    release: list[asyncio.Event] = []

    async def write(route, **kwargs) -> None:
        await record(route, **kwargs)
        if route.builder == "stop":
            release.append(kwargs["cancel_event"])
        elif len(writes) == 5:
            cancel.set()

    controller._write_route = write
    await _run(controller, clock, controller.lights_off)

    assert [w[1:] for w in writes] == [LIGHT] * 5 + [STOP]
    assert release == [release[0]] and release[0] is not cancel


async def test_a_failed_press_is_still_released() -> None:
    """A write can fail after its frame went out, so the button still gets its STOP."""
    controller, _ = _box3633()
    clock = _VirtualClock()
    writes = _recording(controller, clock)
    record = controller._write_route

    async def write(route, **kwargs) -> None:
        await record(route, **kwargs)
        if route.builder != "stop":
            raise TimeoutError

    controller._write_route = write
    with pytest.raises(TimeoutError):
        await _run(controller, clock, controller.lights_off)
    assert [w[1:] for w in writes] == [LIGHT, STOP]


def test_box3633_declares_the_36_screen_controls_only() -> None:
    controller, _ = _box3633()
    assert controller.supports_lights and controller.supports_discrete_light_control
    assert controller.light_state_is_assumed
    assert controller.supports_light_level_control and controller.light_level_max == 5
    assert controller.supports_massage and controller.auto_enable_massage
    assert controller.massage_intensity_zones == ["all"] and controller.massage_intensity_max == 7
    assert not controller.supports_massage_timer and controller.massage_timer_options == []
    # The screen starts massage with a mode, never with the app's toggle route.
    assert not controller.supports_massage_toggle_control
    assert controller.supports_massage_off_control

    (select,) = controller.controller_select_specs
    assert select.key == "sleepys_app_massage_mode"
    assert select.options == ("steady", "pulse", "wave")
    switch = next(s for s in controller.controller_switch_specs if s.key == "sleepys_app_massage")
    assert switch.state_key is MASSAGE_ACTIVE and switch.assumed_state
    # The BOX25 light level spec stays on BOX25; the shared Light level number serves BOX3633.
    assert "light_level" not in {spec.key for spec in controller.controller_number_specs}


async def test_the_massage_switch_and_select_drive_the_36_screen() -> None:
    controller, _ = _box3633()
    switch = next(s for s in controller.controller_switch_specs if s.key == "sleepys_app_massage")
    (select,) = controller.controller_select_specs
    with (
        patch.object(controller, "massage_on", AsyncMock()) as on,
        patch.object(controller, "massage_off", AsyncMock()) as off,
        patch.object(controller, "set_massage_mode", AsyncMock()) as mode,
    ):
        await switch.set_fn(controller, True)
        await switch.set_fn(controller, False)
        await select.select_fn(controller, "pulse")
    on.assert_awaited_once()
    off.assert_awaited_once()
    mode.assert_awaited_once_with("pulse")
