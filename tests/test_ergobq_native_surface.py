"""ErgoBQ card placement and native timer actions on the HA command scheduler."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.components import cover as ha_cover
from homeassistant.components import select as ha_select
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import (
    _async_ensure_paired_device_registry,
    _build_paired_children,
    const,
)
from custom_components.adjustable_bed.beds.ergobq.controller import (
    DIY_REMAINING,
    MASSAGE_FIELDS,
    POSITIONS,
    SCHEDULE_COUNT,
    SCHEDULES,
    SIDE,
)
from custom_components.adjustable_bed.codec import ergobq as codec
from custom_components.adjustable_bed.command_scheduler import Delivery, delivered
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.profiles.ergobq import PRODUCT_LAYOUTS
from custom_components.adjustable_bed.select import (
    AdjustableBedControllerSelect,
    _select_entities_for,
)
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.services import async_register_services
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.test_ergobq import bed, frames


@pytest.fixture
async def native(hass, request):
    layout = getattr(request, "param", False)
    product = {"product_type": layout} if isinstance(layout, str) else {}
    ctrl, original, client, receive, _ = await bed(
        serial="010203040405", current=bool(layout), entry_data=product,
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="ErgoBQ",
        data={
            **original.entry.data,
            "address": original.address,
            "bed_type": "ergobq",
            "motor_count": len(ctrl.axes),
            "has_massage": True,
            "disable_angle_sensing": True,
            "connection_mode": "always",
            **({const.CONF_PROTOCOL_VARIANT: const.ERGOBQ_VARIANT_1_9} if layout else {}),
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


def prepare_reconnect_client(client):
    tx = SimpleNamespace(uuid=codec.WRITE, properties=["write"], descriptors=[], handle=1)
    rx = SimpleNamespace(uuid=codec.NOTIFY, properties=["notify"], descriptors=[], handle=2)
    service = SimpleNamespace(uuid=codec.SERVICE, characteristics=[tx, rx])
    client.services = MagicMock()
    client.services.__iter__.return_value = [service]
    client.services.get_service.side_effect = {codec.SERVICE: service}.get
    client.start_notify, client.stop_notify = AsyncMock(), AsyncMock()
    client.mtu_size = 247
    return rx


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


@pytest.mark.parametrize("native", list(PRODUCT_LAYOUTS), indirect=True)
async def test_19_schedule_actions_and_feedback_reach_each_layout(hass, native, service_device):
    co, controller, client, receive = native
    sensors = {
        spec.key: AdjustableBedControllerStateSensor(co, spec)
        for spec in controller.controller_state_sensor_specs
    }

    def notify(packet):
        receive(None, bytearray.fromhex(packet))

    async def schedule(status, **data):
        await hass.services.async_call(const.DOMAIN, "ergobq_schedule", {
            "device_id": service_device.id, "task": 3, "status": status, **data,
        }, blocking=True)

    def schedule_collection(program_hex):
        report(receive, codec.raw(41, bytes.fromhex("030292152501" + program_hex + "0402000a1e010e")))

    notify("55aa0005001c29000018030292152500010701000103011d010103390149127ee42a5978")
    schedules = sensors[SCHEDULE_COUNT]
    assert schedules.native_value == 1
    assert schedules.extra_state_attributes[SCHEDULES] == [{
        "task": 3, "enabled": True, "time": "21:37",
        "weekdays": ["sunday", "wednesday", "saturday"], "kind": "custom",
        "position": True, "scene": "reading", "massage": True, "sync_massage": False,
        "head": {"on": True, "intensity": 3, "mode": "pulse", "minutes": 29},
        "legs": {"on": True, "intensity": 1, "mode": "intermittent", "minutes": 57},
        "light": {"on": True, "brightness": 73, "red": 18, "green": 126, "blue": 228, "minutes": 42},
    }]
    await schedule(2, kind="reported")
    assert frames(client)[-1] == "55aa0004001c29000018030292152500010701000103011d010103390149127ee42a99e9"
    await schedule(
        2, kind="custom", hour=21, minute=37, weekdays=["sunday", "wednesday", "saturday"],
        position=True, scene="reading", massage=True, sync_massage=True,
        head={"on": True, "intensity": 3, "mode": "pulse", "minutes": 29},
        legs={"on": True, "intensity": 3, "mode": "pulse", "minutes": 29},
        light={"on": True, "brightness": 73, "red": 18, "green": 126, "blue": 228, "minutes": 42},
    )
    assert frames(client)[-1] == "55aa0004001c29000018030292152500010701010103011d0103011d0149127ee42a22d4"
    await schedule(2, kind="custom", hour=21, minute=37, scene="none")
    assert codec.parse_dps(codec.parse_frame(bytes.fromhex(frames(client)[-1])).payload)[41][7] == 255

    notify("55aa0005002e2900002a0102000a1e010b0202000a1e010c0302000a1e010d0402000a1e010e0502000a1e010f0102000a1e0110ddc0")
    assert schedules.native_value == 5
    assert [row["mode"] for row in schedules.extra_state_attributes[SCHEDULES]] == [11, 12, 13, 14, 15]
    notify("55aa00050018290000140102000a1e010b0300000000990102000a1e010c1901")
    assert [row["task"] for row in schedules.extra_state_attributes[SCHEDULES]] == [1, 2, 4, 5]

    await schedule(2, kind="diy", hour=21, minute=37, weekdays=["sunday", "wednesday", "saturday"],
                   mode=49, mode_type=0, program_hex="310100050000")
    initial = {"mode": 49, "mode_type": None, "program_hex": "310100070000"}
    schedule_collection("310100050000")
    hex_match = {"mode": 50, "mode_type": 2, "program_hex": " 31 01 00 05 00 00 "}
    id_match = {"mode": 49, "mode_type": 2, "program_hex": "310100060000"}
    await schedule(2, kind="reported", mode_type=1, catalog=[hex_match, id_match])
    assert frames(client)[-1] == "55aa000400102900000c03029215250131010006000026ea"
    await schedule(2, kind="reported", mode_type=1, catalog=[hex_match])
    assert frames(client)[-1] == "55aa000400102900000c030292152501310100050000261a"
    await schedule(2, kind="diy", hour=21, minute=37, weekdays=["sunday", "wednesday", "saturday"],
                   mode_type=None, program_hex="31 01 00 05 00 00", catalog=[
                       {"mode": 49, "mode_type": 0, "program_hex": "310100050000"},
                   ])
    assert frames(client)[-1] == "55aa000400102900000c030292152501310100050000261a"
    await schedule(2, kind="reported", catalog=[initial])
    assert frames(client)[-1] == "55aa000400102900000c030292152501310100070000e6bb"
    saved = {"mode": 11, "mode_type": None, "program_hex": "0b0100050000"}
    schedule_collection("0b")
    before = frames(client)
    for status in (1, 2):
        with raises_key("ergobq_request_invalid"):
            await schedule(status, kind="reported", refreshed_catalog=[saved])
    with raises_key("confirmation_required"):
        await schedule(0, kind="reported", refreshed_catalog=[saved])
    assert frames(client) == before
    for program_hex, refresh, expected in (
        (None, saved, "55aa000400102900000c0300921525010b0100050000c414"),
        ("0b0100060000", {**saved, "program_hex": "  "}, "55aa000400102900000c0300921525010b0100060000c4e4"),
        (None, {**saved, "program_hex": " "}, "55aa0004000b290000070300921525010b075a"),
    ):
        schedule_collection("0b")
        initial_catalog = [{"mode": 11, "mode_type": 1, "program_hex": program_hex}] if program_hex else []
        await schedule(0, kind="reported", catalog=initial_catalog, refreshed_catalog=[refresh], confirmed=True)
        assert frames(client)[-1] == expected
    await schedule(0, kind="diy", hour=21, minute=37, weekdays=["sunday", "wednesday", "saturday"],
                   confirmed=True)
    assert frames(client)[-1] == "55aa0004000b290000070300921525010b075a"
    await schedule(0, kind="diy", hour=21, minute=37, weekdays=["sunday", "wednesday", "saturday"],
                   mode=None, confirmed=True)
    assert frames(client)[-1] == "55aa0004001c2900001803009215250000ff000000000000000000000064ffffff002f42"
    report(receive, codec.number(41, 3))


@pytest.mark.parametrize("native", list(PRODUCT_LAYOUTS), indirect=True)
async def test_19_program_playback_and_massage_feedback_reach_each_layout(hass, native, service_device):
    co, controller, client, receive = native
    sensors = {
        spec.key: AdjustableBedControllerStateSensor(co, spec)
        for spec in controller.controller_state_sensor_specs
    }

    def notify(packet):
        receive(None, bytearray.fromhex(packet))

    async def program(mode, **data):
        await hass.services.async_call(const.DOMAIN, "ergobq_diy", {
            "device_id": service_device.id, "mode": mode, **data,
        }, blocking=True)

    timer = sensors[DIY_REMAINING]
    with virtual_clock():
        notify("55aa000500083d000004310400104f6d")  # Custom feedback without a known selection.
        assert timer.native_value is None
        before = frames(client)
        with raises_key("ergobq_request_invalid"):
            await program(49, program_hex="   ")
        assert frames(client) == before
        await program(49, program_hex="3102003c0700030218251309aabb02a4122d5a112233012c00050000")
        assert frames(client)[-1] == "55aa000400283d000004310000003c00001c3102003c0700030218251309aabb02a4122d5a112233012c00050000cdf0"
        notify("55aa000500203c00001c3102003c0700030218251309aabb02a4122d5a112233012c00050000cba1")
        segment = controller.protocol_diagnostics["program"]["segments"][0]
        assert segment == {
            "seconds": 60, "mask": 7,
            "motor": {"parts": 3, "mode": 2, "speed": 24, "positions": (37, 19, 9)},
            "vibration": {"parts": 2, "intensity": 10, "mode": 4},
            "light": {"fade": True, "on": True, "start_brightness": 45, "end_brightness": 90,
                      "rgb": (17, 34, 51), "seconds": 300},
        }
        notify("55aa000500083d00000431040000836c")
        assert timer.native_value is None
        notify("55aa000500083d000004310400104f6d")
        assert timer.native_value == 16
        assert timer.extra_state_attributes["ergobq_program"] == {"mode": 49, "segment": 4, "total_seconds": 16}
        await program(11)
        assert frames(client)[-1] == "55aa000400083d0000040b0000006625"
        notify("55aa000500083d000004310400104f6d")  # The cached custom choice can still report.
        assert timer.native_value == 16
        notify("55aa000500083d0000040b0201020b00")
        notify("55aa000500083d0000040b0200029b01")
        assert timer.native_value == 2
        assert timer.extra_state_attributes["ergobq_program"]["total_seconds"] == 258
        notify("55aa000500083d0000040c040010e360")
        assert timer.native_value == 2
        # A different unrecognized mode preserves the display only. A global
        # stop needs matching feedback again.
        await program(11)
        assert frames(client)[-1] == "55aa000400083d0000040b0000006625"
        notify("55aa000500083d0000040b0200029b01")
        await program(11)
        assert frames(client)[-1] == "55aa000400083d000004030000000627"
        notify("55aa000500053d00000103b5dc")
        assert timer.native_value == 0
        notify("55aa000500083d0000040b0300025b50")
        before = frames(client)
        await asyncio.sleep(1.01)
        assert timer.native_value == 1
        await asyncio.sleep(1)
        assert timer.native_value == 0
        assert timer.extra_state_attributes["ergobq_program"] == {"mode": None, "segment": None, "total_seconds": 1}
        assert frames(client) == before

    report(receive, codec.raw(12, bytes.fromhex("01010103")), codec.raw(14, bytes.fromhex("0101020a")))
    notify("55aa0005001010020004000000f711020004fffffff92f78")
    assert sensors[MASSAGE_FIELDS["head", "remaining"]].native_value == 180
    assert sensors[MASSAGE_FIELDS["legs", "remaining"]].native_value == 0
    report(receive, codec.raw(12, bytes.fromhex("00010103")), codec.raw(14, bytes.fromhex("01010202")))
    notify("55aa00050010100200040000004d1102000400000082bf32")
    assert sensors[MASSAGE_FIELDS["head", "remaining"]].native_value == 0
    assert sensors[MASSAGE_FIELDS["legs", "remaining"]].native_value == 120


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("outcome", [
    "reported", "missing", "stop", "ready-reported", "ready-stop", "ready-disconnect",
])
async def test_reported_edit_waits_for_authorized_startup_after_idle_disconnect(
    hass, native, service_device, mock_coordinator_connected, mock_bleak_client, outcome,
):
    co, offline, _, _ = native
    assert await co.async_disconnect(reason="idle_timeout")
    co._offline_controller = offline
    client = mock_bleak_client
    rx = prepare_reconnect_client(client)
    queried = asyncio.Event()
    saved = codec.raw(41, bytes.fromhex("0302921525010b"))

    async def write(_characteristic, packet, **_kwargs):
        receive = client.start_notify.await_args.args[1]
        if packet == codec.auth("12"):
            receive(rx, bytearray.fromhex("55aa00030001011bc6"))
        elif packet == codec.frame(2):
            queried.set()
            report(
                receive, codec.enumeration(9, 0), codec.boolean(30, False),
                *(codec.number(axis, 20) for axis in offline.axes),
            )
            if outcome == "ready-reported":
                report(receive, codec.number(41, 5))
            if outcome == "reported":
                asyncio.get_running_loop().call_later(0.05, report, receive, saved)

    client.write_gatt_char = AsyncMock(side_effect=write)
    try:
        with virtual_clock():
            async def edit():
                await hass.services.async_call(const.DOMAIN, "ergobq_schedule", {
                    "device_id": service_device.id, "kind": "reported", "task": 3, "status": 1,
                }, blocking=True)

            if outcome.startswith("ready-"):
                assert await co.async_connect()
                assert co.ready_connection_generation is not None
                pending = asyncio.create_task(edit())
                async with asyncio.timeout(1):
                    while co.command_scheduler.active is None and not pending.done():
                        await asyncio.sleep(0)
                if pending.done():
                    await pending
                assert not pending.done()
                if outcome == "ready-reported":
                    report(client.start_notify.await_args.args[1], saved)
                    await pending
                elif outcome == "ready-stop":
                    await hass.services.async_call(
                        const.DOMAIN, "stop_all", {"device_id": service_device.id}, blocking=True,
                    )
                    await asyncio.gather(pending, return_exceptions=True)
                else:
                    assert await co.async_disconnect(reason="intentional")
                    await asyncio.gather(pending, return_exceptions=True)
            elif outcome == "reported":
                await edit()
            if outcome in ("reported", "ready-reported"):
                assert frames(client)[-1] == "55aa0004000b290000070301921525010bd65b"
            elif outcome == "missing":
                with raises_key("ergobq_schedule_state_required"):
                    await edit()
            elif outcome == "stop":
                pending = asyncio.create_task(edit())
                await queried.wait()
                await hass.services.async_call(
                    const.DOMAIN, "stop_all", {"device_id": service_device.id}, blocking=True,
                )
                await asyncio.gather(pending, return_exceptions=True)

            assert frames(client).count(codec.frame(2).hex()) == 1
            if outcome not in ("reported", "ready-reported"):
                assert not any(bytes.fromhex(frame)[6:7] == b"\x29" for frame in frames(client))
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("replacement", [False, True], ids=["deleted", "recreated-identically"])
async def test_reported_schedule_cannot_write_after_task_changes_at_gatt_lane(
    hass, native, service_device, replacement,
):
    _, controller, client, receive = native
    saved = codec.raw(41, bytes.fromhex("0302921525010b"))
    report(receive, saved)
    async with controller._ble_lock:
        edit = asyncio.create_task(hass.services.async_call(const.DOMAIN, "ergobq_schedule", {
            "device_id": service_device.id, "kind": "reported", "task": 3, "status": 1,
        }, blocking=True))
        async with asyncio.timeout(1):
            while not controller._ble_lock._waiters:
                await asyncio.sleep(0)
        report(receive, codec.number(41, 3))
        if replacement:
            report(receive, codec.raw(41, saved.value + bytes.fromhex("0402000a1e010e")))
    with raises_key("bed_changed"):
        await edit
    assert frames(client) == []


@pytest.mark.parametrize("native", [True], indirect=True)
async def test_unidentified_saved_countdown_is_visible_and_cannot_toggle(hass, native, service_device):
    co, _, client, receive = native
    with virtual_clock():
        report(receive, codec.raw(61, bytes.fromhex("0b020002")))
        assert co.controller_state[DIY_REMAINING] == 2
        await hass.services.async_call(const.DOMAIN, "ergobq_diy", {
            "device_id": service_device.id, "mode": 11,
        }, blocking=True)
        assert frames(client) == ["55aa000400083d0000040b0000006625"]
        await asyncio.sleep(2.01)
        assert co.controller_state[DIY_REMAINING] == 0
        assert len(frames(client)) == 1


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize(
    ("delay", "new_report", "remaining"),
    [
        (0, None, 5), (1.1, None, 4), (1.1, "03000000", 0), (1.1, "3102000a", 10),
        (1.1, "0d010000", 4), (0, "0d010002", 5),
    ],
)
async def test_failed_final_program_chunk_restores_the_running_countdown(
    hass, native, service_device, delay, new_report, remaining
):
    co, controller, client, receive = native
    initial = bytes.fromhex("310100050000")
    upload = bytes.fromhex("3201003c8002210502aabb990000")

    async def run(mode, program):
        await hass.services.async_call(const.DOMAIN, "ergobq_diy", {
            "device_id": service_device.id, "mode": mode, "program_hex": program.hex(),
        }, blocking=True)

    with virtual_clock():
        await run(49, initial)
        report(receive, codec.raw(61, bytes.fromhex("31020005")))
        controller.profile = replace(controller.profile, attempts=1)
        client.mtu_size = 23

        async def reject_final(_characteristic, chunk, **_kwargs):
            if not chunk.startswith(b"\x55\xaa"):
                report(receive, codec.raw(61, bytes.fromhex("32030001")))
                await asyncio.sleep(delay)
                if new_report:
                    report(receive, codec.raw(61, bytes.fromhex(new_report)))
                raise BleakError("Final chunk rejected")

        client.write_gatt_char.side_effect = reject_final
        with raises_key("bluetooth_command_failed"):
            await run(50, upload)
        assert co.controller_state[DIY_REMAINING] == remaining
        if new_report and new_report.startswith("0d"):
            assert controller.diy_reselection(49, initial) is None
        client.mtu_size = 247
        client.write_gatt_char.side_effect = None
        await run(50, upload)
        assert frames(client)[-1] == "55aa0004001a3d000004320000003c00000e3201003c8002210502aabb990000396d"


@pytest.mark.parametrize("native", [True], indirect=True)
async def test_queued_reselection_cannot_turn_into_a_start(hass, native, service_device):
    _, controller, client, receive = native
    data = {"device_id": service_device.id, "mode": 11}

    async def select():
        await hass.services.async_call(const.DOMAIN, "ergobq_diy", data, blocking=True)

    await select()
    report(receive, codec.raw(61, bytes.fromhex("0b020005")))
    async with controller._ble_lock:
        reselect = asyncio.create_task(select())
        async with asyncio.timeout(1):
            while not controller._ble_lock._waiters:
                await asyncio.sleep(0)
        report(receive, codec.raw(61, b"\x03"))
    with raises_key("bed_changed"):
        await reselect
    assert frames(client) == ["55aa000400083d0000040b0000006625"]


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("action", ["schedule", "reselection"])
@pytest.mark.parametrize("changed", [False, True], ids=["same-report", "changed-report"])
async def test_rejected_first_write_rechecks_report_before_retry(hass, native, service_device, action, changed):
    _, _, client, receive = native
    device = {"device_id": service_device.id}
    saved = codec.raw(41, bytes.fromhex("0302921525010b"))
    if action == "schedule":
        report(receive, saved)
        name = "ergobq_schedule"
        data = {**device, "kind": "reported", "task": 3, "status": 0, "confirmed": True}
        expected = "55aa0004000b290000070300921525010b075a"
    else:
        name = "ergobq_diy"
        data = {**device, "mode": 11}
        await hass.services.async_call(const.DOMAIN, name, data, blocking=True)
        report(receive, codec.raw(61, bytes.fromhex("0b020005")))
        expected = "55aa000400083d000004030000000627"

    client.write_gatt_char.reset_mock()

    async def reject_first(_characteristic, packet, **_kwargs):
        if client.write_gatt_char.await_count == 1:
            if action == "schedule":
                record = codec.raw(41, bytes.fromhex("0302000800011d")) if changed else saved
            else:
                record = codec.raw(61, bytes.fromhex("03" if changed else "0b020004"))
            report(receive, record)
            raise BleakError("First GATT write rejected")
        assert packet.hex() == expected

    client.write_gatt_char.side_effect = reject_first
    with virtual_clock():
        if changed:
            with raises_key("bed_changed"):
                await hass.services.async_call(const.DOMAIN, name, data, blocking=True)
        else:
            await hass.services.async_call(const.DOMAIN, name, data, blocking=True)
            if action == "schedule":
                report(receive, codec.number(41, 3))
    assert frames(client) == [expected] * (1 if changed else 2)


@pytest.mark.parametrize(("side", "status", "outcome"), [
    (const.SIDE_RIGHT, 1, "edit"),
    (const.SIDE_RIGHT, 0, "echo"),
    (const.SIDE_RIGHT, 0, "late-echo"),
    (const.SIDE_RIGHT, 0, "fallback"),
    (const.SIDE_RIGHT, 0, "fallback-silent"),
    (const.SIDE_RIGHT, 0, "direct-delete"),
    (const.SIDE_RIGHT, 0, "stop"),
    (const.SIDE_RIGHT, 0, "disconnect"),
    (const.SIDE_BOTH, 1, "edit"),
])
async def test_reported_edit_reuses_sequential_pair_startup_link(
    hass, mock_coordinator_connected, mock_establish_connection, mock_bleak_client, side, status, outcome,
):
    left_controller, original, left_client, _, _ = await bed(current=True)
    child_data = {
        **original.entry.data,
        const.CONF_BED_TYPE: const.BED_TYPE_ERGOBQ,
        const.CONF_PROTOCOL_VARIANT: const.ERGOBQ_VARIANT_1_9,
        const.CONF_MOTOR_COUNT: 4,
        const.CONF_DISABLE_ANGLE_SENSING: True,
    }
    left_address, right_address = "AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Split bed", version=5, unique_id="ergobq_pair",
        data={
            **child_data,
            const.CONF_PAIR_ID: "ergobq_pair",
            const.CONF_PAIR_MODE: const.PAIR_MODE_SEPARATE_ADDRESS,
            const.CONF_PAIR_MEMBER_ADDRESSES: [left_address, right_address],
            CONF_PAIR_CONNECTION_MODE: const.PAIR_CONNECTION_MODE_SEQUENTIAL,
            const.CONF_PAIR_CHILDREN: [
                {**child_data, const.CONF_SIDE: const.SIDE_LEFT, CONF_ADDRESS: left_address},
                {**child_data, const.CONF_SIDE: const.SIDE_RIGHT, CONF_ADDRESS: right_address},
            ],
        },
    )
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(hass, entry, _build_paired_children(hass, entry))
    assert pair.connection_mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL
    left = pair.children[const.SIDE_LEFT]
    left_controller._coordinator = left
    left._client, left._controller, left._link_ready = left_client, left_controller, True
    left_client.disconnect.side_effect = lambda: setattr(left_client, "is_connected", False)
    _async_ensure_paired_device_registry(hass, entry, pair)
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, pair.pair_id), entry.entry_id,
    )
    assert device is not None
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = pair
    await async_register_services(hass)

    right_client = mock_bleak_client
    rx = prepare_reconnect_client(right_client)
    right = pair.children[const.SIDE_RIGHT]
    delete_sent = asyncio.Event()
    deleted_at = None
    query_times = []

    async def write(_characteristic, packet, **_kwargs):
        nonlocal deleted_at
        receive = right_client.start_notify.await_args.args[1]
        if packet == codec.auth("12"):
            receive(rx, bytearray.fromhex("55aa00030001011bc6"))
        elif packet == codec.frame(2):
            loop = asyncio.get_running_loop()
            query_times.append(loop.time())
            if deleted_at is None:
                loop.call_later(0.05, report, receive, codec.raw(41, bytes.fromhex("0302921525010b")))
            elif outcome != "fallback-silent":
                assert right.is_connected
                report(receive, codec.enumeration(9, 0), codec.boolean(30, False),
                       *(codec.number(axis, 20) for axis in (1, 2, 3, 4)))
        elif packet[3] == 4 and status == 0:
            deleted_at = asyncio.get_running_loop().time()
            delete_sent.set()
            if outcome == "echo":
                report(receive, codec.number(41, 3))
            elif outcome == "late-echo":
                asyncio.get_running_loop().call_later(0.25, report, receive, codec.number(41, 3))

    right_client.write_gatt_char = AsyncMock(side_effect=write)
    try:
        assert not pair.children[const.SIDE_RIGHT].is_connected
        request = {
            "device_id": device.id, "side": side, "kind": "reported",
            "task": 3, "status": status, "confirmed": True,
        }
        if outcome == "direct-delete":
            request.update(kind="diy", mode=11, hour=21, minute=37, weekdays=["sunday", "wednesday", "saturday"])
        with virtual_clock():
            if side == const.SIDE_RIGHT:
                edit = hass.services.async_call(const.DOMAIN, "ergobq_schedule", request, blocking=True)
                if outcome in ("stop", "disconnect"):
                    pending = asyncio.create_task(edit)
                    await delete_sent.wait()
                    assert right.is_connected and not pending.done()
                    if outcome == "stop":
                        await hass.services.async_call(
                            const.DOMAIN, "stop_all",
                            {"device_id": device.id, "side": const.SIDE_RIGHT}, blocking=True,
                        )
                    else:
                        assert await right.async_disconnect(reason="intentional")
                    await asyncio.gather(pending, return_exceptions=True)
                else:
                    await edit
                assert mock_establish_connection.await_count == 1
                writes = frames(right_client)
                assert [bytes.fromhex(frame)[3] for frame in writes[:5]] == [3, 12, 0, 2, 4]
                assert writes[4] == {
                    0: "55aa0004000b290000070300921525010b075a",
                    1: "55aa0004000b290000070301921525010bd65b",
                }[status]
                if outcome in ("fallback", "fallback-silent", "direct-delete"):
                    assert len(query_times) == 2
                    assert query_times[1] - deleted_at == pytest.approx(1)
                    assert writes[5:] == [codec.frame(2).hex()]
                else:
                    assert len(query_times) == 1
                if outcome == "late-echo":
                    assert asyncio.get_running_loop().time() == pytest.approx(deleted_at + 0.25)
                elif outcome == "fallback-silent":
                    assert asyncio.get_running_loop().time() == pytest.approx(deleted_at + 2)
                right_client.disconnect.assert_awaited_once()
                left_client.disconnect.assert_awaited_once()
            else:
                with raises_key("live_capabilities_sequential"):
                    await hass.services.async_call(const.DOMAIN, "ergobq_schedule", request, blocking=True)
                mock_establish_connection.assert_not_awaited()
                left_client.disconnect.assert_not_awaited()
        left_client.write_gatt_char.assert_not_awaited()
    finally:
        await pair.async_shutdown()
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
        hass.data[const.DOMAIN].pop(entry.entry_id)


@pytest.mark.parametrize("native", [True], indirect=True)
async def test_queued_reselection_cannot_stop_a_successful_replacement_upload(hass, native, service_device):
    co, _, client, receive = native
    device = {"device_id": service_device.id}

    async def select(mode, **fields):
        await hass.services.async_call(const.DOMAIN, "ergobq_diy", {**device, "mode": mode, **fields}, blocking=True)

    await select(11)
    report(receive, codec.raw(61, bytes.fromhex("0b020005")))
    started, allow_delivery = asyncio.Event(), asyncio.Event()
    program = "310100050000"

    async def hold_upload(_characteristic, packet, **_kwargs):
        if packet[10] == 49:
            started.set()
            await allow_delivery.wait()

    client.write_gatt_char.side_effect = hold_upload
    upload = asyncio.create_task(select(49, program_hex=program))
    await asyncio.wait_for(started.wait(), 1)
    active = co.command_scheduler.active
    assert active is not None
    reselect = asyncio.create_task(select(11))
    try:
        await asyncio.wait_for(active.context.cancel_event.wait(), 1)
    finally:
        allow_delivery.set()
    await upload
    with raises_key("bed_changed"):
        await reselect
    assert len(frames(client)) == 2
    assert codec.parse_dps(codec.parse_frame(bytes.fromhex(frames(client)[-1])).payload)[61] == bytes.fromhex("31000000")


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("new_report_seen", [False, True], ids=["before-replacement-feedback", "after-replacement-feedback"])
async def test_old_saved_program_report_cannot_authorize_termination(hass, native, service_device, new_report_seen):
    _, _, client, receive = native
    device = {"device_id": service_device.id}

    async def select(mode):
        await hass.services.async_call(const.DOMAIN, "ergobq_diy", {**device, "mode": mode}, blocking=True)

    with virtual_clock():
        await select(11)
        report(receive, codec.raw(61, bytes.fromhex("0b020005")))
        await select(12)
        if new_report_seen:
            report(receive, codec.raw(61, bytes.fromhex("0c020009")))
        report(receive, codec.raw(61, bytes.fromhex("0b020004")))
        await select(11)
        assert frames(client)[-1] == "55aa000400083d0000040b0000006625"
        report(receive, codec.raw(61, bytes.fromhex("0b00000a")))
        await select(11)
        assert frames(client)[-1] == "55aa000400083d000004030000000627"


@pytest.mark.parametrize("native", [True], indirect=True)
async def test_latest_saved_feedback_can_rearm_a_toggle_after_a_conflicting_report(hass, native, service_device):
    _, _, client, receive = native

    async def select(mode):
        await hass.services.async_call(
            const.DOMAIN, "ergobq_diy", {"device_id": service_device.id, "mode": mode}, blocking=True,
        )

    with virtual_clock():
        await select(11)
        report(receive, codec.raw(61, bytes.fromhex("0b020006")))
        await select(12)
        report(receive, codec.raw(61, bytes.fromhex("0b020001")))
        await asyncio.sleep(1.01)
        report(receive, codec.raw(61, bytes.fromhex("0c000007")))
        await select(12)
        assert frames(client)[-1] == "55aa000400083d000004030000000627"
        report(receive, codec.raw(61, bytes.fromhex("03000000")))
        report(receive, codec.raw(61, bytes.fromhex("0c000007")))
        await select(12)
        assert codec.parse_dps(codec.parse_frame(bytes.fromhex(frames(client)[-1])).payload)[61] == b"\x0c\x00\x00\x00"


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("during_write", [False, True])
async def test_zero_remaining_cannot_arm_a_saved_program_stop(hass, native, service_device, during_write):
    co, _, client, receive = native
    data = {"device_id": service_device.id, "mode": 11}
    finished = codec.raw(61, bytes.fromhex("0b020000"))

    async def report_during_write(*_args, **_kwargs):
        report(receive, finished)

    if during_write:
        client.write_gatt_char.side_effect = report_during_write
    await hass.services.async_call(const.DOMAIN, "ergobq_diy", data, blocking=True)
    if not during_write:
        report(receive, codec.raw(61, bytes.fromhex("0b020006")))
        report(receive, finished)
    assert co.controller_state[DIY_REMAINING] == 0
    await hass.services.async_call(const.DOMAIN, "ergobq_diy", data, blocking=True)
    assert frames(client) == ["55aa000400083d0000040b0000006625"] * 2


@pytest.mark.parametrize("native", [True], indirect=True)
async def test_conflicting_saved_report_during_upload_cannot_arm_a_stop(hass, native, service_device):
    co, _, client, receive = native
    data = {"device_id": service_device.id, "mode": 11}

    async def notify(*_args, **_kwargs):
        report(receive, codec.raw(61, bytes.fromhex("0b020006")))
        report(receive, codec.raw(61, bytes.fromhex("0d010002")))

    client.write_gatt_char.side_effect = notify
    await hass.services.async_call(const.DOMAIN, "ergobq_diy", data, blocking=True)
    assert co.controller_state[DIY_REMAINING] == 6
    client.write_gatt_char.side_effect = None
    await hass.services.async_call(const.DOMAIN, "ergobq_diy", data, blocking=True)
    assert frames(client) == ["55aa000400083d0000040b0000006625"] * 2


@pytest.mark.parametrize("native", [True], indirect=True)
@pytest.mark.parametrize("last_report", ["0b020004", "0c000000", "0d010002"])
async def test_conflicting_playback_feedback_invalidates_a_queued_termination(hass, native, service_device, last_report):
    _, controller, client, receive = native

    async def select(mode):
        await hass.services.async_call(
            const.DOMAIN, "ergobq_diy", {"device_id": service_device.id, "mode": mode}, blocking=True,
        )

    with virtual_clock():
        await select(11)
        report(receive, codec.raw(61, bytes.fromhex("0b020006")))
        await select(12)
        report(receive, codec.raw(61, bytes.fromhex("0c000007")))
        async with controller._ble_lock:
            reselect = asyncio.create_task(select(12))
            async with asyncio.timeout(1):
                while not controller._ble_lock._waiters:
                    await asyncio.sleep(0)
            report(receive, codec.raw(61, bytes.fromhex(last_report)))
        with raises_key("bed_changed"):
            await reselect
        assert len(frames(client)) == 2
