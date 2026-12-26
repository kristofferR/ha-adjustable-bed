"""Hästens offline vectors, live admission and original-link movement cleanup."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.hastens import (
    INFO_SERVICE,
    MODEL_UUID,
    PRESET_SELECTED,
    HastensController,
    qualify_receiver,
)
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.services import async_register_services
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

# Ordinary-motion subset of frozen A128. Reduced mask and second-key press
# use the foot-up and combined-up literals respectively.
FRAMES = {
    "p1": {
        "back_up": "e5fe160000000105",
        "back_down": "e5fe160000000204",
        "legs_up": "e5fe160000000402",
        "legs_down": "e5fe1600000008fe",
        "combined_up": "e5fe160000000501",
        "combined_down": "e5fe160000000afc",
        "stop": "e5fe160000000006",
    },
    "p2": {
        "back_up": "040200000001",
        "back_down": "040200000002",
        "legs_up": "040200000004",
        "legs_down": "040200000008",
        "combined_up": "040200000005",
        "combined_down": "04020000000a",
        "stop": "040200000000",
    },
}
LAYOUTS = wire_inputs.layouts()
PRESETS = {
    "p1": ("e5fe1600001000f6", "e5fe1600002000e6", "e5fe1600004000c6", "e5fe160000800086",
           "e5fe160001000005"),
    "p2": ("040200001000", "040200002000", "040200004000", "040200008000", "040200010000"),
}


def make_client(route: str = "p2", model: bytes = b"HE150") -> SimpleNamespace:
    client = SimpleNamespace(
        address=ADDRESS,
        services=FakeServices(LAYOUTS[f"hastens:{route}"]),
        is_connected=True,
        read_gatt_char=AsyncMock(return_value=model),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def session(client):
    return SimpleNamespace(
        address=ADDRESS, client=client, is_current=lambda: client.is_connected,
        store_device_info=MagicMock(),
    )


def written(client) -> list[str]:
    return [call.args[1].hex() for call in client.write_gatt_char.call_args_list]


@pytest.mark.parametrize("model", ["HE150", "RF eco BT"])
@pytest.mark.parametrize("route", FRAMES)
async def test_each_layout_writes_only_the_frozen_motor_commands(model, route):
    client = make_client(route, model.encode())
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), position_started_at=None, position_sides={},
    )
    ctrl = HastensController(coordinator, ADDRESS, model)
    with pytest.raises(BedNotConnectedError):
        await ctrl.hold_control("back_up", 1)
    await ctrl.async_on_connect(session(client))
    if model == "HE150":
        rx = client.services.get_service(codec.SERVICE_UUID).get_characteristic(codec.STATUS_UUID)
        assert client.start_notify.call_args.args[0] is rx
    else:
        client.start_notify.assert_not_called()
    client.read_gatt_char.assert_awaited_once_with(client.services.get_service(INFO_SERVICE).get_characteristic(MODEL_UUID))
    client.write_gatt_char.assert_not_called()
    assert {spec.key for spec in ctrl.motor_control_specs} == {"back", "legs", "combined"}
    assert not ctrl.supports_preset_flat
    assert ctrl.memory_slot_count == (4 if model == "HE150" else 0)
    assert not ctrl.supports_position_feedback
    assert set(ctrl.held_control_options) == FRAMES[route].keys() - {"stop"}
    with virtual_clock():
        for control in ctrl.held_control_options:
            client.write_gatt_char.reset_mock()
            await ctrl.hold_control(control, 225)
            assert written(client) == [FRAMES[route][control]] * 3 + [FRAMES[route]["stop"]] * 11
            tx = client.services.get_service(codec.SERVICE_UUID).get_characteristic(codec.WRITE_UUID)
            assert all(
                call.args[0] is tx and call.kwargs["response"] is (route == "p1")
                for call in client.write_gatt_char.call_args_list
            )
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError):
            await ctrl.hold_control("combined_up", 30001)
        with pytest.raises(ServiceValidationError):
            await ctrl.write_command(codec.frame(0x10000))
        client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("route", PRESETS)
async def test_he150_recall_and_save_use_isolated_app_keys(route):
    client = make_client(route)
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), position_started_at=None, position_sides={},
    )
    ctrl = HastensController(coordinator, ADDRESS, "HE150")
    await ctrl.async_on_connect(session(client))
    (save,) = ctrl.controller_button_specs
    assert save.requires_confirmation and save.hold is None
    assert not ctrl.supports_memory_programming
    with virtual_clock():
        for slot, frame in enumerate(PRESETS[route][:-1], 1):
            client.write_gatt_char.reset_mock()
            await ctrl.preset_memory(slot)
            assert written(client) == [frame] * 2 + [FRAMES[route]["stop"]] * 11
        client.write_gatt_char.reset_mock()
        await save.press_fn(ctrl)
        assert written(client) == [PRESETS[route][-1]] * 2 + [FRAMES[route]["stop"]] * 11


@pytest.mark.parametrize(("answer_s", "fails"), [(0.4, False), (None, True)])
async def test_a_recall_nobody_answered_is_a_failure(answer_s, fails):
    client = make_client()
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), position_started_at=None, position_sides={},
    )
    ctrl = HastensController(coordinator, ADDRESS, "HE150")
    await ctrl.async_on_connect(session(client))

    async def write(_char, data, **_kwargs):
        if data.hex() == PRESETS["p2"][0]:
            await (asyncio.Event().wait() if answer_s is None else asyncio.sleep(answer_s))

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(TimeoutError) if fails else nullcontext():
        await ctrl.preset_memory(1)
    # The release goes out either way.
    assert written(client) == [PRESETS["p2"][0]] + [FRAMES["p2"]["stop"]] * 11


async def test_rf_eco_rejects_he150_keys():
    client = make_client(model=b"RF eco BT")
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), position_started_at=None, position_sides={},
    )
    ctrl = HastensController(coordinator, ADDRESS, "RF eco BT")
    await ctrl.async_on_connect(session(client))
    assert not ctrl.controller_button_specs
    assert not ctrl.controller_state_binary_sensor_specs
    with pytest.raises(ServiceValidationError):
        await ctrl.preset_memory(1)
    with pytest.raises(ServiceValidationError):
        await ctrl.save_position()
    client.write_gatt_char.assert_not_called()


async def test_he150_memory_controls_through_home_assistant(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
):
    client = make_client()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: const.BED_TYPE_HASTENS,
        const.CONF_PROTOCOL_VARIANT: "HE150",
        const.CONF_HASTENS_RECEIVER_ADDRESS: ADDRESS,
        const.CONF_CONNECTION_MODE: "always",
    })
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    buttons = {
        row.unique_id: row.entity_id
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if row.domain == "button"
    }
    assert [key.rsplit("_", 1)[-1] for key in sorted(buttons) if "_preset_memory_" in key] == [
        "1", "2", "3", "4",
    ]
    recall = next(entity_id for key, entity_id in buttons.items() if key.endswith("_preset_memory_1"))
    save = next(entity_id for key, entity_id in buttons.items() if key.endswith("_save_position"))
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    async def call(domain, service, **data):
        await hass.services.async_call(domain, service, data, blocking=True)

    client.write_gatt_char.reset_mock()
    with virtual_clock():
        with pytest.raises(ServiceValidationError) as error:
            await call("button", "press", entity_id=save)
        assert error.value.translation_key == "button_confirmation_required"
        client.write_gatt_char.assert_not_awaited()
        await call("button", "press", entity_id=recall)
        assert written(client) == [PRESETS["p2"][0]] * 2 + [FRAMES["p2"]["stop"]] * 11
        client.write_gatt_char.reset_mock()
        await call(const.DOMAIN, "goto_preset", device_id=[device.id], preset=4)
        assert written(client) == [PRESETS["p2"][3]] * 2 + [FRAMES["p2"]["stop"]] * 11
        client.write_gatt_char.reset_mock()
        await call(const.DOMAIN, "press_confirmed", entity_id=save, confirmed=True)
        assert written(client) == [PRESETS["p2"][-1]] * 2 + [FRAMES["p2"]["stop"]] * 11


@pytest.mark.parametrize(("route", "selected", "cleared"), [
    ("p1", "09000b00401000ffffffff", "05000700400000"),
    ("p2", "080b00401000ffffffff", "040700400000"),
])
async def test_he150_preset_indicators_update_and_clear_on_disconnect(route, selected, cleared):
    client = make_client(route)
    coordinator = MagicMock(client=client)
    ctrl = HastensController(coordinator, ADDRESS, "HE150")
    await ctrl.async_on_connect(session(client))
    receiver, receive = client.start_notify.call_args.args
    keys = tuple(spec.state_key for spec in ctrl.controller_state_binary_sensor_specs)
    assert keys == PRESET_SELECTED
    updates = coordinator.handle_controller_state_updates
    receive(receiver, bytearray.fromhex(selected))
    updates.assert_called_with(*(key(value) for key, value in zip(
        PRESET_SELECTED, (True, False, True, False), strict=True,
    )))
    receive(receiver, bytearray.fromhex(cleared))
    updates.assert_called_with(*(key(value) for key, value in zip(
        PRESET_SELECTED, (True, False, False, False), strict=True,
    )))
    ctrl.on_disconnect()
    updates.assert_called_with(*(key(None) for key in PRESET_SELECTED))
    updates.reset_mock()
    receive(receiver, bytearray.fromhex(selected))
    updates.assert_not_called()


@pytest.mark.parametrize("problem", ["address", "model", "trailing", "missing_rx", "foreign_model", "duplicate_tx"])
async def test_receiver_admission_rejects_incomplete_or_mismatched_evidence(problem):
    client = make_client(model={"model": b"RF eco BT", "trailing": b"HE150 "}.get(problem, b"HE150"))
    control = client.services.get_service(codec.SERVICE_UUID)
    info = client.services.get_service(INFO_SERVICE)
    if problem == "address":
        client.address = "00:00:00:00:00:01"
    elif problem == "missing_rx":
        control.characteristics.remove(control.get_characteristic(codec.STATUS_UUID))
    elif problem == "foreign_model":
        control.characteristics.append(info.characteristics.pop())
    elif problem == "duplicate_tx":
        control.characteristics.append(control.get_characteristic(codec.WRITE_UUID))
    with pytest.raises(BedNotConnectedError):
        await qualify_receiver(client, ADDRESS, "HE150", is_current=lambda: True)
    client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("confirmed", [None, "00:00:00:00:00:01"])
async def test_factory_rejects_a_route_without_confirmation_for_this_address(hass, confirmed):
    client = make_client()
    coordinator = MagicMock(hass=hass, client=client, address=ADDRESS)
    coordinator.entry.data = (
        {} if confirmed is None else {const.CONF_HASTENS_RECEIVER_ADDRESS: confirmed}
    )
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, const.BED_TYPE_HASTENS, "HE150", client)
    client.read_gatt_char.assert_not_called()
    client.write_gatt_char.assert_not_called()


async def test_revision_marker_elsewhere_does_not_select_p2():
    client = make_client("p2")
    control = client.services.get_service(codec.SERVICE_UUID)
    marker = control.get_characteristic(codec.REVISION_SELECTOR_UUID)
    control.characteristics.remove(marker)
    client.services.get_service(INFO_SERVICE).characteristics.append(marker)
    link = await qualify_receiver(client, ADDRESS, "HE150", is_current=lambda: True)
    assert link.encode(1).hex() == FRAMES["p1"]["back_up"]


def test_shared_okin_service_does_not_select_hastens():
    info = MagicMock(spec=BluetoothServiceInfoBleak)
    info.name = "OKIN-123456"
    info.address = ADDRESS
    info.service_uuids = [codec.SERVICE_UUID]
    info.service_data = info.manufacturer_data = {}
    detection = detect_bed_type_detailed(info)
    assert detection.bed_type != const.BED_TYPE_HASTENS
    assert const.BED_TYPE_HASTENS not in (detection.ambiguous_types or ())


async def until_written(client, frame):
    async with asyncio.timeout(2):
        while frame not in written(client):
            await asyncio.sleep(0.005)


@pytest.mark.parametrize("ending", ["while_held", "during_release"])
async def test_reconnect_cannot_inherit_motion_or_cleanup(ending):
    old, replacement = make_client("p1"), make_client("p2")
    coordinator = MagicMock(
        client=old, cancel_command=asyncio.Event(), position_started_at=None, position_sides={},
    )
    ctrl = HastensController(coordinator, ADDRESS, "HE150")
    await ctrl.async_on_connect(session(old))
    with virtual_clock():
        hold = asyncio.create_task(ctrl.hold_control("back_up", 250))
        frame = "back_up" if ending == "while_held" else "stop"
        await until_written(old, FRAMES["p1"][frame])
        old.is_connected = False
        ctrl.on_disconnect()
        coordinator.client = replacement
        await ctrl.async_on_connect(session(replacement))
        with pytest.raises(ConnectionError):
            await hold
        replacement.write_gatt_char.assert_not_called()
        await ctrl.hold_control("legs_down", 100)
    assert written(replacement) == [FRAMES["p2"]["legs_down"]] * 2 + [FRAMES["p2"]["stop"]] * 11


@pytest.mark.parametrize(
    "busy_writer",
    [None, "deadline", "scoped_stop", "refresh_deadline", "refresh_stop"],
)
async def test_scoped_release_and_global_stop_settle_the_real_merged_service(
    hass, monkeypatch, busy_writer,
):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: const.BED_TYPE_HASTENS,
        const.CONF_PROTOCOL_VARIANT: "HE150",
        const.CONF_HASTENS_RECEIVER_ADDRESS: ADDRESS,
        const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = make_client()
    coordinator._client = client
    ctrl = HastensController(coordinator, ADDRESS, "HE150")
    coordinator._controller = ctrl
    await ctrl.async_on_connect(session(client))
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_: ([(coordinator, "both")], []),
    )
    await async_register_services(hass)

    async def move(motor, duration_ms=5000):
        await hass.services.async_call(const.DOMAIN, "timed_move", {
            "device_id": ["bed"], "motor": motor, "direction": "up", "duration_ms": duration_ms,
        }, blocking=True)

    frames = FRAMES["p2"]
    try:
        with virtual_clock():
            loop = asyncio.get_running_loop()
            start = loop.time()
            head = asyncio.create_task(move("back", 150 if busy_writer == "refresh_deadline" else 5000))
            await until_written(client, frames["back_up"])
            foot = asyncio.create_task(move("legs", 100 if busy_writer == "deadline" else 5000))
            await until_written(client, frames["combined_up"])
            if busy_writer is None:
                await coordinator.async_stop_motor(lambda c: c.move_back_stop(), "motor:back")
                await head
                assert written(client)[-1] == frames["legs_up"]
                assert not foot.done()
                await coordinator.async_stop_command()
            elif busy_writer in ("refresh_deadline", "refresh_stop"):
                async with ctrl._ble_lock:
                    lock_end = 0.150 if busy_writer == "refresh_deadline" else 0.105
                    await asyncio.sleep(start + lock_end - loop.time())
                    if busy_writer == "refresh_stop":
                        assert coordinator.stop_stream_member("motor:back")
                await head
                assert written(client) == [frames[key] for key in ("back_up", "combined_up", "legs_up")]
                await coordinator.async_stop_command()
            else:
                async with ctrl._ble_lock:
                    assert coordinator.stop_stream_member("motor:back")
                    # Allow the scoped cleanup to queue behind the busy writer.
                    await asyncio.sleep(0.010)
                    if busy_writer == "deadline":
                        await asyncio.sleep(0.100)
                    else:
                        assert coordinator.stop_stream_member("motor:legs")
            await head
            await foot
            assert written(client)[-11:] == [frames["stop"]] * 11
            assert frames["stop"] not in written(client)[:-11]
            if busy_writer in ("deadline", "scoped_stop"):
                assert frames["legs_up"] not in written(client)
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("runtime", [False, True], ids=["setup_probe", "runtime"])
@pytest.mark.parametrize("fresh_roles", [False, True])
async def test_proxy_discovery_qualifies_only_fresh_hastens_roles(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, runtime, fresh_roles,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    from custom_components.adjustable_bed import config_flow
    from tests.test_config_flow import _fresh_gate

    cached, fresh = make_client("p1"), make_client("p2")
    if not fresh_roles:
        control = fresh.services.get_service(codec.SERVICE_UUID)
        control.characteristics.remove(control.get_characteristic(codec.WRITE_UUID))
    for client in (cached, fresh):
        client._backend = MagicMock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    mock_establish_connection.side_effect = [cached, fresh]

    if runtime:
        entry = entry_for(hass, {
            const.CONF_BED_TYPE: const.BED_TYPE_HASTENS,
            const.CONF_PROTOCOL_VARIANT: "HE150",
            const.CONF_HASTENS_RECEIVER_ADDRESS: ADDRESS,
        })
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is fresh_roles
            if fresh_roles:
                assert coordinator.client is fresh
                assert coordinator._controller._link.response is False
        finally:
            await coordinator.async_shutdown()
    else:
        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("proxy", -55)
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, device))
        monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_HASTENS, "HE150")
        assert report.hastens_receiver_valid is fresh_roles

    cached.clear_cache.assert_awaited_once()
    cached.disconnect.assert_awaited_once()
    cached.read_gatt_char.assert_not_awaited()
    assert mock_establish_connection.await_count == 2
    assert all(
        not attempt.kwargs["use_services_cache"]
        for attempt in mock_establish_connection.await_args_list
    )
    if fresh_roles:
        fresh.read_gatt_char.assert_awaited_once()
    cached.start_notify.assert_not_awaited()
    if runtime and fresh_roles:
        fresh.start_notify.assert_awaited_once()
    else:
        fresh.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    fresh.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("live_model", [b"RF eco BT", b"HE150 "])
async def test_reconfigure_requires_owner_and_live_model_match(hass, enable_custom_integrations, live_model):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: const.BED_TYPE_HASTENS,
        const.CONF_PROTOCOL_VARIANT: "HE150",
        const.CONF_HASTENS_RECEIVER_ADDRESS: ADDRESS,
    })
    before = dict(entry.data)
    client = make_client(model=live_model)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        result = await manager.async_init(
            const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        flow_id = result["flow_id"]
        assert result["step_id"] == "reconfigure_bed_type"
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: const.BED_TYPE_HASTENS})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: "RF eco BT"})
        assert result["step_id"] == "hastens_confirm"
        assert result["description_placeholders"] == {"address": ADDRESS, "model": "RF eco BT"}
        result = await manager.async_configure(flow_id, {"confirm": False})
        assert result["errors"] == {"confirm": "hastens_confirmation_required"}
        establish.assert_not_called()
        result = await manager.async_configure(flow_id, {"confirm": True})
        result = await finish_check(hass, result)
        assert entry.data == before
        assert establish.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_called()
        assert client.read_gatt_char.await_count == 1
        if live_model == b"RF eco BT":
            assert result["step_id"] == "migration_confirm"
            with patch.object(hass.config_entries, "async_schedule_reload"):
                result = await manager.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[const.CONF_PROTOCOL_VARIANT] == "RF eco BT"
        else:
            assert result["step_id"] == "migration_check_failed"
            result = await manager.async_configure(flow_id, {"action": "keep"})
            assert result["type"] is FlowResultType.ABORT
            assert entry.data[const.CONF_PROTOCOL_VARIANT] == before[const.CONF_PROTOCOL_VARIANT]
            assert entry.data[const.CONF_HASTENS_RECEIVER_ADDRESS] == before[const.CONF_HASTENS_RECEIVER_ADDRESS]


@pytest.mark.parametrize("live_model", [b"HE150", b"HE150 "])
async def test_manual_setup_cannot_skip_live_receiver_check(hass, enable_custom_integrations, live_model):
    client = make_client(model=live_model)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[],
        ))
        stack.enter_context(patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False))
        stack.enter_context(patch("custom_components.adjustable_bed.async_setup_entry", new=AsyncMock(return_value=True)))
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: "Hästens remote"})
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: "HE150"})
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        assert result["step_id"] == "hastens_confirm"
        establish.assert_not_called()
        result = await manager.async_configure(flow_id, {"confirm": True})
        result = await finish_check(hass, result)
        assert result["step_id"] == "verify_connection"
        assert establish.await_count == 1
        assert establish.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_called()
        if live_model == b"HE150":
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_HASTENS_RECEIVER_ADDRESS] == ADDRESS
            assert result["data"][const.CONF_PROTOCOL_VARIANT] == "HE150"
        else:
            assert set(result["data_schema"].schema["action"].config["options"]) == {"retry", "change_app"}
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)
