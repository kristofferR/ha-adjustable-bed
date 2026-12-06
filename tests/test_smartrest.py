"""Exercise the Smartrest 034 route with frozen frames and simulated BLE links."""

import asyncio
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.keeson import qualified
from custom_components.adjustable_bed.beds.keeson.smartrest import SmartrestController
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import (
    BedNotConnectedError,
    SmartrestManagementBackendError,
)
from custom_components.adjustable_bed.profiles.keeson_qualified import RECEIVERS
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from tests.form_helpers import answer_app
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _typed_address
from tests.test_dynasty_base_a import ADDRESS, Char, Services, written
from tests.test_soflier import _advertise

BED_TYPE = const.BED_TYPE_SMARTREST
CONFIRMED_ADDRESS = const.CONF_SMARTREST_CONFIRMED_ADDRESS
OTHER_ADDRESS = "AA:BB:CC:DD:EE:01"
RELEASE = bytes.fromhex("E5FE160000000006")
MOVES = {
    "back_up": bytes.fromhex("E5FE160000000105"),
    "back_down": bytes.fromhex("E5FE160000000204"),
    "legs_up": bytes.fromhex("E5FE160000000402"),
    "legs_down": bytes.fromhex("E5FE1600000008FE"),
    "combined_up": bytes.fromhex("E5FE160000000501"),
    "combined_down": bytes.fromhex("E5FE160000000AFC"),
}
RECALLS = {
    "preset_flat": bytes.fromhex("E5FE1621000002E3"),
    "preset_zero_g": bytes.fromhex("E5FE1621000001E4"),
    "preset_tv": bytes.fromhex("E5FE1621000003E2"),
}
SAVES = {
    "program_memory_1": bytes.fromhex("E5FE1621000013D2"),
    "program_memory_2": bytes.fromhex("E5FE1621000016CF"),
    "smartrest_program_zero_g": bytes.fromhex("E5FE1621000011D4"),
}


def _configure_client(client, *, role="write", address=ADDRESS):
    properties = ["write", "write-without-response"] if role == "dual" else [role]
    if role == "duplicate-writer":
        properties = ["write"]
    writer = Char(const.KEESON_BASE_WRITE_CHAR_UUID, 3, properties)
    services = Services([
        SimpleNamespace(uuid="00000000-0000-0000-0000-000000000001", characteristics=[writer]),
    ])
    if role == "duplicate-writer":
        other = Char(writer.uuid, 6, ["read"])
        services.append(SimpleNamespace(
            uuid="00000000-0000-0000-0000-000000000002", characteristics=[other],
        ))
    client.address = address
    client.services = services
    return writer


@pytest.fixture
def runtime(monkeypatch, hass, mock_coordinator_connected, mock_async_ble_device_from_address,
            mock_bleak_client):
    _advertise(monkeypatch, "demo-FWH-1")
    info = config_flow.bluetooth.async_last_service_info(hass, ADDRESS, connectable=True)
    assert info is not None
    info.service_data = {}
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    entry = MockConfigEntry(
        domain=const.DOMAIN, title=BED_TYPE, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED_TYPE, CONFIRMED_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    return AdjustableBedCoordinator(hass, entry), mock_bleak_client


def test_fwh_never_automatically_selects_smartrest(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "demo-FWH-1"
    info.service_uuids = [const.KEESON_BASE_SERVICE_UUID]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert BED_TYPE not in (result.ambiguous_types or ())


@pytest.mark.parametrize("packet", [
    {"name": "demo-fwh"},
    {"name": "demo-FWH", "age": 100},
    {"name": "demo-FWH", "packet_name": False},
    {"name": "demo-FWH", "raw_available": False},
    {"name": "demo-FWH", "connectable": False},
])
def test_raw_name_must_be_fresh_for_the_exact_peer(hass, monkeypatch, packet):
    _advertise(monkeypatch, **packet)
    with pytest.raises(BleakError, match="fresh Bluetooth name containing FWH"):
        RECEIVERS[BED_TYPE].require_candidate(hass, ADDRESS)


async def test_setup_requires_owner_confirmation_before_probe(
    hass, enable_custom_integrations, monkeypatch,
):
    from tests.form_helpers import finish_new_bed

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    probe = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "async_step_setup_progress", probe)

    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Smartrest Motion Bed app"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({CONFIRMED_ADDRESS: OTHER_ADDRESS})
    assert result["errors"] == {CONFIRMED_ADDRESS: "smartrest_address_confirmation"}
    probe.assert_not_awaited()
    result = await flow.async_step_profile_questions({CONFIRMED_ADDRESS: ADDRESS.lower()})
    await finish_new_bed(flow, result)
    probe.assert_awaited_once()
    assert RECEIVERS[BED_TYPE].is_confirmed(flow._pending_entry, ADDRESS)

    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_smartrest_receiver"
    assert (await flow.async_step_retry_smartrest_receiver({"action": "finish"}))["type"] == "form"


def _use_management_backend(client):
    backend_type = pytest.importorskip("habluetooth.client_mgmt").HaMgmtClient
    client._backend = Mock(spec=backend_type)


def _verify_flow_client(monkeypatch, client, *, role="write"):
    _advertise(monkeypatch, "bedFWH")
    _configure_client(client, role=role)
    freshness, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    establish = AsyncMock(return_value=client)

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    return establish


def _assert_management_guidance(result, key, actions):
    detail = result["description_placeholders"][key]
    assert detail == str(SmartrestManagementBackendError())
    assert "local Bluetooth adapter" in detail and "Bluetooth proxy" in detail
    assert "finish" not in detail.lower()
    selector = result["data_schema"].schema["action"]
    assert set(selector.config["options"]) == actions


@pytest.mark.parametrize("management", [False, True])
async def test_real_setup_reports_management_denial_and_verifies_without_writes(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, management,
):
    establish = _verify_flow_client(monkeypatch, mock_bleak_client)
    if management:
        _use_management_backend(mock_bleak_client)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "manual"})
    result = await answer_app(hass, result, BED_TYPE)
    establish.assert_not_awaited()
    result = await _typed_address(
        hass, result, ADDRESS, {}, steps={"profile_questions": {CONFIRMED_ADDRESS: ADDRESS}},
    )
    result = await _advance_progress(hass, result)
    if management:
        assert result["step_id"] == "retry_smartrest_backend"
        _assert_management_guidance(result, "capabilities", {"retry", "change_app"})
    else:
        assert result["step_id"] == "verify_connection"
    assert not hass.config_entries.async_entries(const.DOMAIN)
    manager.async_abort(result["flow_id"])
    _assert_probe_made_no_writes(establish, mock_bleak_client)


def _assert_probe_made_no_writes(establish, client):
    assert establish.await_args.kwargs["use_services_cache"] is False
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("role", ["write", "dual", "management"])
async def test_reconfigure_verifies_writer_without_touching_controls(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, role,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, version=5, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LINAK},
    )
    entry.add_to_hass(hass)
    original = dict(entry.data)
    establish = _verify_flow_client(
        monkeypatch, mock_bleak_client, role="write" if role == "management" else role,
    )
    if role == "management":
        _use_management_backend(mock_bleak_client)

    manager = hass.config_entries.flow
    result = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BED_TYPE})
    assert result["step_id"] == "profile_questions"
    establish.assert_not_awaited()
    result = await manager.async_configure(result["flow_id"], {CONFIRMED_ADDRESS: ADDRESS})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if role == "write" else "migration_check_failed")
    if role == "management":
        _assert_management_guidance(result, "detail", {"retry", "keep"})
    assert entry.data == original
    manager.async_abort(result["flow_id"])
    _assert_probe_made_no_writes(establish, mock_bleak_client)


@pytest.mark.parametrize("role,peer", [
    ("dual", ADDRESS), ("read", ADDRESS), ("duplicate-writer", ADDRESS), ("write", OTHER_ADDRESS),
])
async def test_runtime_rejects_unqualified_tables_and_peers(runtime, role, peer):
    coordinator, client = runtime
    _configure_client(client, role=role, address=peer)
    assert not await coordinator.async_connect()
    client.write_gatt_char.assert_not_awaited()


async def test_runtime_will_not_connect_with_confirmation_for_a_different_address(
    hass, runtime, mock_establish_connection,
):
    coordinator, client = runtime
    _configure_client(client)
    hass.config_entries.async_update_entry(
        coordinator.entry, data={**coordinator.entry.data, CONFIRMED_ADDRESS: OTHER_ADDRESS},
    )
    assert not await coordinator.async_connect()
    mock_establish_connection.assert_not_awaited()


async def test_management_backend_is_rejected_before_any_command(runtime):
    coordinator, client = runtime
    _configure_client(client)
    _use_management_backend(client)
    with pytest.raises(SmartrestManagementBackendError) as err:
        RECEIVERS[BED_TYPE].resolve_roles(client, ADDRESS)
    assert err.value.translation_key == "smartrest_management_backend"
    assert not await coordinator.async_connect()
    client.write_gatt_char.assert_not_awaited()
    client._backend.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("phase", ["setup", "runtime"])
@pytest.mark.parametrize("qualification", ["fresh", "cached-only", "rerouted", "wrong-peer"])
async def test_proxy_admits_only_the_rediscovered_link(
    hass, runtime, monkeypatch, mock_async_ble_device_from_address, phase, qualification,
):
    coordinator, initial = runtime
    replacement = Mock(
        is_connected=True, write_gatt_char=AsyncMock(), disconnect=AsyncMock(),
    )
    _configure_client(initial, role="dual")
    _configure_client(
        replacement,
        role="dual" if qualification == "cached-only" else "write",
        address=OTHER_ADDRESS if qualification == "wrong-peer" else ADDRESS,
    )
    for client in (initial, replacement):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        source = "other-proxy" if client is replacement and qualification == "rerouted" else "proxy"
        client._connected_scanner = SimpleNamespace(source=source)
        client.clear_cache = AsyncMock(return_value=True)

    def disconnect(client):
        async def close():
            client.is_connected = False

        return close

    initial.disconnect.side_effect = disconnect(initial)
    replacement.disconnect.side_effect = disconnect(replacement)
    establish = AsyncMock(side_effect=(initial, replacement))
    fresh = qualification == "fresh"
    if phase == "setup":
        freshness, device = _fresh_gate("proxy", -55)
        device.address = ADDRESS
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        report = await flow._probe_capabilities(
            ADDRESS, "auto", BED_TYPE, qualified_keeson_confirmed=True,
        )
        assert report.qualified_keeson_receiver_valid is fresh, report.error
    else:
        mock_async_ble_device_from_address.return_value.details = {"source": "proxy"}
        monkeypatch.setattr(coordinator, "_max_retries", 1)
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_connection.establish_connection", establish,
        )
        assert await coordinator.async_connect() is fresh
    initial.clear_cache.assert_awaited_once()
    assert [call.kwargs["use_services_cache"] for call in establish.await_args_list] == [False, False]
    initial.write_gatt_char.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("response", [True, False])
async def test_exact_frames_including_combined_motion_and_confirmed_saves(runtime, response):
    coordinator, client = runtime
    writer = _configure_client(client, role="write" if response else "write-without-response")
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, SmartrestController)
    assert controller.execution.hold is None
    assert controller.memory_slot_count == 2
    assert not controller.supports_clock_sync
    assert controller.alarm_capability is None
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()

    with virtual_clock():
        for spec, key in zip(controller.motor_control_specs, ("back", "legs", "combined"), strict=True):
            assert spec.hold is not None and not spec.hold.timed_move
            for direction, move in (("up", spec.open_fn), ("down", spec.close_fn)):
                client.write_gatt_char.reset_mock()
                await coordinator.async_execute_controller_command(move)
                assert written(client) == [MOVES[f"{key}_{direction}"], RELEASE]
                assert all(
                    call.args[0] is writer and call.kwargs == {"response": response}
                    for call in client.write_gatt_char.await_args_list
                )

    client.write_gatt_char.reset_mock()
    for spec in controller.controller_button_specs:
        if spec.key in RECALLS:
            await coordinator.async_execute_controller_command(spec.press_fn)
            assert written(client)[-1] == RECALLS[spec.key]
    for slot in (1, 2):
        await coordinator.async_execute_controller_command(lambda ctrl, slot=slot: ctrl.preset_memory(slot))
    assert written(client) == [*RECALLS.values(), bytes.fromhex("E5FE1621000004E1"),
                               bytes.fromhex("E5FE1621000006DF")]

    client.write_gatt_char.reset_mock()
    save_specs = [spec for spec in controller.controller_button_specs if spec.key in SAVES]
    assert {spec.key for spec in save_specs} == SAVES.keys()
    for spec in save_specs:
        assert spec.enforce_confirmation and spec.requires_confirmation and spec.hold is None
        entity = ControllerActionButton(coordinator, spec)
        entity.hass = coordinator.hass
        with pytest.raises(ServiceValidationError):
            await entity.async_press()
        with pytest.raises(ServiceValidationError):
            await entity.async_press_confirmed(False)
        await entity.async_press_confirmed(True)
        assert written(client)[-1] == SAVES[spec.key]
    assert len(written(client)) == len(SAVES)


@pytest.mark.parametrize("confirmation", [{}, {"confirmed": False}, {"confirmed": True}])
async def test_save_preset_action_requires_explicit_confirmation(
    hass, enable_custom_integrations, runtime, confirmation,
):
    original, client = runtime
    entry = original.entry
    _configure_client(client)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    assert await coordinator.async_connect()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    motor = next(row for row in entities if row.domain == "cover" and row.translation_key == "back")
    assert motor.device_id is not None
    data = {"device_id": [motor.device_id], "preset": 1, **confirmation}
    if confirmation.get("confirmed"):
        await hass.services.async_call(const.DOMAIN, "save_preset", data, blocking=True)
        assert written(client) == [SAVES["program_memory_1"]]
    else:
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call(const.DOMAIN, "save_preset", data, blocking=True)
        assert error.value.translation_key == "button_confirmation_required"
        client.write_gatt_char.assert_not_awaited()


async def test_explicit_stop_releases_after_preempting_unsubmitted_hold(runtime):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, SmartrestController)
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    entered = asyncio.Event()

    async def hold(ctrl):
        entered.set()
        await ctrl.hold_control("back_up", 100)

    async with asyncio.timeout(2):
        async with controller._ble_lock:
            motion = asyncio.create_task(coordinator.async_execute_controller_command(hold))
            await entered.wait()
            stop = coordinator.admit_stop_command()
            assert written(client) == [RECALLS["preset_flat"]]
        await motion
        await stop

    assert written(client) == [RECALLS["preset_flat"], RELEASE]


@pytest.mark.skipif(shutil.which("bun") is None, reason="Cross-runtime card test requires Bun")
@pytest.mark.parametrize("phase", ["before-admission", "active", "completed-pending", "completed-known"])
async def test_card_press_reaches_registered_services_and_releases_only_its_generation(
    hass, enable_custom_integrations, runtime, phase,
):
    original, client = runtime
    entry = original.entry
    _configure_client(client)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    assert await coordinator.async_connect()
    assert written(client) == []

    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    cover = next(row for row in entities if row.domain == "cover" and row.translation_key == "back")
    stop = next(row for row in entities if row.domain == "button" and row.translation_key == "stop")
    state = hass.states.get(cover.entity_id)
    assert state is not None and state.attributes["hold_scoped_release"] is True
    driver = (
        Path(__file__).parents[1]
        / "custom_components/adjustable_bed/frontend/src/fixtures/smartrest-press-driver.ts"
    )
    script = (
        f"import {{ smartrestPressTrace }} from {json.dumps(str(driver))};\n"
        "console.log(JSON.stringify(await smartrestPressTrace(JSON.parse(process.argv[1]), "
        "process.argv[2] === 'completed-known', process.argv[3], process.argv[4])));"
    )
    calls = json.loads((await asyncio.to_thread(
        subprocess.run,
        ["bun", "--eval", script, json.dumps(dict(state.attributes)), phase,
         cover.device_id, stop.entity_id],
        check=True, capture_output=True, text=True,
    )).stdout)
    assert [call["service"] for call in calls] == (
        ["hold_control", "press"] if phase == "completed-known" else
        ["hold_control", "stop_all", "press"]
    )

    async def call(data):
        await hass.services.async_call(
            data["domain"], data["service"], data["data"], blocking=True,
        )

    if phase == "before-admission":
        await call(calls[1])
        await call(calls[0])
        assert written(client) == []
    elif phase == "active":
        submitted = asyncio.Event()
        settle = asyncio.Event()

        async def write(_char, frame, *, response):
            if frame == MOVES["back_up"]:
                submitted.set()
                await settle.wait()

        client.write_gatt_char.side_effect = write
        with virtual_clock() as clock:
            start = asyncio.create_task(call(calls[0]))
            await submitted.wait()
            await asyncio.sleep(0.02)
            # An unrelated generation must leave the current press alone.
            release_payload = calls[1]["data"]
            await call({**calls[1], "data": {
                **release_payload, "hold_generation": release_payload["hold_generation"] - 1,
            }})
            owner = release_payload["hold_owner"]
            press = coordinator.hold_windows.get(const.SIDE_BOTH, owner)
            assert press is not None and not press.lapsed
            # An early release for the next press must retain the active press's identity.
            await call({**calls[1], "data": {
                **release_payload, "hold_generation": release_payload["hold_generation"] + 1,
            }})
            assert not press.lapsed
            await call(calls[1])
            assert press.lapsed
            assert written(client) == [MOVES["back_up"]]
            now = clock.time()
            settle.set()
            await start
            assert clock.time() - now < 0.08
        assert written(client) == [MOVES["back_up"], RELEASE]
    else:
        with virtual_clock():
            await call(calls[0])
        if phase == "completed-pending":
            await call(calls[1])
        assert written(client) == [MOVES["back_up"], RELEASE]

    previous = written(client)
    await call(calls[-1])
    assert written(client) == [*previous, RELEASE]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("end", ["stop", "deadline", "peer"])
@pytest.mark.parametrize("action", ["motion", "preset"])
async def test_bluez_checks_admission_after_native_busy(runtime, monkeypatch, end, action):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
    from dbus_fast import Message, MessageType

    coordinator, client = runtime
    writer = _configure_client(client)
    device_path = ADDRESS.replace(":", "_")
    writer.obj = (f"/org/bluez/hci0/dev_{device_path}/service0001/char0003", {})
    backend = client._backend = Mock(spec=BleakClientBlueZDBus)
    attempted = asyncio.Event()
    settle = asyncio.Event()
    writes = []

    async def request(message):
        frame = message.body[0]
        writes.append(frame)
        if len(writes) == 1:
            attempted.set()
            await settle.wait()
            return Message(
                message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS,
            )
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    backend._bus = SimpleNamespace(call=AsyncMock(side_effect=request))
    assert await coordinator.async_connect()
    monkeypatch.setattr(qualified, "WRITE_TIMEOUT", 0.2)
    start = MOVES["back_up"] if action == "motion" else RECALLS["preset_flat"]
    with virtual_clock():
        operation = asyncio.create_task(coordinator.async_execute_controller_command(
            (lambda ctrl: ctrl.hold_control("back_up", 30_000))
            if action == "motion" else (lambda ctrl: ctrl.preset_flat()),
        ))
        await attempted.wait()
        stop = coordinator.admit_stop_command() if end == "stop" else None
        if end == "deadline":
            await asyncio.sleep(0.11 if action == "motion" else 0.21)
        if end == "peer":
            client.address = OTHER_ADDRESS
        assert writes == [start]
        settle.set()
        if end == "peer":
            with pytest.raises(BedNotConnectedError):
                await operation
        elif end == "deadline" and action == "preset":
            with pytest.raises(TimeoutError):
                await operation
        else:
            await operation
        if stop is not None:
            await stop

    assert writes == [start] + ([RELEASE] if end == "stop" or (end == "deadline" and action == "motion") else [])
    client.write_gatt_char.assert_not_awaited()


async def test_smart_sleep_schedules_the_return_then_recalls_zero_gravity(runtime, freezer):
    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, SmartrestController)
    spec = next(s for s in controller.controller_button_specs if s.key == "smartrest_smart_sleep")
    assert spec.hold is None and not spec.requires_confirmation
    assert spec.entity_registry_enabled_default and spec.translation_key == "catalog_preset"
    assert spec.card.section == "presets"
    freezer.move_to(datetime(2026, 12, 6, 12, 34, 56, tzinfo=dt_util.get_default_time_zone()))
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await ControllerActionButton(coordinator, spec).async_press()
    # The app's frozen SmartSleep vector S-1 (12:34:56, return at 13:14), then
    # its zero gravity recall.
    assert written(client) == [
        bytes.fromhex("EA FE 16 38 22 0C 0E 0D 00 00 00 02 7E"),
        bytes.fromhex("E5 FE 16 21 00 00 01 E4"),
    ]


async def test_smart_sleep_stop_cancels_the_recall(runtime, monkeypatch):
    from custom_components.adjustable_bed.profiles import smartrest as app

    coordinator, client = runtime
    _configure_client(client)
    assert await coordinator.async_connect()
    monkeypatch.setattr(app, "SMART_SLEEP_RECALL_DELAY_S", 30)
    client.write_gatt_char.reset_mock()
    task = asyncio.create_task(
        coordinator.async_execute_controller_command(lambda c: c.smart_sleep())
    )
    while not client.write_gatt_char.await_count:
        await asyncio.sleep(0)
    await coordinator.async_stop_command()
    await task
    assert written(client)[0][:3] == bytes.fromhex("EA FE 16")
    assert bytes.fromhex("E5 FE 16 21 00 00 01 E4") not in written(client)
