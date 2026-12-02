"""Exercise Power Bob's live route admission with the HA Bluetooth manager."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from habluetooth import BaseHaRemoteScanner, HaBluetoothConnector, central_manager
from habluetooth.manager import BluetoothManager
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import api
from homeassistant.components.bluetooth.const import DATA_MANAGER
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import (
    _build_paired_children,
    bluetooth_freshness,
    config_flow,
    const,
    coordinator_connection,
)
from custom_components.adjustable_bed.codec.okin_5a import TRANSPORTS
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles.keeson_qualified import RECEIVERS
from custom_components.adjustable_bed.profiles.power_bob_ultra import POWER_BOB_ULTRA
from custom_components.adjustable_bed.profiles.rize_contempo_iii import TEARDOWN
from tests.test_rize_contempo_iii import (
    ADDRESS,
    POWER_BOB,
    RIGHT,
    packet,
    receiver,
    selection,
    written,
)


@pytest.fixture
def manager(hass, monkeypatch):
    manager = BluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for name in (
        "async_last_service_info", "async_scanner_by_source", "async_scanner_devices_by_address",
        "async_ble_device_from_address", "async_discovered_service_info",
    ):
        monkeypatch.setattr(bluetooth, name, getattr(api, name))
    monkeypatch.setattr("bleak.BleakClient", HaBleakClientWrapper)
    monkeypatch.setattr(coordinator_connection, "BleakClient", HaBleakClientWrapper)
    monkeypatch.setattr("bleak_retry_connector.get_connected_devices", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        coordinator_connection, "close_stale_connections_by_address", AsyncMock(),
    )
    return manager


def _scanner(
    manager, source, *, age=1, rssi=-55, name=b"iFlex", address=ADDRESS, raw=True, can_connect=None,
):
    client = receiver(address)
    client.is_connected = False
    client.name = "Bed"
    client.set_disconnected_callback = Mock()
    nus = TRANSPORTS["nus"]
    service = BleakGATTService(None, 1, nus.service_uuid)
    client.services = BleakGATTServiceCollection()
    client.services.add_service(service)
    client.services.add_characteristic(BleakGATTCharacteristic(
        None, 2, nus.write_uuid, ["write"], lambda: 20, service,
    ))

    async def connect(*_args, **_kwargs):
        client.is_connected = True

    client.connect = AsyncMock(side_effect=connect)
    scanner = BaseHaRemoteScanner(
        source, source, HaBluetoothConnector(lambda *_a, **_kw: client, source, can_connect or (lambda: True)),
        connectable=True,
    )
    unregister = manager.async_register_scanner(scanner)
    info = packet(address, name=name, age=age)
    if raw:
        scanner._async_on_raw_advertisement(address, rssi, info.raw, {}, info.time)
    else:
        scanner._async_on_advertisement(address, rssi, name.decode(), [], {}, {}, None, {}, info.time)
    return scanner, client, unregister


async def _probe(hass, preferred=const.ADAPTER_AUTO, bed_type=POWER_BOB, *, reporter=None):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    return await flow._probe_capabilities(ADDRESS, preferred, bed_type, reporter=reporter)


def _runtime(hass, preferred=const.ADAPTER_AUTO):
    data = selection(bed_type=POWER_BOB) | {const.CONF_PREFERRED_ADAPTER: preferred}
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 2
    return coordinator


@pytest.mark.parametrize("bed_type", (POWER_BOB, const.BED_TYPE_M_FIRM_900))
@pytest.mark.parametrize("pin_full_scanner", (False, True), ids=("auto", "explicit"))
@pytest.mark.parametrize("fills_during_setup", (False, True), ids=("already-full", "fills"))
async def test_setup_on_a_full_proxy(
    hass, manager, monkeypatch, bed_type, pin_full_scanner, fills_during_setup,
):
    monkeypatch.setattr("bleak_retry_connector.wait_for_disconnect", AsyncMock())
    has_slot = Mock(return_value=fills_during_setup)
    full_scanner, full_backend, remove_full = _scanner(manager, "full", can_connect=has_slot)
    free_scanner, free_backend, remove_free = _scanner(manager, "free", age=2)

    def fill_at_connect(action):
        if action is config_flow.SetupAction.CONNECTING:
            has_slot.return_value = False

    try:
        preferred = full_scanner.source if pin_full_scanner else const.ADAPTER_AUTO
        report = await _probe(hass, preferred, bed_type, reporter=fill_at_connect)
        if pin_full_scanner:
            assert report.iflex_verified_bed_type is None
            assert "connection slot" in report.error
            free_backend.connect.assert_not_awaited()
        else:
            assert report.iflex_verified_bed_type == bed_type, report.error
            assert report.source == free_scanner.source
            assert report.actual_path.source == free_scanner.source
            free_backend.connect.assert_awaited_once()
        full_backend.connect.assert_not_awaited()
        assert written(full_backend) == written(free_backend) == []
    finally:
        remove_free()
        remove_full()


@pytest.mark.parametrize("mode", ("current_expired", "retired_group", "retired_write"))
async def test_paired_commands_revalidate_the_registered_scanner(hass, manager, monkeypatch, mode):
    _, left, remove_left = _scanner(manager, "left")
    scanner, right, remove_right = _scanner(manager, "right", address=RIGHT)
    manager._loop = asyncio.get_running_loop()
    finish_disconnect = asyncio.Event()
    disconnect = right.disconnect.side_effect
    replacement = None
    pending_disconnects = ()

    async def delay_queued_disconnect():
        task = asyncio.current_task()
        if task is not None and task.get_coro().__qualname__ == "BluetoothManager._async_disconnect_client":
            await finish_disconnect.wait()
        await disconnect()

    right.disconnect.side_effect = delay_queued_disconnect
    data = build_pair_entry_data(
        selection(bed_type=POWER_BOB), selection(RIGHT, bed_type=POWER_BOB), name="Pair",
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    children = _build_paired_children(hass, entry)
    pair = PairedBedCoordinator(hass, entry, children)
    for child in children.values():
        child._max_retries = 1
        await child.async_prime_offline_controller()
    try:
        await pair.async_execute_controller_command(lambda c: c.lights_on(), side=const.SIDE_BOTH)
        expected = [POWER_BOB_ULTRA.wake[0], POWER_BOB_ULTRA.frames["light_on"]]
        assert written(left) == written(right) == expected
        assert children[const.SIDE_RIGHT].client._connected_scanner is scanner
        if mode == "current_expired":
            now = bluetooth_freshness.advertisement_time_marker()
            monkeypatch.setattr(bluetooth_freshness, "_monotonic", lambda: now + 100)
            await pair.async_execute_controller_command(lambda c: c.lights_off(), side=const.SIDE_BOTH)
            assert written(left) == written(right) == [*expected, POWER_BOB_ULTRA.frames["light_off"]]
            return
        remove_right()
        pending_disconnects = tuple(manager._background_tasks)
        replacement = _scanner(manager, "right", address=RIGHT)
        assert manager.async_scanner_by_source("right") is replacement[0]
        assert children[const.SIDE_RIGHT].client.is_connected
        if mode == "retired_group":
            with pytest.raises(PairedSideError):
                await pair.async_execute_controller_command(lambda c: c.lights_off(), side=const.SIDE_BOTH)
        else:
            with pytest.raises(BedNotConnectedError):
                await children[const.SIDE_RIGHT].controller.write_command(
                    POWER_BOB_ULTRA.frames["light_off"], cancel_event=asyncio.Event(),
                )
        assert written(left) == written(right) == expected
        replacement[1].connect.assert_not_awaited()
    finally:
        finish_disconnect.set()
        await pair.async_shutdown()
        if replacement is None:
            remove_right()
        else:
            replacement[2]()
        remove_left()
        await asyncio.gather(*pending_disconnects)


def test_gardaflex_rejects_stale_merged_name_with_a_fresh_unrelated_scanner(hass, manager):
    stale, _, remove_stale = _scanner(manager, "stale", rssi=-30, age=100, name=b"base-123")
    _, _, remove_fresh = _scanner(manager, "fresh", rssi=-70, age=1, name=b"Unrelated")
    try:
        merged = api.async_last_service_info(hass, ADDRESS, connectable=True)
        assert merged is not None and merged.source == stale.source
        with pytest.raises(BleakError, match="fresh Bluetooth name"):
            RECEIVERS[const.BED_TYPE_GARDAFLEX].require_candidate(hass, ADDRESS)
    finally:
        remove_fresh()
        remove_stale()


@pytest.mark.parametrize(
    "phase", (
        "stabilizing", "waking", "reactivating", "rewaking", "restoring_active",
        "reactivating_expired", "restoring_expired",
    ),
)
@pytest.mark.parametrize("replace", (False, True), ids=("current", "replaced"))
async def test_runtime_activation_proves_the_connected_scanner_instance(
    hass, manager, monkeypatch, phase, replace,
):
    scanner, backend, remove = _scanner(manager, "same-source")
    coordinator = _runtime(hass)
    coordinator._max_retries = 1
    manager._loop = asyncio.get_running_loop()
    finish_disconnect = asyncio.Event()
    disconnect = backend.disconnect.side_effect
    replacement = None
    pending_disconnects = ()

    async def delay_queued_disconnect():
        task = asyncio.current_task()
        if task is not None and task.get_coro().__qualname__ == "BluetoothManager._async_disconnect_client":
            await finish_disconnect.wait()
        await disconnect()

    backend.disconnect.side_effect = delay_queued_disconnect

    def change_route():
        nonlocal replacement, pending_disconnects
        client = coordinator.client
        assert isinstance(client, HaBleakClientWrapper)
        assert client.is_connected and client._connected_scanner is scanner
        if replace:
            remove()
            pending_disconnects = tuple(manager._background_tasks)
            assert len(pending_disconnects) == 1
            replacement = _scanner(manager, scanner.source)
            assert manager.async_scanner_by_source(scanner.source) is replacement[0]
            assert client.is_connected and client._connected_scanner is scanner

    if phase == "stabilizing":
        delay = 0.123456
        coordinator._post_connect_delay = delay
        original_sleep = asyncio.sleep

        async def sleep(seconds, result=None):
            if seconds == delay:
                change_route()
                return result
            return await original_sleep(seconds, result)

        monkeypatch.setattr(coordinator_connection.asyncio, "sleep", sleep)

    async def during_wake(_characteristic, data, *_args, **_kwargs):
        if data == POWER_BOB_ULTRA.wake[0]:
            change_route()
            await asyncio.sleep(0)
            assert coordinator.client.is_connected

    try:
        if phase in ("stabilizing", "waking"):
            if phase == "waking":
                backend.write_gatt_char.side_effect = during_wake
            assert await coordinator.async_connect() is (not replace)
            expected = [] if phase == "stabilizing" and replace else [POWER_BOB_ULTRA.wake[0]]
        else:
            assert await coordinator.async_connect()
            controller, client = coordinator.controller, coordinator.client
            assert controller is not None and client is not None
            expected = [POWER_BOB_ULTRA.wake[0]]
            if phase in ("reactivating", "rewaking", "reactivating_expired"):
                await controller.async_prepare_disconnect(client)
                expected.append(TEARDOWN)
            if phase.endswith("_expired"):
                from custom_components.adjustable_bed import bluetooth_freshness

                now = bluetooth_freshness.advertisement_time_marker()
                monkeypatch.setattr(bluetooth_freshness, "_monotonic", lambda: now + 100)
            if phase == "rewaking":
                backend.write_gatt_char.side_effect = during_wake
                expected.append(POWER_BOB_ULTRA.wake[0])
            else:
                change_route()
            if replace:
                with pytest.raises(BedNotConnectedError):
                    await controller.async_resume_session()
            else:
                await controller.async_resume_session()
                if phase in ("reactivating", "reactivating_expired"):
                    expected.append(POWER_BOB_ULTRA.wake[0])
        assert (replacement is not None) is replace
        assert written(backend) == expected
        if replacement is not None:
            replacement[1].connect.assert_not_awaited()
            replacement[1].write_gatt_char.assert_not_awaited()
    finally:
        finish_disconnect.set()
        await coordinator.async_shutdown()
        if replacement is None:
            remove()
        else:
            replacement[2]()
        await asyncio.gather(*pending_disconnects)


@pytest.mark.parametrize("runtime", (False, True), ids=("setup", "runtime"))
@pytest.mark.parametrize(
    "unqualified", ("removed", "stale", "parsed_only", "preferred", "preferred_stale"),
)
async def test_admits_only_the_live_qualified_scanner(hass, manager, runtime, unqualified):
    selected, valid, remove_valid = _scanner(manager, "valid", rssi=-70)
    stronger, rival, remove_rival = _scanner(
        manager, "rival", rssi=-30, age=100 if unqualified in ("stale", "preferred_stale") else 0.25,
        raw=unqualified != "parsed_only",
    )
    if unqualified == "removed":
        remove_rival()
    preferred = selected.source if unqualified == "preferred" else const.ADAPTER_AUTO
    expects_connection = unqualified != "preferred_stale"
    if not expects_connection:
        preferred = stronger.source
    try:
        merged = api.async_last_service_info(hass, ADDRESS, connectable=True)
        assert merged is not None and merged.source == stronger.source
        if unqualified == "parsed_only":
            assert merged.name == "iFlex" and merged.raw is None
        if runtime:
            coordinator = _runtime(hass, preferred)
            try:
                assert await coordinator.async_connect() is expects_connection
                if expects_connection:
                    assert coordinator.client._connected_scanner is selected
            finally:
                await coordinator.async_shutdown()
        else:
            report = await _probe(hass, preferred)
            assert report.iflex_verified_bed_type == (POWER_BOB if expects_connection else None), report.error
            if expects_connection:
                assert report.source == selected.source
        assert valid.connect.await_count == int(expects_connection)
        rival.connect.assert_not_awaited()
    finally:
        if unqualified != "removed":
            remove_rival()
        remove_valid()


@pytest.mark.parametrize("runtime", (False, True), ids=("setup", "runtime"))
@pytest.mark.parametrize(
    "change", ("wrong_scanner", "wrong_name", "wrong_address", "refresh_scanner", "refresh_name"),
)
async def test_actual_route_is_proved_before_cache_clear(
    hass, manager, monkeypatch, runtime, change,
):
    scanner, _, remove = _scanner(manager, "valid")
    other, _, remove_other = _scanner(manager, "other", name=b"Other bed", address=RIGHT)
    client = receiver(RIGHT if change == "wrong_address" else ADDRESS)
    fresh = receiver()
    for link in (client, fresh):
        link._connected_scanner = scanner
        link._backend = Mock(spec=ESPHomeClient)
        link._backend._feature_flags = BluetoothProxyFeature.CACHE_CLEARING
        link.clear_cache = AsyncMock(return_value=True)
    if change == "wrong_scanner":
        client._connected_scanner = other
    elif change == "refresh_scanner":
        fresh._connected_scanner = SimpleNamespace(source=scanner.source)
    attempts = AsyncMock()

    async def connect(*args, **kwargs):
        await attempts(*args, **kwargs)
        if change == "wrong_name" or (change == "refresh_name" and attempts.await_count == 2):
            info = packet(name=b"Other bed", age=0)
            scanner._async_on_raw_advertisement(ADDRESS, -55, info.raw, {}, info.time)
        return client if attempts.await_count == 1 else fresh

    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(coordinator_connection, "establish_connection", connect)
    try:
        if runtime:
            coordinator = _runtime(hass)
            coordinator._max_retries = 1
            try:
                assert not await coordinator.async_connect()
            finally:
                await coordinator.async_shutdown()
        else:
            report = await _probe(hass)
            assert report.iflex_verified_bed_type is None
        if change.startswith("refresh_"):
            client.clear_cache.assert_awaited_once()
            assert attempts.await_count == 2
        else:
            client.clear_cache.assert_not_awaited()
            attempts.assert_awaited_once()
        client.write_gatt_char.assert_not_awaited()
        fresh.write_gatt_char.assert_not_awaited()
    finally:
        remove_other()
        remove()
