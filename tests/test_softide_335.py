"""Exercise the frozen Softide 3.3.5 SFD1 controls through Home Assistant."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi import BluetoothProxyFeature
from bleak import BleakScanner
from bleak.backends.bluezdbus.scanner import BleakScannerBlueZDBus
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from habluetooth import BaseHaRemoteScanner, BluetoothScanningMode, HaBluetoothConnector, HaScanner
from habluetooth.central_manager import CentralBluetoothManager
from habluetooth.manager import BluetoothManager
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import api as bluetooth_api
from homeassistant.components.bluetooth.const import DATA_MANAGER
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, coordinator_connection
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.sleep_assistant import softide_335_heat as heat
from custom_components.adjustable_bed.beds.sleep_assistant import softide_335_link as transport
from custom_components.adjustable_bed.beds.sleep_assistant.softide_335 import Softide335Controller
from custom_components.adjustable_bed.bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    advertisement_time_marker,
)
from custom_components.adjustable_bed.codec import sleep_assistant as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import softide_335 as app
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES
from tests.conftest import TEST_ADDRESS
from tests.form_helpers import finish_new_bed, form_fields, options_of
from tests.hold_lease_wire import _tool, virtual_clock
from tests.test_config_flow import _advance_only_progress

VECTORS = json.loads((Path(__file__).parent / "fixtures/softide_335_vectors.json").read_text())
BY_ACTION = {
    "Head raise": "back_up",
    "Head lower": "back_down",
    "Foot raise": "legs_up",
    "Foot lower": "legs_down",
}
FROZEN = {row["action"]: bytes.fromhex(row["hex"]) for row in VECTORS}
KEY_RELEASE = FROZEN["Release zero frame"]
NAMES = {"sfd1_p1": "SFD bed", "sfd1_p2": "SFD14S bed"}
PROXY_SOURCE = "A0:B0:C0:D0:E0:F0"
PEER = int(TEST_ADDRESS.replace(":", ""), 16)
LEASE = {"hold_owner": "card", "hold_generation": 1}


@pytest.fixture
def advertise(monkeypatch):
    scanners = {}
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda _hass, src: scanners.get(src))
    monkeypatch.setattr(
        bluetooth, "async_scanner_devices_by_address",
        lambda *_args, **_kwargs: [SimpleNamespace(scanner=scanner) for scanner in scanners.values()],
    )

    def attach(
        client,
        name,
        *,
        source=PROXY_SOURCE,
        age=0,
        name_type=0x09,
        connected=True,
    ):
        raw = None
        if name is not None:
            value = name.encode()
            raw = bytes((len(value) + 1, name_type)) + value
        snapshot = SimpleNamespace(
            discovered_device_advertisement_datas={
                TEST_ADDRESS: (
                    SimpleNamespace(address=TEST_ADDRESS, name="Cached scanner name", details={}),
                    SimpleNamespace(rssi=-53),
                ),
            },
            discovered_device_timestamps={TEST_ADDRESS: advertisement_time_marker() - age},
            discovered_device_raw={TEST_ADDRESS: raw},
        )
        scanner = SimpleNamespace(
            source=source,
            connectable=True,
            serialize_discovered_devices=Mock(return_value=snapshot),
        )
        scanners[source] = scanner
        if connected:
            client._connected_scanner = scanner
        return scanner

    return attach


def data(variant):
    return {
        CONF_ADDRESS: TEST_ADDRESS,
        CONF_NAME: "My bed",
        const.CONF_BLE_DEVICE_NAME: NAMES[variant],
        const.CONF_BED_TYPE: const.BED_TYPE_SOFTIDE_335,
        const.CONF_PROTOCOL_VARIANT: variant,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_MOTOR_COUNT: 2,
    }


def gatt(variant, write_mode="write"):
    route = app.ROUTES[variant]
    return _tool().FakeServices(
        {
            "services": {route.service: [route.write, route.notify]},
            "properties": {route.write: [write_mode], route.notify: ["notify"]},
        }
    )


@pytest.mark.parametrize("row", VECTORS, ids=lambda row: row["id"])
def test_frozen_frames(row):
    action = row["action"]
    if action in BY_ACTION:
        frame = app.MOVEMENT[BY_ACTION[action]]
    elif action == "Release zero frame":
        frame = app.RELEASE
    else:
        frame = app.PRESETS[action]
    assert frame == bytes.fromhex(row["hex"])


@pytest.mark.parametrize(("model", "yoga"), [("60", False), (app.UNLISTED_MODEL, True)])
async def test_manual_setup_requires_an_explicit_matching_route(hass, model, yoga):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    finish = flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})

    choice = BED_TYPE_DISPLAY_NAMES[const.BED_TYPE_SOFTIDE_335]
    app_form = await flow.async_step_select_app()
    marker = next(
        marker for marker in app_form["data_schema"].schema if marker == const.CONF_BED_TYPE
    )
    assert app_form["data_schema"].schema[marker].rows()[choice] == const.BED_TYPE_SOFTIDE_335
    await flow.async_step_select_app({const.CONF_BED_TYPE: choice})
    form = await flow.async_step_manual_entry({CONF_ADDRESS: TEST_ADDRESS})
    assert form["step_id"] == "profile_questions"
    fields = form_fields(form["data_schema"])
    assert options_of(fields[const.CONF_PROTOCOL_VARIANT]) == list(app.CHOICES)
    assert set(options_of(fields[const.CONF_PRODUCT_TYPE])) == set(app.MODEL_CHOICES)
    assert sum(map(len, app.MODEL_LAYOUTS.values())) == 58
    assert set(app.MODEL_CHOICES) >= {*app.YOGA_MODELS, app.UNLISTED_MODEL}
    assert len(app.YOGA_MODELS) == 47

    answers = {
        const.CONF_PROTOCOL_VARIANT: "sfd1_p2",
        const.CONF_BLE_DEVICE_NAME: "SFD14s bed",
        const.CONF_PRODUCT_TYPE: model,
    }
    if yoga:
        answers[app.CONF_YOGA] = True
    wrong = await flow.async_step_profile_questions(answers)
    assert wrong["errors"] == {const.CONF_BLE_DEVICE_NAME: "softide_335_name_route"}
    correct = await flow.async_step_profile_questions(
        {
            **answers,
            const.CONF_BLE_DEVICE_NAME: NAMES["sfd1_p2"],
        }
    )
    await finish_new_bed(flow, correct)
    saved = finish.await_args.args[0]
    assert resolve_profile_id(saved) == "softide_335:sfd1_p2"
    assert saved[const.CONF_PRODUCT_TYPE] == model
    assert saved.get(app.CONF_YOGA, False) is yoga
    assert saved[const.CONF_MOTOR_COUNT] == 2
    assert not reads_positions(saved)
    assert not saved[const.CONF_HAS_MASSAGE]


@pytest.mark.parametrize(
    ("variant", "response", "model"),
    [
        ("sfd1_p1", False, None),
        ("sfd1_p2", True, "59"),
    ],
)
async def test_public_entities_timed_move_and_presets(
    hass,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_bleak_client,
    enable_custom_integrations,
    advertise,
    variant,
    response,
    model,
):
    settings = data(variant)
    if model is not None:
        settings[const.CONF_PRODUCT_TYPE] = model
    entry = MockConfigEntry(domain=const.DOMAIN, data=settings, unique_id=TEST_ADDRESS)
    entry.add_to_hass(hass)
    mock_async_ble_device_from_address.return_value.name = "Unrelated scanner name"
    mock_bleak_client.services = gatt(variant, "write" if response else "write-without-response")
    advertise(mock_bleak_client, NAMES[variant])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = loaded_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    assert isinstance(runtime.controller, Softide335Controller)
    assert runtime.controller.execution.declared == {"hold"}
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {entity.translation_key for entity in entities if entity.domain == "cover"} == {
        "back",
        "legs",
    }
    assert {
        entity.translation_key
        for entity in entities
        if entity.translation_key and entity.translation_key.startswith("preset_")
    } == {"preset_flat", "preset_zero_g"} | ({"preset_reading"} if model == "59" else set())
    assert not {entity.domain for entity in entities} & {"light", "switch", "number", "select"}
    device_id = next(entity.device_id for entity in entities if entity.device_id)

    with virtual_clock() as clock:
        frames = []

        async def record(char, frame, *, response):
            frames.append((clock.now, char.uuid, frame, response))

        mock_bleak_client.write_gatt_char.side_effect = record
        start = clock.now
        await hass.services.async_call(
            const.DOMAIN,
            "timed_move",
            {"device_id": device_id, "motor": "back", "direction": "up", "duration_ms": 650},
            blocking=True,
        )
        assert [stamp - start for stamp, *_ in frames] == pytest.approx([0, 0.3, 0.6, 0.85, 1.45])
        assert [value for _, _, value, _ in frames] == [FROZEN["Head raise"]] * 3 + [
            KEY_RELEASE
        ] * 2
        assert {(char, mode) for _, char, _, mode in frames} == {
            (app.ROUTES[variant].write, response)
        }

        for key, action in (("preset_flat", "Flat"), ("preset_zero_g", "Zero gravity")):
            frames.clear()
            entity = next(entity for entity in entities if entity.translation_key == key)
            await hass.services.async_call(
                "button", "press", {"entity_id": entity.entity_id}, blocking=True
            )
            assert [value for _, _, value, _ in frames] == [
                FROZEN[action],
                KEY_RELEASE,
                KEY_RELEASE,
            ]
    await hass.config_entries.async_unload(entry.entry_id)


def _keys(up: str, down: str) -> tuple[bytes, bytes]:
    return bytes.fromhex(up), bytes.fromhex(down)


HEAD_FOOT = {
    "back": (FROZEN["Head raise"], FROZEN["Head lower"]),
    "legs": (FROZEN["Foot raise"], FROZEN["Foot lower"]),
}
KEYS_16_32 = _keys("AA03000A00040110000000EAF355", "AA03000A00040120000000DAF355")
KEYS_64_128 = _keys("AA03000A00040140000000BAF355", "AA03000A000401800000007AF355")
Y_LAYOUT = {
    "back": _keys("AA03000A00040105000000F5F355", "AA03000A0004010A000000F0F355"),
    "legs": KEYS_16_32,
    "softide_section_a": HEAD_FOOT["back"],
    "softide_section_b": HEAD_FOOT["legs"],
}


@pytest.mark.parametrize(
    ("model", "rows"),
    [
        ("43", {**HEAD_FOOT, "softide_section_a": KEYS_64_128, "softide_section_b": KEYS_16_32}),
        ("60", Y_LAYOUT),
        ("201", Y_LAYOUT),
        ("64", {**HEAD_FOOT, "head": KEYS_16_32, "lumbar": KEYS_64_128}),
    ],
    ids=["double_star", "s300y", "s500y", "s700"],
)
async def test_every_remote_row_is_a_held_cover(
    hass,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_bleak_client,
    enable_custom_integrations,
    advertise,
    model,
    rows,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={**data("sfd1_p1"), const.CONF_PRODUCT_TYPE: model},
        unique_id=TEST_ADDRESS,
    )
    entry.add_to_hass(hass)
    mock_bleak_client.services = gatt("sfd1_p1")
    advertise(mock_bleak_client, NAMES["sfd1_p1"])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    covers = {
        entity.translation_key: entity.entity_id
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if entity.domain == "cover"
    }
    assert covers.keys() == rows.keys()

    with virtual_clock():
        frames = []

        async def record(_char, frame, *, response):
            frames.append(frame)

        mock_bleak_client.write_gatt_char.side_effect = record
        for key, (up, down) in rows.items():
            for service, frame in (("open_cover", up), ("close_cover", down)):
                frames.clear()
                await hass.services.async_call(
                    "cover", service, {"entity_id": covers[key]}, blocking=True
                )
                assert frames == [frame] * 3 + [KEY_RELEASE] * 2, (key, service)
    await hass.config_entries.async_unload(entry.entry_id)


async def connected(hass, client, *, model=app.DEFAULT_MODEL, variant="sfd1_p1", yoga=False):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            **data(variant),
            const.CONF_PRODUCT_TYPE: model,
            app.CONF_YOGA: yoga,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    control = await create_controller(
        coordinator,
        const.BED_TYPE_SOFTIDE_335,
        variant,
        client,
        device_name=NAMES[variant],
    )
    assert isinstance(control, Softide335Controller)
    coordinator._controller = control
    session = SimpleNamespace(
        hass=hass,
        client=client,
        address=TEST_ADDRESS,
        is_current=lambda: coordinator.client is client,
        async_start_notify=coordinator.async_start_notify,
    )
    return coordinator, control, session


def test_accessory_notification_and_heat_vectors():
    assert wire.softide_heat_set("waist", True, 36, 0, 15, 0).hex() == (
        "aa0700170008100100000000cc0004002400000f00000000ebda55"
    )
    assert wire.softide_heat_set("foot", True, 30, 1, 30, 2).hex() == (
        "aa0700170008100100000000cc010004001e0000011e0200deda55"
    )
    assert wire.softide_heat_status(bytes.fromhex("129d000000000000cd0001022425003c0078")) == (
        wire.SoftideHeatStatus("waist", True, 36.0, 1)
    )
    assert wire.softide_heat_status(bytes.fromhex("129d000000000000cd0101022425003c0078")) == (
        wire.SoftideHeatStatus("foot", True, 37.0, 2)
    )
    assert wire.softide_heat_status(bytes.fromhex("129d000000000000cd0101022425003c00")) is None
    assert (
        wire.softide_335_massage_minutes(
            bytes.fromhex("0c9c00000000701700000000ff"), json_route=False
        )
        == 0
    )
    assert (
        wire.softide_335_massage_minutes(
            bytes.fromhex("109c000000007117000000000000000001"), json_route=False
        )
        == 2
    )
    assert (
        wire.softide_335_massage_minutes(
            b'{"data":{"Ftype":0,"FuncF":1,"Tim":6000}}', json_route=True
        )
        == 2
    )
    assert wire.softide_335_massage_minutes(b'{"Bed_MOD":42}', json_route=True) is None


def writes(client) -> list[bytes]:
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(
    ("model", "recalls", "slot_count"),
    [
        ("38", ("aa03000a00040100200000daf355", "aa03000a00040100400000baf355"), 2),
        ("39", ("aa03000a00040100000040baf355",), 1),
        ("46", ("aa03000a00040100000040baf355",), 1),
    ],
)
async def test_memory_recalls_are_one_shot(
    hass, mock_bleak_client, advertise, model, recalls, slot_count
):
    client = mock_bleak_client
    client.services = gatt("sfd1_p1")
    advertise(client, NAMES["sfd1_p1"])
    coordinator, control, session = await connected(hass, client, model=model)
    await control.async_on_connect(session)
    try:
        assert control.memory_slot_count == slot_count
        assert not control.supports_memory_programming
        with virtual_clock():
            for slot in range(1, slot_count + 1):
                await control.preset_memory(slot)
        assert writes(client) == [
            frame
            for literal in recalls
            for frame in (bytes.fromhex(literal), KEY_RELEASE, KEY_RELEASE)
        ]
    finally:
        await coordinator.async_shutdown()


async def test_frequency_program_restores_before_head_massage(hass, mock_bleak_client, advertise):
    client = mock_bleak_client
    route = "sfd1_p2"
    client.services = gatt(route)
    advertise(client, NAMES[route])
    coordinator, control, session = await connected(hass, client, model="64", variant=route)
    await control.async_on_connect(session)
    try:
        receive = client.start_notify.await_args.args[1]
        receive(None, bytearray(b'{"data":{"Ftype":0,"FuncF":1,"Tim":6000}}'))
        assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == 2
        buttons = {spec.key: spec for spec in control.controller_button_specs}
        frames = []
        with virtual_clock() as clock:

            async def record(_char, frame, **_kwargs):
                frames.append((clock.now, frame.hex()))

            client.write_gatt_char.side_effect = record
            await buttons["softide_335_light"].press_fn(control)
            await buttons["softide_335_frequency_2"].press_fn(control)
            await control.massage_head_toggle()
        assert [frame for _, frame in frames] == [
            "aa03000a00040100000200f8f355",
            KEY_RELEASE.hex(),
            KEY_RELEASE.hex(),
            "aa0b001000100a020202020000ee090000e6e555",
            KEY_RELEASE.hex(),
            KEY_RELEASE.hex(),
            "aa0b001000100a000000000000ee040000f3e555",
            "aa03000a00040100080000f2f355",
            KEY_RELEASE.hex(),
            KEY_RELEASE.hex(),
        ]
        assert frames[7][0] - frames[6][0] == pytest.approx(0.3)
        control.on_disconnect()
        receive(None, bytearray(b'{"data":{"Ftype":0,"FuncF":1,"Tim":6000}}'))
        assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) is None
    finally:
        await coordinator.async_shutdown()


async def test_cancel_during_delivered_music_start_uses_music_stop(
    hass, mock_bleak_client, advertise,
):
    client = mock_bleak_client
    route = "sfd1_p2"
    client.services = gatt(route)
    advertise(client, NAMES[route])
    coordinator, control, session = await connected(hass, client, model="67", variant=route)
    await control.async_on_connect(session)
    first = bytes.fromhex("aa0b001000100a040404040000ee070100dfe555")
    submitted = asyncio.Event()
    accept = asyncio.Event()

    async def record(_char, frame, **_kwargs):
        if frame == first:
            submitted.set()
            await accept.wait()

    client.write_gatt_char.side_effect = record
    try:
        with virtual_clock():
            program = asyncio.create_task(
                coordinator.async_execute_controller_command(
                    lambda ctrl: ctrl.start_music_massage(first),
                )
            )
            await submitted.wait()
            stop = coordinator.admit_stop_command()
            accept.set()
            await stop
            await asyncio.gather(program, return_exceptions=True)
            assert control.persisted_app_state["music_massage_active"] is True
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.massage_off())
        assert [frame.hex() for frame in writes(client)] == [
            "aa07000c00040501680100000090e955",
            first.hex(),
            "aa0b001000100a000000000000ee000000f7e555",
        ]
        assert control.persisted_app_state["music_massage_active"] is False
    finally:
        await coordinator.async_shutdown()


async def test_heating_requires_single_frame_and_updates_the_reported_zone(
    hass,
    mock_bleak_client,
    advertise,
):
    client = mock_bleak_client
    route = "sfd1_p1"
    client.services = gatt(route, "write-without-response")
    writer = client.services.get_characteristic(app.ROUTES[route].write)
    writer.properties = ["write-without-response", "write"]
    writer.max_write_without_response_size = 20
    advertise(client, NAMES[route])
    coordinator, control, session = await connected(hass, client, model="64")
    await control.async_on_connect(session)
    try:
        receive = client.start_notify.await_args.args[1]
        receive(None, bytearray.fromhex("129d000000000000cd0001022425003c0078"))
        assert coordinator.controller_state.get(heat.ZONES["waist"].actual) == 36
        assert coordinator.controller_state.get(heat.ZONES["foot"].power) is None
        with virtual_clock():
            await control.async_after_connect(session)
            await control.set_heat("foot", minutes=90)
        assert writes(client)[:2] == [
            bytes.fromhex("aa0700170008100100000000ce000000000000000000000020da55"),
            bytes.fromhex("aa0700170008100100000000ce01000000000000000000001fda55"),
        ]
        assert writes(client)[2].hex() == "aa0700170008100100000000cc0100ff00190000011e0200e8da55"
        assert all(
            call.kwargs == {"response": True} for call in client.write_gatt_char.await_args_list
        )
        assert all(len(frame) == 27 for frame in writes(client))
        writer.properties = ["write-without-response"]
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError) as err:
            await control.set_heat("foot", True, 30)
        assert err.value.translation_key == "softide_335_frame_size"
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


async def test_heat_only_climate_sends_temperature_then_power(
    hass,
    mock_coordinator_connected,
    mock_async_ble_device_from_address,
    mock_bleak_client,
    enable_custom_integrations,
    advertise,
):
    route = "sfd1_p2"
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={**data(route), const.CONF_PRODUCT_TYPE: "67"},
        unique_id=TEST_ADDRESS,
    )
    entry.add_to_hass(hass)
    mock_async_ble_device_from_address.return_value.name = NAMES[route]
    mock_bleak_client.services = gatt(route, "write-without-response")
    advertise(mock_bleak_client, NAMES[route])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    try:
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        waist = next(entity.entity_id for entity in entities
                     if entity.translation_key == "softide_335_waist_heat")
        state = hass.states.get(waist)
        assert state is not None and state.attributes["hvac_modes"] == ["off", "heat"]
        await hass.services.async_call(
            "climate", "set_temperature",
            {"entity_id": waist, "temperature": 32, "hvac_mode": "heat"}, blocking=True,
        )
        frames = writes(mock_bleak_client)
        assert [len(frame) for frame in frames] == [27, 27]
        assert [(frame[14], frame[16], frame[22]) for frame in frames] == [
            (0xFF, 32, 1),
            (4, 32, 0),
        ]
        assert all(call.kwargs == {"response": False}
                   for call in mock_bleak_client.write_gatt_char.await_args_list)
        assert hass.states.get(waist).state == "heat"

        runtime = loaded_runtime(hass, entry.entry_id)
        assert isinstance(runtime, AdjustableBedCoordinator)
        settings = runtime.controller.persisted_app_state
        assert settings["heat_commanded_power"] == {"waist": True}
        await runtime.async_disconnect()
        assert runtime.controller_state.get(heat.ZONES["waist"].power) is True
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "climate", "set_temperature", {"entity_id": waist, "temperature": 33}, blocking=True,
        )
        frame, = writes(mock_bleak_client)
        assert (frame[14], frame[16], frame[22]) == (4, 33, 1)
        assert hass.states.get(waist).state == "heat"
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("route", "model", "first", "last", "count", "expected_key"),
    [
        ("sfd1_p1", "49", 0.6, 40.2, 133, "aa03000a00040109000000f1f355"),
        ("sfd1_p2", "60", 0.36, 40.26, 666, "aa03000a00040125000000d5f355"),
    ],
)
async def test_yoga_uses_the_proven_mask_and_cadence(
    hass,
    mock_bleak_client,
    advertise,
    route,
    model,
    first,
    last,
    count,
    expected_key,
):
    client = mock_bleak_client
    client.services = gatt(route)
    advertise(client, NAMES[route])
    coordinator, control, session = await connected(hass, client, model=model, variant=route)
    await control.async_on_connect(session)
    try:
        with virtual_clock() as clock:
            frames = []
            begin = clock.now

            async def record(_char, frame, **_kwargs):
                frames.append((clock.now - begin, frame.hex()))

            client.write_gatt_char.side_effect = record
            await control.start_yoga()
        assert frames[0] == (0, "aa07000c00040501680100000090e955")
        assert frames[1][0] == pytest.approx(first)
        assert frames[-1][0] == pytest.approx(last)
        assert [frame for _, frame in frames[1:]] == [expected_key] * count
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("route", ["sfd1_p1", "sfd1_p2"])
async def test_cancel_waist_care_turns_heat_off_on_the_original_link(
    hass,
    mock_bleak_client,
    advertise,
    monkeypatch,
    route,
):
    client = mock_bleak_client
    client.services = gatt(route)
    advertise(client, NAMES[route])
    coordinator, control, session = await connected(hass, client, model="64", variant=route)
    await control.async_on_connect(session)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.sleep_assistant.softide_335.dt_util",
        SimpleNamespace(now=lambda: SimpleNamespace(hour=0)),
    )
    try:
        with virtual_clock():
            moved = asyncio.Event()

            async def record(_char, frame, **_kwargs):
                if frame == bytes.fromhex("aa03000a00040140000000baf355"):
                    moved.set()

            client.write_gatt_char.side_effect = record
            program = asyncio.create_task(
                coordinator.async_execute_controller_command(lambda ctrl: ctrl.start_waist_care())
            )
            await moved.wait()
            assert coordinator.controller_state.get(heat.ZONES["waist"].power) is True
            assert coordinator.controller_state.get(heat.ZONES["waist"].target) == 36
            await coordinator.async_stop_command()
            await asyncio.gather(program, return_exceptions=True)
            assert coordinator.controller_state.get(heat.ZONES["waist"].power) is False
        assert [frame.hex() for frame in writes(client)] == [
            "aa0700170008100100000000cc0004002400000f00000000ebda55",
            "aa03000a00040140000000baf355",
            "aa0700170008100100000000cc00ff002400000f00000000f0da55",
        ]
    finally:
        await coordinator.async_shutdown()


async def test_public_stop_cancels_yoga_without_sending_a_dormant_stop_key(
    hass, mock_bleak_client, advertise,
):
    client = mock_bleak_client
    client.services = gatt("sfd1_p1")
    advertise(client, NAMES["sfd1_p1"])
    coordinator, control, session = await connected(hass, client, model=app.UNLISTED_MODEL, yoga=True)
    await control.async_on_connect(session)
    try:
        with virtual_clock():
            started = asyncio.Event()

            async def record(_char, frame, **_kwargs):
                if frame == bytes.fromhex("aa03000a00040109000000f1f355"):
                    started.set()

            client.write_gatt_char.side_effect = record
            start = next(
                spec for spec in control.controller_button_specs
                if spec.key == "softide_335_start_yoga"
            )
            program = asyncio.create_task(
                coordinator.async_execute_controller_command(start.press_fn)
            )
            await started.wait()
            await coordinator.async_stop_command()
            await asyncio.gather(program, return_exceptions=True)
        assert [frame.hex() for frame in writes(client)] == [
            "aa07000c00040501680100000090e955", "aa03000a00040109000000f1f355",
        ]
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "mismatch",
    ("name", "address", "role", "duplicate", "cached", "stale", "short", "other_scanner"),
)
async def test_link_admission_refuses_before_any_write(
    hass, mock_bleak_client, advertise, mismatch
):
    client = mock_bleak_client
    client.services = gatt("sfd1_p2" if mismatch == "role" else "sfd1_p1")
    if mismatch == "address":
        client.address = "AA:BB:CC:DD:EE:01"
    if mismatch == "duplicate":
        chars = next(iter(client.services)).characteristics
        chars.append(chars[0])
    client._connected_device = SimpleNamespace(address=client.address, name=NAMES["sfd1_p1"])
    advertise(
        client,
        {"name": "sfd bed", "cached": None, "other_scanner": None}.get(mismatch, NAMES["sfd1_p1"]),
        age=MAX_ADVERTISEMENT_AGE_SECONDS + 1 if mismatch == "stale" else 0,
        name_type=0x08 if mismatch == "short" else 0x09,
    )
    if mismatch == "other_scanner":
        advertise(client, NAMES["sfd1_p1"], source="different-source", connected=False)
    coordinator, control, session = await connected(hass, client)
    try:
        with pytest.raises(BedNotConnectedError, match="Softide"):
            await control.async_on_connect(session)
        with pytest.raises(BedNotConnectedError):
            await control.preset_flat()
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("replace_link", (False, True))
async def test_stop_settles_press_and_fences_release_to_original_link(
    hass, mock_bleak_client, advertise, replace_link
):
    client = mock_bleak_client
    client.services = gatt("sfd1_p1")
    advertise(client, NAMES["sfd1_p1"])
    coordinator, control, session = await connected(hass, client)
    await control.async_on_connect(session)
    first, unblock = asyncio.Event(), asyncio.Event()
    replacement = Mock(is_connected=True, address=TEST_ADDRESS, write_gatt_char=AsyncMock())

    async def write(_char, frame, **_):
        if frame == FROZEN["Head raise"]:
            first.set()
            await unblock.wait()
        elif replace_link:
            coordinator._client = replacement

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            moving = asyncio.create_task(
                coordinator.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("back_up", 2000),
                )
            )
            await first.wait()
            stop = coordinator.admit_stop_command()
            assert not stop.done()
            unblock.set()
            outcomes = await asyncio.gather(stop, moving, return_exceptions=True)
            if replace_link:
                assert isinstance(outcomes[0], BedNotConnectedError)
        frames = [call.args[1] for call in client.write_gatt_char.await_args_list]
        assert frames == [FROZEN["Head raise"], KEY_RELEASE] + (
            [] if replace_link else [KEY_RELEASE]
        )
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        coordinator._client = client
        await coordinator.async_shutdown()


async def test_release_retries_once_and_blocked_press_expires_without_release(
    hass, mock_bleak_client, advertise
):
    client = mock_bleak_client
    client.services = gatt("sfd1_p1")
    advertise(client, NAMES["sfd1_p1"])
    coordinator, control, session = await connected(hass, client)
    await control.async_on_connect(session)
    try:
        with virtual_clock():
            async with control._ble_lock:
                await control.hold_control("back_up", 300)
            client.write_gatt_char.assert_not_awaited()

            client.write_gatt_char.side_effect = [None, BleakError("missed release"), None]
            await control.preset_flat()
        assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
            FROZEN["Flat"],
            KEY_RELEASE,
            KEY_RELEASE,
        ]
    finally:
        await coordinator.async_shutdown()


def proxy_client(variant, api, *, caching=False, can_clear=True):
    """Model the actual backend and API carried by a connected HA client."""
    proxy = Mock(spec=ESPHomeClient)
    proxy._client = api
    proxy._source = PROXY_SOURCE
    proxy._address_as_int = PEER
    proxy._feature_flags = (BluetoothProxyFeature.REMOTE_CACHING if caching else 0) | (
        BluetoothProxyFeature.CACHE_CLEARING if can_clear else 0
    )
    proxy.is_connected = True
    client = Mock(
        address=TEST_ADDRESS,
        is_connected=True,
        _backend=proxy,
        _connected_device=SimpleNamespace(address=TEST_ADDRESS, name=NAMES[variant]),
        services=gatt(variant),
        clear_cache=AsyncMock(return_value=True),
        read_gatt_char=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        proxy.is_connected = client.is_connected = False

    proxy.disconnect = client.disconnect = AsyncMock(side_effect=disconnect)
    return client


@pytest.mark.parametrize(
    ("operation", "case"),
    [
        ("setup", "preferred"), ("setup", "missing"), ("setup", "refresh_lost"),
        ("reconfigure", "preferred"), ("reconfigure", "missing"),
        ("runtime", "preferred"), ("runtime", "auto"), ("runtime", "missing"),
        ("runtime", "wrong_name"), ("runtime", "wrong_address"),
        ("runtime", "stale"), ("runtime", "invalid_rssi"),
        ("runtime", "refresh_lost"),
    ],
)
async def test_public_routes_keep_raw_scanner_through_gatt_refresh(
    hass, enable_custom_integrations, monkeypatch, operation, case,
):
    """Run real HA scanner selection and the Bleak wrapper against mock backends."""
    variant = "sfd1_p2" if operation == "reconfigure" else "sfd1_p1"
    name = NAMES[variant]
    preferred = const.ADAPTER_AUTO if case == "auto" else PROXY_SOURCE
    success = case in ("preferred", "auto")
    manager = BluetoothManager()
    monkeypatch.setattr(CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for method in (
        "async_scanner_by_source", "async_last_service_info", "async_discovered_service_info",
        "async_scanner_devices_by_address", "async_ble_device_from_address",
    ):
        monkeypatch.setattr(bluetooth, method, getattr(bluetooth_api, method))
    monkeypatch.setattr("bleak_retry_connector.get_connected_devices", AsyncMock(return_value=[]))
    monkeypatch.setattr(coordinator_connection, "close_stale_connections_by_address", AsyncMock())
    monkeypatch.setattr("custom_components.adjustable_bed.config_flow._PROBE_ADVERTISEMENT_WAIT_SECONDS", 0)

    api = Mock()
    devices = []
    backends = []

    def proxy_backend(device, **_kwargs):
        source = device.details["source"]
        backend = proxy_client(variant, api, caching=source == PROXY_SOURCE)._backend
        backend._source = source
        devices.append(device)
        backends.append(backend)
        backend.address = TEST_ADDRESS
        alternate = "sfd1_p2" if variant == "sfd1_p1" else "sfd1_p1"
        first_link = source == PROXY_SOURCE and len(backends) == 1
        route = app.ROUTES[alternate if first_link else variant]
        service = BleakGATTService(None, 1, route.service)
        backend.services = BleakGATTServiceCollection()
        backend.services.add_service(service)
        for handle, uuid, property_name in ((2, route.write, "write"), (3, route.notify, "notify")):
            backend.services.add_characteristic(
                BleakGATTCharacteristic(None, handle, uuid, [property_name], lambda: 20, service)
            )
        backend.clear_cache = AsyncMock(return_value=True)
        backend.read_gatt_char = AsyncMock()
        backend.write_gatt_char = AsyncMock()
        backend.is_connected = False

        async def connect(*_args, **_kwargs):
            backend.is_connected = True

        async def disconnect():
            backend.is_connected = False
            if case == "refresh_lost" and backend is backends[0]:
                send_raw(proxy, "Wrong name")

        backend.connect = AsyncMock(side_effect=connect)
        backend.disconnect = AsyncMock(side_effect=disconnect)
        return backend

    def send_raw(scanner, selected=name, *, rssi=-85, age=0, address=TEST_ADDRESS):
        encoded = selected.encode()
        scanner._async_on_raw_advertisement(
            address, rssi, bytes((len(encoded) + 1, 9)) + encoded,
            {"source": scanner.source}, advertisement_time_marker() - age,
        )

    host = HaScanner(BluetoothScanningMode.ACTIVE, "hci0", "AA:00:00:00:00:01")
    host.scanner = BleakScanner(host._async_detection_callback, backend=BleakScannerBlueZDBus)
    host.scanning = True
    host_backend = Mock(side_effect=AssertionError("decoded-only host reached the backend"))
    monkeypatch.setattr("habluetooth.wrappers.get_platform_client_backend_type", host_backend)
    proxy = BaseHaRemoteScanner(
        PROXY_SOURCE, PROXY_SOURCE, HaBluetoothConnector(proxy_backend, PROXY_SOURCE, lambda: True),
        connectable=True,
    )
    other_backend = Mock(side_effect=proxy_backend)
    other = BaseHaRemoteScanner(
        "other", "other", HaBluetoothConnector(other_backend, "other", lambda: True), connectable=True,
    )
    remove_host = manager.async_register_scanner(host)
    remove_proxy = manager.async_register_scanner(proxy)
    remove_other = manager.async_register_scanner(other)

    try:
        host.scanner._backend._handle_advertising_data(
            f"/org/bluez/hci0/dev_{TEST_ADDRESS.replace(':', '_')}",
            {"Address": TEST_ADDRESS, "Alias": name, "Name": name, "RSSI": -25},
        )
        if case != "missing":
            send_raw(
                proxy, "Wrong name" if case == "wrong_name" else name,
                rssi=-127 if case == "invalid_rssi" else -85,
                age=MAX_ADVERTISEMENT_AGE_SECONDS + 1 if case == "stale" else 1,
                address="AA:BB:CC:DD:EE:01" if case == "wrong_address" else TEST_ADDRESS,
            )
        if case in ("preferred", "refresh_lost"):
            send_raw(other, rssi=-55)
        merged = bluetooth.async_last_service_info(hass, TEST_ADDRESS, connectable=True)
        assert merged is not None and merged.source == host.source and merged.rssi == -25

        if operation == "runtime":
            entry = MockConfigEntry(domain=const.DOMAIN, data={**data(variant), const.CONF_PREFERRED_ADAPTER: preferred})
            entry.add_to_hass(hass)
            coordinator = AdjustableBedCoordinator(hass, entry)
            coordinator._max_retries = 1
            try:
                if case == "refresh_lost":
                    with virtual_clock(), pytest.raises(BedNotConnectedError) as failure:
                        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
                    assert failure.value.translation_key == transport.NAME_ERROR
                else:
                    assert await coordinator.async_connect() is success
                if success:
                    assert coordinator.client._connected_scanner is proxy
                    with virtual_clock():
                        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
                    assert [call.args[1] for call in backends[1].write_gatt_char.await_args_list] == [
                        FROZEN["Flat"], KEY_RELEASE, KEY_RELEASE,
                    ]
            finally:
                await coordinator.async_shutdown()
        else:
            flows = hass.config_entries.flow
            monkeypatch.setattr("custom_components.adjustable_bed.async_setup_entry", AsyncMock(return_value=True))
            entry = None
            if operation == "reconfigure":
                entry = MockConfigEntry(domain=const.DOMAIN, unique_id=TEST_ADDRESS, version=5, data={
                    CONF_ADDRESS: TEST_ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_ERGOBED,
                    const.CONF_PREFERRED_ADAPTER: preferred,
                })
                entry.add_to_hass(hass)
                result = await flows.async_init(
                    const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
                )
            else:
                result = await flows.async_init(const.DOMAIN, context={"source": "manual_entry"})
            flow_id = result["flow_id"]
            result = await flows.async_configure(flow_id, {const.CONF_BED_TYPE: const.BED_TYPE_SOFTIDE_335})
            if operation == "setup":
                result = await flows.async_configure(flow_id, {CONF_ADDRESS: TEST_ADDRESS})
            if result["step_id"] == "reconfigure_route":
                result = await flows.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: variant})
            assert result["step_id"] == "profile_questions"
            result = await flows.async_configure(flow_id, {
                const.CONF_PROTOCOL_VARIANT: variant, const.CONF_BLE_DEVICE_NAME: name,
            })
            if operation == "setup":
                assert result["step_id"] == "finish_settings"
                result = await flows.async_configure(flow_id, {const.CONF_PREFERRED_ADAPTER: preferred})
            result = await _advance_only_progress(hass, result)
            if entry is not None:
                assert result["step_id"] == ("migration_confirm" if success else "migration_check_failed")
                if success:
                    result = await flows.async_configure(flow_id, {"action": "apply"})
                    assert result["reason"] == "migration_applied"
                assert (entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_SOFTIDE_335) is success
            elif success:
                assert result["step_id"] == "verify_connection"
                result = await flows.async_configure(flow_id, {})
                assert result["type"] is FlowResultType.CREATE_ENTRY
            else:
                assert result["step_id"] == "verify_connection"
                assert set(options_of(form_fields(result["data_schema"])["action"])) == {"retry", "change_app"}
                assert not hass.config_entries.async_entries(const.DOMAIN)

        host_backend.assert_not_called()
        other_backend.assert_not_called()
        assert len(backends) == (2 if success else int(case == "refresh_lost"))
        assert all(device.details["source"] == proxy.source for device in devices)
        if backends:
            backends[0].clear_cache.assert_awaited_once()
            backends[0].write_gatt_char.assert_not_awaited()
            backends[0].disconnect.assert_awaited()
            assert not backends[0].is_connected
        if success:
            backends[1].clear_cache.assert_not_awaited()
            backends[1].disconnect.assert_awaited_once()
            if operation != "runtime":
                backends[1].write_gatt_char.assert_not_awaited()
    finally:
        remove_other()
        remove_proxy()
        remove_host()


@pytest.mark.parametrize(
    ("variant", "case"),
    [
        ("sfd1_p1", "fresh"),
        ("sfd1_p2", "fresh"),
        ("sfd1_p1", "live_name"),
        ("sfd1_p2", "cached_name"),
        ("sfd1_p2", "wrong_proxy"),
        ("sfd1_p1", "unsupported_cache"),
    ],
)
async def test_public_setup_checks_fresh_roles_and_name_on_actual_peer(
    hass,
    enable_custom_integrations,
    advertise,
    variant,
    case,
):
    api = Mock()
    initial = proxy_client(variant, api, caching=True, can_clear=case != "unsupported_cache")
    initial.services = gatt("sfd1_p2" if variant == "sfd1_p1" else "sfd1_p1")
    refreshed = proxy_client(
        variant,
        Mock() if case == "wrong_proxy" else api,
        caching=True,
    )
    advertise(
        refreshed,
        {"live_name": "Different bed", "cached_name": None}.get(case, NAMES[variant]),
    )
    initial._connected_scanner = refreshed._connected_scanner
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": "manual_entry"})
    flow_id = result["flow_id"]
    assert result["step_id"] == "select_app"
    result = await manager.async_configure(
        flow_id, {const.CONF_BED_TYPE: const.BED_TYPE_SOFTIDE_335}
    )
    assert result["step_id"] == "manual_entry"
    result = await manager.async_configure(flow_id, {CONF_ADDRESS: TEST_ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(
        flow_id,
        {
            const.CONF_PROTOCOL_VARIANT: variant,
            const.CONF_BLE_DEVICE_NAME: NAMES[variant],
        },
    )
    assert result["step_id"] == "finish_settings"
    connect = AsyncMock(side_effect=[initial, refreshed])
    with patch("bleak_retry_connector.establish_connection", connect):
        result = await manager.async_configure(flow_id, {})
        result = await _advance_only_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    assert all(not call.kwargs["use_services_cache"] for call in connect.await_args_list)
    initial.read_gatt_char.assert_not_awaited()
    initial.write_gatt_char.assert_not_awaited()
    refreshed.write_gatt_char.assert_not_awaited()
    if case in ("live_name", "cached_name"):
        initial.clear_cache.assert_not_awaited()
        connect.assert_not_awaited()
    elif case == "unsupported_cache":
        initial.clear_cache.assert_not_awaited()
        assert connect.await_count == 1
    else:
        initial.clear_cache.assert_awaited_once()
        assert connect.await_count == 2
    refreshed.read_gatt_char.assert_not_awaited()
    if case == "fresh":
        created = await manager.async_configure(flow_id, {})
        assert created["type"] is FlowResultType.CREATE_ENTRY
    else:
        assert set(options_of(form_fields(result["data_schema"])["action"])) == {
            "retry",
            "change_app",
        }
        assert not hass.config_entries.async_entries(const.DOMAIN)


@pytest.mark.parametrize(
    ("variant", "case"),
    [
        ("sfd1_p1", "fresh"),
        ("sfd1_p2", "fresh"),
        ("sfd1_p1", "wrong_address"),
        ("sfd1_p2", "wrong_proxy"),
        ("sfd1_p2", "missing_role"),
    ],
)
async def test_runtime_qualifies_fresh_proxy_table(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    advertise,
    variant,
    case,
):
    api = Mock()
    old = proxy_client(variant, api, caching=True)
    client = proxy_client(variant, Mock() if case == "wrong_proxy" else api, caching=True)
    advertise(client, NAMES[variant])
    old._connected_scanner = client._connected_scanner
    if case == "wrong_address":
        old._backend._address_as_int -= 1
    elif case == "missing_role":
        client.services = gatt("sfd1_p1")
    mock_establish_connection.side_effect = [old, client]
    entry = MockConfigEntry(domain=const.DOMAIN, data=data(variant), unique_id=TEST_ADDRESS)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    try:
        assert await coordinator.async_connect() is (case == "fresh")
        old.write_gatt_char.assert_not_awaited()
        old.read_gatt_char.assert_not_awaited()
        if case == "wrong_address":
            old.clear_cache.assert_not_awaited()
            assert mock_establish_connection.await_count == 1
        else:
            old.clear_cache.assert_awaited_once()
            assert mock_establish_connection.await_count == 2
        assert all(
            not call.kwargs["use_services_cache"]
            for call in mock_establish_connection.await_args_list
        )
        if case == "fresh":
            with virtual_clock():
                await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
            assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
                FROZEN["Flat"],
                KEY_RELEASE,
                KEY_RELEASE,
            ]
        else:
            client.read_gatt_char.assert_not_awaited()
            client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("variant", "outcome"),
    [
        ("sfd1_p1", "settled"),
        ("sfd1_p2", "stalled"),
        ("sfd1_p1", "disconnect_failed"),
        ("sfd1_p2", "release_stalled"),
        ("sfd1_p1", "scoped_active"),
        ("sfd1_p2", "scoped_expired"),
        ("sfd1_p2", "scoped_settled"),
    ],
)
async def test_public_stop_fences_unattributable_proxy_responses(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    enable_custom_integrations,
    advertise,
    variant,
    outcome,
):
    api = Mock()
    client = proxy_client(variant, api, can_clear=False)
    advertise(client, NAMES[variant])
    proxy = client._backend
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(domain=const.DOMAIN, data=data(variant), unique_id=TEST_ADDRESS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = loaded_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    assert isinstance(runtime.controller, Softide335Controller)
    client.clear_cache.assert_not_awaited()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    device = next(entity.device_id for entity in entities if entity.device_id)
    started = asyncio.Event()
    responses = asyncio.Queue()
    frames = []
    scoped = outcome.startswith("scoped_")
    settled = outcome in ("settled", "scoped_settled")
    fails_close = outcome in ("scoped_active", "scoped_expired", "disconnect_failed")
    lease = LEASE if scoped else {}

    async def write(address, handle, frame, response):
        writer = client.services.get_characteristic(app.ROUTES[variant].write)
        assert (address, handle, response) == (PEER, writer.handle, True)
        frames.append(frame)
        if frame == FROZEN["Head raise"]:
            started.set()
        elif settled or len(frames) == 3:
            responses.put_nowait(None)
        await responses.get()

    api.bluetooth_gatt_write = write

    async def real_proxy_write(*args, **kwargs):
        await ESPHomeClient.write_gatt_char(proxy, *args, **kwargs)

    client.write_gatt_char.side_effect = real_proxy_write
    close = proxy.disconnect.side_effect

    async def disconnect():
        if fails_close:
            if outcome == "scoped_expired":
                # ESPHome can drop its local state without an acknowledged close.
                client.is_connected = proxy.is_connected = False
                runtime._on_disconnect(client)
            raise BleakError("disconnect did not reply")
        await close()

    async def late_reply():
        # This response has the same address and handle as either zero write.
        await asyncio.sleep(transport.IO_TIMEOUT + 0.25)
        responses.put_nowait(None)

    proxy.disconnect.side_effect = disconnect
    addr_lock = async_get_connect_lock(hass, TEST_ADDRESS)
    with virtual_clock():
        moving = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN,
                "timed_move",
                {
                    "device_id": device,
                    "motor": "back",
                    "direction": "up",
                    "duration_ms": 750 if scoped else 1000,
                    **lease,
                },
                blocking=True,
            )
        )
        await started.wait()
        if outcome == "scoped_expired":
            await asyncio.sleep(0.8)
        stop = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN,
                "stop_all",
                {"device_id": device, **lease},
                blocking=True,
            )
        )
        await asyncio.sleep(0.1)
        assert not stop.done()
        assert addr_lock.proxy_write_in_flight
        assert frames == [FROZEN["Head raise"]]
        reply = None
        if settled or outcome == "release_stalled":
            responses.put_nowait(None)
        else:
            reply = asyncio.create_task(late_reply())
        stopped, _moved = await asyncio.gather(stop, moving, return_exceptions=True)
        if reply is not None:
            await reply
        if settled:
            assert stopped is None
            assert frames == [FROZEN["Head raise"], KEY_RELEASE, KEY_RELEASE]
            proxy.disconnect.assert_not_awaited()
        else:
            assert isinstance(stopped, HomeAssistantError)
            assert stopped.translation_key == transport.UNCONFIRMED
            # The release goes out before the link is closed.
            expected = [FROZEN["Head raise"], KEY_RELEASE, KEY_RELEASE]
            assert frames == expected
            proxy.disconnect.assert_awaited()
            assert addr_lock.proxy_disconnect_pending == fails_close
            if fails_close:
                if scoped:
                    with pytest.raises(BedNotConnectedError) as repeated:
                        await hass.services.async_call(
                            const.DOMAIN,
                            "stop_all",
                            {"device_id": device, **LEASE},
                            blocking=True,
                        )
                    assert repeated.value.translation_key == transport.UNCONFIRMED
                with pytest.raises(BedNotConnectedError) as idle:
                    await hass.services.async_call(
                        const.DOMAIN,
                        "stop_all",
                        {"device_id": device},
                        blocking=True,
                    )
                assert idle.value.translation_key == transport.UNCONFIRMED
                # An open link takes every later STOP, a dropped one none.
                again = [KEY_RELEASE] * 2 if client.is_connected else []
                assert frames == expected + again
                back = next(entity for entity in entities if entity.translation_key == "back")
                with pytest.raises(BedNotConnectedError) as motor:
                    await hass.services.async_call(
                        "cover",
                        "stop_cover",
                        {"entity_id": back.entity_id},
                        blocking=True,
                    )
                assert motor.value.translation_key == transport.UNCONFIRMED
                expected += again * 2
                assert frames == expected
                flat = next(
                    entity for entity in entities if entity.translation_key == "preset_flat"
                )
                with pytest.raises(HomeAssistantError):
                    await hass.services.async_call(
                        "button",
                        "press",
                        {"entity_id": flat.entity_id},
                        blocking=True,
                    )
                assert frames == expected
                assert mock_establish_connection.await_count == 1
                assert addr_lock.proxy_disconnect_pending
                # Restore availability only by confirming the captured close.
                proxy.disconnect.side_effect = close
    await hass.config_entries.async_unload(entry.entry_id)
