"""Set up each SmartOffice route and exercise Home Assistant's real controls."""

from __future__ import annotations

import asyncio
import struct
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import bleak_retry_connector
import pytest
from aioesphomeapi.core import BluetoothGATTAPIError
from aioesphomeapi.model import BluetoothGATTError, BluetoothGATTServices
from bleak import BleakScanner
from bleak.backends.bluezdbus.manager import BlueZManager, Message, Variant
from bleak.backends.bluezdbus.scanner import BleakScannerBlueZDBus
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient, ESPHomeClientData
from dbus_fast import MessageType
from habluetooth import BluetoothManager, BluetoothScanningMode, HaScanner
from habluetooth.base_scanner import BaseHaRemoteScanner
from habluetooth.central_manager import CentralBluetoothManager
from habluetooth.channels.bluez import BluetoothMGMTProtocol
from habluetooth.models import HaBluetoothConnector
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import api as bluetooth_api
from homeassistant.components.bluetooth.const import DATA_MANAGER
from homeassistant.config_entries import SOURCE_BLUETOOTH, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.smartoffice_discovery import observe_receiver
from custom_components.adjustable_bed.bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    advertisement_time_marker,
)
from custom_components.adjustable_bed.codec import (
    okin_cb37,
    okin_dotbase,
    smartoffice_desk,
    smartoffice_tv,
)
from custom_components.adjustable_bed.command_scheduler import current_command_context
from custom_components.adjustable_bed.const import (
    CONF_BLE_DEVICE_NAME,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
)
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.pairing_candidates import active_pairing_candidates
from custom_components.adjustable_bed.profiles import smartoffice as app
from scripts.wire_beds import Route
from scripts.wire_beds.smartoffice import SmartOffice, build
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.fake_mattress import ADDRESS, Setup
from tests.form_helpers import complete, form_answers, select_options
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate
from tests.test_setup_routes import ADDRESS as TYPED_ADDRESS
from tests.test_setup_routes import _typed

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")


@pytest.fixture(autouse=True)
def no_host_bluez_bus(monkeypatch):
    def unavailable(**kwargs):
        raise OSError("Synthetic Bluetooth test has no system bus")

    monkeypatch.setattr("custom_components.adjustable_bed.beds.smartoffice_bluez.MessageBus", unavailable)


_OFFICE = (
    ("dot_desk", "BLE#100", ("height",)),
    ("desk_bt", "Desk_BT_100", ("height",)),
    ("topsky", "TOPSKYTV100", ("tilt", "rotation")),
    ("topsky_73p", "TopSky-73P100", ("tilt",)),
    ("dot_tv", "DotTV100", ("tilt", "rotation")),
)
_TV_CALIBRATE = "aea70418001cbcb7"
_TV_CALIBRATION_STOP = "aea70419001dbcb7"
_TV_RECALL = "aea70417001bbcb7"
_TV_STOP = "aea704400044bcb7"
_CB24_MANUFACTURER_AD = bytes.fromhex("0dff5900444f5400ff444f540004")
_DEVICE_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_REVISION = "00002a28-0000-1000-8000-00805f9b34fb"
_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
_MOVEMENT = {
    "height": ("0000aa1010000055", "0000aa1020000055", ["0000aa1040000055"]),
    "tilt": ("aea704100014bcb7", "aea704110015bcb7", ["aea704400044bcb7"] * 3),
    "rotation": ("aea704130017bcb7", "aea704120016bcb7", ["aea704400044bcb7"] * 3),
}
_SHARED = [
    ("SMARTBED0", "cb24"),
    ("sMaRtBeD94", "cb37"),
    ("SMARTBEDb600", "cb37"),
    ("STAR254202", "cb25"),
    ("STAR254201", "cb25"),
    ("STAR25100", "cb25"),
    ("STAR254205", "f23"),
    ("STAR255401", "f23"),
    ("STAR254203", "f23"),
    ("STAR254257", "f23"),
    ("STAR255402", "f23"),
    ("STAR255403", "f23"),
    ("elevate0", "elevate"),
    ("as_ble0", "dotbase"),
    ("FLX_AUDIO0", "dotbase"),
    ("FLX_RUSH0", "dotbase"),
    ("KuKa0", "dotbase"),
    ("SOFA-OKIN0", "dotbase"),
    ("yoga0", "dotbase"),
    ("YOGA_50", "dotbase"),
    ("Dot_BLE_000", "notify_only"),
    ("DOT_BLE_010", "notify_only"),
    ("DOT_BLE_020", "notify_only"),
    ("DOT_BLE_030", "notify_only"),
    ("palliser0", "notify_only"),
]


def _name(info, name, address=ADDRESS):
    info.name = name
    info.raw = bytes((len(name) + 1, 9)) + name.encode("ascii")
    info.advertisement = AdvertisementData(name, {}, {}, [], None, -60, (object(),))
    info.manufacturer_data = {}
    info.rssi = -60
    info.time = advertisement_time_marker()
    info.device.name = name
    info.address = info.device.address = address
    return info


@pytest.fixture
def remote_scanners(hass, monkeypatch):
    manager = BluetoothManager(bluetooth_adapters=MagicMock())
    monkeypatch.setattr(CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for api in (
        "async_current_scanners",
        "async_last_service_info",
        "async_scanner_by_source",
        "async_scanner_devices_by_address",
        "async_register_advertisement_callback",
    ):
        monkeypatch.setattr(bluetooth, api, getattr(bluetooth_api, api))
    stronger = BaseHaRemoteScanner("stronger", "stronger", connectable=True)
    connected = BaseHaRemoteScanner("connected", "connected", connectable=True)
    unregister = [manager.async_register_scanner(scanner) for scanner in (stronger, connected)]
    try:
        yield stronger, connected
    finally:
        for remove in reversed(unregister):
            remove()


def _advertise(scanner, name, extra=b"", *, address=ADDRESS, age=0, name_type=0x09):
    raw = bytes((len(name) + 1, name_type)) + name.encode("ascii") + extra
    scanner._async_on_raw_advertisement(
        address, -35 if scanner.source == "stronger" else -56, raw, {"address_type": 0},
        advertisement_time_marker() - age,
    )


def _advertise_decoded(scanner, name=None, manufacturer=None, *, address=ADDRESS, rssi=-56):
    scanner._async_on_advertisement(
        address, rssi, name, [], {}, manufacturer or {}, None, {"address_type": 0}, advertisement_time_marker(),
    )


def _shared_bed(hass, client, peer, scenario, target=ADDRESS):
    return Setup(
        hass, client, SmartOffice("shared", *app.UART_GATT[1:], peer, b"StAr"),
        f"smartoffice:shared:{scenario}",
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "shared", CONF_BLE_DEVICE_NAME: target},
    )


@pytest.mark.parametrize(("variant", "name", "axes"), _OFFICE)
async def test_direct_discovery_and_setup(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    variant,
    name,
    axes,
):
    info = _name(mock_bluetooth_service_info, name)
    if variant == "topsky_73p":
        info.raw = bytes.fromhex("0708546f70536b79")  # Short local name "TopSky"
    found = detect_bed_type_detailed(info)
    assert (found.bed_type, found.variant) == ("smartoffice", variant)
    result = await hass.config_entries.flow.async_init(
        "adjustable_bed",
        context={"source": SOURCE_BLUETOOTH},
        data=info,
    )
    assert result["step_id"] == "bluetooth_confirm"
    assert form_answers(result, 0)["bed_type"] == f"smartoffice:{variant}"
    assert "smartoffice:shared" not in select_options(result, "bed_type")
    sid = "smartoffice" if variant == "dot_desk" else f"smartoffice:{variant}"
    if variant == "topsky_73p":
        # Discovery can suggest a model from the merged name, but setup uses the packet.
        info.raw = bytes((len(name) + 1, 9)) + name.encode("ascii")
    result = await _finish_probe(hass, result, mock_bleak_client, info, sid)
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PROTOCOL_VARIANT] == variant
    assert result["data"]["motor_count"] == len(axes)


async def _finish_probe(hass, result, client, info, layout_id, answers=None, *, source="hci0"):
    client.address = info.address
    client.services = FakeServices(case(layout_id)[1])

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    with (
        _patch_gate(source, -55),
        patch(
            "custom_components.adjustable_bed.config_flow.bluetooth.async_last_service_info",
            return_value=info,
        ),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await complete(hass, result, answers)
        result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    client.disconnect.assert_awaited()
    return result


async def _office_setup(hass, client, variant, name):
    sid = "smartoffice" if variant == "dot_desk" else f"smartoffice:{variant}"
    scenario, layout = case(sid)
    recipe = build(Route("smartoffice", variant, sid, layout, scenario.entry_data))
    assert recipe is not None
    # The common Bluetooth fixture keeps this scan record through reloads and reconnects.
    assert isinstance(bluetooth.async_last_service_info, MagicMock)
    bluetooth.async_last_service_info.return_value = _name(MagicMock(), name)
    setup = Setup(
        hass,
        client,
        recipe.bed,
        sid,
        {
            "bed_type": "smartoffice",
            CONF_PROTOCOL_VARIANT: variant,
            CONF_BLE_DEVICE_NAME: name,
        },
    )
    return await setup.start()


async def _button_entity(setup, key):
    unique_id = setup.coordinator.entity_unique_id(key)
    row = next(row for row in setup.rows() if row.unique_id == unique_id)
    if row.disabled:
        er.async_get(setup.hass).async_update_entity(row.entity_id, disabled_by=None)
        assert await setup.hass.config_entries.async_reload(setup.entry.entry_id)
        await setup.hass.async_block_till_done()
    return row.entity_id


async def _press(setup, key, *, confirmed=False):
    data = {"entity_id": await _button_entity(setup, key)}
    if confirmed:
        data["confirmed"] = True
    setup.client.write_gatt_char.reset_mock()
    await setup.hass.services.async_call(
        "adjustable_bed" if confirmed else "button",
        "press_confirmed" if confirmed else "press",
        data,
        blocking=True,
    )
    return setup.writes


@pytest.mark.parametrize(("variant", "name", "axes"), _OFFICE)
async def test_loaded_office_entities_send_proven_sequences(
    hass,
    mock_bleak_client,
    variant,
    name,
    axes,
):
    bed = await _office_setup(hass, mock_bleak_client, variant, name)
    desk = axes == ("height",)
    assert {key for key in bed.keys("cover") if key and key.startswith("smartoffice_")} == {
        f"smartoffice_{axis}" for axis in axes
    }
    assert bed.writes == (["0000aa1000000055"] * 2 if variant == "desk_bt" else [])
    if desk:
        assert float(bed.state("sensor", "desk_height").state) == 100
    if not desk:
        bed.notify(app.UART_GATT[2], bytes.fromhex("aea7ff0000000100a5"))
        await hass.async_block_till_done()
        assert bed.state("cover", "smartoffice_tilt").state == "closing"
        if "rotation" in axes:
            assert bed.state("cover", "smartoffice_rotation").state == "opening"
    for axis in axes:
        up, down, stop = _MOVEMENT[axis]
        for service, command in (("open_cover", up), ("close_cover", down)):
            frames = await bed.call("cover", service, f"smartoffice_{axis}")
            assert len(frames) > len(stop)
            assert frames[: -len(stop)] == [command] * (len(frames) - len(stop))
            assert frames[-len(stop) :] == stop
        assert await bed.call("cover", "stop_cover", f"smartoffice_{axis}") == stop
    if desk:
        assert float(bed.state("sensor", "desk_height").state) == bed.bed.height
        for slot in (1, 2, 3):
            assert await _press(bed, f"preset_memory_{slot}") == [f"0000aa103{slot}000055"]
            assert await bed.action("save_preset", preset=slot) == [f"0000aa106{slot}000055"]
        assert await bed.call(
            "select", "select_option", "smartoffice_desk_unit", option="inch"
        ) == ["0000aa1082000055"]
        assert bed.state("select", "smartoffice_desk_unit").state == "inch"
        assert await bed.call("select", "select_option", "smartoffice_desk_unit", option="cm") == [
            "0000aa1081000055"
        ]
        with pytest.raises(ServiceValidationError):
            await _press(bed, "smartoffice_desk_reset")
        assert bed.writes == []
        assert await _press(bed, "smartoffice_desk_reset", confirmed=True) == ["0000aa1050000055"]
        return

    assert not any(key == "preset_memory_2" for key in bed.keys("button"))
    assert (
        await _press(bed, "preset_memory_1") == ["aea70417001bbcb7"] * 2 + ["aea704400044bcb7"] * 2
    )
    with pytest.raises(ServiceValidationError):
        await bed.action("save_preset", preset=1)
    assert bed.writes == []
    assert (
        await bed.action("save_preset", preset=1, confirmed=True)
        == ["aea70416001abcb7"] * 2 + ["aea704400044bcb7"] * 2
    )
    assert (
        sum(
            row.unique_id == bed.coordinator.entity_unique_id("program_memory_1")
            for row in bed.rows()
        )
        == 1
    )
    with pytest.raises(ServiceValidationError):
        await _press(bed, "program_memory_1")
    assert bed.writes == []
    assert await _press(bed, "program_memory_1", confirmed=True) == (
        ["aea70416001abcb7"] * 2 + ["aea704400044bcb7"] * 2
    )
    for key in ("smartoffice_home", "smartoffice_calibrate"):
        with pytest.raises(ServiceValidationError):
            await _press(bed, key)
        assert bed.writes == []
    assert (
        await _press(bed, "smartoffice_home", confirmed=True)
        == ["aea704400044bcb7"] * 2 + ["aea70419001dbcb7"] * 2
    )
    assert await _press(bed, "smartoffice_calibrate", confirmed=True) == [
        "aea70418001cbcb7"
    ] * 3 + ["aea70419001dbcb7"]
    assert (
        await _press(bed, "smartoffice_toggle_mode")
        == ["aea704140018bcb7"] * 6 + ["aea704400044bcb7"] * 2
    )
    assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "auto"


@pytest.mark.parametrize(("name", "peer"), _SHARED)
async def test_exact_local_name_reaches_only_its_shared_startup(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    monkeypatch,
    name,
    peer,
):
    assert app.shared_setup(name, {}) == peer
    info = _name(mock_bluetooth_service_info, name)
    monkeypatch.setattr(
        "homeassistant.components.bluetooth.async_last_service_info",
        lambda *_args, **_kwargs: info,
    )
    sid = {
        "cb24": "smartbed0",
        "cb25": "star254202",
        "f23": "star254205",
        "cb37": "smartbed7123",
        "elevate": "elevate100",
        "dotbase": "as_ble100",
        "notify_only": "palliser100",
    }[peer]
    scenario = f"smartoffice:shared:{sid}"
    receiver = SmartOffice("shared", app.UART_GATT[1], app.UART_GATT[2], peer, b"STAR")
    bed = await Setup(
        hass,
        mock_bleak_client,
        receiver,
        scenario,
        {
            "bed_type": "smartoffice",
            CONF_PROTOCOL_VARIANT: "shared",
            CONF_BLE_DEVICE_NAME: ADDRESS if name == "STAR255403" else name,
        },
    ).start()
    assert not bed.keys("cover")
    assert mock_bleak_client.start_notify.await_count == 1
    if peer in ("cb25", "f23", "elevate"):
        assert bed.writes[0] == "5a0b00a5"
        assert len(bed.writes) == (2 if peer == "f23" else 1)
        assert len(mock_bleak_client.read_gatt_char.await_args_list) == (
            1 if peer == "elevate" else 2
        )
        if peer == "f23":
            assert (await bed.action("sync_clock"))[0].startswith("5a1407")
    elif peer == "cb37":
        await asyncio.sleep(0.25)
        assert bed.writes[0] == "2a000005810901ffff00002225124b"
        assert bed.writes[1].startswith("aa0000030108")
        assert bed.writes[2:] == [
            "2a0000058200",
            "2a000005810902ffff00002225124b",
            "2a000005810904ffff00002225124b",
        ]
        mock_bleak_client.write_gatt_char.reset_mock()
        bed.notify(app.UART_GATT[2], bytes.fromhex("2a00000581030601000000000000000000000000"))
        await asyncio.sleep(0.15)
        assert bed.writes == []
        assert (await bed.action("sync_clock"))[0].startswith("aa0000030108")
    elif peer == "dotbase":
        assert bed.writes == ["a55a290100011603"]
    else:
        assert bed.writes == []


@pytest.mark.parametrize(
    ("name", "scenario", "manufacturer_ad"),
    (
        ("STAR254205", "smartoffice:shared:star254205", b""),
        ("SMARTBEDx", "smartoffice:shared:smartbed0", _CB24_MANUFACTURER_AD),
    ),
)
async def test_shared_setup_asks_for_exact_ble_target(
    hass, mock_bleak_client, mock_bluetooth_service_info, name, scenario, manufacturer_ad
):
    result = await _typed(hass, "smartoffice:shared")
    assert result["step_id"] == "finish_settings"
    info = _name(mock_bluetooth_service_info, name, TYPED_ADDRESS)
    info.raw = bytes((len(name) + 1, 9)) + name.encode("ascii") + manufacturer_ad
    result = await _finish_probe(
        hass,
        result,
        mock_bleak_client,
        info,
        scenario,
        {"finish_settings": {CONF_BLE_DEVICE_NAME: name}},
    )
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_BLE_DEVICE_NAME] == name
    assert result["data"][CONF_PROTOCOL_VARIANT] == "shared"


@pytest.mark.parametrize(
    "name", ("SLEEPSTAR", "SLEEPBT", "CON_NET_BT", "OKIN00", "SMARTBED7404", "unknown")
)
def test_excluded_or_unmatched_names_do_not_create_a_smartoffice_writer(name):
    assert app.office_model(name) is None
    assert app.shared_setup(name, {}) is None


def test_frozen_codec_boundaries():
    assert smartoffice_tv.frame(0xFD, b"\x07").hex() == "aea704fd0701bcb7"
    assert smartoffice_tv.frame(0x1A).hex() == "aea7041a001ebcb7"
    assert smartoffice_tv.frame(0x1C).hex() == "aea7041c0020bcb7"
    assert okin_dotbase.QUERY_VERSION.hex() == "a55a290100011603"
    clock = datetime(2026, 12, 29, 13, 14, 15, tzinfo=timezone(timedelta(hours=-5, minutes=-30)))
    assert app.clock_frame(app.SharedSetup.CB37, clock).hex() == "aa00000301081a0c1d020d0e0ffb"
    assert (
        app.clock_frame(
            app.SharedSetup.CB37, clock.replace(tzinfo=timezone(timedelta(hours=1)))
        ).hex()
        == "aa00000301081a0c1d020d0e0f01"
    )
    assert app.clock_frame(app.SharedSetup.F23, clock).hex() == "5a14074a0c1d020d0e0fa5"
    assert okin_cb37.configuration_notice(
        bytes.fromhex("2a00000581030601000000000000000000000000")
    ) == (1, 6)


def test_desk_notices_are_independently_debounced():
    parser = smartoffice_desk.DeskParser()
    assert parser.feed(bytes.fromhex("aa0a010203"), 1) == smartoffice_desk.DeskNotice(
        123, "cm", "normal"
    )
    assert parser.feed(bytes.fromhex("aa0a04150255"), 1) == smartoffice_desk.DeskNotice(
        45.2, "inch", "normal"
    )
    for tag, status in (
        (0x0E, "duty_cycle_timeout"),
        (0x1E, "temperature_high"),
        (0x2E, "overweight"),
        (0x3E, "short_circuit"),
        *((0xE0 + n, f"error_{n}") for n in range(1, 10)),
    ):
        packet = bytes((0xAA, tag))
        assert parser.feed(packet, 2) == smartoffice_desk.DeskNotice(status=status)
        assert parser.feed(packet, 2.1) is None
    assert parser.feed(bytes.fromhex("aa0a0102"), 3) == smartoffice_desk.DeskNotice()
    assert parser.feed(bytes.fromhex("aa7f"), 3) == smartoffice_desk.DeskNotice()


def test_tv_early_reports_do_not_rearm_the_cache():
    parser = smartoffice_tv.TvParser()
    normal = bytes.fromhex("aea700ff00020201a5")
    assert parser.feed(normal, 0) == smartoffice_tv.TvNotice("normal", "stopped", "stopped", "auto")
    assert parser.feed(b"\xae", 0.3) is None
    assert parser.feed(bytes.fromhex("aea700ff000202"), 0.5) == smartoffice_tv.TvNotice(
        "normal", "stopped", "stopped", None
    )
    assert parser.feed(bytes.fromhex("aea700ff04020201"), 0.8) == smartoffice_tv.TvNotice(
        "overload", "stopped", "stopped", "auto"
    )
    assert parser.feed(normal, 1.199) is None
    assert parser.feed(normal, 1.2) is not None


@pytest.mark.parametrize(
    ("notification", "status"),
    (
        ("aea700ff000202", "normal"),
        ("aea700ff02020201", "normal"),
        ("aea700ff030202", "motor_disconnected"),
        ("aea700ff04020201", "overload"),
    ),
)
async def test_calibration_exit_through_a_short_notification(
    hass,
    mock_bleak_client,
    notification,
    status,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TOPSKYTV100")
    original = mock_bleak_client.write_gatt_char.side_effect

    async def write(char, data, **kwargs):
        await original(char, data, **kwargs)
        if data.hex() == "aea70418001cbcb7" and bed.bed.calibration_writes == 2:
            bed.notify(app.UART_GATT[2], bytes.fromhex(notification))

    mock_bleak_client.write_gatt_char.side_effect = write
    if status == "normal":
        assert await _press(bed, "smartoffice_calibrate", confirmed=True) == [
            "aea70418001cbcb7",
            "aea70418001cbcb7",
            "aea70419001dbcb7",
        ]
    else:
        with pytest.raises(ServiceValidationError, match="fault during calibration"):
            await _press(bed, "smartoffice_calibrate", confirmed=True)
        assert bed.writes == ["aea70418001cbcb7"] * 2
    assert bed.coordinator.controller_state["smartoffice_tv_status"] == status
    if len(bytes.fromhex(notification)) == 8:
        # The STOP can publish a newer mode report on the successful exit.
        expected = "manual" if status == "normal" else "auto"
        assert bed.coordinator.controller_state["smartoffice_tv_mode"] == expected


async def test_stopping_calibration_sends_only_its_own_release(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "dot_tv", "DotTV100")
    original = mock_bleak_client.write_gatt_char.side_effect
    started = asyncio.Event()

    async def write(char, data, **kwargs):
        await original(char, data, **kwargs)
        if data.hex() == "aea70418001cbcb7":
            started.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    task = asyncio.create_task(_press(bed, "smartoffice_calibrate", confirmed=True))
    await asyncio.wait_for(started.wait(), 2)
    device = next(row.device_id for row in bed.rows() if row.device_id)
    await hass.services.async_call(
        "adjustable_bed", "stop_all", {"device_id": device}, blocking=True
    )
    await asyncio.gather(task, return_exceptions=True)
    assert bed.writes == ["aea70418001cbcb7", "aea70419001dbcb7"]


@pytest.mark.parametrize(
    ("variant", "advertisement", "target"),
    (
        ("shared", "SLEEPSTAR", "SLEEPSTAR"),
        ("shared", "STAR254205", "STAR254257"),
        ("shared", "STAR254202", "STAR254202"),
        ("shared", "STAR254205", "STAR254205"),
        ("shared", "ELEVATE100", "ELEVATE100"),
        ("topsky", "Desk_BT_100", "Desk_BT_100"),
        ("topsky", None, "TopSkyTV100"),
        ("topsky", "", "TopSkyTV100"),
    ),
)
async def test_mismatched_or_excluded_target_creates_no_writer(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    monkeypatch,
    variant,
    advertisement,
    target,
):
    info = None if advertisement is None else _name(mock_bluetooth_service_info, advertisement)
    monkeypatch.setattr(
        "homeassistant.components.bluetooth.async_last_service_info",
        lambda *_args, **_kwargs: info,
    )
    bed = Setup(
        hass,
        mock_bleak_client,
        SmartOffice(variant, *app.UART_GATT[1:], "", b""),
        "smartoffice:topsky",
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: variant, CONF_BLE_DEVICE_NAME: target},
    )
    bed.entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(bed.entry.entry_id)
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


def test_wire_clocks_cover_both_instants() -> None:
    from scripts import wire_store

    scenarios = wire_store.load(family="smartoffice")["scenarios"]
    clocks = {
        "smartbed7123": ("aa00000301081a01020503040500", "aa00000301081a07100402133805"),
        **dict.fromkeys(
            ("star254205", "star254257", "star255402"),
            ("5a14074a010205030405a5", "5a14074a071004021338a5"),
        ),
    }
    for peer, (first, second) in clocks.items():
        case = scenarios[f"smartoffice:shared:{peer}"]
        assert case["commands"]["sync_clock"]["writes"][0][3] == first
        assert case["info"]["second"]["commands"]["sync_clock"]["writes"][0][3] == second


@pytest.mark.parametrize(
    ("variant", "name", "layout", "target", "local"),
    (
        ("dot_desk", "BLE#100", "smartoffice:desk_bt", "BLE#100", None),
        ("topsky", "Desk_BT_100", "smartoffice:topsky", "Desk_BT_100", None),
        ("topsky", "", "smartoffice:topsky", "TopSkyTV100", None),
        ("shared", "STAR254205", "smartoffice:shared:star254205", "STAR254257", None),
        ("shared", "STAR254205", "smartoffice:shared:star254205", "star254205", None),
        ("shared", "STAR254205", "smartoffice:shared:smartbed7123", "STAR254205", "SMARTBED7123"),
        ("shared", "STAR254205", "smartoffice:topsky", "STAR254205", None),
    ),
)
async def test_setup_probe_prevents_saving_an_incompatible_receiver(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    variant,
    name,
    layout,
    target,
    local,
):
    result = await _typed(hass, f"smartoffice:{variant}")
    info = _name(mock_bluetooth_service_info, name, TYPED_ADDRESS)
    if local:
        info.raw = bytes((len(local) + 1, 9)) + local.encode("ascii")
    verify = await _finish_probe(
        hass,
        result,
        mock_bleak_client,
        info,
        layout,
        {"finish_settings": {CONF_BLE_DEVICE_NAME: target}},
    )
    assert (
        "lacks the Bluetooth characteristics it requires" in verify["description_placeholders"]["capabilities"]
    )
    action = verify["data_schema"].schema["action"]
    assert set(action.config["options"]) == {"retry", "change_app"}
    with pytest.raises(InvalidData, match="action"):
        await hass.config_entries.flow.async_configure(verify["flow_id"], {"action": "finish"})
    corrected = await hass.config_entries.flow.async_configure(
        verify["flow_id"], {"action": "change_app"}
    )
    assert corrected["step_id"] == "select_app"
    assert not hass.config_entries.async_entries("adjustable_bed")
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()


@pytest.mark.parametrize(
    ("peer", "name", "scenario"),
    (
        ("cb25", "STAR254202", "star254202"),
        ("f23", "STAR254205", "star254205"),
        ("elevate", "ELEVATE100", "elevate100"),
    ),
)
async def test_pending_revision_read_does_not_overlap_esphome_startup(
    hass, mock_bleak_client, remote_scanners, peer, name, scenario
):
    _, scanner = remote_scanners
    _advertise(scanner, name)
    client = mock_bleak_client
    bed = _shared_bed(hass, client, peer, scenario)
    device = BLEDevice(ADDRESS, name, {"source": scanner.source, "address_type": 0})
    api = MagicMock()
    proxy_info = MagicMock()
    proxy_info.bluetooth_proxy_feature_flags_compat.return_value = 0
    backend = ESPHomeClient(
        device, client_data=ESPHomeClientData(MagicMock(), api, proxy_info, MagicMock(), "test", None)
    )
    backend._is_connected = True
    client._backend = backend
    client._connected_scanner = scanner
    revision_started = asyncio.Event()
    revision_cancelled = asyncio.Event()
    info_service = client.services.get_service(_DEVICE_INFO)
    revision = info_service.get_characteristic(_REVISION).handle
    manufacturer = info_service.get_characteristic(_MANUFACTURER).handle

    def reject_busy(address, handle):
        if revision_started.is_set():
            raise BluetoothGATTAPIError(
                BluetoothGATTError.from_dict({"address": address, "handle": handle, "error": 132})
            )

    async def read(address, handle, *_args):
        if handle == revision:
            revision_started.set()
            try:
                await asyncio.Future()
            finally:
                revision_cancelled.set()
        assert handle == manufacturer and peer != "elevate"
        reject_busy(address, handle)
        return bytearray(b"StAr")

    async def start_notify(address, handle, _callback, _timeout):
        reject_busy(address, handle)
        return AsyncMock(), MagicMock()

    async def write(address, handle, _data, response):
        reject_busy(address, handle)
        assert response is False

    api.bluetooth_gatt_read = read
    api.bluetooth_gatt_start_notify = start_notify
    api.bluetooth_gatt_write = write
    client.read_gatt_char.side_effect = backend.read_gatt_char
    client.start_notify.side_effect = backend.start_notify
    client.stop_notify.side_effect = backend.stop_notify
    client.write_gatt_char.side_effect = backend.write_gatt_char
    await asyncio.wait_for(bed.start(), 2)
    assert bed.writes[0] == "5a0b00a5"
    assert len(bed.writes) == (2 if peer == "f23" else 1)
    if peer == "f23":
        assert bed.writes[1].startswith("5a1407")
    assert revision_started.is_set()
    assert not revision_cancelled.is_set()
    assert await asyncio.wait_for(bed.coordinator.async_disconnect(), 1)
    await asyncio.wait_for(revision_cancelled.wait(), 2)


@pytest.mark.parametrize(
    ("packet_marker", "cached_marker", "accepted"),
    ((True, False, True), (False, True, False)),
)
async def test_cb24_selection_uses_the_current_packet_manufacturer_data(
    hass, mock_bleak_client, mock_bluetooth_service_info, packet_marker, cached_marker, accepted
):
    name = b"SMARTBEDx"
    info = _name(mock_bluetooth_service_info, name.decode())
    info.raw = bytes((len(name) + 1, 9)) + name
    if packet_marker:
        info.raw += _CB24_MANUFACTURER_AD
    if cached_marker:
        info.manufacturer_data = {0x59: bytes.fromhex("506164444f540004")}
    assert isinstance(bluetooth.async_last_service_info, MagicMock)
    bluetooth.async_last_service_info.return_value = info
    bed = Setup(
        hass,
        mock_bleak_client,
        SmartOffice("shared", *app.UART_GATT[1:], "cb24", b""),
        "smartoffice:shared:smartbed0",
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "shared", CONF_BLE_DEVICE_NAME: ADDRESS},
    )
    bed.entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
    assert mock_bleak_client.start_notify.await_count == int(accepted)
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_cb24_cannot_use_decoded_service_info_without_a_scanner_baseline(
    hass, mock_bleak_client, mock_bluetooth_service_info,
):
    info = _name(mock_bluetooth_service_info, "SMARTBEDx")
    info.raw = None
    info.advertisement = info.advertisement._replace(manufacturer_data={0x59: b"DOT\x00\x04"})
    bluetooth.async_last_service_info.return_value = info
    bed = _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0", "SMARTBEDx")
    bed.entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(bed.entry.entry_id)
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("observation", "accepted"),
    (("same", True), ("other", False), ("stale", False), ("contradictory", False)),
)
@pytest.mark.parametrize("target", ("SMARTBEDx", ADDRESS))
async def test_cb24_split_packet_requires_fresh_proof_from_connected_proxy(
    hass, mock_bleak_client, remote_scanners, monkeypatch, observation, target, accepted
):
    stronger, connected = remote_scanners
    name = "SMARTBEDx"
    _advertise(stronger, name, _CB24_MANUFACTURER_AD, age=1)
    if observation == "stale":
        _advertise(connected, name, _CB24_MANUFACTURER_AD, age=100)
    _advertise(connected, name)
    assert bluetooth.async_last_service_info(hass, ADDRESS, connectable=True).source == stronger.source
    mock_bleak_client._connected_scanner = connected
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.05
    )

    def register(hass, callback, address):
        cancel = bluetooth_api.async_register_advertisement_callback(hass, callback, address)

        def split_packet():
            if observation == "stale":
                return
            scanner = stronger if observation == "other" else connected
            _advertise(scanner, "", _CB24_MANUFACTURER_AD)
            if observation == "contradictory":
                _advertise(scanner, name, bytes.fromhex("04ff590001"))
            _advertise(scanner, name)

        hass.loop.call_soon(split_packet)
        return cancel

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    bed = _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0", target)
    bed.entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
    assert mock_bleak_client.start_notify.await_count == int(accepted)
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("target", (ADDRESS, "STAR254205"))
async def test_shared_setup_cannot_use_another_proxys_receiver_name(
    hass, mock_bleak_client, remote_scanners, target,
):
    stronger, connected = remote_scanners
    _advertise(stronger, "STAR254205", age=1)
    _advertise(connected, "Palliser7")
    mock_bleak_client._connected_scanner = connected
    bed = _shared_bed(hass, mock_bleak_client, "notify_only", "star254205", target)
    bed.entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(bed.entry.entry_id) is (target == ADDRESS)
    assert mock_bleak_client.start_notify.await_count == int(target == ADDRESS)
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("target", (ADDRESS, "STAR254205"))
async def test_shared_receiver_rejects_a_name_injected_into_unnamed_proxy_records(
    hass, mock_bleak_client, remote_scanners, target,
):
    stronger, connected = remote_scanners
    _advertise(stronger, "STAR254205", age=1)
    for _ in range(2):
        connected._async_on_advertisement(
            ADDRESS, -56, None, [], {}, {}, None, {}, advertisement_time_marker()
        )
    device, advertisement = connected.get_discovered_device_advertisement_data(ADDRESS)
    assert device.name == advertisement.local_name == "STAR254205"
    mock_bleak_client._connected_scanner = connected
    bed = _shared_bed(hass, mock_bleak_client, "f23", "star254205", target)
    bed.entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(bed.entry.entry_id)
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("age", "peer", "name", "marker"),
    ((0, "notify_only", "Palliser7", False), (100, "notify_only", "Palliser7", False),
     (0, "cb24", "SMARTBEDx", True), (0, "cb24", "SMARTBEDx", False)),
)
async def test_shared_receiver_uses_the_connected_local_bleak_sighting(
    hass, mock_bleak_client, remote_scanners, monkeypatch, age, peer, name, marker,
):
    other, _ = remote_scanners
    scanner = HaScanner(BluetoothScanningMode.AUTO, "hci0", "11:22:33:44:55:66")
    manager = CentralBluetoothManager.manager
    unregister = manager.async_register_scanner(scanner)
    unwatch = observe_receiver(hass, ADDRESS)
    monkeypatch.setattr("habluetooth.scanner_bleak.monotonic_time_coarse", lambda: advertisement_time_marker() - age)
    try:
        device = BLEDevice(ADDRESS, name, {})
        manufacturer = {0x59: bytes.fromhex("444f540004")} if marker else {}
        ad = AdvertisementData(name, manufacturer, {}, [], None, -42, (object(),))
        empty_ad = ad._replace(local_name=None, manufacturer_data={})
        discovered = {ADDRESS: (device, empty_ad)}
        scanner.scanner = MagicMock(discovered_devices_and_advertisement_data=discovered)
        scanner._async_detection_callback(device, empty_ad)
        discovered[ADDRESS] = (device, ad)
        scanner._async_detection_callback(device, ad)
        assert not scanner.serialize_discovered_devices().discovered_device_advertisement_datas
        # Keep the stale local case visible from another scanner without lending it freshness.
        if age or peer == "cb24" and not marker:
            _advertise(other, name, _CB24_MANUFACTURER_AD if peer == "cb24" else b"")
        mock_bleak_client._connected_scanner = scanner
        scenario = "palliser100" if peer == "notify_only" else "smartbed0"
        bed = _shared_bed(hass, mock_bleak_client, peer, scenario, name)
        bed.entry.add_to_hass(hass)
        accepted = age == 0 and (peer == "notify_only" or marker)
        assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
        assert mock_bleak_client.start_notify.await_count == int(accepted)
        if accepted:
            assert await bed.coordinator.async_disconnect()
            assert await bed.coordinator.async_connect()
        mock_bleak_client.write_gatt_char.assert_not_awaited()
    finally:
        unwatch()
        unregister()


@pytest.mark.parametrize("case", (
    "first_rssi", "cached_name", "cached_marker", "expired_fields", "observed_cb24", "observed_desk", "observed_topsky",
))
async def test_bluez_properties_changes_prove_fields_independently_of_rssi(
    hass, mock_bleak_client, remote_scanners, monkeypatch, case,
):
    other, _ = remote_scanners
    adapter = "/org/bluez/hci0"
    path = f"{adapter}/dev_{ADDRESS.replace(':', '_')}"
    scanner = HaScanner(BluetoothScanningMode.AUTO, "hci0", "11:22:33:44:55:66")
    unregister = CentralBluetoothManager.manager.async_register_scanner(scanner)
    scanner.scanner = BleakScanner(scanner._async_detection_callback, backend=BleakScannerBlueZDBus)
    bluez = BlueZManager()
    dot = b"DOT\x00\x04"
    age = MAX_ADVERTISEMENT_AGE_SECONDS + 1
    seen_at = advertisement_time_marker() - age if case == "expired_fields" else advertisement_time_marker()
    if case == "expired_fields":
        monkeypatch.setattr("habluetooth.scanner_bleak.monotonic_time_coarse", lambda: seen_at)
        monkeypatch.setattr("custom_components.adjustable_bed.bluetooth_freshness._monotonic", lambda: seen_at)
    known_marker = case in ("first_rssi", "cached_marker")
    known_name = case in ("first_rssi", "cached_name")
    props = {
        "Address": ADDRESS, "Adapter": adapter, "Alias": "Cached alias", "RSSI": -127,
        "Name": "SMARTBED7123" if known_name else "Other", "ManufacturerData": {0x59: dot if known_marker else b"bad"},
    }
    bluez._properties[path] = {"org.bluez.Device1": props}
    bluez._advertisement_callbacks[adapter].append(scanner.scanner._backend._handle_advertising_data)
    if case != "first_rssi":
        bluez._run_advertisement_callbacks(path, props)
    unwatch = observe_receiver(hass, ADDRESS)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.05)

    def signal(changes):
        bluez._parse_msg(Message.new_signal(
            path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as",
            ["org.bluez.Device1", changes, []],
        ))

    try:
        _advertise(other, "SMARTBED7404", _CB24_MANUFACTURER_AD)
        changes = {"RSSI": Variant("n", -43)}
        names = {
            "cached_marker": "SMARTBEDx", "observed_cb24": "SMARTBEDx",
            "expired_fields": "SMARTBEDx", "observed_desk": "Desk_BT_100", "observed_topsky": "TopSky-73P100",
        }
        if case in names:
            changes["Name"] = Variant("s", names[case])
        if case in ("cached_name", "observed_cb24", "expired_fields"):
            changes["ManufacturerData"] = Variant("a{qv}", {0x59: Variant("ay", dot)})
        signal(changes)

        mock_bleak_client._connected_scanner = scanner
        if case in ("observed_desk", "observed_topsky"):
            variant = "desk_bt" if case == "observed_desk" else "topsky_73p"
            if case == "observed_topsky":
                signal({"Name": Variant("s", "TopSky")})
            bed = Setup(
                hass, mock_bleak_client, SmartOffice(variant, *app.UART_GATT[1:], "", b""),
                f"smartoffice:{variant}", {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: variant},
            )
        else:
            if case == "expired_fields":
                seen_at += age
            signal({"RSSI": Variant("n", -55)})
            bed = _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0")
        accepted = case.startswith("observed_")
        bed.entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
        assert mock_bleak_client.start_notify.await_count == int(accepted)
        if case == "observed_desk":
            assert bed.writes == ["0000aa1000000055"] * 2
            with virtual_clock():
                writes = await bed.call("cover", "open_cover", "smartoffice_height")
            up, _, stop = _MOVEMENT["height"]
            assert writes in (3 * [up] + stop, 4 * [up] + stop)
        else:
            mock_bleak_client.write_gatt_char.assert_not_awaited()
    finally:
        unwatch()
        unregister()


@pytest.mark.parametrize("owner_changed", (False, True))
async def test_bluez_recovers_for_loaded_entries_after_bus_failure(hass, monkeypatch, owner_changed):
    from dbus_fast.errors import AuthError

    from custom_components.adjustable_bed.beds import smartoffice_bluez

    first, second = MagicMock(), MagicMock()
    dropped = asyncio.Event()
    ready = asyncio.Event()
    for bus, owner in ((first, ":1.40"), (second, ":1.41")):
        bus.connect = AsyncMock()
        bus.call = AsyncMock(return_value=SimpleNamespace(message_type=MessageType.METHOD_RETURN, body=[owner]))

    async def connected(event):
        ready.set()
        await event.wait()

    first.wait_for_disconnect = lambda: connected(dropped)
    second.wait_for_disconnect = lambda: connected(asyncio.Event())
    path = f"/org/bluez/hci0/dev_{ADDRESS.replace(':', '_')}"
    signal = Message.new_signal(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as", [
        "org.bluez.Device1", {"Name": Variant("s", "Desk_BT_100")}, [],
    ])
    signal.sender = ":1.41"

    async def subscribe(message):
        receive = second.add_message_handler.call_args.args[0]
        if message.member == "GetNameOwner" and owner_changed:
            change = Message.new_signal(
                "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameOwnerChanged",
                "sss", ["org.bluez", ":1.40", ":1.41"],
            )
            change.sender = "org.freedesktop.DBus"
            receive(change)
        if message.member == "AddMatch" and "PropertiesChanged" in message.body[0]:
            receive(signal)
        return SimpleNamespace(message_type=MessageType.METHOD_RETURN, body=[":1.40" if owner_changed else ":1.41"])

    second.call = subscribe
    interrupted = MagicMock()
    failure = EOFError() if owner_changed else AuthError("bus closed during authentication")
    interrupted.connect = AsyncMock(side_effect=failure)
    connect = MagicMock(side_effect=[first, OSError("bus temporarily unavailable"), interrupted, second])
    monkeypatch.setattr(smartoffice_bluez, "MessageBus", connect)
    monkeypatch.setattr(smartoffice_bluez, "_RETRY_SECONDS", 0.01)
    reports = []
    unsubscribe = smartoffice_bluez.watch_device_fields(hass, ADDRESS, reports.append)
    try:
        await asyncio.wait_for(ready.wait(), 1)
        ready.clear()
        dropped.set()
        await asyncio.wait_for(ready.wait(), 1)
        first.disconnect.assert_called_once()
        interrupted.disconnect.assert_called_once()
        first.remove_message_handler.assert_called_once_with(first.add_message_handler.call_args.args[0])
        assert reports[0] is None
        assert reports[-1].changed["Name"].value == "Desk_BT_100"
        reports.clear()
        first.add_message_handler.call_args.args[0](signal)
        assert not reports
        second.add_message_handler.call_args.args[0](signal)
        assert reports[-1].changed["Name"].value == "Desk_BT_100"
    finally:
        unsubscribe()
    await asyncio.sleep(0)
    second.disconnect.assert_called_once()
    size = len(reports)
    second.add_message_handler.call_args.args[0](signal)
    assert len(reports) == size


@pytest.mark.parametrize("variant,name", (("desk_bt", "Desk_BT_100"), ("cb24", "SMARTBEDx"), ("topsky_73p", "TopSky-73P100")))
@pytest.mark.parametrize("initial", (True, False), ids=("interfaces_added", "repeated_properties"))
async def test_local_startup_uses_explicit_bluez_signals(
    hass, mock_bleak_client, remote_scanners, monkeypatch, variant, name, initial,
):
    adapter = "/org/bluez/hci0"
    path = f"{adapter}/dev_{ADDRESS.replace(':', '_')}"
    scanner = HaScanner(BluetoothScanningMode.ACTIVE, "hci0", "11:22:33:44:55:66")
    unregister = CentralBluetoothManager.manager.async_register_scanner(scanner)
    scanner.scanner = BleakScanner(scanner._async_detection_callback, backend=BleakScannerBlueZDBus)
    bluez = BlueZManager()
    bluez._advertisement_callbacks[adapter].append(scanner.scanner._backend._handle_advertising_data)
    mock_bleak_client._connected_scanner = scanner
    clock = advertisement_time_marker()
    monkeypatch.setattr("habluetooth.scanner_bleak.monotonic_time_coarse", lambda: clock)
    monkeypatch.setattr("custom_components.adjustable_bed.bluetooth_freshness._monotonic", lambda: clock)
    ready = asyncio.Event()
    bus = MagicMock()
    bus.connect = AsyncMock(return_value=bus)
    bus.wait_for_disconnect = AsyncMock(side_effect=asyncio.Event().wait)

    async def call(message):
        if message.member == "GetNameOwner":
            ready.set()
        return SimpleNamespace(message_type=MessageType.METHOD_RETURN, body=[":1.42"])

    bus.call = call
    monkeypatch.setattr("custom_components.adjustable_bed.beds.smartoffice_bluez.MessageBus", lambda **_: bus)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.03)
    fields = {"Name": Variant("s", name), "Alias": Variant("s", name), "RSSI": Variant("n", -48)}
    if variant == "cb24":
        fields["ManufacturerData"] = Variant("a{qv}", {0x59: Variant("ay", b"DOT\x00\x04")})
    added = Message.new_signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}", [
        path, {"org.bluez.Device1": {"Address": Variant("s", ADDRESS), "Adapter": Variant("o", adapter), **fields}},
    ])
    changed = Message.new_signal(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as", [
        "org.bluez.Device1", fields, [],
    ])

    def publish(message):
        message.sender = ":1.42"
        bus.add_message_handler.call_args.args[0](message)
        bluez._parse_msg(message)

    if not initial:
        bluez._parse_msg(added)
    unwatch = observe_receiver(hass, ADDRESS)
    try:
        await asyncio.wait_for(ready.wait(), 1)
        publish(added if initial else changed)
        bed = _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0", name) if variant == "cb24" else Setup(
            hass, mock_bleak_client, SmartOffice(variant, *app.UART_GATT[1:], "", b""),
            f"smartoffice:{variant}", {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: variant},
        )
        await bed.start()
        assert await bed.coordinator.async_disconnect()
        rssi_only = Message.new_signal(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as", [
            "org.bluez.Device1", {"RSSI": Variant("n", -49)}, [],
        ])
        for _ in range(4):
            clock += 30
            publish(rssi_only)
        assert not await bed.coordinator.async_connect()
        mock_bleak_client.start_notify.assert_awaited_once()
        publish(changed)
        assert await bed.coordinator.async_connect()
        assert mock_bleak_client.start_notify.await_count == 2
        expected = ["0000aa1000000055"] * 4 if variant == "desk_bt" else []
        assert bed.writes == expected
        await hass.config_entries.async_unload(bed.entry.entry_id)
    finally:
        unwatch()
        unregister()
    await asyncio.sleep(0)
    bus.disconnect.assert_called_once()


async def test_local_fallback_rejects_reconnect_after_name_is_invalidated(
    hass, mock_bleak_client, remote_scanners, monkeypatch,
):
    adapter = "/org/bluez/hci0"
    path = f"{adapter}/dev_{ADDRESS.replace(':', '_')}"
    scanner = HaScanner(BluetoothScanningMode.ACTIVE, "hci0", "11:22:33:44:55:66")
    unregister = CentralBluetoothManager.manager.async_register_scanner(scanner)
    scanner.scanner = BleakScanner(scanner._async_detection_callback, backend=BleakScannerBlueZDBus)
    bluez = BlueZManager()
    bluez._advertisement_callbacks[adapter].append(scanner.scanner._backend._handle_advertising_data)
    mock_bleak_client._connected_scanner = scanner
    unwatch = observe_receiver(hass, ADDRESS)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.03)
    bluez._parse_msg(Message.new_signal("/", "org.freedesktop.DBus.ObjectManager", "InterfacesAdded", "oa{sa{sv}}", [
        path, {"org.bluez.Device1": {
            "Address": Variant("s", ADDRESS), "Adapter": Variant("o", adapter),
            "Alias": Variant("s", "Desk_BT_100"), "RSSI": Variant("n", -48),
        }},
    ]))

    def change(properties, invalidated=None):
        bluez._parse_msg(Message.new_signal(path, "org.freedesktop.DBus.Properties", "PropertiesChanged", "sa{sv}as", [
            "org.bluez.Device1", properties, invalidated or [],
        ]))

    name = {"Name": Variant("s", "Desk_BT_100")}
    bed = Setup(
        hass, mock_bleak_client, SmartOffice("desk_bt", *app.UART_GATT[1:], "", b""),
        "smartoffice:desk_bt", {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "desk_bt"},
    )
    try:
        change(name)
        await bed.start()
        assert bed.writes == ["0000aa1000000055"] * 2
        assert await bed.coordinator.async_disconnect()

        change({}, ["Name"])
        change({"RSSI": Variant("n", -52)})
        snapshot = scanner.get_discovered_device_advertisement_data(ADDRESS)
        assert snapshot is not None
        device, advertisement = snapshot
        assert advertisement.local_name is None and device.name == "Desk_BT_100"
        assert not await bed.coordinator.async_connect()
        mock_bleak_client.start_notify.assert_awaited_once()
        assert bed.writes == ["0000aa1000000055"] * 2

        change(name)
        assert await bed.coordinator.async_connect()
        assert mock_bleak_client.start_notify.await_count == 2
        assert bed.writes == ["0000aa1000000055"] * 4
        await hass.config_entries.async_unload(bed.entry.entry_id)
    finally:
        unwatch()
        unregister()


@pytest.mark.parametrize("routing", (
    "short_stronger", "full_stronger", "preferred", "preferred_short", "preferred_full_slots", "slot_race", "typed_setup",
    "typed_slot_race", "exact_short_stronger", "typed_exact_short_stronger", "address_short_stronger", "decoded_name",
    "exact_full_then_short",
))
async def test_real_esphome_connection_selects_a_proven_scanner(
    hass, mock_bleak_client, mock_establish_connection, remote_scanners, monkeypatch, routing,
):
    stronger, alternate = remote_scanners
    typed_setup = routing.startswith("typed_")
    address = TYPED_ADDRESS if typed_setup else ADDRESS
    peer = int(address.replace(":", ""), 16)
    journal = []
    lost_slot = False
    tx, rx = app.UART_GATT[1:]
    services = BluetoothGATTServices.from_dict({
        "address": peer,
        "services": [{
            "uuid": app.UART_GATT[0],
            "handle": 1,
            "characteristics": [
                {"uuid": tx, "handle": 2, "properties": 4},
                {"uuid": rx, "handle": 3, "properties": 16},
            ],
        }],
    })

    def proxy(scanner, available):
        wire = MagicMock()

        async def connect(address, callback, **kwargs):
            assert address == peer
            journal.append((scanner.source, "connect"))
            callback(True, 23, 0)
            return lambda: None

        async def notify(address, handle, callback, timeout):
            assert address == peer and handle == 3
            journal.append((scanner.source, "notify"))
            return AsyncMock(), lambda: None

        wire.bluetooth_device_connect = connect
        wire.bluetooth_device_disconnect = AsyncMock()
        wire.bluetooth_gatt_get_services = AsyncMock(return_value=services)
        wire.bluetooth_gatt_start_notify = notify
        wire.bluetooth_gatt_write = AsyncMock()
        device = MagicMock(ble_connections_free=2)
        device.cache.get_gatt_mtu_cache.return_value = None
        proxy_info = MagicMock()
        proxy_info.bluetooth_proxy_feature_flags_compat.return_value = 0
        client_data = ESPHomeClientData(device, wire, proxy_info, MagicMock(), "test", scanner)
        scanner.connector = HaBluetoothConnector(
            lambda device, **kwargs: ESPHomeClient(device, client_data=client_data, **kwargs), scanner.source,
            lambda: available and (scanner is not stronger or not lost_slot),
        )
        return wire

    wires = [proxy(stronger, routing != "preferred_full_slots"), proxy(alternate, True)]
    dotbase = routing in (
        "exact_short_stronger", "typed_exact_short_stronger", "address_short_stronger", "decoded_name", "exact_full_then_short",
    )
    name = "AS_BLE0" if dotbase else "SMARTBED7404"
    target = address if routing == "address_short_stronger" else name
    clock = advertisement_time_marker()
    if routing == "exact_full_then_short":
        monkeypatch.setattr("custom_components.adjustable_bed.bluetooth_freshness._monotonic", lambda: clock)
    unwatch = observe_receiver(hass, address) if routing in ("decoded_name", "exact_full_then_short") else None
    _advertise(alternate, name, b"" if dotbase else _CB24_MANUFACTURER_AD, address=address)
    if routing in ("short_stronger", "preferred_short", "typed_setup"):
        _advertise(stronger, "SMARTBED7", name_type=0x08, address=address)
    elif routing == "decoded_name":
        _advertise_decoded(stronger, name, address=address, rssi=-35)
    elif dotbase:
        if routing == "exact_full_then_short":
            _advertise(stronger, name, address=address)
        _advertise(stronger, name, name_type=0x08, address=address)
    else:
        _advertise(stronger, name, _CB24_MANUFACTURER_AD, address=address)

    establish_connection = bleak_retry_connector.establish_connection
    backoff = AsyncMock()
    attempts = []
    monkeypatch.setattr(bleak_retry_connector, "get_connected_devices", AsyncMock(return_value=[]))
    monkeypatch.setattr(bleak_retry_connector, "_has_valid_services_in_cache", AsyncMock(return_value=False))
    monkeypatch.setattr(bleak_retry_connector, "wait_for_disconnect", backoff)

    async def establish(client_class, device, _name, *, smartoffice_route, **kwargs):
        nonlocal lost_slot
        attempts.append(smartoffice_route.scanner.source)
        if routing in ("slot_race", "typed_slot_race") and smartoffice_route.scanner is stronger:
            lost_slot = True
        return await establish_connection(client_class, device, _name, smartoffice_route=smartoffice_route, **kwargs)

    if routing == "exact_short_stronger":
        from custom_components.adjustable_bed.beds.smartoffice import resolve_receiver

        mock_bleak_client._connected_scanner = stronger
        mock_bleak_client.services = FakeServices(case("smartoffice:shared:as_ble100")[1])
        with pytest.raises(BedNotConnectedError, match="selected Bluetooth device"):
            resolve_receiver(hass, address, mock_bleak_client, "shared", target)
        mock_bleak_client.start_notify.assert_not_awaited()
        mock_bleak_client.write_gatt_char.assert_not_awaited()

    mock_establish_connection.side_effect = establish
    startup = [(alternate.source, "connect"), (alternate.source, "notify")]
    if typed_setup:
        monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
        monkeypatch.setattr("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock())
        result = await _typed(hass, "smartoffice:shared")
        result = await complete(hass, result, {"finish_settings": {CONF_BLE_DEVICE_NAME: target}})
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "verify_connection" and not result["data_schema"].schema
        assert journal == [(alternate.source, "connect")]
        created = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        await hass.async_block_till_done()
        assert created["type"] is FlowResultType.CREATE_ENTRY
        assert created["result"].state is ConfigEntryState.LOADED
        assert journal == [(alternate.source, "connect"), *startup]
        if routing == "typed_slot_race":
            assert attempts == [stronger.source, alternate.source, alternate.source]
        if dotbase:
            wires[1].bluetooth_gatt_write.assert_awaited_once_with(peer, 2, okin_dotbase.QUERY_VERSION, False)
        else:
            wires[1].bluetooth_gatt_write.assert_not_awaited()
        await hass.config_entries.async_unload(created["result"].entry_id)
        wires[0].bluetooth_gatt_write.assert_not_awaited()
        backoff.assert_not_awaited()
        return
    data = {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "shared", CONF_BLE_DEVICE_NAME: target}
    if routing in ("preferred", "preferred_short", "preferred_full_slots"):
        data[CONF_PREFERRED_ADAPTER] = alternate.source if routing == "preferred" else stronger.source
    bed = Setup(
        hass, mock_bleak_client, SmartOffice("shared", tx, rx, "dotbase" if dotbase else "cb24", b""),
        "smartoffice:shared:as_ble100" if dotbase else "smartoffice:shared:smartbed0", data,
    )
    try:
        await bed.start()
        use_stronger = routing in ("full_stronger", "address_short_stronger", "decoded_name", "exact_full_then_short")
        expected = stronger.source if use_stronger else alternate.source
        assert bed.coordinator.connection_source == expected
        assert journal == [(expected, "connect"), (expected, "notify")]
        assert await bed.coordinator.async_disconnect()
        if routing == "exact_short_stronger":
            assert await bed.coordinator.async_connect()
            assert journal == startup * 2
            assert await bed.coordinator.async_disconnect()
        elif routing == "exact_full_then_short":
            clock += MAX_ADVERTISEMENT_AGE_SECONDS + 1
            _advertise(stronger, name, name_type=0x08, address=address)
            _advertise(alternate, name, address=address)
            assert await bed.coordinator.async_connect()
            assert journal == [(stronger.source, "connect"), (stronger.source, "notify"), *startup]
            assert await bed.coordinator.async_disconnect()
        if routing == "slot_race":
            assert attempts == [stronger.source, alternate.source]
        backoff.assert_not_awaited()
        for index, wire in enumerate(wires):
            if dotbase and (index == int(not use_stronger) or routing == "exact_full_then_short"):
                assert wire.bluetooth_gatt_write.await_args_list == [
                    call(peer, 2, okin_dotbase.QUERY_VERSION, False),
                ] * (2 if routing == "exact_short_stronger" else 1)
            else:
                wire.bluetooth_gatt_write.assert_not_awaited()
    finally:
        if unwatch is not None:
            unwatch()


@pytest.mark.parametrize("cb24", (False, True), ids=("desk_bt", "cb24"))
async def test_auto_adapter_uses_management_advertisement_with_a_separate_bleak_device(
    hass, mock_bleak_client, remote_scanners, cb24,
):
    scanner = HaScanner(BluetoothScanningMode.AUTO, "hci0", "11:22:33:44:55:66")
    unregister = CentralBluetoothManager.manager.async_register_scanner(scanner)
    name = "SMARTBEDx" if cb24 else "Desk_BT_100"
    packet = bytes((len(name) + 1, 9)) + name.encode() + (_CB24_MANUFACTURER_AD if cb24 else b"")
    device = BLEDevice(ADDRESS, name, {})
    ad = AdvertisementData(name, {}, {}, [], None, -42, (object(),))
    scanner.scanner = MagicMock(discovered_devices_and_advertisement_data={ADDRESS: (device, ad)})
    mock_bleak_client._connected_scanner = scanner
    try:
        protocol = BluetoothMGMTProtocol(
            asyncio.get_running_loop().create_future(), {0: scanner}, lambda: None, lambda: False, MagicMock(), {},
        )
        body = struct.pack("<6sBbIH", bytes.fromhex(ADDRESS.replace(":", ""))[::-1], 1, -43, 0, len(packet)) + packet
        protocol.data_received(struct.pack("<HHH", 0x0012, 0, len(body)) + body)
        info = bluetooth.async_last_service_info(hass, ADDRESS, connectable=True)
        assert info.device is not device and info.raw == packet

        bed = _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0", name) if cb24 else Setup(
            hass, mock_bleak_client, SmartOffice("desk_bt", *app.UART_GATT[1:], "", b""),
            "smartoffice:desk_bt", {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "desk_bt"},
        )
        await bed.start()
        mock_bleak_client.start_notify.assert_awaited_once()
        if cb24:
            mock_bleak_client.write_gatt_char.assert_not_awaited()
        else:
            assert bed.writes == ["0000aa1000000055"] * 2
            with virtual_clock():
                writes = await bed.call("cover", "open_cover", "smartoffice_height")
            up, _, stop = _MOVEMENT["height"]
            assert writes in (3 * [up] + stop, 4 * [up] + stop)
    finally:
        unregister()


@pytest.mark.parametrize("marker_first", (True, False))
async def test_cb24_uses_a_fragment_already_on_its_scanner(
    hass, mock_bleak_client, remote_scanners, monkeypatch, marker_first,
):
    _, scanner = remote_scanners
    name = "SMARTBEDx"
    _advertise(scanner, "" if marker_first else name,
               _CB24_MANUFACTURER_AD if marker_first else b"")
    mock_bleak_client._connected_scanner = scanner

    def register(hass, callback, address):
        unregister = bluetooth_api.async_register_advertisement_callback(hass, callback, address)
        _advertise(scanner, name if marker_first else "", b"" if marker_first else _CB24_MANUFACTURER_AD)
        return unregister

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    bed = await _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0", name).start()
    assert bed.coordinator.is_connected
    mock_bleak_client.start_notify.assert_awaited_once()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("kind", ("short", "decoded", "previous_complete", "next_complete", "unambiguous", "complete_cb37"))
async def test_receiver_selection_requires_own_complete_name_for_ambiguous_prefix(
    hass, mock_bleak_client, remote_scanners, monkeypatch, kind,
):
    stronger, scanner = remote_scanners
    _advertise(stronger, "SMARTBED7404", _CB24_MANUFACTURER_AD)
    mock_bleak_client._connected_scanner = scanner
    monkeypatch.setattr("custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.05)

    if kind == "complete_cb37":
        _advertise(scanner, "SMARTBED7")
    elif kind == "previous_complete":
        _advertise(scanner, "SMARTBED7404", _CB24_MANUFACTURER_AD)
    else:
        _advertise(scanner, "SMARTBED0" if kind == "unambiguous" else "SMARTBED7", name_type=0x08)

    def register(hass, callback, address):
        cancel = bluetooth_api.async_register_advertisement_callback(hass, callback, address)
        if kind == "previous_complete":
            _advertise(scanner, "SMARTBED7", name_type=0x08)
        elif kind == "next_complete":
            _advertise(scanner, "SMARTBED7404", _CB24_MANUFACTURER_AD)
        elif kind == "decoded":
            _advertise_decoded(scanner, "SMARTBED74")
        return cancel

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    if kind == "complete_cb37":
        bed = _shared_bed(hass, mock_bleak_client, "cb37", "smartbed7123")
    else:
        bed = _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0")
    accepted = kind in ("previous_complete", "next_complete", "unambiguous", "complete_cb37")
    bed.entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
    assert mock_bleak_client.start_notify.await_count == int(accepted)
    if kind == "complete_cb37":
        assert bed.writes[0] == okin_cb37.QUERY_CONFIG.hex()
        assert okin_cb37.QUERY_SOFTWARE.hex() in bed.writes
    else:
        mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("sighting", ("decoded_change", "invalid_then_repeat", "invalid_conflict"))
async def test_cb24_uses_only_proven_manufacturer_bytes_across_raw_and_decoded_packets(
    hass, mock_bleak_client, remote_scanners, monkeypatch, sighting,
):
    _, scanner = remote_scanners
    name = "SMARTBEDx"
    _advertise(scanner, name, _CB24_MANUFACTURER_AD if sighting == "invalid_conflict" else b"")
    mock_bleak_client._connected_scanner = scanner
    marker = {0x59: b"\x01" if sighting == "invalid_conflict" else b"DOT\x00\x04"}
    accepted = sighting == "decoded_change"

    def register(hass, callback, address):
        cancel = bluetooth_api.async_register_advertisement_callback(hass, callback, address)
        _advertise_decoded(scanner, manufacturer=marker, rssi=-56 if accepted else -127)
        _advertise_decoded(scanner, manufacturer=marker)
        return cancel

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.05,
    )
    bed = _shared_bed(hass, mock_bleak_client, "cb24", "smartbed0", name)
    bed.entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
    assert mock_bleak_client.start_notify.await_count == int(accepted)
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_decoded_proxy_can_prove_a_new_name_on_an_existing_device(
    hass, mock_bleak_client, remote_scanners, monkeypatch,
):
    stronger, scanner = remote_scanners
    _advertise(stronger, "Other")
    scanner._async_on_advertisement(
        ADDRESS, -56, None, [], {}, {}, None, {}, advertisement_time_marker()
    )
    cached, _ = scanner.get_discovered_device_advertisement_data(ADDRESS)
    assert cached.name == "Other"
    mock_bleak_client._connected_scanner = scanner

    def register(hass, callback, address):
        unregister = bluetooth_api.async_register_advertisement_callback(hass, callback, address)
        hass.loop.call_soon(lambda: scanner._async_on_advertisement(
            ADDRESS, -56, "Palliser7", [], {}, {}, None, {}, advertisement_time_marker(),
        ))
        return unregister

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    bed = await _shared_bed(hass, mock_bleak_client, "notify_only", "palliser100", "Palliser7").start()
    assert scanner.get_discovered_device_advertisement_data(ADDRESS)[0] is cached
    assert await bed.coordinator.async_disconnect()
    assert await bed.coordinator.async_connect()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("sighting", ("named", "late", "restored", "invalid_signal", "invalid_name", "raw_to_decoded"))
async def test_loaded_entry_uses_only_owned_names_while_disconnected(
    hass, mock_bleak_client, remote_scanners, monkeypatch, sighting,
):
    original, other = remote_scanners
    name = "Palliser7"
    _advertise(original, name)
    mock_bleak_client._connected_scanner = original
    bed = await _shared_bed(hass, mock_bleak_client, "notify_only", "palliser100", name).start()
    assert await bed.coordinator.async_disconnect()

    unregister = None
    if sighting in ("late", "restored"):
        scanner = BaseHaRemoteScanner("late", "late", connectable=True)
        if sighting == "restored":
            _advertise(other, "Other")
            scanner.restore_discovered_devices(other.serialize_discovered_devices())
        unregister = CentralBluetoothManager.manager.async_register_scanner(scanner)
        other = scanner
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.05,
    )
    try:
        if sighting == "invalid_signal":
            _advertise_decoded(other, rssi=-127)
            _advertise(original, "Palliser7800")
            _advertise_decoded(other)
        elif sighting == "invalid_name":
            _advertise_decoded(other, name, rssi=-127)
            _advertise_decoded(other, name)
        elif sighting == "raw_to_decoded":
            other._async_on_raw_advertisement(ADDRESS, -56, b"", {}, advertisement_time_marker())
            _advertise_decoded(other)
        else:
            _advertise_decoded(other, name)
        mock_bleak_client._connected_scanner = other
        accepted = sighting in ("named", "late", "restored")
        assert await bed.coordinator.async_connect() is accepted
        if accepted:
            assert bed.coordinator.connection_source == other.source
        assert mock_bleak_client.start_notify.await_count == 1 + int(accepted)
        mock_bleak_client.write_gatt_char.assert_not_awaited()
    finally:
        if unregister is not None:
            unregister()


@pytest.mark.parametrize("sends_name", (False, True), ids=("inherited", "explicit"))
async def test_warm_decoded_proxy_repeat_cannot_prove_where_the_name_came_from(
    hass, mock_bleak_client, remote_scanners, monkeypatch, sends_name,
):
    stronger, scanner = remote_scanners
    name = "Palliser7"
    _advertise(stronger, name, age=1)

    def packet():
        scanner._async_on_advertisement(
            ADDRESS, -56, name if sends_name else None, [], {}, {}, None, {}, advertisement_time_marker(),
        )

    packet()
    cached, ad = scanner.get_discovered_device_advertisement_data(ADDRESS)
    assert cached.name == ad.local_name == name
    mock_bleak_client._connected_scanner = scanner

    def register(hass, callback, address):
        unregister = bluetooth_api.async_register_advertisement_callback(hass, callback, address)
        packet()
        info = scanner._previous_service_info[ADDRESS]
        assert info.device is cached and info.name == name and info.raw is None
        return unregister

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.05
    )
    bed = _shared_bed(hass, mock_bleak_client, "notify_only", "palliser100", name)
    bed.entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(bed.entry.entry_id)
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("own_full_name", (False, True))
async def test_office_setup_requires_full_name_evidence_from_its_own_scanner(
    hass, mock_bleak_client, remote_scanners, monkeypatch, own_full_name,
):
    stronger, scanner = remote_scanners
    name = "TopSky-73P100"
    _advertise(stronger, name, age=1)
    _advertise(scanner, name if own_full_name else "")
    mock_bleak_client._connected_scanner = scanner
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.smartoffice_discovery._SPLIT_PACKET_WAIT", 0.05
    )

    def register(hass, callback, address):
        unregister = bluetooth_api.async_register_advertisement_callback(hass, callback, address)
        hass.loop.call_soon(
            scanner._async_on_raw_advertisement, address, -56, b"\x07\x08TopSky",
            {}, advertisement_time_marker(),
        )
        return unregister

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    bed = Setup(
        hass, mock_bleak_client, SmartOffice("topsky_73p", *app.UART_GATT[1:], "", b""),
        "smartoffice:topsky_73p",
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "topsky_73p", CONF_BLE_DEVICE_NAME: name},
    )
    bed.entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(bed.entry.entry_id) is own_full_name
    assert mock_bleak_client.start_notify.await_count == int(own_full_name)


@pytest.mark.parametrize("path", ("raw_cb24", "raw_conflict", "decoded_cb24", "decoded_name"))
async def test_typed_shared_setup_captures_receiver_advertisements_when_the_bed_wakes(
    hass, mock_bleak_client, mock_establish_connection, remote_scanners, monkeypatch, path,
):
    _, scanner = remote_scanners
    raw = path.startswith("raw")
    name = "Palliser7" if path == "decoded_name" else "SMARTBEDx"
    client = mock_bleak_client
    client.address = TYPED_ADDRESS
    client._connected_scanner = scanner
    client.services = FakeServices(case("smartoffice:shared:smartbed0")[1])
    original_gate = bluetooth_api.async_register_advertisement_callback

    def register(hass, callback, address):
        unregister = original_gate(hass, callback, address)
        if scanner.get_discovered_device_advertisement_data(address) is None:
            if raw:
                # The name wakes the normal freshness gate before the sibling arrives.
                hass.loop.call_soon(lambda: _advertise(scanner, name, address=address))
                hass.loop.call_later(
                    0.03, lambda: _advertise(scanner, "", _CB24_MANUFACTURER_AD, address=address)
                )
            else:
                hass.loop.call_soon(lambda: _advertise_decoded(scanner, name, address=address))
                if path == "decoded_cb24":
                    hass.loop.call_later(0.03, lambda: _advertise_decoded(
                        scanner, manufacturer={0x59: b"DOT\x00\x04"}, address=address,
                    ))
        return unregister

    async def establish(*_args, **_kwargs):
        if raw and path != "raw_conflict":
            snapshot = scanner.serialize_discovered_devices()
            assert _CB24_MANUFACTURER_AD in snapshot.discovered_device_raw[TYPED_ADDRESS]
        client.is_connected = True
        return client

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock())
    mock_establish_connection.side_effect = establish
    result = await _typed(hass, "smartoffice:shared")
    result = await complete(hass, result, {"finish_settings": {CONF_BLE_DEVICE_NAME: name}})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    assert not result["data_schema"].schema
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    if raw:
        # The idle scanner can see another marker-only packet between the two links.
        if path == "raw_conflict":
            _advertise(scanner, "", b"\x04\xff\x59\x00\x01", address=TYPED_ADDRESS)
            _advertise(scanner, name, address=TYPED_ADDRESS)
        else:
            _advertise(scanner, "", _CB24_MANUFACTURER_AD, address=TYPED_ADDRESS)
    created = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    await hass.async_block_till_done()
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert (created["result"].state is ConfigEntryState.LOADED) == (path != "raw_conflict")
    assert client.start_notify.await_count == int(path != "raw_conflict")
    client.write_gatt_char.assert_not_awaited()


async def test_shared_setup_probe_reassembles_cb24_packets_from_its_proxy(
    hass, mock_bleak_client, remote_scanners, monkeypatch,
):
    stronger, connected = remote_scanners
    name = "SMARTBEDx"
    _advertise(stronger, "STAR254205", address=TYPED_ADDRESS, age=1)
    _advertise(connected, "", _CB24_MANUFACTURER_AD, address=TYPED_ADDRESS)
    mock_bleak_client._connected_scanner = connected

    def register(hass, callback, address):
        cancel = bluetooth_api.async_register_advertisement_callback(hass, callback, address)
        hass.loop.call_soon(lambda: _advertise(connected, name, address=address))
        return cancel

    monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register)
    result = await _typed(hass, "smartoffice:shared")
    info = bluetooth.async_last_service_info(hass, TYPED_ADDRESS, connectable=True)
    assert info.source == stronger.source
    verify = await _finish_probe(
        hass, result, mock_bleak_client, info, "smartoffice:shared:smartbed0",
        {"finish_settings": {CONF_BLE_DEVICE_NAME: name}},
        source=connected.source,
    )
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    created = await hass.config_entries.flow.async_configure(verify["flow_id"], {})
    await hass.async_block_till_done()
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert created["data"][CONF_BLE_DEVICE_NAME] == name
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_awaited_once()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("failed_field", (_REVISION, _MANUFACTURER))
async def test_f23_still_sends_its_clock_after_an_info_read_error(
    hass, mock_bleak_client, mock_bluetooth_service_info, failed_field,
):
    bluetooth.async_last_service_info.return_value = _name(mock_bluetooth_service_info, "STAR254205")
    bed = _shared_bed(hass, mock_bleak_client, "f23", "star254205")
    original = mock_bleak_client.read_gatt_char.side_effect

    async def read(char, **kwargs):
        if char.uuid == failed_field:
            raise OSError(5, "simulated GATT read failure")
        return await original(char, **kwargs)

    mock_bleak_client.read_gatt_char.side_effect = read
    await bed.start()
    revision_task = bed.coordinator.controller._revision_task
    assert await revision_task == ("" if failed_field == _REVISION else "150")
    assert bed.writes[-1].startswith("5a1407")
    assert bed.writes[:-1] == (["5a0b00a5"] if failed_field == _REVISION else [])


@pytest.mark.parametrize("failure", ("start_notify", "wake", "clock"))
async def test_f23_abandoned_startup_never_starts_a_revision_read(
    hass, mock_bleak_client, mock_bluetooth_service_info, failure,
):
    bluetooth.async_last_service_info.return_value = _name(mock_bluetooth_service_info, "STAR254205")
    bed = _shared_bed(hass, mock_bleak_client, "f23", "star254205")

    async def write(_char, data, **_kwargs):
        is_wake = data == bytes.fromhex("5a0b00a5")
        if (failure == "wake" and is_wake) or (failure == "clock" and not is_wake):
            raise BleakError("simulated startup write failure")

    if failure == "start_notify":
        mock_bleak_client.start_notify.side_effect = BleakError("simulated notify failure")
    mock_bleak_client.write_gatt_char.side_effect = write
    bed.entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(bed.entry.entry_id)
    assert all(call.args[0].uuid != _REVISION for call in mock_bleak_client.read_gatt_char.await_args_list)
    mock_bleak_client.disconnect.assert_awaited()


@pytest.mark.parametrize(("variant", "name", "_axes"), _OFFICE[2:])
async def test_new_cover_movement_releases_preempted_tv_recall_first(
    hass,
    mock_bleak_client,
    variant,
    name,
    _axes,
):
    bed = await _office_setup(hass, mock_bleak_client, variant, name)
    first_recall = asyncio.Event()
    finish_write = asyncio.Event()
    original = mock_bleak_client.write_gatt_char.side_effect
    recall_context = None

    async def write(char, data, **kwargs):
        nonlocal recall_context
        await original(char, data, **kwargs)
        if data.hex() == "aea70417001bbcb7":
            recall_context = current_command_context()
            first_recall.set()
            await finish_write.wait()

    mock_bleak_client.write_gatt_char.side_effect = write
    recall = asyncio.create_task(_press(bed, "preset_memory_1"))
    try:
        await asyncio.wait_for(first_recall.wait(), 2)
        assert recall_context is not None
        move = asyncio.create_task(
            hass.services.async_call(
                "cover",
                "open_cover",
                {"entity_id": bed.entity("cover", "smartoffice_tilt")},
                blocking=True,
            )
        )
        await asyncio.wait_for(recall_context.cancel_event.wait(), 2)
        assert bed.writes == ["aea70417001bbcb7"]
    finally:
        finish_write.set()
    await asyncio.gather(recall, move)
    assert bed.writes[:4] == [
        "aea70417001bbcb7",
        "aea704400044bcb7",
        "aea704400044bcb7",
        "aea704100014bcb7",
    ]
    assert bed.writes.count("aea70417001bbcb7") == 1


async def test_select_cannot_acknowledge_cached_units_or_a_non_height_report(
    hass, mock_bleak_client
):
    bed = await _office_setup(hass, mock_bleak_client, "dot_desk", "BLE#100")
    assert bed.state("select", "smartoffice_desk_unit").state == "cm"

    async def without_height(_char, _data, **_kwargs):
        bed.notify(app.DESK_GATT[2], b"\xaa\x7f")

    mock_bleak_client.write_gatt_char.side_effect = without_height
    with pytest.raises(BedCommandTimedOutError):
        await bed.call("select", "select_option", "smartoffice_desk_unit", option="cm")
    assert bed.writes == ["0000aa1081000055"]


@pytest.mark.parametrize(
    ("command", "seconds", "reply", "frame"),
    (
        ("save", 1.5, "aa7f", "0000aa1061000055"),
        ("units", 6.0, "aa0a041502", "0000aa1082000055"),
    ),
)
async def test_queued_desk_command_gets_its_own_reply_window(
    hass, mock_bleak_client, command, seconds, reply, frame
):
    bed = await _office_setup(hass, mock_bleak_client, "dot_desk", "BLE#100")
    submitted = asyncio.Event()
    mock_bleak_client.write_gatt_char.side_effect = lambda *_args, **_kwargs: submitted.set()
    rx = app.DESK_GATT[2]

    with virtual_clock():
        async with bed.coordinator.controller._ble_lock:
            task = asyncio.create_task(
                bed.action("save_preset", preset=1)
                if command == "save"
                else bed.call("select", "select_option", "smartoffice_desk_unit", option="inch")
            )
            await asyncio.sleep(seconds + 0.2)
            bed.notify(rx, bytes.fromhex(reply))
            assert not bed.writes
        await asyncio.wait_for(submitted.wait(), 1)
        await asyncio.sleep(0.1)
        assert not task.done()
        bed.notify(rx, bytes.fromhex(reply))
        assert await task == [frame]


async def test_queued_tv_toggle_compares_with_mode_at_submission(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "dot_tv", "DotTV100")
    await _button_entity(bed, "smartoffice_toggle_mode")
    assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "manual"

    with virtual_clock():
        async with bed.coordinator.controller._ble_lock:
            toggle = asyncio.create_task(_press(bed, "smartoffice_toggle_mode"))
            await asyncio.sleep(0.3)
            # The preceding command's Auto report arrives while the new one is queued.
            bed.bed.tv_mode = 1
            bed.notify(app.UART_GATT[2], bytes.fromhex("aea700ff0002020100"))
            assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "auto"
        assert await toggle == ["aea704140018bcb7"] * 6 + [_TV_STOP] * 2
    assert bed.coordinator.controller_state["smartoffice_tv_mode"] == "manual"


async def test_cb37_disconnect_cancels_pending_retry_before_reconnect(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    monkeypatch,
):
    info = _name(mock_bluetooth_service_info, "SMARTBED7123")
    monkeypatch.setattr(
        "homeassistant.components.bluetooth.async_last_service_info",
        lambda *_args, **_kwargs: info,
    )
    monkeypatch.setattr(app, "CB37_CONFIG_RETRY_SECONDS", 1.0)
    receiver = SmartOffice("shared", app.UART_GATT[1], app.UART_GATT[2], "cb37", b"")
    bed = await Setup(
        hass,
        mock_bleak_client,
        receiver,
        "smartoffice:shared:smartbed7123",
        {
            "bed_type": "smartoffice",
            CONF_PROTOCOL_VARIANT: "shared",
            CONF_BLE_DEVICE_NAME: ADDRESS,
        },
    ).start()
    first = bed.coordinator.controller
    timer = first._retry_task
    assert timer is not None and not timer.done()
    old_char, old_callback = bed.callbacks[app.UART_GATT[2]]
    assert await bed.coordinator.async_disconnect()
    await asyncio.gather(timer, return_exceptions=True)
    assert timer.cancelled()
    mock_bleak_client.write_gatt_char.reset_mock()
    assert await bed.coordinator.async_connect()
    new = bed.coordinator.controller
    retry = new._retry_task
    assert retry is not None and retry is not timer
    old_callback(old_char, bytearray.fromhex("2a00000581038001000000000000000000000000"))
    await asyncio.wait_for(asyncio.shield(retry), 2)
    await asyncio.sleep(0.25)
    assert bed.writes.count("2a000005810901ffff00002225124b") == 2
    assert "2a000005810980ffff00002225124b" not in bed.writes


async def test_cb37_failed_initial_page_still_starts_clock_version_and_retry(
    hass, mock_bleak_client, mock_bluetooth_service_info, monkeypatch,
):
    bluetooth.async_last_service_info.return_value = _name(
        mock_bluetooth_service_info, "SMARTBED7123"
    )
    monkeypatch.setattr(app, "CB37_CONFIG_RETRY_SECONDS", 0.3)
    bed = _shared_bed(hass, mock_bleak_client, "cb37", "smartbed7123")
    page_1 = "2a000005810901ffff00002225124b"
    page_3 = "2a000005810904ffff00002225124b"
    done = asyncio.Event()
    write_to_receiver = mock_bleak_client.write_gatt_char.side_effect

    async def write(char, data, **kwargs):
        if data.hex() == page_1 and bed.writes.count(page_1) == 1:
            raise OSError(5, "Initial configuration request failed")
        await write_to_receiver(char, data, **kwargs)
        if data.hex() == page_3:
            done.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    await bed.start()
    await asyncio.wait_for(done.wait(), 2)
    assert bed.writes[0] == page_1
    assert bed.writes[1].startswith("aa0000030108")
    assert bed.writes[2:] == [
        "2a0000058200", page_1, "2a000005810902ffff00002225124b", page_3
    ]


@pytest.mark.parametrize("error", (BleakError("write failed"), OSError(5, "GATT I/O error")))
async def test_cb37_failed_page_does_not_strand_other_pages(
    hass, mock_bleak_client, mock_bluetooth_service_info, error,
):
    assert isinstance(bluetooth.async_last_service_info, MagicMock)
    bluetooth.async_last_service_info.return_value = _name(
        mock_bluetooth_service_info, "SMARTBED7123"
    )
    bed = Setup(
        hass,
        mock_bleak_client,
        SmartOffice("shared", *app.UART_GATT[1:], "cb37", b""),
        "smartoffice:shared:smartbed7123",
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "shared", CONF_BLE_DEVICE_NAME: ADDRESS},
    )
    page_2 = bytes.fromhex("2a000005810902ffff00002225124b")
    page_3 = bytes.fromhex("2a000005810904ffff00002225124b")
    summary = bytes.fromhex("2a00000581000701050203340200000000000000")
    sent_page_3 = asyncio.Event()
    sent_page_2 = asyncio.Event()
    write_to_receiver = mock_bleak_client.write_gatt_char.side_effect
    fail_page_2 = True

    async def write(char, data, **kwargs):
        if data == page_2 and fail_page_2:
            raise error
        await write_to_receiver(char, data, **kwargs)
        if data == page_3:
            sent_page_3.set()
        if data == page_2:
            sent_page_2.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    await bed.start()
    await asyncio.wait_for(sent_page_3.wait(), 2)
    assert bed.writes[-2:] == [page_2.hex(), page_3.hex()]
    fail_page_2 = False
    bed.notify(app.UART_GATT[2], summary)
    await asyncio.wait_for(sent_page_2.wait(), 2)
    assert bed.writes[-3:] == [page_2.hex(), page_3.hex(), page_2.hex()]


def test_smartoffice_entries_are_never_pair_candidates(hass):
    entries = []
    for index in (1, 2):
        entry = MockConfigEntry(
            domain="adjustable_bed",
            state=ConfigEntryState.LOADED,
            data={
                "address": f"AA:BB:CC:DD:EE:0{index}",
                "bed_type": "smartoffice",
                "protocol_variant": "topsky",
            },
        )
        entry.add_to_hass(hass)
        entries.append(entry)
    assert active_pairing_candidates(hass) == []
    with pytest.raises(ValueError, match="OKIN SmartOffice supports standalone entries only"):
        build_pair_entry_data(entries[0].data, entries[1].data, name="Two mounts")


@pytest.mark.parametrize(
    ("button", "disconnect_after"), ((True, 2), (False, 2), (False, 3), (True, 4))
)
async def test_recall_needs_the_complete_release_on_its_original_link(
    hass,
    mock_bleak_client,
    button,
    disconnect_after,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    original = mock_bleak_client.write_gatt_char.side_effect

    def drop():
        mock_bleak_client.is_connected = False
        bed.coordinator._on_disconnect(mock_bleak_client)

    async def write(char, data, **kwargs):
        await original(char, data, **kwargs)
        if mock_bleak_client.write_gatt_char.await_count == disconnect_after:
            asyncio.get_running_loop().call_later(0.025, drop)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        action = _press(bed, "preset_memory_1") if button else bed.action("goto_preset", preset=1)
        if disconnect_after < 4:
            with pytest.raises(BedNotConnectedError):
                await action
        else:
            await action
        await asyncio.sleep(0.05)
    assert bed.writes == ([_TV_RECALL] * 2 + [_TV_STOP] * 2)[:disconnect_after]
    assert not bed.coordinator.is_connected
    assert await bed.coordinator.async_connect()
    assert len(bed.writes) == disconnect_after


@pytest.mark.parametrize("status", (3, 4))
@pytest.mark.parametrize("repeat_fault", (False, True))
async def test_first_calibration_fault_stops_without_a_calibration_release(
    hass,
    mock_bleak_client,
    status,
    repeat_fault,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    await _button_entity(bed, "smartoffice_calibrate")
    fault = bytes((0xAE, 0xA7, 0, 0xFF, status, 2, 2, 0, 1))

    async def write(_char, data, **_kwargs):
        assert data.hex() == _TV_CALIBRATE
        bed.notify(app.UART_GATT[2], fault)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        if repeat_fault:
            bed.notify(app.UART_GATT[2], fault)
        with pytest.raises(ServiceValidationError, match="fault during calibration"):
            await _press(bed, "smartoffice_calibrate", confirmed=True)
    assert bed.writes == [_TV_CALIBRATE]


@pytest.mark.parametrize("retry_fails", (False, True))
@pytest.mark.parametrize(("previous", "releases"), (("move", 3), ("recall", 2)))
async def test_calibration_retries_the_previous_release_before_starting(
    hass,
    mock_bleak_client,
    previous,
    releases,
    retry_fails,
):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    await _button_entity(bed, "smartoffice_calibrate")
    original = mock_bleak_client.write_gatt_char.side_effect
    fail_stop = True

    async def write(char, data, **kwargs):
        if fail_stop and data.hex() == _TV_STOP:
            raise BleakError("simulated failed release")
        await original(char, data, **kwargs)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        with pytest.raises(HomeAssistantError, match="simulated failed release"):
            if previous == "move":
                await bed.call("cover", "open_cover", "smartoffice_tilt")
            else:
                await bed.action("goto_preset", preset=1)
        assert bed.writes[-releases:] == [_TV_STOP] * releases
        fail_stop = retry_fails
        if retry_fails:
            with pytest.raises(HomeAssistantError, match="simulated failed release"):
                await _press(bed, "smartoffice_calibrate", confirmed=True)
            assert bed.writes == [_TV_STOP] * releases
        else:
            assert await _press(bed, "smartoffice_calibrate", confirmed=True) == (
                [_TV_STOP] * releases + [_TV_CALIBRATE] * 3 + [_TV_CALIBRATION_STOP]
            )


async def test_stop_before_calibration_write_uses_the_ordinary_stop(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    await _button_entity(bed, "smartoffice_calibrate")
    with virtual_clock():
        calibration = asyncio.create_task(_press(bed, "smartoffice_calibrate", confirmed=True))
        await asyncio.sleep(0.05)
        assert not bed.writes
        assert await bed.action("stop_all") == [_TV_STOP] * 3
        await calibration


@pytest.mark.parametrize(
    ("advertised", "effective", "target", "accepted"),
    (
        ("SMARTBED7123", "STAR254205", "STAR254205", False),
        ("SMARTBED7123", "SMARTBED7123", "STAR254205", False),
        ("STAR25", "STAR254205", "STAR254205", False),
        ("SMARTBED7123", "STAR254205", ADDRESS, True),
        ("SMARTBED7123", "STAR254205", "SMARTBED7123", True),
    ),
)
async def test_shared_runtime_binds_to_the_live_packet_name(
    hass,
    mock_bleak_client,
    mock_bluetooth_service_info,
    advertised,
    effective,
    target,
    accepted,
):
    info = _name(mock_bluetooth_service_info, effective)
    info.device.name = "STAR254205"
    info.raw = bytes((len(advertised) + 1, 9)) + advertised.encode("ascii")
    sid = "smartoffice:shared:smartbed7123"
    bed = Setup(
        hass,
        mock_bleak_client,
        SmartOffice("shared", *app.UART_GATT[1:], "cb37", b""),
        sid,
        {"bed_type": "smartoffice", CONF_PROTOCOL_VARIANT: "shared", CONF_BLE_DEVICE_NAME: target},
    )
    bed.entry.add_to_hass(hass)
    with patch(
        "homeassistant.components.bluetooth.async_last_service_info",
        return_value=info,
    ):
        assert await hass.config_entries.async_setup(bed.entry.entry_id) is accepted
    if accepted:
        assert bed.writes[0] == "2a000005810901ffff00002225124b"
    else:
        mock_bleak_client.start_notify.assert_not_awaited()
        mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("variant", "name", "control", "stop"),
    (
        ("dot_desk", "BLE#100", "height_up", ["0000aa1040000055"]),
        ("dot_tv", "DotTV100", "tilt_up", [_TV_STOP] * 3),
    ),
)
async def test_minimum_hold_without_a_motion_frame_reports_failure(
    hass,
    mock_bleak_client,
    variant,
    name,
    control,
    stop,
):
    bed = await _office_setup(hass, mock_bleak_client, variant, name)
    with virtual_clock(), pytest.raises(BedCommandTimedOutError):
        await bed.action("hold_control", control=control, duration=0.1)
    assert bed.writes == stop


async def test_all_busy_ticks_leave_a_tap_unconfirmed(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    with virtual_clock():
        async with bed.coordinator.controller._ble_lock:
            movement = asyncio.create_task(bed.call("cover", "open_cover", "smartoffice_tilt"))
            await asyncio.sleep(0.47)
            assert not bed.writes
        with pytest.raises(BedCommandTimedOutError):
            await movement
    assert bed.writes == [_TV_STOP] * 3


async def test_retrying_a_failed_release_can_consume_a_tap(hass, mock_bleak_client):
    bed = await _office_setup(hass, mock_bleak_client, "topsky", "TopSkyTV100")
    original = mock_bleak_client.write_gatt_char.side_effect
    fail_stop = True

    async def write(char, data, **kwargs):
        if fail_stop and data.hex() == _TV_STOP:
            raise BleakError("simulated failed release")
        await original(char, data, **kwargs)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        with pytest.raises(HomeAssistantError, match="simulated failed release"):
            await bed.call("cover", "open_cover", "smartoffice_tilt")
        fail_stop = False
        with pytest.raises(BedCommandTimedOutError):
            await bed.call("cover", "close_cover", "smartoffice_tilt")
    assert bed.writes == [_TV_STOP] * 6
