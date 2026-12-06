"""Frozen A54 vectors, selection, link admission and Home Assistant controls."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from itertools import product
from pathlib import Path
from struct import pack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak import BleakScanner
from bleak.backends.bluezdbus import defs
from bleak.backends.bluezdbus.manager import BlueZManager
from bleak.backends.bluezdbus.scanner import BleakScannerBlueZDBus
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast import Message, MessageType, Variant
from habluetooth import BaseHaRemoteScanner, BluetoothManager, BluetoothScanningMode, HaScanner
from habluetooth.central_manager import CentralBluetoothManager
from habluetooth.channels.bluez import BluetoothMGMTProtocol
from habluetooth.models import HaBluetoothConnector
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import api as bluetooth_api
from homeassistant.components.bluetooth.const import DATA_MANAGER
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, coordinator_connection
from custom_components.adjustable_bed.beds.bedgear import adjustable_lift_bed as runtime
from custom_components.adjustable_bed.beds.bedgear.controller import ALARM, STRENGTH
from custom_components.adjustable_bed.beds.bedgear.ergobed import LIGHT_TIMER
from custom_components.adjustable_bed.beds.bedgear.protocol import ErgoBedReceiver, token_fields
from custom_components.adjustable_bed.bluetooth_freshness import (
    advertisement_time_marker,
    async_wait_for_advertisement,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec.motomotion import short_transport
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.profiles import adjustable_lift_bed as app
from custom_components.adjustable_bed.profiles.ergobed import (
    COLOR_COMMANDS,
    alarm_frame,
    clock_frame,
    color_frame,
    timer_frame,
)
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_RGB
from tests.form_helpers import answer_app, form_answers, past_fitting_apps
from tests.hold_lease_wire import virtual_clock
from tests.test_bedgear import name, writes
from tests.test_detection import _make_service_info
from tests.test_tsi_rfp import Table

ADDRESS = "AA:BB:CC:DD:EE:12"
SOURCE = "a54-test-adapter"
BED_TYPE = const.BED_TYPE_ADJUSTABLE_LIFT_BED
RECEIVER = const.CONF_ADJUSTABLE_LIFT_BED_RECEIVER
CASES = json.loads((Path(__file__).parent / "fixtures/adjustable_lift_bed.json").read_text())
NOW = datetime(2026, 1, 1, 9, 7, 5)
MGMT_DEVICE_FOUND = 0x0012


@pytest.mark.parametrize("row", CASES["transmissions"], ids=lambda row: row["id"])
def test_frozen_transmission(row):
    args = row["inputs"]
    match args["kind"]:
        case "literal":
            frame = short_transport(args["text"], wrapped=False)
        case "clock":
            frame = clock_frame(NOW.replace(
                hour=args["hour"], minute=args["minute"], second=args["second"],
            ))
        case "rgb":
            frame = color_frame(COLOR_COMMANDS[args["channel"]], args["value"])
        case "night":
            frame = timer_frame(args["seconds"])
        case "alarm":
            frame = alarm_frame(args["hour"], args["minute"], args["mode"])
        case _:
            pytest.fail(f"Unknown vector {row['id']}")
    assert frame == bytes.fromhex(row["expected_bytes"])


@pytest.mark.parametrize("row", CASES["notifications"], ids=lambda row: row["id"])
def test_frozen_notifications(row):
    receiver = ErgoBedReceiver()
    decoded = []
    for chunk in row["chunks"]:
        for record in receiver.feed(bytes.fromhex(chunk)):
            fields = token_fields(record, alarm_indices=app.AdjustableLiftBedProfile.alarm_indices)
            decoded.append({"alarm": fields["alarm"], "rgb_and_timer": fields["rgb_timer"]})
    assert decoded == row["expected"]
    assert receiver.buffer == bytes.fromhex(row["expected_buffer"])
    assert receiver.collecting is row["expected_started"]


def _matches(rule, pair):
    if rule.startswith("n[8] outside"):
        return pair[0] not in "0123456789ABCD"
    pattern, _, exceptions = rule.partition(" except ")
    return pattern in (pair[0] + "*", pair) and pair not in exceptions.split(", ")


def _key(action):
    for prefix, key in (
        ("Head and foot together ", "combined_"), ("Recall memory ", "memory_"), ("Lift pictogram ", "lift_"),
    ):
        if action.startswith(prefix):
            return key + action.removeprefix(prefix)
    if action in ("Flat", "TV", "Anti-snore", "Zero gravity"):
        return "preset_" + action.lower().replace("-", "_").replace(" ", "_").replace("zero_gravity", "zero_g")
    special = {
        "Toggle bed light": "light_toggle",
        "Stop both massage zones": "massage_stop",
        "Head massage cycle": "massage_head",
        "Foot massage cycle": "massage_foot",
    }
    for zone, direction in product(("Head", "Foot"), (("increase", "up"), ("decrease", "down"), ("off", "stop"))):
        special[f"{zone} massage {direction[0]}"] = f"massage_{zone.lower()}_{direction[1]}"
    return special.get(action, action.lower().replace(" ", "_"))


def test_ordinary_selector_matrix_and_controls():
    rows = CASES["layouts"]
    exercised = set()
    for first, second in product("0123456789ABCDEFZabcde?-", repeat=2):
        pair = first + second
        ((row_id, row),) = ((key, row) for key, row in rows.items() if _matches(row["selector"], pair))
        exercised.add(row_id)
        selected = name(pair, mode="M", flag="H")
        if row["panel"] == "None":
            assert not app.eligible(selected)
            continue
        profile = app.AdjustableLiftBedProfile(selected)
        assert profile.panel_label == "Panel" + row["panel"]
        expected = {
            _key(action): value for action, value in row["commands"].items()
            if not action.startswith(("Save memory ", "Query "))
        }
        assert {control.key: "$" + control.letter for control in profile.controls} == expected
        slots = [value for action, value in row["commands"].items() if action.startswith("Save memory ")]
        assert slots == ["$Z", "$a"][:profile.memory_slots]
        for control in profile.controls:
            assert control.release == "none"
            assert control.held is (
                control.key != "light_toggle"
                and (not control.key.startswith("massage_") or profile.panel_label == "PanelZero")
            )
        assert not profile.wrapped and not profile.sync
    assert exercised == set(rows)


def _entry_data(selected):
    return {
        CONF_ADDRESS: ADDRESS,
        CONF_NAME: "My bed",
        const.CONF_BED_TYPE: BED_TYPE,
        RECEIVER: ADDRESS,
        const.CONF_BLE_DEVICE_NAME: selected,
        const.CONF_DISABLE_ANGLE_SENSING: True,
    }


def _client(scanner):
    char = SimpleNamespace(
        uuid=app.CHARACTERISTIC, handle=7, properties=["notify", "write-without-response"], descriptors=[],
    )
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, _connected_scanner=scanner,
        services=Table([SimpleNamespace(uuid=app.SERVICE, characteristics=[char])]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.fixture
def advertisement(monkeypatch):
    info = SimpleNamespace(
        address=ADDRESS, source=SOURCE, time=advertisement_time_marker(), rssi=-60,
        raw=None, advertisement=SimpleNamespace(rssi=-60, local_name=None, platform_data=()),
    )
    scanner = SimpleNamespace(
        source=SOURCE, connectable=True,
        serialize_discovered_devices=lambda: SimpleNamespace(
            discovered_device_advertisement_datas={ADDRESS: (info, info.advertisement)},
            discovered_device_raw={ADDRESS: info.raw},
            discovered_device_timestamps={ADDRESS: info.time},
        ),
    )
    monkeypatch.setattr(
        bluetooth, "async_scanner_by_source",
        lambda _hass, source: scanner if source == info.source else None,
    )
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_args, **_kwargs: info)

    def publish(selected):
        info.scanner = scanner
        info.raw = _raw_name(selected)
        return info

    return publish


@pytest.fixture
async def bed(hass, monkeypatch, advertisement):
    selected = name("95", light="B", mode="E")
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data=_entry_data(selected))
    entry.add_to_hass(hass)
    co = AdjustableBedCoordinator(hass, entry)
    co._client = _client(advertisement(selected).scanner)
    co._controller = await create_controller(co, BED_TYPE, None, co.client)
    assert isinstance(co.controller, runtime.AdjustableLiftBedController)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = co
    await async_register_services(hass)
    monkeypatch.setattr(co, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(co, "_async_refresh_controller_auth", AsyncMock())
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_a, **_kw: ([(co, "both")], []),
    )
    yield co
    await co.async_shutdown()


def test_shared_hhc_signals_never_select_a54():
    info = _make_service_info(name=name("95"), service_uuids=[app.SERVICE])
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert BED_TYPE not in (result.ambiguous_types or ())


@pytest.fixture
def scanner_routes(hass, monkeypatch):
    manager = BluetoothManager()
    monkeypatch.setattr(CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for api in (
        "async_scanner_by_source", "async_last_service_info", "async_register_advertisement_callback",
        "async_scanner_devices_by_address", "async_ble_device_from_address",
    ):
        monkeypatch.setattr(bluetooth, api, getattr(bluetooth_api, api))
    host = HaScanner(BluetoothScanningMode.ACTIVE, "hci0", SOURCE)
    proxy = BaseHaRemoteScanner(
        "proxy", "proxy", HaBluetoothConnector(Mock(), "proxy", lambda: True), connectable=True,
    )
    remove_host = manager.async_register_scanner(host)
    remove_proxy = manager.async_register_scanner(proxy)
    try:
        yield host, proxy
    finally:
        remove_proxy()
        remove_host()


def _raw_name(selected):
    encoded = selected.encode()
    return bytes((len(encoded) + 1, 9)) + encoded


def _bluez_properties(host, selected):
    """Drive the installed BlueZ manager and Bleak callback with synthetic D-Bus signals."""
    manager = BlueZManager()
    adapter = "/org/bluez/hci0"
    path = f"{adapter}/dev_{ADDRESS.replace(':', '_')}"
    host.scanner = BleakScanner(host._async_detection_callback, backend=BleakScannerBlueZDBus)
    manager._advertisement_callbacks[adapter].append(host.scanner._backend._handle_advertising_data)
    manager._properties[path] = {
        defs.DEVICE_INTERFACE: {"Address": ADDRESS, "Alias": selected, "Adapter": adapter},
    }

    def changed(props):
        manager._parse_msg(Message(
            path=path, interface="org.freedesktop.DBus.Properties", member="PropertiesChanged",
            message_type=MessageType.SIGNAL, signature="sa{sv}as",
            body=[defs.DEVICE_INTERFACE, props, []],
        ))

    return changed


def _bluez_raw_receipt(scanner, selected):
    # Send a genuine-shaped DEVICE_FOUND packet to the installed MGMT parser.
    # No socket is opened and no D-Bus call is made.
    mgmt = BluetoothMGMTProtocol(
        asyncio.get_running_loop().create_future(), {0: scanner}, lambda: None,
        lambda: False, Mock(), {},
    )
    raw = _raw_name(selected)
    payload = pack("<6sBbIH", bytes.fromhex(ADDRESS.replace(":", ""))[::-1], 1, -75, 0, len(raw)) + raw
    mgmt.data_received(pack("<HHH", MGMT_DEVICE_FOUND, 0, len(payload)) + payload)


def _mock_connection(hass, clients):
    """Run HA's real backend selection while keeping GATT and radio operations mocked."""
    manager = hass.data[DATA_MANAGER]
    pending = iter(clients)

    async def establish(client_class, device, _name, **kwargs):
        client = next(pending)
        backend = client_class(device, **kwargs)._async_get_best_available_backend_and_device(manager)
        assert backend.scanner is client._connected_scanner
        assert backend.device.address == ADDRESS
        return client

    return AsyncMock(side_effect=establish)


def _competing_routes(host, proxy, selected, *, raw_proxy=True):
    changed = _bluez_properties(host, selected)
    changed({"Name": Variant("s", selected), "RSSI": Variant("n", -25)})
    if raw_proxy:
        proxy._async_on_raw_advertisement(
            ADDRESS, -85, _raw_name(selected), {"source": proxy.source}, advertisement_time_marker(),
        )
    return changed


async def test_bluez_link_requires_matching_raw_packet_from_its_scanner(hass, monkeypatch, scanner_routes):
    host, proxy = scanner_routes
    selected = name("95", light="B", mode="E")
    changed = _bluez_properties(host, selected)
    client = _client(host)
    events = []
    unsubscribe = bluetooth.async_register_advertisement_callback(hass, events.append, ADDRESS)
    try:
        changed({"Name": Variant("s", selected), "RSSI": Variant("n", -75)})
        changed({"Connected": Variant("b", True)})
        assert [(event.advertisement.local_name, event.rssi, event.raw) for event in events] == [
            (selected, -75, None), (selected, -75, None),
        ]
        # A different scanner's legitimate packet cannot qualify this link.
        proxy._async_on_raw_advertisement(ADDRESS, -30, _raw_name(selected), {}, advertisement_time_marker())
        with pytest.raises(BedNotConnectedError):
            runtime.select_link(hass, client, ADDRESS, selected)
        client.start_notify.assert_not_awaited()

        _bluez_raw_receipt(host, selected)
        assert events[-1].source == host.source and events[-1].raw == _raw_name(selected)
        assert runtime.select_link(hass, client, ADDRESS, selected).client is client
        seen = host.serialize_discovered_devices().discovered_device_timestamps[ADDRESS]

        later = seen + 91
        monkeypatch.setattr("custom_components.adjustable_bed.bluetooth_freshness._monotonic", lambda: later)
        changed({"Connected": Variant("b", False)})
        assert events[-1].raw is None
        assert host.serialize_discovered_devices().discovered_device_timestamps[ADDRESS] == seen
        with pytest.raises(BedNotConnectedError):
            runtime.select_link(hass, client, ADDRESS, selected)
    finally:
        unsubscribe()


@pytest.mark.parametrize("packet", ["fresh", "stale", "wrong_name", "replaced_scanner"])
async def test_raw_proxy_qualification(hass, scanner_routes, packet):
    _host, proxy = scanner_routes
    selected = name("95", light="B", mode="E")
    advertised = name("96", light="B", mode="E") if packet == "wrong_name" else selected
    proxy._async_on_raw_advertisement(
        ADDRESS, -30, _raw_name(advertised), {},
        advertisement_time_marker() - (91 if packet == "stale" else 0),
    )
    scanner = BaseHaRemoteScanner(proxy.source, proxy.adapter, connectable=True) if packet == "replaced_scanner" else proxy
    client = _client(scanner)
    if packet == "fresh":
        assert runtime.select_link(hass, client, ADDRESS, selected).client is client
    else:
        with pytest.raises(BedNotConnectedError):
            runtime.select_link(hass, client, ADDRESS, selected)


@pytest.mark.parametrize("route", [
    "proxy_raw", "preferred_proxy", "ineligible_preference", "local_raw", "local_decoded",
    "reroutes_to_decoded", "proxy_refresh",
])
async def test_setup_requires_raw_proof_on_the_actual_scanner(hass, monkeypatch, scanner_routes, route):
    host, proxy = scanner_routes
    selected = name("95", light="B", mode="E")
    via_proxy = route not in ("local_raw", "local_decoded")
    changed = _competing_routes(host, proxy, selected, raw_proxy=via_proxy)
    changed({"Connected": Variant("b", True)})
    if route in ("local_raw", "preferred_proxy"):
        _bluez_raw_receipt(host, selected)
    preferred = proxy if via_proxy and route != "ineligible_preference" else host
    expected = proxy if via_proxy else host
    client = _client(host if route == "reroutes_to_decoded" else expected)
    if route == "proxy_raw":
        manager = hass.data[DATA_MANAGER]
        proxy_device, _ = proxy.get_discovered_device_advertisement_data(ADDRESS)
        assert HaBleakClientWrapper(proxy_device)._async_get_best_available_backend_and_device(manager).scanner is host
    previous = _client(proxy) if route == "proxy_refresh" else None
    connect = (
        AsyncMock(return_value=client) if route == "reroutes_to_decoded"
        else _mock_connection(hass, [previous, client] if previous is not None else [client])
    )
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(
        config_flow, "async_prepare_fresh_proxy_gatt",
        AsyncMock(return_value=proxy.source if previous is not None else None),
    )
    if previous is not None:
        monkeypatch.setattr("custom_components.adjustable_bed.bluetooth_transport.client_uses_esphome_proxy", lambda _client: True)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    report = await flow._probe_capabilities(
        ADDRESS, preferred.source, BED_TYPE, adjustable_lift_bed_selection=_entry_data(selected),
    )
    if route not in ("local_decoded", "reroutes_to_decoded"):
        assert report.connected and report.writable_count == 1, report.error
        assert connect.await_count == (2 if previous is not None else 1)
        if previous is not None:
            previous.disconnect.assert_awaited_once()
            previous.start_notify.assert_not_awaited()
        assert report.source == expected.source
        client.start_notify.assert_awaited_once()
        client.disconnect.assert_awaited_once()
    else:
        assert not report.connected and "raw advertisement" in report.error
        if route == "local_decoded":
            connect.assert_not_awaited()
        else:
            connect.assert_awaited_once()
            client.disconnect.assert_awaited_once()
        client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("use_local", "refresh_proxy"), [(True, False), (False, False), (False, True)])
async def test_runtime_reconnect_requires_a_fresh_raw_packet(
    hass, monkeypatch, scanner_routes, use_local, refresh_proxy,
):
    host, proxy = scanner_routes
    selected = name("95", light="B", mode="E")
    changed = _competing_routes(host, proxy, selected, raw_proxy=False)
    scanner = host if use_local else proxy
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data={
        **_entry_data(selected), const.CONF_PREFERRED_ADAPTER: scanner.source,
    })
    entry.add_to_hass(hass)
    clients = [_client(scanner), _client(scanner)]
    first, second = (_client(proxy), _client(proxy)) if refresh_proxy else (None, None)
    connect = _mock_connection(hass, [first, clients[0], second, clients[1]] if refresh_proxy else clients)
    monkeypatch.setattr(coordinator_connection, "establish_connection", connect)
    monkeypatch.setattr(coordinator_connection, "close_stale_connections_by_address", AsyncMock())
    if not use_local:
        flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
            if refresh_proxy else 0
        )
        for proxy_client in (*clients, first, second):
            if proxy_client is not None:
                proxy_client._backend = Mock(spec=ESPHomeClient)
                proxy_client._backend._feature_flags = int(flags)
                proxy_client.clear_cache = AsyncMock(return_value=True)
    attempts_per_session = 2 if refresh_proxy else 1
    coordinator = AdjustableBedCoordinator(hass, entry)
    try:
        for index, client in enumerate(clients):
            if use_local:
                _bluez_raw_receipt(host, selected)
            else:
                proxy._async_on_raw_advertisement(
                    ADDRESS, -85, _raw_name(selected), {"source": proxy.source}, advertisement_time_marker(),
                )
            assert await coordinator.async_connect(), coordinator._last_connection_error
            assert coordinator.client is client
            client.start_notify.assert_awaited_once()
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.press("light_toggle"))
            assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [b"$A"]
            await coordinator.async_disconnect()

            if index == 0:
                # Age the packets, then replay the host's cached properties.
                later = advertisement_time_marker() + 91
                changed({"Connected": Variant("b", True)})
                with monkeypatch.context() as stale:
                    stale.setattr(
                        "custom_components.adjustable_bed.bluetooth_freshness._monotonic",
                        lambda now=later: now,
                    )
                    assert not await coordinator.async_connect()
                assert connect.await_count == attempts_per_session
                clients[1].start_notify.assert_not_awaited()
                clients[1].write_gatt_char.assert_not_awaited()
        assert connect.await_count == 2 * attempts_per_session
        assert all(call.kwargs["use_services_cache"] is False for call in connect.await_args_list)
        if not use_local:
            for client in clients:
                client.clear_cache.assert_not_awaited()
        if first is not None and second is not None:
            for previous in (first, second):
                previous.clear_cache.assert_awaited_once()
                previous.disconnect.assert_awaited_once()
                previous.start_notify.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("failure", ["missing_name", "wrong_name", "wrong_source", "wrong_peer", "duplicate", "wrong_mode", "notify_failure"])
async def test_live_admission_fails_before_application_writes(bed, advertisement, failure):
    char = bed.client.services[0].characteristics[0]
    info = advertisement(name("95", light="B", mode="E"))
    expected_error = BedNotConnectedError
    match failure:
        case "missing_name":
            info.raw = None
        case "wrong_name":
            advertisement(name("96", light="B", mode="E"))
        case "wrong_source":
            info.source = "other-adapter"
        case "wrong_peer":
            bed.client.address = "AA:BB:CC:DD:EE:21"
        case "duplicate":
            bed.client.services[0].characteristics.append(
                SimpleNamespace(uuid=char.uuid, handle=char.handle + 1, properties=char.properties)
            )
        case "wrong_mode":
            char.properties = ["write", "notify"]
        case "notify_failure":
            bed.client.start_notify.side_effect = BleakError("subscribe failed")
            expected_error = BleakError
    with pytest.raises(expected_error):
        await bed.controller.start_notify()
    if failure != "notify_failure":
        bed.client.start_notify.assert_not_awaited()
    with pytest.raises(ConnectionError):
        await bed.controller.press("light_toggle")
    bed.client.write_gatt_char.assert_not_awaited()


async def test_no_send_before_subscription_or_after_link_loss(bed):
    controller = bed.controller

    async def subscribe(_char, _receive):
        with pytest.raises(BedNotConnectedError):
            await controller.press("light_toggle")

    bed.client.start_notify.side_effect = subscribe
    await controller.start_notify()
    bed.client.write_gatt_char.assert_not_awaited()
    old_link = controller._current()
    controller.on_disconnect()
    with pytest.raises(ConnectionError):
        await controller._send(b"$A", old_link, asyncio.Event())
    bed.client.write_gatt_char.assert_not_awaited()


async def test_held_motion_stop_save_and_massage_through_ha(bed):
    controller = bed.controller
    await controller.start_notify()
    target = bed.client.services[0].characteristics[0]
    trace = []
    with virtual_clock() as clock:
        started = clock.time()

        def record(char, data, *, response):
            assert char is target and response is False
            trace.append((round((clock.time() - started) * 1000), bytes(data)))

        bed.client.write_gatt_char.side_effect = record
        await bed.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control(f"{BED_TYPE}_tilt_up", 50),
        )
        started = clock.time()
        await bed.hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": ["bed"], "control": f"{BED_TYPE}_tilt_up", "duration": 0.25},
            blocking=True,
        )
        assert trace == [(100, b"$p"), (200, b"$p")]
        task = asyncio.create_task(bed.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control(f"{BED_TYPE}_head_up", 750),
        ))
        await asyncio.sleep(0.15)
        await bed.async_stop_command()
        await task
        await bed.async_execute_controller_command(lambda ctrl: ctrl.recall_memory(2, hold_ms=150))
        massage_stop = next(spec for spec in controller.controller_button_specs if spec.key.endswith("_massage_stop"))
        await ControllerActionButton(bed, massage_stop).async_press()
    assert writes(bed) == [b"$p", b"$p", b"$K", b"$V", b"$D"]
    bed.client.is_connected = False
    bed.async_ensure_connected.reset_mock()
    await bed.async_stop_command()
    bed.async_ensure_connected.assert_not_awaited()


async def test_memory_save_requires_confirmation(bed):
    controller = bed.controller
    await controller.start_notify()
    spec = next(item for item in controller.controller_button_specs if item.key == "program_memory_2")
    button = ControllerActionButton(bed, spec)
    with virtual_clock():
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        with pytest.raises(ServiceValidationError):
            await bed.hass.services.async_call(
                const.DOMAIN, "save_preset", {"device_id": ["bed"], "preset": 1}, blocking=True
            )
        assert not writes(bed)
        assert button.extra_state_attributes["requires_confirmation"] is True
        await button.async_press_confirmed(True)
        await bed.hass.services.async_call(
            const.DOMAIN, "save_preset",
            {"device_id": ["bed"], "preset": 1, "confirmed": True}, blocking=True,
        )
    assert writes(bed) == [b"$a", b"$Z"]


@pytest.mark.parametrize(("light", "mode"), product("BD", "ME"))
async def test_settings_startup_and_notification_gates(bed, advertisement, light, mode):
    selected = name("71", light=light, mode=mode)
    bed.hass.config_entries.async_update_entry(bed.entry, data=_entry_data(selected))
    advertisement(selected)
    bed._controller = await create_controller(bed, BED_TYPE, None, bed.client)
    controller = bed.controller
    assert not controller.profile.wrapped
    assert bool(controller.controller_number_specs) == (light == "B")
    assert controller.supports_light_color_control == (light == "D")
    assert bool(controller.alarm_capability) == (mode == "E")
    with virtual_clock() as clock, patch(
        "custom_components.adjustable_bed.beds.bedgear.ergobed.dt_util.now", return_value=NOW,
    ):
        start = clock.time()
        trace = []
        bed.client.write_gatt_char.side_effect = lambda _, data, **kw: trace.append(
            (round((clock.time() - start) * 1000), bytes(data), kw["response"])
        )
        # Make the backend wait part of the 500 ms startup window.
        async def subscribe(*_):
            await asyncio.sleep(0.2)

        bed.client.start_notify.side_effect = subscribe
        await controller.start_notify()
        target, receive = bed.client.start_notify.await_args.args
        assert not trace
        await controller.async_after_connect(SimpleNamespace(hass=bed.hass, is_current=lambda: True))
        if mode == "M":
            await controller._startup_task
            assert trace == [(500, b"$z", False), (500, b"$#975110000011A\r", False)]
        else:
            assert controller._startup_task is None and not trace

        for chunk in CASES["notifications"][0]["chunks"]:
            receive(SimpleNamespace(uuid=target.uuid), bytearray.fromhex(chunk))
        assert bed.controller_state.get(ALARM) is None
        assert bed.controller_state.get(LIGHT_TIMER) is None
        assert bed.controller_state.get(UNDER_BED_LIGHTS_RGB) is None
        for chunk in CASES["notifications"][0]["chunks"]:
            receive(target, bytearray.fromhex(chunk))
        assert bed.controller_state.get(ALARM) == ("07:05" if mode == "E" else None)
        assert bed.controller_state.get(STRENGTH) == (2 if mode == "E" else None)
        assert bed.controller_state.get(LIGHT_TIMER) == (540 if light == "B" else None)
        assert bed.controller_state.get(UNDER_BED_LIGHTS_RGB) == ((255, 127, 0) if light == "D" else None)

        trace.clear()
        start = clock.time()
        if light == "B":
            (spec,) = controller.controller_number_specs
            await AdjustableBedControllerNumber(bed, spec).async_set_native_value(120)
            assert trace == [(0, b"$z", False), (50, b"$#003190012000008R\r", False)]
        else:
            await bed.async_execute_controller_command(lambda ctrl: ctrl.set_light_color((255, 128, 0)))
            assert trace == [
                (0, b"$z", False), (50, b"$#003150012000004R\r", False),
                (100, b"$z", False), (150, b"$#003160006000002R\r", False),
                (200, b"$z", False), (250, b"$#003170000000005R\r", False),
            ]
        if mode == "E":
            await bed.hass.services.async_call(
                const.DOMAIN, "set_alarm", {"device_id": ["bed"], "enabled": False}, blocking=True,
            )
            assert writes(bed)[-2:] == [b"$z", b"$#001707050000004R\r"]
        controller.on_disconnect()
        for chunk in CASES["notifications"][0]["chunks"]:
            receive(target, bytearray.fromhex(chunk))
        assert bed.controller_state.get(ALARM) is None
        assert bed.controller_state.get(LIGHT_TIMER) is None
        assert bed.controller_state.get(UNDER_BED_LIGHTS_RGB) is None


@pytest.mark.parametrize("subscription_ok", [True, False])
async def test_setup_requires_confirmation_and_successful_live_subscription(
    hass, enable_custom_integrations, monkeypatch, scanner_routes, subscription_ok,
):
    host, proxy = scanner_routes
    selected = name("12", mode="E")
    data = _entry_data(selected)
    _competing_routes(host, proxy, selected)
    client = _client(proxy)
    if not subscription_ok:
        client.start_notify.side_effect = BleakError("subscribe failed")
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_a, **_kw: [])
    connect = _mock_connection(hass, [client])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    read = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", read)
    monkeypatch.setattr("custom_components.adjustable_bed.async_setup_entry", AsyncMock(return_value=True))

    flow = await hass.config_entries.flow.async_init(const.DOMAIN, context={"source": "user"})
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {CONF_ADDRESS: "manual"})
    flow = await answer_app(hass, flow, BED_TYPE)
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert flow["step_id"] == "profile_questions"
    answers = {RECEIVER: "", const.CONF_BLE_DEVICE_NAME: name("E1")}
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"], answers)
    assert set(flow["errors"]) == {RECEIVER, const.CONF_BLE_DEVICE_NAME}
    connect.assert_not_awaited()
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {key: data[key] for key in answers},
    )
    assert flow["step_id"] == "finish_settings"
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {CONF_NAME: "My bed", const.CONF_PREFERRED_ADAPTER: "auto"},
    )
    await hass.async_block_till_done()
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"])
    if flow["type"] is FlowResultType.SHOW_PROGRESS_DONE:
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"])
    assert flow["step_id"] == "verify_connection"
    if subscription_ok:
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], form_answers(flow))
        assert flow["type"] is FlowResultType.CREATE_ENTRY
        assert flow["data"][RECEIVER] == ADDRESS and flow["data"][const.CONF_BLE_DEVICE_NAME] == selected
        client.stop_notify.assert_awaited_once()
    else:
        (selector,) = flow["data_schema"].schema.values()
        assert set(selector.config["options"]) == {"retry", "change_app"}
        assert not hass.config_entries.async_entries(const.DOMAIN)
        client.stop_notify.assert_not_awaited()
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.start_notify.assert_awaited_once()
    client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()
    read.assert_not_awaited()


@pytest.mark.parametrize("raw_proxy", [True, False])
async def test_reconfigure_uses_only_the_raw_qualified_route(
    hass, enable_custom_integrations, monkeypatch, scanner_routes, raw_proxy,
):
    host, proxy = scanner_routes
    selected = name("95", light="B", mode="E")
    changed = _competing_routes(host, proxy, selected, raw_proxy=raw_proxy)
    changed({"Connected": Variant("b", True)})
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, version=5, data={
        CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_ERGOBED,
        const.CONF_PREFERRED_ADAPTER: proxy.source,
    })
    entry.add_to_hass(hass)
    client = _client(proxy)
    connect = _mock_connection(hass, [client])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))

    async def read_gate(*args, **kwargs):
        return await async_wait_for_advertisement(*args, **(kwargs | {"wait_timeout": 0}))

    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", read_gate)
    flows = hass.config_entries.flow
    result = await flows.async_init(const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id})
    flow_id = result["flow_id"]
    result = await past_fitting_apps(hass, result)
    result = await flows.async_configure(flow_id, {const.CONF_BED_TYPE: BED_TYPE})
    assert result["step_id"] == "profile_questions"
    result = await flows.async_configure(flow_id, {RECEIVER: ADDRESS, const.CONF_BLE_DEVICE_NAME: selected})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    result = await flows.async_configure(flow_id)
    if raw_proxy:
        assert result["step_id"] == "migration_confirm"
        connect.assert_awaited_once()
        client.start_notify.assert_awaited_once()
        result = await flows.async_configure(flow_id, {"action": "apply"})
        assert result["reason"] == "migration_applied"
        assert entry.data[const.CONF_BED_TYPE] == BED_TYPE
    else:
        assert result["step_id"] == "migration_check_failed"
        connect.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_ERGOBED
    client.write_gatt_char.assert_not_awaited()
