"""Rize Aviada offline evidence, setup and same-link command coverage."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi import APIClient, APIVersion, DeviceInfo

# These protobuf classes are generated at import time.
from aioesphomeapi.api_pb2 import (
    BluetoothDeviceConnectionResponse,  # ty: ignore[missing-module-member]
    BluetoothDeviceRequest,  # ty: ignore[missing-module-member]
    BluetoothGATTErrorResponse,  # ty: ignore[missing-module-member]
    BluetoothGATTWriteRequest,  # ty: ignore[missing-module-member]
    BluetoothGATTWriteResponse,  # ty: ignore[missing-module-member]
)
from aioesphomeapi.core import APIConnectionError, BluetoothGATTAPIError, TimeoutAPIError
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient, ESPHomeClientData
from habluetooth.client_mgmt import HaMgmtClient
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.beds import rize_aviada
from custom_components.adjustable_bed.bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    advertisement_time_marker,
    raw_advertises_128bit_service,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import okin_5a
from custom_components.adjustable_bed.command_scheduler import current_command_context
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import (
    bed_type_label,
    detect_bed_type_detailed,
    resolve_bed_type_choice,
)
from custom_components.adjustable_bed.errors import (
    BedCommandFailedError,
    BedCommandTimedOutError,
    BedNotConnectedError,
)
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import rize_aviada as profile
from custom_components.adjustable_bed.profiles.jerome_c3 import JEROME_C3
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.switch import _switch_entities_for
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import past_fitting_apps
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.rize_aviada_vectors import SCAN_VECTORS, VECTORS
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check, reconfigure
from tests.test_rize_contempo_iii import receiver, scanner_view, written
from tests.test_vibradorm_family_flow import bluetooth_patches

BED = const.BED_TYPE_RIZE_AVIADA
CONF_RECEIVER = const.CONF_RIZE_AVIADA_RECEIVER
APP = "Rize Aviada app"
SOURCE = "AA:BB:CC:DD:EE:FF"
OTHER = "11:22:33:44:55:67"
NUS = okin_5a.TRANSPORTS["nus"]
RAW_NUS = bytes.fromhex(SCAN_VECTORS[1][0])
FRAMES = {action: bytes.fromhex(literal) for _, action, literal in VECTORS if action is not None}


def selection(address=ADDRESS):
    return {
        CONF_ADDRESS: address,
        const.CONF_BED_TYPE: BED,
        CONF_RECEIVER: address,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
    }


def packet(address=ADDRESS, *, raw=RAW_NUS, source=SOURCE, age=1):
    return SimpleNamespace(
        address=address,
        name="Receiver",
        advertisement=SimpleNamespace(local_name=None),
        service_uuids=[NUS.service_uuid],
        service_data={},
        manufacturer_data={},
        rssi=-55,
        source=source,
        time=advertisement_time_marker() - age,
        raw=raw,
    )


@pytest.fixture
def raw_scanner(monkeypatch):
    def set_packet(info, *additional):
        packets = (info, *additional)
        scanner = scanner_view(*packets)
        devices = {
            entry.address: SimpleNamespace(
                scanner=scanner, ble_device=BLEDevice(entry.address, entry.name, {}),
                advertisement=entry,
            )
            for entry in packets
        }
        monkeypatch.setattr(
            bluetooth, "async_scanner_devices_by_address",
            lambda _hass, address, *, connectable: [devices[address]] if address in devices else [],
        )
        monkeypatch.setattr(
            bluetooth, "async_scanner_by_source",
            lambda _hass, source: scanner if source == info.source else None,
        )

    set_packet(packet())
    return set_packet


def aviada_client(address=ADDRESS, properties=("write-without-response",)):
    client = receiver(address, properties)
    client._backend = object()
    client._connected_scanner = SimpleNamespace(source=SOURCE)
    return client


@pytest.mark.parametrize(("case", "action", "literal"), VECTORS, ids=[row[0] for row in VECTORS])
def test_frozen_vectors(case, action, literal):
    expected = bytes.fromhex(literal)
    if not expected:
        assert case in {"AntiSnorePreset", "Unknown"}
        assert b"" not in profile.RIZE_AVIADA.frames.values()
    elif action == "session_open":
        assert profile.RIZE_AVIADA.wake == (okin_5a.request(0x0B),) == (expected,)
    elif action == "session_close":
        assert profile.SESSION_CLOSE == okin_5a.request(0x0D) == expected
    else:
        assert okin_5a.command(expected[5], expected[4]) == expected
        if action is None:
            assert expected not in profile.RIZE_AVIADA.frames.values()
        elif action == "intensity_release":
            assert expected == profile.MASSAGE_RELEASE
        else:
            assert profile.RIZE_AVIADA.frame(action) == expected


@pytest.mark.parametrize(("raw", "matches"), SCAN_VECTORS)
def test_signed_service_list_vectors(raw, matches):
    assert raw_advertises_128bit_service(bytes.fromhex(raw), NUS.service_uuid) is matches


def test_manual_route_keeps_existing_profile_ids_and_aliases():
    info = packet()
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type != BED and BED not in detected.ambiguous_types
    assert bed_type_label(BED) == APP
    assert resolve_bed_type_choice(BED) == (BED, None)
    assert resolve_profile_id(selection()) == "rize_aviada"
    assert resolve_profile_id({const.CONF_BED_TYPE: const.BED_TYPE_RIZE_CONTEMPO_III}) == "rize_contempo_iii"
    assert resolve_profile_id({
        const.CONF_BED_TYPE: const.BED_TYPE_OKIN_CST,
        const.CONF_PROTOCOL_VARIANT: const.OKIN_CST_VARIANT_AVIADA,
    }) == "okin_cst:cst_aviada"
    assert not supports_single_address_pairing(BED)


@pytest.fixture
async def tandem(
    hass, monkeypatch, enable_custom_integrations, raw_scanner,
    mock_coordinator_connected, mock_establish_connection,
):
    raw_scanner(packet(), packet(OTHER))
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda _ha, address, **kw: packet(address))
    monkeypatch.setattr(rize_aviada, "client_uses_esphome_proxy", lambda _client: True)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(side_effect=lambda _ha, address, *_args, **_kwargs: AdapterSelectionResult(
            BLEDevice(address, "Receiver", {}), SOURCE, -55, True, [SOURCE],
        )),
    )
    left, right = aviada_client(), aviada_client(OTHER)
    clients = {ADDRESS: left, OTHER: right}
    mock_establish_connection.side_effect = lambda _cls, device, *_args, **_kwargs: clients[device.address]
    data = build_pair_entry_data(selection(), selection(OTHER), name="Tandem Aviada")
    entry = MockConfigEntry(domain=const.DOMAIN, data=data, version=5, minor_version=11)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    try:
        yield pair, left, right
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_tandem_submits_each_ordinary_frame_to_left_then_right(tandem):
    pair, left, right = tandem
    writes = []
    right_started = asyncio.Event()

    async def left_write(_char, frame, **_kwargs):
        writes.append((const.SIDE_LEFT, frame))

    async def right_write(_char, frame, **_kwargs):
        writes.append((const.SIDE_RIGHT, frame))

    async def adjust(controller):
        if controller.client is right:
            right_started.set()
        else:
            await right_started.wait()
            # Give the right side a chance to reach the write lane first.
            await asyncio.sleep(0)
        await controller.lights_off()
        await controller.preset_flat()

    left.write_gatt_char.side_effect = left_write
    right.write_gatt_char.side_effect = right_write
    await asyncio.wait_for(pair.async_execute_controller_command(adjust), timeout=5)
    assert writes == [
        (side, FRAMES[command])
        for command in ("light_off", "flat")
        for side in (const.SIDE_LEFT, const.SIDE_RIGHT)
    ]
    writes.clear()
    await pair.async_execute_controller_command(
        lambda controller: controller.preset_flat(), side=const.SIDE_RIGHT,
    )
    assert writes == [(const.SIDE_RIGHT, FRAMES["flat"])]


async def test_finite_tandem_massage_releases_both_sides_with_unequal_write_latency(tandem):
    pair, left, right = tandem
    hold = FRAMES["massage_up_held"]
    release = FRAMES["intensity_release"]
    writes = []

    async def slow_left(_char, frame, **_kwargs):
        writes.append((round(clock.now * 1000), const.SIDE_LEFT, frame))
        if frame == hold and sum(side == const.SIDE_LEFT for _, side, _ in writes) == 1:
            await asyncio.sleep(0.07)

    async def fast_right(_char, frame, **_kwargs):
        writes.append((round(clock.now * 1000), const.SIDE_RIGHT, frame))

    left.write_gatt_char.side_effect = slow_left
    right.write_gatt_char.side_effect = fast_right
    with virtual_clock() as clock:
        await asyncio.wait_for(
            pair.async_execute_controller_command(
                lambda controller: controller.hold_control("massage_up_held", 250),
            ),
            timeout=0.5,
        )
    assert writes[:2] == [(0, const.SIDE_LEFT, hold), (70, const.SIDE_RIGHT, hold)]
    assert sorted(writes[-2:]) == [
        (250, const.SIDE_LEFT, release), (250, const.SIDE_RIGHT, release),
    ]
    assert all(at < 250 and frame == hold for at, _, frame in writes[:-2])


@pytest.mark.parametrize("stop_early", (False, True), ids=("deadline", "stop"))
async def test_tandem_lift_releases_while_peer_has_not_reached_the_barrier(tandem, stop_early):
    pair, left, right = tandem
    started = asyncio.Event()
    left_writes = []
    move = FRAMES["head_up"]
    stop = FRAMES["stop"]

    async def left_write(_char, frame, **_kwargs):
        left_writes.append((round(clock.now * 1000), frame))
        if frame == move:
            started.set()

    async def hold(controller):
        if controller.client is right:
            await asyncio.sleep(0.12)
        await controller.hold_control("head_up", 20)

    left.write_gatt_char.side_effect = left_write
    with virtual_clock() as clock:
        if stop_early:
            command = asyncio.create_task(pair.async_execute_controller_command(hold))
            await asyncio.wait_for(started.wait(), timeout=0.5)
            await asyncio.sleep(0.01)
            await asyncio.wait_for(
                asyncio.gather(command, pair.async_stop_command()), timeout=0.5,
            )
        else:
            await asyncio.wait_for(pair.async_execute_controller_command(hold), timeout=0.5)

    assert left_writes[:2] == [(0, move), (10 if stop_early else 20, stop)]
    assert move not in written(right)


async def test_tandem_lift_waits_for_the_other_session_to_reconnect(
    tandem, raw_scanner, mock_establish_connection,
):
    pair, left, right = tandem
    assert await pair.children[const.SIDE_RIGHT].async_disconnect(reason="idle_timeout")
    left_writes = []
    right_writes = []

    async def connect(_cls, device, *_args, **_kwargs):
        if device.address == OTHER:
            await asyncio.sleep(0.12)
            right.is_connected = True
            return right
        return left

    async def left_write(_char, frame, **_kwargs):
        left_writes.append((round(clock.now * 1000), frame))

    async def right_write(_char, frame, **_kwargs):
        right_writes.append((round(clock.now * 1000), frame))

    mock_establish_connection.side_effect = connect
    left.write_gatt_char.side_effect = left_write
    right.write_gatt_char.side_effect = right_write
    with virtual_clock() as clock:
        raw_scanner(packet(), packet(OTHER))
        await asyncio.wait_for(pair.async_execute_controller_command(
            lambda controller: controller.hold_control("head_up", 20),
        ), timeout=0.5)

    assert left_writes == [(120, FRAMES["head_up"]), (140, FRAMES["stop"])]
    assert right_writes == [(120, FRAMES["session_open"]), *left_writes]


@pytest.mark.parametrize("mode", ("valid", "decoded_only", "stale", "source", "foreign", "writer", "backend"))
async def test_setup_confirms_then_probes_without_writes(
    hass, enable_custom_integrations, raw_scanner, mode,
):
    manager = hass.config_entries.flow
    client = aviada_client(
        address=OTHER if mode == "foreign" else ADDRESS,
        properties=("read",) if mode == "writer" else ("write",),
    )
    if mode == "backend":
        client._backend = Mock(spec=HaMgmtClient)
    advertisement = packet(
        **{
            "decoded_only": {"raw": None},
            "stale": {"age": MAX_ADVERTISEMENT_AGE_SECONDS + 1},
            "source": {"source": "another-scanner"},
        }.get(mode, {})
    )
    raw_scanner(advertisement)
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        # Stub recognition of the proxy backend for a one-link mock. The stale
        # proxy cache refresh has its own regression below.
        stack.enter_context(patch.object(
            rize_aviada, "client_uses_esphome_proxy", return_value=mode != "backend",
        ))
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=advertisement))
        stack.enter_context(patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[],
        ))
        stack.enter_context(patch("custom_components.adjustable_bed.async_setup_entry", new=AsyncMock(return_value=True)))

        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        flow_id = result["flow_id"]
        await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: APP})
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        assert result["step_id"] == "rize_aviada_confirm"
        assert result["description_placeholders"]["address"] == ADDRESS
        result = await manager.async_configure(flow_id, {"confirm": False})
        assert "confirm" in result["errors"]
        connect.assert_not_called()
        result = await finish_check(hass, await manager.async_configure(flow_id, {"confirm": True}))
        if mode in ("decoded_only", "stale"):
            connect.assert_not_called()
        else:
            connect.assert_awaited_once()
            assert connect.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_called()
        client.start_notify.assert_not_called()
        client.read_gatt_char.assert_not_called()
        if mode == "valid":
            assert result["step_id"] == "verify_connection"
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][CONF_RECEIVER] == ADDRESS
        else:
            assert result["step_id"] == "retry_rize_aviada_receiver"
            if mode == "backend":
                assert "cannot safely submit" in result["description_placeholders"]["capabilities"]
            with pytest.raises(InvalidData):
                await manager.async_configure(flow_id, {"action": "finish"})


async def test_reconfigure_stages_exact_address_without_mutating_the_running_entry(
    hass, enable_custom_integrations, raw_scanner,
):
    entry = entry_for(hass, {const.CONF_BED_TYPE: const.BED_TYPE_DIAGNOSTIC})
    original = dict(entry.data)
    manager = hass.config_entries.flow
    client = aviada_client()
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=packet()))
        stack.enter_context(patch.object(rize_aviada, "client_uses_esphome_proxy", return_value=True))
        stack.enter_context(patch("custom_components.adjustable_bed.async_setup_entry", new=AsyncMock(return_value=True)))
        result = await past_fitting_apps(hass, await reconfigure(hass, entry))
        assert result["step_id"] == "reconfigure_bed_type"
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: APP})
        assert result["step_id"] == "rize_aviada_confirm"
        assert entry.data == original
        connect.assert_not_called()
        result = await finish_check(hass, await manager.async_configure(flow_id, {"confirm": True}))
        assert result["step_id"] == "migration_confirm"
        assert entry.data == original
        client.write_gatt_char.assert_not_called()
        result = await manager.async_configure(flow_id, {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert entry.data[CONF_RECEIVER] == ADDRESS
    assert entry.data[const.CONF_PROFILE_ID] == BED


@pytest.fixture
def runtime(hass, monkeypatch, raw_scanner, mock_coordinator_connected, mock_establish_connection):
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda _ha, address, **kw: packet(address))
    monkeypatch.setattr(rize_aviada, "client_uses_esphome_proxy", lambda _client: True)
    client = aviada_client()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    return coordinator, client


async def test_runtime_receiver_and_gatt_are_requalified(runtime, raw_scanner):
    coordinator, client = runtime
    raw_scanner(packet(source=OTHER))
    assert not await coordinator.async_connect()
    assert written(client) == []
    client.start_notify.assert_not_called()
    client.read_gatt_char.assert_not_called()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("token", (None, OTHER))
async def test_unconfirmed_or_wrong_address_cannot_build(hass, token):
    entry = MockConfigEntry(domain=const.DOMAIN, data={**selection(), CONF_RECEIVER: token})
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, BED, None, None)


def test_nus_writer_must_be_unique_across_the_live_table(hass, monkeypatch, raw_scanner):
    monkeypatch.setattr(rize_aviada, "client_uses_esphome_proxy", lambda _client: True)
    client = aviada_client()
    client.services = FakeServices({
        "services": {NUS.service_uuid: [NUS.write_uuid], "1800": [NUS.write_uuid]},
        "properties": {NUS.write_uuid: ["write"]},
    })
    with pytest.raises(BedNotConnectedError):
        rize_aviada.select_write_role(hass, client, ADDRESS)


@pytest.mark.parametrize("latest", ("qualified", "stale", "unrelated", "decoded_only"))
async def test_qualify_from_connected_scanner_without_merged_history(hass, monkeypatch, latest):
    from habluetooth import BaseHaRemoteScanner, central_manager
    from habluetooth.manager import BluetoothManager
    from homeassistant.components.bluetooth import api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    manager = BluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    hass.data[DATA_MANAGER] = manager
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", api.async_scanner_by_source)
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", api.async_scanner_devices_by_address)
    monkeypatch.setattr(rize_aviada, "client_uses_esphome_proxy", lambda _client: True)
    proxy = BaseHaRemoteScanner(SOURCE, SOURCE, connectable=True)
    stronger = BaseHaRemoteScanner(OTHER, OTHER, connectable=True)
    unregister_stronger = manager.async_register_scanner(stronger)
    unregister_proxy = manager.async_register_scanner(proxy)
    now = advertisement_time_marker()
    try:
        stronger._async_on_raw_advertisement(ADDRESS, -35, RAW_NUS, {}, now)
        proxy._async_on_raw_advertisement(
            ADDRESS, -70, RAW_NUS, {}, now - (100 if latest == "stale" else 1),
        )
        if latest == "unrelated":
            proxy._async_on_raw_advertisement(ADDRESS, -70, bytes.fromhex("02 01 06"), {}, now)
        elif latest == "decoded_only":
            proxy._async_on_advertisement(ADDRESS, -70, None, [], {}, {}, None, {}, now)
        assert api.async_last_service_info(hass, ADDRESS, connectable=True).source == OTHER
        rize_aviada.require_receiver(hass, ADDRESS)
        client = aviada_client()
        if latest == "qualified":
            assert rize_aviada.select_write_role(hass, client, ADDRESS) is (
                client.services.get_characteristic(NUS.write_uuid)
            )
        else:
            with pytest.raises(BedNotConnectedError, match="(?i)aviada|receiver"):
                rize_aviada.select_write_role(hass, client, ADDRESS)
        client.write_gatt_char.assert_not_awaited()
    finally:
        unregister_proxy()
        unregister_stronger()


async def test_discrete_controls_and_graceful_close(runtime):
    coordinator, client = runtime
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, rize_aviada.RizeAviadaController)
    assert written(client) == [FRAMES["session_open"]]
    specs = {spec.key.removeprefix(BED + "_"): spec for spec in controller.controller_button_specs}
    try:
        assert not controller.has_lumbar_support and not controller.supports_memory_presets
        assert not controller.supports_reset_defaults
        for action in ("flat", "anti_snore", "lounge", "zero_g", "incline"):
            before = len(written(client))
            await coordinator.async_execute_controller_command(
                lambda c, a=action: getattr(c, f"preset_{a}")()
            )
            assert written(client)[before:] == [FRAMES[action]]
        for action in ("save_zero_g", "save_incline", "save_lounge", "reset_lift_presets"):
            before = len(written(client))
            button = ControllerActionButton(coordinator, specs[action])
            assert specs[action].requires_confirmation and specs[action].hold is None
            with pytest.raises(ServiceValidationError):
                await button.async_press()
            await button.async_press_confirmed(True)
            assert written(client)[before:] == [FRAMES[action]]
        legs = next(spec for spec in controller.motor_control_specs if spec.key == "legs")
        before = len(written(client))
        with virtual_clock():
            await coordinator.async_execute_controller_command(legs.open_fn)
            await coordinator.async_execute_controller_command(legs.close_fn)
        assert written(client)[before:] == [
            FRAMES["legs_up"], FRAMES["stop"], FRAMES["legs_down"], FRAMES["stop"],
        ]
        for action in ("light_off", *profile.WAVES):
            before = len(written(client))
            await ControllerActionButton(coordinator, specs[action]).async_press()
            assert written(client)[before:] == [FRAMES[action]]
        for action in profile.MASSAGE_HOLDS:
            before = len(written(client))
            await ControllerActionButton(coordinator, specs[action]).async_press()
            assert written(client)[before:] == [FRAMES["intensity_release"], FRAMES[action]]
        before = len(written(client))
        await ControllerActionButton(coordinator, specs["massage_start"]).async_press()
        assert written(client)[before:] == [FRAMES[action] for action in profile.MASSAGE_START]
        for method, action in (
            ("massage_intensity_up", "massage_up"), ("massage_intensity_down", "massage_down"),
            ("massage_off", "massage_off"), ("lights_toggle", "light_toggle"),
        ):
            before = len(written(client))
            await coordinator.async_execute_controller_command(lambda c, m=method: getattr(c, m)())
            assert written(client)[before:] == [FRAMES[action]]
        await coordinator.async_stop_command()
        assert written(client)[-1] == FRAMES["stop"]
        with pytest.raises(ValueError, match="nonempty"):
            await controller.write_command(b"")
        await coordinator.async_disconnect()
        assert written(client)[-1] == FRAMES["session_close"]
        client.start_notify.assert_not_called()
        client.read_gatt_char.assert_not_called()
        assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)
        with pytest.raises(BedNotConnectedError):
            await coordinator.async_stop_command()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("action", "times", "release"),
    [
        ("head_up", [0], "stop"),
        ("feet_down", [0], "stop"),
        ("legs_up", [0], "stop"),
        ("massage_up_held", [0, 200, 400], "intensity_release"),
        ("massage_down_held", [0, 200, 400], "intensity_release"),
    ],
)
async def test_lease_expiry_sends_the_matching_release(action, times, release):
    wire = await leased_hold(
        BED, lambda controller: controller.hold_control(action, 550),
        end_after_s=0.55, end="expire",
    )
    assert [write.at_ms for write in wire.held] == times
    assert {write.data for write in wire.held} == {FRAMES[action]}
    assert [(write.at_ms, write.data) for write in wire.after] == [(550, FRAMES[release])]


@pytest.mark.parametrize("end", ("stop", "cancel", "client", "backend", "gatt", "source"))
async def test_admitted_hold_settles_before_release_and_never_follows_a_replacement(runtime, end):
    coordinator, client = runtime
    assert await coordinator.async_connect()
    started, settle = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == FRAMES["head_up"]:
            started.set()
            await settle.wait()

    client.write_gatt_char.side_effect = write
    action = asyncio.create_task(coordinator.async_execute_controller_command(
        lambda c: c.hold_control("head_up", 1000)
    ))
    stop = None
    replacement = aviada_client()
    try:
        await started.wait()
        if end == "stop":
            stop = coordinator.admit_stop_command()
        elif end == "client":
            coordinator._client = replacement
        elif end == "backend":
            client._backend = object()
        elif end == "gatt":
            client.services = aviada_client().services
        elif end == "source":
            client._connected_scanner = SimpleNamespace(source=OTHER)
        if end != "stop":
            action.cancel()
        assert written(client) == [FRAMES["session_open"], FRAMES["head_up"]]
        settle.set()
        outcome, = await asyncio.gather(action, return_exceptions=True)
        if stop is not None:
            await stop
        if end in ("stop", "cancel"):
            assert outcome is None or isinstance(outcome, asyncio.CancelledError)
            assert written(client) == [FRAMES["session_open"], FRAMES["head_up"], FRAMES["stop"]]
        else:
            assert isinstance(outcome, BedNotConnectedError)
            assert written(client) == [FRAMES["session_open"], FRAMES["head_up"]]
            assert not written(replacement)
    finally:
        settle.set()
        await coordinator.async_shutdown()


async def test_stop_before_writer_admission_has_no_late_start(runtime):
    coordinator, client = runtime
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, rize_aviada.RizeAviadaController)

    waiting = asyncio.Event()
    original_write = controller._write_frame

    async def note_writer_wait(*args, **kwargs):
        if args[1] == FRAMES["head_up"]:
            waiting.set()
        await original_write(*args, **kwargs)

    controller._write_frame = note_writer_wait
    try:
        async with controller._ble_lock:
            action = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda c: c.hold_control("head_up", 1000)
            ))
            await waiting.wait()
            stop = coordinator.admit_stop_command()
        await asyncio.gather(action, stop)
        assert written(client) == [FRAMES["session_open"], FRAMES["stop"]]
    finally:
        await coordinator.async_shutdown()


async def test_bluez_stop_fences_a_rejected_native_retry(runtime, monkeypatch):
    from custom_components.adjustable_bed.beds import bluez_write

    coordinator, client = runtime
    characteristic = client.services.get_characteristic(NUS.write_uuid)
    characteristic.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002",)
    retry_started, retry_continue = asyncio.Event(), asyncio.Event()
    frames = []

    async def call(message):
        frame = bytes(message.body[0])
        frames.append(frame)
        return SimpleNamespace(
            error_name="org.bluez.Error.InProgress" if frame == FRAMES["head_up"] else None
        )

    async def retry_sleep(_delay):
        retry_started.set()
        await retry_continue.wait()

    client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=call))
    monkeypatch.setattr(bluez_write, "asyncio", SimpleNamespace(sleep=retry_sleep))
    monkeypatch.setattr("bleak.backends.bluezdbus.utils.assert_gatt_reply", lambda _reply: None)
    assert await coordinator.async_connect()
    try:
        action = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda c: c.hold_control("head_up", 1000)
        ))
        await retry_started.wait()
        stop = coordinator.admit_stop_command()
        retry_continue.set()
        await asyncio.gather(action, stop)
        assert frames == [FRAMES["session_open"], FRAMES["head_up"], FRAMES["stop"]]
        assert not written(client)
    finally:
        retry_continue.set()
        await coordinator.async_shutdown()


async def _recall(coordinator, monkeypatch, refused):
    """Recall Flat, or lose the route after the recall took the writer."""
    assert await coordinator.async_connect()
    try:
        if refused:
            monkeypatch.setattr(
                coordinator.controller, "_require_command_route", Mock(side_effect=BedNotConnectedError)
            )
        with pytest.raises(BedNotConnectedError) if refused else nullcontext():
            await coordinator.async_execute_controller_command(lambda c: c.preset_flat())
        assert (coordinator.position_started_at is None) is refused
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("lost", [False, True])
async def test_a_holds_release_is_no_stop_for_a_position_its_key_never_ended(runtime, lost):
    coordinator, client = runtime
    writing, settle = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == FRAMES["head_up"] and not settle.is_set():
            writing.set()
            await settle.wait()
            if lost:
                raise BleakError("refused")

    client.write_gatt_char.side_effect = write
    assert await coordinator.async_connect()
    try:
        await coordinator.async_execute_controller_command(lambda c: c.preset_flat())
        before = len(written(client))
        hold = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda c: c.hold_control("head_up", 1000)
        ))
        await writing.wait()
        stop = coordinator.admit_stop_command()
        settle.set()
        await asyncio.gather(hold, stop, return_exceptions=True)
        assert stop.exception() is None
        tap = [FRAMES["head_up"], FRAMES["stop"]] if lost else []
        assert written(client)[before:] == [FRAMES["head_up"], FRAMES["stop"], *tap]
    finally:
        settle.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("refused", [False, True])
async def test_only_a_submitted_recall_counts_as_running(runtime, monkeypatch, native, refused):
    coordinator, client = runtime
    if native:
        client.services.get_characteristic(NUS.write_uuid).obj = ("/org/bluez/hci0/dev/char0002",)
        reply = AsyncMock(return_value=SimpleNamespace(error_name=None))
        client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=reply))
        monkeypatch.setattr("bleak.backends.bluezdbus.utils.assert_gatt_reply", lambda _reply: None)
    await _recall(coordinator, monkeypatch, refused)


async def test_graceful_close_is_bounded_even_when_writer_stalls(runtime):
    coordinator, client = runtime
    assert await coordinator.async_connect()

    async def stall(_char, frame, *, response):
        assert frame == FRAMES["session_close"]
        await asyncio.Event().wait()

    client.write_gatt_char.side_effect = stall
    with virtual_clock() as clock:
        before = clock.time()
        assert await coordinator.async_disconnect()
        assert clock.time() - before == pytest.approx(1.0)
    assert written(client) == [FRAMES["session_open"], FRAMES["session_close"]]
    client.disconnect.assert_awaited_once()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("reused_client", (False, True))
async def test_proxy_probe_checks_the_refreshed_client(hass, monkeypatch, raw_scanner, reused_client):
    from custom_components.adjustable_bed import bluetooth_transport, config_flow

    first, refreshed = aviada_client(), aviada_client()
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    clear = AsyncMock(return_value=True)
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, first)
        if reused_client:
            async def reconnect(*_args, **_kwargs):
                first.is_connected = True
                return first

            connect.side_effect = reconnect
        else:
            connect.side_effect = [first, refreshed]
        for module in (bluetooth_transport, config_flow, rize_aviada):
            monkeypatch.setattr(module, "client_uses_esphome_proxy", lambda _client: True)
        monkeypatch.setattr(config_flow, "async_clear_proxy_gatt_cache", clear)
        monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: packet())
        report = await flow._probe_capabilities(ADDRESS, None, BED, wait_progress=lambda _: None)
    assert (report.iflex_verified_bed_type == BED) is not reused_client
    assert connect.await_count == 2
    assert clear.await_args.args[0] is first
    assert clear.await_args.kwargs == {"require_device_clear": True}
    assert not written(first) and not written(refreshed)


async def test_releasing_massage_never_sends_lift_stop_and_stop_sends_both(runtime):
    coordinator, client = runtime
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, rize_aviada.RizeAviadaController)
    release = next(spec for spec in controller.controller_button_specs if spec.release_only)
    release_button = ControllerActionButton(coordinator, release)

    started = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == FRAMES["massage_up_held"]:
            started.set()

    client.write_gatt_char.side_effect = write
    try:
        for explicit in (False, True):
            before = len(written(client))
            started.clear()
            gesture = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda c: c.hold_control("massage_up_held", 1000)
            ))
            await started.wait()
            if explicit:
                await coordinator.async_stop_command()
            else:
                await release_button.async_press()
            await gesture
            expected = [FRAMES["massage_up_held"], FRAMES["intensity_release"]]
            if explicit:
                expected.append(FRAMES["stop"])
            assert written(client)[before:] == expected
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("control", "release"), (("head_up", "stop"), ("massage_up_held", "intensity_release")),
)
async def test_explicit_stop_still_writes_after_failed_hold_cleanup(runtime, control, release):
    coordinator, client = runtime
    assert await coordinator.async_connect()
    started = asyncio.Event()
    fail_release = True

    async def write(_char, frame, *, response):
        nonlocal fail_release
        if frame == FRAMES[control]:
            started.set()
        elif fail_release and frame == FRAMES[release]:
            fail_release = False
            raise BleakError("release failed")

    client.write_gatt_char.side_effect = write
    try:
        hold = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda c: c.hold_control(control, 1000)
        ))
        await started.wait()
        stop = coordinator.admit_stop_command()
        hold_result, stop_result = await asyncio.gather(hold, stop, return_exceptions=True)
        assert isinstance(hold_result, BleakError)
        assert stop_result is None
        assert written(client) == [
            FRAMES["session_open"], FRAMES[control], FRAMES[release], FRAMES["stop"],
        ]
    finally:
        await coordinator.async_shutdown()


async def test_stop_does_not_transfer_to_a_session_still_starting(runtime):
    coordinator, client = runtime
    opening = asyncio.Event()
    settle = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == FRAMES["session_open"]:
            opening.set()
            await settle.wait()

    client.write_gatt_char.side_effect = write
    try:
        async with coordinator._command_lock:
            connect = asyncio.create_task(coordinator.async_connect())
            await asyncio.wait_for(opening.wait(), 1)
            stop = coordinator.admit_stop_command()
            settle.set()
            assert await connect
        with pytest.raises(BedNotConnectedError):
            await stop
        assert written(client) == [FRAMES["session_open"]]
    finally:
        settle.set()
        await coordinator.async_shutdown()



class ProxyClient:
    """Bleak wrapper over the installed ESPHome driver, with a fake API wire."""

    address = ADDRESS

    def __init__(self, api, coordinator):
        self._connected_scanner = SimpleNamespace(source=SOURCE)
        self._backend = ESPHomeClient(
            BLEDevice(ADDRESS, "Receiver", {"source": SOURCE, "address_type": 0}),
            client_data=ESPHomeClientData(
                bluetooth_device=Mock(ble_connections_free=1),
                client=api, device_info=DeviceInfo(), api_version=APIVersion(1, 10),
                title="Proxy", scanner=Mock(),
            ),
            disconnected_callback=lambda: coordinator._on_disconnect(self),
        )
        self._backend._is_connected = True
        self._backend.services = aviada_client(properties=("write",)).services
        self.write_gatt_char = self._backend.write_gatt_char
        self.disconnect = self._backend.disconnect

    @property
    def services(self):
        return self._backend.services

    @property
    def is_connected(self):
        return self._backend.is_connected


class ProxyWire:
    """A proxy can accept a connect for an already occupied physical slot."""

    def __init__(self):
        self.frames = []
        self.slot_live = False
        self.disconnect_requests = 0
        self.disconnect_reply = asyncio.Event()
        self.disconnect_reply.set()
        self.disconnect_behavior = "verified"
        self.disconnect_started = asyncio.Event()
        self.timeout_frame = FRAMES["head_up"]
        self.timeout_started = asyncio.Event()
        self.timeout_reply = asyncio.Event()
        self.write_reply = "timeout"
        self.clients = []

    async def send_messages_await_response_complex(
        self, messages, append, stop, message_types, timeout,
    ):
        request, = messages
        if isinstance(request, BluetoothGATTWriteRequest):
            assert self.slot_live and request.response
            self.frames.append(bytes(request.data))
            if bytes(request.data) == self.timeout_frame:
                self.timeout_started.set()
                await self.timeout_reply.wait()
                if self.write_reply == "timeout":
                    raise TimeoutAPIError("GATT response timed out")
                if self.write_reply == "api_error":
                    raise APIConnectionError("Proxy API connection disappeared while waiting")
                if self.write_reply == "cancelled":
                    raise asyncio.CancelledError
            if bytes(request.data) == self.timeout_frame and self.write_reply == "reject":
                reply = BluetoothGATTErrorResponse(
                    address=request.address, handle=request.handle, error=3,
                )
            else:
                reply = BluetoothGATTWriteResponse(address=request.address, handle=request.handle)
        else:
            assert isinstance(request, BluetoothDeviceRequest)
            self.disconnect_requests += 1
            self.disconnect_started.set()
            await self.disconnect_reply.wait()
            assert not stop(BluetoothDeviceConnectionResponse(address=request.address, connected=True))
            assert not stop(BluetoothDeviceConnectionResponse(address=request.address + 1, connected=False))
            if self.disconnect_behavior == "timeout":
                raise TimeoutAPIError("Disconnect was not confirmed by this proxy")
            self.slot_live = False
            reply = BluetoothDeviceConnectionResponse(address=request.address, connected=False)
        assert isinstance(reply, message_types) and append(reply) and stop(reply)
        return [reply]

    async def connect(self, api, coordinator):
        # The fake accepts the existing slot just as ESPHome can. Tests must
        # assert a confirmed disconnect preceded any replacement connection.
        self.clients.append((self.slot_live, ProxyClient(api, coordinator)))
        self.slot_live = True
        return self.clients[-1][1]


@pytest.fixture
def proxy_runtime(
    hass, monkeypatch, raw_scanner, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address,
):
    from tests.test_rize_contempo_iii import packet as contempo_packet
    from tests.test_rize_contempo_iii import selection as contempo_selection

    def build(bed):
        raw_scanner(packet())
        monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: contempo_packet())
        mock_async_ble_device_from_address.return_value.address = ADDRESS
        # Keep these tests about reply fencing and recovery. The independent
        # proxy cache probe tests exercise the initial refresh.
        monkeypatch.setattr(
            AdjustableBedCoordinator,
            "_async_refresh_proxy_gatt_client", AsyncMock(),
        )
        entry = MockConfigEntry(
            domain=const.DOMAIN, data=selection() if bed == BED else contempo_selection(bed_type=bed),
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 2
        api = APIClient("proxy.invalid", 6053, None)
        wire = ProxyWire()
        monkeypatch.setattr(api, "_get_connection", lambda: wire)

        async def connect(*_a, **_kw):
            return await wire.connect(api, coordinator)

        mock_establish_connection.side_effect = connect
        return coordinator, wire

    return build


@pytest.mark.parametrize("refused", [False, True])
async def test_only_a_submitted_proxy_recall_counts_as_running(proxy_runtime, monkeypatch, refused):
    coordinator, _wire = proxy_runtime(BED)
    await _recall(coordinator, monkeypatch, refused)


@pytest.mark.parametrize(
    ("bed", "bounded"),
    (
        (BED, False), (BED, True), (const.BED_TYPE_RIZE_CONTEMPO_III, False),
        (const.BED_TYPE_RIZE_CLARITY_II, False), (const.BED_TYPE_JEROME_C3, False),
    ),
)
async def test_verified_proxy_recovery_uses_clean_session_and_fresh_request(
    proxy_runtime, monkeypatch, bed, bounded,
):
    from custom_components.adjustable_bed.beds import okin_5a_session

    if bounded:
        monkeypatch.setattr(okin_5a_session, "_WRITE_TIMEOUT", 0.05)
    coordinator, wire = proxy_runtime(bed)
    assert await coordinator.async_connect()
    original = coordinator.controller
    counts = []

    async def move(controller):
        context = current_command_context()
        assert context is not None
        try:
            await controller.hold_control("head_up", 900)
        finally:
            counts.append(context.frames_written)

    if bed != BED:
        # The iFlex profiles refresh on page 30. Aviada sends a one-shot lift.
        wire.timeout_frame = bytes.fromhex("5a 01 03 10 30 00 a5")
    try:
        command = asyncio.create_task(coordinator.async_execute_controller_command(move))
        await asyncio.wait_for(wire.timeout_started.wait(), 1)
        stop = coordinator.admit_stop_command() if bed == BED else None
        if not bounded:
            wire.timeout_reply.set()
        with pytest.raises(BedCommandTimedOutError) as failure:
            await command
        assert isinstance(failure.value.__cause__, TimeoutError)
        cause = asyncio.CancelledError if bounded else TimeoutAPIError
        assert isinstance(failure.value.__cause__.__cause__, cause)
        assert counts == [0]
        # Aviada's own release and every STOP still go out on this link. The iFlex
        # hold ends without a frame.
        sent = [FRAMES["session_open"], wire.timeout_frame]
        if stop is not None:
            for stopping in (stop, coordinator.async_stop_command()):
                with pytest.raises(BedNotConnectedError) as unconfirmed:
                    await stopping
                assert unconfirmed.value.translation_key == "bed_stop_unconfirmed"
            sent += [FRAMES["stop"]] * 3
        with pytest.raises(BedNotConnectedError):
            await original.hold_control("head_up", 900)
        assert wire.frames == sent
        assert wire.disconnect_requests == 0 and coordinator.connection_history["success_count"] == 1
        if bed == BED:
            async def recall(controller):
                await controller.preset_flat()
                context = current_command_context()
                assert context is not None and context.frames_written == 1

            await coordinator.async_execute_controller_command(recall)
            expected = FRAMES["flat"]
        else:
            # STOP goes out at once, and again on the connection that can confirm it.
            if bed == const.BED_TYPE_RIZE_CLARITY_II:
                await coordinator.async_stop_motor(lambda c: c.move_head_stop(), "motor:head")
            else:
                await coordinator.async_stop_command()
            sent.append(FRAMES["stop"])
            expected = FRAMES["stop"]
        assert wire.disconnect_requests == 1
        assert [had_live_slot for had_live_slot, _ in wire.clients] == [False, False]
        assert coordinator.controller is not original and coordinator.connection_history["success_count"] == 2
        assert wire.frames == [*sent, FRAMES["session_open"], expected]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("failure", ("timeout", "cancel", "rerouted", "rerouted_during_reply"))
@pytest.mark.parametrize("bed", (BED, const.BED_TYPE_RIZE_CLARITY_II))
async def test_proxy_local_cleanup_cannot_release_fence(proxy_runtime, failure, bed):
    coordinator, wire = proxy_runtime(bed)
    wire.timeout_frame = FRAMES["session_open"]
    wire.timeout_reply.set()
    assert not await coordinator.async_connect()
    assert coordinator.connection_history["success_count"] == 0
    lock = async_get_connect_lock(coordinator.hass, ADDRESS)
    original = wire.clients[0][1]
    original.disconnect = AsyncMock()  # A nominal wrapper return cannot prove the proxy is down.
    try:
        if failure == "timeout":
            wire.disconnect_behavior = "timeout"
            assert not await coordinator.async_connect()
            assert not original.is_connected and wire.disconnect_requests == 1
        elif failure == "cancel":
            wire.disconnect_reply.clear()
            recovery = asyncio.create_task(coordinator.async_connect())
            await asyncio.wait_for(wire.disconnect_started.wait(), 1)
            recovery.cancel()
            with pytest.raises(asyncio.CancelledError):
                await recovery
            assert not original.is_connected and wire.disconnect_requests == 1
        elif failure == "rerouted":
            original._connected_scanner = SimpleNamespace(source=OTHER)
            assert not await coordinator.async_connect()
            assert wire.disconnect_requests == 0
            original._connected_scanner = SimpleNamespace(source=SOURCE)
        else:
            wire.disconnect_reply.clear()
            recovery = asyncio.create_task(coordinator.async_connect())
            await asyncio.wait_for(wire.disconnect_started.wait(), 1)
            original._connected_scanner = SimpleNamespace(source=OTHER)
            wire.disconnect_reply.set()
            assert not await recovery
            assert wire.disconnect_requests == 1 and not wire.slot_live
            original._connected_scanner = SimpleNamespace(source=SOURCE)
        assert coordinator.connection_history["success_count"] == 0
        assert lock.proxy_disconnect_pending and len(wire.clients) == 1
        assert wire.slot_live is (failure != "rerouted_during_reply")
        original.disconnect.assert_not_awaited()
        with pytest.raises(ConnectionError, match="has not confirmed"):
            await lock.acquire()
        wire.disconnect_behavior = "verified"
        wire.disconnect_reply.set()
        wire.timeout_frame = None
        assert await coordinator.async_connect()
        assert not lock.proxy_disconnect_pending
        if failure == "rerouted_during_reply":
            assert wire.disconnect_requests == 2
        assert [had_live_slot for had_live_slot, _ in wire.clients] == [False, False]
        assert wire.frames == [FRAMES["session_open"], FRAMES["session_open"]]
        assert coordinator.connection_history["success_count"] == 1
    finally:
        wire.disconnect_behavior = "verified"
        wire.disconnect_reply.set()
        await coordinator.async_shutdown()


async def test_admitted_aviada_stop_refuses_the_recovered_link(proxy_runtime):
    coordinator, wire = proxy_runtime(BED)
    assert await coordinator.async_connect()
    original = coordinator.controller
    assert isinstance(original, rize_aviada.RizeAviadaController)
    try:
        async with coordinator._command_lock:
            write = asyncio.create_task(original.write_command(
                FRAMES["head_up"], cancel_event=asyncio.Event(),
            ))
            await asyncio.wait_for(wire.timeout_started.wait(), 1)
            stop = coordinator.admit_stop_command()
            wire.timeout_reply.set()
            with pytest.raises(TimeoutError):
                await write
            # A separate Connect is allowed to recover while Stop waits.
            assert await coordinator.async_connect()
            assert coordinator.controller is not original
        with pytest.raises(BedNotConnectedError):
            await stop
        assert wire.disconnect_requests == 1
        assert wire.frames == [
            FRAMES["session_open"], FRAMES["head_up"], FRAMES["session_open"],
        ]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("local_callback", "reply"),
    ((True, "success"), (True, "api_error"), (False, "api_error"), (False, "cancelled")),
)
async def test_proxy_reserves_before_suspending_for_response(proxy_runtime, local_callback, reply):
    coordinator, wire = proxy_runtime(BED)
    assert await coordinator.async_connect()
    original = coordinator.controller
    assert isinstance(original, rize_aviada.RizeAviadaController)
    proxy_client = wire.clients[0][1]
    lock = async_get_connect_lock(coordinator.hass, ADDRESS)
    wire.write_reply = reply
    try:
        write = asyncio.create_task(original.write_command(FRAMES["head_up"]))
        await asyncio.wait_for(wire.timeout_started.wait(), 1)
        assert lock.proxy_write_in_flight
        if local_callback:
            # Losing the host API subscription can clear local state even
            # though ESPHome is still holding the physical slot.
            proxy_client._backend._async_esp_disconnected()
            assert not proxy_client.is_connected and wire.slot_live
        assert not await coordinator.async_connect()
        assert wire.disconnect_requests == 0 and len(wire.clients) == 1

        wire.timeout_reply.set()
        expected = {
            "success": BedNotConnectedError, "api_error": BleakError, "cancelled": asyncio.CancelledError,
        }[reply]
        with pytest.raises(expected) as exc:
            await write
        if reply == "api_error":
            assert isinstance(exc.value.__cause__, APIConnectionError)
        assert lock.proxy_disconnect_pending and not lock.proxy_write_in_flight

        # A driver-side cleanup or timeout is not a proof of the slot release.
        wire.disconnect_behavior = "timeout"
        assert not await coordinator.async_connect()
        assert wire.slot_live and len(wire.clients) == 1
        assert coordinator.connection_history["success_count"] == 1
        assert wire.frames == [FRAMES["session_open"], FRAMES["head_up"]]

        wire.disconnect_behavior = "verified"
        assert await coordinator.async_connect()
        assert [had_live_slot for had_live_slot, _ in wire.clients] == [False, False]
        assert coordinator.connection_history["success_count"] == 2
        assert wire.frames == [
            FRAMES["session_open"], FRAMES["head_up"], FRAMES["session_open"],
        ]
    finally:
        wire.disconnect_behavior = "verified"
        wire.timeout_reply.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "bed",
    (BED, const.BED_TYPE_RIZE_CONTEMPO_III, const.BED_TYPE_RIZE_CLARITY_II, const.BED_TYPE_JEROME_C3),
)
async def test_proxy_transport_operation_closes_locked_session(proxy_runtime, bed):
    coordinator, wire = proxy_runtime(bed)
    try:
        assert await coordinator.async_connect()
        lock = async_get_connect_lock(coordinator.hass, ADDRESS)
        async with coordinator.async_transport_operation("profile_migration"):
            assert lock.locked()
            assert not lock.proxy_disconnect_pending
            assert wire.frames == [FRAMES["session_open"], FRAMES["session_close"]]
            assert wire.disconnect_requests == 1
    finally:
        await coordinator.async_shutdown()


async def test_same_handle_gatt_rejection_settles_only_that_command(proxy_runtime):
    coordinator, wire = proxy_runtime(BED)
    assert await coordinator.async_connect()
    wire.timeout_frame = FRAMES["flat"]
    wire.write_reply = "reject"
    wire.timeout_reply.set()
    lock = async_get_connect_lock(coordinator.hass, ADDRESS)
    try:
        with pytest.raises(BedCommandFailedError) as exc:
            await coordinator.async_execute_controller_command(lambda c: c.preset_flat())
        assert isinstance(exc.value.__cause__.__cause__, BluetoothGATTAPIError)
        assert not lock.proxy_disconnect_pending
        await coordinator.async_execute_controller_command(lambda c: c.preset_lounge())
        assert len(wire.clients) == 1 and wire.disconnect_requests == 0
        assert wire.frames == [FRAMES["session_open"], FRAMES["flat"], FRAMES["lounge"]]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("reply", "error", "state"),
    (("timeout", BedCommandTimedOutError, None), ("reject", BedCommandFailedError, False)),
)
async def test_jerome_massage_reflects_unconfirmed_proxy_write(proxy_runtime, reply, error, state):
    coordinator, wire = proxy_runtime(const.BED_TYPE_JEROME_C3)
    try:
        assert await coordinator.async_connect()
        massage, = _switch_entities_for(coordinator.hass, coordinator)
        await massage.async_turn_off()
        assert massage.is_on is False

        wire.timeout_frame = JEROME_C3.frame("massage_on")
        wire.write_reply = reply
        wire.timeout_reply.set()
        with pytest.raises(error):
            await massage.async_turn_on()

        assert wire.frames == [
            FRAMES["session_open"], JEROME_C3.frame("massage_off"), wire.timeout_frame,
        ]
        assert wire.disconnect_requests == 0
        assert massage.is_on is state
    finally:
        await coordinator.async_shutdown()
