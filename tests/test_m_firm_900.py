"""M-Firm 900 profile vectors and scanner-specific admission."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.backends.device import BLEDevice
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.components import bluetooth
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _build_paired_children, config_flow, const
from custom_components.adjustable_bed.beds.rize_contempo_iii import require_receiver
from custom_components.adjustable_bed.codec.okin_5a import command, request
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profiles.m_firm_900 import M_FIRM_900
from custom_components.adjustable_bed.profiles.rize_contempo_iii import TEARDOWN
from tests.m_firm_900_vectors import VECTORS
from tests.test_config_flow import _fresh_gate
from tests.test_rize_contempo_iii import (
    ADDRESS,
    BED,
    MFIRM,
    MFIRM_FRAMES,
    RIGHT,
    packet,
    receiver,
    scanner_device,
    scanner_view,
    selection,
    written,
)


@pytest.mark.parametrize(("vector", "action", "literal"), VECTORS, ids=[row[0] for row in VECTORS])
def test_signed_vectors(vector, action, literal):
    expected = bytes.fromhex(literal)
    encoded = request(expected[1]) if len(expected) == 4 else command(expected[5], expected[4])
    assert encoded == expected, vector
    if action == "activate":
        assert M_FIRM_900.wake == (expected,)
    elif action == "teardown":
        assert expected == TEARDOWN
    else:
        assert M_FIRM_900.frame(action) == expected


def test_profile_scope():
    assert set(M_FIRM_900.frames) == MFIRM_FRAMES.keys() - {"activate", "teardown"}
    assert M_FIRM_900.execution.hold_controls == {
        "head_up", "head_down", "feet_up", "feet_down", "lumbar_up", "lumbar_down",
        "massage_up_held", "massage_down_held",
    }
    assert not supports_single_address_pairing(MFIRM)


async def test_two_receivers_combine_like_the_app_tandem_mode(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
):
    # The app's second address slot fans every frame out to both receivers (P1-T2).
    infos = {address: packet(address) for address in (ADDRESS, RIGHT)}
    scanner = scanner_view(*infos.values())
    devices = {
        address: SimpleNamespace(
            scanner=scanner, advertisement=info, ble_device=BLEDevice(address, info.name, {}),
        )
        for address, info in infos.items()
    }
    clients = {address: receiver(address) for address in infos}
    for client in clients.values():
        client._connected_scanner = scanner
    mock_establish_connection.side_effect = lambda _cls, device, *_a, **_kw: clients[device.address]
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda _ha, address, **_kw: infos[address])
    monkeypatch.setattr(
        bluetooth, "async_scanner_devices_by_address", lambda _ha, address, **_kw: [devices[address]],
    )
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda _ha, _source: scanner)
    data = build_pair_entry_data(
        selection(bed_type=MFIRM), selection(RIGHT, bed_type=MFIRM), name="Tandem",
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    children = _build_paired_children(hass, entry)
    pair = PairedBedCoordinator(hass, entry, children)
    for child in children.values():
        child._max_retries = 1
    try:
        await pair.async_execute_controller_command(lambda c: c.preset_flat(), side=const.SIDE_BOTH)
        expected = [MFIRM_FRAMES["activate"], MFIRM_FRAMES["flat"]]
        assert written(clients[ADDRESS]) == written(clients[RIGHT]) == expected
        await pair.async_execute_controller_command(lambda c: c.massage_on(), side=const.SIDE_RIGHT)
        assert written(clients[ADDRESS]) == expected
        assert written(clients[RIGHT]) == [*expected, MFIRM_FRAMES["massage_on"]]
    finally:
        await pair.async_shutdown()


@pytest.mark.parametrize("confirmation", (None, RIGHT, "aa:bb:cc:dd:ee:ff"))
async def test_runtime_rejects_legacy_or_foreign_confirmation(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, confirmation,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        **selection(),
        const.CONF_BED_TYPE: MFIRM,
        const.CONF_M_FIRM_900_RECEIVER: confirmation,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    info = packet()
    sighting = scanner_device(info)
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: info)
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", lambda *_a, **_kw: [sighting])
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda *_a: sighting.scanner)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    try:
        assert not await coordinator.async_connect()
        mock_establish_connection.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("outcome", ("foreign", "unknown", "stale", "invalidated"))
def test_live_receiver_requires_the_actual_scanners_current_raw_packet(hass, monkeypatch, outcome):
    client = receiver()
    info = packet()
    connected = scanner_device(info)
    client._connected_scanner = connected.scanner
    if outcome == "foreign":
        client._connected_scanner = SimpleNamespace(source="other")
    elif outcome == "unknown":
        del client._connected_scanner
    elif outcome == "stale":
        connected.scanner.discovered_device_timestamps[ADDRESS] -= 1000
    elif outcome == "invalidated":
        connected.advertisement = SimpleNamespace(rssi=-127)
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: info)
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", lambda *_a, **_kw: [connected])
    monkeypatch.setattr(
        bluetooth, "async_scanner_by_source",
        lambda _hass, source: connected.scanner if source == connected.scanner.source else None,
    )
    with pytest.raises(BedNotConnectedError) as error:
        require_receiver(hass, ADDRESS, bed_type=MFIRM, client=client)
    assert error.value.translation_key == const.CONF_M_FIRM_900_RECEIVER


@pytest.mark.parametrize("qualified", (False, True))
@pytest.mark.parametrize("runtime", (False, True), ids=("setup", "runtime"))
@pytest.mark.parametrize("pinned", (False, True), ids=("auto", "preferred"))
async def test_reroute_checks_the_connecting_scanner(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, qualified, runtime, pinned,
):
    planned = packet(source="planned")
    actual = packet(source="actual", name=b"Base iFlex" if qualified else b"Other bed", age=2)
    preferred = "planned" if pinned else "auto"
    admitted = qualified and not pinned
    client = receiver()
    if not admitted:
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client.clear_cache = AsyncMock(return_value=True)

    async def connect(*_args, **_kwargs):
        return client

    mock_establish_connection.side_effect = connect
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: planned)
    mock_scanners = {info.source: scanner_device(info) for info in (planned, actual)}
    client._connected_scanner = mock_scanners[actual.source].scanner
    monkeypatch.setattr(
        bluetooth, "async_scanner_devices_by_address", lambda *_a, **_kw: list(mock_scanners.values()),
    )
    monkeypatch.setattr(
        bluetooth, "async_scanner_by_source", lambda _hass, source: mock_scanners[source].scanner,
    )
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    if runtime:
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            **selection(bed_type=MFIRM), const.CONF_PREFERRED_ADAPTER: preferred,
        })
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is admitted
            assert written(client) == ([MFIRM_FRAMES["activate"]] if admitted else [])
        finally:
            await coordinator.async_shutdown()
    else:
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("planned", -55)
        device.address = ADDRESS
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, preferred, MFIRM)
        assert report.iflex_verified_bed_type == (MFIRM if admitted else None)
        client.write_gatt_char.assert_not_awaited()
        assert not client.is_connected
    if not admitted:
        client.clear_cache.assert_not_awaited()


@pytest.mark.parametrize(
    "qualifying,runtime,initial",
    [
        (True, False, "cached"),
        (False, False, "cached"),
        (True, True, "cached"),
        (False, True, "cached"),
        (True, False, "empty"),
        (True, False, "passive"),
        (True, False, "stale"),
        (True, False, "preferred"),
    ],
)
async def test_auto_uses_connectable_scanner(
    hass, monkeypatch, mock_establish_connection, qualifying, runtime, initial,
):
    from habluetooth import BaseHaRemoteScanner, central_manager
    from habluetooth.manager import BluetoothManager
    from homeassistant.components.bluetooth import api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    manager = BluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for name in (
        "async_last_service_info", "async_scanner_by_source",
        "async_scanner_devices_by_address", "async_ble_device_from_address",
    ):
        monkeypatch.setattr(bluetooth, name, getattr(api, name))
    selected = BaseHaRemoteScanner("selected", "selected", connectable=True)
    passive = BaseHaRemoteScanner("passive", "passive", connectable=False)
    stale = BaseHaRemoteScanner("stale", "stale", connectable=True)
    remove_stale = manager.async_register_scanner(stale)
    remove_selected = manager.async_register_scanner(selected)
    remove_passive = manager.async_register_scanner(passive)
    client = receiver()
    client._connected_scanner = selected
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
    info = packet(name=b"Bed iFlex" if qualifying else b"Other bed")
    passive_info = packet(name=b"iFlex passive" if not qualifying else b"Other bed", age=0.25)

    def publish_packets():
        if initial != "passive":
            passive._async_on_raw_advertisement(ADDRESS, -35, passive_info.raw, {}, passive_info.time)
        selected._async_on_raw_advertisement(ADDRESS, -70, info.raw, {}, info.time)

    def register_callback(hass, callback, address):
        unsubscribe = api.async_register_advertisement_callback(hass, callback, address)
        asyncio.get_running_loop().call_soon(publish_packets)
        return unsubscribe

    try:
        if initial == "cached":
            publish_packets()
            merged = api.async_last_service_info(hass, ADDRESS, connectable=False)
            assert merged is not None and merged.source == "passive"
        else:
            if initial == "passive":
                passive._async_on_raw_advertisement(
                    ADDRESS, -35, passive_info.raw, {}, passive_info.time,
                )
            monkeypatch.setattr(config_flow, "_PROBE_ADVERTISEMENT_WAIT_SECONDS", 0.05)
            if initial in ("stale", "preferred"):
                old_info = packet(name=b"Bed iFlex", age=100)
                stale._async_on_raw_advertisement(ADDRESS, -30, old_info.raw, {}, old_info.time)
                prediction = config_flow.async_predict_path(hass, ADDRESS, "auto")
                assert prediction.chosen is not None and prediction.chosen.source == "stale"
            monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register_callback)
        if runtime:
            entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=MFIRM))
            entry.add_to_hass(hass)
            coordinator = AdjustableBedCoordinator(hass, entry)
            coordinator._max_retries = 1
            try:
                assert await coordinator.async_connect() is qualifying
                assert mock_establish_connection.await_count == int(qualifying)
                assert written(client) == ([MFIRM_FRAMES["activate"]] if qualifying else [])
            finally:
                await coordinator.async_shutdown()
        else:
            flow = config_flow.AdjustableBedConfigFlow()
            flow.hass = hass
            preferred = "stale" if initial == "preferred" else "auto"
            report = await flow._probe_capabilities(
                ADDRESS, preferred, MFIRM, wait_progress=Mock() if initial != "cached" else None,
            )
            if initial in ("stale", "preferred"):
                merged = api.async_last_service_info(hass, ADDRESS, connectable=True)
                assert merged is not None and merged.source == "stale"
            if initial == "preferred":
                assert report.error == "not_advertising"
                mock_establish_connection.assert_not_awaited()
                return
            if initial == "cached":
                assert report.predicted_path is not None and report.predicted_path.source == "selected"
            assert report.source == ("selected" if qualifying else None)
            assert report.iflex_verified_bed_type == (MFIRM if qualifying else None), report.error
            assert mock_establish_connection.await_count == int(qualifying)
            assert client.disconnect.await_count == int(qualifying)
            client.write_gatt_char.assert_not_awaited()
    finally:
        remove_passive()
        remove_selected()
        remove_stale()


@pytest.fixture
def bluetooth_manager(hass, monkeypatch):
    from habluetooth import BaseHaScanner, central_manager
    from habluetooth.manager import BluetoothManager
    from homeassistant.components.bluetooth import api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    class TestBluetoothManager(BluetoothManager):
        deferred_disconnects: list[BaseHaScanner] | None = None

        def _async_disconnect_clients(self, scanner: BaseHaScanner) -> None:
            if self.deferred_disconnects is None:
                super()._async_disconnect_clients(scanner)
            else:
                self.deferred_disconnects.append(scanner)

    manager = TestBluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for name in (
        "async_last_service_info", "async_scanner_by_source",
        "async_scanner_devices_by_address", "async_ble_device_from_address",
    ):
        monkeypatch.setattr(bluetooth, name, getattr(api, name))
    return manager


def test_gardaflex_cannot_borrow_another_scanners_freshness(hass, bluetooth_manager):
    from bleak.exc import BleakError
    from habluetooth import BaseHaRemoteScanner

    from custom_components.adjustable_bed.profiles.keeson_qualified import RECEIVERS

    strong = BaseHaRemoteScanner("strong", "strong", connectable=True)
    weak = BaseHaRemoteScanner("weak", "weak", connectable=True)
    remove_strong = bluetooth_manager.async_register_scanner(strong)
    remove_weak = bluetooth_manager.async_register_scanner(weak)
    try:
        old = packet(name=b"base-123", age=100)
        new = packet(name=b"Unrelated", age=1)
        strong._async_on_raw_advertisement(ADDRESS, -30, old.raw, {}, old.time)
        weak._async_on_raw_advertisement(ADDRESS, -70, new.raw, {}, new.time)
        assert bluetooth.async_last_service_info(hass, ADDRESS, connectable=True).source == "strong"
        with pytest.raises(BleakError, match="requires a fresh Bluetooth name"):
            RECEIVERS[const.BED_TYPE_GARDAFLEX].require_candidate(hass, ADDRESS)
    finally:
        remove_weak()
        remove_strong()


@pytest.mark.parametrize(
    ("runtime", "strong_route"),
    [(runtime, case) for runtime in (False, True) for case in (
        "removed", "stale", "preferred", "stale_preferred", "parsed", "parsed_preferred",
    )] + [(True, case) for case in (
        "replaced_at_stabilization", "replaced_at_resume", "replaced_during_wake",
        "replaced_during_resume", "replaced_while_active", "expired_after_teardown", "expired_while_active",
    )],
)
async def test_only_fresh_registered_scanner_reaches_the_backend(
    hass, monkeypatch, bluetooth_manager, runtime, strong_route,
):
    import bleak
    import bleak_retry_connector
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
    from habluetooth import BaseHaRemoteScanner, HaBluetoothConnector
    from habluetooth.wrappers import HaBleakClientWrapper

    from custom_components.adjustable_bed import coordinator_connection
    from custom_components.adjustable_bed.codec.okin_5a import TRANSPORTS

    manager = bluetooth_manager
    monkeypatch.setattr(bleak, "BleakClient", HaBleakClientWrapper)
    monkeypatch.setattr(coordinator_connection, "BleakClient", HaBleakClientWrapper)
    monkeypatch.setattr(bleak_retry_connector, "IS_LINUX", False)

    backend_devices = []
    clients = []

    def backend(device, **_kwargs):
        backend_devices.append(device)
        client = receiver()
        client.is_connected = False
        nus = TRANSPORTS["nus"]
        service = BleakGATTService(None, 1, nus.service_uuid)
        services = BleakGATTServiceCollection()
        services.add_service(service)
        services.add_characteristic(BleakGATTCharacteristic(
            None, 2, nus.write_uuid, ["write-without-response"], lambda: 20, service,
        ))
        client.services = services

        async def connect(*_args, **_kwargs):
            client.is_connected = True

        async def write(_characteristic, data, *_args, **_kwargs):
            if replace_during_wake and data == MFIRM_FRAMES["activate"]:
                replace_scanner()
                await asyncio.sleep(0)
                assert client.is_connected

        client.connect = AsyncMock(side_effect=connect)
        client.write_gatt_char.side_effect = write
        clients.append(client)
        return client

    fresh = BaseHaRemoteScanner(
        "fresh", "fresh", HaBluetoothConnector(backend, "fresh", lambda: True), connectable=True,
    )
    strong = BaseHaRemoteScanner(
        "strong", "strong", HaBluetoothConnector(backend, "strong", lambda: True), connectable=True,
    )
    remove_fresh = manager.async_register_scanner(fresh)
    remove_strong = manager.async_register_scanner(strong)
    info = packet()
    strong_info = packet(age=100 if strong_route in ("stale", "stale_preferred") else 0.25)
    if strong_route in ("parsed", "parsed_preferred"):
        strong._async_on_advertisement(
            ADDRESS, -30, "Bed iFlex", [], {}, {}, None, {}, strong_info.time,
        )
    else:
        strong._async_on_raw_advertisement(ADDRESS, -30, strong_info.raw, {}, strong_info.time)
    fresh._async_on_raw_advertisement(ADDRESS, -70, info.raw, {}, info.time)
    replace_during_stabilization = strong_route == "replaced_at_stabilization"
    replace_during_wake = strong_route == "replaced_during_wake"
    replace_on_resume = strong_route in (
        "replaced_at_resume", "replaced_during_resume", "replaced_while_active",
    )
    if strong_route == "removed" or strong_route.startswith(("replaced_", "expired_")):
        remove_strong()
    # Prove the fixture hits the real manager's global history preference.
    merged = bluetooth.async_last_service_info(hass, ADDRESS, connectable=True)
    assert merged is not None and merged.source == "strong"
    fresh_record = fresh.get_discovered_device_advertisement_data(ADDRESS)
    assert fresh_record is not None
    fresh_device, _ = fresh_record

    connect_devices = []
    real_establish_connection = bleak_retry_connector.establish_connection

    async def establish(client_type, device, *args, **kwargs):
        connect_devices.append(device)
        return await real_establish_connection(client_type, device, *args, **kwargs)

    monkeypatch.setattr(bleak_retry_connector, "establish_connection", establish)
    monkeypatch.setattr(coordinator_connection, "establish_connection", establish)
    preferred = {
        "preferred": "fresh", "stale_preferred": "strong", "parsed_preferred": "strong",
    }.get(strong_route, "auto")
    admitted = strong_route not in ("stale_preferred", "parsed_preferred") and not (
        replace_during_stabilization or replace_during_wake
    )
    queued_disconnects = []
    remove_replacement = None

    def replace_scanner():
        nonlocal remove_replacement
        # Hold HA's queued disconnect until the activation attempt has run.
        manager.deferred_disconnects = queued_disconnects
        remove_fresh()
        replacement = BaseHaRemoteScanner(
            "fresh", "fresh", HaBluetoothConnector(backend, "fresh", lambda: True), connectable=True,
        )
        remove_replacement = manager.async_register_scanner(replacement)
        replacement._async_on_raw_advertisement(ADDRESS, -40, info.raw, {}, packet().time)
        assert manager.async_scanner_by_source("fresh") is replacement

    try:
        if runtime:
            entry = MockConfigEntry(domain=const.DOMAIN, data={
                **selection(bed_type=MFIRM), const.CONF_PREFERRED_ADAPTER: preferred,
            })
            entry.add_to_hass(hass)
            coordinator = AdjustableBedCoordinator(hass, entry)
            coordinator._max_retries = 1
            if replace_during_stabilization:
                coordinator._post_connect_delay = 0.015
                original_sleep = asyncio.sleep

                async def sleep(delay):
                    if delay == coordinator._post_connect_delay:
                        replace_scanner()
                        assert coordinator.client.is_connected
                        delay = 0
                    await original_sleep(delay)

                monkeypatch.setattr(asyncio, "sleep", sleep)
            try:
                connected = await coordinator.async_connect()
                assert connected is admitted, coordinator._last_connection_error
                if admitted:
                    assert [bytes(frame) for frame in written(clients[0])] == [MFIRM_FRAMES["activate"]]
                if replace_during_stabilization:
                    assert queued_disconnects == [fresh]
                    clients[0].write_gatt_char.assert_not_awaited()
                if replace_during_wake:
                    assert queued_disconnects == [fresh]
                    assert written(clients[0]) == [MFIRM_FRAMES["activate"]]
                if strong_route.startswith("expired_"):
                    from custom_components.adjustable_bed import bluetooth_freshness

                    controller, client = coordinator.controller, coordinator.client
                    assert controller is not None and client is not None
                    expected = [MFIRM_FRAMES["activate"]]
                    if strong_route == "expired_after_teardown":
                        await controller.async_prepare_disconnect(client)
                        expected.extend((MFIRM_FRAMES["teardown"], MFIRM_FRAMES["activate"]))
                    now = bluetooth_freshness.advertisement_time_marker()
                    monkeypatch.setattr(bluetooth_freshness, "_monotonic", lambda: now + 100)
                    await controller.async_resume_session()
                    assert written(clients[0]) == expected
                if replace_on_resume:
                    controller, client = coordinator.controller, coordinator.client
                    assert controller is not None and client is not None
                    expected = [MFIRM_FRAMES["activate"]]
                    if strong_route != "replaced_while_active":
                        await controller.async_prepare_disconnect(client)
                        expected.append(MFIRM_FRAMES["teardown"])
                    if strong_route == "replaced_during_resume":
                        async def replace_on_write(_characteristic, data, *_args, **_kwargs):
                            assert data == MFIRM_FRAMES["activate"]
                            replace_scanner()
                            await asyncio.sleep(0)
                            assert client.is_connected

                        clients[0].write_gatt_char.side_effect = replace_on_write
                        expected.append(MFIRM_FRAMES["activate"])
                    else:
                        replace_scanner()
                    assert client.is_connected
                    with pytest.raises(BedNotConnectedError):
                        await controller.async_resume_session()
                    assert queued_disconnects == [fresh]
                    assert written(clients[0]) == expected
            finally:
                await coordinator.async_shutdown()
        else:
            flow = config_flow.AdjustableBedConfigFlow()
            flow.hass = hass
            report = await flow._probe_capabilities(ADDRESS, preferred, MFIRM)
            assert report.iflex_verified_bed_type == (MFIRM if admitted else None), (report.source, report.error)
            if admitted:
                assert report.source == "fresh"
                assert not written(clients[0])
        attempted = admitted or replace_during_stabilization or replace_during_wake
        assert len(connect_devices) == len(backend_devices) == int(attempted)
        if attempted:
            assert connect_devices[0] is backend_devices[0] is fresh_device
    finally:
        remove_fresh()
        remove_strong()
        if remove_replacement is not None:
            remove_replacement()


@pytest.mark.parametrize("runtime", (False, True), ids=("setup", "runtime"))
@pytest.mark.parametrize("route", ("current", "removed_initial", "removed_reconnect"))
async def test_proxy_cache_uses_the_connected_scanner_object(
    hass, monkeypatch, bluetooth_manager, mock_establish_connection, runtime, route,
):
    from habluetooth import BaseHaRemoteScanner

    retired = BaseHaRemoteScanner("proxy", "proxy", connectable=True)
    remove_retired = bluetooth_manager.async_register_scanner(retired)
    old_packet = packet()
    retired._async_on_raw_advertisement(ADDRESS, -30, old_packet.raw, {}, old_packet.time)
    remove_retired()
    current = BaseHaRemoteScanner("proxy", "proxy", connectable=True)
    remove_current = bluetooth_manager.async_register_scanner(current)
    fresh_packet = packet(age=0.5)
    current._async_on_raw_advertisement(ADDRESS, -70, fresh_packet.raw, {}, fresh_packet.time)

    first, second = receiver(), receiver()
    for client in (first, second):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = current
        client.clear_cache = AsyncMock(return_value=True)
    if route == "removed_initial":
        first._connected_scanner = retired
    if route == "removed_reconnect":
        second._connected_scanner = retired
    mock_establish_connection.side_effect = [first, second]
    monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)

    admitted = route == "current"
    try:
        if runtime:
            entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=MFIRM))
            entry.add_to_hass(hass)
            coordinator = AdjustableBedCoordinator(hass, entry)
            coordinator._max_retries = 1
            try:
                assert await coordinator.async_connect() is admitted
                assert written(second) == ([MFIRM_FRAMES["activate"]] if admitted else [])
            finally:
                await coordinator.async_shutdown()
        else:
            flow = config_flow.AdjustableBedConfigFlow()
            flow.hass = hass
            report = await flow._probe_capabilities(ADDRESS, "auto", MFIRM)
            assert report.iflex_verified_bed_type == (MFIRM if admitted else None)
            second.write_gatt_char.assert_not_awaited()
        assert first.clear_cache.await_count == int(route != "removed_initial")
        assert mock_establish_connection.await_count == (1 if route == "removed_initial" else 2)
        second.clear_cache.assert_not_awaited()
        first.write_gatt_char.assert_not_awaited()
    finally:
        remove_current()


async def test_replacement_link_needs_new_qualification_and_activation(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
):
    data = {
        **selection(bed_type=MFIRM),
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_RELEASE,
    }
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    original_info, replacement_info = packet(), packet(source="replacement")
    sightings = {info.source: scanner_device(info) for info in (original_info, replacement_info)}
    first, rejected, qualified = receiver(), receiver(), receiver()
    first._connected_scanner = sightings[original_info.source].scanner
    rejected._connected_scanner = qualified._connected_scanner = sightings[replacement_info.source].scanner
    mock_establish_connection.side_effect = [first, rejected, qualified]
    latest = original_info
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: latest)
    monkeypatch.setattr(
        bluetooth, "async_scanner_devices_by_address",
        lambda *_a, **_kw: [sightings[latest.source]],
    )
    monkeypatch.setattr(
        bluetooth, "async_scanner_by_source",
        lambda _hass, source: sightings[source].scanner if source == latest.source else None,
    )
    try:
        assert await coordinator.async_connect()
        first.is_connected = False
        coordinator._on_disconnect(first)
        assert not await coordinator.async_connect()
        latest = replacement_info
        assert await coordinator.async_connect()
        # A delayed disconnect from the original client cannot clear the replacement.
        coordinator._on_disconnect(first)
        await coordinator.async_execute_controller_command(lambda c: c.preset_flat())
        assert written(first) == [MFIRM_FRAMES["activate"]]
        assert not written(rejected)
        assert written(qualified) == [MFIRM_FRAMES["activate"], MFIRM_FRAMES["flat"]]
    finally:
        await coordinator.async_shutdown()
    assert written(qualified)[-1] == MFIRM_FRAMES["teardown"]
