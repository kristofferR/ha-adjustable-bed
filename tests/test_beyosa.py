"""Beyosa A55 admission and local controls across its receiver routes."""

from __future__ import annotations

import asyncio
from dataclasses import astuple, replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast.constants import MessageType
from dbus_fast.message import Message
from homeassistant.const import CONF_ADDRESS, CONF_NAME, STATE_UNAVAILABLE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.jiecang.beyosa import BeyosaController, select_link
from custom_components.adjustable_bed.codec.jiecang import TRANSPORTS, rgb
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    CommandOutcome,
    HoldLease,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profile_id import profile_route, resolve_profile_id
from custom_components.adjustable_bed.profiles.jiecang import BEYOSA
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.services import _async_timed_move
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from scripts.wire_snapshot import FakeServices
from tests.error_helpers import raises_key
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate, _settings
from tests.test_detection import _make_service_info
from tests.test_jiecang_family_flow import ADDRESS, entry_for, reconfigure
from tests.test_setup_routes import _typed
from tests.test_vibradorm_family_flow import bluetooth_patches

RELEASE = bytes.fromhex("f1 f1 4e 02 00 00 50 7e")
BACK_UP = bytes.fromhex("f1 f1 01 01 01 03 7e")
FLAT = bytes.fromhex("f1 f1 08 01 01 0a 7e")
ANSWERS = {const.CONF_BEYOSA_CONFIRMED_ADDRESS: ADDRESS, const.CONF_BEYOSA_RECEIVER: "g1"}
DATA = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_BEYOSA, **ANSWERS}


def receiver(*keys: str):
    services, properties = {}, {}
    for key in keys:
        service, out, notify, name = astuple(TRANSPORTS[key])
        services[service] = list(dict.fromkeys(uuid for uuid in (out, notify, name) if uuid))
        properties[out] = ["write", "write-without-response"]
        if out != notify:
            properties[notify] = ["notify"]
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices({"services": services, "properties": properties}),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


@pytest.mark.parametrize("key", ["g1", "g3"])
def test_admits_exact_roles_and_uses_fixed_response_policy(key):
    client = receiver(key)
    data = {**DATA, const.CONF_BEYOSA_RECEIVER: key}
    route = TRANSPORTS[key]
    link = select_link(client, data)
    assert link.out is client.services.get_characteristic(route.write_uuid)
    assert link.notify is client.services.get_characteristic(route.notify_uuid)
    assert link.response
    link.out.properties[:] = ["write-without-response"]
    assert not select_link(client, data).response


@pytest.mark.parametrize(
    "defect",
    [
        "absent confirmation",
        "wrong address",
        "auto",
        "wrong receiver",
        "Peilin only",
        "mixed R1/R3",
        "duplicate service",
        "duplicate role",
        "foreign role",
        "missing OUT",
        "missing notify",
        "missing name",
        "read-only OUT",
        "indicate only",
    ],
)
def test_fails_closed_on_address_or_role_mismatch(defect):
    client = receiver(
        *{
            "mixed R1/R3": ("g1", "g2"),
            "Peilin only": ("g2",),
            "wrong receiver": ("g3",),
        }.get(defect, ("g1",))
    )
    data = dict(DATA)
    service = next(iter(client.services))
    if defect == "absent confirmation":
        del data[const.CONF_BEYOSA_CONFIRMED_ADDRESS]
    elif defect == "wrong address":
        client.address = "00:22:33:44:55:66"
    elif defect == "auto":
        data[const.CONF_BEYOSA_RECEIVER] = "auto"
    elif defect == "duplicate service":
        client.services._services.append(service)
    elif defect == "duplicate role":
        service.characteristics.append(service.characteristics[0])
    elif defect == "foreign role":
        service.characteristics.append(SimpleNamespace(uuid=TRANSPORTS["g2"].write_uuid))
    elif defect == "read-only OUT":
        service.characteristics[0].properties[:] = ["read"]
    elif defect == "indicate only":
        service.characteristics[1].properties[:] = ["indicate"]
    elif defect.startswith("missing"):
        service.characteristics.pop(
            {"missing OUT": 0, "missing notify": 1, "missing name": 2}[defect]
        )

    with pytest.raises(BedNotConnectedError):
        select_link(client, data)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("keys", [("g1", "g3"), ("g3", "g1")])
async def test_mixed_receiver_listens_on_both_routes_and_writes_to_the_last(keys):
    client = receiver(*keys)
    controller, _ = controller_for(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    calls = client.start_notify.await_args_list
    assert [call.args[0].uuid for call in calls] == [TRANSPORTS[key].notify_uuid for key in keys]
    first_data, callback = calls[0].args
    callback(first_data, bytearray.fromhex("f2f20e02ff24007e"))
    assert controller.supports_preset_zero_g
    with virtual_clock():
        await controller.preset_flat()
    assert [(call.args[0].uuid, call.args[1]) for call in client.write_gatt_char.await_args_list] == [
        (TRANSPORTS[keys[-1]].write_uuid, FLAT), (TRANSPORTS[keys[-1]].write_uuid, RELEASE),
    ]
    await controller.stop_notify()
    assert [call.args[0] for call in client.stop_notify.await_args_list] == [call.args[0] for call in calls]


def test_profile_id_and_standalone_boundary_without_discovery_inference():
    assert resolve_profile_id(DATA) == "beyosa"
    assert profile_route("beyosa").bed_type == const.BED_TYPE_BEYOSA
    for key in ("g1", "g3"):
        result = detect_bed_type_detailed(
            _make_service_info(
                name="Beyosa",
                service_uuids=[TRANSPORTS[key].service_uuid],
            )
        )
        assert const.BED_TYPE_BEYOSA not in (result.bed_type, *(result.ambiguous_types or ()))
    assert not supports_single_address_pairing(const.BED_TYPE_BEYOSA)
    with pytest.raises(ValueError, match="Beyosa supports standalone"):
        build_pair_entry_data(DATA, {**DATA, CONF_ADDRESS: "22:33:44:55:66:77"}, name="Dual bed")


@pytest.mark.parametrize(
    ("keys", "complete"),
    [(("g1",), True), (("g1", "g3"), True), (("g3",), False)],
)
async def test_first_setup_requires_affirmative_address_and_fresh_endpoint(
    hass,
    enable_custom_integrations,
    keys,
    complete,
):
    client = receiver(*keys)
    connect = AsyncMock(return_value=client)
    manager = hass.config_entries.flow
    with (
        _patch_gate("hci0", -55),
        patch("homeassistant.components.bluetooth.async_scanner_count", return_value=0),
        patch("bleak_retry_connector.establish_connection", connect),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await _typed(hass, const.BED_TYPE_JIECANG_APP)
        assert result["step_id"] == "jiecang_family"
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {"choice": "beyosa"})
        assert result["step_id"] == "profile_questions"
        wrong = {**ANSWERS, const.CONF_BEYOSA_CONFIRMED_ADDRESS: "22:33:44:55:66:77"}
        result = await manager.async_configure(flow_id, wrong)
        assert result["errors"] == {
            const.CONF_BEYOSA_CONFIRMED_ADDRESS: "beyosa_address_confirmation"
        }
        connect.assert_not_awaited()
        result = await manager.async_configure(flow_id, ANSWERS)
        result = await _settings(hass, result, {CONF_NAME: "Beyosa bed"})
        result = await _advance_progress(hass, result)
        if complete:
            assert result["step_id"] == "verify_connection"
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_BEYOSA_CONFIRMED_ADDRESS] == ADDRESS
            assert result["data"][const.CONF_BEYOSA_RECEIVER] == "g1"
        else:
            assert result["step_id"] == "retry_beyosa_receiver"
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("key", ["g1", "g3"])
async def test_reconfigure_only_saves_the_selected_receiver(hass, enable_custom_integrations, key):
    from contextlib import ExitStack

    entry = entry_for(hass, {const.CONF_BED_TYPE: const.BED_TYPE_JIECANG})
    before = dict(entry.data)
    client = receiver(key)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        result = await reconfigure(hass, entry)
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {"choice": "beyosa"})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(flow_id, ANSWERS)
        result = await _advance_progress(hass, result)
        assert entry.data == before
        if key == "g1":
            assert result["step_id"] == "migration_confirm"
            result = await manager.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[const.CONF_PROFILE_ID] == "beyosa"
        else:
            assert result["step_id"] == "migration_check_failed"
            manager.async_abort(flow_id)
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("mode", ["setup", "runtime"])
@pytest.mark.parametrize(
    "result", ["fresh", "host-only", "clear-failed", "rerouted", "wrong-roles"]
)
async def test_affected_proxy_requires_device_cache_clear_and_same_source_reconnect(
    hass,
    monkeypatch,
    mock_coordinator_connected,
    mock_establish_connection,
    mode,
    result,
):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    def proxy(client, source="proxy"):
        client._connected_scanner = SimpleNamespace(source=source)
        backend = client._backend = Mock(spec=ESPHomeClient)
        backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
        if result != "host-only":
            backend._feature_flags |= BluetoothProxyFeature.CACHE_CLEARING
        client.clear_cache = AsyncMock(return_value=result != "clear-failed")
        return client

    cached = proxy(receiver("g1"))
    fresh = proxy(
        receiver("g3" if result == "wrong-roles" else "g1"),
        "another-proxy" if result == "rerouted" else "proxy",
    )
    mock_establish_connection.side_effect = [cached, fresh]
    if mode == "runtime":
        coordinator = AdjustableBedCoordinator(hass, entry_for(hass, DATA))
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is (result == "fresh")
        finally:
            await coordinator.async_shutdown()
        assert fresh.start_notify.await_count == (1 if result == "fresh" else 0)
    else:
        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        flow._pending_entry = DATA
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        with _patch_gate("proxy", -45):
            report = await flow._probe_capabilities(
                ADDRESS,
                "auto",
                const.BED_TYPE_BEYOSA,
                None,
                migration_check=flow._migration_probe_check(),
            )
        assert report.connected is (result == "fresh")
        fresh.start_notify.assert_not_awaited()

    assert all(
        not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list
    )
    assert mock_establish_connection.await_count == (
        1 if result in {"host-only", "clear-failed"} else 2
    )
    assert cached.clear_cache.await_count == (0 if result == "host-only" else 1)
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    expected_queries = [frame for _, frame in BEYOSA.bootstrap] if mode == "runtime" and result == "fresh" else []
    assert [request.args[1] for request in fresh.write_gatt_char.await_args_list] == expected_queries


def controller_for(client, data=DATA):
    coordinator = SimpleNamespace(
        position_started_at=None, position_sides={},
        address=ADDRESS,
        name="Beyosa",
        client=client,
        connection_generation=1,
        cancel_command=asyncio.Event(),
        record_command_trace=Mock(),
        handle_controller_state_updates=Mock(),
        motor_count=4,
    )
    return BeyosaController(coordinator, data), coordinator


async def test_writes_require_successful_subscription_on_the_current_generation():
    client = receiver("g1")
    controller, coordinator = controller_for(client)
    await controller.async_discover_capabilities()
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs", "both"]
    assert not controller.supports_preset_hold
    assert not controller.supports_lights
    assert not controller.supports_massage
    assert not controller.supports_position_feedback
    with pytest.raises(BedNotConnectedError):
        await controller.move_back_up()
    client.start_notify.side_effect = BleakError("subscription rejected")
    with pytest.raises(BleakError):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    client.start_notify.side_effect = None
    await controller.start_notify()
    coordinator.connection_generation += 1
    with pytest.raises(BedNotConnectedError):
        await controller.move_back_up()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("layout", "control", "expected"),
    [
        ("standard_2", "both_up", "f1f1050101077e"),
        ("standard_3_neck", "head_down", "f1f11a01011c7e"),
        ("standard_3_lumbar", "lumbar_up", "f1f11b01011d7e"),
        ("standard_3_hi_low", "bed_height_up", "f1f11901011b7e"),
        ("standard_3_split_upper", "right_back_down", "f1f1210101237e"),
        ("split_series", "both_backs_up", "f1f1230101257e"),
        ("standard_4_legacy", "lumbar_down", "f1f11c01011e7e"),
        ("standard_4_bilateral", "legs_up", "f1f103020000057e"),
        ("standard_4_bilateral", "right_legs_down", "f1f12b0200002d7e"),
        ("standard_4_bilateral", "both_legs_up", "f1f12c0200002e7e"),
    ],
)
async def test_owner_selected_layout_uses_its_frozen_direction_and_release(layout, control, expected):
    client = receiver("g1")
    controller, _ = controller_for(client, {**DATA, const.CONF_JIECANG_APP_LAYOUT: layout})
    await controller.async_discover_capabilities()
    await controller.start_notify()

    with virtual_clock():
        await controller.hold_control(control, 0)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        bytes.fromhex(expected), RELEASE, RELEASE,
    ]


async def test_optional_capabilities_and_distinct_memory_c_frames():
    client = receiver("g3")
    controller, _ = controller_for(client, {
        **DATA, const.CONF_BEYOSA_RECEIVER: "g3", const.CONF_HAS_MASSAGE: True,
        const.CONF_JIECANG_APP_LAYOUT: "standard_4_bilateral",
    })
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, callback = client.start_notify.await_args.args
    assert controller.memory_slot_count == 0
    callback(notify, bytearray.fromhex("f2f20e02ff24007e"))
    assert controller.memory_slot_count == 3
    assert controller.massage_intensity_zones == ["head", "right"]

    with virtual_clock():
        await controller.preset_zero_g()
        await controller.preset_tv()
        await controller.preset_yoga()
        await controller.preset_memory(3)
        await controller.program_memory_confirmed(3)
        await controller.set_massage_intensity("right", 1)
        await controller.massage_mode_step()
        await controller.massage_off()

    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "f1f107020000097e", RELEASE.hex(), "f1f1180200001a7e", RELEASE.hex(),
        "f1f1280200002a7e", RELEASE.hex(), "f1f135020000377e", RELEASE.hex(),
        *(["f1f134020000367e"] * 3), "f1f122020002267e", RELEASE.hex(),
        "f1f116020000187e", RELEASE.hex(), "f1f111020000137e",
    ]
    assert BEYOSA.memory(1).hex() == "f1f10b0200000d7e"


@pytest.mark.parametrize(("route", "frame"), [("g1", "4265643132"), ("g3", "01fc07054265643132")])
async def test_advertised_name_uses_the_separate_qualified_role(route, frame):
    client = receiver(route)
    name = client.services.get_characteristic(TRANSPORTS[route].name_uuid)
    name.properties[:] = ["write"]
    controller, _ = controller_for(client, {**DATA, const.CONF_BEYOSA_RECEIVER: route})
    await controller.async_discover_capabilities()
    await controller.start_notify()
    with raises_key("beyosa_name_invalid"):
        await controller.rename_device("Bed 12")
    with virtual_clock():
        await controller.rename_device("Bed12")
    assert [(request.args[0], request.args[1].hex()) for request in client.write_gatt_char.await_args_list] == [
        (name, frame), (name, frame),
    ]


async def test_beyosa_retains_rgb_fields_and_uses_its_alarm_encoding():
    client = receiver("g1")
    controller, _ = controller_for(client, {**DATA, const.CONF_HAS_LIGHT: True, const.CONF_HAS_MASSAGE: True})
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, callback = client.start_notify.await_args.args
    for report in ("f2f20e02ff24007e", "f2f2520733221137025801007e", "f2f251080101"):
        callback(notify, bytearray.fromhex(report))
    assert controller.alarm_capability is None
    callback(notify, bytearray.fromhex("f2f25108010182"))
    assert controller.alarm_capability is not None
    callback(notify, bytearray.fromhex("f2f25108010182071e03020000"))
    assert controller.protocol_diagnostics["alarm"] is None
    callback(notify, bytearray.fromhex("f2f25108010182071e030200007e"))
    assert controller.protocol_diagnostics["alarm"] is not None
    with virtual_clock():
        await controller.lights_off()
        assert controller.supports_light_timer
        await controller.set_light_timer("900")
        await controller.configure_alarm(AlarmRequest(
            enabled=True, weekdays=(0, 6), hour=7, minute=30, wake_action="memory_1",
            head_massage_level=2, reference_time=datetime(2026, 12, 1, 7, 30, 5),
        ))
    assert [request.args[1].hex() for request in client.write_gatt_char.await_args_list] == [
        "f1f1520733221137025800507e",
        "f1f15207332211370384007d7e",
        "f1f15108010182071e030200077e",
    ]


@pytest.mark.parametrize(
    ("layout", "software"),
    [("standard_4_bilateral", "f2f20e02ff24007e"), ("standard_2", "f2f20e0100007e")],
)
async def test_relay_light_toggle_and_release_do_not_publish_state(layout, software):
    client = receiver("g1")
    controller, co = controller_for(client, {
        **DATA, const.CONF_HAS_LIGHT: True, const.CONF_JIECANG_APP_LAYOUT: layout,
    })
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex(software))
    with virtual_clock() as clock:
        for report in ("f2f2520733221137025801007e", "f2f205050102030440007e", "f2f206050200040000007e"):
            # The frozen parser has no way to tie these delayed reports to a
            # fresh observation of the physical relay.
            await asyncio.sleep(0.230)
            callback(notify, bytearray.fromhex(report))
            assert not controller.supports_lights
            assert controller.supports_light_toggle_control
            assert not controller.supports_light_state_feedback
            assert not controller.exposes_assumed_toggle_light
            for write in (controller.lights_on, controller.lights_off):
                with raises_key("feature_not_supported"):
                    await write()
        client.write_gatt_char.assert_not_awaited()
        sent = []
        started = clock.time()
        client.write_gatt_char.side_effect = lambda _char, data, **_: sent.append(
            (round((clock.time() - started) * 1000), data.hex())
        )
        await controller.lights_toggle()
    assert sent == [(0, "f1f10f020000117e"), (80, "f1f14e004e7e"), (80, RELEASE.hex())]
    assert not any(
        update.key == UNDER_BED_LIGHTS_ON
        for request in co.handle_controller_state_updates.call_args_list
        for update in request.args
    )


async def test_legacy_no_massage_gate_hides_relay_light_toggle():
    client = receiver("g1")
    controller, _ = controller_for(client, {
        **DATA, const.CONF_HAS_LIGHT: True, const.CONF_HAS_MASSAGE: False,
    })
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, callback = client.start_notify.await_args.args
    callback(notify, bytearray.fromhex("f2f20e0100007e"))
    assert not controller.supports_light_toggle_control
    with raises_key("feature_not_supported"):
        await controller.lights_toggle()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("in_flight", ["f2f2520733221137025801007e", "f2f205050102030440007e"])
async def test_delivered_standard_rgb_power_yields_to_in_flight_feedback(in_flight):
    client = receiver("g1")
    controller, co = controller_for(client, {**DATA, const.CONF_HAS_LIGHT: True})
    await controller.async_discover_capabilities()
    await controller.start_notify()
    notify, callback = client.start_notify.await_args.args
    for report in ("f2f20e02ff24007e", "f2f2520733221137025801007e"):
        callback(notify, bytearray.fromhex(report))
    co.handle_controller_state_updates.reset_mock()

    await controller.lights_off()
    assert UNDER_BED_LIGHTS_ON(False) in co.handle_controller_state_updates.call_args.args
    await controller.lights_on()
    assert UNDER_BED_LIGHTS_ON(True) in co.handle_controller_state_updates.call_args.args
    assert [request.args[1].hex() for request in client.write_gatt_char.await_args_list] == [
        "f1f1520733221137025800507e", "f1f1520733221137025801517e",
    ]
    co.handle_controller_state_updates.reset_mock()

    async def report_during_write(*_args, **_kwargs):
        callback(notify, bytearray.fromhex(in_flight))
        await asyncio.sleep(0.007)

    client.write_gatt_char.side_effect = report_during_write
    with virtual_clock():
        await controller.lights_off()
    assert [
        update for request in co.handle_controller_state_updates.call_args_list
        for update in request.args if update.key == UNDER_BED_LIGHTS_ON
    ] == [UNDER_BED_LIGHTS_ON(True)]


async def test_delayed_reports_keep_customized_optional_entities_across_reload(
    hass, mock_coordinator_connected, mock_establish_connection, enable_custom_integrations,
):
    clients = [receiver("g1"), receiver("g1")]
    mock_establish_connection.side_effect = clients
    entry = entry_for(hass, {
        **DATA, const.CONF_HAS_LIGHT: True, const.CONF_HAS_MASSAGE: True,
        const.CONF_CONNECTION_MODE: "always",
    })
    registry = er.async_get(hass)
    keys = (
        ("light", "under_bed_lights"), ("number", "light_level"), ("select", "light_timer"),
        ("switch", "automatic_light"), ("button", "preset_memory_1"), ("button", "program_memory_1"),
        ("number", "massage_head_intensity"),
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    notify, callback = clients[0].start_notify.await_args.args
    callback(notify, bytearray.fromhex("f2f2520733221137025801007e"))
    await hass.async_block_till_done()
    assert registry.async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights") is None
    callback(notify, bytearray.fromhex("f2f20e02ff24007e"))
    callback(notify, bytearray.fromhex("f2f2530100007e"))
    await hass.async_block_till_done()

    customized = {}
    for domain, key in keys:
        entity_id = registry.async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
        assert entity_id is not None, (domain, key)
        row = registry.async_update_entity(
            entity_id, new_entity_id=f"{domain}.custom_{key}", name=f"My {key}", icon="mdi:star",
            disabled_by=er.RegistryEntryDisabler.USER if key == "preset_memory_1" else None,
        )
        customized[row.entity_id] = (row.id, row.name, row.icon, row.disabled_by)

    def check_registry() -> None:
        for entity_id, expected in customized.items():
            row = registry.async_get(entity_id)
            assert row is not None
            assert (row.id, row.name, row.icon, row.disabled_by) == expected

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    check_registry()
    assert hass.states.get("light.custom_under_bed_lights").state == STATE_UNAVAILABLE
    notify, callback = clients[1].start_notify.await_args.args
    callback(notify, bytearray.fromhex("f2f20e02ff24007e"))
    await hass.async_block_till_done()
    check_registry()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator) and isinstance(runtime.controller, BeyosaController)
    clients[1].write_gatt_char.reset_mock()
    with raises_key("feature_not_supported"):
        await runtime.controller.lights_on()
    clients[1].write_gatt_char.assert_not_awaited()

    callback(notify, bytearray.fromhex("f2f2520733221137025801007e"))
    await hass.async_block_till_done()
    check_registry()
    state = hass.states.get("light.custom_under_bed_lights")
    assert state is not None
    assert state.state == "on"
    assert state.attributes["supported_color_modes"] == ["rgb"]
    assert state.attributes["rgb_color"] == (17, 34, 51)
    assert hass.states.get("switch.custom_automatic_light").state == STATE_UNAVAILABLE
    with raises_key("feature_not_supported"):
        await runtime.controller.set_automatic_light(False)
    clients[1].write_gatt_char.assert_not_awaited()
    callback(notify, bytearray.fromhex("f2f2530100007e"))
    await hass.async_block_till_done()
    check_registry()
    assert hass.states.get("switch.custom_automatic_light").state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("fresh_reports", ["both", "software_only", "rgb_only"])
async def test_native_light_off_reconnects_in_default_release_mode(
    hass, mock_coordinator_connected, mock_establish_connection, enable_custom_integrations,
    monkeypatch, fresh_reports,
):
    # Keep the native release timer and skip the receiver's bootstrap delays.
    queries = tuple((0, frame) for _, frame in BEYOSA.bootstrap)
    monkeypatch.setattr(BeyosaController, "profile", replace(BEYOSA, bootstrap=queries))
    original, replacement = receiver("g1"), receiver("g1")
    mock_establish_connection.side_effect = [original, replacement]
    software = bytes.fromhex("f2f20e02ff24007e")
    initial_rgb = bytes.fromhex("f2f2520733221137025801007e")
    replacement_rgb = bytes.fromhex("f2f2520703020132012c01007e")

    async def original_notify(char, callback):
        callback(char, bytearray(software))
        callback(char, bytearray(initial_rgb))

    async def replacement_notify(char, callback):
        # Reports from the previous subscription cannot complete discovery on
        # the new link, even when the payloads show valid RGB capability.
        old_char, old_callback = original.start_notify.await_args.args
        old_callback(old_char, bytearray(software))
        old_callback(old_char, bytearray(initial_rgb))
        if fresh_reports != "rgb_only":
            callback(char, bytearray(software))
        if fresh_reports != "software_only":
            callback(char, bytearray(replacement_rgb))

    original.start_notify.side_effect = original_notify
    replacement.start_notify.side_effect = replacement_notify
    entry = entry_for(hass, {**DATA, const.CONF_HAS_LIGHT: True})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    assert runtime.connection_settings["mode"] == const.CONNECTION_MODE_RELEASE
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "on"

    released = asyncio.Event()

    def connection_changed(connected: bool) -> None:
        if not connected:
            released.set()

    unregister = runtime.register_connection_state_callback(connection_changed)
    try:
        if runtime.is_connected:
            async with asyncio.timeout(4):
                await released.wait()
    finally:
        unregister()
    assert not original.is_connected
    assert runtime.controller is None
    mock_establish_connection.assert_awaited_once()
    original.write_gatt_char.reset_mock()

    async def turn_off() -> None:
        await hass.services.async_call("light", "turn_off", {"entity_id": entity_id}, blocking=True)

    if fresh_reports == "both":
        await turn_off()
        assert hass.states.get(entity_id).state == "off"
    else:
        with pytest.raises(NotImplementedError, match="Light off control not supported"):
            await turn_off()
    assert mock_establish_connection.await_count == 2
    original.write_gatt_char.assert_not_awaited()
    expected = [frame for _, frame in BEYOSA.bootstrap]
    if fresh_reports == "both":
        expected.append(bytes.fromhex("f1f1520703020132012c00be7e"))
    assert [request.args[1] for request in replacement.write_gatt_char.await_args_list] == expected
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, rgb(17, 34, 51, 55, 600, True)),
        ({"rgb_color": [10, 20, 30], "brightness": 128}, rgb(10, 20, 30, 51, 600, True)),
    ],
)
async def test_native_rgb_turn_on_sends_one_on_frame_with_delayed_feedback(
    hass, mock_coordinator_connected, mock_establish_connection, enable_custom_integrations,
    monkeypatch, settings, expected,
):
    queries = tuple((0, frame) for _, frame in BEYOSA.bootstrap)
    monkeypatch.setattr(BeyosaController, "profile", replace(BEYOSA, bootstrap=queries))
    client = receiver("g1")
    mock_establish_connection.side_effect = [client]
    software = bytes.fromhex("f2f20e02ff24007e")
    old_off = bytes.fromhex("f2f2520733221137025800007e")

    async def subscribe(char, callback):
        callback(char, bytearray(software))
        callback(char, bytearray(old_off))

    client.start_notify.side_effect = subscribe
    entry = entry_for(hass, {
        **DATA, const.CONF_HAS_LIGHT: True, const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
    })
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "light", const.DOMAIN, f"{ADDRESS}_under_bed_lights",
    )
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "off"
    client.write_gatt_char.reset_mock()
    notify, callback = client.start_notify.await_args.args

    async def delayed_off(*_args, **_kwargs):
        callback(notify, bytearray(old_off))
        await asyncio.sleep(0)

    client.write_gatt_char.side_effect = delayed_off
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": entity_id, **settings}, blocking=True,
    )

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [expected]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("end", ["expire", "stop"])
async def test_leased_direction_refreshes_then_releases_without_late_motion(end):
    wire = await leased_hold("beyosa", BeyosaController.move_back_up, end_after_s=0.35, end=end)
    assert [(write.at_ms, write.data) for write in wire.held] == [
        (offset, BACK_UP) for offset in (0, 100, 200, 300)
    ]
    assert [(write.at_ms - wire.ended_ms, write.data) for write in wire.after[:2]] == [
        (50, RELEASE),
        (150, RELEASE),
    ]
    assert all(write.data == RELEASE for write in wire.after)


async def test_runtime_stop_settles_one_release_pair_and_does_not_reconnect(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
):
    client = receiver("g1")
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    coordinator = AdjustableBedCoordinator(
        hass,
        entry_for(
            hass,
            {
                **DATA,
                const.CONF_CONNECTION_MODE: "always",
            },
        ),
    )
    try:
        assert await coordinator.async_connect()
        with virtual_clock() as clock:
            writes = []
            client.write_gatt_char.side_effect = lambda _char, data, **_: writes.append(
                (round(clock.elapsed * 1000), data)
            )
            hold = asyncio.create_task(
                _async_timed_move(
                    [(coordinator, "both")],
                    "back",
                    "up",
                    1000,
                    lease=HoldLease("test", 1, "up", 1.0),
                )
            )
            await asyncio.sleep(0.125)
            await coordinator.async_stop_motor(
                lambda controller: controller.move_legs_stop(),
                "motor:legs",
                stream_member=False,
            )
            await hold
            assert writes == [(0, BACK_UP), (100, BACK_UP), (175, RELEASE), (275, RELEASE)]
        await coordinator.async_disconnect()
        await coordinator.async_stop_command()
        mock_establish_connection.assert_awaited_once()
    finally:
        await coordinator.async_shutdown()


async def test_queued_refresh_cannot_cross_deadline_even_before_the_expiry_callback():
    client = receiver("g1")
    controller, coordinator = controller_for(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    writes = []
    with virtual_clock() as clock:
        loop = asyncio.get_running_loop()
        context = CommandContext(
            scheduler_token=object(),
            cancel_event=coordinator.cancel_command,
            admitted_stop_epoch=0,
            intent_id="hold",
            kind=CommandKind.HOLD,
            group_id=None,
            resources=frozenset({"motor:back"}),
            lease=HoldLease("test", 1, "up", 0.125),
            hold_deadline=loop.time() + 0.125,
        )
        client.write_gatt_char.side_effect = lambda _char, data, **_: writes.append(
            (round(clock.elapsed * 1000), data)
        )
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            move = asyncio.create_task(controller.move_back_up())
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
        await asyncio.sleep(0.050)
        async with controller._ble_lock:
            await asyncio.sleep(0.090)
        with pytest.raises(asyncio.CancelledError):
            await move

    assert writes == [(0, BACK_UP), (175, RELEASE), (275, RELEASE)]


@pytest.mark.parametrize(
    ("end", "reply_delay", "first_release_ms"),
    [("stop", 0.030, 175), ("expire", 0.030, 175), ("stop", 0.110, 210), ("retry", 0.030, 275)],
)
async def test_bluez_only_retries_in_progress_while_movement_is_admitted(
    end,
    reply_delay,
    first_release_ms,
):
    client = receiver("g1")
    write = client.services.get_characteristic(TRANSPORTS["g1"].write_uuid)
    assert write is not None
    write.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002", {})
    backend = client._backend = Mock(spec=BleakClientBlueZDBus, is_connected=True)

    async def bleak_write(characteristic, data, *, response):
        # The real Bleak retry loop is available on this mock wrapper as a fallback.
        await BleakClientBlueZDBus.write_gatt_char(backend, characteristic, data, response)

    client.write_gatt_char.side_effect = bleak_write
    controller, coordinator = controller_for(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()

    attempts = []
    with virtual_clock() as clock:
        pending = False

        async def write_value(message):
            nonlocal pending
            assert not pending
            assert message.path == write.obj[0]
            assert message.member == "WriteValue"
            frame, options = message.body
            assert options["type"].value == "request"
            elapsed = round(clock.elapsed * 1000)
            attempts.append((elapsed, frame))
            if (elapsed, frame) == (100, BACK_UP):
                pending = True
                await asyncio.sleep(reply_delay)
                pending = False
                return Message(
                    message_type=MessageType.ERROR,
                    reply_serial=1,
                    error_name=BLUEZ_ERROR_IN_PROGRESS,
                )
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

        backend._bus = SimpleNamespace(call=AsyncMock(side_effect=write_value))
        loop = asyncio.get_running_loop()
        context = CommandContext(
            scheduler_token=object(),
            cancel_event=coordinator.cancel_command,
            admitted_stop_epoch=0,
            intent_id="hold",
            kind=CommandKind.HOLD,
            group_id=None,
            resources=frozenset({"motor:back"}),
            lease=HoldLease("test", 1, "up", 1.0),
            hold_deadline=loop.time() + {"expire": 0.125, "retry": 0.225, "stop": 1.0}[end],
        )
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            movement = asyncio.create_task(controller.move_back_up())
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
        if end == "stop":
            await asyncio.sleep(0.125)
            context.request_cancel(CommandOutcome.STOPPED)
            movement.cancel()
        # The expiry cases leave the timer callback undelivered to exercise
        # the synchronous lease deadline check at the retry boundary.
        with pytest.raises(asyncio.CancelledError):
            await movement

    assert attempts == [
        (0, BACK_UP),
        (100, BACK_UP),
        *([(140, BACK_UP)] if end == "retry" else []),
        (first_release_ms, RELEASE),
        (375 if end == "retry" else 275, RELEASE),
    ]
    client.write_gatt_char.assert_not_awaited()


async def test_delayed_dispatch_reanchors_refresh_without_extending_the_hold():
    client = receiver("g1")
    controller, _ = controller_for(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    writes = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda _char, data, **_: writes.append(
            (round(clock.elapsed * 1000), data)
        )
        movement = asyncio.create_task(controller.hold_control("back_up", 400))
        await asyncio.sleep(0.050)
        async with controller._ble_lock:
            await asyncio.sleep(0.140)
        await movement

    assert writes == [
        *((offset, BACK_UP) for offset in (0, 190, 290, 390)),
        (450, RELEASE),
        (550, RELEASE),
    ]


async def test_flat_cleanup_does_not_follow_replacement_handles():
    old = receiver("g1")
    new = receiver("g1")
    controller, coordinator = controller_for(old)
    await controller.async_discover_capabilities()
    await controller.start_notify()

    with virtual_clock():
        tap = asyncio.create_task(controller.preset_flat())
        await asyncio.sleep(0.100)
        old.is_connected = False
        controller.on_disconnect()
        coordinator.client = new
        coordinator.connection_generation += 1
        await controller.async_discover_capabilities()
        await controller.start_notify()
        with pytest.raises(BedNotConnectedError):
            await tap

    assert [call.args[1] for call in old.write_gatt_char.await_args_list] == [FLAT]
    new.write_gatt_char.assert_not_awaited()
