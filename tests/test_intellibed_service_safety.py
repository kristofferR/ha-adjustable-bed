"""Native Intellibed pair admission, command safety and setup recommendations."""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.intellibed.controller import IntellibedController
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.paired_topology import PairedSideError
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles.intellibed import uuid
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_snapshot import FakeClock, virtual_time
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.test_intellibed import gatt


def observed(name, service="fff0"):
    return SimpleNamespace(
        name=name,
        service_uuids=[uuid(service)],
        manufacturer_data={},
        advertisement=SimpleNamespace(local_name=name),
        address="AA:BB:CC:DD:17:33",
    )


def test_shared_app_hint_does_not_question_existing_motosleep():
    # Same contract as test_simmons_app_hint_preserves_confirmed_profile.
    result = recommend_profile({"bed_type": "motosleep"}, observed("HHC-test"), {})
    assert result is None, result


async def test_hhc_timer_finishes_both_zones_before_a_queued_light_change(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    monkeypatch,
):
    mock_bleak_client.services = gatt("hhc")
    address = "AA:BB:CC:DD:17:24"
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Intellibed HHC",
        unique_id=address,
        data={
            CONF_ADDRESS: address,
            const.CONF_BED_TYPE: "intellibed",
            const.CONF_PROTOCOL_VARIANT: "hhc",
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    bed = runtime.controller
    assert isinstance(bed, IntellibedController)

    head_off = bytes.fromhex("242382790000fb410d")
    head_started = asyncio.Event()
    allow_head_finish = asyncio.Event()
    light_queued = asyncio.Event()

    async def write(_characteristic, frame, *, response):
        if frame == head_off:
            head_started.set()
            await allow_head_finish.wait()

    mock_bleak_client.write_gatt_char.reset_mock()
    mock_bleak_client.write_gatt_char.side_effect = write

    async def start_timer(controller):
        await controller.set_massage_timer(10)

    async def turn_on_light(controller):
        await controller.lights_on()

    try:
        with virtual_time(FakeClock()):
            await runtime.async_execute_controller_command(start_timer)
            await asyncio.wait_for(head_started.wait(), timeout=601)
            timer = bed._timer
            assert timer is not None
            enqueue = runtime.command_scheduler.enqueue

            async def signal_enqueue(*args, **kwargs):
                handle = await enqueue(*args, **kwargs)
                light_queued.set()
                return handle

            monkeypatch.setattr(runtime.command_scheduler, "enqueue", signal_enqueue)
            light = asyncio.create_task(runtime.async_execute_controller_command(turn_on_light))
            try:
                await asyncio.wait_for(light_queued.wait(), timeout=1)
            finally:
                allow_head_finish.set()
                await asyncio.gather(timer, light)
        assert [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list] == [
            "2423827b0000f9410d", head_off.hex(), "2423827a0000f8410d",
            bed.profile.encode(bed.profile.actions["light_on"]).hex(),
        ]
        assert bed._timer is None
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_motor_stop_does_not_keep_the_massage_running_past_its_timer(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    """The timer runs out during a movement, and Stop ends that movement."""
    mock_bleak_client.services = gatt("hhc")
    address = "AA:BB:CC:DD:17:25"
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Intellibed HHC",
        unique_id=address,
        data={
            CONF_ADDRESS: address,
            const.CONF_BED_TYPE: "intellibed",
            const.CONF_PROTOCOL_VARIANT: "hhc",
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    bed = runtime.controller
    assert isinstance(bed, IntellibedController)
    back = bed.motor_control_specs[0]
    timed_move = back.timed_move_fn
    assert timed_move is not None
    try:
        with virtual_time(FakeClock()):
            await runtime.async_execute_controller_command(lambda ctrl: ctrl.set_massage_timer(10))
            timer = bed._timer
            assert timer is not None
            await asyncio.sleep(598)
            move = asyncio.create_task(
                runtime.async_execute_controller_command(lambda ctrl: timed_move(ctrl, True, 6000))
            )
            await asyncio.sleep(4)
            mock_bleak_client.write_gatt_char.reset_mock()
            await runtime.async_stop_motor(back.stop_fn, "motor:*")
            await asyncio.gather(move, timer, return_exceptions=True)
        assert [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list] == [
            "242382790000fb410d", "2423827a0000f8410d",
        ]
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    "mode", (const.PAIR_CONNECTION_MODE_CONCURRENT, const.PAIR_CONNECTION_MODE_SEQUENTIAL)
)
async def test_paired_native_side_delivery_and_no_unsupported_parent_stop(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    mode,
):
    from unittest.mock import AsyncMock, MagicMock

    from bleak import BleakClient
    from bleak.backends.device import BLEDevice

    from tests.test_paired_setup import _paired_entry_data

    data = _paired_entry_data()
    data[const.CONF_BED_TYPE] = "intellibed"
    data[CONF_PAIR_CONNECTION_MODE] = mode
    clients = {}
    for child, route in zip(data[const.CONF_PAIR_CHILDREN], ("old", "hhc"), strict=True):
        child.update(
            {
                const.CONF_BED_TYPE: "intellibed",
                const.CONF_PROTOCOL_VARIANT: route,
                const.CONF_HAS_MASSAGE: False,
                const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
            }
        )
        child.pop("capabilities", None)
        client = MagicMock(spec=BleakClient)
        client.is_connected = True
        client.services = gatt(route)
        client.write_gatt_char = AsyncMock()
        client.start_notify = AsyncMock()
        client.stop_notify = AsyncMock()

        async def disconnect(c=client):
            c.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        clients[child[CONF_ADDRESS]] = client

    def device(_hass, address, *args, **kwargs):
        return BLEDevice(address, "Review Intellibed", {})

    async def establish(_class, device, *args, **kwargs):
        clients[device.address].is_connected = True
        return clients[device.address]

    mock_async_ble_device_from_address.side_effect = device
    mock_establish_connection.side_effect = establish
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Review pair",
        data=data,
        unique_id=data[const.CONF_PAIR_ID],
        version=4,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    try:
        for child, route in zip(data[const.CONF_PAIR_CHILDREN], ("old", "hhc"), strict=True):
            for client in clients.values():
                client.write_gatt_char.reset_mock()
            eid = registry.async_get_entity_id(
                "button", const.DOMAIN, f"{child[CONF_ADDRESS]}_intellibed_{route}_head_up"
            )
            assert eid, [
                e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
            ]
            await hass.services.async_call("button", "press", {"entity_id": eid}, blocking=True)
            assert clients[child[CONF_ADDRESS]].write_gatt_char.await_count == 1
            assert sum(client.write_gatt_char.await_count for client in clients.values()) == 1
            controller = pair.children[child[const.CONF_SIDE]].capability_controller
            assert isinstance(controller, IntellibedController)
            assert controller.profile.key == route
        stop = registry.async_get_entity_id(
            "button", const.DOMAIN, f"{data[const.CONF_PAIR_ID]}_stop_both"
        )
        if stop:
            for client in clients.values():
                client.write_gatt_char.reset_mock()
            with pytest.raises(HomeAssistantError):
                await hass.services.async_call(
                    "button", "press", {"entity_id": stop}, blocking=True
                )
            assert sum(client.write_gatt_char.await_count for client in clients.values()) == 0
        assert stop is None, f"Unsupported always-available parent STOP leaks as {stop}"
        if mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL:
            for client in clients.values():
                client.write_gatt_char.reset_mock()
            with pytest.raises(PairedSideError) as error:
                await pair.async_execute_controller_command(
                    lambda controller: controller.set_massage_timer(10), side=const.SIDE_RIGHT,
                )
            reason = error.value.side_errors[const.SIDE_RIGHT]
            assert isinstance(reason, HomeAssistantError)
            assert reason.translation_key == "intellibed_timer_concurrent"
            assert not any(client.write_gatt_char.await_count for client in clients.values())
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
