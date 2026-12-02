"""Stock MPE Smart Bedding V2 selection and wire contract."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, call

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.ai_bed import controller as bed
from custom_components.adjustable_bed.bluetooth_freshness import FreshnessStatus
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles.ai_bed import FFE0, FFE1, MPE_V2_MODEL_PROFILES
from custom_components.adjustable_bed.profiles.mpe_v2 import receiver_model
from tests.form_helpers import suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_setup_routes import ADDRESS, _typed

# Literal payloads from A89 P1-01–09, P1-11, P1-13, P1-15, P1-17 and P1-36.
MOTION = {
    "head_up": "aa080801000000ab",
    "head_down": "aa080802000000a8",
    "foot_up": "aa080800000100ab",
    "foot_down": "aa080800000200a8",
    "both_up": "aa080801000100aa",
    "both_down": "aa080802000200aa",
}
RECALLS = {
    "sleep_recall": "aa06140200ba",
    "leisure_recall": "aa06140400bc",
    "deep_recall": "aa06140600be",
    "relax_recall": "aa06140800b0",
    "sleep_aid_recall": "aa06140f00b7",
    "decomp_recall": "aa06141100a9",
}
RELEASE = bytes.fromhex("aa080800000000aa")
HEARTBEAT = bytes.fromhex("aa07c900000064")


@pytest.mark.parametrize(
    ("model", "selectors", "interval"),
    [
        ("201", ("MpeV2B-1", "MpeV2L-1", "MpeV2B-3"), 300),
        ("203", ("MpeV2L-3",), 300),
        ("202", ("MpeV2L-2", "MpeV2B-2"), 500),
        ("207", ("MpeV2L-7", "MpeV2B-7"), 500),
        ("209", ("MpeV2L-9", "MpeV2B-9"), 500),
    ],
)
def test_stock_models_and_vectors(model, selectors, interval):
    for selector in selectors:
        assert receiver_model(f"prefix-{selector}-M2") == model
        assert receiver_model(selector.lower()) is None
    profile = MPE_V2_MODEL_PROFILES[model]
    assert profile.refresh_ms == interval
    expected = MOTION | RECALLS if interval == 500 else MOTION
    assert {k: profile.encode(a).hex() for k, a in profile.actions.items()} == expected
    assert profile.execution.hold_controls == MOTION.keys()


def test_factory_priority_and_other_routes():
    assert receiver_model("MpeV2L-3-MpeV2B-3") == "201"
    assert receiver_model("MpeV2B-7-MpeV2L-9") == "209"
    for name in (
        "MpeV3L-5-MpeV2L-1", "H122-MpeV2L-1", "MpeV2C-5", "MpeV3C-5",
        "limos", "MPE_HJ008", "M800",
    ):
        assert receiver_model(name) is None


@pytest.mark.parametrize(("name", "candidate"), [
    ("MpeV2B-3", True), ("mpev2b-3", False), ("Receiver", False),
])
def test_shared_service_cannot_select_the_app(mock_bluetooth_service_info, name, candidate):
    info = mock_bluetooth_service_info
    info.name = info.device.name = name
    info.service_uuids = [FFE0]
    match = detect_bed_type_detailed(info)
    assert (const.BED_TYPE_MPE_V2 in (match.bed_type, *(match.ambiguous_types or ()))) is candidate
    assert config_flow._confident_auto_detect(match) != const.BED_TYPE_MPE_V2


def receiver(
    address=ADDRESS, *, name="MpeV2B-3", properties=("write-without-response", "notify"), service=True,
):
    control = SimpleNamespace(uuid=FFE1, handle=7, properties=properties)
    services = MagicMock()
    services.get_service.side_effect = lambda uuid: (
        SimpleNamespace(characteristics=[control]) if uuid == FFE0 and service else None
    )
    client = MagicMock(
        address=address,
        is_connected=True,
        services=services,
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        _connected_device=BLEDevice(address, name, {}),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, control


async def live_controller(client, model, name):
    coordinator = _FactoryCoordinator()
    coordinator.client = client
    coordinator.address = ADDRESS
    coordinator.entry.data[const.CONF_BLE_DEVICE_NAME] = "MpeV2B-3"
    coordinator.handle_controller_state_updates = MagicMock()
    coordinator.record_command_trace = MagicMock()
    coordinator.hass.async_create_background_task = lambda coro, name: asyncio.create_task(coro)
    controller = await create_controller(
        coordinator, const.BED_TYPE_MPE_V2, model, client, device_name=name,
    )
    assert isinstance(controller, bed.MpeV2Controller)
    return coordinator, controller


@pytest.mark.parametrize(
    ("name", "address", "properties", "service", "error"),
    [
        (None, ADDRESS, ("write", "notify"), True, "mpe_v2_model"),
        ("MpeV2B-2", ADDRESS, ("write", "notify"), True, "mpe_v2_model"),
        ("MpeV2B-3", "11:22:33:44:55:77", ("write", "notify"), True, "mpe_v2_address"),
        ("MpeV2B-3", ADDRESS, ("read", "notify"), True, "mpe_v2_gatt"),
        ("MpeV2B-3", ADDRESS, ("write", "read"), True, "mpe_v2_gatt"),
        ("MpeV2B-3", ADDRESS, ("write", "notify"), False, "mpe_v2_gatt"),
    ],
)
async def test_runtime_gate_requires_live_name_address_and_roles(name, address, properties, service, error):
    client, _ = receiver(address, name=name, properties=properties, service=service)
    _, controller = await live_controller(client, "201", "MpeV2B-3")
    with pytest.raises(BedNotConnectedError) as failure:
        await controller.start_notify()
    assert failure.value.translation_key == error
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_failed_subscription_never_enables_writes():
    client, _ = receiver()
    client.start_notify.side_effect = BleakError("subscription failed")
    _, controller = await live_controller(client, "201", "MpeV2B-3")
    with pytest.raises(BleakError, match="subscription failed"):
        await controller.start_notify()
    with pytest.raises(BleakError, match="connection changed"):
        await controller.action("head_up")
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("model", "name", "interval", "properties", "response"),
    [
        ("203", "MpeV2L-3", 0.3, ("write", "indicate"), True),
        ("207", "MpeV2B-7", 0.5, ("write", "write-without-response", "notify"), False),
    ],
)
async def test_bounded_motion_cadence_and_release(monkeypatch, model, name, interval, properties, response):
    client, control = receiver(name=name, properties=properties)
    _, controller = await live_controller(client, model, name)
    writes = []

    async def write(_control, data, *, response):
        writes.append((asyncio.get_running_loop().time(), data))

    client.write_gatt_char.side_effect = write
    movement = bytes.fromhex(MOTION["head_up"])
    duration = 2 * interval + 0.02
    try:
        with virtual_clock() as clock:
            monkeypatch.setattr(bed, "monotonic", clock.time)
            await controller.start_notify()
            start = clock.time()
            await controller.hold_control("head_up", round(duration * 1000))
            assert [when - start for when, _ in writes] == pytest.approx([
                interval, 2 * interval, duration, duration,
            ])
            assert client.write_gatt_char.await_args_list == [
                call(control, movement, response=response),
                call(control, movement, response=response),
                call(control, RELEASE, response=response),
                call(control, RELEASE, response=response),
            ]
            if model == "207":
                await controller.action("decomp_recall")
                assert client.write_gatt_char.await_args == call(
                    control, bytes.fromhex(RECALLS["decomp_recall"]), response=False
                )
                assert len(writes) == 5
            await asyncio.sleep(15)
            if response:
                assert len(writes) == 4
            else:
                assert writes[-1] == (pytest.approx(start + 15), HEARTBEAT)
                assert client.write_gatt_char.await_args == call(control, HEARTBEAT, response=False)
    finally:
        await controller.stop_keepalive()


async def test_waiting_for_ble_lock_cannot_start_an_expired_hold(monkeypatch):
    client, control = receiver()
    _, controller = await live_controller(client, "201", "MpeV2B-3")
    try:
        with virtual_clock() as clock:
            monkeypatch.setattr(bed, "monotonic", clock.time)
            await controller.start_notify()
            async with controller._ble_lock:
                hold = asyncio.create_task(controller.hold_control("head_up", 400))
                await asyncio.sleep(0.8)
            await hold
    finally:
        await controller.stop_keepalive()
    assert client.write_gatt_char.await_args_list == [call(control, RELEASE, response=False)] * 2


async def test_cancel_after_motion_drops_release_when_the_link_changes(monkeypatch):
    client, control = receiver()
    replacement, _ = receiver()
    coordinator, controller = await live_controller(client, "201", "MpeV2B-3")
    first = asyncio.Event()

    async def write(*_args, **_kwargs):
        first.set()

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock() as clock:
            monkeypatch.setattr(bed, "monotonic", clock.time)
            await controller.start_notify()
            task = asyncio.create_task(controller.hold_control("head_up", 1000))
            await first.wait()
            coordinator.client = replacement
            coordinator.cancel_command.set()
            await task
            with pytest.raises(BedNotConnectedError) as failure:
                await controller.start_notify()
            assert failure.value.translation_key == "mpe_v2_address"
    finally:
        await controller.stop_keepalive()
    client.write_gatt_char.assert_awaited_once_with(
        control, bytes.fromhex(MOTION["head_up"]), response=False,
    )
    replacement.start_notify.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("reconfigure", [False, True])
@pytest.mark.parametrize("receiver_status", ["qualified", "wrong_model", "wrong_gatt", "stale"])
async def test_setup_and_reconfigure_require_read_only_receiver_qualification(
    hass, enable_custom_integrations, monkeypatch, reconfigure, receiver_status,
):
    manager = hass.config_entries.flow
    client, _ = receiver(
        name="MpeV2L-3" if receiver_status == "wrong_model" else "MpeV2B-3",
        service=receiver_status != "wrong_gatt",
    )
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    device.name = "MpeV2B-3"
    if receiver_status == "stale":
        evidence = replace(evidence, status=FreshnessStatus.MISSING)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    dis = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", dis)
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)

    entry = None
    before = {}
    if reconfigure:
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Existing bed", "bed_type": const.BED_TYPE_LINAK},
        )
        entry.add_to_hass(hass)
        before = dict(entry.data)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(result["flow_id"], {"bed_type": const.BED_TYPE_MPE_V2})
    else:
        result = await _typed(hass, const.BED_TYPE_MPE_V2)
    assert result["step_id"] == "profile_questions"
    assert suggested(result, "protocol_variant") is None
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {"protocol_variant": "201"})
    if entry is None:
        result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)

    if entry is not None:
        assert result["step_id"] == (
            "migration_confirm" if receiver_status == "qualified" else "migration_check_failed"
        )
        assert dict(entry.data) == before
        manager.async_abort(flow_id)
    else:
        assert result["step_id"] == "verify_connection"
        if receiver_status == "qualified":
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"]["protocol_variant"] == "201"
        else:
            with pytest.raises(InvalidData):
                await manager.async_configure(flow_id, {"action": "finish"})
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)

    if receiver_status == "stale":
        connect.assert_not_awaited()
    else:
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    dis.assert_not_awaited()


@pytest.mark.parametrize("runtime", [False, True], ids=["setup_probe", "runtime"])
async def test_cached_proxy_roles_cannot_admit_mpe_v2(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, runtime,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    cached, _ = receiver()
    fresh, _ = receiver(service=False)
    for client in (cached, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    mock_establish_connection.side_effect = [cached, fresh]

    if runtime:
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={"address": ADDRESS, "bed_type": const.BED_TYPE_MPE_V2, "protocol_variant": "201"},
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert not await coordinator.async_connect()
        finally:
            await coordinator.async_shutdown()
    else:
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("proxy", -55)
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, device))
        monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_MPE_V2, "201")
        assert report.mpe_v2_receiver_valid is False

    cached.clear_cache.assert_awaited_once()
    cached.disconnect.assert_awaited_once()
    assert mock_establish_connection.await_count == 2
    assert all(
        not attempt.kwargs["use_services_cache"]
        for attempt in mock_establish_connection.await_args_list
    )
    for client in (cached, fresh):
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
