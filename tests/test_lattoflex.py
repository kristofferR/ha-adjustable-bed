"""Lattoflex 1.3.1 (11) signed vectors and the admitted BlueZ controller."""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import asdict
from itertools import groupby, pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed import position_estimate as pe
from custom_components.adjustable_bed.beds.vibradorm.lattoflex import (
    LattoflexController,
    probe_receiver,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import vibradorm as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import lattoflex as app
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_jd_jingzao import bluez_transport as bluez_transport
from tests.test_position_estimate_entities import entity_id
from tests.test_position_estimate_entities import octo_bed as octo_bed
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_LATTOFLEX
RECEIVER = const.CONF_LATTOFLEX_RECEIVER
OTHER = "11:22:33:44:55:77"
FIXTURE = Path(__file__).parent / "fixtures/lattoflex/vectors.json"
VECTORS = json.loads(FIXTURE.read_text())
BOTH_ACCESSORIES = "3d1f06310000000000"
BACK_AND_HEIGHT = "3d1200000000000000"
INERT_REPLIES = {
    "003d3d": BOTH_ACCESSORIES,
    "003d3f": "3f017dfa7dc8fa00",
    "003d11": "1101033c",
    "003d35": "35000001",
}


def selection(address=ADDRESS):
    return {"address": address, "name": "Bed", "bed_type": BED, RECEIVER: address}


@pytest.mark.parametrize("row", VECTORS["test_vectors"], ids=lambda row: row["id"])
def test_existing_cbi_encoder_reproduces_frozen_literals(row):
    parameters = row["inputs"]
    kind = parameters["builder"]
    if kind == "radial":
        axis = {"leg": "legs", "foot": "feet", "bed": "bed_height"}.get(parameters["axis"], parameters["axis"])
        word = app.DIRECTIONS[axis][parameters["direction"] == "down"]
        actual = codec.command(word)
    elif kind == "flat":
        actual = codec.command(0)
    elif kind in ("drawing", "position"):
        if kind == "drawing":
            targets = app.drawing_targets(*(round(100 * value) for value in parameters["fractions"]))
        else:
            name = row["id"]
            if name.startswith("V-PF"):
                targets = app.FINDER_POSITIONS[int(name.removeprefix("V-PF")) - 1].targets
            elif name.startswith("V-LM"):
                targets = app.MEMORY_POSITIONS[int(name.removeprefix("V-LM")) - 1]
            else:
                targets = tuple(parameters["targets"])
        actual = app.target_frame(targets)
    elif kind == "setting":
        actual = codec.command(app.Family[parameters["kind"].upper()], bytes((parameters["level"], parameters["minutes"])))
    elif kind == "query":
        actual = app.query(app.Family[parameters["kind"].upper()])
    else:
        assert kind == "descriptor"
        # Bleak owns CCCD setup, which is not a CBI write.
        actual = bytes((1, 0))
    assert actual == bytes.fromhex(row["expected_bytes"])


@pytest.mark.parametrize("row", VECTORS["feedback_fixtures"], ids=lambda row: row["id"])
def test_only_app_consumed_report_fields_are_decoded(row):
    raw = bytes.fromhex(row["input_bytes"])
    decoded = app.parse_report(raw)
    assert decoded is not None
    family, report = decoded
    expected = row["expected"]
    assert family.name.lower() == expected["kind"]
    if isinstance(report, app.BedInfo):
        assert asdict(report) == {key: expected[key] for key in ("mask", "lamp", "heating")}
        assert app.parse_report(raw[:8]) is None
    elif isinstance(report, app.EngineInfo):
        assert tuple(expected["positions"]) == report.axes
        assert app.parse_report(raw[:7]) == decoded
        assert app.parse_report(raw[:6]) is None
    else:
        assert asdict(report) == {"on": expected["on"], "level": expected["level"], "minutes": expected["timer_minutes"]}
        assert app.parse_report(raw[:3]) is None


def receiver(
    bluez_transport, *, address=ADDRESS, replies=None, native=True, proxy=False, slow=None
):
    """``slow`` gives the seconds the first write of a frame takes."""
    slow = dict(slow or {})
    table = FakeServices({
        "services": {codec.SERVICE_UUID: [codec.CBI_CHAR_UUID, codec.RESPONSE_CHAR_UUID]},
        "properties": {codec.CBI_CHAR_UUID: ["write-without-response"], codec.RESPONSE_CHAR_UUID: ["notify"]},
    })
    tx = table.get_characteristic(codec.CBI_CHAR_UUID)
    rx = table.get_characteristic(codec.RESPONSE_CHAR_UUID)
    sent = []
    subscriptions = []
    replies = INERT_REPLIES if replies is None else replies

    async def subscribe(char, callback):
        assert char is rx
        subscriptions.append(callback)

    async def call(message):
        assert subscriptions
        assert message.path == tx.obj[0]
        assert message.body[1]["type"].value == "command"
        frame = bytes(message.body[0]).hex()
        sent.append((asyncio.get_running_loop().time(), frame))
        if seconds := slow.pop(frame, 0):
            await asyncio.sleep(seconds)
        if reply := replies.get(frame):
            subscriptions[-1](rx, bytearray.fromhex(reply))
        return bluez_transport.ok

    client = SimpleNamespace(
        address=address, is_connected=True, services=table,
        start_notify=AsyncMock(side_effect=subscribe), stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(), pair=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    if proxy:
        source = "AA:BB:CC:DD:EE:01"
        client._connected_scanner = SimpleNamespace(source=source)
        client._backend = Mock(
            spec=ESPHomeClient, address=address, _address_as_int=int(address.replace(":", ""), 16),
            _source=source, _client=object(),
        )

        async def write(char, data, *, response):
            assert subscriptions and char is tx and not response
            frame = bytes(data).hex()
            sent.append((asyncio.get_running_loop().time(), frame))
            if reply := replies.get(frame):
                subscriptions[-1](rx, bytearray.fromhex(reply))

        client.write_gatt_char.side_effect = write
    elif native:
        bluez_transport.attach(client, tx, AsyncMock(side_effect=call))
    return SimpleNamespace(client=client, tx=tx, rx=rx, sent=sent, subscriptions=subscriptions)


async def controller_for(device, data=None):
    coordinator = _FactoryCoordinator()
    coordinator.address = ADDRESS
    coordinator.client = device.client
    coordinator.connection_generation = 1
    coordinator.record_command_trace = Mock()
    coordinator.entry.data.update(selection() if data is None else data)
    controller = await create_controller(coordinator, BED, None, coordinator.client)
    assert isinstance(controller, LattoflexController)
    coordinator.controller = controller
    session = SimpleNamespace(
        address=ADDRESS, is_current=lambda: True, persist_capability_snapshot=Mock(),
    )
    return coordinator, controller, session


@pytest.mark.parametrize("fault", ("confirmation", "peer", "backend", "scope", "duplicate", "mode", "notify", "subscription", "no_report", "wrong_sender"))
async def test_receiver_probe_fails_closed_before_any_control(bluez_transport, fault):
    data = selection()
    device = receiver(
        bluez_transport, address=OTHER if fault == "peer" else ADDRESS,
        native=fault != "backend", replies={} if fault in ("no_report", "wrong_sender") else None,
    )
    service = device.client.services.get_service(codec.SERVICE_UUID)
    if fault == "confirmation":
        data[RECEIVER] = OTHER
    elif fault == "scope":
        service.uuid = codec.STATUS_SERVICE_UUID
    elif fault == "duplicate":
        service.characteristics.append(device.tx)
    elif fault == "mode":
        device.tx.properties = ["write"]
    elif fault == "notify":
        device.rx.properties = ["indicate"]
    elif fault == "subscription":
        device.client.start_notify.side_effect = BedNotConnectedError()
    elif fault == "wrong_sender":
        original = device.client._backend._bus.call.side_effect

        async def with_wrong_role(message):
            reply = await original(message)
            device.subscriptions[-1](device.tx, bytearray.fromhex(BOTH_ACCESSORIES))
            return reply

        device.client._backend._bus.call.side_effect = with_wrong_role

    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await probe_receiver(device.client, ADDRESS, data)
    frames = [frame for _, frame in device.sent]
    assert frames == (["003d3d"] * app.QUERY_ATTEMPTS if fault in ("no_report", "wrong_sender") else [])
    device.client.pair.assert_not_called()
    device.client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("case", ("T-tap", "T-hold"))
async def test_directional_hold_follows_only_the_frozen_refreshes(bluez_transport, case):
    device = receiver(bluez_transport)
    _, controller, session = await controller_for(device)
    timing = next(item for item in VECTORS["timing_fixtures"] if item["id"] == case)

    with virtual_clock():
        await controller.async_on_connect(session)
        assert [frame for _, frame in device.sent] == list(INERT_REPLIES)
        device.sent.clear()
        start = asyncio.get_running_loop().time()
        await controller.hold_control("head_up", timing["release_ms"])
        await controller.stop_all()

    assert [[round((time - start) * 1000), bytes.fromhex(frame).hex(" ")] for time, frame in device.sent] == timing["expected"]
    assert controller.protocol_diagnostics["engine"]["axes"] == (125, 250, 125, 200, 250)
    assert not controller.supports_position_feedback


async def test_confirmed_reset_undo_finder_and_stock_memory(bluez_transport, hass):
    device = receiver(bluez_transport, proxy=True)
    _, controller, session = await controller_for(device)
    with virtual_clock() as clock:
        await controller.async_on_connect(session)
        specs = {spec.key: spec for spec in controller.controller_button_specs}
        reset = specs["lattoflex_reset_position"]
        assert reset.hold is None

        async def execute(press, **_kwargs):
            await press(controller)

        runtime = Mock(
            capability_controller=controller, controller_side=None,
            async_execute_controller_command=AsyncMock(side_effect=execute),
        )
        entity = ControllerActionButton(runtime, reset)
        entity.hass = hass
        start = clock.time()
        device.sent.clear()
        with pytest.raises(ServiceValidationError):
            await entity.async_press()
        assert not device.sent
        await entity.async_press_confirmed(True)
        assert [(round((at - start) * 1000), frame) for at, frame in device.sent] == [
            (100, "003d3f"), *((100 + at, "0000") for at in range(0, 1000, 100)), (1100, "003d3f"),
        ]
        assert controller.controller_button_available("lattoflex_undo_position")
        assert controller.persisted_app_state == {"undo": [125, 250, 125, 200, 250]}

        device.sent.clear()
        await controller.undo_position()
        await specs["lattoflex_finder_3"].press_fn(controller)
        await controller.preset_memory(2)
        await controller.apply_drawing(app.drawing_targets(20, 40, 60, 20, 100))
        # Each target goes out again while its button is down: 100, 120, 140 and 120 ms.
        assert [(frame, len(tuple(run))) for frame, run in groupby(f for _, f in device.sent)] == [
            ("000e013f7dfa7dc8fa", 10), ("003d3f", 2), ("000e013f7d7d4baf00", 9),
            ("003d3f", 1), ("000e013f6400eed500", 8),
            ("003d3f", 1), ("000e013f326496c8fa", 9),
        ]


@pytest.mark.parametrize(
    ("control", "frame", "every_ms"),
    [
        ("flat", "000e013f0000000000", 120),
        ("memory_1", "000e013ffaaf8c1e00", 140),
        ("finder_3", "000e013f7d7d4baf00", 120),
    ],
)
async def test_a_held_position_repeats_its_target_and_ends_with_nothing(
    bluez_transport, control, frame, every_ms
):
    device = receiver(bluez_transport)
    coordinator, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        assert control in controller.held_control_options
        # A quick touch on the card is a press: a second, not the time of the touch.
        key = {"finder_3": "lattoflex_finder_3"}.get(control, f"preset_{control}")
        specs = {spec.key: spec.hold for spec in controller.controller_button_specs}
        hold = specs.get(key) or controller.standard_button_hold_spec(key)
        assert (hold.control, hold.start_delay_ms, hold.tap_before_hold) == (control, 200, True)
        device.sent.clear()
        asyncio.get_running_loop().call_later(3, coordinator.cancel_command.set)
        with contextlib.suppress(asyncio.CancelledError):
            await controller.hold_control(control, 12000)
        await asyncio.sleep(5)
    (_, query), *targets = device.sent
    assert query == "003d3f" and {sent for _, sent in targets} == {frame}
    gaps = {round((b - a) * 1000) for (a, _), (b, _) in pairwise(targets)}
    assert gaps == {every_ms}
    assert targets[-1][0] - targets[0][0] == pytest.approx(3, abs=0.2)


async def test_one_slow_write_does_not_end_a_held_position(bluez_transport):
    flat = "000e013f0000000000"
    device = receiver(bluez_transport, slow={flat: 0.4})
    _, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        device.sent.clear()
        await controller.hold_control("flat", 1000)
    first, second, *_, last = [at for at, frame in device.sent if frame == flat]
    assert second - first == pytest.approx(0.52)
    assert last - first == pytest.approx(0.88)


@pytest.mark.parametrize("reply", [True, False])
async def test_undo_uses_only_the_engine_reply_before_the_latest_target(bluez_transport, reply):
    replies = dict(INERT_REPLIES)
    device = receiver(bluez_transport, replies=replies)
    _, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        await controller.preset_memory(1)
        device.sent.clear()
        if reply:
            # It reached memory 1 without an unsolicited engine report.
            replies["003d3f"] = "3f01faaf8c1e0000"
        else:
            del replies["003d3f"]
        await controller.preset_memory(2)
        requests = ["003d3f"] * (1 if reply else app.QUERY_ATTEMPTS)
        assert [frame for _, frame in device.sent] == [*requests, *["000e013f6400eed500"] * 8]

        device.sent.clear()
        if reply:
            await controller.undo_position()
            assert [frame for _, frame in device.sent] == [*["000e013ffaaf8c1e00"] * 10, "003d3f"]
        else:
            with pytest.raises(ServiceValidationError):
                await controller.undo_position()
            assert not device.sent


async def test_only_fitted_finder_axis_and_accessories_are_admitted(bluez_transport):
    device = receiver(bluez_transport, replies={**INERT_REPLIES, "003d3d": BACK_AND_HEIGHT})
    _, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        specs = {spec.key for spec in controller.controller_button_specs}
        assert "lattoflex_finder_1" in specs
        assert "lattoflex_finder_3" not in specs
        assert not controller.supports_lights
        assert not controller.controller_switch_specs
        device.sent.clear()
        with pytest.raises(ServiceValidationError):
            await controller.finder_position(app.FINDER_POSITIONS[2])
        with pytest.raises(ServiceValidationError):
            await controller.lights_toggle()
        assert not device.sent


async def test_directional_controls_do_not_reuse_an_engine_report_for_undo(bluez_transport):
    device = receiver(bluez_transport)
    _, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        await controller.move_head_up()
        assert controller.controller_button_available("lattoflex_undo_position")
        await controller.move_head_down()
        assert not controller.controller_button_available("lattoflex_undo_position")


async def test_accessory_controls_follow_reported_power_and_stock_settings(bluez_transport):
    device = receiver(bluez_transport)
    _, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        lamp = next(spec for spec in controller.controller_button_specs if spec.key == "lattoflex_lamp_memory")
        heat = next(spec for spec in controller.controller_button_specs if spec.key == "lattoflex_heating_memory")
        device.sent.clear()
        await controller.lights_toggle()
        await controller.set_light_level(4)
        await controller.set_light_timer("10 min")
        await lamp.press_fn(controller)
        await heat.press_fn(controller)
        await controller.controller_switch_specs[0].set_fn(controller, True)
        await controller.controller_number_specs[0].set_fn(controller, 2)
        await controller.controller_select_specs[0].select_fn(controller, "4 min")
    assert [frame for _, frame in device.sent] == [
        "0011003c", "003d11", "0011043c", "003d11", "0011030a", "003d11", "00110000", "003d11",
        "0035060f", "003d35", "00350101", "003d35", "00350201", "003d35", "00350004", "003d35",
    ]


async def test_only_reported_axes_are_exposed_and_stale_notifications_cannot_restore_them(bluez_transport):
    device = receiver(bluez_transport, replies={**INERT_REPLIES, "003d3d": BACK_AND_HEIGHT})
    coordinator, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        assert controller.capability_snapshot() == {"axis_mask": 0x12}
        # The app's "Angled positioning" motor tilts the bed; its released key stays.
        assert [(spec.key, spec.translation_key) for spec in controller.motor_control_specs] == [
            ("back", "back"), ("bed_height", "bed_tilt"),
        ]
        assert [frame for _, frame in device.sent] == ["003d3d", "003d3f"]
        with pytest.raises(ServiceValidationError):
            await controller.move_head_up()
        await controller.move_bed_height_down()
        assert [frame for _, frame in device.sent][-1] == "0006"

        coordinator.connection_generation += 1
        device.subscriptions[-1](device.rx, bytearray.fromhex(BOTH_ACCESSORIES))
        assert controller.capability_snapshot() == {"axis_mask": 0x12}
        with pytest.raises(BedNotConnectedError):
            await controller.move_back_up()


@pytest.mark.parametrize("end", ("cancel", "expiry", "generation", "bus"))
async def test_native_busy_retry_cannot_cross_original_dispatch_boundary(bluez_transport, end):
    device = receiver(bluez_transport)
    coordinator, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        call = device.client._backend._bus.call
        call.reset_mock()

        async def busy(message):
            assert bytes(message.body[0]) == b"\x00\x03"
            if end == "cancel":
                coordinator.cancel_command.set()
            elif end == "expiry":
                await asyncio.sleep(0.11)
            elif end == "generation":
                coordinator.connection_generation += 1
            else:
                device.client._backend._bus = SimpleNamespace(call=AsyncMock())
            return bluez_transport.busy

        call.side_effect = busy
        if end in ("generation", "bus"):
            with pytest.raises(BedNotConnectedError):
                await controller.hold_control("head_up", 235)
        else:
            await controller.hold_control("head_up", 235)
        call.assert_awaited_once()
        if end == "bus":
            device.client._backend._bus.call.assert_not_called()


async def test_expired_gatt_queue_never_dispatches(bluez_transport):
    device = receiver(bluez_transport)
    _, controller, session = await controller_for(device)
    with virtual_clock():
        await controller.async_on_connect(session)
        device.sent.clear()
        async with controller.ble_lock:
            running = asyncio.create_task(controller.hold_control("head_up", 235))
            await asyncio.sleep(0.12)
        await running
    assert not device.sent


async def test_shared_vibradorm_advertisement_does_not_select_lattoflex(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.service_uuids = [codec.SERVICE_UUID]
    info.name = info.device.name = "VMAT"
    detection = await asyncio.to_thread(detect_bed_type_detailed, info)
    assert detection.bed_type != BED
    assert BED not in (detection.ambiguous_types or ())
    assert standalone_only_app(BED) == "Lattoflex"


@pytest.mark.parametrize("route", ("manual", "reconfigure"))
@pytest.mark.parametrize("valid", (True, False))
async def test_setup_requires_same_link_bed_report(
    hass, enable_custom_integrations, monkeypatch, bluez_transport, route, valid,
):
    device = receiver(bluez_transport, replies={"003d3d": BACK_AND_HEIGHT} if valid else {})
    evidence, advertised = _fresh_gate("hci0", -55)
    advertised.address = ADDRESS
    monkeypatch.setattr(app, "QUERY_INTERVAL", 0.01)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, advertised)))
    connect = AsyncMock(return_value=device.client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    manager = hass.config_entries.flow

    entry = None
    if route == "reconfigure":
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Existing bed", "bed_type": const.BED_TYPE_LINAK},
        )
        entry.add_to_hass(hass)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(result["flow_id"], {"bed_type": BED})
    else:
        result = await _typed(hass, BED)

    assert result["step_id"] == "profile_questions"
    flow = result["flow_id"]
    result = await manager.async_configure(flow, {RECEIVER: ADDRESS})
    if entry is None:
        result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    if entry is None:
        assert result["step_id"] == ("verify_connection" if valid else "retry_lattoflex_receiver")
        if valid:
            result = await manager.async_configure(flow, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][RECEIVER] == ADDRESS
            assert result["data"]["capabilities"][BED] == {"axis_mask": 0x12}
        else:
            manager.async_abort(flow)
    else:
        assert result["step_id"] == ("migration_confirm" if valid else "migration_check_failed")
        assert entry.data["bed_type"] == const.BED_TYPE_LINAK
        manager.async_abort(flow)
    assert connect.await_args.kwargs["use_services_cache"] is False
    assert device.sent and {frame for _, frame in device.sent} == {"003d3d"}
    device.client.pair.assert_not_called()


async def test_profile_change_retires_estimated_movement(
    hass, octo_bed, mock_establish_connection, monkeypatch, bluez_transport,
):
    entry = octo_bed
    address = entry.data["address"]
    old_data = dict(entry.data)
    old_client = mock_establish_connection.return_value
    slider = entity_id(hass, "number", "back_position_estimated")
    manager = pe.position_estimates(hass, entry.entry_id)
    assert manager is not None
    bed = manager.beds[address]
    bed.set_reference()
    saved = manager.save_position("Reading", [bed], button=True)
    assert bed.tracking(["back"])

    device = receiver(bluez_transport, address=address)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    monkeypatch.setattr(app, "QUERY_INTERVAL", 0.01)
    # Apply the data change committed by Reconfigure and let its listener reload.
    hass.config_entries.async_update_entry(entry, data=selection(address))
    await hass.async_block_till_done()
    assert device.sent
    device.sent.clear()
    assert pe.position_estimates(hass, entry.entry_id) is None
    assert hass.states.get(slider) is None
    with pytest.raises(ServiceValidationError) as exc:
        await pe.async_move_bed(hass, manager, bed, {"back": 10.0})
    assert exc.value.translation_key == "position_estimate_not_enabled"
    assert not device.sent

    old_client.is_connected = True
    mock_establish_connection.return_value = old_client
    hass.config_entries.async_update_entry(entry, data=old_data)
    await hass.async_block_till_done()
    restored = pe.position_estimates(hass, entry.entry_id)
    assert restored is not None
    back = restored.beds[address].motors["back"]
    assert (back.up_s, back.down_s) == (20.0, 10.0)
    assert back.state is pe.EstimateState.UNCONFIRMED
    assert restored.position(saved.id).name == saved.name


async def test_esphome_stop_ends_refresh_and_route_change_rejects_a_new_write(
    hass, mock_coordinator_connected, mock_establish_connection, monkeypatch, bluez_transport,
):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver(bluez_transport, proxy=True)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    coordinator = AdjustableBedCoordinator(hass, entry)
    monkeypatch.setattr(coordinator, "_async_refresh_proxy_gatt_client", AsyncMock())
    try:
        with virtual_clock():
            assert await coordinator.async_connect()
            assert [frame for _, frame in device.sent] == list(INERT_REPLIES)
            device.client.start_notify.assert_awaited_once()
            controller = coordinator.controller
            assert isinstance(controller, LattoflexController)
            device.sent.clear()
            original_write = device.client.write_gatt_char.side_effect
            submitted = asyncio.Event()

            async def send(char, data, *, response):
                await original_write(char, data, response=response)
                submitted.set()

            device.client.write_gatt_char.side_effect = send
            movement = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("head_up", 1000), resource="motor:head",
            ))
            await submitted.wait()
            await coordinator.async_stop_command()
            await movement
            assert [frame for _, frame in device.sent] == ["0003"]

            device.client._connected_scanner.source = OTHER
            with pytest.raises(BedNotConnectedError):
                await controller.hold_control("head_up", 1000)
            assert [frame for _, frame in device.sent] == ["0003"]
    finally:
        await coordinator.async_shutdown()


async def test_scheduler_stop_settles_one_submitted_write_without_release_or_reconnect(
    hass, mock_coordinator_connected, mock_establish_connection, monkeypatch, bluez_transport,
):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver(bluez_transport)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    monkeypatch.setattr(app, "QUERY_INTERVAL", 0.01)
    coordinator = AdjustableBedCoordinator(hass, entry)
    submitted = asyncio.Event()
    settled = asyncio.Event()
    try:
        assert await coordinator.async_connect()
        controller = coordinator.controller
        assert isinstance(controller, LattoflexController)
        assert controller.execution.declared == {"hold"}
        call = device.client._backend._bus.call
        call.reset_mock()

        async def write(message):
            assert bytes(message.body[0]) == b"\x00\x03"
            submitted.set()
            await settled.wait()
            return bluez_transport.ok

        call.side_effect = write
        movement = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("head_up", 1000), resource="motor:head",
        ))
        async with asyncio.timeout(2):
            await submitted.wait()
            stop = coordinator.admit_stop_command()
            await asyncio.sleep(0)
            assert not stop.done()
            settled.set()
            await asyncio.gather(movement, stop, return_exceptions=True)

        assert stop.exception() is None
        call.assert_awaited_once()
        mock_establish_connection.assert_awaited_once()
        assert mock_establish_connection.await_args.kwargs["use_services_cache"] is False
        device.client.pair.assert_not_called()
    finally:
        settled.set()
        await coordinator.async_shutdown()


async def test_scheduler_stop_publishes_an_accessory_write_that_already_submitted(
    hass, mock_coordinator_connected, mock_establish_connection, bluez_transport,
):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver(bluez_transport)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    coordinator = AdjustableBedCoordinator(hass, entry)
    submitted = asyncio.Event()
    finish_write = asyncio.Event()
    try:
        with virtual_clock():
            assert await coordinator.async_connect()
            assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
            call = device.client._backend._bus.call
            call.reset_mock()

            async def write(message):
                assert bytes(message.body[0]) == bytes.fromhex("0011003c")
                submitted.set()
                await finish_write.wait()
                return bluez_transport.ok

            call.side_effect = write
            control = asyncio.create_task(coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_off()))
            async with asyncio.timeout(2):
                await submitted.wait()
                stop = coordinator.admit_stop_command()
                await asyncio.sleep(0)
                assert coordinator.cancel_command.is_set()
                finish_write.set()
                await asyncio.gather(control, stop, return_exceptions=True)
            assert stop.exception() is None
            assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
            call.assert_awaited_once()
    finally:
        finish_write.set()
        await coordinator.async_shutdown()
