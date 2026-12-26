"""Frozen Mattress1st byte vectors and mocked entry-point admission."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from aioesphomeapi import APIClient
from aioesphomeapi.model import BluetoothProxyFeature
from bleak import BleakClient
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from habluetooth import wrappers
from homeassistant.components import bluetooth
from homeassistant.components.button import DATA_COMPONENT as BUTTON_DATA_COMPONENT
from homeassistant.components.cover import DATA_COMPONENT, CoverEntityFeature
from homeassistant.components.number import DATA_COMPONENT as NUMBER_DATA_COMPONENT
from homeassistant.components.select import DATA_COMPONENT as SELECT_DATA_COMPONENT
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, STATE_UNAVAILABLE
from homeassistant.exceptions import ServiceNotSupported, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, services
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.beds.reverie import mattress1st as bed
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.bluetooth_transport import TransportClass
from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
from custom_components.adjustable_bed.codec.personal_comfort import xor
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedNotConnectedError
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profiles import mattress1st as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.select import _select_entities_for
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    massage_intensity,
)
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, written

BED_TYPE = const.BED_TYPE_MATTRESS1ST
CONFIRMED = const.CONF_MATTRESS1ST_CONFIRMED_ADDRESS
SOURCE = "mattress1st-proxy"
OTHER = "AA:BB:CC:DD:EE:01"
MOVE = bytes.fromhex("550154")
RELEASE = bytes.fromhex("55ffaa")


def test_frozen_outbound_bytes():
    """The 52 vectors of Mattress1st Remote 1.3 (3)."""
    short = [
        *(xor(opcode) for opcode in app.DIRECTIONS.values()),
        *(xor(opcode) for opcode in app.PRESETS.values()),
        xor(app.LIFT_RELEASE),
        *(xor(opcode) for opcode in app.MASSAGE_STEPS.values()),
        xor(app.MASSAGE_RELEASE),
        xor(app.MASSAGE_STOP),
        app.NIGHTLIGHT_TOGGLE,
    ]
    assert [frame.hex() for frame in short] == ["550154", "550257", "550356", "550451", "550550", "551540", "551643", "55ffaa", "553164", "553267", "553366", "553461", "550055", "553560", "5555"]
    assert [app.memory(slot).hex() for slot in range(1, 5)] == ["551144", "551247", "551346", "551441"]
    assert [app.memory(slot, save=True).hex() for slot in range(1, 5)] == ["552174", "552277", "552376", "552471"]
    assert [app.wave(opcode)[1].hex() for opcode in app.WAVES] == ["554114", "554217"]
    op_values = (
        (app.LIFT_TARGETS["head"], (0, 25, 100)),
        (app.LIFT_TARGETS["foot"], (10, 100)),
        (app.MASSAGE_LEVELS["head"], (1, 5, 10)),
        (app.MASSAGE_LEVELS["foot"], (5, 10)),
    )
    assert [app.value_frame(opcode, value).hex() for opcode, values in op_values for value in values] == ["55510004", "5551191d", "55516460", "55520a0d", "55526463", "55530107", "55530503", "55530a0c", "55540504", "55540a0b"]
    assert [app.nightlight_brightness(i).hex() for i in range(11)] == ["555a00f4", "555a018d", "555a0287", "555a041e", "555a06b4", "555a0aeb", "555a11c7", "555a1cf3", "555a2f24", "555a4cc3", "555a7cfe"]
    assert [app.nightlight_timeout(s).hex() for s in (0, 300, 3660, 65520, 65580, 86340)] == ["555f0000", "555f012c", "555f0e4c", "555ffff0", "555fffff", "555fffff"]


def _advertise(
    monkeypatch, *, source=SOURCE, raw=b"\x08\x09Reverie", age=0, connectable=True,
    address=ADDRESS, rssi=-55, also_advertise=None,
):
    addresses = {ADDRESS: address}
    if also_advertise is not None:
        addresses[also_advertise] = also_advertise
    snapshot = SimpleNamespace(
        discovered_device_advertisement_datas={
            key: (SimpleNamespace(address=value), SimpleNamespace(rssi=rssi))
            for key, value in addresses.items()
        },
        discovered_device_timestamps={key: advertisement_time_marker() - age for key in addresses},
        discovered_device_raw=dict.fromkeys(addresses, raw),
    )
    scanner = SimpleNamespace(
        source=source, connectable=connectable, serialize_discovered_devices=lambda: snapshot,
    )
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda hass, current: scanner)

def _configure_client(client, *, props=("write", "write-without-response"), source=SOURCE, address=ADDRESS):
    client.address = address
    client._connected_scanner = SimpleNamespace(source=source)
    client._backend = Mock(spec=ESPHomeClient, _feature_flags=0)
    writer = Mock(
        uuid=app.CONTROL_UUID, properties=props, handle=7, descriptors=[],
        obj=("/org/bluez/hci0/dev_00_11_22_33_44_55/service0001/char0007", {}),
    )
    service = SimpleNamespace(uuid=app.SERVICE_UUID, characteristics=[writer])
    client.services = MagicTable([service], writer)
    return writer


class MagicTable(list):
    def __init__(self, services, writer):
        super().__init__(services)
        self.writer = writer

    def get_characteristic(self, handle):
        return self.writer if handle == self.writer.handle else None


@pytest.fixture
def runtime(
    hass, monkeypatch, mock_coordinator_connected, mock_bleak_client, mock_async_ble_device_from_address,
):
    _advertise(monkeypatch)
    device = mock_async_ble_device_from_address.return_value
    device.address = ADDRESS
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(return_value=AdapterSelectionResult(device, SOURCE, -55, True, [SOURCE])),
    )
    data = {
        CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED_TYPE, CONFIRMED: ADDRESS,
        const.CONF_HAS_MASSAGE: True,
    }
    entry = MockConfigEntry(domain=const.DOMAIN, title="Mattress1st", unique_id=ADDRESS, data=data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    yield coordinator, mock_bleak_client
    coordinator._cancel_disconnect_timer()


def test_shared_reverie_signature_cannot_choose_mattress1st(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Reverie"
    info.service_uuids = [app.SERVICE_UUID]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert BED_TYPE not in (result.ambiguous_types or ())
    assert not supports_single_address_pairing(BED_TYPE)


async def test_split_king_sends_the_same_flat_frame_to_both_confirmed_receivers(
    hass, monkeypatch, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
):
    _advertise(monkeypatch, also_advertise=OTHER)
    clients = {address: MagicMock(spec=BleakClient) for address in (ADDRESS, OTHER)}
    for address, client in clients.items():
        _configure_client(client, address=address)
        client.is_connected = True
    mock_establish_connection.side_effect = lambda _cls, device, *_args, **_kwargs: clients[device.address]
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(side_effect=lambda _ha, address, *_args, **_kwargs: AdapterSelectionResult(
            BLEDevice(address, app.RECEIVER_NAME, {}), SOURCE, -55, True, [SOURCE],
        )),
    )

    def selection(address):
        return {CONF_ADDRESS: address, const.CONF_BED_TYPE: BED_TYPE, CONFIRMED: address}

    data = build_pair_entry_data(selection(ADDRESS), selection(OTHER), name="Split King")
    entry = MockConfigEntry(
        domain=const.DOMAIN, data=data, options={CONFIRMED: ADDRESS}, version=5, minor_version=11,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    try:
        await pair.async_execute_controller_command(lambda controller: controller.preset_flat())
        assert all(written(client) == [bytes.fromhex("550550")] for client in clients.values())
        await pair.async_execute_controller_command(
            lambda controller: controller.preset_flat(), side=const.SIDE_RIGHT,
        )
        assert written(clients[ADDRESS]) == [bytes.fromhex("550550")]
        assert written(clients[OTHER]) == [bytes.fromhex("550550")] * 2
    finally:
        for client in clients.values():
            client.disconnect.side_effect = lambda _client=client: setattr(_client, "is_connected", False)
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("sighting", [
    {"raw": b"\x08\x09reverie"}, {"raw": b"\x08\x08Reverie"}, {"raw": None},
    {"raw": b"\x08\x09Reverie\x07\x09Other"}, {"age": 100}, {"source": "another-proxy"},
    {"address": OTHER}, {"connectable": False}, {"rssi": -127},
])
def test_name_requires_fresh_exact_packet_on_selected_source(hass, monkeypatch, sighting):
    _advertise(monkeypatch, **sighting)
    with pytest.raises(BedNotConnectedError):
        bed.require_name(hass, ADDRESS, SOURCE)


async def test_setup_checks_owner_address_and_cannot_skip_probe(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context, flow._app_after_device = hass, {}, "manual_entry"
    probe = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    monkeypatch.setattr(flow, "async_step_setup_progress", probe)

    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Mattress1st Remote app"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({CONFIRMED: OTHER})
    assert result["errors"] == {CONFIRMED: "mattress1st_address_confirmation"}
    probe.assert_not_awaited()

    result = await flow.async_step_profile_questions({CONFIRMED: ADDRESS})
    await finish_new_bed(flow, result)
    probe.assert_awaited_once()

    flow.async_begin_operation(address=ADDRESS)
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_mattress1st_receiver"
    assert (await flow.async_step_retry_mattress1st_receiver({"action": "finish"}))["type"] == "form"
    assert (await flow._async_create_selected_app_entry(title="Bed", data=flow._pending_entry))[
        "reason"
    ] == "mattress1st_receiver"


@pytest.mark.parametrize("valid", [True, False])
async def test_reconfigure_read_only_and_keeps_previous_choice_until_confirmed(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, valid,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, version=5, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_REVERIE},
    )
    entry.add_to_hass(hass)
    original = dict(entry.data)
    _advertise(monkeypatch)
    _configure_client(mock_bleak_client, props=("write",) if valid else ("read",))
    freshness, device = _fresh_gate(SOURCE, -55, TransportClass.PROXY)
    device.address = ADDRESS

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BED_TYPE})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(result["flow_id"], {CONFIRMED: ADDRESS})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if valid else "migration_check_failed")
    if valid:
        assert "supports writes without response" in result["description_placeholders"]["summary"]
    assert entry.data == original
    manager.async_abort(result["flow_id"])
    assert establish.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("bad_role", ["wrong-service", "duplicate-service", "duplicate-control", "other-service-copy", "unbound", "backend"])
def test_live_service_and_control_must_be_unique(mock_bleak_client, bad_role):
    client = mock_bleak_client
    writer = _configure_client(client)
    service = client.services[0]
    if bad_role == "wrong-service":
        service.uuid = "another service"
    elif bad_role == "duplicate-service":
        client.services.append(service)
    elif bad_role == "duplicate-control":
        service.characteristics.append(writer)
    elif bad_role == "other-service-copy":
        client.services.append(SimpleNamespace(uuid="other-service", characteristics=[writer]))
    elif bad_role == "unbound":
        client.services.writer = Mock(handle=writer.handle)
    else:
        client._backend = object()
    with pytest.raises(BedNotConnectedError):
        bed.select_control(client, ADDRESS)


@pytest.mark.parametrize("switch_proxy", [False, True])
async def test_setup_refreshes_proxy_cache_on_same_source_only(
    hass, monkeypatch, mock_bleak_client, switch_proxy,
):
    _advertise(monkeypatch)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    old = mock_bleak_client
    fresh = Mock(is_connected=True, disconnect=AsyncMock(), write_gatt_char=AsyncMock())
    _configure_client(old)
    _configure_client(fresh, source="other proxy" if switch_proxy else SOURCE)
    old._backend._feature_flags = (
        BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
    )
    old.clear_cache = AsyncMock(return_value=True)

    async def release_old():
        old.is_connected = False

    async def release_fresh():
        fresh.is_connected = False

    old.disconnect.side_effect = release_old
    fresh.disconnect.side_effect = release_fresh
    evidence, device = _fresh_gate(SOURCE, -55, TransportClass.PROXY)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **k: (evidence, device))
    establish = AsyncMock(side_effect=[old, fresh])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    report = await flow._probe_capabilities(
        ADDRESS, None, BED_TYPE, mattress1st_selection={CONFIRMED: ADDRESS},
    )
    assert report.connected is not switch_proxy
    assert report.mattress1st_receiver_valid is not switch_proxy
    old.clear_cache.assert_awaited_once()
    old.disconnect.assert_awaited_once()
    fresh.disconnect.assert_awaited_once()
    assert all(call.kwargs["use_services_cache"] is False for call in establish.await_args_list)
    old.write_gatt_char.assert_not_awaited()
    fresh.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("props,response", [
    (("write",), True), (("write-without-response",), False),
    (("write", "write-without-response"), True),
])
async def test_live_writes_use_exact_characteristic_and_send_no_startup_frames(runtime, props, response):
    coordinator, client = runtime
    writer = _configure_client(client, props=props)
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, bed.Mattress1stController)
    assert not controller.position_number_specs
    assert not controller.supports_direct_position_control
    assert not controller.exposes_assumed_toggle_light
    assert controller.alarm_capability is None
    assert not controller.supports_clock_sync
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()

    bounded = "write-without-response" in props
    relative_and_lift = ("move_back_up", "massage_foot_down")
    with virtual_clock():
        for name in relative_and_lift:
            def call(ctrl, name=name):
                return getattr(ctrl, name)()

            if bounded:
                await coordinator.async_execute_controller_command(call)
            else:
                with pytest.raises(BedNotConnectedError) as err:
                    await coordinator.async_execute_controller_command(call)
                assert err.value.translation_key == "mattress1st_bounded_release_required"
    bounded_frames = ["550154", "55ffaa", "553461", "550055"] if bounded else []
    # One frame runs Flat, Zero gravity and Anti-snore all the way, without a release.
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_zero_g())
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_anti_snore())
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_memory(2))
    with pytest.raises(ServiceValidationError) as err:
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.program_memory(2))
    assert err.value.translation_key == "button_confirmation_required"
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.program_memory_confirmed(2))
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_toggle())
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.massage_off())
    assert [frame.hex() for frame in written(client)] == [
        *bounded_frames, "551540", "550550", "551643", "551247", "552277", "5555", "553560",
    ]
    calls = client.write_gatt_char.await_args_list
    assert all(call.args[0] is writer for call in calls)
    assert [call.kwargs["response"] for call in calls] == [False] * len(bounded_frames) + [response] * 7
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    assert all(buttons[f"program_memory_{slot}"].enforce_confirmation for slot in range(1, 5))
    assert "massage_full" in buttons
    assert controller.controller_button_available("massage_full") is response
    assert controller.controller_button_available("preset_zero_g")
    covers = _cover_entities_for(coordinator.hass, coordinator)
    assert len(covers) == 2
    assert all(cover.available is bounded for cover in covers)
    if response:
        client.write_gatt_char.reset_mock()
        for control in ("massage_full", "massage_wave_1", "massage_wave_2"):
            await coordinator.async_execute_controller_command(buttons[control].press_fn)
        assert [frame.hex() for frame in written(client)] == ["55540a0b", "55530a0c", "553560", "554114", "553560", "554217"]


@pytest.mark.parametrize("response", [True, False])
async def test_write_only_entities_replay_frozen_levels_and_light_settings(runtime, response):
    coordinator, client = runtime
    props = ("write", "write-without-response") if response else ("write-without-response",)
    _configure_client(client, props=props)
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, bed.Mattress1stController)
    numbers = {entity.entity_description.key: entity for entity in _number_entities_for(
        coordinator.hass, coordinator,
    )}
    timeout = next(
        entity for entity in _select_entities_for(coordinator.hass, coordinator)
        if entity.entity_description.key == "light_timer"
    )
    light = numbers["light_level"]
    assert timeout.current_option is None
    await numbers["massage_head_intensity"].async_set_native_value(5)
    await numbers["massage_foot_intensity"].async_set_native_value(10)
    await light.async_set_native_value(0)
    await timeout.async_select_option("5 min")
    await light.async_set_native_value(5)
    await timeout.async_select_option("1093 min")
    await timeout.async_select_option("Off")
    assert [frame.hex() for frame in written(client)] == [
        "55530503", "55540a0b", "555a00f4", "555f012c", "555a0aeb", "555f012c",
        "555fffff", "555f0000",
    ]
    assert [call.kwargs["response"] for call in client.write_gatt_char.await_args_list] == [response] * 8
    assert light.native_value == 5
    assert timeout.current_option == "Off"
    assert coordinator.controller_state.get(LIGHT_LEVEL) == 5
    assert coordinator.controller_state.get(massage_intensity("head")) == 5
    assert coordinator.controller_state.get(massage_intensity("foot")) == 10
    with virtual_clock():
        await coordinator.async_execute_controller_command(lambda c: c.massage_foot_down())
    assert coordinator.controller_state.get(massage_intensity("head")) == 5
    assert coordinator.controller_state.get(massage_intensity("foot")) is None


@pytest.mark.parametrize("response", [True, False])
async def test_lift_target_sliders_send_app_bytes_and_remember_delivered_values(runtime, response):
    coordinator, client = runtime
    writer = _configure_client(client, props=("write" if response else "write-without-response",))
    assert await coordinator.async_connect()
    numbers = {
        entity.entity_description.key: entity
        for entity in _number_entities_for(coordinator.hass, coordinator)
    }
    head = numbers["controller_number_mattress1st_head_lift_target"]
    foot = numbers["controller_number_mattress1st_foot_lift_target"]
    assert head.native_value is None and foot.native_value is None
    assert head.assumed_state and foot.assumed_state
    for target, value, expected in ((head, 25, "5551191d"), (foot, 10, "55520a0d")):
        await target.async_set_native_value(value)
        assert target.native_value == value
        client.write_gatt_char.assert_awaited_with(writer, bytes.fromhex(expected), response=response)
    for value in (-1, 25.5, 101):
        with pytest.raises(ServiceValidationError):
            await head.async_set_native_value(value)
    assert client.write_gatt_char.await_count == 2
    assert head.native_value == 25


async def test_position_actions_send_no_absolute_targets_on_a_bounded_route(runtime):
    coordinator, client = runtime
    hass = coordinator.hass
    _configure_client(client)
    assert await coordinator.async_connect()
    entry = coordinator.entry
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await services.async_register_services(hass)
    assert await async_setup_component(hass, "cover", {})
    covers = _cover_entities_for(hass, coordinator)
    await hass.data[DATA_COMPONENT].async_add_entities(covers)
    assert {number.entity_description.key for number in _number_entities_for(hass, coordinator)} == {
        "light_level", "massage_head_intensity", "massage_foot_intensity",
        "controller_number_mattress1st_head_lift_target", "controller_number_mattress1st_foot_lift_target",
    }
    with pytest.raises(ServiceNotSupported):
        await hass.services.async_call(
            "cover", "set_cover_position", {"entity_id": covers[0].entity_id, "position": 25},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            const.DOMAIN, "set_position",
            {"device_id": device.id, "motor": "back", "position": 25}, blocking=True,
        )
    assert err.value.translation_key == "position_feedback_not_supported"
    assert not written(client)


async def test_light_services_reapply_timeout_only_on_the_qualified_session(runtime):
    coordinator, client = runtime
    hass = coordinator.hass
    _configure_client(client)
    assert await coordinator.async_connect()
    generation = coordinator.connection_generation
    assert await async_setup_component(hass, "number", {})
    assert await async_setup_component(hass, "select", {})
    light = next(
        entity for entity in _number_entities_for(hass, coordinator)
        if entity.entity_description.key == "light_level"
    )
    timer = next(
        entity for entity in _select_entities_for(hass, coordinator)
        if entity.entity_description.key == "light_timer"
    )
    await hass.data[NUMBER_DATA_COMPONENT].async_add_entities([light])
    await hass.data[SELECT_DATA_COMPONENT].async_add_entities([timer])

    async def select_timer(option: str) -> None:
        await hass.services.async_call(
            "select", "select_option", {"entity_id": timer.entity_id, "option": option}, blocking=True,
        )

    async def set_brightness(value: int) -> None:
        await hass.services.async_call(
            "number", "set_value", {"entity_id": light.entity_id, "value": value}, blocking=True,
        )

    await select_timer("5 min")
    await set_brightness(5)
    assert [frame.hex() for frame in written(client)] == ["555f012c", "555a0aeb", "555f012c"]

    async def disconnect() -> None:
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    await coordinator.async_disconnect(reason="idle_timeout")
    client.write_gatt_char.reset_mock()
    replacement = _configure_client(client)
    await set_brightness(6)
    assert coordinator.connection_generation != generation
    assert timer.current_option is None
    assert [frame.hex() for frame in written(client)] == ["555a11c7"]
    assert client.write_gatt_char.await_args.args[0] is replacement

    # Even a retained presentation value cannot authorize replay on this link.
    coordinator.handle_controller_state_update(LIGHT_TIMER_OPTION, "5 min")
    await set_brightness(7)
    await select_timer("Off")
    await set_brightness(8)
    assert [frame.hex() for frame in written(client)] == [
        "555a11c7", "555a1cf3", "555f0000", "555a2f24", "555f0000",
    ]


@pytest.mark.parametrize("end", ["stop", "cancel", "replace"])
async def test_stop_or_cancel_settles_start_and_only_releases_its_original_link(runtime, end):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    submitted, settled = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == MOVE:
            submitted.set()
            await settled.wait()

    client.write_gatt_char.side_effect = write
    replacement = Mock(is_connected=True, write_gatt_char=AsyncMock())
    async with asyncio.timeout(2):
        movement = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("back_up", 500),
        ))
        await submitted.wait()
        if end == "cancel":
            movement.cancel()
            stopped = movement
        else:
            stopped = coordinator.admit_stop_command()
            if end == "replace":
                coordinator._client = replacement
        assert written(client) == [MOVE]
        assert not stopped.done()
        settled.set()
        if end == "replace":
            with pytest.raises(BedNotConnectedError):
                await stopped
            await asyncio.gather(movement, return_exceptions=True)
        elif end == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await stopped
        else:
            await stopped
            await movement
    assert written(client) == ([MOVE] if end == "replace" else [MOVE, RELEASE])
    replacement.write_gatt_char.assert_not_awaited()


async def test_stop_ends_a_preset_on_a_response_only_link(runtime):
    coordinator, client = runtime
    _configure_client(client, props=("write",))
    assert await coordinator.async_connect()
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    await coordinator.async_stop_command()
    assert written(client) == [xor(app.PRESETS["flat"]), RELEASE]
    assert client.write_gatt_char.await_args.kwargs["response"] is True


async def test_stop_waits_for_the_answer_to_a_preset_on_a_response_only_link(runtime):
    coordinator, client = runtime
    _configure_client(client, props=("write",))
    assert await coordinator.async_connect()
    submitted, answered = asyncio.Event(), asyncio.Event()

    async def write(_uuid, frame, **_kwargs):
        if frame != RELEASE:
            submitted.set()
            await answered.wait()

    client.write_gatt_char.side_effect = write
    preset = asyncio.create_task(
        coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    )
    await submitted.wait()
    stop = coordinator.admit_stop_command()
    for _ in range(10):
        await asyncio.sleep(0)
    assert not stop.done()
    assert written(client) == [xor(app.PRESETS["flat"])]
    answered.set()
    await asyncio.gather(preset, stop)
    assert written(client) == [xor(app.PRESETS["flat"]), RELEASE]


async def test_bluez_does_not_expose_an_unproven_bounded_release(runtime):
    coordinator, client = runtime
    _configure_client(client)
    backend = client._backend = Mock(spec=BleakClientBlueZDBus, is_connected=True)
    backend._bus = SimpleNamespace(call=AsyncMock())
    assert await coordinator.async_connect()
    assert not coordinator.controller.held_control_options
    with pytest.raises(BedNotConnectedError) as err:
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_back_up())
    assert err.value.translation_key == "mattress1st_bounded_release_required"
    backend._bus.call.assert_not_awaited()


@pytest.mark.parametrize("mismatch", ["confirmation", "selected-peer", "live-peer", "live-source"])
async def test_runtime_refuses_wrong_admission_without_writing(
    hass, runtime, mismatch, mock_async_ble_device_from_address, mock_establish_connection,
):
    coordinator, client = runtime
    _configure_client(
        client, address=OTHER if mismatch == "live-peer" else ADDRESS,
        source="different-proxy" if mismatch == "live-source" else SOURCE,
    )
    if mismatch == "confirmation":
        hass.config_entries.async_update_entry(
            coordinator.entry, data={**coordinator.entry.data, CONFIRMED: OTHER},
        )
    elif mismatch == "selected-peer":
        mock_async_ble_device_from_address.return_value.address = OTHER
    assert not await coordinator.async_connect()
    if mismatch in {"confirmation", "selected-peer"}:
        mock_establish_connection.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


def test_scanner_packet_wins_over_manager_name_and_route(hass, monkeypatch):
    # The manager has a different route's packet, while the selected proxy
    # still has its own recent qualifying packet for this address.
    monkeypatch.setattr(
        bluetooth, "async_last_service_info",
        Mock(return_value=SimpleNamespace(source="other-proxy", raw=b"\x08\x09Reverie")),
    )
    _advertise(monkeypatch)
    bed.require_name(hass, ADDRESS, SOURCE)
    _advertise(monkeypatch, raw=None)
    with pytest.raises(BedNotConnectedError) as err:
        bed.require_name(hass, ADDRESS, SOURCE)
    assert err.value.translation_key == "mattress1st_advertisement"


async def test_proxy_correlates_late_wave_reply_before_sending_second_frame(runtime):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    # Each request uses a waiter for the same address and handle. A reply
    # resolves whichever waiter is registered when it arrives.
    requests = asyncio.Queue()
    waiters = {}

    async def write(char, frame, *, response):
        assert response
        key = (client.address, char.handle)
        assert key not in waiters
        waiter = waiters[key] = asyncio.get_running_loop().create_future()
        requests.put_nowait((key, frame))
        try:
            await waiter
        finally:
            del waiters[key]

    client.write_gatt_char.side_effect = write
    controller = coordinator.controller
    wave = next(spec for spec in controller.controller_button_specs if spec.key == "massage_wave_1")
    with virtual_clock():
        action = asyncio.create_task(coordinator.async_execute_controller_command(wave.press_fn))
        key, frame = await requests.get()
        assert frame.hex() == "553560"
        first_waiter = waiters[key]
        await asyncio.sleep(29)
        assert requests.empty()
        assert waiters[key] is first_waiter and not first_waiter.done()

        waiters[key].set_result(None)
        second_key, frame = await requests.get()
        assert (second_key, frame.hex()) == (key, "554114")
        assert not action.done()
        waiters[key].set_result(None)
        await action


async def test_proxy_abandoned_response_waiter_fences_exact_link(
    runtime, monkeypatch, mock_establish_connection,
):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    monkeypatch.setattr(bed, "_PROXY_RESPONSE_TIMEOUT", 1.3)
    pending = asyncio.Event()

    async def write(_char, _frame, *, response):
        if response:
            pending.set()
            await asyncio.Future()  # No matching response before the outer deadline.

    client.write_gatt_char.side_effect = write
    with virtual_clock() as clock:
        action = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.lights_toggle(),
        ))
        await pending.wait()
        before = clock.time()
        with pytest.raises(BedNotConnectedError) as err:
            await coordinator.async_stop_command()
        assert err.value.translation_key == "mattress1st_stop_unconfirmed"
        assert clock.time() == before
        with pytest.raises(BedNotConnectedError) as err:
            await action
        assert err.value.translation_key == "mattress1st_response_unconfirmed"

    controller = coordinator.controller
    assert not controller.controller_button_available("massage_full")
    with pytest.raises(BedNotConnectedError) as err:
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_toggle())
    assert err.value.translation_key == "mattress1st_response_unconfirmed"
    await coordinator.async_stop_command()  # The bounded no-response lane uses no waiter.
    assert [frame.hex() for frame in written(client)] == ["5555", "55ffaa"]
    assert [call.kwargs["response"] for call in client.write_gatt_char.await_args_list] == [True, False]
    mock_establish_connection.assert_awaited_once()


async def test_rejected_massage_release_does_not_preempt_explicit_lift_stop(runtime):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    massage_start = bytes.fromhex("553164")
    massage_release = bytes.fromhex("550055")
    submitted, finished = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, *, response):
        assert not response
        if frame == massage_start:
            submitted.set()
            await finished.wait()
        elif frame == massage_release:
            raise BleakError("Massage release submission failed")

    client.write_gatt_char.side_effect = write
    async with asyncio.timeout(2):
        massage = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.massage_head_up(),
        ))
        await submitted.wait()
        stop = coordinator.admit_stop_command()
        finished.set()
        await stop
        with pytest.raises(BedCommandFailedError, match="Massage release submission failed"):
            await massage
    assert written(client) == [massage_start, massage_release, RELEASE]


@pytest.mark.parametrize("entrypoint", ["stop_all", "cover"])
@pytest.mark.parametrize("replacement_kind", ["none", "client", "other-profile"])
async def test_idle_stop_refuses_lost_admitted_link(
    runtime, mock_establish_connection, entrypoint, replacement_kind,
):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    replacement = None
    if replacement_kind != "none":
        replacement = Mock(is_connected=True, write_gatt_char=AsyncMock())
    async with asyncio.timeout(2), coordinator._command_lock:
        if entrypoint == "stop_all":
            stop = coordinator.admit_stop_command()
        else:
            previous_cancel = coordinator.cancel_counter
            stop = asyncio.create_task(coordinator.async_stop_motor(
                lambda ctrl: ctrl.move_back_stop(), "motor:*", stream_member=False,
            ))
            while coordinator.cancel_counter == previous_cancel:
                await asyncio.sleep(0)
        coordinator._client = replacement
        if replacement_kind == "other-profile":
            coordinator._bed_type = const.BED_TYPE_RIZE_CONTEMPO_III
            coordinator._controller = None
    with pytest.raises(BedNotConnectedError) as err:
        await stop
    assert err.value.translation_key == "mattress1st_stop_unconfirmed"
    client.write_gatt_char.assert_not_awaited()
    if replacement is not None:
        replacement.write_gatt_char.assert_not_awaited()
    mock_establish_connection.assert_awaited_once()


@pytest.mark.parametrize("initial_response", [True, False])
async def test_existing_compound_buttons_follow_new_runtime_mode(runtime, monkeypatch, initial_response):
    coordinator, client = runtime
    _configure_client(client, props=("write" if initial_response else "write-without-response",))
    assert await coordinator.async_connect()
    original = coordinator.controller

    # Register the existing button once. The entity must survive mode changes
    # without a platform reload and publish availability at each transition.
    keys = {"massage_full", "massage_wave_1", "massage_wave_2"}
    buttons = [
        ControllerActionButton(coordinator, spec)
        for spec in original.controller_button_specs if spec.key in keys
    ]
    assert len(buttons) == len(keys)
    covers = _cover_entities_for(coordinator.hass, coordinator)
    cover_states = []
    for cover in covers:
        monkeypatch.setattr(cover, "async_write_ha_state", lambda entity=cover: cover_states.append(entity.available))
        await cover.async_added_to_hass()
        assert cover.available is not initial_response
    states = []
    for button in buttons:
        monkeypatch.setattr(button, "async_write_ha_state", lambda entity=button: states.append(entity.available))
        await button.async_added_to_hass()
        assert button.available is initial_response

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    await coordinator.async_disconnect()
    assert not any(button.available for button in buttons)
    assert states[-3:] == [False] * 3
    assert cover_states[-2:] == [False] * 2

    _configure_client(client, props=("write-without-response" if initial_response else "write",))
    assert await coordinator.async_connect()
    assert coordinator.controller is not original
    assert {spec.key for spec in coordinator.controller.controller_button_specs} >= keys
    assert all(button.available is not initial_response for button in buttons)
    assert states[-3:] == [not initial_response] * 3
    assert cover_states[-2:] == [initial_response] * 2
    assert all(cover.available is initial_response for cover in covers)
    assert coordinator.controller.controller_button_available("preset_zero_g")

    if initial_response:
        with pytest.raises(ServiceValidationError):
            await buttons[0].async_press()
        client.write_gatt_char.assert_not_awaited()
    else:
        await buttons[0].async_press()
        assert len(written(client)) == 2


@pytest.mark.parametrize("props", [("write",), ("write", "write-without-response")])
async def test_tap_releases_at_100ms_without_installed_proxy_response_wait(runtime, props):
    coordinator, client = runtime
    _configure_client(client, props=props)
    backend = client._backend
    backend._address_as_int = 1
    sends = []

    with virtual_clock() as clock:
        async def delayed_response(*_args):
            await asyncio.sleep(29)

        api = SimpleNamespace(
            _get_connection=lambda: SimpleNamespace(
                send_message=lambda message: sends.append((clock.time(), message.response, message.data)),
            ),
            _send_bluetooth_message_await_response=AsyncMock(side_effect=delayed_response),
        )
        api._bluetooth_gatt_write = lambda *args: APIClient._bluetooth_gatt_write(api, *args)
        backend._client = SimpleNamespace(
            bluetooth_gatt_write=lambda *args: APIClient.bluetooth_gatt_write(api, *args),
        )
        async def write_actual(*args, **kwargs):
            await ESPHomeClient.write_gatt_char(backend, *args, **kwargs)

        client.write_gatt_char.side_effect = write_actual
        assert await coordinator.async_connect()
        start = clock.time()
        if "write-without-response" not in props:
            with pytest.raises(BedNotConnectedError) as err:
                await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_back_up())
            assert err.value.translation_key == "mattress1st_bounded_release_required"
            assert not sends and clock.time() == start
            client.write_gatt_char.assert_not_awaited()
        else:
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_back_up())
            assert [(round((ts - start) * 1000), response, data) for ts, response, data in sends] == [
                (0, False, MOVE), (100, False, RELEASE),
            ]
        api._send_bluetooth_message_await_response.assert_not_awaited()


@pytest.mark.parametrize("entrypoint", ["stop_all", "cover"])
async def test_stop_reports_unconfirmed_after_disconnect_callback(runtime, mock_establish_connection, entrypoint):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()

    async def disconnect():
        client.is_connected = False
        coordinator._on_disconnect(client)

    client.disconnect.side_effect = disconnect
    await coordinator.async_disconnect()
    assert coordinator.controller is None and not coordinator.is_connected
    with pytest.raises(BedNotConnectedError) as err:
        if entrypoint == "stop_all":
            await coordinator.async_stop_command()
        else:
            await coordinator.async_stop_motor(
                lambda ctrl: ctrl.move_back_stop(), "motor:*", stream_member=False,
            )
    assert err.value.translation_key == "mattress1st_stop_unconfirmed"
    client.write_gatt_char.assert_not_awaited()
    mock_establish_connection.assert_awaited_once()


async def test_installed_wrapper_reroute_reports_scanner_backend_and_retry(
    runtime, monkeypatch, mock_establish_connection,
):
    coordinator, _ = runtime
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = coordinator.hass
    wanted, other = BLEDevice(ADDRESS, "Reverie", {}), BLEDevice(ADDRESS, "Reverie", {})
    alternative_source = "native-adapter"

    class NativeBackendDouble:
        address = ADDRESS
        is_connected = True
        write_gatt_char = AsyncMock()

        async def connect(self, _pair, **kwargs):
            pass

        async def disconnect(self):
            self.is_connected = False

    def scanner(source, device, signal):
        advertisement = SimpleNamespace(rssi=signal)
        scanner = SimpleNamespace(
            source=source, name=source, adapter_idx=None, _clients=set(),
            get_discovered_device_advertisement_data=lambda _address: (device, advertisement),
            _add_connecting=Mock(), _finished_connecting=Mock(), connection_failures=Mock(return_value=0),
            connections_in_progress=Mock(return_value=0), get_allocations=Mock(return_value=None),
        )
        return SimpleNamespace(
            scanner=scanner, ble_device=device, advertisement=advertisement,
            score_connection_path=lambda _rssi_diff: signal,
        )

    preferred = scanner(SOURCE, wanted, -75)
    higher_ranked = scanner(alternative_source, other, -40)
    manager = SimpleNamespace(
        shutdown=False, async_scanner_devices_by_address=lambda *_args: [preferred, higher_ranked],
        async_scanner_by_source=lambda source: (
            preferred.scanner if source == SOURCE else higher_ranked.scanner
        ),
    )
    monkeypatch.setattr(wrappers, "get_manager", lambda: manager)
    backends = []

    def get_backend(_wrapper, actual_manager, actual_scanner, device):
        assert actual_manager is manager
        assert actual_scanner is higher_ranked.scanner and device is other

        def backend_factory(*_args, **_kwargs):
            backend = NativeBackendDouble()
            backends.append(backend)
            return backend

        return SimpleNamespace(
            device=device, scanner=actual_scanner,
            backend_name="native", source=alternative_source, client=backend_factory,
        )

    monkeypatch.setattr(wrappers.HaBleakClientWrapper, "_async_get_backend_for_ble_device", get_backend)

    async def establish(_client_type, device, _name, **kwargs):
        client = wrappers.HaBleakClientWrapper(
            device, disconnected_callback=kwargs.get("disconnected_callback"), _is_retry_client=True,
        )
        await client.connect()
        return client

    evidence, _ = _fresh_gate(SOURCE, -75, TransportClass.PROXY)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, wanted))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(side_effect=establish))
    report = await flow._probe_capabilities(ADDRESS, SOURCE, BED_TYPE, mattress1st_selection={CONFIRMED: ADDRESS})
    assert not report.mattress1st_receiver_valid
    assert alternative_source in report.error
    assert "NativeBackendDouble" in report.error
    assert SOURCE in report.error and "connection slot" in report.error

    mock_establish_connection.side_effect = establish
    with pytest.raises(BedNotConnectedError) as err:
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_back_up())
    assert err.value.translation_key == "mattress1st_route_changed"
    assert err.value.translation_placeholders == {
        "expected": SOURCE, "actual": alternative_source, "backend": "NativeBackendDouble",
    }
    assert backends and all(not backend.is_connected for backend in backends)
    NativeBackendDouble.write_gatt_char.assert_not_awaited()


async def test_successful_original_cleanup_receipt_survives_disconnect(runtime, mock_establish_connection):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    released = asyncio.Event()

    async def move_and_wait(controller):
        await controller.move_back_up()
        released.set()
        await asyncio.Future()

    with virtual_clock():
        motion = asyncio.create_task(coordinator.async_execute_controller_command(move_and_wait))
        await released.wait()
        client.is_connected = False
        coordinator._on_disconnect(client)
        assert coordinator.controller is None
        await coordinator.admit_stop_command()
        await motion
    assert written(client) == [MOVE, RELEASE]
    mock_establish_connection.assert_awaited_once()


@pytest.mark.parametrize(
    ("action", "direction", "error_key"),
    [
        ("open_cover", "back_up", None),
        ("close_cover", "back_down", None),
        ("open_cover", "back_up", "mattress1st_bounded_release_required"),
        ("open_cover", "back_up", "mattress1st_route_changed"),
    ],
)
async def test_registered_cover_direction_requalifies_after_idle(
    runtime, mock_establish_connection, action, direction, error_key,
):
    coordinator, original = runtime
    hass = coordinator.hass
    _configure_client(original)
    assert await coordinator.async_connect()
    assert await async_setup_component(hass, "cover", {})
    covers = _cover_entities_for(hass, coordinator)
    await hass.data[DATA_COMPONENT].async_add_entities(covers)
    back = next(cover for cover in covers if cover.entity_description.key == "back")
    target = {"entity_id": back.entity_id}

    replacement = MagicMock(spec=BleakClient, is_connected=True)
    writer = _configure_client(
        replacement,
        props=("write",) if error_key == "mattress1st_bounded_release_required" else ("write-without-response",),
        source="other proxy" if error_key == "mattress1st_route_changed" else SOURCE,
    )

    async def disconnect_original():
        original.is_connected = False

    async def disconnect_replacement():
        replacement.is_connected = False

    async def establish_replacement(*_args, **_kwargs):
        replacement.is_connected = True
        return replacement

    original.disconnect.side_effect = disconnect_original
    replacement.disconnect.side_effect = disconnect_replacement
    mock_establish_connection.side_effect = establish_replacement
    coordinator._cancel_disconnect_timer()
    await coordinator._async_idle_disconnect()
    assert not coordinator.is_connected and coordinator.last_disconnect_reason == "idle_timeout"
    idle_state = hass.states.get(back.entity_id)

    with virtual_clock():
        if error_key is None:
            await hass.services.async_call("cover", action, target, blocking=True)
            assert written(replacement) == [xor(app.DIRECTIONS[direction]), RELEASE]
            assert all(
                call.args[0] is writer and call.kwargs["response"] is False
                for call in replacement.write_gatt_char.await_args_list
            )
            assert mock_establish_connection.await_count == 2
        else:
            with pytest.raises(BedNotConnectedError) as err:
                await hass.services.async_call("cover", action, target, blocking=True)
            assert err.value.translation_key == error_key
            replacement.write_gatt_char.assert_not_awaited()

        if error_key == "mattress1st_route_changed":
            assert coordinator.last_disconnect_reason == "connect_failed"
            writer = _configure_client(replacement, props=("write-without-response",))
            await hass.services.async_call("cover", action, target, blocking=True)
            assert written(replacement) == [xor(app.DIRECTIONS[direction]), RELEASE]
            assert replacement.write_gatt_char.await_args.args[0] is writer

        if error_key == "mattress1st_bounded_release_required":
            assert hass.states.get(back.entity_id).state == STATE_UNAVAILABLE
            coordinator._cancel_disconnect_timer()
            await coordinator._async_idle_disconnect()
            assert hass.states.get(back.entity_id).state == STATE_UNAVAILABLE

    assert idle_state.state != STATE_UNAVAILABLE
    assert idle_state.attributes["supported_features"] & CoverEntityFeature.OPEN
    assert idle_state.attributes["supported_features"] & CoverEntityFeature.CLOSE
    assert "held_control_up" not in idle_state.attributes
    original.write_gatt_char.assert_not_awaited()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("wait_for_motion", [False, True])
async def test_registered_cover_stop_reports_loss(runtime, mock_establish_connection, wait_for_motion):
    coordinator, client = runtime
    hass = coordinator.hass
    _configure_client(client)
    assert await coordinator.async_connect()
    assert await async_setup_component(hass, "cover", {})
    covers = _cover_entities_for(hass, coordinator)
    await hass.data[DATA_COMPONENT].async_add_entities(covers)
    back = next(cover for cover in covers if cover.entity_description.key == "back")
    target = {"entity_id": back.entity_id}
    sent, finish = asyncio.Event(), asyncio.Event()

    async def write(_characteristic, _frame, *, response):
        sent.set()
        await finish.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        motion = asyncio.create_task(
            hass.services.async_call("cover", "open_cover", target, blocking=True)
        )
        await sent.wait()
        client.is_connected = False
        coordinator._on_disconnect(client)
        finish.set()
        if wait_for_motion:
            assert isinstance((await asyncio.gather(motion, return_exceptions=True))[0], Exception)
        try:
            with pytest.raises(BedNotConnectedError) as err:
                await hass.services.async_call("cover", "stop_cover", target, blocking=True)
            assert err.value.translation_key == "mattress1st_stop_unconfirmed"
            assert hass.states.get(back.entity_id).attributes["supported_features"] == CoverEntityFeature.STOP
            assert hass.states.get(back.entity_id).attributes["held_stop_scope"] == "side"
            assert "held_control_up" not in hass.states.get(back.entity_id).attributes
            for action in ("open_cover", "close_cover"):
                with pytest.raises(ServiceNotSupported):
                    await hass.services.async_call("cover", action, target, blocking=True)
        finally:
            await asyncio.gather(motion, return_exceptions=True)
    assert written(client) == [MOVE]
    mock_establish_connection.assert_awaited_once()


@pytest.mark.parametrize("preset", [False, True], ids=["release-receipt", "pending-flat"])
async def test_registered_cover_stop_after_preset_or_settled_lift_disconnect(
    runtime, mock_establish_connection, monkeypatch, preset,
):
    coordinator, client = runtime
    hass = coordinator.hass
    _configure_client(client)
    assert await coordinator.async_connect()
    assert await async_setup_component(hass, "cover", {})
    covers = _cover_entities_for(hass, coordinator)
    await hass.data[DATA_COMPONENT].async_add_entities(covers)
    back = next(cover for cover in covers if cover.entity_description.key == "back")
    target = {"entity_id": back.entity_id}
    overlapping, finish, admitted = asyncio.Event(), asyncio.Event(), asyncio.Event()
    admit_stop = coordinator.admit_stop_command

    def observe_admission(*args, **kwargs):
        admitted.set()
        return admit_stop(*args, **kwargs)

    monkeypatch.setattr(coordinator, "admit_stop_command", observe_admission)

    async def move_and_hold_admission(controller):
        await controller.move_back_up()
        overlapping.set()
        await finish.wait()

    async def hold_flat_response(_characteristic, _frame, *, response):
        assert response
        overlapping.set()
        await finish.wait()

    async def press_flat():
        assert await async_setup_component(hass, "button", {})
        buttons = _button_entities_for(hass, coordinator)
        await hass.data[BUTTON_DATA_COMPONENT].async_add_entities(buttons)
        flat = next(button for button in buttons if button.entity_description.key == "preset_flat")
        await hass.services.async_call("button", "press", {"entity_id": flat.entity_id}, blocking=True)

    with virtual_clock():
        if preset:
            client.write_gatt_char.side_effect = hold_flat_response
            motion = asyncio.create_task(press_flat())
        else:
            motion = asyncio.create_task(coordinator.async_execute_controller_command(move_and_hold_admission))
        try:
            await overlapping.wait()
            client.is_connected = False
            coordinator._on_disconnect(client)
            assert not motion.done()
            state = hass.states.get(back.entity_id)
            assert state.state != STATE_UNAVAILABLE
            assert state.attributes["supported_features"] == CoverEntityFeature.STOP
            for action in ("open_cover", "close_cover"):
                with pytest.raises(ServiceNotSupported):
                    await hass.services.async_call("cover", action, target, blocking=True)

            stop = asyncio.create_task(hass.services.async_call("cover", "stop_cover", target, blocking=True))
            observing = asyncio.create_task(admitted.wait())
            await asyncio.wait((stop, observing), return_when=asyncio.FIRST_COMPLETED)
            finish.set()
            observing.cancel()
            outcome, _ = await asyncio.gather(stop, observing, return_exceptions=True)
            assert admitted.is_set()
            if preset:
                assert isinstance(outcome, BedNotConnectedError)
                assert outcome.translation_key == "mattress1st_stop_unconfirmed"
            else:
                assert outcome is None
        finally:
            finish.set()
            await asyncio.gather(motion, return_exceptions=True)

        assert hass.states.get(back.entity_id).state == STATE_UNAVAILABLE

    assert written(client) == ([xor(app.PRESETS["flat"])] if preset else [MOVE, RELEASE])
    mock_establish_connection.assert_awaited_once()


@pytest.mark.parametrize("preset,original_released", [(False, False), (False, True), (True, False)])
async def test_stop_keeps_overlapping_motions_original_link(
    runtime, mock_establish_connection, preset, original_released,
):
    coordinator, original = runtime
    replacement = MagicMock(spec=BleakClient, is_connected=True)
    _configure_client(original)
    _configure_client(replacement)
    assert await coordinator.async_connect()
    original_controller = coordinator.controller
    overlapping, finish_send = asyncio.Event(), asyncio.Event()
    start = xor(app.PRESETS["flat"]) if preset else MOVE

    async def disconnect_replacement():
        replacement.is_connected = False
        coordinator._on_disconnect(replacement)

    replacement.disconnect.side_effect = disconnect_replacement

    async def write(_characteristic, frame, *, response):
        if frame == start and not original_released:
            overlapping.set()
            await finish_send.wait()

    async def move_and_wait(controller):
        if preset:
            await controller.preset_flat()
        else:
            await controller.move_back_up()
        if original_released:
            overlapping.set()
            await asyncio.Future()

    original.write_gatt_char.side_effect = write
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = replacement
    with virtual_clock():
        motion = asyncio.create_task(coordinator.async_execute_controller_command(move_and_wait))
        await overlapping.wait()
        original.is_connected = False
        coordinator._on_disconnect(original)
        assert await coordinator.async_ensure_connected()
        assert coordinator.controller is not original_controller and coordinator.client is replacement
        assert not motion.done()
        stop = coordinator.admit_stop_command()
        finish_send.set()
        if original_released:
            await stop
            await motion
        else:
            try:
                with pytest.raises(BedNotConnectedError) as err:
                    await stop
                assert err.value.translation_key == "mattress1st_stop_unconfirmed"
            finally:
                outcome, = await asyncio.gather(motion, return_exceptions=True)
                if not preset:
                    assert isinstance(outcome, Exception)
        assert written(original) == ([start, RELEASE] if original_released else [start])
        if not preset and not original_released:
            with pytest.raises(BedNotConnectedError) as err:
                await coordinator.async_stop_command()
            assert err.value.translation_key == "mattress1st_stop_unconfirmed"
        replacement.write_gatt_char.assert_not_awaited()
        if original_released:
            await coordinator.async_stop_command()
            assert written(replacement) == [RELEASE]
            replacement.write_gatt_char.reset_mock()
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_back_up())
        await coordinator.async_stop_command()
    assert written(replacement) == [MOVE, RELEASE, RELEASE]
    assert mock_establish_connection.await_count == 2
