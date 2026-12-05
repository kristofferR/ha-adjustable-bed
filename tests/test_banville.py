"""BANVILLE device selection, controller admission, and exact BLE gestures."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.banville import (
    ALARM_ENABLED,
    ALARM_TIME,
    BanvilleController,
    build_controller,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.card import CARD_PRESET_SAVE, memory_card
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles.banville import PROFILES
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    massage_intensity,
)
from tests.alarm_helpers import call_set_alarm
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, answer_app
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_sleeptime import _client

ADDRESS = "AA:BB:CC:DD:EE:FF"
NOW = datetime(2026, 12, 2, 19, 37, 49, tzinfo=UTC)


@pytest.mark.parametrize("variant", PROFILES)
async def test_layout_is_independent_of_the_driver(variant):
    profile = PROFILES[variant]
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = await build_controller(SimpleNamespace(
        variant=variant, client=client, coordinator=coordinator,
        advertisement_local_name=None, advertisement_name=None,
        live_device_name="SmartBedD001" if profile.driver == "p2" else "SmartBed001",
    ))
    axes = {
        2: ("head", "feet"),
        3: ("head", "feet", "tilt"),
        4: ("head", "feet", "tilt", "lumbar"),
        5: ("left_head", "right_head", "both_heads", "right_tilt", "left_tilt", "both_tilts", "feet"),
    }
    default_layout = variant.endswith("_unknown")
    has_massage = profile.motors in (3, 4) and not default_layout
    assert tuple(spec.key for spec in controller.motor_control_specs) == axes[profile.motors]
    assert controller.supports_massage == has_massage
    assert controller.reports_massage_state == has_massage
    assert bool(controller.controller_state_binary_sensor_specs) == has_massage
    assert controller.alarm_capability is not None
    assert not controller.alarm_capability.weekdays
    assert ("massage" in controller.alarm_capability.wake_actions) == (has_massage or default_layout)
    assert controller.controller_state_sensor_specs[0].state_key == ALARM_TIME
    assert controller.supports_lights == (has_massage or default_layout)
    assert controller.supports_memory_programming == (profile.driver == "p2")
    assert not controller.supports_single_address_pairing
    assert not controller.position_number_specs
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
    writes = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    assert ("00c0" if profile.driver == "p1" else "2a000003810101") in writes
    assert (("00b0" if profile.driver == "p1" else "2a000002810103") in writes) == has_massage


@pytest.mark.parametrize("name", ["SmartBedD001", "aSMARTBED123", "Other", ""])
async def test_live_builder_rejects_an_unmatched_p1_receiver(name):
    with pytest.raises(BedNotConnectedError) as error:
        await build_controller(SimpleNamespace(
            variant="p1_4", client=_client(), coordinator=_FactoryCoordinator(),
            advertisement_local_name=name, advertisement_name=None, live_device_name=name,
        ))
    assert error.value.translation_key == "banville_receiver_mismatch"


def test_generic_nordic_name_does_not_discover_banville():
    for name in ("SmartBedX", "SmartBedDX"):
        result = detect_bed_type_detailed(_make_service_info(
            name, ADDRESS, service_uuids=[const.NORDIC_UART_SERVICE_UUID],
        ))
        assert result.bed_type != const.BED_TYPE_BANVILLE
        assert const.BED_TYPE_BANVILLE not in (result.ambiguous_types or ())


@pytest.mark.parametrize(("platform_name", "expected"), [
    ("sMARTbEDD1", True), ("SmartBed1", True), ("XSmartBed1", False), (None, False),
])
def test_banville_scan_requires_platform_prefix_and_manufacturer_record(platform_name, expected):
    info = _make_service_info("SmartBed1", ADDRESS, manufacturer_data={0x1234: b""})
    info.device.name = platform_name
    result = detect_bed_type_detailed(info)
    assert result.bed_type != const.BED_TYPE_BANVILLE
    assert (const.BED_TYPE_BANVILLE in (result.ambiguous_types or ())) is expected


def test_banville_scan_does_not_displace_a_known_receiver():
    info = _make_service_info(
        "Linak Bed", ADDRESS, service_uuids=[const.LINAK_CONTROL_SERVICE_UUID],
        manufacturer_data={0x1234: b""},
    )
    info.device.name = "SmartBed1"
    result = detect_bed_type_detailed(info)
    assert const.BED_TYPE_BANVILLE not in (result.ambiguous_types or ())
    assert result.bed_type == const.BED_TYPE_LINAK
    assert result.confidence == 1.0


async def test_live_builder_selects_driver_from_platform_name():
    controller = await build_controller(SimpleNamespace(
        variant="p2_unknown", client=_client(), coordinator=_FactoryCoordinator(),
        advertisement_local_name="SmartBed1", advertisement_name="SmartBed1",
        live_device_name="sMARTbEDD1",
    ))
    assert controller.driver == "p2"


@pytest.mark.parametrize(
    ("driver", "motion", "stop", "flat", "before_clock", "clock"),
    (
        ("p1", "05024000000000", "05020000000000", "05020800000000", (),
         "07047e0b0202132531"),
        ("p2", "aa000001010400010000", "aa000001010400000000", "aa000001030109",
         ("2a000005810901ffff00002225124b", "2a000005810902ffff00002225124b"),
         "aa00000301081a0c020313253100"),
    ),
)
async def test_notify_gates_startup_and_combined_tilt_releases(
    driver, motion, stop, flat, before_clock, clock,
):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client(indicate=True)
    controller = BanvilleController(coordinator, PROFILES[f"{driver}_5"])
    frames = []

    async def on_write(characteristic, data, *, response):
        assert characteristic.handle == 1
        assert response is False
        frames.append((round(asyncio.get_running_loop().time() * 1000), data.hex()))
        if len(frames) == 1 and driver == "p2":
            callback = client.start_notify.await_args.args[1]
            callback(None, bytearray.fromhex("2a000005810e00020000000000"))

    client.write_gatt_char.side_effect = on_write
    with virtual_clock(), patch("custom_components.adjustable_bed.beds.banville.dt_util.now", return_value=NOW):
        await controller.async_discover_capabilities()
        with pytest.raises(BedNotConnectedError):
            await controller.sync_clock()
        await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
        alarm_query = "00c0" if driver == "p1" else "2a000003810101"
        assert frames == [*((0, data) for data in before_clock), (300, clock), (300, alarm_query)]
        frames.clear()
        await controller.hold_control("both_tilts_up", 450)
        assert frames == [(300, motion), (500, motion), (700, motion), (750, stop), (850, stop)]
        frames.clear()
        if driver == "p1":
            assert controller.standard_button_hold_spec("preset_flat").control == "flat"
            await controller.hold_control("flat", 250)
            assert frames == [(850, flat), (1050, flat), (1100, stop), (1200, stop)]
        else:
            assert controller.standard_button_hold_spec("preset_flat") is None
            await controller.preset_flat()
            with pytest.raises(ServiceValidationError) as error:
                await controller.program_memory(1)
            assert error.value.translation_key == "button_confirmation_required"
            await controller.program_memory_confirmed(1)
            assert frames == [(850, flat), (850, "aa000001050125")]


async def test_all_five_p2_saves_require_confirmation_without_changing_frames():
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES["p2_5"])
    await controller.async_discover_capabilities()
    await controller.start_notify()
    runtime = MagicMock(
        capability_controller=controller,
        entity_side=None,
        entity_unique_id=lambda key: f"bed_{key}",
    )

    async def execute(command, **_kwargs):
        await command(controller)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    saves = {
        spec.key: spec for spec in controller.controller_button_specs
        if spec.card == CARD_PRESET_SAVE or spec.card in (memory_card(1, save=True), memory_card(2, save=True))
    }
    expected = {
        "banville_save_zero_g": "aa000001050121",
        "banville_save_tv": "aa000001050123",
        "banville_save_anti_snore": "aa000001050124",
        "program_memory_1": "aa000001050125",
        "program_memory_2": "aa000001050126",
    }
    assert saves.keys() == expected.keys()
    for key, frame in expected.items():
        spec = saves[key]
        button = ControllerActionButton(runtime, spec)
        assert spec.hold is None
        assert button.unique_id == f"bed_{key}"
        with pytest.raises(ServiceValidationError) as error:
            await button.async_press()
        assert error.value.translation_key == "button_confirmation_required"
        runtime.async_execute_controller_command.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
        await button.async_press_confirmed(True)
        runtime.async_execute_controller_command.assert_awaited_once()
        client.write_gatt_char.assert_awaited_once()
        assert client.write_gatt_char.await_args.args[1].hex() == frame
        client.write_gatt_char.reset_mock()
        runtime.async_execute_controller_command.reset_mock()


async def test_cancel_keeps_both_stop_frames_on_the_original_link():
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES["p1_2"])
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        move = asyncio.create_task(controller.hold_control("head_up", 600))
        await asyncio.sleep(0.13)
        coordinator.cancel_command.set()
        await move
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "05020000000100", "05020000000000", "05020000000000",
    ]


async def test_second_stop_is_due_from_first_submission_when_first_write_fails():
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES["p1_2"])
    stops = []

    async def write(_char, _data, *, response):
        stops.append(round(asyncio.get_running_loop().time() * 1000))
        if len(stops) == 1:
            await asyncio.sleep(0.04)
            raise BleakError("First STOP did not settle")

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        await controller.stop_all()
    assert stops == [0, 100]


async def test_p2_accessories_query_before_writing_and_alarm_requeries(hass):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    coordinator.handle_controller_state_updates = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES["p2_4"])
    frames = []

    async def write(_char, data, *, response):
        assert response is False
        frame = data.hex()
        frames.append((round(asyncio.get_running_loop().time() * 1000), frame))
        reply = {
            "2a0000048100": "2a0000048106020104030201",
            "2a000002810103": "2a00000281ff0349580223b004",
            "2a000003810101": "2a00000381ff01800616110101",
        }.get(frame)
        if reply:
            client.start_notify.await_args.args[1](None, bytearray.fromhex(reply))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        await controller.lights_off()
        foot = next(spec for spec in controller.controller_button_specs if spec.key == "banville_massage_foot")
        await foot.press_fn(controller)
        alarm = {
            "enabled": True, "time": "22:17:00", "wake_action": "memory_2", "gentle_wake": True,
        }
        with pytest.raises(ServiceValidationError) as error:
            await call_set_alarm(hass, controller, alarm, bed_type=const.BED_TYPE_BANVILLE)
        assert error.value.translation_key == "alarm_confirmation_required"
        await call_set_alarm(
            hass, controller, {**alarm, "confirm_custom_position": True},
            bed_type=const.BED_TYPE_BANVILLE,
        )
    assert frames == [
        (0, "2a0000048100"), (0, "aa0000040106020004030201"), (0, "2a0000048100"),
        (0, "2a000002810103"), (0, "aa000002010103"),
        (200, "2a000002810103"),
        (200, "aa000003020801ff060116110001"), (500, "2a000003810101"),
    ]
    assert controller.protocol_diagnostics["alarm"] == {
        "hour": 22, "minute": 17, "week": 128, "wake": 6, "enabled": 1, "soft": 1,
    }


@pytest.mark.parametrize(("driver", "alarm_query", "alarm_response"), (
    ("p1", "00c0", "a50c0000ff061705000101"),
    ("p2", "2a000003810101", "2a000003810001ff0506170101"),
))
async def test_alarm_hydration_and_exact_observer_enabled(driver, alarm_query, alarm_response):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    coordinator.handle_controller_state_updates = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES[f"{driver}_2"])

    async def write(_char, data, *, response):
        if data.hex() == alarm_query:
            client.start_notify.await_args.args[1](None, bytearray.fromhex(alarm_response))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
    coordinator.handle_controller_state_updates.assert_called_with(
        ALARM_ENABLED(True), ALARM_TIME("06:23"),
    )
    packet = bytearray.fromhex(alarm_response)
    packet[9 if driver == "p1" else 11] = 2
    client.start_notify.await_args.args[1](None, packet)
    coordinator.handle_controller_state_updates.assert_called_with(
        ALARM_ENABLED(False), ALARM_TIME(None),
    )


@pytest.mark.parametrize(("mfp_timing", "report_mode", "wire_mode"), [
    (None, "04", "00"), ("before", "04", "02"), ("after", "00", "02"),
])
async def test_p2_light_uses_latest_mode_and_preserves_all_four_bytes(mfp_timing, report_mode, wire_mode):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES["p2_unknown"])
    mfp = bytearray.fromhex("2a000005810e01010000000002")

    async def write(_char, data, *, response):
        if data.hex() == "2a0000048100":
            callback = client.start_notify.await_args.args[1]
            callback(None, bytearray.fromhex(f"2a0000048106{report_mode}0104030201"))
            if mfp_timing == "after":
                callback(None, mfp)

    client.write_gatt_char.side_effect = write
    await controller.async_discover_capabilities()
    await controller.start_notify()
    if mfp_timing == "before":
        client.start_notify.await_args.args[1](None, mfp)
    await controller.lights_toggle()
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "2a0000048100", f"aa0000040106{wire_mode}0004030201", "2a0000048100",
    ]


@pytest.mark.parametrize(("driver", "frame", "query"), [
    ("p1", "0705ff08062a00010101", "00c0"),
    ("p2", "aa000003020801ff0801062a0001", "2a000003810101"),
])
async def test_default_layout_allows_massage_as_an_alarm_mode(hass, driver, frame, query):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES[f"{driver}_unknown"])
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        await call_set_alarm(hass, controller, {
            "enabled": True, "time": "06:42:00", "wake_action": "massage", "gentle_wake": True,
        }, bed_type=const.BED_TYPE_BANVILLE)
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [frame, query]


@pytest.mark.parametrize(("driver", "query", "feedback", "motion", "values"), (
    ("p1", "00b0", "a50b0000580203f401", "05021000000000", (3, 1, 3)),
    ("p2", "2a000002810103", "2a00000281ff0349580223b004", "aa000002010101", (4, 2, 4)),
))
async def test_massage_feedback_at_entry_and_after_cycle(driver, query, feedback, motion, values):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    coordinator.handle_controller_state_updates = MagicMock()
    client = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES[f"{driver}_3"])
    head, foot, pattern = values
    frames = []

    async def write(_char, data, *, response):
        frames.append((round(asyncio.get_running_loop().time() * 1000), data.hex()))
        if data.hex() == query:
            client.start_notify.await_args.args[1](None, bytearray.fromhex(feedback))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
        assert frames[-1] == (500, query)
        expected_state = (
            massage_intensity("head")(head), massage_intensity("foot")(foot),
            MASSAGE_PATTERN(pattern), MASSAGE_TIMER_MINUTES(20), MASSAGE_ACTIVE(True),
        )
        coordinator.handle_controller_state_updates.assert_called_with(*expected_state)
        coordinator.handle_controller_state_updates.reset_mock()
        frames.clear()
        button = next(s for s in controller.controller_button_specs if s.key == "banville_massage_pattern")
        await button.press_fn(controller)
        assert frames == [*([(500, query)] if driver == "p2" else []), (500, motion), (700, query)]
        coordinator.handle_controller_state_updates.assert_called_with(*expected_state)


@pytest.mark.parametrize("replace_link", [False, True])
async def test_late_feature_retries_are_serialized_deduplicated_and_link_bound(replace_link):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    first = coordinator.client = _client()
    controller = BanvilleController(coordinator, PROFILES["p2_2"])
    command_lock = asyncio.Lock()
    scheduled = []

    async def query(operation, *, run_if, preserve_idle_deadline, skip_disconnect, preemptible):
        assert preserve_idle_deadline and skip_disconnect and not preemptible
        async with command_lock:
            if run_if():
                await operation(controller)

    def schedule(_hass, operation, _name, *, eager_start):
        assert not eager_start
        task = asyncio.create_task(operation)
        scheduled.append(task)
        return task

    coordinator.async_execute_controller_query = query
    coordinator.entry.async_create_background_task = schedule
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
        assert first.write_gatt_char.await_count == 3
        notify = first.start_notify.await_args.args[1]
        async with command_lock:
            for index in (2, 3, 2):
                notify(None, bytearray((0x2A, 0, 0, 5, 0x81, 0x0E, 0, index, 0, 0, 0, 0, 0)))
            await asyncio.sleep(0)
            assert first.write_gatt_char.await_count == 3
            if replace_link:
                coordinator.client = _client()
                await controller.async_discover_capabilities()
                await controller.start_notify()
        await asyncio.gather(*scheduled, return_exceptions=replace_link)
        notify(None, bytearray.fromhex("2a000005810e00020000000000"))
        assert len(scheduled) == 1
    if replace_link:
        assert first.write_gatt_char.await_count == 3
        coordinator.client.write_gatt_char.assert_not_awaited()
    else:
        assert [call.args[1].hex() for call in first.write_gatt_char.await_args_list[3:]] == [
            "2a000005810902ffff00002225124b", "2a000005810903ffff00002225124b",
        ]


@pytest.mark.parametrize(("variant", "name", "write_property", "valid"), [
    ("p2_4", "SmartBedD1", "write-without-response", True),
    ("p2_4", "SmartBed1", "write-without-response", False),
    ("p2_4", "SmartBedD1", "write", False),
    ("p1_5", "SmartBed1", "write-without-response", True),
    ("p2_5", "SmartBedD1", "write-without-response", True),
    ("p2_unknown", "SmartBedD1", "write-without-response", True),
])
async def test_manual_setup_checks_driver_and_gatt_without_writes(
    hass, enable_custom_integrations, variant, name, write_property, valid,
):
    evidence, device = _fresh_gate("hci0", -55)
    device.address, device.name = ADDRESS, name
    client = _client(write_property=write_property)
    client.address = ADDRESS
    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    for service in client.services:
        for characteristic in service.characteristics:
            characteristic.descriptors = []
    manager = hass.config_entries.flow
    with (
        patch("custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[]),
        patch("custom_components.adjustable_bed.config_flow.async_wait_for_advertisement", AsyncMock(return_value=(evidence, device))),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock(return_value=True)),
    ):
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "select_by_app"})
        result = await answer_app(hass, result, const.BED_TYPE_BANVILLE)
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(result["flow_id"], {const.CONF_PROTOCOL_VARIANT: variant})
        if result.get("step_id") == "finish_settings":
            result = await manager.async_configure(
                result["flow_id"], {CONF_NAME: "BANVILLE", const.CONF_PREFERRED_ADAPTER: "auto"},
            )
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "verify_connection"
        result = await manager.async_configure(result["flow_id"], {})
    assert (result["type"] is FlowResultType.CREATE_ENTRY) is valid
    if valid:
        assert result["data"][const.CONF_MOTOR_COUNT] == PROFILES[variant].motors
        assert result["data"][const.CONF_HAS_MASSAGE] is PROFILES[variant].has_massage
    assert client.start_notify.await_count == int(valid)
    client.write_gatt_char.assert_not_awaited()
