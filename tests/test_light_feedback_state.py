"""Feedback on/off lights follow the published ``UNDER_BED_LIGHTS_ON`` key."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.base import BedController
from custom_components.adjustable_bed.codec.malouf import TRANSPORTS
from custom_components.adjustable_bed.command_scheduler import Delivery
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedOnOffLight
from custom_components.adjustable_bed.state_keys import (
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_TOGGLED,
)
from tests import test_leggett_app_controller as leggett
from tests import test_malouf_app as malouf
from tests.state_helpers import state_writer


def _runtime(state: ControllerState) -> MagicMock:
    controller = MagicMock(
        supports_light_state_feedback=True,
        light_state_starts_off=False,
        light_switch_follows_level_intent=False,
        light_state_is_assumed=False,
        light_auto_off_seconds=None,
    )
    runtime = MagicMock(capability_controller=controller, controller=None, controller_state=state)
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}"
    return runtime


async def test_feedback_light_is_unknown_offline_and_follows_published_state() -> None:
    state = ControllerState({UNDER_BED_LIGHTS_ON: True})
    runtime = _runtime(state)
    light = AdjustableBedOnOffLight(runtime, LIGHT_DESCRIPTION)
    light.hass = SimpleNamespace(loop=asyncio.get_running_loop())  # type: ignore[assignment]
    light.async_write_ha_state = MagicMock()

    light._handle_controller_state_update(state)
    assert light.is_on is None  # Stored, but no controller is connected.

    runtime.controller = runtime.capability_controller
    light._handle_connection_state_update(True)
    assert light.is_on is True

    light._handle_controller_state_update(ControllerState({"light_level": 3}))
    assert light.is_on is True
    light._handle_controller_state_update(ControllerState({UNDER_BED_LIGHTS_ON: False}))
    assert light.is_on is False

    runtime.controller = None
    light._handle_connection_state_update(False)
    assert light.is_on is None


async def test_feedback_light_stays_unknown_on_connect_without_a_report() -> None:
    runtime = _runtime(ControllerState())
    light = AdjustableBedOnOffLight(runtime, LIGHT_DESCRIPTION)
    light.hass = SimpleNamespace(loop=asyncio.get_running_loop())  # type: ignore[assignment]
    light.async_write_ha_state = MagicMock()
    runtime.controller = runtime.capability_controller

    light._handle_connection_state_update(True)
    assert light.is_on is None


def _capture(controller: BedController) -> ControllerState:
    """Store every publish, single or batched, into one state mapping."""
    state = ControllerState()
    coordinator = controller._coordinator
    assert isinstance(coordinator, MagicMock)
    coordinator.handle_controller_state_updates.side_effect = state_writer(state)
    coordinator.handle_controller_state_update.side_effect = lambda key, value: state.update(
        {key: value}
    )
    return state


def _malouf() -> tuple[BedController, Callable[[], None]]:
    controller = malouf.make_controller("okin_legacy", "S750")
    sender = MagicMock(uuid=TRANSPORTS["okin_legacy"].notify_characteristic)
    data = bytearray(10)
    data[7] = 64
    return controller, lambda: controller._notification_handler(sender, data)


def _leggett() -> tuple[BedController, Callable[[], None]]:
    controller = leggett.make_controller()
    return controller, lambda: leggett.report_cu170(controller, 0x20000)


@pytest.mark.parametrize("family", ["malouf", "leggett"])
async def test_link_scoped_light_report_is_cleared_on_disconnect(family: str) -> None:
    controller, report = {"malouf": _malouf, "leggett": _leggett}[family]()
    state = _capture(controller)
    assert UNDER_BED_LIGHTS_ON not in state

    report()
    assert state[UNDER_BED_LIGHTS_ON] is True

    controller.on_disconnect()
    assert state[UNDER_BED_LIGHTS_ON] is None


async def test_retained_feedback_light_survives_disconnect_and_expires_after_ttl() -> None:
    """A feedback light with retention keeps state across disconnects until TTL expires."""
    state = ControllerState()
    controller = MagicMock(
        supports_light_state_feedback=True,
        light_state_starts_off=False,
        light_switch_follows_level_intent=False,
        light_state_is_assumed=False,
        light_auto_off_seconds=None,
        light_state_poll_interval=45.0,
        light_state_retention_seconds=0.05,
    )
    runtime = MagicMock(
        capability_controller=controller,
        controller=controller,
        controller_state=state,
        controller_side=None,
        is_connected=True,
        is_connecting=False,
    )
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}"
    light = AdjustableBedOnOffLight(runtime, LIGHT_DESCRIPTION)
    light.hass = SimpleNamespace(loop=asyncio.get_running_loop())  # type: ignore[assignment]
    light.async_write_ha_state = MagicMock()

    # Bed reports ON on a live link.
    state[UNDER_BED_LIGHTS_ON] = True
    light._handle_controller_state_update(state)
    assert light.is_on is True

    # Disconnect clears controller state, but light retains ON until TTL expires.
    state[UNDER_BED_LIGHTS_ON] = None
    light._handle_controller_state_update(state)
    runtime.controller = None
    runtime.is_connected = False
    light._handle_connection_state_update(False)
    assert light.is_on is True

    # After TTL without any fresh report, state expires to unknown.
    await asyncio.sleep(0.08)
    assert light.is_on is None


async def test_retained_feedback_light_poll_updates_state_and_handles_contention() -> None:
    """Background polling refreshes state on disconnect and swallows BLE contention."""
    state = ControllerState()
    controller = MagicMock(
        supports_light_state_feedback=True,
        light_state_starts_off=False,
        light_switch_follows_level_intent=False,
        light_state_is_assumed=False,
        light_auto_off_seconds=None,
        light_state_poll_interval=45.0,
        light_state_retention_seconds=0.1,
    )
    controller.async_poll_light_state = AsyncMock()
    runtime = MagicMock(
        capability_controller=controller,
        controller=None,
        controller_state=state,
        controller_side=None,
        is_connected=False,
        is_connecting=False,
    )
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}"

    async def run_query(query_fn, **_kwargs):
        runtime.controller = controller
        runtime.is_connected = True
        await query_fn(controller)
        state[UNDER_BED_LIGHTS_ON] = False
        light._handle_controller_state_update(state)
        runtime.controller = None
        runtime.is_connected = False
        light._handle_connection_state_update(False)

    runtime.async_execute_controller_query = AsyncMock(side_effect=run_query)
    light = AdjustableBedOnOffLight(runtime, LIGHT_DESCRIPTION)
    light.hass = SimpleNamespace(loop=asyncio.get_running_loop())  # type: ignore[assignment]
    light.async_write_ha_state = MagicMock()

    await light._async_poll_light_once()
    assert light.is_on is False
    assert runtime.async_execute_controller_query.await_args.kwargs["skip_disconnect"] is False
    assert (
        runtime.async_execute_controller_query.await_args.kwargs["preserve_idle_deadline"]
        is False
    )

    # Polling on an already-open link preserves the existing idle disconnect deadline.
    runtime.is_connected = True
    runtime.controller = controller
    await light._async_poll_light_once()
    assert runtime.async_execute_controller_query.await_args.kwargs["skip_disconnect"] is True
    assert (
        runtime.async_execute_controller_query.await_args.kwargs["preserve_idle_deadline"] is True
    )
    runtime.is_connected = False
    runtime.controller = None

    # Contention (e.g. vendor phone app connected) is swallowed quietly while retaining state.
    runtime.async_execute_controller_query.side_effect = BleakError("Device busy")
    await light._async_poll_light_once()
    assert light.is_on is False
    light._cancel_retention_timer()


async def test_retained_fast_toggle_flips_immediately_without_waiting_for_telemetry() -> None:
    """Slow passive feedback links toggle immediately from retained state on opposite taps."""
    state = ControllerState()
    controller = MagicMock(
        supports_light_state_feedback=True,
        supports_light_toggle_control=True,
        light_state_starts_off=False,
        light_switch_follows_level_intent=False,
        light_state_is_assumed=False,
        light_auto_off_seconds=None,
        light_state_poll_interval=45.0,
        light_state_retention_seconds=180.0,
        light_state_uses_retained_fast_toggle=True,
    )
    controller.lights_toggle = AsyncMock()
    controller.lights_set_from_retained = AsyncMock()
    controller.lights_on = AsyncMock()
    controller.lights_off = AsyncMock()
    runtime = MagicMock(
        capability_controller=controller,
        controller=controller,
        controller_state=state,
        controller_side=None,
        is_connected=True,
        is_connecting=False,
    )
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}"
    light = AdjustableBedOnOffLight(runtime, LIGHT_DESCRIPTION)
    light.hass = SimpleNamespace(loop=asyncio.get_running_loop())  # type: ignore[assignment]
    light.async_write_ha_state = MagicMock()

    async def fake_send(fn, *, on_delivery, cancel_running=False):
        del cancel_running
        runtime.controller = controller
        await fn(controller)
        on_delivery(Delivery.SENT)

    light._async_send = AsyncMock(side_effect=fake_send)  # type: ignore[method-assign]

    # Seed retained OFF state from a previous poll, then disconnect.
    state[UNDER_BED_LIGHTS_ON] = False
    light._handle_controller_state_update(state)
    state[UNDER_BED_LIGHTS_ON] = None
    light._handle_controller_state_update(state)
    runtime.controller = None
    light._handle_connection_state_update(False)
    assert light.is_on is False

    # Turning ON while retained OFF toggles immediately via lights_set_from_retained(True).
    await light.async_turn_on()
    controller.lights_set_from_retained.assert_awaited_once_with(True)
    assert controller.lights_on.await_count == 0
    assert light.is_on is True

    # Brief stale OFF frame during settle window is ignored; matching ON clears it.
    state[UNDER_BED_LIGHTS_ON] = False
    light._handle_controller_state_update(state)
    assert light.is_on is True

    state[UNDER_BED_LIGHTS_ON] = True
    light._handle_controller_state_update(state)
    assert light.is_on is True

    # Same-state call (turn_on when already ON and disconnected) still confirms live via lights_on().
    state[UNDER_BED_LIGHTS_ON] = None
    light._handle_controller_state_update(state)
    runtime.controller = None
    light._handle_connection_state_update(False)
    await light.async_turn_on()
    assert controller.lights_on.await_count == 1

    # Turning OFF while retained ON toggles immediately via lights_set_from_retained(False).
    await light.async_turn_off()
    assert controller.lights_set_from_retained.await_count == 2
    assert controller.lights_set_from_retained.await_args.args == (False,)
    assert controller.lights_off.await_count == 0
    assert light.is_on is False

    light._cancel_retention_timer()


async def test_native_light_toggle_flips_retained_feedback_light_immediately() -> None:
    """Native toggle button / light.toggle updates a retained feedback light right away."""
    state = ControllerState()
    controller = MagicMock(
        supports_light_state_feedback=True,
        supports_light_toggle_control=True,
        light_state_starts_off=False,
        light_switch_follows_level_intent=False,
        light_state_is_assumed=False,
        light_auto_off_seconds=None,
        light_state_poll_interval=45.0,
        light_state_retention_seconds=180.0,
        light_state_uses_retained_fast_toggle=True,
    )
    runtime = MagicMock(
        capability_controller=controller,
        controller=controller,
        controller_state=state,
        controller_side=None,
        is_connected=True,
        is_connecting=False,
    )
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}"
    light = AdjustableBedOnOffLight(runtime, LIGHT_DESCRIPTION)
    light.hass = SimpleNamespace(loop=asyncio.get_running_loop())  # type: ignore[assignment]
    light.async_write_ha_state = MagicMock()

    # Unknown light stays unknown when toggled before any state has been reported.
    state[UNDER_BED_LIGHTS_TOGGLED] = 1
    light._handle_controller_state_update(state)
    assert light.is_on is None

    # Seed retained OFF state, then disconnect (clearing live UNDER_BED_LIGHTS_ON).
    state[UNDER_BED_LIGHTS_ON] = False
    light._handle_controller_state_update(state)
    state[UNDER_BED_LIGHTS_ON] = None
    light._handle_controller_state_update(state)
    runtime.controller = None
    light._handle_connection_state_update(False)
    assert light.is_on is False

    # Reconnect replays state with old toggle sequence: must NOT flip.
    runtime.controller = controller
    light._handle_connection_state_update(True)
    assert light.is_on is False

    # Native toggle delivers sequence 2: flips retained OFF -> ON immediately.
    state[UNDER_BED_LIGHTS_TOGGLED] = 2
    light._handle_controller_state_update(state)
    assert light.is_on is True

    # Next native toggle delivers sequence 3: flips retained ON -> OFF immediately.
    state[UNDER_BED_LIGHTS_TOGGLED] = 3
    light._handle_controller_state_update(state)
    assert light.is_on is False

    light._cancel_retention_timer()
