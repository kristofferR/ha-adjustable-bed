"""Tests for retained, bucket-countdown controller-state massage timer sensors."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.entity_specs import massage_timer_sensor_spec
from custom_components.adjustable_bed.beds.malouf.state import (
    MASSAGE_ACTION_SEQUENCE,
    MASSAGE_REMAINING_MINUTES,
)
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor


def _make_sensor(
    *,
    retention_seconds: float | None = 180.0,
    countdown_bucket_minutes: int | None = 10,
    refresh_trigger_key=None,
) -> tuple[AdjustableBedControllerStateSensor, MagicMock, ControllerState]:
    state = ControllerState()
    controller = MagicMock()
    controller.async_poll_light_state = AsyncMock()
    runtime = MagicMock(
        address="AA:BB:CC:DD:EE:FF",
        capability_controller=controller,
        controller=controller,
        controller_state=state,
    )
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}"
    spec = massage_timer_sensor_spec(
        "malouf_massage_remaining",
        "malouf_massage_remaining",
        MASSAGE_REMAINING_MINUTES,
        retention_seconds=retention_seconds,
        countdown_bucket_minutes=countdown_bucket_minutes,
        refresh_trigger_key=refresh_trigger_key,
    )
    sensor = AdjustableBedControllerStateSensor(runtime, spec)
    sensor.hass = SimpleNamespace(
        loop=asyncio.get_running_loop(),
        async_create_background_task=lambda coro, *, name=None: asyncio.create_task(
            coro, name=name
        ),
    )  # type: ignore[assignment]
    sensor.async_write_ha_state = MagicMock()
    return sensor, runtime, state


async def test_massage_timer_retains_across_disconnect_and_expires_after_ttl() -> None:
    """Massage remaining time survives BLE disconnect and reverts to unknown after TTL."""
    sensor, runtime, state = _make_sensor(retention_seconds=0.05)

    state[MASSAGE_REMAINING_MINUTES] = 0
    sensor._handle_controller_state_update(state)
    assert sensor.native_value == 0

    # Disconnect wipes live controller state, but retained value stays 0.
    state[MASSAGE_REMAINING_MINUTES] = None
    runtime.controller = None
    sensor._handle_controller_state_update(state)
    assert sensor.native_value == 0

    # After TTL without any fresh report, state expires to unknown.
    await asyncio.sleep(0.08)
    assert sensor.native_value is None


async def test_massage_timer_counts_down_between_buckets_and_snaps_on_transition() -> None:
    """Sensor ticks down every minute within a 10-min bucket and snaps on new buckets or 0."""
    with patch("custom_components.adjustable_bed.sensor._COUNTDOWN_TICK_SECONDS", 0.02):
        sensor, runtime, state = _make_sensor(
            retention_seconds=1.0,
            countdown_bucket_minutes=10,
        )

        # Bed reports 20-minute bucket; starts ticking down.
        state[MASSAGE_REMAINING_MINUTES] = 20
        sensor._handle_controller_state_update(state)
        assert sensor.native_value == 20

        # Wait for ~2 ticks while disconnected (simulating release mode).
        state[MASSAGE_REMAINING_MINUTES] = None
        runtime.controller = None
        sensor._handle_controller_state_update(state)
        await asyncio.sleep(0.05)
        assert sensor.native_value is not None
        assert 17 <= sensor.native_value <= 19
        before_poll = sensor.native_value

        # Re-polling the SAME 20-minute bucket must NOT reset the countdown back to 20.
        runtime.controller = runtime.capability_controller
        state[MASSAGE_REMAINING_MINUTES] = 20
        sensor._handle_controller_state_update(state)
        assert sensor.native_value == before_poll

        # Letting the 20-minute bucket run long clamps at floor 11 (20 - 10 + 1).
        await asyncio.sleep(0.25)
        assert sensor.native_value == 11

        # Bed drops to 10-minute bucket -> immediately snaps to 10 and ticks down.
        state[MASSAGE_REMAINING_MINUTES] = 10
        sensor._handle_controller_state_update(state)
        assert sensor.native_value == 10

        await asyncio.sleep(0.03)
        assert sensor.native_value is not None
        assert sensor.native_value < 10

        # Bed reports 0 (stopped/expired) -> immediately resets to 0 and halts countdown.
        state[MASSAGE_REMAINING_MINUTES] = 0
        sensor._handle_controller_state_update(state)
        assert sensor.native_value == 0
        assert sensor._countdown_timer is None

        sensor._cancel_retention_timer()
        sensor._cancel_countdown_timer()


async def test_massage_action_triggers_debounced_background_refresh() -> None:
    """Rapid massage button presses coalesce into one preemptible background poll."""
    with patch("custom_components.adjustable_bed.sensor._POST_ACTION_REFRESH_DEBOUNCE_SECONDS", 0.02):
        sensor, runtime, state = _make_sensor(
            retention_seconds=1.0,
            countdown_bucket_minutes=10,
            refresh_trigger_key=MASSAGE_ACTION_SEQUENCE,
        )

        async def run_query(query_fn, **_kwargs):
            await query_fn(runtime.capability_controller)

        runtime.async_execute_controller_query = AsyncMock(side_effect=run_query)

        # Rapid taps coalesce into one refresh.
        state[MASSAGE_ACTION_SEQUENCE] = 1
        sensor._handle_controller_state_update(state)
        state[MASSAGE_ACTION_SEQUENCE] = 2
        sensor._handle_controller_state_update(state)
        state[MASSAGE_ACTION_SEQUENCE] = 3
        sensor._handle_controller_state_update(state)

        await asyncio.sleep(0.05)
        assert runtime.async_execute_controller_query.await_count == 1
        assert runtime.capability_controller.async_poll_light_state.await_count == 1

        # Contention during refresh is swallowed quietly.
        runtime.async_execute_controller_query.side_effect = BleakError("Device busy")
        state[MASSAGE_ACTION_SEQUENCE] = 4
        sensor._handle_controller_state_update(state)
        await asyncio.sleep(0.05)
        assert runtime.async_execute_controller_query.await_count == 2

        sensor._cancel_retention_timer()
        sensor._cancel_countdown_timer()
        sensor._cancel_refresh_timer()
