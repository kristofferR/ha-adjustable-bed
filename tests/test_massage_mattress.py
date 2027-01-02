"""Massage Mattress selection, passive readings and connection boundaries."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError
from dbus_fast import Variant
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import detection, support_bundle
from custom_components.adjustable_bed.beds.massage_mattress import MassageMattressController
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import massage_mattress as wire
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.diagnostic_payloads import public_advertisement_records
from custom_components.adjustable_bed.diagnostics import async_get_config_entry_diagnostics
from custom_components.adjustable_bed.discovery_log import async_get_discovery_log
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from custom_components.adjustable_bed.support_bundle import _nearby_device_snapshot
from custom_components.adjustable_bed.support_logs import sanitize_log_message
from custom_components.adjustable_bed.unsupported import capture_device_info
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests import massage_mattress_vectors as v
from tests.form_helpers import answer_app, select_options

BED = "massage_mattress"
NAME = "Massage_Mat_N_4415"
ADDRESS = "AA:BB:CC:DD:EE:FF"
SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"


@pytest.mark.parametrize(("raw", "expected"), v.REPORTS)
def test_incoming_reports(raw, expected):
    assert wire.parse(bytes.fromhex(raw)) == expected


def test_truncated_status_and_bad_history_are_not_readings():
    data = bytes.fromhex(v.ACTIVE)
    for end in range(len(data)):
        assert wire.parse(data[:end]) is None
    assert wire.parse(bytes.fromhex(v.HISTORY.replace("1b0103", "1b0230"))) is None


def _advertise(info, local_name=NAME, name="Mattress", services=()):
    info.name = local_name or NAME
    info.device.name = name
    info.advertisement.local_name = local_name
    info.advertisement.platform_data = ("local",)
    info.service_uuids = list(services)
    return info


def test_both_names_required_but_no_manufacturer_or_service(mock_bluetooth_service_info):
    for prefix in ("", "Example "):
        info = _advertise(mock_bluetooth_service_info, prefix + NAME)
        assert detection.detect_new_bed(info).bed_type == BED
    for packet, system in [(None, NAME), (NAME, ""), (NAME, None), (NAME.lower(), NAME)]:
        info = _advertise(mock_bluetooth_service_info, packet, system)
        assert detection.detect_new_bed(info).bed_type != BED
    info = _advertise(mock_bluetooth_service_info, services=(SERVICE,))
    known, new = detection.detect_bed_type_detailed(info), detection.detect_new_bed(info)
    assert known.bed_type == new.bed_type != BED
    assert BED not in (known.ambiguous_types or ())
    assert BED in (new.ambiguous_types or ())
    info.advertisement.platform_data = ()
    assert BED not in (detection.detect_new_bed(info).ambiguous_types or ())


@pytest.mark.usefixtures("mock_coordinator_connected", "enable_custom_integrations")
async def test_discovery_explains_read_only_profile(hass, mock_bluetooth_service_info):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=_advertise(mock_bluetooth_service_info)
    )
    assert result["step_id"] == "bluetooth_disambiguate"
    assert "Massage Mattress app (read-only)" in select_options(result, "bed_type_choice")[BED]
    flow = hass.config_entries.flow
    result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
    while result["type"] == "form":
        assert result["step_id"] in ("bluetooth_confirm", "finish_settings")
        fields = {str(key) for key in result["data_schema"].schema}
        assert not fields & {"motor_count", "has_massage", "read_positions", "timing"}
        result = await flow.async_configure(result["flow_id"], result["data_schema"]({}))
    assert result["type"] == "progress"
    flow.async_abort(result["flow_id"])


@pytest.fixture
async def home(hass, mock_bleak_client, mock_coordinator_connected, enable_custom_integrations):
    client = mock_bleak_client
    client.services = FakeServices(case(BED)[1])
    client.name = NAME
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    data = {"address": ADDRESS, "bed_type": BED, "name": "Mattress", "preferred_adapter": "auto"}
    profile = setup_profile_for(data)
    assert profile and not profile.questions
    assert standalone_only_app(BED) == "Massage Mattress"
    entry = MockConfigEntry(
        domain=DOMAIN, title="Mattress", unique_id=ADDRESS, data={**data, **profile.settled(data)}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert await coordinator.async_connect()
    assert isinstance(coordinator.controller, MassageMattressController)
    rows = {
        row.unique_id.removeprefix(f"{ADDRESS}_").removeprefix("controller_sensor_"): row
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    yield coordinator, client, rows
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_selected_profile_hides_aliased_id_in_report_link(hass, mock_bluetooth_service_info):
    info = _advertise(mock_bluetooth_service_info, "HMSoft", "HMSoft", (SERVICE,))
    info.manufacturer_data = {0x1234: b"private receiver id"}
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
    assert result["step_id"] == "bluetooth_disambiguate"
    result = await flow.async_configure(result["flow_id"], {"bed_type_choice": "show_all"})
    result = await answer_app(hass, result, BED)
    assert result["step_id"] == "finish_settings"
    link = result["description_placeholders"]["report_note"]
    assert "misidentified-bed.yml" in link
    assert "0x1234" not in link
    assert b"private receiver id".hex() not in link
    flow.async_abort(result["flow_id"])


async def test_reports_reach_entities_and_end_with_the_link(hass, home, caplog):
    coordinator, client, rows = home
    controller = coordinator.controller
    channel, callback = client.start_notify.await_args.args
    assert channel.uuid == wire.NOTIFY
    assert not any(
        row.domain in {"cover", "number", "select", "light", "switch"} for row in rows.values()
    )
    assert rows["massage_mattress_firmware"].disabled_by
    assert rows["massage_mattress_history"].disabled_by
    caplog.set_level("DEBUG", logger="custom_components.adjustable_bed")

    def state(name):
        return hass.states.get(rows["massage_mattress_" + name].entity_id).state.removesuffix(".0")

    def values():
        return [state(key) for key in ("program", "intensity", "timer", "time")]

    async def send(raw):
        callback(channel, bytearray.fromhex(raw))
        await hass.async_block_till_done()

    assert values() == ["unknown"] * 4
    await send(v.ACTIVE)
    assert values() == ["Full body", "2", "30", "601"]
    await send(v.TWIST)
    await send(v.IGNORED)
    assert values() == ["Twist", "3", "10", "601"]
    await send(v.OFF)
    assert values() == ["Off", "unknown", "unknown", "601"]
    await send(v.IDLE)
    assert values() == ["Off", "unknown", "unknown", "0"]
    await send(v.VERSION)
    await send(v.HISTORY)
    diagnostics = {
        spec.key: AdjustableBedControllerStateSensor(coordinator, spec)
        for spec in controller.controller_state_sensor_specs
        if not spec.entity_registry_enabled_default
    }
    assert diagnostics["massage_mattress_firmware"].native_value == "v1.2.10"
    history = diagnostics["massage_mattress_history"]
    assert history.native_value == "2027-01-03"
    assert history.extra_state_attributes["massage_daily_minutes"]["2027-01-02"]["Twist"] == 264
    assert v.HISTORY not in caplog.text
    for redact in (redact_data, redact_bundle):
        assert "2027-01-02" not in str(redact(dict(coordinator.controller_state)))
    await controller.stop_notify()
    client.stop_notify.assert_awaited_once_with(channel)
    await send(v.ACTIVE)
    assert values() == ["unknown"] * 4
    assert history.native_value is None
    assert history.extra_state_attributes.get("massage_daily_minutes") is None


async def test_every_mode_level_and_duration(hass, home):
    _, client, rows = home
    channel, callback = client.start_notify.await_args.args
    programs = ("Lower body", "Back", "Sleep", "Full body", "Stretch", "Wave", "Support", "Twist")
    for mode, program in enumerate(programs, 1):
        for intensity in (1, 2, 3):
            for timer in (1, 2, 3):
                data = bytearray.fromhex(v.ACTIVE)
                data[10:13] = bytes((mode, intensity, timer))
                callback(channel, data)
                await hass.async_block_till_done()
                for key, expected in (
                    ("program", program),
                    ("intensity", str(intensity)),
                    ("timer", str(10 * timer)),
                ):
                    value = hass.states.get(rows["massage_mattress_" + key].entity_id)
                    assert value.state.removesuffix(".0") == expected


async def test_reconnects_only_after_an_unexpected_drop(hass, home):
    coordinator, client, rows = home
    channel, first = client.start_notify.await_args.args
    client.is_connected = False
    coordinator._on_disconnect(client)
    timer = coordinator._reconnect_timer
    assert timer is not None
    timer.cancel()
    coordinator._schedule_auto_reconnect()
    await coordinator._reconnect_task
    assert client.start_notify.await_count == 2
    _, second = client.start_notify.await_args.args
    second(channel, bytearray.fromhex(v.ACTIVE))
    first(channel, bytearray.fromhex(v.OFF))
    await hass.async_block_till_done()
    assert hass.states.get(rows["massage_mattress_program"].entity_id).state == "Full body"
    assert await coordinator.async_disconnect()
    assert coordinator._reconnect_timer is None


async def test_all_subscriptions_and_failure_cleanup(mock_bleak_client):
    client = mock_bleak_client
    channels = [
        SimpleNamespace(uuid=wire.NOTIFY, properties=[prop])
        for prop in ("notify", "indicate", "write")
    ]
    client.services = [SimpleNamespace(characteristics=[ch]) for ch in channels]
    client.start_notify = AsyncMock(side_effect=[None, BleakError("second subscription failed")])
    client.stop_notify = AsyncMock()
    coordinator = Mock(client=client, connection_generation=1)
    controller = MassageMattressController(coordinator)
    with pytest.raises(BleakError):
        await controller.start_notify()
    client.stop_notify.assert_awaited_once_with(channels[0])
    client.start_notify = AsyncMock()
    await controller.start_notify()
    await controller.start_notify()
    assert [call.args[0] for call in client.start_notify.await_args_list] == channels[:2]
    sender, callback = client.start_notify.await_args.args
    coordinator.connection_generation += 1
    raw = Mock()
    controller.set_raw_notify_callback(raw)
    callback(sender, bytearray.fromhex(v.ACTIVE))
    raw.assert_not_called()
    await controller.stop_notify()
    client.services = client.services[-1:]
    with pytest.raises(BedNotConnectedError):
        await controller.start_notify()


@pytest.mark.parametrize("configured", [True, False])
async def test_diagnostics_hide_even_truncated_usage_reports(hass, configured):
    owner = SimpleNamespace(bed_type=BED, address=ADDRESS, controller=None) if configured else None
    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=owner)
    for sample in (v.HISTORY, v.ONE_DAY[:-2]):
        await runner._handle_notification(wire.NOTIFY, bytes.fromhex(sample))
        assert runner._notifications[-1].data_hex == REDACTED
    await runner._handle_notification(wire.NOTIFY, bytes.fromhex(v.VERSION))
    assert runner._notifications[-1].data_hex == v.VERSION


async def test_receiver_identity_hidden_in_every_scanner_and_backend_copy(
    hass, mock_bluetooth_service_info
):
    info = _advertise(mock_bluetooth_service_info)
    info.name = "Alias"
    info.manufacturer_data = {0x1234: b"private receiver id"}
    assert not capture_device_info(info).manufacturer_data
    assert not _nearby_device_snapshot(info, info.address)["manufacturer_data"]
    runner = BLEDiagnosticRunner(hass, info.address)
    runner._advertisement_snapshots = [(info, True)]
    other = _advertise(Mock(address=info.address), local_name="other")
    other.manufacturer_data = info.manufacturer_data
    other.service_data = {}
    snapshot = runner._service_info_snapshot_to_dict(other, False, selected_for_connection=False)
    assert not snapshot["manufacturer_data"]
    details = {"props": {"ManufacturerData": info.manufacturer_data, "Paired": True}}
    assert runner._extract_backend_details(details) == {"props": {"Paired": True}}
    assert "private receiver id" not in sanitize_log_message(
        f"{NAME} manufacturer_data={info.manufacturer_data}"
    )
    info.advertisement.local_name = "Other"
    assert capture_device_info(info).manufacturer_data == info.manufacturer_data
    assert not public_advertisement_records(info, bed_type=BED)


@pytest.mark.parametrize(
    ("company", "prefix"),
    [(4660, b""), (4660, b"\xc0\xff\x7f"), (65535, b"\xc0\xff\x7f")],
)
def test_unnamed_manufacturer_change_hides_id(company, prefix):
    data = Variant("a{qv}", {company: Variant("ay", prefix + b"private receiver id")})
    message = f"PropertiesChanged {{'ManufacturerData': {data!r}}}"
    assert "private receiver id" not in sanitize_log_message(message)
    empty = "BluetoothServiceInfoBleak(manufacturer_data={}, rssi=-60)"
    assert sanitize_log_message(empty) == empty


@pytest.mark.parametrize("configured", [False, True])
async def test_stronger_alias_does_not_publish_receiver_id(hass, monkeypatch, configured):
    def snapshot(name, rssi):
        info = _advertise(
            Mock(address=ADDRESS, rssi=rssi, source=str(rssi), connectable=True),
            name,
            name,
            (SERVICE,),
        )
        info.manufacturer_data = {4660: b"private receiver id"}
        info.service_data = {}
        return info

    snapshots = [snapshot("Alias", -20)]
    if not configured:
        snapshots.append(snapshot(NAME, -60))
    monkeypatch.setattr(support_bundle, "get_discovered_service_info", Mock(return_value=snapshots))
    inventory = support_bundle._build_nearby_device_inventory(
        hass, ADDRESS, target_bed_type=BED if configured else None
    )
    assert inventory["devices"][0]["name"] == "Alias"
    assert not inventory["devices"][0]["manufacturer_data"]


async def test_alias_hidden_in_other_bed_inventory_and_old_discovery_log(
    hass, home, mock_bluetooth_service_info, monkeypatch
):
    coordinator, _, _ = home
    alias = _advertise(mock_bluetooth_service_info, "Alias", "Alias", (SERVICE,))
    alias.address = ADDRESS
    alias.manufacturer_data = {4660: b"private receiver id"}
    monkeypatch.setattr(support_bundle, "get_discovered_service_info", Mock(return_value=[alias]))
    inventory = support_bundle._build_nearby_device_inventory(hass, "00:11:22:33:44:55")
    assert not inventory["devices"][0]["is_target"]
    assert not inventory["devices"][0]["manufacturer_data"]
    raw = BLEDiagnosticRunner(hass, ADDRESS)
    assert not raw._service_info_snapshot_to_dict(alias, True, selected_for_connection=True)[
        "manufacturer_data"
    ]
    await async_get_discovery_log(hass).async_record(
        name="Alias",
        address=ADDRESS,
        service_uuids=[SERVICE],
        manufacturer_data=alias.manufacturer_data,
        bed_type="octo",
        confidence=0.5,
        signals=["shared service"],
    )
    result = await async_get_config_entry_diagnostics(hass, coordinator.entry)
    assert not result["auto_discovery_log"][0]["manufacturer_data"]
