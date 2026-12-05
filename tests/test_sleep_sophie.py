"""Sleep Sophie 4.0 name routing, GATT selection and callback state."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.solace.controller import preset_selected
from custom_components.adjustable_bed.beds.solace.sleep_sophie import SleepSophieController
from custom_components.adjustable_bed.beds.solace.sophie_state import FOOT_LEVEL, HEAD_LEVEL
from custom_components.adjustable_bed.codec import ff_frame as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_SOLACE,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    SOLACE_VARIANT_SLEEP_SOPHIE,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profiles import sleep_sophie as app
from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION
from tests.state_helpers import state_writer


@pytest.mark.parametrize(
    ("name", "group", "queries"),
    (
        ("H-QMS-JQ-D-1520", "A", "1600097ec2 1f0009aec0 2800091f0e 310009cec9 3a0009bf0b"),
        ("KQ-MQ", "B", "1400035f05 1c0003dec7 2400035f0a 2c0003dec8 3a0009bf0b"),
        ("KQ2-H-MQ", "B", "1400035f05 1c0003dec7 2400035f0a 2c0003dec8 3a0009bf0b"),
        ("KQ-2-MQ", "C", "1800039f06 2000031ecb 2800039f09 3000031f0e 3800039ecc"),
        ("QMS-K12-MQ", "D", "1800039f06 2000031ecb 2800039f09 3000031f0e 3a0009bf0b"),
        ("430-U700-420-MQ", "E", "7600097edc 7f0009aede 640009ded9 6d00090edb 3a0009bf0b"),
        ("U700-730-MQ", "F", "640009ded9 6d00090edb 640009ded9 7f0009aede 3a0009bf0b"),
        ("QMS-444-1520", "G", "640009ded9 6d00090edb 7600097edc 7f0009aede 3a0009bf0b"),
        ("1520", "A", "1600097ec2 1f0009aec0 2800091f0e 310009cec9 3a0009bf0b"),
    ),
)
def test_frozen_query_order(name: str, group: str, queries: str) -> None:
    assert app.query_group(name) == group
    assert [frame.hex() for frame in app.QUERIES[group]] == [
        f"ffffffff0300{value}" for value in queries.split()
    ]


@pytest.fixture
async def session(hass):
    first = SimpleNamespace(uuid=codec.CHARACTERISTIC_UUID, handle=6, properties=["read", "notify"])
    last = SimpleNamespace(
        uuid=codec.CHARACTERISTIC_UUID, handle=10,
        properties=["write", "write-without-response", "notify"],
    )
    client = MagicMock(
        services=[SimpleNamespace(characteristics=[first]), SimpleNamespace(characteristics=[last])],
        write_gatt_char=AsyncMock(), start_notify=AsyncMock(), stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(return_value=bytearray(b"\x00\xaa")),
    )
    state = ControllerState()
    coordinator = MagicMock(
        hass=hass, client=client, controller_state=state, cancel_command=asyncio.Event(), ble_device_name="KQ-MQ",
    )
    coordinator.handle_controller_state_updates.side_effect = state_writer(state)
    controller = await create_controller(
        coordinator, BED_TYPE_SOLACE, SOLACE_VARIANT_SLEEP_SOPHIE, client
    )
    assert isinstance(controller, SleepSophieController)
    coordinator.controller = controller
    await controller.start_notify()
    try:
        yield controller, state, client, first, last
    finally:
        await controller.stop_notify()


async def test_profile_gatt_session_and_confirmed_memory(session) -> None:
    controller, state, client, first, last = session
    assert controller.supports_massage and controller.supports_light_timer
    assert not controller.supports_lights
    assert not controller.supports_clock_sync
    assert not controller.supports_synchro
    assert controller.alarm_capability is None
    assert [call.args[0] for call in client.start_notify.await_args_list] == [first, last]
    await controller._startup_step(None, controller._generation)
    client.read_gatt_char.assert_awaited_once_with(first)
    assert state[preset_selected("memory_1")] is True
    await controller.program_memory(1)
    assert state[preset_selected("memory_1")] is False
    await controller.program_memory(1)
    assert state[preset_selected("memory_1")] is True
    await controller.preset_memory(1)
    client.write_gatt_char.assert_awaited_with(
        last, bytes.fromhex("ffffffff050000a10a2e97"), response=False,
    )
    await controller.refresh()
    client.write_gatt_char.assert_awaited_with(
        last, bytes.fromhex("ffffffff0500000000d814"), response=False,
    )
    writes = client.write_gatt_char.await_count
    with pytest.raises(NotImplementedError):
        await controller.move_head_up()
    with pytest.raises(NotImplementedError):
        await controller.lights_on()
    assert client.write_gatt_char.await_count == writes

    notify = client.start_notify.await_args_list[1].args[1]
    notify(last, bytearray.fromhex("ffffffff0300310009cec9"))
    assert state[preset_selected("memory_2")] is False
    notify(last, bytearray.fromhex("000b"))
    assert state[preset_selected("memory_2")] is True
    notify(last, bytearray.fromhex("02210120"))
    assert state[HEAD_LEVEL] == 3 and FOOT_LEVEL not in state
    await controller.massage_head_up()
    assert state[HEAD_LEVEL] == 3
    client.write_gatt_char.assert_awaited_with(
        last, bytes.fromhex("ffffffff0500000010d6cc"), response=False,
    )
    notify(last, bytearray.fromhex("ffffffff050000001916caffffff0500050000c701"))
    assert state[LIGHT_TIMER_OPTION] is None
    await controller.set_light_timer("8 hours")
    assert state[LIGHT_TIMER_OPTION] == "8 hours"
    await controller.set_light_timer("8 hours")
    assert state[LIGHT_TIMER_OPTION] is None
    for call in client.write_gatt_char.await_args_list[-2:]:
        assert call.args[1] == bytes.fromhex("ffffffff050000001a56cb")

    def light_expired_during_write(*args, **kwargs):
        notify(last, bytearray.fromhex("ffffffff050000001a56cbffffff0500050000c701"))

    client.write_gatt_char.side_effect = light_expired_during_write
    await controller.set_light_timer("8 hours")
    assert state[LIGHT_TIMER_OPTION] is None
    client.write_gatt_char.side_effect = None
    await controller.set_light_timer("8 hours")
    assert state[LIGHT_TIMER_OPTION] is None

    notify(last, bytearray.fromhex("ffffffff050000af0a2af7"))
    assert state[preset_selected("memory_1")] is False
    notify(last, bytearray.fromhex("ffffffff050000af0a2af7ff"))
    assert state[preset_selected("anti_snore")] is True
    await controller.stop_notify()
    notify(last, bytearray.fromhex("011e"))
    assert state[HEAD_LEVEL] == 3


async def test_write_echo_is_delivered_before_early_replies(session) -> None:
    controller, state, client, _, last = session
    key = preset_selected("memory_1")
    state[key] = True
    query = bytes.fromhex("ffffffff03002400035f0a")
    client.write_gatt_char.side_effect = BleakError("Link rejected query")
    with pytest.raises(BleakError, match="Link rejected query"):
        await controller.write_command(query)
    assert state[key] is True

    def reply(*_args, **_kwargs):
        notify = client.start_notify.await_args_list[-1].args[1]
        notify(last, bytearray.fromhex("000a"))

    client.write_gatt_char.side_effect = reply
    await controller.write_command(query)
    assert state[key] is True


async def test_massage_prediction_preserves_new_reports_for_the_same_zone(session) -> None:
    controller, state, client, _, last = session
    notify = client.start_notify.await_args_list[-1].args[1]

    def report_levels(*_args, **_kwargs):
        notify(last, bytearray.fromhex("0120"))

    client.write_gatt_char.side_effect = report_levels
    await controller.massage_head_up()
    assert state[HEAD_LEVEL] == 3
    await controller.massage_foot_up()
    assert state[FOOT_LEVEL] == 1


async def test_cancelled_motion_settles_before_stop(session) -> None:
    controller, _, client, _, _ = session
    movement = bytes.fromhex("ffffffff05000000039701")
    started, complete_write = asyncio.Event(), asyncio.Event()
    delivered: list[bytes] = []

    async def transmit(_char, data, **_kwargs):
        if data == movement:
            started.set()
            await complete_write.wait()
        delivered.append(data)

    client.write_gatt_char.side_effect = transmit
    hold = asyncio.create_task(controller.hold_control("back_up", 1000))
    await started.wait()
    hold.cancel()
    await asyncio.sleep(0)
    assert delivered == []
    complete_write.set()
    with pytest.raises(asyncio.CancelledError):
        await hold
    assert delivered == [movement, codec.STOP]


async def test_address_placeholder_preserves_the_configured_query_name(hass) -> None:
    address = "AA:BB:CC:DD:EE:FF"
    entry = MockConfigEntry(domain=DOMAIN, data={
        "address": address,
        CONF_BED_TYPE: BED_TYPE_SOLACE,
        CONF_PROTOCOL_VARIANT: SOLACE_VARIANT_SLEEP_SOPHIE,
        CONF_BLE_DEVICE_NAME: "KQ-MQ",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._record_observed_ble_device_name(address)
    assert coordinator.ble_device_name == "KQ-MQ"
    assert entry.data[CONF_BLE_DEVICE_NAME] == "KQ-MQ"
