"""AI智眠 1.2.8 discovery-only vectors, split by the host Bluetooth stack."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest
from bleak.backends.device import BLEDevice
from bluetooth_data_tools import parse_advertisement_data
from dbus_fast import Variant
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS

from custom_components.adjustable_bed.beds.kaidi.protocol import extract_kaidi_advertisement
from custom_components.adjustable_bed.beds.leggett.gen2_profiles import compute_product_id
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.diagnostic_payloads import public_manufacturer_data
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.discovery_log import DiscoveryLog
from custom_components.adjustable_bed.profiles.ai_zhimian import scan_hints
from custom_components.adjustable_bed.redaction import redact_bundle
from custom_components.adjustable_bed.support_bundle import _nearby_device_snapshot
from custom_components.adjustable_bed.support_logs import sanitize_log_message
from custom_components.adjustable_bed.support_report import _get_bluetooth_info
from custom_components.adjustable_bed.unsupported import capture_device_info

SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
OTHER_SERVICE = "00003000-0606-0505-0404-030302020101"
TAGGED = "1972 123456789abc 0410 000000{}00000000 1100 0102030405060708090a0b0c0d0e0f10"
SHORT_ID = "06d5 b1b2b3b4b5 0102030405060708090a0b0c0d0e0f10111213"


def manufacturer(raw: str) -> dict[int, bytes]:
    record = bytes.fromhex(raw)
    packet = bytes((len(record) + 1, 0xFF)) + record
    return dict(parse_advertisement_data((packet,)).manufacturer_data)


@pytest.mark.parametrize(
    ("record", "version"),
    [
        ("ffffc00000880000", 44),
        ("ffffc00000580000", 412),
        ("ffffc00000480000", None),  # Would need the previous zone count.
        ("ffffc00000900000", 46),
        ("ffffc00000100000", None),  # Version 43 is specific to the tagged record.
        (TAGGED.format("48"), 46),
        (TAGGED.format("58"), 412),
        (TAGGED.format("50"), None),
        (TAGGED.format("10"), 43),
        (TAGGED.format("10").replace("0410", "0010"), None),
        (SHORT_ID, None),
    ],
)
def test_only_report_versions_proven_by_one_packet(mock_bluetooth_service_info, record, version):
    info = mock_bluetooth_service_info
    info.name = "miF-example"
    info.service_uuids = [SERVICE.upper()]
    info.manufacturer_data = manufacturer(record)
    hints = scan_hints(info)["ai_zhimian_scan"]
    assert hints == {
        "app_candidate": "AI智眠", "protocol_version": 3,
        **({"bed_version": version} if version else {}),
    }
    assert not public_manufacturer_data(info.manufacturer_data)


@pytest.mark.parametrize(
    ("name", "expected"),
    [("YZM-B2ab", 112), ("XG0-4C", 412), ("yzm-3A-99", 310), ("YZM-38", 38),
     ("YZM-", None), ("XG0-3-17", None)],
)
def test_shared_name_hint_needs_service_and_yields_to_records(mock_bluetooth_service_info, name, expected):
    info = mock_bluetooth_service_info
    info.name = name
    assert not scan_hints(info)
    info.service_uuids = [OTHER_SERVICE]
    hints = scan_hints(info)["ai_zhimian_scan"]
    assert hints.get("bed_version") == expected and hints["protocol_version"] == 2
    info.name = "MIF-4C"
    assert scan_hints(info)["ai_zhimian_scan"] == {"app_candidate": "AI智眠"}
    info.manufacturer_data = manufacturer("ffffc00000880000") | manufacturer(TAGGED.format("48"))
    assert scan_hints(info)["ai_zhimian_scan"] == {"app_candidate": "AI智眠", "protocol_version": 3}
    info.name = "unrelated"
    assert not scan_hints(info)


@pytest.mark.parametrize("record", [SHORT_ID, TAGGED.format("48"), "ffffc00000880000", ""])
async def test_browse_a_candidate_without_creating_an_entry(
    hass, enable_custom_integrations, mock_bluetooth_service_info, caplog, record,
):
    info = mock_bluetooth_service_info
    info.name = "MIF-demo"
    info.service_uuids = [SERVICE]
    info.manufacturer_data = manufacturer(record) if record else {}
    caplog.set_level("DEBUG", logger="custom_components.adjustable_bed")
    with patch(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
        side_effect=[[], [info]],
    ):
        start = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        browse = await hass.config_entries.flow.async_configure(
            start["flow_id"], user_input={CONF_ADDRESS: "diagnostic"},
        )
        picker = browse["data_schema"].schema[CONF_ADDRESS]
        label = picker.config["options"][0]["label"]
        assert "MIF-demo" in label and "AI智眠?" in label
        done = await hass.config_entries.flow.async_configure(
            browse["flow_id"], user_input={CONF_ADDRESS: label},
        )
    assert done["reason"] == "diagnostic_browser_ready"
    assert done["description_placeholders"]["address"] == info.address
    assert not hass.config_entries.async_entries(DOMAIN)
    assert str(0xD506) not in caplog.text


async def test_reports_keep_scan_hint_but_never_the_receiver_record(
    hass, mock_config_entry, mock_coordinator_connected, enable_custom_integrations,
    mock_bluetooth_service_info, monkeypatch,
):
    info = mock_bluetooth_service_info
    info.name = "MIF-4C"
    info.service_uuids = [SERVICE]
    unrelated = {0xFFFF: b"AT", 6: b"other"}
    info.manufacturer_data = manufacturer(SHORT_ID) | unrelated
    assert 0xD506 in info.manufacturer_data
    assert capture_device_info(info).manufacturer_data == unrelated
    coordinator = AdjustableBedCoordinator(hass, mock_config_entry)
    hass.data.setdefault(DOMAIN, {})[mock_config_entry.entry_id] = coordinator
    runner = BLEDiagnosticRunner(hass, info.address)
    with patch(
        "custom_components.adjustable_bed.support_report.find_service_info_by_address",
        return_value=(info, True),
    ), patch(
        "custom_components.adjustable_bed.diagnostics.find_service_info_by_address",
        return_value=(info, True),
    ):
        entry = await async_get_config_entry_diagnostics(hass, mock_config_entry)
        report = await _get_bluetooth_info(hass, coordinator)
        snapshot = runner._service_info_snapshot_to_dict(info, True, selected_for_connection=True)
        nearby = _nearby_device_snapshot(info, info.address)
    for section in (entry["advertisement"], report["last_advertisement"], snapshot):
        assert section["ai_zhimian_scan"] == {"app_candidate": "AI智眠", "protocol_version": 3}
    assert entry["advertisement"]["manufacturer_data_keys"] == list(unrelated)
    for section in (report["last_advertisement"], snapshot, nearby):
        assert set(section["manufacturer_data"]) == {"65535", "6"}

    log = DiscoveryLog(hass)
    old = {f"0x{k:04X}": v.hex() for k, v in info.manufacturer_data.items()}
    previous = [{"address": "AA:BB:CC:11:22:33", "manufacturer_data": old}]
    monkeypatch.setattr(log._store, "async_load", AsyncMock(return_value={"entries": previous}))
    await log.async_record(
        address=info.address, name=None, service_uuids=[], bed_type=None, confidence=0,
        manufacturer_data=info.manufacturer_data, signals=[],
    )
    entries = await log.async_all()
    assert len(entries) == 2
    assert all(set(item["manufacturer_data"]) == {"0xFFFF", "0x0006"} for item in entries)
    assert "b1b2b3b4b5" not in json.dumps([entries, entry, report, snapshot, nearby], default=str)
    runner._selected_ble_device = BLEDevice(info.address, info.name, {
        "props": {"ManufacturerData": info.manufacturer_data, "Paired": True},
    })
    bundle = redact_bundle({"device": runner._build_device_section(info), "advertisement": snapshot})
    props = bundle["device"]["backend_details"]["props"]
    assert props["Paired"] and set(props["ManufacturerData"]) == {"65535", "6"}
    assert "b1b2b3b4b5" not in json.dumps(bundle)

    info.device.name = "miF-extra"
    info.name = "other"
    runner._advertisement_snapshots.append((info, True))
    for channel in ("ffe1", "ffe2"):
        await runner._handle_notification(f"0000{channel}-0000-1000-8000-00805f9b34fb", b"sample")
        assert runner._notifications[-1].data_hex == "**REDACTED**"


@pytest.mark.parametrize("prefix", ["babe1111", "5850", "4350"])
async def test_receiver_id_is_not_another_beds_signature(hass, mock_bluetooth_service_info, prefix):
    info = mock_bluetooth_service_info
    info.name = "MIF-demo"
    info.service_uuids = [OTHER_SERVICE]
    # A Gen2 product ID at the end must not make XP/CP inside the identifier a match.
    info.manufacturer_data = manufacturer("06d5" + prefix.ljust(40, "a") + "07000000")
    assert compute_product_id(info.manufacturer_data) is None
    assert compute_product_id(info.manufacturer_data | {0x092D: b"XP\x05\0\0\0"}) == 5
    runner = BLEDiagnosticRunner(hass, info.address)
    bundle = redact_bundle({
        "detection": runner._build_detection_section(info),
        "advertisement": runner._service_info_snapshot_to_dict(info, True, selected_for_connection=True),
    })
    assert bundle["detection"]["manufacturer_id"] is None
    assert not bundle["detection"]["supported_match"]
    assert bundle["advertisement"]["ai_zhimian_scan"]["protocol_version"] == 3
    assert prefix.ljust(40, "a") not in json.dumps(bundle)


def test_receiver_id_cannot_become_a_kaidi_room():
    private = manufacturer(SHORT_ID.replace("b1b2b3b4b5", "c0ff01e4e5"))
    assert extract_kaidi_advertisement(private) is None
    public = manufacturer("ffffc0ff017856341281010000000000000000")
    ad = extract_kaidi_advertisement(private | public)
    assert ad is not None and ad.room_id == 0x12345678


def test_log_records_distinguish_receivers_with_the_same_company():
    def dbus(data):
        wrapped = Variant("a{qv}", {key: Variant("ay", payload) for key, payload in data.items()})
        return f"PropertiesChanged {{'ManufacturerData': {wrapped!r}}}"

    kaidi = {65535: bytes.fromhex("c0ff017856341281010000000000000000")}
    assert sanitize_log_message(dbus(kaidi)) == dbus(kaidi)
    message = f"BluetoothServiceInfoBleak(manufacturer_data={kaidi!r}, source='AA:06:CC:DD:EE:FF')"
    assert sanitize_log_message(message) == message
    assert sanitize_log_message(message + ", other={6: 0}") == message + ", other={6: 0}"
    for record in (SHORT_ID, TAGGED.format("48"), "ffffc00000880000"):
        company, payload = next(iter(manufacturer(record).items()))
        assert "REDACTED" in sanitize_log_message(dbus({company: payload}))
        for key in (hex(company), str(company)):
            text = f"ManufacturerData: {{{key}: {payload!r}}}"
            assert sanitize_log_message(text) == "Bluetooth advertisement data **REDACTED**"
        combined = f"ManufacturerData: {{1: b'public', '{company}': {payload!r}}}"
        assert "REDACTED" in sanitize_log_message(combined)
        bluez = f"{{'ManufacturerData': <Variant ('a{{qv}}', {{2: b'}}', {company}: {payload!r}}})>}}"
        assert "REDACTED" in sanitize_log_message(bluez)
    assert "sample" not in sanitize_log_message("ManufacturerData: {0xD506: <Variant sample>}")
