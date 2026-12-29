"""Captured release ownership through the real timed-move lease and STOP callers."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    CommandKind,
    CommandOutcome,
    current_command_context,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.services import async_register_services
from tests.error_helpers import raises_key
from tests.test_comfy import no_real_timers  # noqa: F401
from tests.test_coordinator_sleepys_elite import _FakeGattClient, _ready_command_lane
from tests.test_lost_release import connected_bed, motor, on_write, runs


@pytest.mark.parametrize("app", ("komfyd", "comfyds"))
@pytest.mark.parametrize("drop_at", ("release_acknowledged", "release_failed", "movement"))
async def test_disconnect_records_only_the_acknowledged_release(app, drop_at):
    async with connected_bed(app) as (controller, client, scheduler):
        write = client.write_gatt_char
        generation = controller._coordinator.connection_generation
        frames = []

        async def write_then_drop(uuid, data, *, response):
            opcode = data[11]
            frames.append(opcode)
            if opcode == 3 and drop_at == "release_failed":
                client.is_connected = False
                controller.on_disconnect()
                raise BleakError("release lost before acknowledgement")
            await write(uuid, data, response=response)
            if opcode == (1 if drop_at == "movement" else 3):
                client.is_connected = False
                controller.on_disconnect()

        client.write_gatt_char = write_then_drop
        movement = motor(None, lambda ctrl: ctrl.move_back_up())
        handle = await scheduler.enqueue(CommandIntent(runs(controller, scheduler, movement)))
        if drop_at == "movement":
            with raises_key("bed_lost_during_movement"):
                await handle.future
            assert frames == [1]
        elif drop_at == "release_failed":
            with pytest.raises(BleakError, match="release lost before acknowledgement"):
                await handle.future
            assert frames == [1, 3]
        else:
            await handle.future
            assert frames == [1, 3]
            assert handle.context.cleanup_stop_matches(generation, controller.stop_session_token)
            assert not handle.context.cleanup_stop_matches(
                generation + 1, controller.stop_session_token
            )
        assert handle.context.cleanup_stop_sent == (drop_at == "release_acknowledged")
        assert controller._last_release is None
        assert controller._next_write_at == 0


@pytest.mark.parametrize("app", ("komfyd", "comfyds"))
@pytest.mark.parametrize("release_owner", ("expire", "bed", "cover"))
async def test_timed_move_lease_releases_captured_routing_once(hass, app, release_owner):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title=app,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            const.CONF_BED_TYPE: app,
            const.CONF_PRODUCT_TYPE: 130,
            const.CONF_KAIDI_ROOM_ID: 10001,
            const.CONF_KAIDI_SOFA_ACU_NO: 0xF322,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = _FakeGattClient()
    coordinator._client = client
    controller = await create_controller(coordinator, app, None, client)
    controller._ready, controller._own, controller._target = True, 0x11223344, 0x12345678
    coordinator._controller = controller
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    await async_register_services(hass)
    started = asyncio.Event()
    frames: list[bytes] = []

    def change_routing():
        controller._selected_side = 2
        controller._own, controller._target = 0x88776655, 0x55667788

    async def write(_uuid, frame, **_kwargs):
        frames.append(bytes(frame))
        if frame[11] == 1:
            started.set()
            if release_owner == "expire":
                change_routing()
                context = current_command_context()
                assert context is not None and context.lease is not None
                context.request_cancel(CommandOutcome.EXPIRED)

    client.write_gatt_char.side_effect = write
    cover = AdjustableBedCover(
        coordinator, _build_cover_description(controller.motor_control_specs[0])
    )
    try:
        with (
            _ready_command_lane(coordinator),
            patch.object(cover, "async_write_ha_state"),
            patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(coordinator, const.SIDE_BOTH)], []),
            ),
        ):
            operation = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN,
                    "timed_move",
                    {
                        "device_id": ["bed"],
                        "motor": "back",
                        "direction": "up",
                        "duration_ms": 1000,
                        "hold_owner": "card",
                        "hold_generation": 1,
                    },
                    blocking=True,
                )
            )
            await started.wait()
            if release_owner == "expire":
                await operation
            else:
                change_routing()
                release = (
                    coordinator.async_stop_command()
                    if release_owner == "bed"
                    else cover.async_stop_cover()
                )
                await asyncio.gather(operation, release)
        # A pressed Stop also reaches the side it now controls: the movement
        # released the old side's back (3), not this one's (12).
        others = {"bed": [12, 15, 18], "cover": [12]}.get(release_owner, [])
        assert [frame[11] for frame in frames] == [1, 3, *others]
        assert frames[0][1:10] == frames[1][1:10]
        frames.clear()
        with _ready_command_lane(coordinator):
            await coordinator.async_stop_command()
        # The acknowledgement belongs to the preempted operation only. A new
        # independent STOP still sends the current side's real axis releases.
        assert [frame[11] for frame in frames] == [12, 15, 18]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("app", ("komfyd", "comfyds"))
async def test_a_stop_for_another_motor_is_sent_after_the_movement_it_ends(app) -> None:
    async with connected_bed(app) as (controller, client, scheduler):
        frames: list[int] = []
        on_write(client, lambda frame: frames.append(frame[11]))
        moving = await scheduler.enqueue(
            CommandIntent(runs(controller, scheduler, motor(None, lambda ctrl: ctrl.move_back_up())))
        )
        while not frames:
            await asyncio.sleep(0.01)

        async def stop_legs(_context) -> None:
            await controller.move_legs_stop()

        stopping = await scheduler.enqueue(CommandIntent(stop_legs, kind=CommandKind.STOP))
        await asyncio.wait((moving.future, stopping.future))
        assert frames == [1, 3, 6]
