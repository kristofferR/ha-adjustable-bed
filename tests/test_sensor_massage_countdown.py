"""Tests for retained, bucket-countdown controller-state massage timer sensors."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from custom_components.adjustable_bed.beds.entity_specs import massage_timer_sensor_spec
from custom_components.adjustable_bed.beds.malouf.state import MASSAGE_REMAINING_MINUTES
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from tests.manual_loop import ManualLoop


def _make_sensor(
    *,
    retention_seconds: float | None = 180.0,
    countdown_bucket_minutes: int | None = 10,
) -> tuple[AdjustableBedControllerStateSensor, MagicMock, ControllerState]:
    state = ControllerState()
    controller = MagicMock()
    runtime = MagicMock(
        address="AA:BB:CC:DD:EE:FF",
        capability_controller=controller,
        controller=controller,
        controller_state=state,
        is_connected=False,
        is_connecting=False,
    )
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}"
    spec = massage_timer_sensor_spec(
        "malouf_massage_remaining",
        "malouf_massage_remaining",
        MASSAGE_REMAINING_MINUTES,
        retention_seconds=retention_seconds,
        countdown_bucket_minutes=countdown_bucket_minutes,
    )
    sensor = AdjustableBedControllerStateSensor(runtime, spec)
    sensor.hass = SimpleNamespace(loop=asyncio.get_running_loop())  # type: ignore[assignment]
    sensor.async_write_ha_state = MagicMock()
    return sensor, runtime, state


async def test_massage_timer_retains_across_disconnect_and_expires_after_ttl() -> None:
    """Massage remaining time survives BLE disconnect and reverts to unknown after TTL."""
    sensor, runtime, state = _make_sensor()
    loop = ManualLoop()
    sensor.hass = SimpleNamespace(loop=loop)  # type: ignore[assignment]

    state[MASSAGE_REMAINING_MINUTES] = 0
    sensor._handle_controller_state_update(state)
    assert sensor.native_value == 0

    # The TTL starts when the link closes, not at the last change.
    loop.advance(100)
    state[MASSAGE_REMAINING_MINUTES] = None
    runtime.controller = None
    sensor._handle_controller_state_update(state)
    loop.advance(100)
    assert sensor.native_value == 0

    # A later link without a report does not extend it.
    sensor._handle_controller_state_update(state)
    loop.advance(79)
    assert sensor.native_value == 0
    loop.advance(1)
    assert sensor.native_value is None


async def test_massage_timer_counts_down_between_buckets_and_snaps_on_transition() -> None:
    """Sensor ticks down every minute within a 10-min bucket and snaps on new buckets or 0."""
    sensor, runtime, state = _make_sensor(retention_seconds=3600.0)
    loop = ManualLoop()
    sensor.hass = SimpleNamespace(loop=loop)  # type: ignore[assignment]

    def report(minutes: int | None) -> None:
        runtime.controller = runtime.capability_controller if minutes is not None else None
        state[MASSAGE_REMAINING_MINUTES] = minutes
        sensor._handle_controller_state_update(state)

    def pass_minutes(count: int) -> None:
        for _ in range(count):
            loop.advance(60)

    report(20)
    assert sensor.native_value == 20

    # It keeps counting while disconnected.
    report(None)
    pass_minutes(2)
    assert sensor.native_value == 18

    # Reporting the same 20-minute bucket must not reset the countdown.
    report(20)
    assert sensor.native_value == 18

    # A bucket that runs long stops at 11, above the next one.
    pass_minutes(10)
    assert sensor.native_value == 11

    # The next bucket snaps to 10 and counts on.
    report(10)
    assert sensor.native_value == 10
    pass_minutes(1)
    assert sensor.native_value == 9

    # 0 ends the countdown at once.
    report(0)
    assert sensor.native_value == 0
    pass_minutes(2)
    assert sensor.native_value == 0
