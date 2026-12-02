"""Frozen Easy Rest P1 frames, receiver admission and release ordering."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.easy_rest import EasyRestController, resolve_receiver
from custom_components.adjustable_bed.bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    advertisement_time_marker,
)
from custom_components.adjustable_bed.codec.okin_nframe import frame40
from custom_components.adjustable_bed.command_scheduler import (
    CommandIntent,
    CommandKind,
    Delivery,
    DeviceCommandScheduler,
    HoldLease,
    delivered,
)
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.paired_topology import PairedSideError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import easy_rest as app
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _patch_gate
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_sleeptime import _client

ADDRESS = "AA:BB:CC:DD:EE:FF"
FROZEN = {
    "head_up": bytes.fromhex("05 02 00 00 00 01 00"),
    "head_down": bytes.fromhex("05 02 00 00 00 02 00"),
    "foot_up": bytes.fromhex("05 02 00 00 00 04 00"),
    "foot_down": bytes.fromhex("05 02 00 00 00 08 00"),
    "head_foot_up": bytes.fromhex("05 02 00 00 00 05 00"),
    "head_foot_down": bytes.fromhex("05 02 00 00 00 0A 00"),
    "flat": bytes.fromhex("05 02 08 00 00 00 00"),
    "stop": bytes.fromhex("05 02 00 00 00 00 00"),
}


def _advertisement(local_name="SMARTBED0", *, address=ADDRESS, age=0, payload=None, packet_manufacturer=None):
    encoded = local_name.encode() if local_name is not None else b""
    raw = bytes((len(encoded) + 1, 9)) + encoded if encoded else b""
    if packet_manufacturer is not None:
        raw += bytes((len(packet_manufacturer) + 3, 255, 42, 0)) + packet_manufacturer
    return bluetooth.BluetoothServiceInfoBleak(
        name="SMARTBED0",  # Cached/platform name is deliberately the same on both routes.
        address=address,
        rssi=-55,
        manufacturer_data=payload or {},
        service_data={},
        service_uuids=[const.NORDIC_UART_SERVICE_UUID],
        source="scanner",
        device=BLEDevice(address, "SMARTBED0", None),
        advertisement=None,
        connectable=True,
        time=advertisement_time_marker() - age,
        raw=raw or None,
        tx_power=None,
    )


def _uart(**kwargs):
    client = _client(**kwargs)
    client.address = ADDRESS

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    return client


def test_shared_codec_reproduces_admitted_frozen_frames():
    assert {control: frame40(key) for control, key in {
        **app.MOVEMENT, "flat": app.FLAT, "stop": app.STOP,
    }.items()} == FROZEN


@pytest.mark.parametrize(
    ("name", "payload", "expected"),
    [
        ("SmArTbEd4X", {}, True),
        ("SMARTBED", {}, False),
        ("smartbed3", {}, False),
        ("SMARTBED?", {42: bytes.fromhex("FF 44 4F 54 00 31")}, True),
        ("SMARTBED", {19: bytes.fromhex("44 4F 54 00 04")}, True),
        ("SMARTBED8", {19: bytes.fromhex("44 4F 54 01 04")}, True),
        ("SMARTBED?", {19: bytes.fromhex("44 4F 54 01 04")}, False),
        ("STAR254202", {19: bytes.fromhex("44 4F 54 00 04")}, False),
        ("SMARTBED7123", {19: bytes.fromhex("44 4F 54 00 04")}, False),
        ("SMARTBED7404", {19: bytes.fromhex("44 4F 54 00 04")}, True),
        ("SMARTBED94", {19: bytes.fromhex("44 4F 54 00 04")}, False),
        ("SMARTBEDD6", {19: bytes.fromhex("44 4F 54 00 04")}, False),
    ],
)
def test_p1_packet_classifier(name, payload, expected):
    assert app.is_p1(name, payload) is expected


def test_discovery_only_offers_p1_as_an_app_choice():
    p1 = detect_new_bed(_advertisement())
    alternate = detect_new_bed(_advertisement("STAR254202"))
    assert const.BED_TYPE_EASY_REST in p1.ambiguous_types
    assert _confident_auto_detect(p1) != const.BED_TYPE_EASY_REST
    assert const.BED_TYPE_EASY_REST not in (alternate.ambiguous_types or ())


@pytest.mark.parametrize("selector_in_packet", [False, True])
def test_manufacturer_selector_needs_same_packet_as_name(hass, selector_in_packet):
    advertisement = _advertisement(
        "SMARTBED?", payload={42: b"DOT\x00\x31"},
        packet_manufacturer=b"DOT\x00\x31" if selector_in_packet else None,
    )
    detection = detect_new_bed(advertisement)
    assert (const.BED_TYPE_EASY_REST in (detection.ambiguous_types or ())) is selector_in_packet
    with patch.object(bluetooth, "async_last_service_info", return_value=advertisement):
        client = _uart()
        if selector_in_packet:
            assert resolve_receiver(hass, ADDRESS, client).client is client
        else:
            with pytest.raises(BedNotConnectedError):
                resolve_receiver(hass, ADDRESS, client)


def test_cached_bluez_name_does_not_qualify_after_rssi_update(hass):
    bluez = pytest.importorskip("bleak.backends.bluezdbus.scanner")
    observations = []

    def collect(device, advertisement):
        observations.append(bluetooth.BluetoothServiceInfoBleak.from_scan(
            "host", device, advertisement, advertisement_time_marker(), True,
        ))

    scanner = bluez.BleakScannerBlueZDBus(collect, None, "active", bluez={})
    path = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"
    cached = {"Address": ADDRESS, "Alias": "SMARTBED0", "Name": "SMARTBED0", "RSSI": -55}
    scanner._handle_advertising_data(path, cached)
    scanner._handle_advertising_data(path, {**cached, "RSSI": -43})
    merged = observations[-1]

    assert merged.rssi == -43
    assert merged.raw is None
    assert merged.advertisement.platform_data
    with (
        patch.object(bluetooth, "async_last_service_info", return_value=merged),
        pytest.raises(BedNotConnectedError, match="Easy Rest ER-800"),
    ):
        resolve_receiver(hass, ADDRESS, _uart())


@pytest.mark.parametrize(
    "mismatch",
    ["alternate", "cached_name", "address", "client_address", "stale", "older_p1", "write_role", "service"],
)
async def test_runtime_and_probe_share_the_same_fail_closed_gate(hass, mismatch):
    client = _uart(
        write_property="write" if mismatch == "write_role" else "write-without-response",
        service_uuid="180a" if mismatch == "service" else const.NORDIC_UART_SERVICE_UUID,
    )
    other = "AA:BB:CC:DD:EE:01"
    if mismatch == "client_address":
        client.address = other
    advertisement = _advertisement(
        "STAR254202" if mismatch == "alternate" else None if mismatch == "cached_name" else "SMARTBED0",
        address=other if mismatch == "address" else ADDRESS,
        age=MAX_ADVERTISEMENT_AGE_SECONDS + 1 if mismatch == "stale" else 0,
    )
    observed = [advertisement, advertisement]
    if mismatch == "older_p1":
        observed = [_advertisement(age=1), _advertisement("STAR254202")]
    coordinator = _FactoryCoordinator()
    coordinator.hass = hass
    coordinator.client = client
    controller = EasyRestController(coordinator)

    with (
        patch.object(bluetooth, "async_last_service_info", side_effect=observed * 2),
        pytest.raises(BedNotConnectedError, match="Easy Rest ER-800"),
    ):
        resolve_receiver(hass, ADDRESS, client)
    with (
        patch.object(bluetooth, "async_last_service_info", side_effect=observed),
        pytest.raises(BedNotConnectedError, match="Easy Rest ER-800"),
    ):
        await controller.async_discover_capabilities()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("runtime", [False, True], ids=["setup_probe", "runtime"])
async def test_easy_rest_qualifies_fresh_proxy_writer(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, runtime,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    cached = _uart()
    fresh = _uart(write_property="write")
    for client in (cached, fresh):
        for service in client.services:
            for characteristic in service.characteristics:
                characteristic.descriptors = []
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    mock_establish_connection.side_effect = [cached, fresh]
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *a, **kw: _advertisement())

    if runtime:
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_EASY_REST},
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert not await coordinator.async_connect()
        finally:
            await coordinator.async_shutdown()
    else:
        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("proxy", -55)
        monkeypatch.setattr(
            "custom_components.adjustable_bed.config_flow.async_gate_connection",
            lambda *a, **kw: (evidence, device),
        )
        monkeypatch.setattr("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock())
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_EASY_REST, "auto")
        assert not report.connected

    cached.clear_cache.assert_awaited_once()
    cached.disconnect.assert_awaited_once()
    assert mock_establish_connection.await_count == 2
    assert all(not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list)
    for client in (cached, fresh):
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()


async def _connect(controller, coordinator):
    with patch.object(bluetooth, "async_last_service_info", return_value=_advertisement()):
        await controller.async_discover_capabilities()
    coordinator.connection_generation += 1
    await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))


@pytest.fixture
def runtime():
    coordinator = _FactoryCoordinator()
    coordinator.client = _uart(indicate=True)
    coordinator.connection_generation = 0
    coordinator.record_command_trace = MagicMock()
    return EasyRestController(coordinator), coordinator, coordinator.client


async def test_periodic_movement_and_single_flat_use_the_live_handles(runtime):
    controller, coordinator, client = runtime
    frames = []

    async def write(characteristic, data, *, response):
        assert characteristic is client.services.get_service(
            const.NORDIC_UART_SERVICE_UUID
        ).get_characteristic(const.NORDIC_UART_WRITE_CHAR_UUID)
        assert not response
        frames.append((round(asyncio.get_running_loop().time() * 1000), data))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await _connect(controller, coordinator)
        await controller.hold_control("head_foot_down", 330)
        await controller.preset_flat()

    assert frames == [
        (100, FROZEN["head_foot_down"]),
        (200, FROZEN["head_foot_down"]),
        (300, FROZEN["head_foot_down"]),
        (400, FROZEN["stop"]),
        (500, FROZEN["flat"]),
        (600, FROZEN["stop"]),
    ]
    client.start_notify.assert_awaited_once()
    client.read_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        ("motion", [(200, FROZEN["head_up"]), (300, FROZEN["head_up"]), (400, FROZEN["stop"])]),
        ("flat", [(200, FROZEN["flat"]), (300, FROZEN["stop"])]),
        ("stop", [(200, FROZEN["stop"])]),
    ],
)
async def test_easy_rest_skips_tick_when_writer_is_busy(runtime, operation, expected):
    controller, coordinator, client = runtime
    scheduler = DeviceCommandScheduler("Easy Rest")
    frames = []
    deliveries = []

    async def record(_characteristic, data, *, response):
        frames.append((round(asyncio.get_running_loop().time() * 1000), data))

    async def perform(context):
        coordinator.cancel_command = context.cancel_event
        operations = {
            "motion": lambda: controller.hold_control("head_up", 330),
            "flat": controller.preset_flat,
            "stop": controller.stop_all,
        }
        with delivered(deliveries.append):
            await operations[operation]()

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        await _connect(controller, coordinator)
        async with controller._ble_lock:
            task = asyncio.create_task(scheduler.execute(CommandIntent(perform)))
            await asyncio.sleep(0.15)
            assert frames == []
        await task
    assert frames == expected
    assert deliveries == [Delivery.SENT]
    assert [
        bytes.fromhex(call.kwargs["payload"]["hex"])
        for call in coordinator.record_command_trace.call_args_list
    ] == [frame for _, frame in frames]


async def test_stop_cannot_write_while_subscription_retries(runtime):
    controller, coordinator, client = runtime
    attempted = asyncio.Event()

    async def fail(*_):
        attempted.set()
        raise BleakError("Notification setup failed")

    client.start_notify.side_effect = fail
    with virtual_clock():
        connecting = asyncio.create_task(_connect(controller, coordinator))
        await attempted.wait()
        with pytest.raises(BedNotConnectedError):
            await controller.stop_all()
        with pytest.raises(BleakError, match="Notification setup failed"):
            await connecting
    assert client.start_notify.await_count == 2
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("release_at_ms", "replace_generation"), [(50, False), (150, False), (150, True)])
async def test_stop_preempts_refresh_and_settles_before_replacement(
    runtime, release_at_ms, replace_generation,
):
    controller, coordinator, client = runtime
    scheduler = DeviceCommandScheduler("Easy Rest")
    lane = asyncio.Lock()
    writes = []

    async def write(_char, data, *, response):
        writes.append((round(asyncio.get_running_loop().time() * 1000), data))
        if data == FROZEN["head_up"]:
            await asyncio.sleep(0.16)

    async def movement(context, control):
        async with lane:
            coordinator.cancel_command = context.cancel_event
            await controller.hold_control(control, 1000)

    async def stop(context):
        async with lane:
            coordinator.cancel_command = context.cancel_event
            if replace_generation:
                with pytest.raises(BedNotConnectedError):
                    await controller.stop_all()
                return
            await controller.stop_all()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await _connect(controller, coordinator)
        active = asyncio.create_task(
            scheduler.execute(CommandIntent(lambda ctx: movement(ctx, "head_up")))
        )
        await asyncio.sleep(release_at_ms / 1000)
        queued = asyncio.create_task(
            scheduler.execute(CommandIntent(lambda ctx: movement(ctx, "foot_down")))
        )
        await asyncio.sleep(0)
        if replace_generation:
            coordinator.connection_generation += 1
        await scheduler.admit_stop(stop)
        await asyncio.gather(active, queued)

    if release_at_ms < 100:
        assert writes == [(100, FROZEN["stop"])]
    elif replace_generation:
        assert writes == [(100, FROZEN["head_up"])]
    else:
        assert writes == [(100, FROZEN["head_up"]), (300, FROZEN["stop"])]


@pytest.mark.parametrize(
    "mode", [const.PAIR_CONNECTION_MODE_CONCURRENT, const.PAIR_CONNECTION_MODE_SEQUENTIAL],
)
@pytest.mark.parametrize("motor_stop", [False, True])
async def test_paired_stop_admission_owns_the_original_receiver(hass, mode, motor_stop):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Easy Rest", const.CONF_BED_TYPE: const.BED_TYPE_EASY_REST,
    })
    entry.add_to_hass(hass)
    left = AdjustableBedCoordinator(hass, entry)
    controller = EasyRestController(left)
    left._controller = controller
    pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "easy-rest-test"})
    pair_entry.add_to_hass(hass)
    pair = PairedBedCoordinator(hass, pair_entry, {const.SIDE_LEFT: left}, connection_mode=mode)

    async def attach(client):
        left._client = client
        left._position_connection_generation += 1
        with patch.object(bluetooth, "async_last_service_info", return_value=_advertisement()):
            await controller.async_discover_capabilities()
        await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))

    async def stop():
        if motor_stop:
            await pair.async_stop_motor(lambda ctrl: ctrl.stop_all(), "motor:*", side=const.SIDE_LEFT)
        else:
            await pair.async_stop_command(side=const.SIDE_LEFT)

    old, replacement = _uart(), _uart()
    try:
        with virtual_clock(), patch.object(left, "async_ensure_connected", AsyncMock(return_value=True)):
            await attach(old)
            async with pair._connection_mode_transition_lock, left._command_lock:
                pending = asyncio.create_task(stop())
                await asyncio.sleep(0)
                assert pair.stop_count(const.SIDE_LEFT) == 1
                old.is_connected = False
                controller.on_disconnect()
                await attach(replacement)
            with pytest.raises(PairedSideError) as error:
                await pending
            assert isinstance(error.value.side_errors[const.SIDE_LEFT], BedNotConnectedError)
        old.write_gatt_char.assert_not_awaited()
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        await pair.async_shutdown()


async def test_lease_deadline_is_checked_again_when_a_write_owns_the_lane(runtime):
    controller, coordinator, client = runtime
    scheduler = DeviceCommandScheduler("Easy Rest")
    started = asyncio.Event()
    writes = []

    async def write(_char, data, *, response):
        writes.append((round(asyncio.get_running_loop().time() * 1000), data))

    async def movement(context):
        coordinator.cancel_command = context.cancel_event
        started.set()
        await controller.hold_control("foot_up", 2000)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await _connect(controller, coordinator)
        async with controller._ble_lock:
            task = asyncio.create_task(scheduler.execute(CommandIntent(
                movement, kind=CommandKind.HOLD,
                lease=HoldLease(owner="card", generation=1, action="up", duration_s=0.15),
            )))
            await started.wait()
            await asyncio.sleep(0.18)
        await task

    assert writes == [(200, FROZEN["stop"])]


@pytest.mark.parametrize(
    ("existing", "qualified"), [(False, True), (False, False), (True, True), (True, False)]
)
async def test_flows_require_the_selected_receivers_live_proof(
    hass, enable_custom_integrations, existing, qualified,
):
    manager = hass.config_entries.flow
    p1 = _advertisement()
    entry = None
    previous = None
    if existing:
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
            data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Existing bed", const.CONF_BED_TYPE: "linak"},
        )
        entry.add_to_hass(hass)
        previous = dict(entry.data)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    else:
        result = await manager.async_init(const.DOMAIN, context={"source": "bluetooth"}, data=p1)
        result = await manager.async_configure(
            result["flow_id"], {"bed_type_choice": const.BED_TYPE_EASY_REST},
        )
    client = _uart()
    observed = p1 if qualified else _advertisement("SMARTBED?", payload={42: b"DOT\x00\x31"})
    with (
        _patch_gate("hci0", -55),
        patch.object(bluetooth, "async_last_service_info", return_value=observed),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await manager.async_configure(
            result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_EASY_REST},
        )
        if result.get("step_id") == "finish_settings":
            result = await manager.async_configure(result["flow_id"], {})
        result = await _advance_progress(hass, result)
    client.write_gatt_char.assert_not_awaited()
    if existing:
        assert entry is not None
        assert result["step_id"] == ("migration_confirm" if qualified else "migration_check_failed")
        assert dict(entry.data) == previous
        assert client.start_notify.await_count == int(qualified)
    elif qualified:
        client.start_notify.assert_awaited_once()
        assert result["step_id"] == "verify_connection"
        result = await manager.async_configure(result["flow_id"], {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_ADDRESS] == ADDRESS
    else:
        assert result["step_id"] == "verify_connection"
        with pytest.raises(InvalidData, match="action"):
            await manager.async_configure(result["flow_id"], {"action": "finish"})
        assert not hass.config_entries.async_entries(const.DOMAIN)
        client.start_notify.assert_not_awaited()
