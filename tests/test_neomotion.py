"""NeomotionF 1.0.1 vectors and its isolated GATT session."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components.light import ColorMode
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.jiecang.neomotion import (
    NeomotionController,
    select_receiver,
)
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.entity import ATTR_HOLD_LEASE_MODE
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles.jiecang import (
    NEOMOTION,
    NEOMOTION_LIGHT_FALLBACK,
    massage_command,
    memory_command,
    motion_command,
    preset_command,
)
from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_duroflex_wave import receiver, wire
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_NEOMOTION
STANDARD = "standard_2"
DIVIDED = "standard_4_bilateral"
SPLIT = "standard_3_split_upper"
LEGACY_SPLIT_DIVIDED = "split_after_bilateral"
VECTORS = json.loads((Path(__file__).parent / "fixtures/neomotion_vectors.json").read_text())
STARTUP = [
    (offset + repeat, VECTORS[query].lower())
    for offset, query in (
        (0, "query-40-long"), (800, "query-01-long"), (1000, "query-50"),
        (1200, "query-40-short"), (1400, "query-08"), (1600, "query-10"),
        (1800, "query-40-long"),
    )
    for repeat in (0, 100)
]


def vector(key):
    return bytes.fromhex(VECTORS[key])


def report(client, data, key):
    client.callbacks[data.handle](data, bytearray(vector(key)))


async def make_controller(client, layout=STANDARD, *, feature_flags=True, transport="auto"):
    co = _FactoryCoordinator()
    co.client = client
    co.address = ADDRESS
    co.connection_generation = 1
    co.motor_pulse_count = 1
    co.record_command_trace = Mock()
    co.hass.async_create_task = asyncio.create_task
    co.handle_controller_state_updates = Mock()
    co.entry.data = {
        **co.entry.data,
        const.CONF_HAS_LIGHT: feature_flags,
        const.CONF_HAS_MASSAGE: feature_flags,
        const.CONF_JIECANG_APP_TRANSPORT: transport,
    }
    return co, await create_controller(co, BED, layout, client)


async def admit(controller):
    session = SimpleNamespace(async_start_notify=controller.start_notify)
    await controller.async_on_connect(session)
    await controller.async_after_connect(session)


@pytest.mark.parametrize("key", ["g1", "g3"])
def test_shared_service_suggests_manual_neomotion_selection(key, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Receiver"
    info.service_uuids = [codec.TRANSPORTS[key].service_uuid]
    result = detect_bed_type_detailed(info)
    assert config_flow._confident_auto_detect(result) == const.BED_TYPE_JIECANG
    assert BED in (result.ambiguous_types or ())


@pytest.mark.parametrize("status", ["wrong_address", "duplicate_data", "no_name", "bad_notify"])
def test_refuses_ambiguous_transport_or_wrong_peer(status):
    client, *_ = receiver(status=status)
    key = "neomotion_address" if status == "wrong_address" else "neomotion_gatt"
    with raises_key(key, BedNotConnectedError):
        select_receiver(client, ADDRESS)


@pytest.mark.parametrize("status", ["ambiguous", "duplicate_service", "foreign_role"])
def test_extra_services_do_not_shadow_a_complete_neomotion_tuple(status):
    client, writer, notifier, name = receiver(status=status)
    selected = select_receiver(client, ADDRESS)
    assert (selected.write, selected.data, selected.name) == (writer, notifier, name)


def mixed_receiver():
    client, _, _, _ = receiver("g1", replies=())
    other, write, data, name = receiver("g3", replies=())
    name.properties.append("write")
    for characteristic in (write, data, name):
        characteristic.handle += 3
    client.services.append(other.services[0])
    return client, write, data, name


@pytest.mark.parametrize("duplicate", [False, True])
async def test_selected_tuple_keeps_startup_rename_and_motion_on_same_service(duplicate):
    if duplicate:
        client, *_ = receiver("g3", replies=())
        last, write, data, name = receiver("g3", replies=())
        # Traversal order, rather than numeric handle order, chooses the copy.
        for characteristic in client.services[0].characteristics:
            characteristic.handle += 10
        client.services.append(last.services[0])
        name.properties.append("write")
        selected = select_receiver(client, ADDRESS)
        assert (selected.write, selected.data, selected.name) == (write, data, name)
        transport = "auto"
    else:
        client, write, data, name = mixed_receiver()
        with raises_key("neomotion_transport_ambiguous", BedNotConnectedError):
            select_receiver(client, ADDRESS)
        transport = "g3"

    _, controller = await make_controller(client, transport=transport)

    async def emit(char, frame):
        if char is write and frame == vector("query-40-long"):
            report(client, data, "rx-layout")

    client.emit = emit
    with virtual_clock():
        await admit(controller)
        assert all(char is write for _, char, _, _ in client.writes)
        assert [uuid for _, uuid in client.notifications] == [data.uuid, name.uuid]
        assert client.callbacks.keys() == {data.handle, name.handle}
        client.writes.clear()
        await controller.rename_device("Bed1")
        await controller.move_back_up()
        assert [char for _, char, _, _ in client.writes] == [name, name, write, write, write]
        assert [frame for _, _, frame, _ in client.writes[:2]] == [vector("rename-fe63").hex()] * 2


@pytest.mark.parametrize("key", ["g1", "g3"])
async def test_startup_then_manual_motion_preset_and_memory_schedules(key):
    client, write, data, name = receiver(key, replies=())
    write.properties = ["write", "write-without-response"]
    name.properties.append("write")
    _, controller = await make_controller(client)
    assert not controller.supports_motor_control

    async def emit(char, frame):
        if char is write and frame == vector("query-40-long"):
            report(client, data, "rx-layout")

    client.emit = emit
    with virtual_clock() as clock:
        start = clock.time()
        await admit(controller)
        assert wire(client, start) == STARTUP
        assert client.notifications == [(start, data.uuid)] + (
            [(start + 3, name.uuid)] if key == "g3" else []
        )
        assert all(char is write and not response for _, char, _, response in client.writes)
        assert controller.supports_motor_control
        assert not controller.supports_preset_yoga
        expected = [
            (controller.move_back_up, ((0, "back-up"), (50, "release-extended"), (150, "release-extended"))),
            (lambda: controller.hold_control("flat", 450),
             ((0, "flat"), (200, "flat"), (400, "flat"), (450, "release-extended"))),
            (lambda: controller.program_memory_confirmed(2),
             ((0, "memory-b-save"), (30, "memory-b-save"), (60, "memory-b-save"))),
            (lambda: controller.rename_device("Bed1"),
             ((0, "rename-ff06" if key == "g1" else "rename-fe63"),
              (500, "rename-ff06" if key == "g1" else "rename-fe63"))),
        ]
        for command, schedule in expected:
            client.writes.clear()
            start = clock.time()
            await command()
            assert wire(client, start) == [(offset, vector(v).hex()) for offset, v in schedule]
        assert all(char is name and response for _, char, _, response in client.writes)
        if key == "g3":
            with raises_key("neomotion_name_length"):
                controller.validate_device_rename("0123456789")

        with raises_key("button_confirmation_required"):
            await controller.program_memory(1)


@pytest.mark.parametrize("has_layout", [False, True])
async def test_8812_waits_on_shared_channel_without_bootstrap(has_layout):
    client, _, data, _ = receiver(replies=("0f_ready",) if has_layout else ())
    route = codec.TRANSPORTS["g2"]
    client.services[0].uuid = route.service_uuid
    client.services[0].characteristics = [data]
    data.uuid = route.write_uuid
    data.properties = ["notify", "write"]
    _, controller = await make_controller(client)
    with virtual_clock():
        if has_layout:
            await admit(controller)
            assert controller.supports_motor_control
            assert not controller.supports_device_rename
        else:
            with raises_key("neomotion_layout_report", BedNotConnectedError):
                await admit(controller)
            with raises_key("neomotion_layout_report", BedNotConnectedError):
                await controller.move_back_up()
        assert client.writes == []
        assert len(client.notifications) == 1


async def test_cancelled_movement_cleans_up_twice_without_more_movement():
    client, _, _, _ = receiver()
    co, controller = await make_controller(client)
    co.motor_pulse_count = 4
    with virtual_clock() as clock:
        await admit(controller)
        client.writes.clear()
        start = clock.time()

        async def cancel():
            await asyncio.sleep(0.03)
            co.cancel_command.set()

        await asyncio.gather(controller.move_back_up(), cancel())
        assert wire(client, start) == [
            (0, vector("back-up").hex()),
            (80, vector("release-extended").hex()),
            (180, vector("release-extended").hex()),
        ]


@pytest.mark.parametrize("layout", [STANDARD, SPLIT, DIVIDED])
async def test_optional_features_follow_layout_and_notifications(layout):
    client, write, data, _ = receiver(replies=())
    co, controller = await make_controller(client, layout)
    reports = (
        "rx-layout", "rx-capability-nonaligned", "rx-alarm", "rx-rgb", "rx-human",
        "rx-vibration-permissive",
    )

    async def emit(char, frame):
        if char is write and frame == vector("query-40-long"):
            for key in reports:
                report(client, data, key)

    client.emit = emit
    with virtual_clock() as clock:
        await admit(controller)
        assert controller.supports_preset_yoga
        assert controller.alarm_capability is not None
        assert controller.supports_light_color_control is (layout != DIVIDED)
        assert controller.massage_intensity_zones == (
            ["head", "foot"] if layout == STANDARD else ["head", "right"]
        )
        client.writes.clear()
        start = clock.time()
        await controller.set_massage_intensity("head", 1)
        command = "massage-divided-left-2" if layout == DIVIDED else "massage-back-2"
        expected = [(0, vector(command).hex())]
        if layout == DIVIDED:
            expected.append((500, vector("release-extended").hex()))
        assert wire(client, start) == expected
        assert co.handle_controller_state_updates.called


async def test_light_main_toggle_uses_defaults_legacy_toggle_and_both_releases():
    client, *_ = receiver()
    _, controller = await make_controller(client, DIVIDED)
    with virtual_clock() as clock:
        await admit(controller)
        assert controller.supports_lights
        assert not controller.supports_light_color_control
        client.writes.clear()
        start = clock.time()
        await controller.lights_toggle()
        assert wire(client, start) == [
            (0, "f1f15207ffffff64000001bb7e"),
            (150, vector("light-fallback").hex()),
            (230, vector("release-short").hex()),
            (230, vector("release-extended").hex()),
        ]


async def test_clock_request_and_alarm_apply_only_after_live_support_reports(monkeypatch):
    from custom_components.adjustable_bed.beds.jiecang import neomotion

    now = datetime(2026, 12, 1, 7, 45, 3)
    monkeypatch.setattr(neomotion.dt_util, "now", lambda: now)
    client, _, data, _ = receiver(replies=())
    _, controller = await make_controller(client)
    wake = AlarmRequest(
        enabled=True, hour=7, minute=30, weekdays=(0, 2, 6), wake_action="zero_g",
        head_massage_level=1, foot_massage_level=3, reference_time=now,
    )
    with virtual_clock() as clock:
        await controller.start_notify()
        report(client, data, "rx-layout")
        await controller.async_resume_session()
        client.writes.clear()
        with raises_key("alarm_not_supported"):
            await controller.configure_alarm(wake)
        assert not controller.supports_clock_sync
        assert client.writes == []

        await controller.stop_notify()
        await controller.start_notify()
        client.writes.clear()
        report(client, data, "rx-clock")
        await asyncio.sleep(0.001)
        with raises_key("neomotion_layout_report", BedNotConnectedError):
            await controller.move_back_up()
        assert [frame for _, _, frame, _ in client.writes] == [vector("clock").hex()]
        report(client, data, "rx-layout")
        report(client, data, "rx-alarm")
        await controller.async_resume_session()
        start = clock.time()
        client.writes.clear()
        await controller.async_after_connect(SimpleNamespace())
        await controller.configure_alarm(wake)
        assert wire(client, start) == [(0, vector("alarm-config").hex())]


async def test_switching_the_alarm_off_keeps_the_time_set_last():
    client, _, data, _ = receiver()
    _, controller = await make_controller(client)
    changed = AlarmRequest(
        enabled=True, hour=6, minute=15, weekdays=(1,), wake_action="flat",
        reference_time=datetime(2026, 12, 1, 7, 45),
    )
    with virtual_clock():
        await admit(controller)
        report(client, data, "rx-alarm")
        client.writes.clear()
        await controller.configure_alarm(changed)
        await controller.configure_alarm(
            replace(changed, enabled=False, time_provided=False, hour=0, minute=0)
        )
    on, off = (bytes.fromhex(frame) for _, _, frame, _ in client.writes)
    assert controller._alarm == codec.AlarmState(
        False, tuple(day == 1 for day in range(7)), 6, 15, "flat", 0, 0
    )
    assert [a != b for a, b in zip(on[4:-2], off[4:-2], strict=True)].count(True) == 1


async def test_a_light_change_that_stop_interrupts_is_not_written_back():
    client, _, data, _ = receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        report(client, data, "rx-human")
        report(client, data, "rx-rgb")
        client.writes.clear()
        write = client.write_gatt_char

        async def stopped(*args, **kwargs):
            await write(*args, **kwargs)
            asyncio.current_task().cancel()
            change.cancel()

        client.write_gatt_char = stopped
        change = asyncio.create_task(controller.set_light_color((1, 2, 3)))
        with pytest.raises(asyncio.CancelledError):
            await change
        client.write_gatt_char = write
        await controller.set_light_level(40)
    assert client.writes[-1][2].startswith("f1f1520703020128")


async def test_a_light_change_hides_a_timer_that_is_not_offered():
    client, _, data, _ = receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        report(client, data, "rx-human")
        report(client, data, "rx-rgb")
        controller._rgb = replace(controller._rgb, seconds=45)
        co.handle_controller_state_updates.reset_mock()
        await controller.set_light_level(40)
    updates = [u for call in co.handle_controller_state_updates.call_args_list for u in call.args]
    assert [u for u in updates if u.key is LIGHT_TIMER_OPTION] == [LIGHT_TIMER_OPTION(None)]


async def test_clock_request_during_subscription_is_answered_before_layout(monkeypatch):
    from custom_components.adjustable_bed.beds.jiecang import neomotion

    now = datetime(2026, 12, 1, 7, 45, 3)
    monkeypatch.setattr(neomotion.dt_util, "now", lambda: now)
    client, _, data, _ = receiver(replies=())
    subscribe = client.start_notify.side_effect

    async def subscribe_with_clock(char, callback):
        await subscribe(char, callback)
        report(client, data, "rx-clock")
        assert not client.writes

    client.start_notify.side_effect = subscribe_with_clock
    _, controller = await make_controller(client)
    with virtual_clock():
        await controller.start_notify()
        await asyncio.sleep(0.001)
        assert [frame for _, _, frame, _ in client.writes] == [vector("clock").hex()]
        assert not controller.supports_motor_control
        with raises_key("neomotion_layout_report", BedNotConnectedError):
            await controller.move_back_up()
        await controller.start_notify()
        await asyncio.sleep(0.001)
        assert len(client.writes) == 1


async def test_no_layout_admission_or_app_feature_channels():
    client, _, data, _ = receiver(replies=())
    _, controller = await make_controller(client, feature_flags=False)
    with virtual_clock():
        await controller.start_notify()
        report(client, data, "rx-capability-nonaligned")
        report(client, data, "rx-alarm")
        with raises_key("neomotion_layout_report", BedNotConnectedError):
            await controller.async_resume_session()
        assert not controller.supports_motor_control
        assert not controller.supports_lights
        assert not controller.supports_massage
        assert controller.alarm_capability is None


def test_all_frozen_vectors():
    frames = {}
    standard_axes = [
        ("back", "back"), ("legs", "legs"), ("combined", "both"),
        ("neck-height", "head"), ("lumbar", "lumbar"),
        ("split-right", "right_back"), ("split-both", "both_backs"),
    ]
    divided_axes = [
        ("divided-head-left", "back"), ("divided-head-both", "both_backs"),
        ("divided-head-right", "right_back"), ("divided-foot-left", "legs"),
        ("divided-foot-both", "both_legs"), ("divided-foot-right", "right_legs"),
    ]
    for pairs in (standard_axes, divided_axes):
        for name, axis in pairs:
            layout = DIVIDED if pairs is divided_axes else next(
                key for key, axes in NEOMOTION.layouts.items() if axis in axes
            )
            for direction, up in (("up", True), ("down", False)):
                frames[f"{name}-{direction}"] = motion_command(NEOMOTION, layout, axis, up)
    for name, preset in (("zero-gravity", "zero_g"), ("flat", "flat"), ("anti-snore", "anti_snore")):
        frames[name] = preset_command(STANDARD, preset)
        frames[f"{name}-divided"] = preset_command(DIVIDED, preset)
    for slot, label in enumerate(("a", "b"), 1):
        frames[f"memory-{label}-recall"] = memory_command(NEOMOTION, slot)
        frames[f"memory-{label}-save"] = memory_command(NEOMOTION, slot, save=True)
    for name, layout, zone in (
        ("back", STANDARD, "back"), ("legs", STANDARD, "legs"), ("split-right", SPLIT, "right"),
        ("divided-left", DIVIDED, "back"), ("divided-right", DIVIDED, "right"),
    ):
        for level, wire_level in enumerate(NEOMOTION.massage_levels):
            frames[f"massage-{name}-{wire_level}"] = massage_command(NEOMOTION, layout, zone, level)
    for name, frame in zip(
        ("query-40-long", "query-01-long", "query-50", "query-40-short", "query-08", "query-10"),
        (frame for _, frame in NEOMOTION.bootstrap[:12:2]), strict=True,
    ):
        frames[name] = frame

    frames.update({
        "yoga": preset_command(STANDARD, "yoga"),
        "release-extended": NEOMOTION.hold.releases[0][1],
        "release-short": codec.SHORT_RELEASE,
        "massage-stop": codec.massage_stop(),
        "massage-stop-divided": codec.massage_stop(bilateral=True),
        "massage-mode": codec.massage_mode(),
        "massage-mode-divided": codec.massage_mode(bilateral=True),
        "light-fallback": NEOMOTION_LIGHT_FALLBACK,
        "light-human-toggle": codec.AUTOMATIC_LIGHT_TOGGLE,
        "light-rgb-on": codec.rgb(0x11, 0x22, 0x33, 25, 300, True),
        "light-rgb-off": codec.rgb(255, 255, 255, 100, 1800, False),
        "clock": codec.clock(datetime(2026, 12, 1, 7, 45, 3)),
        "clock-sunday": codec.clock(datetime(2025, 1, 5, 23, 59, 58)),
        "alarm-config": codec.alarm(True, (True, False, True, False, False, False, True), 7, 30, "zero_g", 1, 3),
        "alarm-disabled-yoga": codec.alarm(False, (False,) * 7, 23, 59, "yoga", 0, 0),
        "rename-ff06": b"Bed1",
        "rename-fe63": codec.g3_name(b"Bed1"),
    })
    assert {key: frame.hex().upper() for key, frame in frames.items()} == {
        key: frame for key, frame in VECTORS.items() if not key.startswith("rx-")
    }
    selected = (True, False, True, False, False, False, True)
    expected = {
        "rx-capability": codec.Notification(capabilities=codec.Capabilities(True, False)),
        "rx-capability-nonaligned": codec.Notification(capabilities=codec.Capabilities(True, True)),
        "rx-layout": codec.Notification(reapply_layout=True),
        "rx-clock": codec.Notification(clock_requested=True),
        "rx-alarm": codec.Notification(
            alarm_visible=True, alarm=codec.AlarmState(True, selected, 7, 30, "zero_g", 1, 3),
        ),
        "rx-rgb": codec.Notification(rgb=codec.RGBState(17, 34, 51, 25, 300, True)),
        "rx-human": codec.Notification(automatic_light=0),
        "rx-vibration-permissive": codec.Notification(massage_back=2, massage_legs=4, legacy_light=True),
        "rx-light-bit": codec.Notification(legacy_light=False),
    }
    assert {
        key: codec.parse_notification(vector(key), massage_levels=NEOMOTION.massage_levels)
        for key in VECTORS if key.startswith("rx-")
    } == expected


@pytest.mark.parametrize("status", ["qualified", "ambiguous", "choose_g3"])
async def test_manual_setup_uses_profile_questions_and_checked_endpoints(
    hass, enable_custom_integrations, monkeypatch, status,
):
    client, *_ = receiver() if status == "qualified" else mixed_receiver()
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    result = await _typed(hass, BED)
    assert result["step_id"] == "profile_questions"
    options = {
        const.CONF_PROTOCOL_VARIANT: DIVIDED, const.CONF_HAS_LIGHT: True, const.CONF_HAS_MASSAGE: False,
    }
    if status == "choose_g3":
        options["advanced"] = {const.CONF_JIECANG_APP_TRANSPORT: "g3"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], options)
    result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    if status != "ambiguous":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][const.CONF_PROTOCOL_VARIANT] == DIVIDED
        assert result["data"][const.CONF_MOTOR_COUNT] == 4
        if status == "choose_g3":
            assert result["data"][const.CONF_JIECANG_APP_TRANSPORT] == "g3"
    else:
        with pytest.raises(InvalidData):
            await hass.config_entries.flow.async_configure(result["flow_id"], {"action": "finish"})
    client.start_notify.assert_not_called()
    client.write_gatt_char.assert_not_called()


def entity_id(hass, domain, key):
    assigned = er.async_get(hass).async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
    assert assigned is not None, (domain, key)
    return assigned


async def setup_live_entry(hass, mock_establish_connection, client, layout=STANDARD):
    mock_establish_connection.side_effect = [client]
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED, const.CONF_PROTOCOL_VARIANT: layout,
            const.CONF_MOTOR_COUNT: 4 if layout == LEGACY_SPLIT_DIVIDED else 2,
            const.CONF_HAS_LIGHT: True, const.CONF_HAS_MASSAGE: True,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    async def skip_startup_delay(_delay, cancel):
        return cancel.is_set()

    with patch.object(NeomotionController, "_pause", side_effect=skip_startup_delay):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    client.writes.clear()
    return entry


async def service_wire(hass, client, domain, service, data):
    client.writes.clear()
    with virtual_clock() as clock:
        start = clock.time()
        await hass.services.async_call(domain, service, data, blocking=True)
    return wire(client, start)


@pytest.mark.parametrize("layout", [STANDARD, DIVIDED])
async def test_cold_light_toggle_uses_the_app_default(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection, layout,
):
    client, *_ = receiver()
    entry = await setup_live_entry(hass, mock_establish_connection, client, layout)
    light_id = entity_id(hass, "light", "under_bed_lights")
    assert hass.states.get(light_id).state == "off"

    assert await service_wire(hass, client, "light", "toggle", {"entity_id": light_id}) == [
        (0, "f1f15207ffffff64000001bb7e"),
        (150, vector("light-fallback").hex()),
        (230, vector("release-short").hex()),
        (230, vector("release-extended").hex()),
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("rgb_report", ["rx-human", "rx-capability-nonaligned"])
async def test_live_light_upgrades_in_place_and_plain_power_differs_from_picker(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection, rgb_report,
):
    client, _, data, _ = receiver()
    registry = er.async_get(hass)
    entry = await setup_live_entry(hass, mock_establish_connection, client)
    light_id = entity_id(hass, "light", "under_bed_lights")
    original = registry.async_get(light_id)
    assert hass.states.get(light_id).attributes["supported_color_modes"] == [ColorMode.ONOFF]

    report(client, data, rgb_report)
    await hass.async_block_till_done()
    assert registry.async_get(light_id).id == original.id
    assert hass.states.get(light_id).attributes["supported_color_modes"] == [ColorMode.RGB]

    target = {"entity_id": light_id}
    release = [(230, vector("release-short").hex()), (230, vector("release-extended").hex())]
    assert await service_wire(hass, client, "light", "turn_on", target) == [
        (0, "f1f15207ffffff64000001bb7e"), (150, vector("light-fallback").hex()), *release,
    ]
    report(client, data, "rx-rgb")
    assert await service_wire(hass, client, "light", "turn_off", target) == [
        (0, "f1f1520733221119012c00057e"), (150, vector("light-fallback").hex()), *release,
    ]
    assert await service_wire(
        hass, client, "light", "turn_on", {**target, "rgb_color": [17, 34, 51]},
    ) == [(0, vector("light-rgb-on").hex())]
    assert await service_wire(
        hass, client, "light", "turn_on", {**target, "brightness": 63},
    ) == [(0, vector("light-rgb-on").hex()), (100, vector("light-rgb-on").hex())]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_dashboard_holds_and_both_legacy_massage_groups_use_public_entities(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
):
    client, _, data, _ = receiver()
    entry = await setup_live_entry(hass, mock_establish_connection, client, LEGACY_SPLIT_DIVIDED)
    report(client, data, "rx-capability")
    report(client, data, "rx-vibration-permissive")
    await hass.async_block_till_done()
    for control in ("flat", "zero_g", "anti_snore", "memory_1", "memory_2", "yoga"):
        key = entity_id(hass, "button", f"preset_{control}")
        assert hass.states.get(key).attributes["held_control"] == control
        assert hass.states.get(key).attributes[ATTR_HOLD_LEASE_MODE] == "stream"
    for slot in (1, 2):
        key = entity_id(hass, "button", f"program_memory_{slot}")
        assert "held_control" not in hass.states.get(key).attributes
        assert hass.states.get(key).attributes["requires_confirmation"] is True

    flat = entity_id(hass, "button", "preset_flat")
    assert await service_wire(hass, client, "button", "press", {"entity_id": flat}) == [
        (0, vector("flat-divided").hex()), (200, vector("release-extended").hex()),
    ]

    cover = entity_id(hass, "cover", "right_back")
    assert await service_wire(hass, client, "cover", "open_cover", {"entity_id": cover}) == [
        (0, vector("split-right-up").hex()), (50, vector("release-extended").hex()),
        (150, vector("release-extended").hex()),
    ]

    massage_sliders = []
    for entity_key, first, release in (
        ("controller_number_neomotion_split_left_massage_intensity", "massage-back-3", False),
        ("controller_number_neomotion_split_right_massage_intensity", "massage-split-right-3", False),
        ("massage_head_intensity", "massage-divided-left-3", True),
        ("massage_right_intensity", "massage-divided-right-3", True),
    ):
        entity = entity_id(hass, "number", entity_key)
        massage_sliders.append(entity)
        assert hass.states.get(entity).state in ("1", "1.0", "3", "3.0")
        expected = [(0, vector(first).hex())]
        if release:
            expected.append((500, vector("release-extended").hex()))
        assert await service_wire(
            hass, client, "number", "set_value", {"entity_id": entity, "value": 2},
        ) == expected

    stop_massage = entity_id(hass, "button", "massage_all_off")
    assert await service_wire(hass, client, "button", "press", {"entity_id": stop_massage}) == [
        (0, vector("massage-stop-divided").hex()),
    ]
    assert {entity: float(hass.states.get(entity).state) for entity in massage_sliders} == dict.fromkeys(
        massage_sliders, 0.0,
    )
    assert await hass.config_entries.async_unload(entry.entry_id)
