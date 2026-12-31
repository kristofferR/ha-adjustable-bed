"""From an exact MED selection to the HA entities, action and notification channel."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import voluptuous as vol
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.smart_mattress_pro import state
from custom_components.adjustable_bed.beds.smart_mattress_pro.controller import Controller
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import smart_mattress_pro as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_SMART_MATTRESS_PRO as BED,
)
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import smart_mattress_pro as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from tests.smart_mattress_pro_vectors import BUTTONS, CELLS, SETTINGS
from tests.test_tsi_rfp import Table

ADDRESS = "AA:BB:CC:DD:EE:FF"
ACTION = "smart_mattress_pro_adjust_cells"


def test_frozen_commands():
    assert [(p.key, p.frame().hex()) for p in app.PRESETS] == list(BUTTONS)
    assert {
        (s.key, choice, s.frame(choice).hex())
        for s in (*app.SETTINGS, app.TURN)
        for choice in s.options
    } == set(SETTINGS)
    for cells, direction, strength, expected in CELLS:
        assert codec.adjust(cells, direction, app.STRENGTHS.index(strength)).hex() == expected


def _receiver(write=("write",), rx=("notify",)):
    tx = SimpleNamespace(
        uuid=codec.WRITE,
        handle=2,
        properties=write,
        descriptors=[],
        max_write_without_response_size=20,
    )
    notify = SimpleNamespace(uuid=codec.NOTIFY, handle=3, properties=rx, descriptors=[])
    table = Table([SimpleNamespace(uuid=codec.SERVICE, characteristics=[tx, notify])])
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=table,
        mtu_size=23,
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(),
    )
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    return client, tx, notify


def _advertisement(name):
    return SimpleNamespace(
        address=ADDRESS,
        device=SimpleNamespace(name=name, address=ADDRESS),
        name="Alias",
        advertisement=SimpleNamespace(local_name="Alias"),
        manufacturer_data={},
        service_uuids=[codec.SERVICE],
        rssi=-70,
        connectable=True,
    )


async def _select(hass, name, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    info = _advertisement(name)
    flow._discovery_info = info
    flow._manual_data = flow._seed_new_bed(BED, None)
    assert flow._manual_data["name"] == "Smart Mattress Pro"
    assert CONF_BLE_DEVICE_NAME not in flow._manual_data
    flow._final_settings_pending = True
    monkeypatch.setattr(bluetooth, "async_last_service_info", Mock(return_value=info))
    assert config_flow._APP_SETUP_STEPS[BED] == "profile_questions"
    assert standalone_only_app(BED) == "Smart Mattress Pro"
    form = await flow.async_step_profile_questions()
    assert form["step_id"] == "profile_questions"
    for bad in ("Alias", name.lower(), name + " ", ""):
        wrong = await flow.async_step_profile_questions({CONF_BLE_DEVICE_NAME: bad})
        assert wrong["errors"] == {CONF_BLE_DEVICE_NAME: "smart_mattress_pro_receiver"}
    info.service_uuids = []
    assert (await flow.async_step_profile_questions({CONF_BLE_DEVICE_NAME: name}))["errors"]
    info.service_uuids = [codec.SERVICE.upper()]
    settings = await flow.async_step_profile_questions({CONF_BLE_DEVICE_NAME: name})
    assert settings["step_id"] == "finish_settings"
    flow._async_finish_family_route = AsyncMock()
    await flow.async_step_finish_settings({"name": "Test mattress"})
    flow._async_finish_family_route.assert_awaited_once()
    data = flow._manual_data
    assert data[CONF_BLE_DEVICE_NAME] == name and not reads_positions(data)
    assert not data["has_massage"] and data["motor_pulse_count"] == 1
    return data


async def test_setup_checks_live_name_and_writer_without_reading_or_writing(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pending_entry = {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED, CONF_BLE_DEVICE_NAME: "Exact"}
    await flow._async_import_endpoint_check(flow._pending_entry)
    check = flow._migration_probe_check()
    assert check is not None
    client, tx, _ = _receiver()
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    device = SimpleNamespace(address=ADDRESS, name="exact")
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, device))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    read = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", read)
    report = await flow._probe_capabilities(ADDRESS, "auto", BED, migration_check=check)
    assert not report.connected
    connect.assert_not_awaited()
    device.name = "Exact"
    client.services[0].characteristics.append(tx)
    with pytest.raises(BedNotConnectedError):
        check(client)
    client.services[0].characteristics.pop()
    client.address = "11:22:33:44:55:66"
    with pytest.raises(BedNotConnectedError):
        check(client)
    client.address = ADDRESS
    report = await flow._probe_capabilities(ADDRESS, "auto", BED, migration_check=check)
    assert report.connected and report.writable_count == 1, report.error
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    read.assert_not_awaited()


def test_shared_service_only_offers_a_choice():
    info = _advertisement("MedUnit")
    assert detect_new_bed(info).bed_type is None
    info.name = info.advertisement.local_name = "ZXAA"
    found = detect_new_bed(info)
    assert found.bed_type != BED
    assert BED in (found.ambiguous_types or [])
    info.device.name = None
    assert BED not in (detect_new_bed(info).ambiguous_types or [])


def _message(code, data):
    return (json.dumps({"code": code, "data": data}, ensure_ascii=False) + "\r\n").encode()


@pytest.mark.parametrize(
    "hardware,properties,rx,response",
    [
        ("5", ("write", "write-without-response"), ("notify",), True),
        ("7", ("write-without-response",), ("indicate",), False),
        ("other", ("write",), ("notify",), True),
    ],
)
async def test_all_routes_through_home_assistant(
    hass,
    enable_custom_integrations,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    mock_config_entry_data,
    monkeypatch,
    caplog,
    hardware,
    properties,
    rx,
    response,
):
    # Identical screen for the three versions. Hardware version is not a BLE field.
    name = f"Test MED {hardware}"
    with monkeypatch.context() as patch:
        data = await _select(hass, name, patch)
    client, tx, receiver = _receiver(properties, rx)
    client.name = name
    mock_async_ble_device_from_address.return_value.name = name
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test mattress",
        unique_id=ADDRESS,
        version=config_flow.AdjustableBedConfigFlow.VERSION,
        minor_version=config_flow.AdjustableBedConfigFlow.MINOR_VERSION,
        data={**mock_config_entry_data, **data},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entities = {
        item.unique_id.removeprefix(f"{ADDRESS}_"): item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert "stop" not in entities and "head_up" not in entities
    assert name not in caplog.text
    assert client.start_notify.await_count == 1
    notify_char, notify = client.start_notify.await_args.args
    assert notify_char is receiver
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()

    def reading(key):
        return hass.states.get(entities[key].entity_id)

    def sent(expected):
        client.write_gatt_char.assert_awaited_once_with(
            tx, bytes.fromhex(expected), response=response
        )
        client.write_gatt_char.reset_mock()

    for key, expected in BUTTONS:
        entity = entities[f"smart_mattress_{key}"]
        attrs = hass.states.get(entity.entity_id).attributes
        assert attrs["card_section"] == "presets" and "held_control" not in attrs
        await hass.services.async_call(
            "button", "press", {"entity_id": entity.entity_id}, blocking=True
        )
        sent(expected)
    for key, value, expected in SETTINGS:
        domain = "switch" if key == "turning" else "select"
        unique = f"controller_{domain}_smart_mattress_{key}"
        entity = entities[unique]
        assert reading(unique).attributes["card_section"] == "firmness"
        if domain == "switch":
            await hass.services.async_call(
                domain, f"turn_{value}", {"entity_id": entity.entity_id}, blocking=True
            )
        else:
            await hass.services.async_call(
                domain,
                "select_option",
                {"entity_id": entity.entity_id, "option": value},
                blocking=True,
            )
        sent(expected)
        assert reading(unique).state == value
    device = entities["smart_mattress_flat"].device_id
    for cells, direction, strength, expected in CELLS:
        args = {"device_id": device, "cells": list(map(str, cells)), "direction": direction}
        if strength != "low":
            args["strength"] = strength
        await hass.services.async_call(DOMAIN, ACTION, args, blocking=True)
        sent(expected)
    for bad in ([], [0], [1, 34], [True], [2.5]):
        with pytest.raises((vol.Invalid, ServiceValidationError)):
            await hass.services.async_call(
                DOMAIN,
                ACTION,
                {"device_id": device, "direction": "raise", "cells": bad},
                blocking=True,
            )

    notify(receiver, bytearray(_message("A8", 2) + _message("F5", "Start")))
    assert reading("smart_mattress_mode").state == "Pressure relief"
    assert reading("smart_mattress_activity").state == "Turn left"
    await hass.services.async_call(
        "button", "press", {"entity_id": entities["smart_mattress_left"].entity_id}, blocking=True
    )
    sent("234635260d0a")
    notify(receiver, bytearray(_message("M3", "on") + _message("F5", "End")))
    assert reading("smart_mattress_mode").state == "Automatic"
    assert reading("smart_mattress_activity").state == "Idle"
    notify(receiver, bytearray(_message("M4", "off")))
    assert reading("smart_mattress_mode").state == "Off"

    # These are opt-in. Read them through the same HA entities as an enabled sensor.
    from custom_components.adjustable_bed.runtime_data import entry_runtime

    runtime = entry_runtime(hass, entry.entry_id)
    sensors = {
        s.key: AdjustableBedControllerStateSensor(runtime, s)
        for s in runtime.controller.controller_state_sensor_specs
        if not s.entity_registry_enabled_default
    }
    assert all(entities[key].disabled_by is not None for key in sensors)
    notify(
        receiver,
        bytearray(
            _message(
                "D0",
                {
                    "pose": "2,7",
                    "position": {"head": [1], "leg": [8], "shank": [16]},
                    "weight": 62.5,
                    "height": 170,
                    "surface_pressure": [8, 9],
                    "air_pressure": list(range(10, 340, 10)),
                },
            )
        ),
    )
    assert "62.5" not in caplog.text
    assert sensors[state.POSE].native_value == "Left side"
    assert sensors[state.WEIGHT].native_value == 62.5 and sensors[state.HEIGHT].native_value == 170
    assert sensors[state.SUPPORT].extra_state_attributes[state.REGIONS] == {
        "head": [1, 2],
        "thigh": [15, 16],
        "lower_leg": [31, 32],
    }
    assert sensors[state.SURFACE].native_value == 9
    assert sensors[state.AIR].native_value == 33
    air = sensors[state.AIR].extra_state_attributes[state.CELL_VALUES]
    assert air == [p for n in range(1, 17) for p in (n, n + 16)] + [33]
    notify(
        receiver, bytearray(_message("D1", [0, -1, 3000, 3001] + [1] * 29) + _message("D2", [1, 4]))
    )
    notify(receiver, bytearray(_message("D1", [8] * 32)))
    assert sensors[state.AIR].extra_state_attributes[state.CELL_VALUES][:8:2] == [1, 2, 300, 4]
    assert sensors[state.SURFACE].extra_state_attributes[state.SURFACE_VALUES] == [1, 4]
    notify(
        receiver,
        bytearray(
            _message(
                "D6",
                {
                    "wrist": [0, 1, 9, 16, 17],
                    "neck": [3],
                    "shoulder": [4],
                    "back": [5],
                    "hip": [10],
                },
            )
        ),
    )
    assert sensors[state.SUPPORT].extra_state_attributes[state.REGIONS] == {
        "waist": [1, 2, 17, 18, 31, 32],
        "neck": [5, 6],
        "shoulder": [7, 8],
        "back": [9, 10],
        "hip": [19, 20],
    }
    for pose, expected in (
        ("1", "On back"),
        ("3", "Right side"),
        ("0", "Unknown"),
        ("5", "Sitting"),
        ("9", "Empty"),
    ):
        notify(receiver, bytearray(_message("D0", {"pose": pose, "position": {"head": [1]}})))
        assert sensors[state.POSE].native_value == expected
        assert sensors[state.SUPPORT].native_value == (0 if pose in ("0", "5", "9") else 2)
    message = _message("A7", {"F2": "均压"})
    split = message.index("均".encode()) + 1
    notify(receiver, bytearray(message[:split]))
    notify(receiver, bytearray(message[split:]))
    assert sensors[state.POSE].native_value == "Empty"
    assert sensors[state.SUPPORT].native_value == 0
    assert sensors[state.PROGRAMS].extra_state_attributes[state.LABELS] == {"F2": "均压"}
    record = bytes([26, 12, 31, 1, 2, 3]) + b"\x01\x02" * 168 + b"\x03\x04" * 33 + b"\x05\x06"
    notify(receiver, bytearray(b"LOGSTART"))
    history = b"M0" + bytes(6) + record * 4
    for offset in range(0, len(history), 180):
        notify(receiver, bytearray(history[offset : offset + 180]))
    notify(receiver, bytearray(b"LOGEND" + _message("M4", "on")))
    assert reading("smart_mattress_mode").state == "Pressure relief"
    assert sensors[state.HISTORY].native_value == "2026-12-31 01:02:03"
    records = sensors[state.HISTORY].extra_state_attributes[state.RECORDS]
    assert (
        len(records) == 4
        and records[0]["surface"] == (258,) * 168
        and records[0]["air"] == (772,) * 33
    )
    for redact in (redact_bundle, redact_data):
        redacted = redact(
            dict(runtime.controller_state)
            | data
            | {
                "advertisement": {"name": name, "device_name": name},
                "message": f"Found {name} via proxy",
            },
            hass=hass,
        )
        assert name not in json.dumps(redacted)
        assert redacted[CONF_BLE_DEVICE_NAME] == REDACTED
        for key in (
            *sensors,
            state.RECORDS,
            state.CELL_VALUES,
            state.SURFACE_VALUES,
            state.REGIONS,
            state.LABELS,
        ):
            assert redacted[key] == f"<{type(runtime.controller_state[key]).__name__}>"
    controller = runtime.controller
    notify(receiver, bytearray(_message("F5", "Start")))
    await controller.stop_notify()
    await controller.start_notify()
    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=runtime)
    controller.set_raw_notify_callback(runner._raw_notify_callback)
    fresh = client.start_notify.await_args.args[1]
    fragment = _message("D1", [20] * 33)
    fresh(receiver, bytearray(fragment))
    await hass.async_block_till_done()
    controller.set_raw_notify_callback(None)
    assert [event.data_hex for event in runner._notifications] == [REDACTED]
    assert fragment.hex() not in caplog.text
    assert sensors[state.AIR].native_value == 2
    assert reading("smart_mattress_activity").state == "unknown"
    for key in (
        state.MODE,
        state.WEIGHT,
        state.RECORDS,
        state.LABELS,
        *(f"smart_mattress_{setting.key}" for setting in (*app.SETTINGS, app.TURN)),
    ):
        assert runtime.controller_state.get(key) is None
    assert await hass.config_entries.async_unload(entry.entry_id)
    client.write_gatt_char.assert_not_awaited()


def test_fragment_gate_and_log_demultiplexing():
    parser = codec.Stream()
    assert not list(parser.feed(b'{"code":"M'))
    assert list(parser.feed(b'3","data":"on"}\r\nbad\r\n{"co')) == [("M3", "on")]
    assert not list(parser.feed(b'de":"F1","data":"Start"}\r'))
    assert not list(parser.feed(b"\n"))
    assert list(parser.feed(_message("F1", "End"))) == [("F1", "Start"), ("F1", "End")]
    assert list(parser.feed(_message("M3", "on") + b"LOG")) == [("M3", "on")]
    assert not list(parser.feed(b"STARTS0"))
    assert not list(parser.feed(_message("F1", "Start")))
    assert not list(parser.feed(b"LOGE"))
    assert list(parser.feed(b"ND" + _message("A8", 2))) == [("A8", 2)]
    for special in (
        b"C",
        b"\x18",
        b"Invalid Number ! ==> The number should be either 1, 2, 3 or 4\r",
    ):
        assert not list(parser.feed(special))
    assert list(parser.feed(_message("A8", 1))) == [("A8", 1)]


@pytest.mark.parametrize("configured", [True, False])
async def test_raw_and_configured_captures_hide_unmarked_fragments(hass, configured, caplog):
    owner = SimpleNamespace(bed_type=BED, address=ADDRESS, controller=None) if configured else None
    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=owner)
    runner._client = _receiver()[0]
    for sample in (b'{"code":"D0","data":{"weight":', b"77.5}}\r\n"):
        await runner._handle_notification(codec.NOTIFY, sample)
        assert runner._notifications[-1].data_hex == REDACTED
        assert sample.hex() not in caplog.text


async def test_reconnect_rechecks_name_and_link_and_fragments_writes(hass):
    client, tx, notify = _receiver(("write-without-response",))
    data = {CONF_BLE_DEVICE_NAME: "Exact"}
    co = Mock(
        client=client,
        address=ADDRESS,
        cancel_command=asyncio.Event(),
        connection_generation=1,
        entry=SimpleNamespace(data=data),
        hass=hass,
    )
    for name in ("exact", None):
        with pytest.raises(BedNotConnectedError):
            await create_controller(
                co, BED, None, client, device_name=name, advertisement_local_name="Exact"
            )
    ctrl = await create_controller(co, BED, None, client, device_name="Exact")
    assert isinstance(ctrl, Controller)
    tx.properties = ["read"]
    with pytest.raises(BedNotConnectedError):
        await ctrl.start_notify()
    tx.properties = ["write-without-response"]
    tx.max_write_without_response_size = 5
    await ctrl.start_notify()
    callback = client.start_notify.await_args.args[1]
    await ctrl.adjust_cells([33], "lower", "low")
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "2342312600",
        "0000000402",
        "031e0d0a",
    ]
    co.connection_generation += 1
    client.write_gatt_char.reset_mock()
    co.handle_controller_state_updates.reset_mock()
    callback(notify, bytearray(_message("M3", "on")))
    co.handle_controller_state_updates.assert_not_called()
    with pytest.raises(BedNotConnectedError):
        await ctrl.adjust_cells([33], "lower", "low")
    client.write_gatt_char.assert_not_called()
    client.start_notify.side_effect = BleakError("subscription failed")
    await ctrl.start_notify()
    await ctrl.controller_button_specs[0].press_fn(ctrl)
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        "234631260d",
        "0a",
    ]
