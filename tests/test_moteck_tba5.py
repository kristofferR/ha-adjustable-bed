"""Frozen TBA5 frames, live admission and refresh cancellation."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.device import BLEDevice
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast import MessageType
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, coordinator_connection
from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.moteck_tba3 import MoteckTba3Controller
from custom_components.adjustable_bed.beds.moteck_tba5 import controller as runtime
from custom_components.adjustable_bed.beds.moteck_tba5.connection import (
    MoteckTba5BleakClient,
    MoteckTba5Routing,
)
from custom_components.adjustable_bed.bluetooth_bond import (
    BluezReadStatus,
    LocalBondInventory,
    LocalBondRecord,
)
from custom_components.adjustable_bed.bluetooth_freshness import (
    advertisement_time_marker,
)
from custom_components.adjustable_bed.bluetooth_transport import ConnectionPath, TransportClass
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    HoldLease,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_MOTECK_TBA3,
    BED_TYPE_MOTECK_TBA5,
    BED_TYPE_UMEC_TBA3,
    CONF_BED_TYPE,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    CONF_PRODUCT_TYPE,
    DOMAIN,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import moteck_tba5 as app
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from tests.form_helpers import finish_new_bed, select_options, suggested
from tests.hold_lease_wire import virtual_clock

ADDRESS = "AA:BB:CC:DD:EE:FF"
SOURCE = "02:11:22:33:44:55"
OTHER_SOURCE = "02:80:FF:00:A5:7F"
PROXY_SOURCE = "12:34:56:78:90:AB"
DEVICE_PATH = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF"
REPLY = bytes.fromhex("B1 07 00 02 11 22 33 44 55 B9")  # H01a
REQUEST = bytes.fromhex("B0 02 01 01 B4")  # N01a
# N01b–N01d and SIGMA BK V13.
REJECTED = ("B0 02 01 01 B5", "B0 02 01 01", "B0 02 01 01 B4 00", "B1 01 00 B2")
BACK_UP = bytes.fromhex("B0 05 10 00 C0 01 00 86")


class Table(list):
    def get_characteristic(self, handle):
        return next(
            (char for svc in self for char in svc.characteristics if char.handle == handle), None
        )


def receiver(properties=("write", "write-without-response"), packets=(REQUEST,)):
    rx = SimpleNamespace(
        uuid=app.RX, handle=4, properties=properties,
        obj=(DEVICE_PATH + "/char0004",), descriptors=(),
    )
    tx = SimpleNamespace(
        uuid=app.TX, handle=5, properties=["notify"], descriptors=[SimpleNamespace(uuid=app.CCCD)],
    )

    async def subscribe(endpoint, receive):
        assert endpoint is tx
        for packet in packets:
            receive(endpoint, bytearray(packet))

    bus = SimpleNamespace(call=AsyncMock(
        return_value=SimpleNamespace(message_type=MessageType.METHOD_RETURN, error_name=None),
    ))
    backend = Mock(spec=BleakClientBlueZDBus, _bus=bus, _device_path=DEVICE_PATH)
    return SimpleNamespace(
        address=ADDRESS, is_connected=True, _backend=backend,
        _connected_scanner=SimpleNamespace(source=SOURCE),
        services=Table([SimpleNamespace(uuid=app.SERVICE, characteristics=[rx, tx])]),
        start_notify=AsyncMock(side_effect=subscribe), stop_notify=AsyncMock(), disconnect=AsyncMock(),
    )


def submissions(client):
    return [
        (call.args[0].path, bytes(call.args[0].body[0]), call.args[0].body[1]["type"].value)
        for call in client._backend._bus.call.await_args_list
    ]


def frames(client):
    return [frame for _, frame, _ in submissions(client)]


@pytest.fixture
def local_route(monkeypatch):
    path = ConnectionPath(source=SOURCE, transport=TransportClass.LOCAL, adapter="hci0")
    record = LocalBondRecord(
        ADDRESS, DEVICE_PATH, "/org/bluez/hci0", SOURCE, connected=True,
    )
    read = AsyncMock(return_value=LocalBondInventory(BluezReadStatus.OK, (record,)))
    monkeypatch.setattr(runtime, "async_path_for_source", lambda *_args: path)
    monkeypatch.setattr(runtime, "async_read_local_bonds", read)
    return read, record


@pytest.fixture
def scanner_routes(monkeypatch):
    def sighting(source, adapter, rssi, *, proxy=False, connector=False):
        device_path = f"/org/bluez/{adapter}/dev_AA_BB_CC_DD_EE_FF"
        details = {"path": device_path}
        if proxy or connector:
            details["source"] = source
        scanner = SimpleNamespace(
            source=source, adapter=adapter, name=adapter, connectable=True,
            details=SimpleNamespace(scanner_type="remote" if proxy else "usb"),
            discovered_device_timestamps={ADDRESS: advertisement_time_marker()},
            connector=SimpleNamespace(can_connect=lambda: True, client=Mock()),
            connection_failures=lambda _address: 0,
            connections_in_progress=lambda: 0,
            get_allocations=lambda: None,
        )
        return SimpleNamespace(
            scanner=scanner, ble_device=BLEDevice(ADDRESS, None, details),
            advertisement=SimpleNamespace(rssi=rssi), score_connection_path=lambda _gap: rssi,
        )

    sightings = [
        sighting(PROXY_SOURCE, "proxy", -20, proxy=True),
        sighting("02:00:00:00:00:02", "hci2", -25, connector=True),
        sighting(OTHER_SOURCE, "hci1", -45),
        sighting(SOURCE, "hci0", -80),
    ]
    manager = Mock(
        async_scanner_by_source=lambda source: next(
            (seen.scanner for seen in sightings if seen.scanner.source == source), None
        ),
        async_scanner_devices_by_address=Mock(return_value=sightings),
        async_allocate_connection_slot=Mock(return_value=True),
    )
    monkeypatch.setattr("habluetooth.wrappers.get_manager", lambda: manager)
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda _hass, source: manager.async_scanner_by_source(source))
    monkeypatch.setattr(
        bluetooth, "async_scanner_devices_by_address",
        lambda _hass, address, connectable: manager.async_scanner_devices_by_address(address, connectable),
    )
    return manager, sightings


def controller(hass, client, count=2):
    coordinator = Mock(
        spec=AdjustableBedCoordinator, hass=hass, client=client, address=ADDRESS,
        motor_count=count, motor_pulse_count=2, connection_generation=1,
        cancel_command=asyncio.Event(), record_command_trace=Mock(),
    )
    ctrl = runtime.MoteckTba5Controller(coordinator)
    coordinator.controller = ctrl
    return ctrl, coordinator


@pytest.mark.parametrize(
    ("count", "axis", "up", "literal"),
    [
        (1, "back", True, "B0 05 10 00 C0 01 00 86"),  # M01
        (1, "back", False, "B0 05 10 00 C0 02 00 87"),  # M02
        (2, "back", True, "B0 05 10 00 C0 01 00 86"),  # M03
        (2, "back", False, "B0 05 10 00 C0 02 00 87"),  # M04
        (2, "legs", True, "B0 05 10 00 C0 04 00 89"),  # M05
        (2, "legs", False, "B0 05 10 00 C0 08 00 8D"),  # M06
    ],
)
async def test_native_covers_use_frozen_frames(hass, local_route, count, axis, up, literal):
    client = receiver()
    ctrl, _ = controller(hass, client, count)
    await ctrl.start_notify()
    assert [spec.key for spec in ctrl.motor_control_specs] == (
        ["back"] if count == 1 else ["back", "legs"]
    )
    spec = next(spec for spec in ctrl.motor_control_specs if spec.key == axis)
    with virtual_clock():
        await (spec.open_fn if up else spec.close_fn)(ctrl)
        await spec.stop_fn(ctrl)
    assert frames(client) == [REPLY, bytes.fromhex(literal), bytes.fromhex(literal)]
    assert not ctrl.supports_preset_flat
    if count == 1:
        with pytest.raises(Exception, match="this motor"):
            await ctrl.move_legs_up()
        assert len(frames(client)) == 3


@pytest.mark.parametrize(
    ("properties", "mode"),
    [(("write",), "request"), (("write-without-response",), "command"),
     (("write", "write-without-response"), "command")],
)
async def test_exact_endpoint_write_mode_and_identity(hass, local_route, properties, mode):
    client = receiver(properties, (*map(bytes.fromhex, REJECTED), REQUEST))
    ctrl, _ = controller(hass, client)
    await ctrl.start_notify()
    _, callback = client.start_notify.await_args.args
    callback(None, bytearray(REQUEST))
    await asyncio.sleep(0)
    with virtual_clock():
        await ctrl.hold_control("back_up", 40)
    assert submissions(client) == [
        (DEVICE_PATH + "/char0004", payload, mode) for payload in (REPLY, REPLY, BACK_UP)
    ]
    assert ctrl._format_command_trace_payload(REPLY) == {"redacted": True, "length": 10}
    assert runtime.adapter_response("02:80:FF:00:A5:7F") == bytes.fromhex("B1 07 00 02 80 FF 00 A5 7F 5D")
    # SIGMA BK V08 and V09.
    assert runtime.adapter_response("00:11:22:33:44:55") == bytes.fromhex("B1 07 00 00 11 22 33 44 55 B7")
    assert runtime.adapter_response("AA:BB:CC:DD:EE:FF") == bytes.fromhex("B1 07 00 AA BB CC DD EE FF B3")


async def test_lookalike_endpoints_and_rejected_packets_cannot_start(hass, local_route):
    client = receiver(packets=tuple(map(bytes.fromhex, REJECTED)))
    ctrl, _ = controller(hass, client)
    with virtual_clock(), pytest.raises(BedNotConnectedError) as error:
        await ctrl.start_notify()
    assert error.value.translation_key == "moteck_tba5_identity"
    assert frames(client) == []
    client = receiver()
    service = client.services.pop()
    service.uuid = "unrelated-service"
    client.services.append(service)
    ctrl, _ = controller(hass, client)
    with pytest.raises(BedNotConnectedError) as error:
        await ctrl.start_notify()
    assert error.value.translation_key == "moteck_tba5_endpoint"
    client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("fault", ["cached", "different_address", "wrong_adapter", "wrong_device", "rerouted"])
async def test_adapter_address_requires_current_bluez_proof(hass, local_route, fault):
    read, record = local_route
    client = receiver()
    if fault == "cached":
        record = replace(record, connected=False)
    elif fault == "different_address":
        record = replace(record, adapter_address=ADDRESS)
    elif fault == "wrong_adapter":
        record = replace(record, adapter_path="/org/bluez/hci1")
    elif fault == "wrong_device":
        record = replace(record, device_path=DEVICE_PATH + "_other")
    else:
        async def read_after_reroute(_address):
            client._backend = receiver()._backend
            return LocalBondInventory(BluezReadStatus.OK, (record,))
        read.side_effect = read_after_reroute
    read.return_value = LocalBondInventory(BluezReadStatus.OK, (record,))
    with pytest.raises(BedNotConnectedError) as error:
        await runtime.probe_receiver(hass, client, ADDRESS)
    assert error.value.translation_key == "moteck_tba5_adapter"
    client.start_notify.assert_not_awaited()
    assert not frames(client)


async def test_initiator_is_selected_from_multiple_connected_bluez_objects(hass, local_route):
    read, record = local_route
    other = replace(
        record, device_path=DEVICE_PATH.replace("hci0", "hci1"),
        adapter_path="/org/bluez/hci1", adapter_address=OTHER_SOURCE,
    )
    client = receiver()
    read.return_value = LocalBondInventory(BluezReadStatus.OK, (other, record))
    await runtime.probe_receiver(hass, client, ADDRESS)
    assert frames(client) == [REPLY]

    read.return_value = LocalBondInventory(BluezReadStatus.OK, (other, record, record))
    with pytest.raises(BedNotConnectedError) as error:
        await runtime.probe_receiver(hass, client, ADDRESS)
    assert error.value.translation_key == "moteck_tba5_adapter"
    assert frames(client) == [REPLY]


async def test_lease_is_rechecked_at_write_lock_and_renewal(hass, local_route):
    client = receiver()
    ctrl, coordinator = controller(hass, client)
    await ctrl.start_notify()
    with virtual_clock():
        loop = asyncio.get_running_loop()
        writes = []
        bus = client._backend._bus
        started = loop.time()
        bus.call.side_effect = lambda _msg: writes.append(round((loop.time() - started) * 1000)) or bus.call.return_value
        context = CommandContext(
            object(), coordinator.cancel_command, 0, "TBA5 back up", CommandKind.HOLD,
            None, frozenset({"*"}), lease=HoldLease("test", 1, "back_up", 0.05),
            hold_deadline=started + 0.05,
        )
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            await ctrl.ble_lock.acquire()
            queued = asyncio.create_task(ctrl.hold_control("back_up", 500))
            await asyncio.sleep(0.07)
            ctrl.ble_lock.release()
            await queued
            assert writes == []
            context.hold_deadline = started + 0.15
            renewed = asyncio.create_task(ctrl.hold_control("back_up", 500))
            await asyncio.sleep(0.06)
            context.hold_deadline = started + 0.24
            await renewed
            assert writes == [70, 150, 230]
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
    assert frames(client) == [REPLY, BACK_UP, BACK_UP, BACK_UP]


async def test_stop_and_late_identity_cannot_write_on_replacement(hass, local_route):
    client = receiver()
    ctrl, coordinator = controller(hass, client)
    await ctrl.start_notify()
    _, callback = client.start_notify.await_args.args
    with virtual_clock():
        motion = asyncio.create_task(ctrl.hold_control("back_up", 500))
        await asyncio.sleep(0.1)
        coordinator.cancel_command.set()
        await motion
        await ctrl.stop_all()
    assert frames(client) == [REPLY, BACK_UP, BACK_UP]
    await ctrl.stop_notify()
    replacement = receiver()
    coordinator.client = replacement
    coordinator.connection_generation += 1
    await ctrl.start_notify()
    callback(None, bytearray(REQUEST))
    await asyncio.sleep(0)
    assert frames(replacement) == [REPLY]
    assert frames(client) == [REPLY, BACK_UP, BACK_UP]


async def test_pending_refresh_is_not_redirected_when_connection_changes(hass, local_route):
    original, replacement = receiver(), receiver()
    ctrl, coordinator = controller(hass, original)
    await ctrl.start_notify()
    with virtual_clock():
        async with ctrl.ble_lock:
            queued = asyncio.create_task(ctrl.hold_control("back_up", 500))
            await asyncio.sleep(0.05)
            coordinator.client = replacement
            coordinator.connection_generation += 1
        with pytest.raises(ConnectionError):
            await queued
    assert frames(original) == [REPLY]
    assert frames(replacement) == []


@pytest.mark.parametrize(
    ("count", "vectors"),
    [
        (1, {"back_up": "B0 05 10 00 C0 01 00 86", "back_down": "B0 05 10 00 C0 02 00 87"}),
        (
            2,
            {
                "back_up": "B0 05 10 00 C0 01 00 86", "back_down": "B0 05 10 00 C0 02 00 87",
                "legs_up": "B0 05 10 00 C0 04 00 89", "legs_down": "B0 05 10 00 C0 08 00 8D",
            },
        ),
    ],
)
async def test_sigma_bk_setup_reaches_its_frozen_buttons(hass, local_route, count, vectors):
    """SIGMA BK 1.0.1: any address, a motor choice, then buttons after the exchange (V01-V06, V24)."""
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {}
    flow._finish_with_verify = AsyncMock()
    choices = select_options(await flow.async_step_select_app(), CONF_BED_TYPE)
    (choice,) = (label for label in choices.values() if "SIGMA BK" in label)
    await flow.async_step_select_app({CONF_BED_TYPE: choice})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    assert suggested(result, CONF_MOTOR_COUNT) == 2
    await finish_new_bed(
        flow, await flow.async_step_profile_questions({CONF_MOTOR_COUNT: count})
    )
    saved = flow._finish_with_verify.await_args.args[0]
    assert (saved[CONF_BED_TYPE], saved[CONF_MOTOR_COUNT]) == (BED_TYPE_MOTECK_TBA5, count)
    unverified = await flow._async_create_selected_app_entry(title="Bed", data=saved)
    assert unverified["reason"] == "moteck_adapter_verification_required"

    client = receiver()
    ctrl, _ = controller(hass, client, saved[CONF_MOTOR_COUNT])
    assert set(ctrl.held_control_options) == set(vectors)
    with pytest.raises(BedNotConnectedError):
        await ctrl.hold_control("back_up", 200)
    assert frames(client) == []
    await ctrl.start_notify()
    for control, literal in vectors.items():
        sent = len(frames(client))
        with virtual_clock():
            await ctrl.hold_control(control, 200)
        assert frames(client)[sent:] == [bytes.fromhex(literal)] * 3


@pytest.mark.parametrize("name", ["tba5sb", "TBA5", "TBA-M1", ""])  # SIGMA BK V18-V21
def test_names_the_app_does_not_list_are_no_hint(name):
    info = SimpleNamespace(name=name, address=ADDRESS, service_uuids=[app.SERVICE], manufacturer_data={})
    match = detect_bed_type_detailed(info)
    assert BED_TYPE_MOTECK_TBA5 not in {match.bed_type, *(match.ambiguous_types or [])}


def test_tba_names_supply_app_choices_only():
    for name in ("TBA3", "TBA3-123", "TBA5SB", "TBA5SB-01", "TBA5SB123"):
        info = SimpleNamespace(name=name, address=ADDRESS, service_uuids=[app.SERVICE], manufacturer_data={})
        match = detect_bed_type_detailed(info)
        assert BED_TYPE_MOTECK_TBA5 in {match.bed_type, *(match.ambiguous_types or [])}
        assert config_flow._confident_auto_detect(match) != BED_TYPE_MOTECK_TBA5
    data = {CONF_BED_TYPE: BED_TYPE_MOTECK_TBA5, CONF_ADDRESS: ADDRESS}
    assert setup_profile_for(data) is not None


@pytest.mark.parametrize("working", [True, False])
async def test_setup_probe_prefers_bluez_for_the_exchange(
    hass, local_route, scanner_routes, monkeypatch, working,
):
    client = receiver(packets=(REQUEST,) if working else ())
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    pending = {CONF_BED_TYPE: BED_TYPE_MOTECK_TBA5, CONF_ADDRESS: ADDRESS}
    flow._pending_entry = pending
    assert flow._migration_requires_check

    manager, sightings = scanner_routes
    assert (
        HaBleakClientWrapper(ADDRESS)._async_get_best_available_backend_and_device(manager).scanner
        is sightings[0].scanner
    )

    async def establish(client_class, device, _name, **kwargs):
        assert client_class is MoteckTba5BleakClient
        assert device is sightings[-1].ble_device
        backend = client_class(device, **kwargs)._async_get_best_available_backend_and_device(manager)
        assert backend.scanner is sightings[-1].scanner
        return client

    connect = AsyncMock(side_effect=establish)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    with virtual_clock():
        report = await flow._probe_capabilities(ADDRESS, SOURCE, BED_TYPE_MOTECK_TBA5)
    assert report.connected is working, report.error
    assert report.predicted_path.source == SOURCE
    assert report.actual_path.source == SOURCE
    assert report.moteck_tba5_error == (None if working else "moteck_tba5_identity"), report.error
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.stop_notify.assert_awaited_once()
    client.disconnect.assert_awaited_once()
    assert frames(client) == ([REPLY] if working else [])


@pytest.mark.parametrize("bluetooth_address", [PROXY_SOURCE, ""])
async def test_esphome_identity_requires_the_proxy_bluetooth_address(hass, bluetooth_address):
    client = receiver()
    client._connected_scanner.source = PROXY_SOURCE
    client._backend = Mock(
        spec=ESPHomeClient, address=ADDRESS, _address_as_int=int(ADDRESS.replace(":", ""), 16),
        _source=PROXY_SOURCE, _client=object(),
        _device_info=SimpleNamespace(bluetooth_mac_address=bluetooth_address),
    )
    client.write_gatt_char = AsyncMock()
    if not bluetooth_address:
        with pytest.raises(BedNotConnectedError) as error:
            await runtime.probe_receiver(hass, client, ADDRESS)
        assert error.value.translation_key == "moteck_tba5_adapter"
        client.write_gatt_char.assert_not_awaited()
        return
    await runtime.probe_receiver(hass, client, ADDRESS)
    writer = client.services[0].characteristics[0]
    assert writer is not None
    expected_payload = bytes.fromhex("B1 07 00") + bytes.fromhex(PROXY_SOURCE.replace(":", ""))
    client.write_gatt_char.assert_awaited_once_with(
        writer, expected_payload + bytes([sum(expected_payload) % 256]), response=False,
    )


async def test_routing_accepts_registered_esphome_proxy(hass, scanner_routes):
    _, sightings = scanner_routes
    MockConfigEntry(
        domain="bluetooth", data={"source": PROXY_SOURCE, "source_domain": "esphome"},
    ).add_to_hass(hass)
    routing = MoteckTba5Routing(hass, ADDRESS, PROXY_SOURCE)
    assert routing.gate()[1] is sightings[0].ble_device


@pytest.mark.parametrize("preferred", [SOURCE, PROXY_SOURCE, None])
async def test_connection_uses_an_alternative_bluez_adapter_when_needed(hass, scanner_routes, preferred):
    manager, sightings = scanner_routes
    manager.async_allocate_connection_slot.side_effect = lambda device: device is not sightings[-1].ble_device
    routing = MoteckTba5Routing(hass, ADDRESS, preferred)
    _, device = routing.gate()
    assert device is not None
    selected = MoteckTba5BleakClient(device, tba5_routing=routing)
    backend = selected._async_get_best_available_backend_and_device(manager)
    assert backend.scanner is sightings[-2].scanner
    assert backend.client is BleakClientBlueZDBus

    sightings[:] = sightings[:2]
    assert routing.gate()[1] is None
    with pytest.raises(BedNotConnectedError) as error:
        selected._async_get_best_available_backend_and_device(manager)
    assert error.value.translation_key == "moteck_tba5_adapter"


async def test_runtime_uses_preferred_bluez_instead_of_stronger_proxy(
    hass, local_route, scanner_routes, monkeypatch,
):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS, version=5,
        data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_MOTECK_TBA5,
              CONF_MOTOR_COUNT: 2, CONF_PREFERRED_ADAPTER: SOURCE},
    )
    entry.add_to_hass(hass)
    client = receiver()
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    manager, sightings = scanner_routes

    async def establish(client_class, device, _name, **kwargs):
        assert client_class is MoteckTba5BleakClient
        assert device is sightings[-1].ble_device
        assert kwargs["ble_device_callback"] is None
        backend = client_class(device, **kwargs)._async_get_best_available_backend_and_device(manager)
        assert backend.scanner is sightings[-1].scanner
        return client

    connect = AsyncMock(side_effect=establish)
    monkeypatch.setattr(coordinator_connection, "establish_connection", connect)
    monkeypatch.setattr(coordinator_connection, "close_stale_connections_by_address", AsyncMock())
    coordinator = AdjustableBedCoordinator(hass, entry)
    try:
        assert await coordinator.async_connect(), coordinator._last_connection_error
        connect.assert_awaited_once()
        assert frames(client) == [REPLY]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("working", [True, False])
async def test_reconfigure_applies_new_layout_only_after_live_probe(
    hass, enable_custom_integrations, local_route, scanner_routes, monkeypatch, working,
):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS, version=5,
        data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_MOTECK_TBA5,
              CONF_MOTOR_COUNT: 2, CONF_PREFERRED_ADAPTER: SOURCE},
    )
    entry.add_to_hass(hass)
    client = receiver(packets=(REQUEST,) if working else ())
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    manager, sightings = scanner_routes

    async def establish(client_class, device, _name, **kwargs):
        assert client_class is MoteckTba5BleakClient
        backend = client_class(device, **kwargs)._async_get_best_available_backend_and_device(manager)
        assert backend.scanner is sightings[-1].scanner
        return client

    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(side_effect=establish))
    if not working:
        monkeypatch.setattr(runtime, "_IDENTITY_TIMEOUT", 0.001)
    flows = hass.config_entries.flow
    result = await flows.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    flow_id = result["flow_id"]
    assert result["step_id"] == "reconfigure_bed_type"
    result = await flows.async_configure(flow_id, {CONF_BED_TYPE: BED_TYPE_MOTECK_TBA5})
    assert result["step_id"] == "profile_questions"
    result = await flows.async_configure(flow_id, {CONF_MOTOR_COUNT: 1})
    assert result["type"] == FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    result = await flows.async_configure(flow_id)
    if working:
        assert result["step_id"] == "migration_confirm"
        result = await flows.async_configure(flow_id, {"action": "apply"})
        assert result["reason"] == "migration_applied"
    else:
        assert result["step_id"] == "migration_check_failed"
    assert entry.data[CONF_MOTOR_COUNT] == (1 if working else 2)
    assert frames(client) == ([REPLY] if working else [])


@pytest.mark.parametrize(
    ("bed_type", "layout", "motor_count", "properties", "mode", "repeats", "word"),
    [
        (BED_TYPE_MOTECK_TBA3, "4", 2, ("write",), "request", 3, "b0051000c0100095"),
        (
            BED_TYPE_UMEC_TBA3, "3", 3, ("write", "write-without-response"),
            "command", 2, "b0051000c015009a",
        ),
    ],
)
async def test_tba3_session_responds_once_and_stops_refresh_without_a_frame(
    hass, local_route, bed_type, layout, motor_count, properties, mode, repeats, word,
):
    client = receiver(properties=properties, packets=(*map(bytes.fromhex, REJECTED), REQUEST, REQUEST))
    _, coordinator = controller(hass, client, motor_count)
    coordinator.entry = SimpleNamespace(data={CONF_PRODUCT_TYPE: layout})
    context = BuildContext(bed_type=bed_type, variant=None, coordinator=coordinator, client=client)
    ctrl = coordinator.controller = MoteckTba3Controller(context)
    await ctrl.start_notify()

    with virtual_clock():
        await ctrl.hold_control("all_up", 205)
        await ctrl.stop_all()
    assert frames(client) == [REPLY, *[bytes.fromhex(word)] * repeats]
    assert {submission[2] for submission in submissions(client)} == {mode}
    if layout == "4":
        store = next(spec for spec in ctrl.controller_button_specs if spec.key == "moteck_store")
        assert store.requires_confirmation and store.enforce_confirmation and store.hold is None
        with virtual_clock():
            await store.press_fn(ctrl)
            await ctrl.preset_memory(2)
        assert frames(client)[-3:] == [bytes.fromhex(x) for x in (
            "B0 05 10 00 C0 04 00 89", "B0 05 10 00 C0 01 00 86", "B0 05 10 00 C0 01 00 86",
        )]
