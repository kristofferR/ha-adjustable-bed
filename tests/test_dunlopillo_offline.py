"""Dunlopillo 2.2 offline layout, using frozen app vectors and mocked GATT."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi import APIVersion, BluetoothProxyFeature, DeviceInfo
from aioesphomeapi.api_pb2 import (
    BluetoothGATTNotifyDataResponse,  # ty: ignore[missing-module-member]
    BluetoothGATTNotifyResponse,  # ty: ignore[missing-module-member]
    BluetoothGATTReadResponse,  # ty: ignore[missing-module-member]
    BluetoothGATTWriteResponse,  # ty: ignore[missing-module-member]
)
from bleak.backends.device import BLEDevice
from bleak_esphome.backend.client import ESPHomeClient, ESPHomeClientData
from bleak_esphome.backend.device import ESPHomeBluetoothDevice
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow as flows
from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.furnimove import dunlopillo
from custom_components.adjustable_bed.beds.furnimove.controller import DOT_WRITE, RF_NAME
from custom_components.adjustable_bed.beds.furnimove.dunlopillo import (
    DunlopilloOfflineController,
    select_roles,
)
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.discovery_hints.dunlopillo_offline import SCAN_SERVICE
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import dunlopillo_offline as app
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from tests.error_helpers import raises_key
from tests.form_helpers import answer_app, form_fields, options_of
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress
from tests.test_dynasty_base_a_esphome import _Proxy
from tests.test_furnimove import char, make_controller

ADDRESS = "AA:BB:CC:DD:EE:FF"
OTHER_ADDRESS = "AA:BB:CC:DD:EE:12"


def test_scan_signals_offer_the_app_without_identifying_the_receiver():
    info = SimpleNamespace(
        name="Generic device", address=ADDRESS, service_uuids=[SCAN_SERVICE],
        manufacturer_data={}, service_data={},
    )
    assert detect_bed_type_detailed(info).bed_type is None
    info.manufacturer_data = {1643: b""}
    result = detect_bed_type_detailed(info)
    assert result.bed_type == const.BED_TYPE_OKIN_HANDLE
    assert const.BED_TYPE_DUNLOPILLO_OFFLINE in result.ambiguous_types
    info.service_uuids = ["0000180f-0000-1000-8000-00805f9b34fb", SCAN_SERVICE]
    info.manufacturer_data = {1643: b"", 1: b""}
    result = detect_bed_type_detailed(info)
    assert const.BED_TYPE_DUNLOPILLO_OFFLINE not in (result.ambiguous_types or [])


@pytest.mark.parametrize(
    "chars",
    ([char(DOT_WRITE)], [char(app.WRITE), char(app.WRITE, ("read",))]),
)
def test_receiver_requires_last_ordinary_role_to_be_writable(chars):
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=[SimpleNamespace(characteristics=chars)],
    )
    with pytest.raises(BedNotConnectedError, match="missing the command characteristic"):
        select_roles(client, ADDRESS)


@pytest.mark.parametrize(
    ("model", "payload", "expected"),
    [
        ("CU170", "09000000021600000216", (True, True, True)),
        ("other", "09001602000016020000", (True, True, True)),
        ("CU170", "09000000000400000004", (False, None, True)),
        ("other", "09000400000004000000", (False, None, True)),
        ("CU170", "09001602000016020000", (False, False, False)),
        ("other", "09000000021600000216", (False, False, False)),
        ("other", "09001402000010000000", (False, True, False)),
        ("", "09000000000000000000", (False, False, False)),
        ("CU170", "0a000000021600000216", (None, None, None)),
    ],
)
async def test_frozen_feedback_vectors(model, payload, expected):
    coordinator = make_controller("00000")._coordinator
    coordinator.client.address = ADDRESS
    controller = DunlopilloOfflineController(coordinator)
    await controller.async_discover_capabilities()
    controller._publish("furnimove_model", model)
    controller._parse_feedback(bytes.fromhex(payload))
    assert tuple(
        controller.protocol_diagnostics[key]
        for key in ("furnimove_ubl", "furnimove_sync", "furnimove_child_lock")
    ) == expected


async def test_manual_setup_loads_only_the_fixed_offline_layout(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "user"}
    flow._selected_bed_type = const.BED_TYPE_DUNLOPILLO_OFFLINE
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        assert not {
            const.CONF_FURNIMOVE_REMOTE, const.CONF_MOTOR_COUNT,
            const.CONF_HAS_MASSAGE, const.CONF_PROTOCOL_VARIANT,
        }.intersection(form_fields(result["data_schema"]))
        result = await flow.async_step_finish_settings(
            {CONF_NAME: "Dunlopillo bed", const.CONF_CONNECTION_MODE: "idle"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][const.CONF_MOTOR_COUNT] == 2
    assert not reads_positions(result["data"])
    assert not result["data"][const.CONF_HAS_MASSAGE]
    assert const.CONF_FURNIMOVE_REMOTE not in result["data"]


@pytest.fixture
async def bed(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    mock_config_entry_data, mock_establish_connection, monkeypatch, request,
):
    monkeypatch.setattr(app, "MODEL_READ_SECONDS", 0)
    monkeypatch.setattr(app, "FEEDBACK_READ_SECONDS", 0)
    writer = char(app.WRITE, ("write-without-response",))
    shadow_feedback = char(app.FEEDBACK, ("notify",))
    feedback = char(app.FEEDBACK, ("read", "notify"))
    model = char(app.MODEL, ("read",))
    name = char(app.NAME, ("write",))
    firmware = char("00002a26-0000-1000-8000-00805f9b34fb", ("read",))
    mock_bleak_client.services = [
        SimpleNamespace(
            uuid="unrelated-parent",
            characteristics=[char(app.WRITE), shadow_feedback, model, firmware],
        ),
        SimpleNamespace(
            uuid="another-parent", characteristics=[writer, feedback, name, char(DOT_WRITE), char(RF_NAME)],
        ),
    ]
    mock_bleak_client.read_gatt_char.side_effect = [b"CU170", bytes.fromhex("09000000000000000000")]
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Dunlopillo",
        unique_id=ADDRESS,
        version=AdjustableBedConfigFlow.VERSION,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
        data={
            **mock_config_entry_data,
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_DUNLOPILLO_OFFLINE,
            const.CONF_MOTOR_PULSE_COUNT: getattr(request, "param", 1),
            const.CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device, = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    entities = {
        entity.unique_id.removeprefix(f"{ADDRESS}_"): entity.entity_id
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    return SimpleNamespace(
        client=mock_bleak_client, writer=writer, feedback=feedback, shadow_feedback=shadow_feedback,
        model=model, name=name, device=device.id, entities=entities, entry=entry,
        connect=mock_establish_connection,
    )


def _replacement(*chars, address=ADDRESS, source=None, features=0):
    async def disconnect():
        client.is_connected = False

    client = SimpleNamespace(
        address=address,
        is_connected=True,
        services=[SimpleNamespace(uuid="fresh-parent", characteristics=list(chars))],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(return_value=b""),
        write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(side_effect=disconnect),
        pair=AsyncMock(),
        clear_cache=AsyncMock(return_value=True),
    )
    if source is not None:
        client._connected_scanner = SimpleNamespace(source=source)
        client._backend = Mock(spec=ESPHomeClient, _feature_flags=features)
    return client


def _wrong_proxy_peer(*, after_refresh):
    cached = _replacement(
        char(app.WRITE), address=ADDRESS.lower() if after_refresh else OTHER_ADDRESS,
        source="test-proxy",
        features=BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING,
    )
    if not after_refresh:
        return [cached]
    return [cached, _replacement(char(app.WRITE), address=OTHER_ADDRESS, source="test-proxy")]


@pytest.mark.parametrize("after_refresh", [False, True])
@pytest.mark.parametrize("reconfigure", [False, True])
async def test_wrong_peer_cannot_be_saved(hass, enable_custom_integrations, monkeypatch, after_refresh, reconfigure):
    clients = _wrong_proxy_peer(after_refresh=after_refresh)
    connect = AsyncMock(side_effect=clients)
    device = SimpleNamespace(address=ADDRESS, name="Dunlopillo", details={})
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(flows, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr(flows, "get_discovered_service_info", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(flows.AdjustableBedConfigFlow, "_verification_possible", lambda _flow: True)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    manager = hass.config_entries.flow
    bed_type = const.BED_TYPE_DUNLOPILLO_OFFLINE
    original = {
        CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LINAK,
        const.CONF_MOTOR_COUNT: 2,
    }
    entry = None
    if reconfigure:
        entry = MockConfigEntry(domain=const.DOMAIN, title="Bed", unique_id=ADDRESS, version=5, data=original)
        entry.add_to_hass(hass)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        assert result["step_id"] == "reconfigure_bed_type"
        result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: bed_type})
    else:
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "manual"})
        result = await answer_app(hass, result, bed_type)
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(
            result["flow_id"], {CONF_NAME: "Dunlopillo bed", const.CONF_CONNECTION_MODE: "idle"}
        )
    result = await _advance_progress(hass, result)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == ("migration_check_failed" if reconfigure else "verify_connection")
    assert set(options_of(form_fields(result["data_schema"])["action"])) == (
        {"keep", "retry"} if reconfigure else {"change_app", "retry"}
    )
    if entry is not None:
        assert entry.data == original
    else:
        assert not hass.config_entries.async_entries(const.DOMAIN)

    assert connect.await_count == len(clients)
    assert clients[0].clear_cache.await_count == int(after_refresh)
    for client in clients:
        client.start_notify.assert_not_awaited()
        client.read_gatt_char.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("after_refresh", [False, True])
async def test_loaded_cover_never_uses_a_wrong_peer(hass, bed, after_refresh):
    await hass.services.async_call(
        "button", "press", {"entity_id": bed.entities["disconnect"]}, blocking=True,
    )
    coordinator = loaded_runtime(hass, bed.entry.entry_id)
    coordinator._max_retries = 1
    clients = _wrong_proxy_peer(after_refresh=after_refresh)
    bed.connect.reset_mock()
    bed.connect.side_effect = clients
    with raises_key("dunlopillo_offline_peer", BedNotConnectedError):
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": bed.entities["back"]}, blocking=True,
        )
    assert bed.connect.await_count == len(clients)
    assert clients[0].clear_cache.await_count == int(after_refresh)
    assert coordinator.client is None
    for client in clients:
        client.start_notify.assert_not_awaited()
        client.read_gatt_char.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
    bed.client.write_gatt_char.assert_not_awaited()


def _combine(bed, duration_ms=60000):
    return {
        "device_id": bed.device, "first_motor": "back", "second_motor": "legs",
        "first_direction": "up", "second_direction": "up", "duration_ms": duration_ms,
    }


@pytest.mark.parametrize("bed", [20], indirect=True)
@pytest.mark.parametrize("command", ["combined", "back", "flat"])
async def test_running_public_move_does_not_resume_on_reconnected_client(hass, bed, monkeypatch, command):
    reached_refresh = asyncio.Event()
    allow_refresh = asyncio.Event()

    async def pause_refresh(*_args):
        reached_refresh.set()
        await allow_refresh.wait()
        return True

    monkeypatch.setattr(DunlopilloOfflineController, "_pause", pause_refresh)
    action = {
        "combined": (const.DOMAIN, "furnimove_move_simultaneously", _combine(bed)),
        "back": ("cover", "open_cover", {"entity_id": bed.entities["back"]}),
        "flat": ("button", "press", {"entity_id": bed.entities["preset_flat"]}),
    }[command]
    move = asyncio.create_task(hass.services.async_call(*action, blocking=True))
    try:
        await asyncio.wait_for(reached_refresh.wait(), 2)
        old = bed.client
        fresh = _replacement(char(app.WRITE))
        bed.connect.side_effect = None
        bed.connect.return_value = fresh
        old.is_connected = False
        bed.connect.await_args.kwargs["disconnected_callback"](old)
        coordinator = loaded_runtime(hass, bed.entry.entry_id)
        generation = coordinator.connection_generation
        assert await coordinator.async_ensure_connected()
        assert coordinator.client is fresh and coordinator.connection_generation > generation
        assert not move.done()
        allow_refresh.set()
        await asyncio.wait_for(move, 2)
        fresh.write_gatt_char.assert_not_awaited()
        old.write_gatt_char.assert_awaited_once()
    finally:
        if not move.done():
            move.cancel()
            await asyncio.gather(move, return_exceptions=True)


async def test_combined_deadline_includes_time_spent_in_first_write_after_submission(hass, bed):
    async def slow_write(*_args, **_kwargs):
        await asyncio.sleep(1)

    bed.client.write_gatt_char.side_effect = slow_write
    with virtual_clock():
        started = asyncio.get_running_loop().time()
        await hass.services.async_call(
            const.DOMAIN, "furnimove_move_simultaneously", _combine(bed, 200), blocking=True,
        )
        elapsed = asyncio.get_running_loop().time() - started
    assert elapsed == pytest.approx(0.2)
    assert [write.args[1].hex() for write in bed.client.write_gatt_char.await_args_list] == [
        "040200000005",
    ]


@pytest.mark.parametrize("hang", [False, True])
async def test_optional_status_timeouts_leave_reconnected_writer_ready(hass, bed, hang):
    finish_gatt = asyncio.Event()

    async def silent_gatt(*_args):
        await finish_gatt.wait()
        raise TimeoutError

    writer = char(app.WRITE)
    feedback = char(app.FEEDBACK, ("read", "notify"))
    model = char(app.MODEL, ("read",))
    fresh = _replacement(writer, feedback, model)
    fresh.start_notify.side_effect = silent_gatt if hang else TimeoutError
    fresh.read_gatt_char.side_effect = silent_gatt if hang else TimeoutError
    await hass.services.async_call(
        "button", "press", {"entity_id": bed.entities["disconnect"]}, blocking=True,
    )
    bed.connect.side_effect = None
    bed.connect.return_value = fresh

    move = asyncio.create_task(hass.services.async_call(
        "cover", "open_cover", {"entity_id": bed.entities["back"]}, blocking=True,
    ))
    try:
        with virtual_clock():
            completed, _ = await asyncio.wait({move}, timeout=10)
            assert move in completed
    finally:
        finish_gatt.set()
        await move
    fresh.write_gatt_char.assert_awaited_once_with(writer, bytes.fromhex("040200000001"), response=True)
    fresh.stop_notify.assert_awaited_once_with(feedback)
    assert [read.args[0] for read in fresh.read_gatt_char.await_args_list] == [model, feedback]
    fresh.start_notify.await_args.args[1](feedback, bytearray.fromhex("09001602000016020000"))
    await hass.async_block_till_done()
    assert hass.states.get(bed.entities["furnimove_child_lock"]).state == "unknown"
    assert hass.states.get(bed.entities["dunlopillo_under_bed_light"]).state == "unknown"


@pytest.mark.parametrize("during_subscribe", [True, False])
async def test_early_cu170_notification_gates_motion_after_model_read(hass, bed, during_subscribe):
    writer = char(app.WRITE)
    feedback = char(app.FEEDBACK, ("read", "notify"))
    model = char(app.MODEL, ("read",))
    fresh = _replacement(writer, feedback, model)
    locked = bytearray.fromhex("09000000021600000216")
    before_model = []

    def notify_locked():
        fresh.start_notify.await_args.args[1](feedback, locked)

    async def subscribe(_characteristic, _callback):
        if during_subscribe:
            notify_locked()

    async def read(characteristic):
        if characteristic is model:
            if not during_subscribe:
                notify_locked()
            diagnostics = loaded_runtime(hass, bed.entry.entry_id).controller.protocol_diagnostics
            before_model.append(diagnostics["furnimove_child_lock"])
            return b"CU170"
        assert characteristic is feedback
        raise TimeoutError

    fresh.start_notify.side_effect = subscribe
    fresh.read_gatt_char.side_effect = read
    await hass.services.async_call(
        "button", "press", {"entity_id": bed.entities["disconnect"]}, blocking=True,
    )
    bed.connect.side_effect = None
    bed.connect.return_value = fresh

    with raises_key("dunlopillo_child_lock_active", ServiceValidationError):
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": bed.entities["back"]}, blocking=True,
        )
    await hass.async_block_till_done()
    assert before_model == [None]
    assert hass.states.get(bed.entities["furnimove_child_lock"]).state == "on"
    assert hass.states.get(bed.entities["dunlopillo_under_bed_light"]).state == "on"
    fresh.write_gatt_char.assert_not_awaited()


async def test_notify_restart_fences_retired_callback_on_same_link(hass, bed):
    controller = loaded_runtime(hass, bed.entry.entry_id).controller
    retired = bed.client.start_notify.await_args.args[1]
    locked = bytearray.fromhex("09000000021600000216")
    unlocked = bytearray.fromhex("09000000000000000000")
    child_lock = "furnimove_child_lock"

    async def stop(characteristic):
        assert characteristic is bed.feedback
        retired(characteristic, locked)
        assert controller.protocol_diagnostics[child_lock] is False

    async def read(characteristic):
        if characteristic is bed.model:
            retired(bed.feedback, locked)
            current = bed.client.start_notify.await_args.args[1]
            current(bed.feedback, locked)
            assert controller.protocol_diagnostics[child_lock] is None
            return b"CU170"
        raise TimeoutError

    bed.client.stop_notify.side_effect = stop
    bed.client.read_gatt_char.side_effect = read
    await controller.start_notify()
    retired(bed.feedback, unlocked)
    assert controller.protocol_diagnostics[child_lock] is True
    with raises_key("dunlopillo_child_lock_active", ServiceValidationError):
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": bed.entities["back"]}, blocking=True,
        )
    bed.client.write_gatt_char.assert_not_awaited()


def _proxy_feedback_bed(*, read_model=False):
    proxy = _Proxy()
    handle, cccd_handle = proxy.handle, proxy.handle + 1
    backend = ESPHomeClient(
        BLEDevice(ADDRESS, "Dunlopillo", {"source": "test-proxy", "address_type": 0}),
        client_data=ESPHomeClientData(
            bluetooth_device=ESPHomeBluetoothDevice("test-proxy", "00:00:00:00:00:01"),
            client=proxy.api,
            device_info=DeviceInfo.from_dict({
                "bluetooth_proxy_feature_flags": BluetoothProxyFeature.REMOTE_CACHING.value,
            }),
            api_version=APIVersion(1, 10),
            title="test proxy",
            scanner=None,
        ),
    )
    backend._is_connected = True
    proxy.address = backend._address_as_int
    writer = char(app.WRITE, ("write-without-response",))
    feedback = char(app.FEEDBACK, ("notify",))
    feedback.handle = handle
    feedback.get_descriptor.return_value = SimpleNamespace(handle=cccd_handle)
    model = char(app.MODEL, ("read",))
    model.handle = cccd_handle + 1
    client = _replacement(writer, feedback, model) if read_model else _replacement(writer, feedback)
    client._backend = backend
    client.stop_notify.side_effect = backend.stop_notify
    client.read_gatt_char.side_effect = backend.read_gatt_char
    coordinator = make_controller()._coordinator
    coordinator.client = client
    coordinator.motor_pulse_count = 1
    controller = DunlopilloOfflineController(coordinator)
    sent = asyncio.Event()
    proxy.transport.on_request = sent.set
    handlers = proxy.connection._message_handlers

    def acknowledge_notify():
        message = BluetoothGATTNotifyResponse(address=proxy.address, handle=handle)
        proxy.connection.process_packet(84, message.SerializeToString())

    async def acknowledge_cccd():
        await sent.wait()
        sent.clear()
        assert handlers[BluetoothGATTWriteResponse]
        message = BluetoothGATTWriteResponse(address=proxy.address, handle=cccd_handle)
        proxy.connection.process_packet(83, message.SerializeToString())

    return SimpleNamespace(
        proxy=proxy, backend=backend, handle=handle, client=client, writer=writer, model=model,
        controller=controller, coordinator=coordinator, sent=sent, handlers=handlers,
        acknowledge_notify=acknowledge_notify, acknowledge_cccd=acknowledge_cccd,
    )


@pytest.mark.parametrize("outcome", ["timeout", "cancel_timeout", "cancel_ack", "replace_ack", "ok"])
async def test_proxy_subscription_settles_installed_matcher_before_leaving_link(outcome, monkeypatch):
    if outcome.endswith("timeout"):
        monkeypatch.setattr(dunlopillo, "_OPTIONAL_GATT_TIMEOUT", 0.05)
    bed = _proxy_feedback_bed()
    proxy, backend, handle = bed.proxy, bed.backend, bed.handle
    controller, client, writer, handlers = bed.controller, bed.client, bed.writer, bed.handlers
    replacement = _replacement(writer)
    async with asyncio.timeout(5):
        start = asyncio.create_task(controller.start_notify())
        await bed.sent.wait()
        assert proxy.transport.requests == 1
        assert len(handlers[BluetoothGATTNotifyDataResponse]) == 1
        if outcome.startswith("cancel"):
            start.cancel()
            await asyncio.sleep(0)
            assert not start.done()
        if outcome == "replace_ack":
            bed.coordinator.client = replacement
        if outcome.endswith("ack") or outcome == "ok":
            bed.sent.clear()
            bed.acknowledge_notify()
        if outcome == "ok":
            await bed.acknowledge_cccd()
            assert proxy.transport.requests == 2
            await start
            assert handle in backend._notify_cancels
            assert len(handlers[BluetoothGATTNotifyDataResponse]) == 1
            await controller.stop_notify()
            assert proxy.transport.requests == 3
        elif outcome.startswith("cancel"):
            with pytest.raises(asyncio.CancelledError):
                await start
        elif outcome == "replace_ack":
            with pytest.raises(BedNotConnectedError):
                await start
            replacement.write_gatt_char.assert_not_awaited()
        else:
            await start
            await controller.move_back_up()
            client.write_gatt_char.assert_awaited_once_with(
                writer, bytes.fromhex("040200000001"), response=False,
            )

    assert not handlers[BluetoothGATTNotifyDataResponse]
    assert not proxy.api._notify_callbacks
    assert not backend._notify_cancels
    if outcome != "timeout":
        client.write_gatt_char.assert_not_awaited()
    if outcome != "ok":
        assert proxy.transport.requests == (1 if outcome == "replace_ack" else 2)
        bed.acknowledge_notify()
        await asyncio.sleep(0)
        assert proxy.transport.requests == (1 if outcome == "replace_ack" else 2)


async def _acknowledge_proxy_subscription(bed):
    await bed.sent.wait()
    bed.sent.clear()
    bed.acknowledge_notify()
    await bed.acknowledge_cccd()


async def test_proxy_cancelled_stop_waits_for_ble_lock_and_allows_restart():
    bed = _proxy_feedback_bed()
    controller, proxy = bed.controller, bed.proxy
    child_lock = "furnimove_child_lock"
    locked = BluetoothGATTNotifyDataResponse(
        address=proxy.address, handle=bed.handle, data=bytes.fromhex("09001602000016020000"),
    )

    async with asyncio.timeout(5):
        start = asyncio.create_task(controller.start_notify())
        await _acknowledge_proxy_subscription(bed)
        await start
        handlers = bed.handlers[BluetoothGATTNotifyDataResponse]
        retired, = handlers

        async with controller._ble_lock:
            stop = asyncio.create_task(controller.stop_notify())
            await asyncio.sleep(0)
            proxy.connection.process_packet(79, locked.SerializeToString())
            assert controller.protocol_diagnostics[child_lock] is None
            stop.cancel()
            await asyncio.sleep(0)
            assert not stop.done()
            assert handlers == {retired}
            assert proxy.transport.requests == 2

        with pytest.raises(asyncio.CancelledError):
            await stop
        assert not handlers
        assert not proxy.api._notify_callbacks
        assert not bed.backend._notify_cancels
        assert proxy.transport.requests == 3

        bed.sent.clear()
        restart = asyncio.create_task(controller.start_notify())
        await _acknowledge_proxy_subscription(bed)
        await restart
        assert bed.handle in bed.backend._notify_cancels
        assert len(handlers) == len(proxy.api._notify_callbacks) == 1
        assert retired not in handlers
        proxy.connection.process_packet(79, locked.SerializeToString())
        assert controller.protocol_diagnostics[child_lock] is True
        await controller.stop_notify()


async def test_proxy_client_replaced_during_model_read_detaches_old_registration(monkeypatch):
    monkeypatch.setattr(app, "MODEL_READ_SECONDS", 0)
    bed = _proxy_feedback_bed(read_model=True)
    proxy = bed.proxy
    replacement = _replacement(char(app.WRITE), char(app.FEEDBACK, ("notify",)))

    async with asyncio.timeout(5):
        start = asyncio.create_task(bed.controller.start_notify())
        await _acknowledge_proxy_subscription(bed)
        await bed.sent.wait()
        assert proxy.transport.requests == 3
        assert bed.handlers[BluetoothGATTReadResponse]
        assert len(bed.handlers[BluetoothGATTNotifyDataResponse]) == 1
        assert bed.handle in bed.backend._notify_cancels

        bed.coordinator.client = replacement
        message = BluetoothGATTReadResponse(
            address=proxy.address, handle=bed.model.handle, data=b"CU170",
        )
        proxy.connection.process_packet(74, message.SerializeToString())
        with pytest.raises(BedNotConnectedError):
            await start

    assert not bed.handlers[BluetoothGATTNotifyDataResponse]
    assert not proxy.api._notify_callbacks
    assert not bed.backend._notify_cancels
    assert proxy.transport.requests == 3
    assert bed.controller.protocol_diagnostics["furnimove_model"] is None
    replacement.start_notify.assert_not_awaited()
    replacement.stop_notify.assert_not_awaited()
    replacement.read_gatt_char.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("cache", ["direct", "none", "cleared", "rerouted", "writer_missing"])
async def test_setup_probe_uses_only_fresh_writer(hass, monkeypatch, cache):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    source = None if cache == "direct" else "test-proxy"
    features = BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
    refresh = cache in {"cleared", "rerouted", "writer_missing"}
    initial = _replacement(char(app.WRITE), source=source, features=features if refresh else 0)
    fresh = _replacement(
        char(DOT_WRITE if cache == "writer_missing" else app.WRITE),
        source="other-proxy" if cache == "rerouted" else source,
    )
    device = SimpleNamespace(address=ADDRESS, name="Dunlopillo", details={})
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(flows, "async_gate_connection", lambda *a, **kw: (evidence, device))
    connect = AsyncMock(side_effect=[initial, fresh] if refresh else [initial])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_DUNLOPILLO_OFFLINE)
    assert report.connected is (cache not in {"rerouted", "writer_missing"}), report.error
    assert initial.clear_cache.await_count == int(refresh)
    assert connect.await_count == (2 if refresh else 1)
    assert all(not call.kwargs["use_services_cache"] for call in connect.await_args_list)
    for client in (initial, fresh):
        client.start_notify.assert_not_awaited()
        client.read_gatt_char.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()


async def test_runtime_reconnect_replaces_proxy_cached_writer(hass, bed):
    await hass.services.async_call(
        "button", "press", {"entity_id": bed.entities["disconnect"]}, blocking=True,
    )
    cached = _replacement(
        char(app.WRITE), source="test-proxy",
        features=BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING,
    )
    writer = char(app.WRITE, ("write-without-response",))
    fresh = _replacement(writer, source="test-proxy")
    bed.connect.reset_mock()
    bed.connect.side_effect = [cached, fresh]
    await hass.services.async_call(
        "cover", "open_cover", {"entity_id": bed.entities["back"]}, blocking=True,
    )
    assert bed.connect.await_count == 2
    assert all(not call.kwargs["use_services_cache"] for call in bed.connect.await_args_list)
    cached.clear_cache.assert_awaited_once()
    cached.disconnect.assert_awaited_once()
    cached.write_gatt_char.assert_not_awaited()
    fresh.write_gatt_char.assert_awaited_once_with(writer, bytes.fromhex("040200000001"), response=False)


async def test_public_controls_replay_all_seven_frozen_frames(hass, bed, monkeypatch):
    async def skip_refresh_wait(*_args):
        return True

    monkeypatch.setattr(DunlopilloOfflineController, "_pause", skip_refresh_wait)

    async def control(domain, action, entity):
        await hass.services.async_call(
            domain, action, {"entity_id": bed.entities[entity]}, blocking=True
        )

    await control("cover", "open_cover", "back")
    await control("cover", "close_cover", "back")
    await control("cover", "open_cover", "legs")
    await control("cover", "close_cover", "legs")
    await control("button", "press", "preset_flat")
    for direction in ("up", "down"):
        await hass.services.async_call(
            const.DOMAIN, "furnimove_move_simultaneously",
            {
                "device_id": bed.device, "first_motor": "back", "second_motor": "legs",
                "first_direction": direction, "second_direction": direction, "duration_ms": 100,
            },
            blocking=True,
        )
    writes = bed.client.write_gatt_char.await_args_list
    assert [call.args[1].hex() for call in writes] == [
        "040200000001", "040200000002", "040200000004", "040200000008",
        "040210000000", "040200000005", "04020000000a",
    ]
    assert all(call.args[0] is bed.writer and call.kwargs["response"] is False for call in writes)
    assert {entity for entity in bed.entities.values() if entity.startswith("cover.")} == {
        bed.entities["back"], bed.entities["legs"],
    }
    assert not any(
        "control_mode" in key or key.startswith(("memory", "massage")) for key in bed.entities
    )


async def test_public_stop_ends_active_refresh_without_a_stop_frame(hass, bed):
    started = asyncio.Event()
    bed.client.write_gatt_char.side_effect = lambda *args, **kwargs: started.set()
    move = asyncio.create_task(hass.services.async_call(
        const.DOMAIN, "furnimove_move_simultaneously",
        {
            "device_id": bed.device, "first_motor": "back", "second_motor": "legs",
            "first_direction": "up", "second_direction": "up", "duration_ms": 60000,
        },
        blocking=True,
    ))
    await asyncio.wait_for(started.wait(), 2)
    await hass.services.async_call(
        const.DOMAIN, "stop_all", {"device_id": bed.device}, blocking=True,
    )
    await asyncio.wait_for(move, 2)
    await hass.async_block_till_done()
    assert [call.args[1].hex() for call in bed.client.write_gatt_char.await_args_list] == [
        "040200000005",
    ]


async def test_feedback_uses_selected_object_and_child_lock_gates_motion(hass, bed):
    assert [call.args[0] for call in bed.client.read_gatt_char.await_args_list] == [
        bed.model, bed.feedback,
    ]
    receiver, on_report = bed.client.start_notify.await_args.args
    assert receiver is bed.feedback
    locked = bytearray.fromhex("09000000021600000216")
    on_report(bed.shadow_feedback, locked)
    on_report(bed.feedback, bytearray.fromhex("0a000000021600000216"))
    await hass.async_block_till_done()
    assert hass.states.get(bed.entities["furnimove_child_lock"]).state == "off"
    on_report(bed.feedback, locked)
    await hass.async_block_till_done()
    assert hass.states.get(bed.entities["furnimove_child_lock"]).state == "on"
    assert hass.states.get(bed.entities["dunlopillo_under_bed_light"]).state == "on"
    with raises_key("dunlopillo_child_lock_active", ServiceValidationError):
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": bed.entities["back"]}, blocking=True,
        )
    bed.client.write_gatt_char.assert_not_awaited()


async def test_public_rename_targets_only_the_selected_writable_name_role(hass, bed):
    # The title update reloads the entry and reads the model and feedback again.
    bed.client.read_gatt_char.side_effect = [b"CU170", bytes.fromhex("09000000000000000000")]
    await hass.services.async_call(
        const.DOMAIN, "rename", {"device_id": bed.device, "name": "SengØ2"}, blocking=True,
    )
    await hass.async_block_till_done()

    bed.client.write_gatt_char.assert_awaited_once_with(
        bed.name, "SengØ2".encode(), response=True,
    )
    assert bed.entry.title == "SengØ2"
    assert loaded_runtime(hass, bed.entry.entry_id) is not None
