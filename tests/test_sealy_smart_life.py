"""Check the sealed Sealy Smart Life China vectors and BLE session."""

from __future__ import annotations

import asyncio
import json
from dataclasses import astuple
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from bleak.backends.device import BLEDevice
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.sealy_smart_life import SealySmartLifeController
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import sealy_smart_life as wire
from custom_components.adjustable_bed.const import (
    BED_TYPE_SEALY_SMART_LIFE,
    CONF_BLE_DEVICE_NAME,
    DOMAIN,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles.sealy_smart_life import receiver_id
from custom_components.adjustable_bed.profiles.sleep_assist_pro import EE00
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from tests.form_helpers import NEW_BED_ROUTES, form_answers, form_fields, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_detection import _make_service_info
from tests.test_setup_routes import ADDRESS as SETUP_ADDRESS
from tests.test_setup_routes import _typed

VECTORS = json.loads(
    Path(__file__).with_name("fixtures").joinpath("sealy_smart_life_vectors.json").read_text()
)
TX = {case["id"]: bytes.fromhex(case["expected_bytes"]) for case in VECTORS["tx"]}
NAME = "KSPSBEDDEMO"
ADDRESS = "AA:BB:CC:DD:EE:FF"
OTHER_ADDRESS = "AA:BB:CC:DD:EE:F0"
OLD_NAME = "KSPSBEDOLD"


def entry_data(name=NAME, address=ADDRESS):
    return {
        "bed_type": BED_TYPE_SEALY_SMART_LIFE,
        "address": address,
        "name": "Sealy bed",
        "disable_angle_sensing": True,
        "has_massage": True,
        CONF_BLE_DEVICE_NAME: name,
    }


@pytest.mark.parametrize("case", VECTORS["tx"], ids=[case["id"] for case in VECTORS["tx"]])
def test_sealed_writes(case):
    args = case["inputs"]
    match case["id"]:
        case "event-10001":
            result = wire.literal(wire.STOP, args["id"])
        case "event-10019":
            result = wire.literal(wire.MASSAGE_OFF, args["id"])
        case "poll":
            result = wire.status(args["id"])
        case "demo-1" | "demo-2" | "demo-3":
            height = ("low", "medium", "high")[args["bed_height"] - 1]
            result = wire.demo(height, args["id"], args["ts"])
        case _:
            result = wire.key(args["key"], args["id"], args["ts"])
    assert result == TX[case["id"]]


@pytest.mark.parametrize("case", VECTORS["rx"], ids=[case["id"] for case in VECTORS["rx"]])
def test_sealed_feedback(case):
    report = wire.feedback(case["notification"].encode())
    if case["expected"] is None:
        assert report is None
    else:
        assert report is not None
        assert astuple(report) == tuple(case["expected"].values())


@pytest.mark.parametrize("name", ["KSPSBEDDEMO", "KSSLBED00DEMO"])
def test_shared_names_only_offer_sealy_as_an_explicit_choice(name):
    detected = detect_bed_type_detailed(
        _make_service_info(name=name, service_uuids=[EE00.service_uuid])
    )
    assert detected.bed_type != BED_TYPE_SEALY_SMART_LIFE
    assert BED_TYPE_SEALY_SMART_LIFE in detected.ambiguous_types
    assert detected.confidence < 0.7


def test_setup_name_validation(hass):
    data = {"bed_type": BED_TYPE_SEALY_SMART_LIFE, CONF_BLE_DEVICE_NAME: "ksslbed00DEMO"}
    profile = setup_profile_for(data)
    assert profile is not None
    assert profile.errors(data, FlowContext(hass)) == {
        CONF_BLE_DEVICE_NAME: "sealy_smart_life_name"
    }
    assert [receiver_id(f"KSSLBED{side}DEMO") for side in ("00", "03", "06", "09")] == [
        "KSSLBED00DEMO"
    ] * 4
    assert receiver_id("KSSLBED10DEMO") is None


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
async def test_setup_offers_the_exact_name_question(hass, route):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(name=NAME, address=ADDRESS)
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, route, BED_TYPE_SEALY_SMART_LIFE, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    assert CONF_BLE_DEVICE_NAME in form_fields(form["data_schema"])


def client_for(
    *,
    name=NAME,
    peer_address=ADDRESS,
    address=ADDRESS,
    properties=("write", "write-without-response"),
    rx=("notify",),
    capacity=180,
):
    writer = SimpleNamespace(
        uuid=EE00.write_uuid,
        handle=2,
        properties=properties,
        max_write_without_response_size=capacity,
        descriptors=[],
    )
    notifier = SimpleNamespace(uuid=EE00.notify_uuid, handle=3, properties=rx, descriptors=[])
    service = SimpleNamespace(uuid=EE00.service_uuid, characteristics=[writer, notifier])
    client = MagicMock(address=address, is_connected=True, services=[service])
    client._connected_device = (
        BLEDevice(peer_address, name, {"source": "rerouted"}) if name is not None else None
    )
    client._connected_scanner = SimpleNamespace(source="rerouted")
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    return client


def make_controller(client):
    coord = SimpleNamespace(
        position_started_at=None,
        position_sides={},
        client=client,
        address=ADDRESS,
        cancel_command=asyncio.Event(),
        record_command_trace=Mock(),
        handle_controller_state_updates=Mock(),
        motor_count=2,
        motor_pulse_count=2,
    )
    return coord, SealySmartLifeController(coord, NAME)


@pytest.mark.parametrize(
    "peer_name,peer_address,client_address,rx,works",
    [
        (NAME, ADDRESS, ADDRESS, ("notify",), True),
        (NAME.lower(), ADDRESS, ADDRESS, ("notify",), False),
        (None, ADDRESS, ADDRESS, ("notify",), False),
        (NAME, OTHER_ADDRESS, ADDRESS, ("notify",), False),
        (NAME, ADDRESS, OTHER_ADDRESS, ("notify",), False),
        (NAME, ADDRESS, ADDRESS, ("indicate",), False),
    ],
)
async def test_setup_probe_checks_live_identity_and_roles_without_writing(
    hass, monkeypatch, peer_name, peer_address, client_address, rx, works
):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    client = client_for(name=peer_name, peer_address=peer_address, address=client_address, rx=rx)
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    planned = BLEDevice(ADDRESS, NAME, {"source": "planned"})
    monkeypatch.setattr(
        config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, planned)
    )
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    monkeypatch.setattr(config_flow, "client_source", lambda _client: None)
    information_read = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", information_read)

    report = await flow._probe_capabilities(
        ADDRESS, "auto", BED_TYPE_SEALY_SMART_LIFE, sealy_smart_life_name=NAME
    )
    assert report.sealy_smart_life_receiver == (NAME if works else None), report.error
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    client.disconnect.assert_awaited_once()
    information_read.assert_not_awaited()


@pytest.mark.parametrize(
    "properties,response",
    [
        (("write",), True),
        (("write-without-response",), False),
        (("write", "write-without-response"), False),
    ],
)
async def test_admission_poll_feedback_and_tap(properties, response, monkeypatch):
    monkeypatch.setattr("time.time", lambda: 1700000000)
    client = client_for(properties=properties)
    writer, notifier = client.services[0].characteristics
    coord, control = make_controller(client)

    with virtual_clock() as clock:
        with pytest.raises(BedNotConnectedError):
            await control.preset_flat()
        await control.start_notify()
        target, notify = client.start_notify.await_args.args
        assert target is notifier
        await control.async_refresh_diagnostics()
        assert clock.now == pytest.approx(2.0)
        notify(notifier, bytearray(VECTORS["rx"][0]["notification"].encode()))
        coord.handle_controller_state_updates.assert_called_with(
            UNDER_BED_LIGHTS_ON(True),
            MASSAGE_TIMER_MINUTES(10),
        )
        await control.massage_off()

    assert [(call.args, call.kwargs) for call in client.write_gatt_char.await_args_list] == [
        ((writer, TX[event]), {"response": response})
        for event in ("poll", "event-10019", "event-10002")
    ]


async def test_link_needs_space_for_whole_envelope():
    client = client_for(capacity=20)
    _, control = make_controller(client)
    await control.start_notify()
    with pytest.raises(BedNotConnectedError, match="complete Sealy"):
        await control.move_back_up()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("replace_link", [False, True])
async def test_cancelled_hold_refreshes_identical_bytes_and_releases_on_origin(
    replace_link, monkeypatch
):
    monkeypatch.setattr("time.time", lambda: 1700000000)
    client = client_for()
    replacement = client_for()
    coord, control = make_controller(client)
    writes = []
    with virtual_clock() as clock:
        await control.start_notify()

        async def write(_char, frame, *, response):
            writes.append((round(clock.now * 1000), frame, response))
            if len(writes) == 2:
                if replace_link:
                    control.on_disconnect()
                    coord.client = replacement
                    await control.start_notify()
                coord.cancel_command.set()

        client.write_gatt_char.side_effect = write
        if replace_link:
            with pytest.raises(BedNotConnectedError):
                await control.hold_control("back_up", 1200)
        else:
            await control.hold_control("back_up", 1200)

    assert writes == [(0, TX["event-10007"], False), (400, TX["event-10007"], False)] + (
        [] if replace_link else [(600, TX["event-10001"], False)]
    )
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("key", "event"), [
    ("program_memory_1", "event-10047"),
    ("program_tv", "event-10048"),
    ("program_reading", "event-10049"),
])
async def test_confirmed_save_uses_app_timer_and_releases(key, event, monkeypatch):
    monkeypatch.setattr("time.time", lambda: 1700000000)
    client = client_for()
    _, control = make_controller(client)
    spec = next(spec for spec in control.controller_button_specs if spec.key == key)
    assert spec.requires_confirmation and spec.enforce_confirmation and spec.hold is None
    confirmed = spec.confirmed_press_fn
    assert confirmed is not None

    with pytest.raises(ServiceValidationError) as error:
        await spec.press_fn(control)
    assert error.value.translation_key == "button_confirmation_required"
    client.write_gatt_char.assert_not_awaited()

    writes = []
    with virtual_clock() as clock:
        async def write(_char, frame, *, response):
            writes.append((round(clock.now * 1000), frame))

        client.write_gatt_char.side_effect = write
        await control.start_notify()
        await confirmed(control)

    assert writes == [
        (offset, TX[event]) for offset in range(0, 6400, 400)
    ] + [(6400, TX["event-10001"])]


async def test_cancelling_an_inflight_press_settles_before_release(monkeypatch):
    monkeypatch.setattr("time.time", lambda: 1700000000)
    client = client_for()
    _, control = make_controller(client)
    started = asyncio.Event()
    finish_write = asyncio.Event()
    frames = []

    async def write(_char, frame, *, response):
        frames.append(frame)
        if frame == TX["event-10007"]:
            started.set()
            await finish_write.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await control.start_notify()
        movement = asyncio.create_task(control.move_back_up())
        await started.wait()
        movement.cancel()
        await asyncio.sleep(0)
        assert frames == [TX["event-10007"]]
        assert not movement.done()
        finish_write.set()
        with pytest.raises(asyncio.CancelledError):
            await movement
    assert frames == [TX["event-10007"], TX["event-10001"]]


@pytest.mark.parametrize("reconfigure", [False, True])
@pytest.mark.parametrize("peer_name", [NAME, OLD_NAME])
async def test_public_flow_checks_the_opened_peer_before_saving(
    hass,
    enable_custom_integrations,
    monkeypatch,
    reconfigure,
    peer_name,
):
    # The scanner hint and backend peer are intentionally separate objects.
    evidence, _ = _fresh_gate("hci0", -55)
    planned = BLEDevice(SETUP_ADDRESS, NAME, {"source": "hci0"})
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, planned))
    )
    client = client_for(name=peer_name, peer_address=planned.address, address=planned.address)
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    manager = hass.config_entries.flow
    entry = None
    if reconfigure:
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=planned.address,
            data=entry_data(OLD_NAME, address=planned.address),
        )
        entry.add_to_hass(hass)
        result = await manager.async_init(DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(
            result["flow_id"], {"bed_type": BED_TYPE_SEALY_SMART_LIFE}
        )
    else:
        result = await _typed(hass, BED_TYPE_SEALY_SMART_LIFE)
    assert result["step_id"] == "profile_questions"
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {CONF_BLE_DEVICE_NAME: NAME})
    if not reconfigure:
        result = await _settings(hass, result, {"name": "Sealy bed"})
    result = await _advance_progress(hass, result)
    if entry is not None:
        assert entry.data[CONF_BLE_DEVICE_NAME] == OLD_NAME
        if peer_name == NAME:
            assert result["step_id"] == "migration_confirm"
            result = await manager.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[CONF_BLE_DEVICE_NAME] == NAME
        else:
            assert result["step_id"] == "migration_check_failed"
            manager.async_abort(flow_id)
    elif peer_name == NAME:
        result = await manager.async_configure(flow_id, {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_BLE_DEVICE_NAME] == NAME
    else:
        assert result["reason"] == "sealy_smart_life_gatt"
    connect.assert_awaited_once()
    assert connect.await_args.args[1] is planned
    client.write_gatt_char.assert_not_awaited()


async def test_configure_cannot_write_a_different_name(hass, enable_custom_integrations):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data=entry_data())
    entry.add_to_hass(hass)
    manager = hass.config_entries.options
    menu = await manager.async_init(entry.entry_id)
    result = await manager.async_configure(menu["flow_id"], {"next_step_id": "settings"})
    assert CONF_BLE_DEVICE_NAME not in form_fields(result["data_schema"])
    data = form_answers(result)
    with pytest.raises(InvalidData):
        await manager.async_configure(
            result["flow_id"],
            {**data, CONF_BLE_DEVICE_NAME: OLD_NAME},
        )
    await manager.async_configure(result["flow_id"], data)
    assert entry.data[CONF_BLE_DEVICE_NAME] == NAME
    assert CONF_BLE_DEVICE_NAME not in entry.options


@pytest.mark.parametrize("peer_name", [NAME, OLD_NAME])
async def test_coordinator_qualifies_the_rerouted_peer(
    hass,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    peer_name,
):
    entry = MockConfigEntry(domain=DOMAIN, unique_id=ADDRESS, data=entry_data())
    entry.add_to_hass(hass)
    client = client_for(name=peer_name)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    mock_async_ble_device_from_address.return_value = BLEDevice(
        ADDRESS, NAME, {"source": "planned"}
    )
    coord = AdjustableBedCoordinator(hass, entry)
    try:
        with virtual_clock():
            assert await coord.async_connect() is (peer_name == NAME)
        assert mock_establish_connection.await_args.args[1].name == NAME
        assert client.start_notify.await_count == int(peer_name == NAME)
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coord.async_shutdown()


@pytest.fixture
async def registered_sealy(
    hass,
    enable_custom_integrations,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    monkeypatch,
):
    """Load the normal HA entities with command-driven polling for determinism."""
    monkeypatch.setattr(SealySmartLifeController, "diagnostic_poll_interval", None)
    mock_async_ble_device_from_address.return_value = BLEDevice(
        ADDRESS, NAME, {"source": "planned"}
    )
    client = client_for()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ADDRESS,
        version=5,
        data={**entry_data(), "connection_mode": "always"},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    demo = registry.async_get_or_create(
        "button",
        DOMAIN,
        f"{ADDRESS}_anti_snore_demo_low",
        config_entry=entry,
        disabled_by=None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = entry_runtime(hass, entry.entry_id)
    assert isinstance(coord, AdjustableBedCoordinator)
    assert await coord.async_connect()
    try:
        yield client, coord, demo.entity_id
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_public_demo_requires_confirmation_and_sends_only_the_demo(
    hass,
    registered_sealy,
    monkeypatch,
):
    client, coord, demo = registered_sealy
    monkeypatch.setattr("time.time", lambda: 1700000000)
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call("button", "press", {"entity_id": demo}, blocking=True)
    assert error.value.translation_key == "button_confirmation_required"
    client.write_gatt_char.assert_not_awaited()
    await hass.services.async_call(
        DOMAIN,
        "press_confirmed",
        {"entity_id": demo, "confirmed": True},
        blocking=True,
    )
    await coord.async_disconnect()
    assert [args.args[1] for args in client.write_gatt_char.await_args_list] == [TX["demo-1"]]


async def test_public_light_uses_fresh_feedback_after_disconnect(
    hass,
    registered_sealy,
    mock_establish_connection,
    monkeypatch,
):
    client, coord, _demo = registered_sealy
    monkeypatch.setattr("time.time", lambda: 1700000000)
    registry = er.async_get(hass)
    light = registry.async_get_entity_id(
        "light", DOMAIN, coord.entity_unique_id("under_bed_lights")
    )
    timer = registry.async_get_entity_id(
        "sensor",
        DOMAIN,
        coord.entity_unique_id("sealy_smart_life_massage_timer"),
    )
    assert light is not None
    assert timer is not None
    old_sender, old_callback = client.start_notify.await_args.args
    on = bytearray(VECTORS["rx"][0]["notification"].encode())
    off = bytearray(VECTORS["rx"][1]["notification"].encode())
    old_callback(old_sender, on)
    assert coord.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    assert coord.controller_state.get(MASSAGE_TIMER_MINUTES) == 10
    with virtual_clock():
        await coord.async_disconnect()
        assert coord.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        assert coord.controller_state.get(MASSAGE_TIMER_MINUTES) is None
        light_state = hass.states.get(light)
        timer_state = hass.states.get(timer)
        assert light_state is not None and light_state.state == "unknown"
        assert timer_state is not None and timer_state.state == "unknown"
        replacement = client_for()
        mock_establish_connection.return_value = replacement
        assert await coord.async_connect()
        notifier, notify = replacement.start_notify.await_args.args

        async def stale_reply(_char, frame, *, response):
            if frame == TX["poll"]:
                old_callback(old_sender, off)

        replacement.write_gatt_char.side_effect = stale_reply
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
        assert error.value.translation_key == "light_state_unknown"
        assert [args.args[1] for args in replacement.write_gatt_char.await_args_list] == [
            TX["poll"]
        ]
        assert coord.controller_state.get(MASSAGE_TIMER_MINUTES) is None

        async def fresh_reply(_char, frame, *, response):
            if frame == TX["poll"]:
                notify(notifier, off)

        replacement.write_gatt_char.side_effect = fresh_reply
        await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
        assert [args.args[1] for args in replacement.write_gatt_char.await_args_list] == [
            TX[key] for key in ("poll", "poll", "event-10024", "event-10002")
        ]
        assert coord.controller_state.get(MASSAGE_TIMER_MINUTES) == 21
