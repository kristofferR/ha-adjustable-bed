"""Frozen Easy Rest P1 frames, receiver admission and release ordering."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.easy_rest import EasyRestController, resolve_receiver
from custom_components.adjustable_bed.bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    advertisement_time_marker,
)
from custom_components.adjustable_bed.button import ControllerActionButton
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
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    entity_runtimes,
)
from custom_components.adjustable_bed.paired_topology import PairedSideError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import easy_rest as app
from custom_components.adjustable_bed.profiles.easy_rest import Receiver
from custom_components.adjustable_bed.profiles.easy_rest_feedback import (
    cb25_feedback,
    cb37_feedback,
)
from custom_components.adjustable_bed.services import async_register_services
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _patch_gate
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_sleeptime import _client
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
FROZEN = {
    "head_up": bytes.fromhex("05 02 00 00 00 01 00"),
    "head_down": bytes.fromhex("05 02 00 00 00 02 00"),
    "foot_up": bytes.fromhex("05 02 00 00 00 04 00"),
    "foot_down": bytes.fromhex("05 02 00 00 00 08 00"),
    "head_foot_up": bytes.fromhex("05 02 00 00 00 05 00"),
    "head_foot_down": bytes.fromhex("05 02 00 00 00 0A 00"),
    "lumbar_up": bytes.fromhex("05 02 00 00 00 40 00"),
    "lumbar_down": bytes.fromhex("05 02 00 00 00 80 00"),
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
    ("when", "literal"),
    [
        (datetime(2026, 12, 6, 23, 59, 58), "07 04 1a 0c 06 00 17 3b 3a"),
        (datetime(2026, 12, 1, 7, 8, 9), "07 04 1a 0c 01 02 07 08 09"),
    ],
)
def test_clock_uses_frozen_calendar_vectors(when, literal):
    assert app.clock_frame(when) == bytes.fromhex(literal)


@pytest.mark.parametrize(
    ("frame", "expected"),
    [
        ("a5 0b 00 00 02 59 03 03 08 00 00 00 00 01 00 00", {
            "under_bed_light_on": True,
            "massage": {"timer_index": 2, "working": True, "mode": 3,
                        "head_intensity": 2, "foot_intensity": 4},
        }),
        ("a5 0b 00 00 07 09 00 00 00 00 00 00 00 02 00 00", {
            "under_bed_light_on": False,
            "massage": {"timer_index": 0, "working": True, "mode": 0,
                        "head_intensity": 0, "foot_intensity": 0},
        }),
        ("a5 b0 00 00 02 58 03 03 08 00 00 00 00 01 00 00", {
            "under_bed_light_on": True,
        }),
        ("a5 0c 00 00 7f 09 06 1e 12 01 00 00 00 00 00 00 00", {
            "alarm": {"repeat_mask": 127, "wake_code": 9, "hour": 6,
                      "minute": 30, "second": 18, "enabled": True},
        }),
        ("a5 0c 00 00 7f 09 06 1e 12 01 00 00 00 00 00 00", {}),
        ("a5 1f 00 00 00 00 00 00 00 00 00 00 00 00 00 00", {}),
    ],
)
def test_status_decodes_frozen_notifications(frame, expected):
    assert app.status_fields(bytes.fromhex(frame)) == expected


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


def test_discovery_offers_the_app_for_proven_receivers():
    p1 = detect_new_bed(_advertisement())
    alternate = detect_new_bed(_advertisement("STAR254202"))
    seating = detect_new_bed(_advertisement("AS_BLE_S"))
    assert const.BED_TYPE_EASY_REST in p1.ambiguous_types
    assert _confident_auto_detect(p1) != const.BED_TYPE_EASY_REST
    assert const.BED_TYPE_EASY_REST in alternate.ambiguous_types
    assert _confident_auto_detect(alternate) != const.BED_TYPE_EASY_REST
    assert const.BED_TYPE_EASY_REST not in (seating.ambiguous_types or ())


@pytest.mark.parametrize(("name", "receiver"), [
    ("sTaR254201", Receiver.CB254202),
    ("STAR254202-extra", Receiver.CB254202),
    ("STAR25100", Receiver.CB25_STAR),
    ("STAR254257", Receiver.J47),
    ("STAR254203", Receiver.F23),
    ("STAR254205", Receiver.F23),
    ("STAR255401", Receiver.F23),
    ("STAR255402", Receiver.KNEADING),
    ("STAR255403", Receiver.KNEADING),
    ("elevate42", Receiver.ELEVATE),
    ("SmartBed7999", Receiver.CB37),
    ("SmartBedA2", Receiver.CB37),
    ("SmartBedD6", Receiver.CB37),
    ("SmartBed7404", Receiver.DOT),
    ("SmartBed7405", Receiver.DOT),
    ("SmartBed7406", Receiver.CB37),
    ("Dot_BLE_00", None),
    ("topskytv0", None),
    ("unclassified", None),
])
def test_alternate_identifiers_and_precedence(name, receiver):
    assert app.identify(name, {0x2A: b"DOT\x00\x00"}) == receiver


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
        pytest.raises(BedNotConnectedError, match="Easy Rest receiver"),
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
        pytest.raises(BedNotConnectedError, match="Easy Rest receiver"),
    ):
        resolve_receiver(hass, ADDRESS, client)
    with (
        patch.object(bluetooth, "async_last_service_info", side_effect=observed),
        pytest.raises(BedNotConnectedError, match="Easy Rest receiver"),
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


async def _connect(controller, coordinator, local_name="SMARTBED0"):
    with patch.object(bluetooth, "async_last_service_info", return_value=_advertisement(local_name)):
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


def _device_info(client, *, manufacturer=b"StAr", version=b"150"):
    software = const.DEVICE_INFO_CHARS["software_revision"]
    maker = const.DEVICE_INFO_CHARS["manufacturer_name"]
    values = {software: version}
    if manufacturer is not None:
        values[maker] = manufacturer
    chars = {uuid: SimpleNamespace(uuid=uuid, properties=["read"]) for uuid in values}
    device_info = SimpleNamespace(uuid=const.DEVICE_INFO_SERVICE_UUID, get_characteristic=chars.get)
    services = {service.uuid: service for service in client.services}
    services[device_info.uuid] = device_info
    client.services.get_service.side_effect = services.get
    client.read_gatt_char.side_effect = lambda char: values[char.uuid]


def _wire(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(("manufacturer", "version", "startup", "move", "flat", "stop"), [
    (b"StAr", b"149", ["5a0b00a5", "5a14074a0c0607173b3aa5"],
     "5a0103103008a5", "5a0103103010a5", "5a010310300fa5"),
    (None, b"150", ["5a14074a0c0607173b3aa5"],
     "05020000004000", "05020800000000", "05020000000000"),
    (b"star ", b"199", ["5a14074a0c0607173b3aa5"],
     "05020000004000", "05020800000000", "05020000000000"),
    (b"", b"200", ["074a0c0607173b3a"],
     "05020000004000", "05020800000000", "05020000000000"),
    (BleakError("manufacturer read rejected"), b"invalid", ["074a0c0607173b3a"],
     "05020000004000", "05020800000000", "05020000000000"),
])
async def test_cb254202_uses_independent_manufacturer_and_version_gates(
    runtime, manufacturer, version, startup, move, flat, stop,
):
    controller, coordinator, client = runtime
    _device_info(client, manufacturer=manufacturer, version=version)
    if isinstance(manufacturer, BleakError):
        client.read_gatt_char.side_effect = [manufacturer, version]
    with virtual_clock(), patch.object(
        dt_util, "now", return_value=datetime(2026, 12, 6, 23, 59, 58),
    ):
        await _connect(controller, coordinator, "STAR254202")
        assert _wire(client) == startup
        await controller.hold_control("lumbar_up", 250)
        await controller.preset_flat()
    assert _wire(client) == [*startup, move, move, stop, flat, flat, flat, stop]
    assert all(not call.kwargs["response"] for call in client.write_gatt_char.await_args_list)


@pytest.mark.parametrize(("name", "startup", "alarm"), [
    ("STAR25100", "074a0c0607173b3a", True),
    ("STAR254203", "5a14074a0c0607173b3aa5", False),
    ("STAR254257", "5a14074a0c0607173b3aa5", False),
    ("STAR255402", "5a14074a0c0607173b3aa5", False),
])
async def test_cb25_alternates_have_the_app_feature_gates(runtime, name, startup, alarm):
    controller, coordinator, client = runtime
    _device_info(client, manufacturer=b"Other")
    with virtual_clock(), patch.object(
        dt_util, "now", return_value=datetime(2026, 12, 6, 23, 59, 58),
    ):
        await _connect(controller, coordinator, name)
        assert controller.supports_clock_sync is alarm
        assert (controller.alarm_capability is not None) is alarm
        assert controller.has_lumbar_support and controller.supports_massage
        assert not controller.supports_memory_programming and not controller.supports_lights
        with pytest.raises(ServiceValidationError):
            await controller.preset_zero_g()
        with pytest.raises(ServiceValidationError):
            await controller.lights_toggle()
        if not alarm:
            with pytest.raises(ServiceValidationError):
                await controller.configure_alarm(AlarmRequest(
                    enabled=False, reference_time=dt_util.now(),
                ))
        await controller.massage_head_up()
        await controller.massage_foot_up()
        await controller.massage_mode_step()
    assert _wire(client) == [
        startup,
        "5a0100000800a5", "05020000000000", "00b0",
        "5a0100000400a5", "05020000000000", "00b0",
        "05021000000000", "05020000000000", "00b0",
    ]


async def test_cb25_rereads_manufacturer_and_ignores_notifications_from_retired_link(runtime):
    controller, coordinator, client = runtime
    _device_info(client, manufacturer=b"star")
    with virtual_clock():
        await _connect(controller, coordinator, "STAR254202")
        sender, old_receive = client.start_notify.await_args.args
        client.write_gatt_char.reset_mock()
        _device_info(client, manufacturer=b"OTHER")
        await _connect(controller, coordinator, "STAR254202")
        old_receive(sender, bytearray.fromhex("a5 0c 00 00 ff 08 06 1e 00 01 00 00 00 00 00 00 00"))
        assert "alarm" not in controller.protocol_diagnostics
        await controller.move_head_up()
    assert _wire(client)[-2:] == ["05020000000100", "05020000000000"]
    assert "5a0b00a5" not in _wire(client)


def test_alternate_motion_and_stop_literals():
    star = (
        "5a0103103000a5", "5a0103103001a5", "5a0103103002a5", "5a0103103003a5",
        "5a010310300ca5", "5a010310300da5", "5a0103103008a5", "5a0103103009a5",
    )
    cb37 = (
        "aa000001010401000000", "aa000001010402000000",
        "aa000001010404000000", "aa000001010408000000",
        "aa000001010404000000", "aa000001010408000000",
        "aa000001010440000000", "aa000001010480000000",
    )
    elevate = (
        "5a0103103040a5", "5a0103103041a5", "5a0103103042a5", "5a0103103043a5",
        "5a0103103044a5", "5a0103103045a5",
    )
    assert tuple(app.movement_frame(Receiver.CB254202, True, key).hex() for key in app.MOVEMENT) == star
    assert tuple(app.movement_frame(Receiver.CB37, False, key).hex() for key in app.MOVEMENT) == cb37
    assert tuple(app.movement_frame(Receiver.ELEVATE, False, key).hex() for key in app.ELEVATE_MOVEMENT) == elevate


@pytest.mark.parametrize(("state", "expected"), [
    ("000000", ["5ab000a5"]),
    ("000121", ["5ae00407020000a5", "5a010310300fa5", "5ab000a5"]),
    ("025921", ["5ae00407030000a5", "5a010310300fa5", "5ab000a5"]),
    ("04b121", ["5ae00407010000a5", "5a010310300fa5", "5ab000a5"]),
    ("070921", ["5a010310306fa5", "5a010310306fa5", "5a010310300fa5", "5ab000a5"]),
])
async def test_cb25_star_timer_depends_on_reported_on_state_and_time(runtime, state, expected):
    controller, coordinator, client = runtime
    _device_info(client)
    with virtual_clock():
        await _connect(controller, coordinator, "STAR254201")
        client.write_gatt_char.reset_mock()
        sender, receive = client.start_notify.await_args.args
        receive(sender, bytearray.fromhex(f"a50b0000{state[:4]}03{state[4:]}") + bytearray(12))
        timer = next(spec for spec in controller.controller_button_specs if spec.key == "easy_rest_massage_timer")
        await timer.press_fn(controller)
    assert _wire(client) == expected


@pytest.mark.parametrize("report_available", [True, False])
async def test_cb25_star_timer_queries_before_sending_without_a_session_report(runtime, report_available):
    controller, coordinator, client = runtime
    _device_info(client)
    with virtual_clock():
        await _connect(controller, coordinator, "STAR254201")
        client.write_gatt_char.reset_mock()
        sender, receive = client.start_notify.await_args.args
        report = bytearray.fromhex("a50b000002590321") + bytearray(12)

        async def write(_char, data, *, response):
            if report_available and data == bytes.fromhex("5ab000a5"):
                receive(sender, report)

        client.write_gatt_char.side_effect = write
        timer = next(spec for spec in controller.controller_button_specs if spec.key == "easy_rest_massage_timer")
        await timer.press_fn(controller)
    assert _wire(client) == ([
        "5ab000a5", "5ae00407030000a5", "5a010310300fa5", "5ab000a5",
    ] if report_available else ["5ab000a5"])


@pytest.mark.parametrize("interruption", ["cancel", "write_error"])
async def test_cb25_massage_stops_after_cancel_or_failed_massage_write(runtime, interruption):
    controller, coordinator, client = runtime
    _device_info(client)
    with virtual_clock():
        await _connect(controller, coordinator, "STAR254201")
        client.write_gatt_char.reset_mock()
        sender, receive = client.start_notify.await_args.args
        receive(sender, bytearray.fromhex("a50b000007090321") + bytearray(12))
        timer = next(spec for spec in controller.controller_button_specs if spec.key == "easy_rest_massage_timer")
        timer_frame = bytes.fromhex("5a010310306fa5")

        async def interrupt(_char, data, *, response):
            if data == timer_frame:
                if interruption == "cancel":
                    coordinator.cancel_command.set()
                elif _wire(client).count(timer_frame.hex()) == 2:
                    raise RuntimeError("massage write interrupted")

        client.write_gatt_char.side_effect = interrupt
        if interruption == "cancel":
            await timer.press_fn(controller)
        else:
            with pytest.raises(RuntimeError, match="massage write interrupted"):
                await timer.press_fn(controller)

    repeats = 1 if interruption == "cancel" else 2
    assert _wire(client) == [*[timer_frame.hex()] * repeats, "5a010310300fa5"]


async def test_cb25_alarm_uses_retained_slot_zero_and_release_uses_position_stop(runtime):
    controller, coordinator, client = runtime
    _device_info(client)
    now = datetime(2026, 12, 6, 23, 59, 58)
    with virtual_clock(), patch.object(dt_util, "now", return_value=now):
        await _connect(controller, coordinator, "STAR254202")
        client.write_gatt_char.reset_mock()
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=6, minute=30, wake_action="memory_1", reference_time=now,
        ))
        sender, receive = client.start_notify.await_args.args
        receive(sender, bytearray.fromhex("a50c00003f080719000100ff0106150000"))
        receive(sender, bytearray.fromhex("a50c00ff010000020101061c0001ff050000000101071d0001"))
        alarm = controller.protocol_diagnostics["alarm"]
        assert alarm == {"repeat_mask": 63, "wake_code": 8, "hour": 7, "minute": 25, "enabled": True}
        assert "advanced_alarms" in controller.protocol_diagnostics
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
        await controller.massage_head_up()
        await controller.massage_foot_up()
        await controller.massage_mode_step()
        await controller.stop_all()
    assert _wire(client) == [
        "5a14074a0c0607173b3aa5", "0705ff05061e0001a5", *["5ac000a5"] * 3,
        "07053f0807190000a5", *["5ac000a5"] * 3,
        "5a0103103066a5", "5a010310300fa5", "5ab000a5",
        "5a0103103068a5", "5a010310300fa5", "5ab000a5",
        "5a0103103058a5", "5a010310300fa5", "5ab000a5", "5a010310300fa5",
    ]


async def test_cb37_sends_one_motion_frame_then_stops_on_release_and_supports_alarm(runtime):
    controller, coordinator, client = runtime
    now = datetime(2026, 12, 6, 23, 59, 58, tzinfo=timezone(-timedelta(hours=3, minutes=30)))
    with virtual_clock(), patch.object(dt_util, "now", return_value=now):
        await _connect(controller, coordinator, "SMARTBED7123")
        assert _wire(client) == [
            "2a000005810901ffff00002225124b", "aa00000301081a0c0607173b3afd",
            "2a0000058200",
        ]
        assert controller.has_lumbar_support and not controller.supports_massage
        assert not controller.supports_memory_presets and not controller.supports_lights
        assert controller.alarm_capability is not None
        await controller.hold_control("head_foot_up", 550)
        await controller.preset_flat()
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=6, minute=30, wake_action="massage", reference_time=now,
        ))
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
        controller.on_disconnect()
        await asyncio.sleep(0)
    assert _wire(client)[3:] == [
        "aa000001010404000000", "aa0000010200", "aa000001030109", "aa0000010200",
        "aa000003020800ff0801061e0000", *["2a000003810100"] * 3,
        "aa00000302080000090000000000", *["2a000003810100"] * 3,
    ]


async def test_cb37_lease_releases_the_one_shot_motion_at_the_latched_ceiling(runtime):
    controller, coordinator, client = runtime
    scheduler = DeviceCommandScheduler("CB37")
    frames = []

    async def perform(context):
        coordinator.cancel_command = context.cancel_event
        await controller.hold_control("head_up", 200)

    with virtual_clock():
        await _connect(controller, coordinator, "SMARTBED7123")
        assert controller.execution.hold == "latched"
        assert controller.execution.hold_ceiling_ms == 10_000
        loop = asyncio.get_running_loop()
        started = loop.time()

        async def record(_char, data, *, response):
            frames.append((round((loop.time() - started) * 1000), data.hex()))

        client.write_gatt_char.side_effect = record
        try:
            await scheduler.execute(CommandIntent(
                perform, kind=CommandKind.HOLD,
                lease=HoldLease(owner="card", generation=1, action="head_up", duration_s=20),
            ))
        finally:
            controller.on_disconnect()
            await asyncio.sleep(0)
    assert frames == [(100, "aa000001010401000000"), (10_100, "aa0000010200")]


@pytest.mark.parametrize("answered", [True, False])
async def test_cb37_configuration_retry_runs_once_only_without_a_reply(runtime, answered):
    controller, coordinator, client = runtime
    with virtual_clock():
        await _connect(controller, coordinator, "SMARTBED7123")
        if answered:
            sender, receive = client.start_notify.await_args.args
            receive(sender, bytearray.fromhex("2a000005810003010b020102020000000000000000"))
        await asyncio.sleep(13)
        controller.on_disconnect()
    assert _wire(client).count("2a000005810901ffff00002225124b") == (1 if answered else 2)


async def test_elevate_motion_without_lumbar_or_nonmotion_controls(runtime):
    controller, coordinator, client = runtime
    with virtual_clock():
        await _connect(controller, coordinator, "ELEVATE-TEST")
        assert not controller.has_lumbar_support and not controller.supports_massage
        assert not controller.supports_clock_sync and not controller.supports_lights
        assert not controller.controller_button_specs and controller.alarm_capability is None
        with pytest.raises(ServiceValidationError):
            await controller.move_lumbar_up()
        await controller.hold_control("head_foot_down", 250)
        await controller.preset_flat()
    assert _wire(client) == [
        "5a0b00a5", "5a0103103045a5", "5a0103103045a5", "5a010310300fa5",
        "5a0103103046a5", "5a010310300fa5",
    ]


def test_cb25_feedback_is_length_checked_and_scoped_to_the_receiver():
    raw = bytes.fromhex("a50b000002593321020258430500390f11223300")
    status = cb25_feedback(Receiver.CB254202, 150, raw)
    assert status["massage"] == {
        "working": True, "timer_index": 2, "mode": 3, "head_intensity": 1, "foot_intensity": 2,
    }
    assert status["rgb_light"] == {"on": True, "color_index": 9, "brightness": 3, "mode": 0, "rgb": (17, 34, 51)}
    assert status["sonic_massage"]["timer"] == 600
    assert set(cb25_feedback(Receiver.CB254202, 150, raw, duplicate_base=True)) == {"sonic_massage"}
    assert cb25_feedback(Receiver.CB254202, 150, raw[:19]) == {}
    motor = bytes.fromhex("a50d0000ff001011121314")
    assert cb25_feedback(Receiver.CB25_STAR, 0, motor)["motor_progress"] == (100, 16, 18, 20, 0, 17)
    assert cb25_feedback(Receiver.CB25_STAR, 0, motor, duplicate_base=True) == {}

    alarms = bytes.fromhex("a5 0c 00 ff 01 00 00 02 01 01 06 1c 00 01 ff 05 00 00 00 01 01 07 1d 00 01")
    assert len(alarms) == 25
    old = cb25_feedback(Receiver.CB254202, 149, alarms)
    new = cb25_feedback(Receiver.CB254202, 150, alarms)
    assert len(old["alarm_slots"]) == 2 and "advanced_alarms" not in old
    assert set(new) == {"advanced_alarms"}
    assert new["advanced_alarms"][0]["wake_duration"] == 1
    assert new["advanced_alarms"][1]["enabled"] is True
    assert cb25_feedback(Receiver.J47, 0, alarms) == {"advanced_alarms": new["advanced_alarms"]}
    assert cb25_feedback(Receiver.F23, 0, alarms[:24]) == {}
    assert cb25_feedback(Receiver.J47, 0, bytes.fromhex("5abc100202a5")) == {"box_model_code": 2}
    kneading = bytes.fromhex("a50f000100ff0203")
    assert cb25_feedback(Receiver.KNEADING, 0, kneading)["kneading"] == {
        "head_active": True, "foot_active": False, "mode": 2, "channel_values": (2, 3),
    }
    assert cb25_feedback(Receiver.KNEADING, 0, kneading[:7]) == {}


def test_cb37_feedback_decodes_the_known_direct_bed_reports():
    assert cb37_feedback(bytes.fromhex("2a000001030102")) == {"memory_confirmed_code": 2}
    assert cb37_feedback(bytes.fromhex("2a000002810101")) == {"massage_on": True}
    assert cb37_feedback(bytes.fromhex("2a0000048106030011223304")) == {
        "rgb_light": {"on": True, "mode": 1, "rgb": (17, 34, 51), "brightness": 4},
    }
    assert cb37_feedback(bytes.fromhex("2a000003810800ff0001061e000000"))["alarm"] == {
        "repeat_mask": 255, "hour": 6, "minute": 30, "enabled": True,
    }
    config = bytes.fromhex("2a000005810003010b020102020000000000000000")
    assert cb37_feedback(config)["configuration_pages"][1]["motor_mask"] == 11
    assert cb37_feedback(config[:19]) == {}
    assert cb37_feedback(b"\x2a\0\0\x05\x82\x0d OKIN-1.2    ") == {"software_version": "OKIN-1.2"}


async def test_status_and_clock_are_explicit_and_use_admitted_link(runtime):
    controller, coordinator, client = runtime
    with virtual_clock(), patch(
        "custom_components.adjustable_bed.beds.easy_rest.dt_util.now",
        return_value=datetime(2026, 12, 6, 23, 59, 58),
    ):
        await _connect(controller, coordinator)
        client.write_gatt_char.assert_not_awaited()
        refresh = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
        assert refresh.diagnostic
        await refresh.press_fn(controller)
        await controller.sync_clock()

    writes = client.write_gatt_char.await_args_list
    assert [call.args[1].hex() for call in writes] == ["00b0", "00c0", "07041a0c0600173b3a"]
    assert all(call.kwargs == {"response": False} for call in writes)
    assert (subscribed := client.start_notify.await_args) is not None
    char, callback = subscribed.args
    report = bytearray.fromhex("a5 b0 00 00 02 58 03 03 08 00 00 00 00 01 00 00")
    callback(char, report)
    assert controller.protocol_diagnostics == {"under_bed_light_on": True}
    controller.on_disconnect()
    callback(char, report)
    assert controller.protocol_diagnostics == {}


async def test_light_massage_and_alarm_use_periodic_writes_and_reported_state(runtime):
    controller, coordinator, client = runtime
    coordinator.handle_controller_state_updates = lambda *updates: coordinator.controller_state.update(
        (update.key, update.value) for update in updates
    )
    with virtual_clock(), patch(
        "custom_components.adjustable_bed.beds.easy_rest.dt_util.now",
        return_value=datetime(2026, 12, 6, 23, 59, 58),
    ):
        await _connect(controller, coordinator)
        await controller.lights_toggle()
        await controller.massage_head_up()
        await controller.massage_foot_up()
        await controller.massage_mode_step()
        timer = next(spec for spec in controller.controller_button_specs if spec.key == "easy_rest_massage_timer")
        await timer.press_fn(controller)
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=6, minute=30, wake_action="massage",
            reference_time=datetime(2026, 12, 6),
        ))

        char, callback = client.start_notify.await_args.args
        callback(char, bytearray.fromhex("a5 0b 00 00 02 59 03 03 08 00 00 00 00 01 00 00"))
        callback(char, bytearray.fromhex("a5 0c 00 00 ff 08 06 1e 00 01 00 00 00 00 00 00 00"))
        assert coordinator.controller_state["under_bed_lights_on"] is True
        assert coordinator.controller_state["massage_timer"] == 20
        assert coordinator.controller_state["massage_head_intensity"] == 2
        assert coordinator.controller_state["easy_rest_alarm_time"] == "06:30"
        assert coordinator.controller_state["easy_rest_alarm_enabled"] is True
        await controller.configure_alarm(AlarmRequest(
            enabled=False, reference_time=datetime(2026, 12, 6),
        ))

    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "05020002000000", "00b0", "05020000000000",
        "05020000080000", "00b0", "05020000040000", "00b0",
        "05021000000000", "00b0", "05020000020000", "00b0",
        "07041a0c0600173b3a", "0705ff08061e000100", "00c0",
        "0705ff08061e000000", "00c0",
    ]


async def test_light_on_refreshes_state_after_reconnect(runtime):
    controller, coordinator, client = runtime
    coordinator.handle_controller_state_updates = lambda *updates: coordinator.controller_state.update(
        (update.key, update.value) for update in updates
    )
    light_report = bytes.fromhex("a5 b0 00 00 00 00 00 00 00 00 00 00 00 01 00 00")
    with virtual_clock():
        await _connect(controller, coordinator)
        sender, receive = client.start_notify.await_args.args
        receive(sender, bytearray(light_report))
        assert coordinator.controller_state["under_bed_lights_on"] is True

        controller.on_disconnect()
        assert coordinator.controller_state["under_bed_lights_on"] is None
        await _connect(controller, coordinator)
        sender, receive = client.start_notify.await_args.args
        is_on = False

        async def write(_characteristic, frame, *, response):
            nonlocal is_on
            if frame == bytes.fromhex("05020002000000"):
                is_on = not is_on
            if frame == bytes.fromhex("00b0"):
                report = bytearray(light_report)
                report[13] = int(is_on)
                receive(sender, report)

        client.write_gatt_char.side_effect = write
        await controller.lights_on()

    assert is_on
    assert coordinator.controller_state["under_bed_lights_on"] is True
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "00b0", "00c0", "05020002000000", "00b0", "05020000000000",
    ]


async def test_presets_share_the_app_key_and_save_stops_at_55_writes(runtime):
    controller, coordinator, client = runtime
    with virtual_clock():
        await _connect(controller, coordinator)
        await controller.preset_memory(1)
        recall = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
        client.write_gatt_char.reset_mock()
        await controller.program_memory(1)
    assert recall == ["05020001000000", "05020000000000"]
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        *["05020001000000"] * 55, "05020000000000",
    ]


@pytest.mark.parametrize("action", ["button", "clock"])
@pytest.mark.parametrize("route", ["standalone", "paired"])
@pytest.mark.parametrize("stop", [False, True])
async def test_public_maintenance_queues_behind_the_hold_and_obeys_stop(hass, action, route, stop):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Easy Rest", const.CONF_BED_TYPE: const.BED_TYPE_EASY_REST,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = coordinator._client = _uart()
    controller = coordinator._controller = EasyRestController(coordinator)
    parent = coordinator
    side = const.SIDE_BOTH
    if route == "paired":
        pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "maintenance"})
        pair_entry.add_to_hass(hass)
        parent = PairedBedCoordinator(
            hass, pair_entry, {const.SIDE_LEFT: coordinator},
            connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT,
        )
        dr.async_get(hass).async_get_or_create(
            config_entry_id=pair_entry.entry_id, identifiers={(const.DOMAIN, parent.pair_id)},
        )
        side = const.SIDE_LEFT
    first = asyncio.Event()
    allow_first = asyncio.Event()
    frames = []

    async def write(_, data, *, response):
        frames.append(data.hex())
        if not first.is_set():
            first.set()
            await allow_first.wait()

    async def maintenance():
        if action == "clock":
            await hass.services.async_call(
                const.DOMAIN, "sync_clock", {"device_id": "selected"}, blocking=True,
            )
        else:
            spec = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
            (runtime,) = entity_runtimes(parent)
            entity = ControllerActionButton(runtime, spec)
            entity.hass = hass
            await entity.async_press()

    targets = [(parent, side)]
    await async_register_services(hass)
    try:
        with (
            virtual_clock(),
            patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=(targets, []),
            ),
            patch(
                "custom_components.adjustable_bed.beds.easy_rest.dt_util.now",
                return_value=datetime(2026, 12, 6, 23, 59, 58),
            ),
        ):
            with patch.object(bluetooth, "async_last_service_info", return_value=_advertisement()):
                await controller.async_discover_capabilities()
            coordinator._position_connection_generation += 1
            await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
            coordinator._link_ready = True
            client.write_gatt_char.side_effect = write
            hold = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "hold_control",
                {"device_id": "selected", "control": "head_up", "duration": 0.55},
                blocking=True,
            ))
            await first.wait()
            pending = asyncio.create_task(maintenance())
            for _ in range(100):
                if pending.done():
                    await pending
                if coordinator.command_scheduler.has_pending:
                    break
                await asyncio.sleep(0)
            assert coordinator.command_scheduler.has_pending
            stopping = None
            if stop:
                if isinstance(parent, PairedBedCoordinator):
                    stopping = asyncio.create_task(parent.async_stop_command(side=side))
                    for _ in range(100):
                        if coordinator.command_scheduler.has_pending_stop:
                            break
                        await asyncio.sleep(0)
                    assert coordinator.command_scheduler.has_pending_stop
                else:
                    stopping = parent.admit_stop_command()
            allow_first.set()
            if stopping is not None:
                await stopping
            await asyncio.gather(hold, pending)
    finally:
        allow_first.set()
        if isinstance(parent, PairedBedCoordinator):
            await parent.async_shutdown()
        else:
            await close(coordinator)

    movement = [FROZEN["head_up"].hex()] * (1 if stop else 5) + [FROZEN["stop"].hex()]
    maintenance_frames = ["00b0", "00c0"] if action == "button" else ["07041a0c0600173b3a"]
    assert frames == movement + ([] if stop else maintenance_frames)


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


@pytest.mark.parametrize("pressed_at", [0.11, 0.15, 0.35, 0.8, "closing"])
@pytest.mark.parametrize("motor_stop", [False, True])
@pytest.mark.parametrize(
    "mode", [const.PAIR_CONNECTION_MODE_CONCURRENT, const.PAIR_CONNECTION_MODE_SEQUENTIAL],
)
async def test_a_recalls_own_release_is_not_the_pairs_stop(hass, mode, motor_stop, pressed_at):
    """Nor does the Stop bind to a link the sequential pair is already closing."""
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Easy Rest", const.CONF_BED_TYPE: const.BED_TYPE_EASY_REST,
    })
    entry.add_to_hass(hass)
    left = AdjustableBedCoordinator(hass, entry)
    pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "easy-rest-test"})
    pair_entry.add_to_hass(hass)
    pair = PairedBedCoordinator(hass, pair_entry, {const.SIDE_LEFT: left}, connection_mode=mode)
    sent, closing = [], asyncio.Event()

    async def close_slowly(*_args):
        closing.set()
        await asyncio.sleep(0.5)

    async def connect(**_kwargs):
        async with left._lock:  # As the real one does, wait for a link that is closing.
            if left.is_connected:
                return True
        client = _uart()
        client.stop_notify.side_effect = close_slowly
        client.write_gatt_char.side_effect = lambda _char, data, **_kw: sent.append(bytes(data))
        left._client, left._link_ready = client, True
        left._position_connection_generation += 1
        controller = left._controller = EasyRestController(left)
        with patch.object(bluetooth, "async_last_service_info", return_value=_advertisement()):
            await controller.async_discover_capabilities()
        await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))
        left.cache_capability_controller()
        return True

    try:
        with virtual_clock(), patch.object(left, "async_ensure_connected", connect):
            await connect()
            recall = asyncio.create_task(
                pair.async_execute_controller_command(lambda c: c.preset_flat(), side=const.SIDE_LEFT)
            )
            if pressed_at != "closing":
                await asyncio.sleep(pressed_at)
            elif mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL:
                await closing.wait()
            else:
                await recall
                disconnecting = asyncio.create_task(left.async_disconnect())
                await closing.wait()
                assert not disconnecting.done()
            if motor_stop:
                await pair.async_stop_motor(
                    lambda c: c.stop_all(), "motor:*", side=const.SIDE_LEFT
                )
            else:
                await pair.async_stop_command(side=const.SIDE_LEFT)
            await asyncio.gather(recall, return_exceptions=True)
        keys = [frame for frame in sent if frame in (FROZEN["flat"], FROZEN["head_up"], FROZEN["stop"])]
        assert FROZEN["flat"] in keys
        assert keys[-2:] == [FROZEN["head_up"], FROZEN["stop"]]
    finally:
        await pair.async_shutdown()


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
