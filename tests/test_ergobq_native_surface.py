"""ErgoBQ card placement and native timer actions on the HA command scheduler."""

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components import cover as ha_cover
from homeassistant.components import select as ha_select
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.ergobq.controller import POSITIONS, SCHEDULES, SIDE
from custom_components.adjustable_bed.codec import ergobq as codec
from custom_components.adjustable_bed.command_scheduler import Delivery, delivered
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.select import (
    AdjustableBedControllerSelect,
    _select_entities_for,
)
from custom_components.adjustable_bed.services import async_register_services
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_ergobq import bed, frames


@pytest.fixture
async def native(hass, request):
    current = getattr(request, "param", False)
    ctrl, original, client, receive, _ = await bed(serial="010203040405", current=current)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="ErgoBQ",
        data={
            **original.entry.data,
            "address": original.address,
            "bed_type": "ergobq",
            "motor_count": 4,
            "has_massage": True,
            "disable_angle_sensing": True,
            "connection_mode": "always",
            **({const.CONF_PROTOCOL_VARIANT: const.ERGOBQ_VARIANT_1_9} if current else {}),
        },
    )
    entry.add_to_hass(hass)
    co = AdjustableBedCoordinator(hass, entry)
    co._client, co._controller, co._link_ready = client, ctrl, True
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    ctrl._coordinator = co
    try:
        yield co, ctrl, client, receive
    finally:
        co._client = client
        await co.async_shutdown()


@pytest.fixture
async def service_device(hass, native):
    co, _, _, _ = native
    hass.data.setdefault(const.DOMAIN, {})[co.entry.entry_id] = co
    co.entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=co.entry.entry_id, identifiers={(const.DOMAIN, co.address)},
    )
    await async_register_services(hass)
    try:
        yield device
    finally:
        co.entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
        hass.data[const.DOMAIN].pop(co.entry.entry_id)


def report(receive, *entries):
    receive(None, bytearray(codec.frame(5, b"".join(dp.encode() for dp in entries))))


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("confirmed_while_stopping", [False, True])
async def test_stop_during_side_write_fences_the_next_cover_service(
    hass, native, service_device, confirmed_while_stopping,
):
    co, controller, client, receive = native
    assert await async_setup_component(hass, "select", {})
    assert await async_setup_component(hass, "cover", {})
    spec = next(spec for spec in controller.controller_select_specs if spec.key == "ergobq_side")
    side = AdjustableBedControllerSelect(co, replace(spec, entity_registry_enabled_default=True))
    head = AdjustableBedCover(co, _build_cover_description(controller.motor_control_specs[0]))
    await hass.data[ha_select.DATA_COMPONENT].async_add_entities([side])
    await hass.data[ha_cover.DATA_COMPONENT].async_add_entities([head])

    route_write = codec.publish((codec.enumeration(9, 1),))
    full_query = codec.frame(2)
    stop_frame = codec.publish((codec.boolean(5, True),))
    route_started, settle = asyncio.Event(), asyncio.Event()
    full_reply = False

    async def write(_characteristic, packet, **_kwargs):
        if packet == route_write:
            route_started.set()
            await settle.wait()
        elif packet == full_query:
            report(receive, codec.enumeration(9, 0), codec.number(1, 28))
            if full_reply:
                report(receive, codec.enumeration(9, 0), codec.boolean(30, False),
                       *(codec.number(dp, 20) for dp in controller.axes))

    client.write_gatt_char.side_effect = write
    report(receive, codec.enumeration(9, 0), codec.number(1, 40))
    selection = asyncio.create_task(hass.services.async_call(
        "select", "select_option", {"entity_id": side.entity_id, "option": "b"}, blocking=True,
    ))
    await asyncio.wait_for(route_started.wait(), 1)
    active = co.command_scheduler.active
    assert active is not None
    stopping = asyncio.create_task(hass.services.async_call(
        const.DOMAIN, "stop_all", {"device_id": service_device.id}, blocking=True,
    ))
    await asyncio.wait_for(active.context.cancel_event.wait(), 1)
    if confirmed_while_stopping:
        report(receive, codec.enumeration(9, 1), codec.number(1, 25))
    settle.set()
    await stopping
    await asyncio.gather(selection, return_exceptions=True)
    expected = [route_write.hex(), stop_frame.hex()]
    assert frames(client) == expected

    async def tap():
        await hass.services.async_call("cover", "close_cover", {"entity_id": head.entity_id}, blocking=True)

    with virtual_clock():
        if confirmed_while_stopping:
            await tap()
            assert frames(client) == [*expected, codec.publish((codec.number(1, 24),)).hex()]
        else:
            report(receive, codec.enumeration(9, 0), codec.number(1, 28))
            with raises_key("ergobq_position_required"):
                await tap()
            assert frames(client) == [*expected, full_query.hex()]
            full_reply = True
            await tap()
            assert frames(client) == [
                *expected, full_query.hex(), full_query.hex(), codec.publish((codec.number(1, 19),)).hex(),
            ]
            assert co.controller_state[SIDE] == "a"
            assert co.controller_state[POSITIONS[1]] == 20


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("confirmation", ["record", "scalar", "full_state"])
@pytest.mark.parametrize("new_hour", [10, 11], ids=["identical-save", "changed-save"])
@pytest.mark.parametrize("save_early", [False, True], ids=["after-reply", "before-reply"])
async def test_confirmed_delete_ignores_earlier_save_echo_and_accepts_the_next_save(
    hass, native, service_device, confirmation, new_hour, save_early,
):
    co, controller, client, receive = native
    survivor = codec.custom_schedule(1, 2, 0, 8, 0)
    earlier = codec.custom_schedule(2, 2, 0, 9, 0)
    saved = codec.raw(41, codec.custom_schedule(2, 1, 0, 10, 0))
    deleted = codec.raw(41, codec.custom_schedule(2, 0, 0, 10, 0))
    recreated = codec.raw(41, codec.custom_schedule(2, 1, 0, new_hour, 0))
    report(receive, codec.raw(41, survivor + earlier))

    def tasks():
        return [row["task"] for row in co.controller_state[SCHEDULES]]

    async def action(status, hour=10):
        await hass.services.async_call(const.DOMAIN, "ergobq_schedule", {
            "device_id": [service_device.id], "task": 2, "status": status,
            "hour": hour, "minute": 0, "confirmed": True,
        }, blocking=True)

    with virtual_clock():
        await action(1)
        await action(0)
        if save_early:
            await action(1, new_hour)
        if confirmation == "full_state":
            async def query(_characteristic, packet, **_kwargs):
                if packet == codec.frame(2):
                    report(receive, codec.raw(41, survivor), codec.enumeration(9, 0), codec.boolean(30, False),
                           *(codec.number(dp, 20) for dp in controller.axes))

            client.write_gatt_char.side_effect = query
            await asyncio.sleep(1.01)
            client.write_gatt_char.side_effect = None
        else:
            report(receive, deleted if confirmation == "record" else codec.number(41, 2))
        assert tasks() == [1]
        if save_early:
            if new_hour != 10:
                report(receive, saved)
                assert tasks() == [1]
            report(receive, recreated)
            assert tasks() == [1, 2]
            assert co.controller_state[SCHEDULES][1]["time"] == f"{new_hour}:00"
        else:
            report(receive, saved)
            assert tasks() == [1]
            report(receive, saved)
            assert tasks() == [1]

        for _ in range(2):
            await action(1, new_hour)
            if new_hour != 10:
                report(receive, saved)
            report(receive, recreated)
            assert tasks() == [1, 2]
            report(receive, saved)
            assert tasks() == [1, 2]
            assert co.controller_state[SCHEDULES][1]["time"] == f"{new_hour}:00"


def timers(hass, co):
    return {
        e.entity_description.key: e
        for e in _select_entities_for(hass, co)
        if e.entity_description.key.endswith("timer")
    }


async def test_actual_cover_and_target_entities_share_each_motor_row(hass, native):
    co, ctrl, _, _ = native
    targets = {
        e.entity_description.key: e for e in _number_entities_for(hass, co)
    }
    for dp, spec in enumerate(ctrl.motor_control_specs, start=1):
        cover = AdjustableBedCover(co, _build_cover_description(spec))
        target = targets[f"controller_number_ergobq_target_{dp}"]
        assert cover.capability_attributes["card_motor"] == f"ergobq_motor_{dp}"
        assert all(
            target.capability_attributes[key] == value
            for key, value in cover.capability_attributes.items()
        )
    assert not any("minutes" in key for key in targets)


async def test_the_anti_snore_position_has_the_name_from_the_app(native):
    specs = {spec.key: spec for spec in native[0].controller.controller_button_specs}
    assert specs["ergobq_recall_sleep_aid"].translation_key == "preset_anti_snore"
    assert specs["ergobq_scene_7_sleep_aid"].translation_placeholders == {"preset": "Anti-snore"}
    restore = specs["ergobq_scene_8_sleep_aid"]
    assert restore.translation_key == "ergobq_restore_default"  # "Save" is another button.
    assert restore.requires_confirmation


async def test_native_timers_use_reported_state_and_proven_per_zone_options(hass, native):
    co, ctrl, client, receive = native
    controls = timers(hass, co)
    assert set(controls) == {
        "light_timer", "controller_select_ergobq_head_timer", "controller_select_ergobq_legs_timer",
    }
    light = controls["light_timer"]
    head = controls["controller_select_ergobq_head_timer"]
    legs = controls["controller_select_ergobq_legs_timer"]
    assert light.options == [f"{v} min" for v in range(121)]
    assert head.options == legs.options == [f"{v} min" for v in range(61)]
    assert all(e.current_option is None for e in controls.values())
    assert not head.available and not legs.available
    with raises_key("ergobq_massage_state_required"):
        await head.async_select_option("15 min")
    client.write_gatt_char.assert_not_awaited()
    report(
        receive,
        codec.raw(12, codec.Massage(True, 3, 1, 10).encode()),
        codec.raw(14, codec.Massage(False, 2, 0, 20).encode()),
        codec.number(53, 30),
    )
    assert head.available and legs.available
    assert [light.current_option, head.current_option, legs.current_option] == [
        "30 min", "10 min", "20 min",
    ]
    await light.async_select_option("120 min")
    await head.async_select_option("0 min")
    await legs.async_select_option("60 min")
    assert frames(client) == [
        codec.publish((codec.number(53, 120),)).hex(),
        codec.publish((codec.raw(12, codec.Massage(True, 3, 1, 0).encode()),)).hex(),
        codec.publish((codec.raw(14, codec.Massage(False, 2, 0, 60).encode()),)).hex(),
    ]
    # A command does not invent a report, power change, or edit to the other zone.
    assert [light.current_option, head.current_option, legs.current_option] == [
        "30 min", "10 min", "20 min",
    ]
    report(receive, codec.raw(54, bytes([1, 50, 10, 20, 30, 120])))
    assert light.current_option == "120 min"
    report(receive, codec.number(53, 121))
    assert light.current_option is None
    client.write_gatt_char.reset_mock()
    for entity, option in ((light, "121 min"), (head, "61 min"), (legs, "Off")):
        with raises_key("option_unavailable"):
            await entity.async_select_option(option)
    client.write_gatt_char.assert_not_awaited()
    ctrl.on_disconnect()
    assert all(e.current_option is None for e in controls.values())
    assert not head.available and not legs.available


async def test_timer_cancel_before_gatt_marks_no_delivery(native):
    co, _, client, _ = native
    results = []

    async def command(c):
        with delivered(results.append):
            co.cancel_command.set()
            await c.set_light_timer("15 min")

    await co.async_execute_controller_command(command)
    assert results == [Delivery.NONE]
    client.write_gatt_char.assert_not_awaited()


async def test_cancelled_timer_settles_on_original_link_without_replay_or_fake_state(native):
    from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION

    co, _, client, receive = native
    writing, finish = asyncio.Event(), asyncio.Event()
    results = []

    async def send(*_args, **_kwargs):
        writing.set()
        await finish.wait()

    async def command(c):
        with delivered(results.append):
            await c.set_light_timer("45 min")

    client.write_gatt_char.side_effect = send
    task = asyncio.create_task(co.async_execute_controller_command(command))
    await asyncio.wait_for(writing.wait(), 1)
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    replacement = AsyncMock()
    replacement.is_connected = True
    co._client = replacement
    receive(None, bytearray(codec.frame(5, codec.number(53, 45).encode())))
    assert co.controller_state.get(LIGHT_TIMER_OPTION) is None
    finish.set()
    await asyncio.gather(task, return_exceptions=True)
    assert results == [Delivery.SENT]
    assert frames(client) == [codec.publish((codec.number(53, 45),)).hex()]
    replacement.write_gatt_char.assert_not_awaited()
    assert co.controller_state.get(LIGHT_TIMER_OPTION) is None
