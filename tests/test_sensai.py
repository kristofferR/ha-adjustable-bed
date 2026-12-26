"""SensAI 1.9 (21) catalog, shared carrier, app-specific receive boundaries and HA routes."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.backends.device import BLEDevice
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.sensai import protocol
from custom_components.adjustable_bed.beds.sensai.controller import SensaiController
from custom_components.adjustable_bed.beds.sensai.transport import resolve_receiver
from custom_components.adjustable_bed.codec import stareep_mi
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import sensai as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.setup_questions import setup_profile
from scripts import wire_contract, wire_store
from scripts.wire_beds.sensai import MODELS, SLOTS, Mattress
from scripts.wire_beds.stareep import _mi_items, _mi_report
from tests.entity_sends import scenario
from tests.sensai_vectors import VECTORS, WHOLE
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings_input
from tests.test_detection import _make_service_info
from tests.test_setup_routes import ADDRESS, _typed


def test_all_frozen_records_use_the_mi_carrier():
    """Home Assistant sends the app's frames, except the four that the app gets wrong."""
    assert len(VECTORS) == 234
    assert {row for row, _, _ in VECTORS} == set(range(1, 130))
    for row, plain, wire in VECTORS:
        packet = bytes.fromhex(plain)
        assert packet[0] == len(packet) == packet[1] + 1
        assert stareep_mi.frame(packet[2:]).hex() == WHOLE.get(wire, wire), row
    assert WHOLE.keys() <= {wire for _, _, wire in VECTORS}


def test_notification_dispatch_and_malformed_record_boundary():
    stream = stareep_mi.SensaiNotifications()
    packet = _mi_report(b"\x75\x01\x02", b"", b"\x8d\x01")
    assert stream.feed(packet[1:]) == ()
    assert stream.feed(packet) == ()
    assert stream.feed(packet[:20]) == ()
    assert stream.feed(packet[20:]) == ((0x75, b"\x01\x02"),)
    assert stream.feed(packet[:3]) == ()
    assert stream.feed(bytes(253)) == ()
    assert stream.feed(packet[3:]) == ()
    # A new header resets the buffer. A short continuation can dispatch with a bad CRC.
    assert stream.feed(packet[:20]) == ()
    assert stream.feed(bytes([packet[-1] ^ 1])) == ((0x75, b"\x01\x02"),)


def test_receiver_reports_edited_tiles_and_firmness_after_refresh():
    bed = Mattress(
        scenario(
            "sensai",
            entry_data={"ble_device_name": "H126-012"},
            receiver_options={"motors": 4, "volume": 98},
        )
    )
    bed.replies(bytes.fromhex("3400"))
    before = bed.pressure.copy()
    bed.replies(_mi_items(protocol.firmness(98, 6, {2, 10}, 95))[0])
    bed.replies(_mi_items(protocol.warmth(16, 42, 480))[0])
    settings = [item for group in bed.replies(bytes.fromhex("3400")) for item in group]
    # Left waist and right hip have different word positions on write and read.
    before[3] = before[11] = 95
    assert bytes([98]) + b"".join(n.to_bytes(2, "big") for n in before) in settings
    assert bytes.fromhex("6610000000000000002a01e0") in settings
    assert bytes.fromhex("6620000000000000001e0000") in settings


def test_profile_and_discovery():
    assert MODELS.keys() - {"MM", "other"} == app.MODELS
    setup = setup_profile("sensai")
    assert setup and setup.seed and setup.validate
    for model, flags in MODELS.items():
        name = {"MM": "MM_010", "other": "H-other"}.get(model, model + "-012")
        fields = setup.seed(MagicMock(), {}, _make_service_info(name=name))
        assert fields == {"ble_device_name": name} and setup.validate(fields) == {}
        profile = app.identify(name)
        assert profile and profile.model == model
        assert profile.sides == (("left",) if "a" in flags else ("left", "right"))
        assert (profile.motors, profile.heat, profile.rates, profile.vibration) == tuple(
            f in flags for f in "cdeg"
        )
        assert profile.knead == bool(set(flags) & set("gh"))
        assert profile.alarms == (not profile.knead and model != "MM")
        zones = (
            (6 if ("f" in flags) == ("a" in flags) else 3)
            if "b" in flags or model == "other"
            else 0
        )
        assert len(profile.zones) == zones
        result = detect_bed_type_detailed(
            _make_service_info(name=name, service_uuids=[app.SERVICE] if model == "other" else [])
        )
        assert "sensai" in (result.bed_type, *(result.ambiguous_types or ())), model
    for name in ("", "T21-1", "m61s-1", " H126", None):
        assert setup.validate({"ble_device_name": name}) == {"ble_device_name": "sensai_name"}
        assert app.identify(name) is None
    assert app.identify("MM-123").model == "other"
    result = detect_bed_type_detailed(_make_service_info(name="H-other"))
    assert "sensai" not in (result.bed_type, *(result.ambiguous_types or ()))


def receiver(client, name):
    rx = MagicMock(uuid=app.NOTIFY, properties=("notify",), handle=8)
    tx = MagicMock(uuid=app.WRITE, properties=("write", "read"), handle=7)
    services = MagicMock()
    services.__iter__.return_value = [SimpleNamespace(uuid=app.SERVICE, characteristics=[rx, tx])]
    client.services = services
    client.address = ADDRESS
    client._connected_device = BLEDevice(ADDRESS, name, {})
    return tx, rx


def test_verify_unique_service_and_roles(mock_bleak_client):
    client = mock_bleak_client
    tx, rx = receiver(client, "M61S")
    assert resolve_receiver(client, ADDRESS) == (tx, rx)
    with pytest.raises(BedNotConnectedError):
        resolve_receiver(client, "01:02:03:04:05:06")
    (service,) = client.services
    service.characteristics.append(rx)
    with pytest.raises(BedNotConnectedError):
        resolve_receiver(client, ADDRESS)
    service.characteristics.pop()
    rx.properties = ["read"]
    with pytest.raises(BedNotConnectedError):
        resolve_receiver(client, ADDRESS)


@pytest.mark.parametrize("name", ["H126-012", "MM_012"])
async def test_setup_notifications_and_actions(
    name,
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    monkeypatch,
):
    client = mock_bleak_client
    mock_async_ble_device_from_address.return_value.name = name
    tx, rx = receiver(client, name)
    evidence, device = _fresh_gate("hci0", -55)
    device.address, device.name = ADDRESS, name
    monkeypatch.setattr(app, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(app, "CLOCK_DELAY", 0)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device))
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock())
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    result = await _typed(hass, "sensai")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        _settings_input(
            result,
            {"name": "Bed", "ble_device_name": name},
        ),
    )
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    client.write_gatt_char.assert_not_awaited()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    entry = result["result"]
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    bed = coordinator.controller
    assert isinstance(bed, SensaiController)
    assert not bed.supports_motor_control and bed.supports_stop_all is bed.profile.motors
    # The bed goes on without the link, so Stop opens a new one for it.
    assert bed.reconnect_for_explicit_stop is bed.profile.motors
    if bed.profile.motors:
        # Stareep's "End running" frame for the same receiver: all four motors.
        with patch.object(bed, "_send", AsyncMock()) as send:
            await bed.stop_all()
        assert send.await_args.args == (stareep_mi.STRETCH_STOP,)
    assert all(
        s.enforce_confirmation and not s.entity_registry_enabled_default
        for s in bed.controller_button_specs
        if s.config
    )
    registry = er.async_get(hass)

    def entity(key, domain=None):
        return next(
            (
                item
                for item in registry.entities.values()
                if item.config_entry_id == entry.entry_id
                and item.unique_id.endswith(key)
                and (domain is None or item.domain == domain)
            ),
            None,
        )

    assert entity("sensai_right_head") is None
    sent = client.write_gatt_char
    sent.assert_awaited_once_with(tx, protocol.SETTINGS, response=True)
    sent.reset_mock()
    notify = client.start_notify.await_args.args[1]

    def report(*items):
        packet = _mi_report(*items)
        for offset in range(0, len(packet), 20):
            notify(rx, bytearray(packet[offset : offset + 20]))

    if name == "MM_012":
        report(bytes.fromhex("e70001191a1b1c010201000100"))
        for side in ("left", "right"):
            await hass.services.async_call(
                "climate",
                "set_temperature",
                {
                    "entity_id": entity(f"sensai_{side}_pad").entity_id,
                    "hvac_mode": "heat_cool",
                    "temperature": 32,
                },
                blocking=True,
            )
        # The disabled side only powers on. The enabled side changes temperature.
        assert [_mi_items(call.args[1])[0] for call in sent.await_args_list] == [
            bytes.fromhex("e001ff"),
            bytes.fromhex("e10120"),
        ]
        await hass.config_entries.async_unload(entry.entry_id)
        return

    target = entity("sensai_left_head").device_id

    async def action(service, **fields):
        await hass.services.async_call(
            const.DOMAIN, service, {"device_id": target, **fields}, blocking=True
        )

    # A different tile cannot supply either half of this tile's settings.
    report(bytes.fromhex("66200000000000000021001e"))
    for timer, value in ((False, 42), (True, 60)):
        with pytest.raises(ServiceValidationError):
            await bed.heat("left", 0, timer, value)
    # An invalid replacement pair cannot authorize reusing the old 480-minute timer.
    for invalid_pair in ("000000", "2301e1"):
        report(bytes.fromhex("6610000000000000002301e0"))
        report(bytes.fromhex("661000000000000000" + invalid_pair))
        with pytest.raises(ServiceValidationError):
            await bed.heat("left", 0, False, 42)
        assert coordinator.controller_state["sensai_left_zone_1_temperature"] is None
        assert coordinator.controller_state["sensai_left_zone_1_timer"] is None
        assert coordinator.controller_state["sensai_left_zone_2_timer"] == 30
    sent.assert_not_awaited()

    zones = ["left_waist", "right_hip"]
    with pytest.raises(ServiceValidationError):
        await action("sensai_set_firmness", zones=zones, level=20)
    with pytest.raises(ServiceValidationError):
        await action("set_alarm", enabled=False, slot=1, mattress_side="right")
    sent.assert_not_awaited()
    report(bytes.fromhex("7242120000410e0000"), bytes.fromhex("8100000101"))
    await hass.async_block_till_done()
    assert entity("sensai_right_head") is not None
    assert coordinator.controller_state["sensai_right_heart_rate"] == 65
    assert "sensai_left_heart_rate" not in coordinator.controller_state
    report(b"\x63" + bytes(range(60)), b"\x62" + bytes(24), b"\x6b" + SLOTS)
    assert coordinator.controller_state["sensai_left_heart_rate"] == 66
    assert coordinator.controller_state["sensai_left_waist_pressure"] == 0x0607
    switch = entity("sensai_right_alarm_1", "switch")
    assert hass.states.get(switch.entity_id).state == "off"
    alarm = next(s for s in bed.controller_state_sensor_specs if s.key == "sensai_right_alarm_1")
    sensor = AdjustableBedControllerStateSensor(coordinator, alarm)
    assert sensor.native_value == "06:30 Mon Tue Wed Thu Fri"
    # A sibling was updated after composition, while this edit waited behind another write.
    async with bed.ble_lock:
        queued = asyncio.create_task(bed.set_alarm_slot("right", 0, True), eager_start=True)
        report(b"\x6b" + SLOTS[:-1] + b"\x01")
    with pytest.raises(ServiceValidationError):
        await queued
    sent.assert_not_awaited()
    report(b"\x6b" + SLOTS)

    async def heat(field, value):
        key = entity(f"sensai_left_zone_1_{field}").entity_id
        await hass.services.async_call(
            "number", "set_value", {"entity_id": key, "value": value}, blocking=True
        )

    report(bytes.fromhex("66100000000000000023001e"))
    async with bed.ble_lock:
        queued_heat = asyncio.create_task(bed.heat("left", 0, False, 42), eager_start=True)
        report(bytes.fromhex("66100000000000000023002d"))
    with pytest.raises(ServiceValidationError):
        await queued_heat
    sent.assert_not_awaited()
    await heat("temperature", 42)
    await heat("timer", 60)
    assert [_mi_items(call.args[1])[0] for call in sent.await_args_list] == [
        bytes.fromhex("6610ffffffffffffff2a002d"),
        bytes.fromhex("6610ffffffffffffff2a003c"),
    ]
    sent.reset_mock()

    await action("sensai_set_firmness", zones=zones, level=20)
    report(b"\x8b" + bytes(40))
    await action("sensai_set_firmness", zones=zones, level=20)
    await action(
        "sensai_set_sleep_window", mattress_side="right", start_time="22:15", end_time="07:30"
    )
    await action(
        "set_alarm",
        enabled=True,
        slot=1,
        mattress_side="right",
        time="21:45",
        weekdays=["sunday", "monday"],
    )
    await hass.async_block_till_done()
    assert hass.states.get(switch.entity_id).state == "on"
    assert sensor.native_value == "21:45 Mon Sun"
    items = [_mi_items(call.args[1])[0] for call in sent.await_args_list]
    assert items[:-1] == [
        b"\x62" + b"\xff" * 10 + b"\x00\x14" + b"\xff" * 6 + b"\x00\x14" + b"\xff" * 4,
        b"\x8b" + b"\xff" * 40 + bytes.fromhex("000008080014"),
        bytes.fromhex("58ffffffff071e160f"),
        bytes.fromhex("6b01152d41") + SLOTS[4:],
    ]
    assert items[-1][0] == 0x12

    # A stale report is suppressed only until the echo or the local feedback timeout.
    head = entity("sensai_left_head")
    sent.reset_mock()
    report(bytes.fromhex("55") + bytes(14))
    for echo in (True, False):
        level = 7 if echo else 12
        await hass.services.async_call(
            "number", "set_value", {"entity_id": head.entity_id, "value": level}, blocking=True
        )
        sent.assert_awaited_once_with(tx, protocol.motor("left", "head", level), response=True)
        feedback = b"\x55" + bytes(6) + bytes([level]) + bytes(7)
        report(feedback)
        assert coordinator.controller_state["sensai_left_head"] == (0 if echo else 7)
        if echo:
            report(bytes.fromhex("5b001800"), feedback)
        else:
            loop = asyncio.get_running_loop()
            with patch.object(loop, "time", return_value=loop.time() + app.SETTING_PENDING):
                report(feedback)
        assert coordinator.controller_state["sensai_left_head"] == level
        sent.reset_mock()

    report(bytes.fromhex("8100000000"))
    await hass.async_block_till_done()
    assert not bed.controller_button_available("sensai_right_preset_7")
    assert entity("sensai_right_head") is None
    await hass.config_entries.async_unload(entry.entry_id)
    report(bytes.fromhex("8100000101"))
    assert bed.motor_count is None


@pytest.mark.parametrize(
    ("instant", "local"), [(0, "2026-01-02 03:04:05"), (1, "2026-07-16 02:19:56")]
)
def test_two_way_wire(instant, local):
    store = wire_store.load(family="sensai")
    base = datetime.fromisoformat(local).replace(tzinfo=timezone(timedelta(hours=8)))
    assert len(store["scenarios"]) == 13
    for case in store["scenarios"].values():
        wire_store.require_full(case)
        stream = wire_contract.timeline(case, store["chars"], instant)
        subscribe, *operations = stream.operations
        assert (subscribe.at_ms, subscribe.kind, subscribe.characteristic) == (
            0,
            "notify",
            app.NOTIFY,
        )
        assert operations[0].at_ms == 600
        assert len(operations) % 2 == 0
        clock = False
        first_alarm_clock = None
        for write, read in zip(operations[::2], operations[1::2], strict=True):
            assert write.kind is True and write.characteristic == app.WRITE
            assert read.kind == "read" and read.characteristic == app.WRITE
            (item,) = _mi_items(write.payload)
            if write.command == "switch:sensai_left_alarm_1=on":
                first_alarm_clock = read.at_ms + 3000
            if item[0] == 0x12:
                if write.command == "background" and first_alarm_clock is not None:
                    # The clock runs even after subsequent controls have replaced the alarm command.
                    assert write.at_ms == first_alarm_clock
                    first_alarm_clock = None
                clock = True
                assert int.from_bytes(item[1:], "big") == int(
                    (base + timedelta(milliseconds=write.at_ms)).timestamp()
                )
            assert item[0] not in (0x10, 0x11, 0x6D)
        assert first_alarm_clock is None and clock and stream.device and stream.published


@pytest.mark.parametrize(
    ("selected", "stuck"), [("M61S-012", False), ("H126-012", False), ("H126-012", True)]
)
async def test_probe_requires_matching_name_and_released_link(
    hass, monkeypatch, mock_bleak_client, selected, stuck
):
    device_name = "H126-012"
    receiver(mock_bleak_client, device_name)
    if stuck:
        mock_bleak_client.disconnect = AsyncMock()
    evidence, device = _fresh_gate("hci0", -55)
    device.address, device.name = ADDRESS, device_name
    monkeypatch.setattr(
        config_flow, "async_gate_connection", MagicMock(return_value=(evidence, device))
    )
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=mock_bleak_client)
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock(return_value=True))
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._pending_entry = {"address": ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_SENSAI}
    tracked = []
    report = await flow._probe_capabilities(
        ADDRESS, None, "sensai", sensai_name=selected, client_tracker=tracked.append
    )
    assert tracked == ([mock_bleak_client] if stuck else [mock_bleak_client, None])
    if selected != device_name:
        assert report.error and not report.writable_count
    elif stuck:
        assert report.error and not report.connected
        assert flow._retained_operation_client is mock_bleak_client
        checklist = await flow._format_capabilities(report)
        assert "couldn't disconnect" in checklist and "Couldn't connect" not in checklist
        retry = AsyncMock()
        flow.operation.result = await flow._async_guarded_worker(retry)
        retry.assert_not_awaited()
        form = await flow.async_step_verify_connection()
        assert "couldn't disconnect" in form["description_placeholders"]["capabilities"]
    else:
        assert not report.error and report.connected and report.writable_count == 1
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_split_rate_reports_are_private_even_in_raw_captures(hass):
    from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner

    runner = BLEDiagnosticRunner(hass, ADDRESS, capture_duration=0)
    report = _mi_report(bytes.fromhex("7242120000410e0000"))
    for chunk in (report[:20], report[20:]):
        await runner._handle_notification(app.NOTIFY, chunk)
    assert [captured.data_hex for captured in runner._notifications] == ["**REDACTED**"] * 2
    assert list(runner._notification_payloads[app.NOTIFY]) == [bytes(20), bytes(1)]

    # A configured adaptive AI Bed uses the same UUIDs but has its own capture policy.
    adaptive = MagicMock(address=ADDRESS, bed_type="ai_bed")
    adaptive.entry.data = {"protocol_variant": "h122"}
    known = BLEDiagnosticRunner(hass, ADDRESS, capture_duration=0, coordinator=adaptive)
    await known._handle_notification(app.NOTIFY, bytes.fromhex("aa1015"))
    assert known._notifications[0].data_hex == "aa1015"
