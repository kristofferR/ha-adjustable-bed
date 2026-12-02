"""Frozen ComfortBase K1/RTC bytes and the admitted HA command path."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from bleak.exc import BleakError
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.hestia.comfortbase_a118 import (
    ComfortBaseA118Controller,
    select_link,
)
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import (
    BedNotConnectedError,
    ComfortBaseManagementBackendError,
)
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import comfortbase_a118 as app
from custom_components.adjustable_bed.profiles import hestia as keys
from custom_components.adjustable_bed.profiles.keeson import encode
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.form_helpers import suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_jd_jingzao import bluez_transport as bluez_transport
from tests.test_setup_routes import ADDRESS, _typed
from tests.test_somos import gatt

BED = const.BED_TYPE_COMFORTBASE_A118
CONFIRM = const.CONF_COMFORTBASE_A118_RECEIVER
OTHER = "11:22:33:44:55:77"
MOVE = "e5fe160000000105"
RELEASE = "e5fe160000000006"
VECTORS = json.loads(
    (Path(__file__).parent / "fixtures/comfortbase_a118/vectors.json").read_text()
)


def selection(model="0", address=ADDRESS):
    return {
        "address": address,
        "bed_type": BED,
        "name": "ComfortBase",
        "product_type": model,
        CONFIRM: address,
    }


def receiver(*, address=ADDRESS, write=("write",), notify=("notify",)):
    services = gatt("a")
    tx, rx = (service.characteristics[0] for service in services)
    table = MagicMock()
    table.__iter__.side_effect = lambda: iter(services)
    table.get_characteristic.side_effect = {tx.handle: tx, rx.handle: rx}.get
    tx.properties = write
    rx.properties = notify
    client = SimpleNamespace(
        address=address,
        is_connected=True,
        services=table,
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, tx, rx


async def controller_for(client, *, model="0", coordinator=None):
    if coordinator is None:
        coordinator = _FactoryCoordinator()
        coordinator.address = client.address
        coordinator.entry.data.update(selection(model, client.address))
        coordinator.record_command_trace = Mock()
    coordinator.client = client
    bed = ComfortBaseA118Controller(coordinator)
    coordinator.controller = bed
    await bed.async_discover_capabilities()
    return coordinator, bed


def frames(client):
    return [bytes(call.args[1]).hex() for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("vector", VECTORS, ids=lambda vector: vector["id"])
async def test_frozen_source_vector(vector):
    fields = vector["inputs"]
    kind = fields["kind"]
    if kind == "key":
        actual = encode(app.PROFILE, int(fields["key"], 16)).hex()
    elif kind == "massage_on":
        client, _, _ = receiver()
        _, bed = await controller_for(client)
        bed.restore_persisted_app_state({
            "intensity": str(fields["intensity"]),
            "wave": str(fields["wave"]),
        })
        with virtual_clock():
            await bed.massage_start()
        actual = " / ".join(frames(client))
    else:
        actual = app.alarm(
            datetime(2026, 1, 1, *fields["now"]),
            time(*fields["at"]) if fields["at"] is not None else None,
            intensity=fields["intensity"],
            wave=fields["wave"],
            timer=fields["minutes"],
            memory={None: "none", "A": "memory_1", "B": "memory_2"}[fields["wake"]],
        ).hex()
    assert actual == vector["expected_bytes"]


def test_profile_word_vocabulary_and_scope():
    frozen = {row["expected_bytes"] for row in VECTORS if row["inputs"]["kind"] == "key"}
    assert len(VECTORS) == 190
    assert {encode(app.PROFILE, word).hex() for word in keys.words()} == frozen
    assert standalone_only_app(BED) == "ComfortBase"
    result = detect_bed_type_detailed(_make_service_info(
        name="ComfortBase", service_uuids=[const.KEESON_BASE_SERVICE_UUID],
    ))
    assert result.bed_type != BED and BED not in (result.ambiguous_types or ())


@pytest.mark.parametrize(
    "model,alternate,light",
    [("0", "tilt", True), ("1", "tilt", False), ("2", "both", True),
     ("3", "both", True), ("4", "tilt", False), ("5", "both", True)],
)
async def test_signed_model_presentation_and_lights(model, alternate, light):
    client, _, _ = receiver()
    _, bed = await controller_for(client, model=model)
    assert [spec.key for spec in bed.motor_control_specs] == ["back", "legs", alternate]
    assert bed.supports_lights is light
    with virtual_clock():
        await bed.hold_control(f"{alternate}_up", 90)
        await bed.hold_control(f"{alternate}_down", 90)
        if light:
            await bed.lights_on()
            await bed.lights_off()
        else:
            with pytest.raises(ServiceValidationError):
                await bed.lights_on()
    assert frames(client) == [
        "e5fe160000000501", RELEASE, "e5fe160000000afc", RELEASE,
        *(["e5fe1631000001d4", "e5fe1631000000d5"] if light else []),
    ]


@pytest.mark.parametrize("properties,expected_response", [
    (("write",), True), (("write-without-response",), False),
])
async def test_exact_tx_and_advisory_ffe4(properties, expected_response):
    client, tx, rx = receiver(write=properties, notify=("read",))
    _, bed = await controller_for(client)
    assert select_link(client, ADDRESS, selection(address=ADDRESS.lower())).write is tx
    await bed.async_on_connect(None)
    client.start_notify.assert_not_awaited()
    assert not frames(client)
    rx.properties = ("notify",)
    await bed.async_discover_capabilities()
    client.start_notify.side_effect = BleakError("no descriptor access")
    await bed.async_on_connect(None)
    client.start_notify.assert_awaited_once()
    with virtual_clock():
        await bed.preset_flat()
    assert client.write_gatt_char.await_args.args[0] is tx
    assert client.write_gatt_char.await_args.kwargs["response"] is expected_response


@pytest.mark.parametrize("fault", ["confirmed_address", "peer", "duplicate", "no_write", "both_modes"])
async def test_ambiguous_receiver_disallows_commands(fault):
    client, tx, _ = receiver(address=OTHER if fault == "peer" else ADDRESS)
    data = selection()
    if fault == "confirmed_address":
        data[CONFIRM] = OTHER
    elif fault == "duplicate":
        service = next(service for service in client.services if tx in service.characteristics)
        service.characteristics.append(SimpleNamespace(
            uuid=tx.uuid, handle=20, properties=("write",),
        ))
    elif fault in ("no_write", "both_modes"):
        tx.properties = ("read",) if fault == "no_write" else ("write", "write-without-response")
    with pytest.raises(BedNotConnectedError):
        select_link(client, ADDRESS, data)
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("write", [("write",), ("write-without-response",)])
async def test_management_backend_is_refused_before_runtime_endpoint_qualification(write):
    mgmt = pytest.importorskip("habluetooth.client_mgmt")
    client, _, _ = receiver(write=write)
    client._backend = Mock(spec=mgmt.HaMgmtClient)

    with pytest.raises(BedNotConnectedError) as error:
        await controller_for(client)

    assert error.value.translation_key == "comfortbase_a118_management_backend"
    client.services.get_characteristic.assert_not_called()
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


async def test_recall_latch_is_per_entry_and_save_is_independent():
    client, _, _ = receiver()
    coordinator, bed = await controller_for(client)
    other, _, _ = receiver(address=OTHER)
    other_coordinator = _FactoryCoordinator()
    other_coordinator.hass = coordinator.hass
    other_coordinator.address = OTHER
    other_coordinator.entry.data.update(selection(address=OTHER))
    other_coordinator.record_command_trace = Mock()
    _, other_bed = await controller_for(other, coordinator=other_coordinator)
    with virtual_clock():
        await bed.preset_memory(1)
        bed.on_disconnect()
        replacement, _, _ = receiver()
        _, bed = await controller_for(replacement, coordinator=coordinator)
        await bed.program_memory(2)
        await bed.preset_memory(1)
        await other_bed.preset_memory(1)
    assert frames(client) == frames(other) == ["e5fe1621000004e1"]
    assert frames(replacement) == ["e5fe1621000016cf", "e5fe1621000000e5"]


async def test_explicit_stop_reconnects_and_cancels_pending_preset(
    hass, mock_coordinator_connected, mock_async_ble_device_from_address, mock_establish_connection,
):
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    original, _, _ = receiver()
    replacement, _, _ = receiver()
    mock_establish_connection.side_effect = [original, replacement]
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data=selection())
    entry.add_to_hass(hass)
    runtime = AdjustableBedCoordinator(hass, entry)
    try:
        assert await runtime.async_connect()
        controller = runtime.controller
        assert isinstance(controller, ComfortBaseA118Controller)
        with virtual_clock():
            await runtime.async_execute_controller_command(lambda bed: bed.preset_zero_g())
        assert await runtime.async_disconnect(serialize_with_commands=True)
        assert not runtime.is_connected
        with virtual_clock():
            await runtime.async_stop_command()
            await runtime.async_stop_command()
        assert isinstance(runtime.controller, ComfortBaseA118Controller)
        assert runtime.controller is not controller
        assert mock_establish_connection.await_count == 2
        assert frames(original) == ["e5fe1621000001e4"]
        assert frames(replacement) == ["e5fe1621000000e5", RELEASE]
    finally:
        await runtime.async_shutdown()


async def test_command_preparation_reports_management_backend_guidance(
    hass, mock_coordinator_connected, mock_async_ble_device_from_address, mock_establish_connection,
):
    mgmt = pytest.importorskip("habluetooth.client_mgmt")
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    client, _, _ = receiver()
    client._backend = Mock(spec=mgmt.HaMgmtClient)

    async def connect(*_args, **_kwargs):
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data=selection())
    entry.add_to_hass(hass)
    runtime = AdjustableBedCoordinator(hass, entry)
    operation = AsyncMock()
    try:
        with pytest.raises(ComfortBaseManagementBackendError) as error:
            await runtime.async_execute_controller_command(operation)
        assert error.value.translation_key == "comfortbase_a118_management_backend"
        assert "Use a Bluetooth adapter with BlueZ or a compatible ESPHome proxy." in str(error.value)
        operation.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
    finally:
        await runtime.async_shutdown()


@pytest.mark.parametrize("end", ["lease", "cancel", "replacement"])
async def test_pending_hold_cannot_submit_or_count_release(end):
    client, _, _ = receiver()
    coordinator, bed = await controller_for(client)
    unexpected, _, _ = receiver()
    cancel = coordinator.cancel_command
    context = CommandContext(
        object(), cancel, 0, "test", CommandKind.HOLD, None, frozenset({"*"}),
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        with virtual_clock():
            context.hold_deadline = asyncio.get_running_loop().time() + 0.05
            async with bed._ble_lock:
                task = asyncio.create_task(bed.hold_control("back_up", 500))
                await asyncio.sleep(0)
                if end == "lease":
                    await asyncio.sleep(0.06)
                elif end == "replacement":
                    coordinator.client = unexpected
                else:
                    task.cancel()
            with pytest.raises(ConnectionError if end == "replacement" else asyncio.CancelledError):
                await task
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert frames(client) == frames(unexpected) == []
    assert (context.frames_written, context.frames_skipped, context.cleanup_stop_sent) == (0, 1, False)


@pytest.mark.parametrize("end", ["lease", "cancel", "replacement"])
async def test_bluez_busy_retry_is_guarded(end, bluez_transport):
    client, tx, _ = receiver()
    coordinator, bed = await controller_for(client)
    replacement, _, _ = receiver()
    sent = []

    async def call(message):
        data, options = message.body
        assert options["type"].value == "request"
        sent.append(bytes(data).hex())
        if len(sent) == 1:
            if end == "lease":
                await asyncio.sleep(0.06)
            elif end == "replacement":
                coordinator.client = replacement
            else:
                coordinator.cancel_command.set()
            return bluez_transport.busy
        return bluez_transport.ok

    client = SimpleNamespace(**vars(client), _backend=None)
    coordinator.client = client
    await bed.async_discover_capabilities()
    # The same BlueZ stub used by the Jingzao guard tests.
    bluez_transport.attach(client, tx, call)
    expected_error = BedNotConnectedError if end == "replacement" else asyncio.CancelledError
    with virtual_clock(), pytest.raises(expected_error):
        await bed.hold_control("back_up", 50)
    assert sent == ([MOVE] if end == "replacement" else [MOVE, RELEASE])
    assert not frames(replacement)


async def test_bluez_lost_bus_keeps_a118_error_and_counts_only_unsent_motion(bluez_transport):
    client, tx, _ = receiver()
    coordinator, bed = await controller_for(client)
    cancel = coordinator.cancel_command
    context = CommandContext(
        object(), cancel, 0, "move", CommandKind.HOLD, None, frozenset({"*"}),
    )
    call = AsyncMock(return_value=bluez_transport.ok)
    bluez_transport.attach(client, tx, call)
    client._backend._bus = None

    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        with virtual_clock(), pytest.raises(BedNotConnectedError) as error:
            await bed.hold_control("back_up", 500)
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)

    assert error.value.translation_key == "comfortbase_a118_gatt"
    call.assert_not_awaited()
    assert (context.frames_written, context.frames_skipped, context.cleanup_stop_sent) == (0, 1, False)


async def test_busy_movement_release_does_not_acknowledge_preset_stop(bluez_transport):
    client, tx, _ = receiver()
    coordinator, bed = await controller_for(client)
    cancel = coordinator.cancel_command
    motion = CommandContext(
        object(), cancel, 0, "move", CommandKind.HOLD, None, frozenset({"*"}),
    )
    stop = CommandContext(
        object(), asyncio.Event(), 0, "stop", CommandKind.STOP, None, frozenset({"*"}),
    )
    stop.preempted_contexts = (motion,)
    submitted = []

    async def call(message):
        data, _ = message.body
        submitted.append(bytes(data).hex())
        if submitted[-1] == MOVE:
            cancel.set()
            return bluez_transport.busy
        return bluez_transport.ok

    bluez_transport.attach(client, tx, call)
    with virtual_clock():
        await bed.preset_flat()
        token = _CURRENT_COMMAND_CONTEXT.set(motion)
        try:
            with pytest.raises(asyncio.CancelledError):
                await bed.hold_control("back_up", 500)
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)

        assert not motion.cleanup_stop_sent
        token = _CURRENT_COMMAND_CONTEXT.set(stop)
        try:
            await bed.stop_all()
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)

    assert submitted[1:] == [
        MOVE, RELEASE, encode(app.PROFILE, keys.PRESET_CANCEL).hex(),
    ]


async def test_delivered_hold_and_cleanup_have_separate_accounting():
    client, _, _ = receiver()
    coordinator, bed = await controller_for(client)
    cancel = coordinator.cancel_command
    context = CommandContext(
        object(), cancel, 0, "test", CommandKind.HOLD, None, frozenset({"*"}),
    )

    async def dispatch(_char, frame, *, response):
        if bytes(frame).hex() == MOVE:
            cancel.set()

    client.write_gatt_char.side_effect = dispatch
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        with virtual_clock(), pytest.raises(asyncio.CancelledError):
            await bed.hold_control("back_up", 500)
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert frames(client) == [MOVE, RELEASE]
    assert (context.frames_written, context.frames_skipped, context.cleanup_stop_sent) == (1, 0, True)


async def test_release_after_a_delivered_hold_stays_on_the_original_link():
    client, _, _ = receiver()
    coordinator, bed = await controller_for(client)
    replacement, _, _ = receiver()
    with virtual_clock():
        task = asyncio.create_task(bed.hold_control("back_up", 50))
        await asyncio.sleep(0.08)
        coordinator.client = replacement
        with pytest.raises(BedNotConnectedError):
            await task
    assert frames(client) == [MOVE]
    assert frames(replacement) == []


@pytest.mark.parametrize("reconfigure", [False, True])
@pytest.mark.parametrize("receiver_state", ["ready", "wrong_peer", "management"])
async def test_real_flow_requires_qualified_live_receiver(
    hass, enable_custom_integrations, monkeypatch, reconfigure, receiver_state,
):
    qualified = receiver_state == "ready"
    client, _, _ = receiver(address=OTHER if receiver_state == "wrong_peer" else ADDRESS)
    if receiver_state == "management":
        mgmt = pytest.importorskip("habluetooth.client_mgmt")
        client._backend = Mock(spec=mgmt.HaMgmtClient)
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement",
                        AsyncMock(return_value=(evidence, device)))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    manager = hass.config_entries.flow
    entry = None
    if reconfigure:
        entry = MockConfigEntry(
            domain=const.DOMAIN, unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Existing bed", "bed_type": const.BED_TYPE_LINAK},
        )
        entry.add_to_hass(hass)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(result["flow_id"], {"bed_type": BED})
    else:
        result = await _typed(hass, BED)
    assert result["step_id"] == "profile_questions"
    assert suggested(result, CONFIRM) is None
    assert suggested(result, "product_type") is None
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {CONFIRM: ADDRESS, "product_type": "4"})
    if entry is None:
        result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    if receiver_state == "management":
        field = "detail" if reconfigure else "capabilities"
        assert str(BedNotConnectedError("comfortbase_a118_management_backend")) in (
            result["description_placeholders"][field]
        )
    if entry is not None:
        assert result["step_id"] == ("migration_confirm" if qualified else "migration_check_failed")
        assert entry.data["bed_type"] == const.BED_TYPE_LINAK
        manager.async_abort(flow_id)
    elif qualified:
        assert result["step_id"] == "verify_connection"
        result = await manager.async_configure(flow_id, {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"]["product_type"] == "4"
        assert result["data"][const.CONF_HAS_LIGHT] is False
        assert result["data"][CONFIRM] == ADDRESS
    else:
        assert result["step_id"] == "retry_comfortbase_a118_receiver"
        with pytest.raises(InvalidData):
            await manager.async_configure(flow_id, {"action": "finish"})
        manager.async_abort(flow_id)
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_native_controls_and_shared_alarm(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    mock_async_ble_device_from_address, mock_establish_connection,
):
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    client, _, _ = receiver()
    mock_bleak_client.services = client.services
    mock_bleak_client.address = ADDRESS
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data={
        **selection(),
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_HAS_MASSAGE: True,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    assert isinstance(runtime.controller, ComfortBaseA118Controller)
    assert mock_establish_connection.await_args.kwargs["pair"] is False
    assert mock_establish_connection.await_args.kwargs["use_services_cache"] is False
    assert not frames(mock_bleak_client)
    registry = er.async_get(hass)
    device = next(
        item.device_id for item in registry.entities.values()
        if item.config_entry_id == entry.entry_id and item.device_id
    )

    async def call(domain, service, suffix, **fields):
        entity_domain = "button" if service == "press_confirmed" else domain
        entity_id = registry.async_get_entity_id(entity_domain, const.DOMAIN, f"{ADDRESS}_{suffix}")
        assert entity_id is not None
        await hass.services.async_call(
            domain, service, {"entity_id": entity_id, **fields}, blocking=True,
        )

    async def alarm(**fields):
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": device, "enabled": True, "time": "06:25:00", **fields,
        }, blocking=True)

    with virtual_clock():
        await call("number", "set_value", "controller_number_comfortbase_a118_wave", value=3)
        await call("button", "press", "massage_wave_next")
        await call("button", "press", "massage_all_down")
        assert frames(mock_bleak_client) == ["e5fe1610000023d3"] * 2 + ["e5fe1610000010e6"]
        await call("select", "select_option", "massage_timer", option="20 min")
        await alarm(wake_action="memory_2")
        assert bytes.fromhex(frames(mock_bleak_client)[-1])[6:12] == bytes((25, 6, 255, 255, 255, 6))
        before = frames(mock_bleak_client)
        for fields in ({"massage": True}, {"massage": False}, {"massage": False, "massage_intensity": 3}):
            with pytest.raises(ServiceValidationError) as error:
                await alarm(**fields)
            assert error.value.translation_key == "alarm_option_not_supported"
            assert error.value.translation_placeholders["option"] == "massage"
            assert frames(mock_bleak_client) == before
        await alarm(massage_intensity=3, massage_duration=20)
        assert bytes.fromhex(frames(mock_bleak_client)[-1])[6:12] == bytes((25, 6, 19, 35, 49, 255))
        await call("switch", "turn_off", "controller_switch_hestia_alarm")
        assert bytes.fromhex(frames(mock_bleak_client)[-1])[6:12] == b"\xff" * 6
        with pytest.raises(ServiceValidationError):
            await call("button", "press", "program_memory_1")
        await call(const.DOMAIN, "press_confirmed", "program_memory_1", confirmed=True)
        await call("button", "press", "preset_memory_1")
        assert frames(mock_bleak_client)[-2:] == ["e5fe1621000014d1", "e5fe1621000004e1"]
    assert await hass.config_entries.async_unload(entry.entry_id)
