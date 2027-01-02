"""Delavender AI 1.7 (1) scan matrix and passive capture with synthetic BLE data."""

from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.backends.scanner import AdvertisementData
from bluetooth_data_tools import parse_advertisement_data
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS

from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.discovery_log import DiscoveryLog
from custom_components.adjustable_bed.support_bundle import (
    _build_nearby_device_inventory,
    _nearby_device_snapshot,
    generate_support_bundle,
)
from custom_components.adjustable_bed.support_logs import (
    async_setup_support_logs,
    sanitize_log_message,
)
from custom_components.adjustable_bed.support_report import _get_bluetooth_info
from custom_components.adjustable_bed.unsupported import capture_device_info
from tests.mok_planet_vectors import ADVERTISEMENTS

ADDRESS = "AA:BB:CC:DD:EE:FF"
SERVICE = "8653000a-43e6-47b7-9cb0-5fc21d4ae340"
RX = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
TX = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
# The first two bytes would otherwise identify a DewertOkin handset.
RECORD = bytes.fromhex("6b06 6162636465")
BLE = "custom_components.adjustable_bed.ble_diagnostics"


def scan(local, *, peripheral="receiver", record=RECORD, services=()):
    raw = bytes((len(local) + 1, 9)) + local.encode() if local else b""
    if record:
        raw += bytes((len(record) + 1, 255)) + record
    manufacturer = dict(parse_advertisement_data((raw,)).manufacturer_data)
    device = BLEDevice(
        ADDRESS, peripheral, {"props": {"ManufacturerData": manufacturer, "Paired": True}}
    )
    return BluetoothServiceInfoBleak(
        local or peripheral or ADDRESS,
        ADDRESS,
        -104,
        manufacturer,
        {},
        list(services),
        "local",
        device,
        None,
        True,
        0.0,
        None,
        raw,
    )


async def browse(hass, *scans):
    manager = hass.config_entries.flow
    with patch(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
        side_effect=[[], list(scans)],
    ):
        start = await manager.async_init(DOMAIN, context={"source": SOURCE_USER})
        page = await manager.async_configure(start["flow_id"], {CONF_ADDRESS: "diagnostic"})
        options = page["data_schema"].schema[CONF_ADDRESS].config["options"]
        assert sum(ADDRESS in item["label"] for item in options) == 1
        label = options[0]["label"]
        done = await manager.async_configure(page["flow_id"], {CONF_ADDRESS: label})
    assert done["reason"] == "diagnostic_browser_ready"
    assert done["description_placeholders"]["address"] == ADDRESS
    assert not hass.config_entries.async_entries(DOMAIN)
    return label


# In app-type order. Each entry gives the selector and visible electric, heating,
# and vital signs panels. M33S leaves the heating tab as it was.
ROWS = (
    ("D4", ""),
    ("M61", ""),
    ("M62", ""),
    ("M63", "E"),
    ("M64", "E"),
    ("M65", "H"),
    ("M66", ""),
    ("M67", ""),
    ("M68", ""),
    ("M33S", "EV"),
    ("M61S", ""),
    ("M62S", ""),
    ("M63S", "E"),
    ("M64S", "HV"),
    ("M65S", "EH"),
    ("M66S", "EHV"),
    ("M67S", "EV"),
    ("M68S", "V"),
    ("M69S", "HV"),
    ("H121", ""),
    ("H122", ""),
    ("H123", "E"),
    ("H124", "H"),
    ("H125", "EH"),
    ("H126", "EHV"),
    ("H127", "EV"),
    ("H128", "V"),
    ("D21", ""),
    ("D22", "E"),
    ("D23", "H"),
    ("D24", "EH"),
    ("D25", ""),
    ("D26", "E"),
    ("D27", "H"),
    ("D28", "EH"),
    ("L2", ""),
)


@pytest.mark.parametrize(("kind", "row"), enumerate(ROWS))
async def test_browse_and_report_every_layout(hass, enable_custom_integrations, kind, row):
    model, tabs = row
    info = scan(model + "-demo")
    assert "Delavender AI?" in await browse(hass, info)
    with patch(
        "custom_components.adjustable_bed.support_report.find_service_info_by_address",
        return_value=(info, True),
    ):
        report = await _get_bluetooth_info(hass, MagicMock(address=ADDRESS))
    advertisement = report["last_advertisement"]
    hint = advertisement["delavender_scan"]
    assert (hint["app_candidate"], hint["model_prefix"], hint["app_type"]) == (
        "Delavender AI",
        model,
        kind,
    )
    assert hint["electric_tab"] is ("E" in tabs)
    assert hint.get("heating_tab") is (None if model == "M33S" else "H" in tabs)
    assert hint["vitals_panel"] is ("V" in tabs)
    assert hint["alarm_side_picker"] is (kind < 10 or 19 <= kind <= 34)
    if model == "L2":
        assert hint["layout"] == "two bags" and not hint["alarms"]
        assert hint["pressure_sides"] == "no pressure panel"
        zones = "left and right bags"
    else:
        single = model in ("M33S", "M64S", "M66S", "M67S", "M68S", "M69S")
        hidden = model in ("M61S", "M62S", "M63S", "M65S")
        assert hint["layout"] == ("single" if single else "dual")
        assert hint["pressure_sides"] == (
            "left only" if single else "picker hidden" if hidden else "left and right"
        )
        zones = None
        if model.startswith("M6"):
            zones = "shoulder, back, waist per side"
        if model.startswith("H") or (model.startswith("M6") and model.endswith("S")):
            zones = "shoulder, back, waist, lumbar, buttock, leg" + (
                " per side" if model.startswith("H") else ""
            )
        if model == "M33S":
            zones = "shoulder, waist, buttock"
    assert hint.get("firmness_zones") == zones
    assert advertisement["manufacturer_data"] == {}
    assert detect_new_bed(info).confidence < 0.7
    assert info.manufacturer_data == {1643: b"abcde"}


@pytest.mark.parametrize(
    ("local", "peripheral", "record", "expected"),
    [
        ("m61S", "M61S", RECORD, False),
        ("MSG2", "L22", RECORD, False),
        ("M61S", None, RECORD, False),
        (None, "M61S", RECORD, False),
        ("unrelated", "M61S", RECORD, False),
        ("M61S", "anything", b"", False),
        ("M3", "bed", b"\x42\x01", True),
        ("H1", "bed", RECORD, True),
        ("D2", "bed", RECORD, True),
        ("M6", "bed", RECORD, True),
    ],
)
async def test_scan_gate(hass, enable_custom_integrations, local, peripheral, record, expected):
    info = scan(local, peripheral=peripheral, record=record, services=[SERVICE])
    assert ("Delavender AI?" in await browse(hass, info)) is expected
    report = BLEDiagnosticRunner(hass, ADDRESS)._build_best_advertisement((info, True))
    assert ("delavender_scan" in report) is expected


async def test_cached_names_and_records_do_not_count_as_packet_data(
    hass, enable_custom_integrations
):
    info = scan("M61S", record=b"")
    info.manufacturer_data = {1: b"old"}
    assert "Delavender AI?" not in await browse(hass, info)
    info.raw = None
    assert "Delavender AI?" not in await browse(hass, info)
    ad = AdvertisementData("M61fooS", {1: b"ad"}, {}, [], None, -100, ("original",))
    info = BluetoothServiceInfoBleak.from_device_and_advertisement_data(
        info.device, ad, "local", 0.0, True
    )
    assert "Delavender AI?" in await browse(hass, info)
    report = BLEDiagnosticRunner(hass, ADDRESS)._build_best_advertisement((info, True))
    hint = report["delavender_scan"]
    assert (hint["app_type"], hint["pressure_sides"], hint["layout"]) == (
        1,
        "picker hidden",
        "dual",
    )
    assert hint["alarm_side_picker"]


async def test_first_matching_scan_survives_duplicates(hass, enable_custom_integrations):
    partial = scan(None)
    first = scan("H121")
    label = await browse(hass, partial, first, scan("D22"), partial)
    assert "H121" in label and "Delavender AI?" in label


async def test_shared_names_still_ask_for_the_app(hass, enable_custom_integrations):
    info = scan("H122", peripheral="H122", services=[SERVICE])
    for detect in (detect_new_bed, detect_bed_type_detailed):
        match = detect(info)
        assert match.manufacturer_id is None and match.confidence < 0.7
        assert {"ai_bed", "sensai", "ai_mattress"} <= {
            match.bed_type,
            *(match.ambiguous_types or ()),
        }
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_BLUETOOTH},
        data=info,
    )
    assert result["step_id"] == "bluetooth_disambiguate"
    assert not hass.config_entries.async_entries(DOMAIN)
    assert detect_new_bed(scan("unrelated")).manufacturer_id == 1643


@pytest.mark.parametrize("prefix", ["D2", "D4"])
def test_address_in_place_of_a_name_keeps_company_detection(prefix):
    info = scan(None, peripheral=None)
    info.name = info.address = info.device.address = f"{prefix}:AA:BB:CC:DD:EE"

    assert detect_new_bed(info).manufacturer_id == 1643
    assert capture_device_info(info).manufacturer_data == info.manufacturer_data


@pytest.mark.parametrize("detect", [detect_new_bed, detect_bed_type_detailed])
def test_receiver_id_is_not_a_company_match_but_exact_signatures_still_work(detect):
    partial = scan(None, peripheral="M61S")
    assert detect(partial).manufacturer_id is None
    assert "manufacturer_id:1643" not in detect(partial).signals
    # Keep the actual manufacturer record under the overlapping name.
    serial = bytes.fromhex(ADVERTISEMENTS["serial number"][0])[5:]
    mok = scan("M3", record=serial)
    assert detect(mok).bed_type == "mok_planet"
    assert not capture_device_info(mok).manufacturer_data


@pytest.mark.parametrize("alias", [False, True])
async def test_support_keeps_valid_payload_match_without_gatt(hass, enable_custom_integrations, alias):
    serial = bytes.fromhex(ADVERTISEMENTS["serial number"][0])[5:]
    info = scan(None if alias else "M3", record=serial)
    scans = [info, scan("M61S")] if alias else [info]
    runner = BLEDiagnosticRunner(hass, ADDRESS, capture_duration=0)
    with (
        patch(f"{BLE}.get_service_info_snapshots_by_address", return_value=[(s, True) for s in scans]),
        patch.object(runner, "_connect", side_effect=ConnectionError("offline")),
        patch(
            "custom_components.adjustable_bed.support_bundle.get_discovered_service_info",
            return_value=scans,
        ),
    ):
        report = await runner.run_diagnostics()
        nearby = _build_nearby_device_inventory(hass, ADDRESS)["devices"][0]
    for detection in (report.detection, nearby["detection"]):
        assert detection["bed_type"] == "mok_planet"
        assert "manufacturer:mok_planet" in detection["signals"]
    assert not report.advertisement["manufacturer_data"] and not nearby["manufacturer_data"]
    assert info.manufacturer_data


@pytest.mark.parametrize("same_service", [True, False])
async def test_passive_support_capture(hass, enable_custom_integrations, same_service):
    info = scan("M61Sx")
    rx = MagicMock(uuid=RX, handle=2, properties=["notify"], descriptors=[])
    tx = MagicMock(uuid=TX, handle=3, properties=["write-without-response"], descriptors=[])
    services = [
        MagicMock(
            uuid=SERVICE.upper(), handle=1, characteristics=[rx, tx] if same_service else [rx]
        )
    ]
    if not same_service:
        services.append(MagicMock(uuid="other", handle=4, characteristics=[tx]))
    other = scan(None, peripheral="receiver")
    other.source = "other"
    other.rssi = -40
    client = MagicMock(
        is_connected=True,
        get_services=AsyncMock(),
        disconnect=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )
    client.services.__iter__.return_value = services
    client.services.get_service.side_effect = lambda uuid: next(
        s for s in services if s.uuid == uuid
    )
    client.start_notify.side_effect = lambda target, callback: callback(
        target, bytearray(b"private")
    )
    async_setup_support_logs(hass)
    logging.getLogger("bleak").warning("PropertiesChanged ManufacturerData=%r", other.manufacturer_data)
    with (
        patch(
            f"{BLE}.get_service_info_snapshots_by_address",
            return_value=[(info, True), (other, True)],
        ),
        patch(
            "custom_components.adjustable_bed.support_bundle.get_discovered_service_info",
            # The scanner with the local name may disappear mid-capture.
            return_value=[other] if same_service else [other, info],
        ),
        patch(
            f"{BLE}.select_adapter",
            return_value=AdapterSelectionResult(
                device=info.device,
                source="local",
                rssi=-104,
                connectable=True,
                available_sources=["local"],
            ),
        ),
        patch(f"{BLE}.establish_connection", return_value=client),
        patch(f"{BLE}.bluetooth.async_scanner_count", return_value=1),
    ):
        report = await generate_support_bundle(
            hass, address=ADDRESS, capture_duration=0, include_logs=True
        )
    assert not report["errors"]
    bluetooth = report["bluetooth"]
    assert bluetooth["last_advertisement"]["delavender_scan"]["shared_gatt_match"] is same_service
    sources = bluetooth["advertisements_by_source"]
    assert sources[0]["delavender_scan"]["model_prefix"] == "M61S"
    assert "delavender_scan" not in sources[1]
    assert all(not row["manufacturer_data"] for row in sources)
    nearby = bluetooth["nearby_devices"]["devices"][0]
    assert not nearby["manufacturer_data"]
    assert "manufacturer_id:1643" not in nearby["detection"]["signals"]
    assert nearby["detection"]["bed_type"] != "okin_handle"
    assert report["gatt_summary"]["notifiable_characteristics"] == [RX]
    assert report["gatt_summary"]["writable_characteristics"] == [TX]
    client.start_notify.assert_awaited_once()
    client.stop_notify.assert_awaited_once_with(rx)
    client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    assert report["notifications"][0]["data_hex"] == "**REDACTED**"
    assert report["device"]["pairing"]["paired"]
    assert "ManufacturerData" not in report["device"]["backend_details"]["props"]
    bundle = json.dumps(report)
    for marker in ("abcde", "6162636465", "70726976617465"):
        assert marker not in bundle


async def test_identity_stays_out_of_diagnostics_and_history(
    hass,
    enable_custom_integrations,
    mock_config_entry,
    monkeypatch,
):
    info = scan("D4-demo", peripheral="unrelated")
    assert not capture_device_info(info).manufacturer_data
    assert not _nearby_device_snapshot(info, ADDRESS)["manufacturer_data"]
    assert "abcde" not in sanitize_log_message(repr(info))
    coordinator = AdjustableBedCoordinator(hass, mock_config_entry)
    hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = coordinator
    with patch(
        "custom_components.adjustable_bed.diagnostics.find_service_info_by_address",
        return_value=(info, True),
    ):
        entry = await async_get_config_entry_diagnostics(hass, mock_config_entry)
    assert entry["advertisement"]["delavender_scan"]["app_type"] == 0
    assert not entry["advertisement"]["manufacturer_data_keys"]
    log = DiscoveryLog(hass)
    previous = [
        {
            "address": "11:22:33:44:55:66",
            "name": "M33S",
            "manufacturer_data": {"0x066B": "6162636465"},
        }
    ]
    monkeypatch.setattr(log._store, "async_load", AsyncMock(return_value={"entries": previous}))
    await log.async_record(
        address=ADDRESS,
        name=info.name,
        bed_type=None,
        confidence=0,
        service_uuids=[],
        manufacturer_data=info.manufacturer_data,
        signals=[],
    )
    assert [row["manufacturer_data"] for row in await log.async_all()] == [{}, {}]
