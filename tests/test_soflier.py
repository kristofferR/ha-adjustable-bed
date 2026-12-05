"""Exercise Soflier admission and cancellation through the normal BLE callers."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.keeson import qualified
from custom_components.adjustable_bed.beds.keeson import soflier as bed
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import keeson_qualified as admission
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from tests.form_helpers import past_fitting_apps
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, gatt, written

MOVE = bytes.fromhex("e5 fe 16 01 00 00 00 05")
RELEASE = bytes.fromhex("e5 fe 16 00 00 00 00 06")
CLOCK = bytes.fromhex("e7 80 01 7e 0b 02 06 07 08 f7")


def _advertise(
    monkeypatch, name="SmB-demo", *, age=0, connectable=True, packet_name=True, raw_available=True,
):
    raw = bytes((len(name) + 1, 0x09)) + name.encode() if packet_name else b""
    info = SimpleNamespace(
        address=ADDRESS, connectable=connectable, raw=raw if raw_available else None, name=name,
        advertisement=SimpleNamespace(local_name=name, platform_data=({"Name": name},)),
        source="hci0", rssi=-55, time=advertisement_time_marker() - age,
        manufacturer_data={}, service_uuids=[],
    )
    monkeypatch.setattr(admission.bluetooth, "async_last_service_info", lambda *a, **kw: info)


def _configure_client(client, *, role="write", address=ADDRESS):
    client.address = address
    client.services = gatt("p1")
    writer = client.services[0].characteristics[0]
    # The two roles can live under any services. FFE4 need not support notify.
    client.services[0].uuid = "service-a"
    client.services[1].uuid = "service-b"
    client.services[1].characteristics[0].properties = ["read"]
    writer.properties = [role]
    if role == "dual":
        writer.properties = ["write", "write-without-response"]
    if role == "missing":
        client.services[1].characteristics.clear()
    if role == "duplicate-writer":
        client.services[1].characteristics.append(writer)
    if role == "duplicate-receiver":
        receiver = client.services[1].characteristics[0]
        client.services[0].characteristics.append(receiver)
    return writer


def _coordinator(hass, *, confirmed=True, bed_type=const.BED_TYPE_SOFLIER):
    confirmation = (
        {const.CONF_GARDAFLEX_CONFIRMED_ADDRESS: ADDRESS if confirmed else ""}
        if bed_type == const.BED_TYPE_GARDAFLEX
        else {const.CONF_SOFLIER_RECEIVER_CONFIRMED: confirmed}
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN, title=bed_type, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: bed_type, **confirmation},
    )
    entry.add_to_hass(hass)
    return AdjustableBedCoordinator(hass, entry)


@pytest.fixture
def runtime(monkeypatch, hass, mock_coordinator_connected, mock_bleak_client):
    _advertise(monkeypatch)
    monkeypatch.setattr(admission, "CLOCK_SETTLE_S", 0)
    return _coordinator(hass), mock_bleak_client


@pytest.mark.parametrize("name", ["base-42", "smb-42"])
def test_shared_names_and_ffe5_never_select_soflier(name, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = name
    info.service_uuids = [const.KEESON_BASE_SERVICE_UUID]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != const.BED_TYPE_SOFLIER
    assert const.BED_TYPE_SOFLIER not in (result.ambiguous_types or ())


@pytest.mark.parametrize(
    "advertisement",
    [
        {"name": "base123"},
        {"age": 100},
        {"connectable": False},
        {"packet_name": False},
        {"raw_available": False},
    ],
)
def test_candidate_requires_the_fresh_connectable_packet_name(hass, monkeypatch, advertisement):
    _advertise(monkeypatch, **advertisement)
    with pytest.raises(BleakError, match="fresh Bluetooth name"):
        admission.RECEIVERS[const.BED_TYPE_SOFLIER].require_candidate(hass, ADDRESS)


@pytest.mark.parametrize(
    ("role", "peer", "confirmed", "accepted"),
    [
        ("write", ADDRESS, True, True),
        ("write-without-response", ADDRESS.lower(), True, True),
        ("dual", ADDRESS, True, False),
        ("read", ADDRESS, True, False),
        ("missing", ADDRESS, True, False),
        ("duplicate-writer", ADDRESS, True, False),
        ("duplicate-receiver", ADDRESS, True, False),
        ("write", "AA:BB:CC:DD:EE:01", True, False),
        ("write", ADDRESS, False, False),
    ],
)
async def test_setup_proves_address_and_roles_without_writing(
    hass, monkeypatch, mock_bleak_client, role, peer, confirmed, accepted,
):
    _advertise(monkeypatch)
    _configure_client(mock_bleak_client, role=role, address=peer)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    freshness, device = _fresh_gate("hci0", -55)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    report = await flow._probe_capabilities(
        ADDRESS, "auto", const.BED_TYPE_SOFLIER, qualified_keeson_confirmed=confirmed,
    )
    assert report.qualified_keeson_receiver_valid is accepted
    if confirmed:
        assert establish.await_args.kwargs["use_services_cache"] is False
        mock_bleak_client.disconnect.assert_awaited_once()
    else:
        establish.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()


async def test_manual_flow_requires_owner_and_retries_without_a_positive_check(
    hass, enable_custom_integrations, monkeypatch,
):
    from tests.form_helpers import finish_new_bed

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    create = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Soflier app"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    refused = await flow.async_step_profile_questions(
        {const.CONF_SOFLIER_RECEIVER_CONFIRMED: False},
    )
    assert refused["errors"][const.CONF_SOFLIER_RECEIVER_CONFIRMED] == (
        "soflier_receiver_confirmation_required"
    )
    with monkeypatch.context() as setup:
        probe = AsyncMock(return_value={"type": "progress"})
        setup.setattr(flow, "async_step_setup_progress", probe)
        result = await flow.async_step_profile_questions(
            {const.CONF_SOFLIER_RECEIVER_CONFIRMED: True},
        )
        await finish_new_bed(flow, result)
        probe.assert_awaited_once()

    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_soflier_receiver"
    assert (await flow.async_step_retry_soflier_receiver({"action": "finish"}))["type"] == "form"
    create.assert_not_awaited()

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(connected=True, writable_count=1, qualified_keeson_receiver_valid=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "verify_connection"
    assert (await flow.async_step_verify_connection({}))["type"] == "create_entry"
    assert create.await_args.kwargs["data"][const.CONF_SOFLIER_RECEIVER_CONFIRMED] is True


@pytest.mark.parametrize("role", ["write", "dual"])
async def test_reconfigure_requires_the_same_check(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, role,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, version=5, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LINAK},
    )
    entry.add_to_hass(hass)
    original = dict(entry.data)
    _advertise(monkeypatch, "base-confirmed")
    _configure_client(mock_bleak_client, role=role)

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=mock_bleak_client),
    )
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=_fresh_gate("hci0", -55)),
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await past_fitting_apps(hass, result)
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_SOFLIER})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(
        result["flow_id"], {const.CONF_SOFLIER_RECEIVER_CONFIRMED: True},
    )
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if role == "write" else "migration_check_failed")
    assert entry.data == original
    manager.async_abort(result["flow_id"])
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.disconnect.assert_awaited_once()


@pytest.mark.parametrize("response", [True, False])
async def test_runtime_clock_and_fixed_recalls(runtime, monkeypatch, response):
    target, client = runtime
    writer = _configure_client(client, role="write" if response else "write-without-response")
    monkeypatch.setattr(qualified.dt_util, "now", lambda: datetime(2026, 12, 2, 6, 7, 8))
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, bed.SoflierController)
    assert written(client) == [CLOCK]
    client.start_notify.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    assert controller.supports_clock_sync and controller.alarm_capability is None
    assert controller.memory_slot_count == 0
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs"]

    assert await target.async_connect()
    assert written(client) == [CLOCK]
    for spec in controller.controller_button_specs:
        assert spec.hold is None
        await target.async_execute_controller_command(spec.press_fn)
    assert [data.hex() for data in written(client)[1:]] == [
        "e5fe1600000008fe", "e5fe1600100000f6", "e5fe1600000040c6", "e5fe160080000086",
        "e5fe1600200000e6", "e5fe1600400000c6", "e5fe160000010005",
    ]
    assert all(
        call.args[0] is writer and call.kwargs == {"response": response}
        for call in client.write_gatt_char.await_args_list
    )
    assert codec.clock(datetime(2000, 1, 1)) == bytes.fromhex("e7 80 01 64 00 01 00 00 00 32")


@pytest.mark.parametrize("end", ["stop", "deadline", "new-client", "new-generation"])
async def test_busy_submitted_write_settles_before_one_original_link_release(
    runtime, end,
):
    target, client = runtime
    _configure_client(client)
    assert await target.async_connect()
    client.write_gatt_char.reset_mock()
    submitted = asyncio.Event()
    finish = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == MOVE:
            submitted.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    replacement = Mock(is_connected=True, write_gatt_char=AsyncMock())
    stop = None
    async with asyncio.timeout(2):
        movement = asyncio.create_task(target.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("back_up", 20 if end == "deadline" else 550)
        ))
        await submitted.wait()
        if end == "deadline":
            await asyncio.sleep(0.04)
            assert written(client) == [MOVE]
            assert not movement.done()
        else:
            stop = target.admit_stop_command()
            await asyncio.sleep(0)
            assert not stop.done()
            if end == "new-generation":
                target._position_connection_generation += 1
            elif end == "new-client":
                target._client = replacement
        finish.set()
        if end in ("new-client", "new-generation"):
            assert stop is not None
            with pytest.raises(BedNotConnectedError):
                await stop
            await asyncio.gather(movement, return_exceptions=True)
        else:
            await movement
            if stop is not None:
                await stop
    assert written(client) == ([MOVE] if end.startswith("new-") else [MOVE, RELEASE])
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("end", ["stop", "deadline"])
async def test_expired_queued_first_frame_never_writes(runtime, end):
    target, client = runtime
    _configure_client(client)
    assert await target.async_connect()
    client.write_gatt_char.reset_mock()
    controller = target.controller
    assert isinstance(controller, bed.SoflierController)
    entered = asyncio.Event()

    async def move(ctrl):
        entered.set()
        await ctrl.hold_control("back_up", 20 if end == "deadline" else 550)

    async with asyncio.timeout(2), controller._ble_lock:
        movement = asyncio.create_task(target.async_execute_controller_command(move))
        await entered.wait()
        if end == "stop":
            await target.admit_stop_command()
        await movement
    client.write_gatt_char.assert_not_awaited()


async def test_queued_move_keeps_refreshes_100_ms_apart(runtime):
    target, client = runtime
    _configure_client(client)
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, bed.SoflierController)
    writes = []

    with virtual_clock() as clock:
        started = clock.time()

        async def write(_char, frame, *, response):
            writes.append((round(1000 * (clock.time() - started)), frame))

        client.write_gatt_char.side_effect = write
        async with controller._ble_lock:
            movement = asyncio.create_task(controller.hold_control("back_up", 320))
            await asyncio.sleep(0.08)
        await movement
    assert writes == [(80, MOVE), (180, MOVE), (280, MOVE), (320, RELEASE)]


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_SOFLIER, const.BED_TYPE_GARDAFLEX])
@pytest.mark.parametrize("phase", ["setup", "runtime"])
@pytest.mark.parametrize("qualification", ["fresh", "cached-only", "rerouted", "host-only"])
async def test_proxy_uses_only_the_fresh_discovery(
    mock_coordinator_connected, mock_async_ble_device_from_address, mock_bleak_client,
    monkeypatch, hass, phase, qualification, bed_type,
):
    target, initial = _coordinator(hass, bed_type=bed_type), mock_bleak_client
    _advertise(monkeypatch, "base-demo")
    monkeypatch.setattr(admission, "CLOCK_SETTLE_S", 0)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_async_ble_device_from_address.return_value.details = {"source": "proxy"}
    replacement = Mock(
        is_connected=True, disconnect=AsyncMock(), write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(), read_gatt_char=AsyncMock(),
    )
    _configure_client(initial)
    _configure_client(replacement, role="missing" if qualification == "cached-only" else "write")
    for client in (initial, replacement):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING
            | (0 if qualification == "host-only" else BluetoothProxyFeature.CACHE_CLEARING)
        )
        client._connected_scanner = SimpleNamespace(
            source="other" if client is replacement and qualification == "rerouted" else "proxy",
        )
        client.clear_cache = AsyncMock(return_value=True)
    clients = (initial,) if qualification == "host-only" else (initial, replacement)

    def disconnect(client):
        async def close():
            client.is_connected = False
        return close

    for client in clients:
        client.disconnect.side_effect = disconnect(client)
    establish = AsyncMock(side_effect=clients)
    plausible_fresh = qualification == "fresh"
    if phase == "setup":
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        freshness, device = _fresh_gate("proxy", -55)
        device.address = ADDRESS
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
        report = await flow._probe_capabilities(
            ADDRESS, "auto", bed_type, qualified_keeson_confirmed=True,
        )
        assert report.qualified_keeson_receiver_valid is plausible_fresh
        replacement.write_gatt_char.assert_not_awaited()
    else:
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_connection.establish_connection", establish,
        )
        assert await target.async_connect() is plausible_fresh
        assert replacement.write_gatt_char.await_count == int(plausible_fresh)
    assert initial.clear_cache.await_count == (0 if qualification == "host-only" else 1)
    assert all(call.kwargs["use_services_cache"] is False for call in establish.await_args_list)
    initial.write_gatt_char.assert_not_awaited()
