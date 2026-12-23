"""OKIN Smart Remote 2.1 vectors and Home Assistant paths on a mocked receiver."""

from __future__ import annotations

import asyncio
import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import button, config_flow, const
from custom_components.adjustable_bed.beds.okin_remote_bts import (
    OkinSmartRemoteController,
    select_roles,
)
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import bed_type_choice, detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import okin_remote_bts as app
from custom_components.adjustable_bed.services import async_register_services
from scripts.wire_snapshot import FakeClient, FakeClock, Recorder, virtual_time
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_okin_family_flow import ADDRESS, entry_for
from tests.test_setup_routes import ADDRESS as SETUP_ADDRESS
from tests.test_setup_routes import _typed

VECTORS = json.loads((Path(__file__).parent / "fixtures/okin_remote_bts_vectors.json").read_text())
BED_TYPE = const.BED_TYPE_OKIN_REMOTE_BTS
SELECTOR = const.CONF_OKIN_REMOTE_BTS_RECEIVER


def receiver(*, compact=True, css=True, plain=False, response=True, settings_only=False):
    clock = FakeClock()
    rec = Recorder(clock)
    services = {
        codec.SERVICE_UUID: [codec.WRITE_UUID, codec.STATUS_UUID],
        app.DIS_SERVICE: list(app.DIS_ROLES),
    }
    properties = {codec.WRITE_UUID: ["write" if response else "write-without-response"], codec.STATUS_UUID: ["notify"]}
    if compact:
        services[codec.SERVICE_UUID].append(codec.REVISION_SELECTOR_UUID)
    if css:
        services[app.CSS_SERVICE] = [codec.SETTINGS_WRITE_UUID, codec.SETTINGS_NOTIFY_UUID]
        properties.update({codec.SETTINGS_WRITE_UUID: ["write"], codec.SETTINGS_NOTIFY_UUID: ["notify"]})
    if plain:
        services[app.NAME_SERVICE] = [app.NAME_WRITE]
        properties[app.NAME_WRITE] = ["write"]
    if settings_only:
        del services[codec.SERVICE_UUID]
        del services[app.DIS_SERVICE]
        if css:
            services[app.CSS_SERVICE].remove(codec.SETTINGS_NOTIFY_UUID)
    client = FakeClient(rec, {"services": services, "properties": properties}, {
        f"read:{uuid}": name.encode().hex() for uuid, name in app.DIS_ROLES.items()
    })
    client.address = ADDRESS
    return client, rec, clock


def session(client, *, current=None):
    return SimpleNamespace(
        client=client, address=client.address, is_current=current or (lambda: client.is_connected),
        store_device_info=lambda *_: None,
    )


def _bleak_gatt(client) -> BleakGATTServiceCollection:
    table = BleakGATTServiceCollection()
    for item in client.services:
        service = BleakGATTService(None, item.handle, item.uuid)
        table.add_service(service)
        for char in item.characteristics:
            table.add_characteristic(BleakGATTCharacteristic(
                None, char.handle, char.uuid, char.properties, lambda: 20, service,
            ))
    return table


def selection(item, address=ADDRESS):
    return {
        const.CONF_BED_TYPE: BED_TYPE, const.CONF_PROTOCOL_VARIANT: item, SELECTOR: address,
        const.CONF_CONNECTION_MODE: "always",
    }


def test_all_signed_controls_layouts_and_key_formats():
    expected = {
        item: {int(mask, 16) for mask in row["masks"].split()}
        for row in VECTORS["layout_groups"] for item in row["items"].split()
    }
    assert len(expected) == 153
    assert set(expected) == app.LAYOUTS.keys() == app.LAYOUT_CHOICES.keys()
    for item, masks in expected.items():
        layout = app.LAYOUTS[item]
        assert set(layout.controls.values()) | ({app.SAVE_MEMORY} if layout.save else set()) == masks, item
    visible = {0}.union(*expected.values())
    for variant, encode in (("legacy", codec.gateway_frame), ("compact", codec.frame)):
        actual = {int(mask, 16): bytes.fromhex(frame) for mask, frame in VECTORS["frames"][variant].items()}
        assert actual.keys() == visible
        assert {mask: encode(mask) for mask in visible} == actual


def test_signed_feedback_and_name_vectors():
    for row in VECTORS["notifications"]:
        payload = bytes.fromhex(row["bytes"])
        if row["variant"] == "css":
            assert codec.parse_smart_remote_range(payload) == row["expected"]["range"]
        elif row["variant"] == "dis":
            assert payload.decode() == row["expected"]["value"]
        else:
            state = codec.SmartRemoteLed(int(row["led"], 16), row["status"])
            assert state.update(payload, compact=row["variant"] == "compact") == codec.SmartRemoteLed(
                int(row["expected"]["led"], 16), row["expected"]["status"]
            ), row["id"]
    assert codec.SmartRemoteLed().update(bytes.fromhex("ff060001"), compact=True) is None
    assert codec.SmartRemoteLed().update(bytes.fromhex("effe0b01"), compact=False) is None
    assert codec.SETTINGS_INIT.hex() == VECTORS["css_startup"]
    for row in VECTORS["names"]:
        assert codec.smart_remote_name(row["name"], css=row["variant"] == "css-name").hex() == row["bytes"]


@pytest.mark.parametrize("compact", [False, True])
async def test_exact_roles_startup_and_connection_scoped_feedback(compact):
    client, rec, clock = receiver(compact=compact, response=compact)
    coordinator = SimpleNamespace(
        client=client, address=ADDRESS, cancel_command=asyncio.Event(),
        record_command_trace=lambda **_: None, handle_raw_notification=lambda *_: None,
    )
    controller = OkinSmartRemoteController(coordinator, app.LAYOUTS["bedding-all"])
    info = session(client)
    info.store_device_info = Mock()
    with virtual_time(clock):
        await controller.async_on_connect(info)
    info.store_device_info.assert_called_once_with("manufacturer", "model")
    assert select_roles(client, ADDRESS).control.response is compact
    assert [(char, response, data.hex()) for _, char, response, data in rec.events[:3]] == [
        (codec.SETTINGS_NOTIFY_UUID, "notify", ""),
        (codec.SETTINGS_WRITE_UUID, True, "0102"), (codec.STATUS_UUID, "notify", ""),
    ]
    assert [char for _, char, _, _ in rec.events[3:]] == [next(iter(app.DIS_ROLES)), *app.DIS_ROLES]
    (css, css_callback), (led, led_callback) = client._subscribers
    css_callback(css, bytearray.fromhex("0103d6"))
    led_callback(led, bytearray.fromhex("090b681a000068080000ff" if compact else "eafe0b681a000068080000ff"))
    assert controller.protocol_diagnostics["css_range"] == -42
    assert controller.protocol_diagnostics["app_indicators"]["lock"] is False
    assert controller.protocol_diagnostics["app_indicators"]["massage_mode_3"] is True
    assert controller.protocol_diagnostics["massage_indicator_status"] == 255
    assert "serial" not in controller.protocol_diagnostics["device_information"]
    controller.on_disconnect()
    led_callback(led, bytearray.fromhex("02068001"))
    assert controller.protocol_diagnostics == {}


def test_decoy_service_and_invalid_characteristic_are_not_accepted():
    client, _, _ = receiver(compact=False, css=False, plain=True)
    other = client.services.get_service(app.NAME_SERVICE)
    main = client.services.get_service(codec.SERVICE_UUID)
    marker = SimpleNamespace(uuid=codec.REVISION_SELECTOR_UUID, handle=99)
    other.characteristics.append(marker)
    assert not select_roles(client, ADDRESS).compact
    other.characteristics.append(main.characteristics.pop(0))
    with pytest.raises(BedNotConnectedError) as error:
        select_roles(client, ADDRESS)
    assert error.value.translation_key == "okin_remote_bts_gatt"


@pytest.mark.parametrize("valid", (True, False))
async def test_manual_setup_verifies_selected_layout_without_writes(hass, enable_custom_integrations, monkeypatch, valid):
    client, rec, _ = receiver(css=False)
    client.address = SETUP_ADDRESS

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    if not valid:
        client.services.get_characteristic(codec.STATUS_UUID).properties = ["indicate"]
    evidence, advertised = _fresh_gate("hci0", -55)
    advertised.address = SETUP_ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, advertised)))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    result = await _typed(hass, BED_TYPE)
    assert result["step_id"] == "profile_questions"
    manager = hass.config_entries.flow
    flow = result["flow_id"]
    result = await manager.async_configure(flow, {
        const.CONF_PROTOCOL_VARIANT: "84582", SELECTOR: SETUP_ADDRESS,
    })
    result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    if valid:
        result = await manager.async_configure(flow, {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["result"].data[const.CONF_PROFILE_ID] == f"{BED_TYPE}:84582"
        assert result["data"][const.CONF_MOTOR_COUNT] == 1
    else:
        with pytest.raises(InvalidData):
            await manager.async_configure(flow, {"action": "finish"})
        manager.async_abort(flow)
    assert not connect.await_args.kwargs["use_services_cache"]
    assert not rec.events


def test_shared_advertisement_offers_a_choice_without_selecting_the_app():
    info = BluetoothServiceInfoBleak(
        name="OKIN Receiver", address=ADDRESS, rssi=-50, manufacturer_data={},
        service_data={}, service_uuids=[codec.SERVICE_UUID], source="local",
        device=SimpleNamespace(name="OKIN Receiver", address=ADDRESS), advertisement=None,
        connectable=True, time=0, tx_power=None,
    )
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert BED_TYPE in result.ambiguous_types
    assert bed_type_choice(BED_TYPE, None) == BED_TYPE


@pytest.mark.parametrize("swapped", [False, True])
async def test_cancel_after_initial_write_releases_only_on_original_link(monkeypatch, swapped):
    client, rec, clock = receiver(compact=False, css=False)
    replacement, other, _ = receiver(compact=True, css=False)
    cancel = asyncio.Event()
    coordinator = SimpleNamespace(
        client=client, address=ADDRESS, cancel_command=cancel, record_command_trace=lambda **_: None,
    )
    controller = OkinSmartRemoteController(coordinator, app.LAYOUTS["bedding-all"])
    original = client.write_gatt_char
    async def write(*args, **kwargs):
        await original(*args, **kwargs)
        if args[1] == bytes.fromhex("e5fe160000000105"):
            cancel.set()
            if swapped:
                coordinator.client = replacement
    monkeypatch.setattr(client, "write_gatt_char", write)
    with virtual_time(clock):
        await controller.async_on_connect(session(client))
        rec.events.clear()
        if swapped:
            with pytest.raises(BedNotConnectedError):
                await controller.hold_control("back_up", 200)
        else:
            await controller.hold_control("back_up", 200)
    actual = [data.hex() for _, _, _, data in rec.events]
    assert actual == ["e5fe160000000105"] + ([] if swapped else ["e5fe160000000006"] * 12)
    assert not other.events


async def test_ha_memory_service_and_confirmed_save_button(hass):
    entry = entry_for(hass, selection("bedding-all"))
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, rec, clock = receiver(compact=True, css=False)
    coordinator._client = client
    coordinator._link_ready = True
    controller = coordinator._controller = await create_controller(coordinator, BED_TYPE, "bedding-all", client)
    assert isinstance(controller, OkinSmartRemoteController)
    await controller.async_on_connect(session(client))
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    try:
        await async_register_services(hass)
        entry._async_set_state(hass, ConfigEntryState.LOADED, None)
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
        )
        entities = []
        await button.async_setup_entry(hass, entry, entities.extend)
        save = next(entity for entity in entities if isinstance(entity, button.ControllerActionButton)
                    and entity._spec.key == "save_memory")
        save.hass = hass
        assert not save.extra_state_attributes.get("held_control")
        with pytest.raises(ServiceValidationError):
            await save.async_press()
        with virtual_time(clock):
            rec.events.clear()
            await hass.services.async_call(
                const.DOMAIN, "goto_preset", {"device_id": device.id, "preset": 3}, blocking=True,
            )
            assert [data.hex() for _, _, _, data in rec.events] == ["040200004000"] * 2 + ["040200000000"] * 11
            rec.events.clear()
            await save.async_press_confirmed(True)
            assert [data.hex() for _, _, _, data in rec.events] == ["040200010000"] * 2 + ["040200000000"] * 11
    finally:
        await coordinator.async_shutdown()


async def test_discovered_okin_family_requires_app_handset_and_confirmation(hass):
    from tests.test_okin_family_flow import choices, setup_flow

    flow = setup_flow(hass, const.BED_TYPE_OKIN_UUID)
    result = await flow.async_step_okin_family()
    assert BED_TYPE in choices(result)
    result = await flow.async_step_okin_family({"choice": BED_TYPE})
    assert result["step_id"] == "profile_questions"
    data = result["data_schema"]
    assert const.CONF_PROTOCOL_VARIANT in data.schema
    assert SELECTOR in data.schema
    assert flow._manual_data[const.CONF_BED_TYPE] == BED_TYPE


@pytest.mark.parametrize(("css", "target", "frame"), [
    (True, codec.SETTINGS_WRITE_UUID, "0804536fc3b861626564"),
    (False, app.NAME_WRITE, "536fc3b861626564"),
])
async def test_ha_rename_uses_only_a_fresh_settings_connection(hass, monkeypatch, css, target, frame):
    from custom_components.adjustable_bed.beds import settings_link

    entry = entry_for(hass, selection("bedding-all"))
    coordinator = AdjustableBedCoordinator(hass, entry)
    live, live_recorder, _ = receiver(css=False)
    settings, settings_recorder, clock = receiver(css=css, plain=True, settings_only=True)
    coordinator._client = live
    coordinator._link_ready = True

    async def close_live():
        live.is_connected = False

    async def close_settings():
        settings.is_connected = False

    live.disconnect = AsyncMock(side_effect=close_live)
    settings.disconnect = AsyncMock(side_effect=close_settings)

    async def connect(*_args, **kwargs):
        assert not live.is_connected
        assert kwargs["use_services_cache"] is False
        return settings

    monkeypatch.setattr(settings_link, "establish_connection", connect)
    monkeypatch.setattr(
        settings_link, "async_wait_for_advertisement",
        AsyncMock(return_value=(None, SimpleNamespace(address=ADDRESS, name="Receiver"))),
    )
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    await async_register_services(hass)
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    try:
        with virtual_time(clock):
            await hass.services.async_call(
                const.DOMAIN, "rename", {"device_id": device.id, "name": "Soøabed"}, blocking=True,
            )
        assert not live_recorder.events
        assert [(char, response, data.hex()) for _, char, response, data in settings_recorder.events] == [
            (target, True, frame),
        ]
        assert not settings.is_connected
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("compact", [False, True])
async def test_held_key_refresh_and_neutral_tail_at_the_frozen_90ms_cadence(monkeypatch, compact):
    client, rec, clock = receiver(compact=compact, css=False)
    cancel = asyncio.Event()
    coordinator = SimpleNamespace(
        client=client, address=ADDRESS, cancel_command=cancel, record_command_trace=lambda **_: None,
    )
    controller = OkinSmartRemoteController(coordinator, app.LAYOUTS["bedding-2"])
    monkeypatch.setattr("scripts.wire_snapshot.WRITE_DURATION_S", 0)
    with virtual_time(clock):
        await controller.async_on_connect(session(client))
        rec.events.clear()
        await controller.hold_control("combined_up", 200)
    variant = "compact" if compact else "legacy"
    expected = [
        *((ms, VECTORS["frames"][variant]["00000055"]) for ms in (0, 0, 90, 180)),
        *((ms, VECTORS["frames"][variant]["00000000"]) for ms in (200, *range(270, 1081, 90))),
    ]
    assert [(round(time * 1000), data.hex()) for time, _, _, data in rec.events] == expected


async def _register_bed(hass, entry, coordinator):
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    await async_register_services(hass)
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    return device.id


async def _call(hass, action, device_id, **data):
    await hass.services.async_call(const.DOMAIN, action, {"device_id": device_id, **data}, blocking=True)


async def _live_bed(hass, client):
    entry = entry_for(hass, selection("bedding-all"))
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    coordinator._link_ready = True
    controller = coordinator._controller = await create_controller(coordinator, BED_TYPE, "bedding-all", client)
    info = session(client)
    info.hass = hass
    await controller.async_on_connect(info)
    return coordinator, controller, await _register_bed(hass, entry, coordinator)


async def test_ha_hold_and_stop_deadlines_cover_the_ble_lane(hass):
    client, rec, clock = receiver(css=False)
    coordinator, controller, device = await _live_bed(hass, client)
    rec.events.clear()
    try:
        with virtual_time(clock):
            async with controller._ble_lock:
                started = clock.time()
                await _call(hass, "hold_control", device, control="back_up", duration=0.1)
                assert 0.1 <= clock.time() - started < 0.11
                assert not rec.events
                started = clock.time()
                with pytest.raises(BedNotConnectedError) as stopped:
                    await _call(hass, "stop_all", device)
                assert 1 <= clock.time() - started < 1.01
        assert stopped.value.translation_key == "okin_remote_bts_stop_unconfirmed"
        assert not rec.events
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("busy_lane", [False, True])
async def test_ha_renewed_lease_admits_a_write_after_the_initial_deadline(hass, busy_lane):
    client, rec, clock = receiver(css=False)
    coordinator, controller, device = await _live_bed(hass, client)
    rec.events.clear()
    lease = {"hold_owner": "card", "hold_generation": 1, "control": "back_up"}
    reply = asyncio.Event()
    write = client.write_gatt_char

    async def write_waiting_for_reply(char, payload, *, response):
        await write(char, payload, response=response)
        await reply.wait()

    if not busy_lane:
        client.write_gatt_char = write_waiting_for_reply
    try:
        with virtual_time(clock):
            async with controller._ble_lock if busy_lane else nullcontext():
                started = clock.time()
                first = asyncio.create_task(_call(hass, "hold_control", device, duration=0.3, **lease))
                await asyncio.sleep(0.15)
                await _call(hass, "hold_control", device, duration=0.45, **lease)
                await asyncio.sleep(0.2)
                assert len(rec.events) == (0 if busy_lane else 1)
                reply.set()
            await first
        motion = [t - started for t, _, _, frame in rec.events if frame == codec.frame(1)]
        neutral = [t - started for t, _, _, frame in rec.events if frame == codec.frame(0)]
        assert 0.3 < motion[0 if busy_lane else 1] < 0.36
        assert 0.5 < motion[-1] < 0.6
        assert 0.6 <= neutral[0] < 0.61
    finally:
        reply.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("stop_before_retry", [False, True])
async def test_ha_management_att_encryption_retry_checks_movement_admission(
    hass, monkeypatch, stop_before_retry,
):
    from habluetooth import HaBleakClientWrapper
    from habluetooth.channels.att import (
        ATT_ERR_INSUFFICIENT_ENCRYPTION,
        ATT_ERROR_RSP,
        ATT_WRITE_REQ,
        ATT_WRITE_RSP,
        ATTClient,
    )
    from habluetooth.channels.l2cap import BT_SECURITY_LOW, BT_SECURITY_MEDIUM
    from habluetooth.client_mgmt import HaMgmtClient, MgmtClientData

    from custom_components.adjustable_bed.beds import okin_remote_bts

    monkeypatch.setattr("habluetooth.wrappers.get_manager", Mock())
    backend = HaMgmtClient(ADDRESS, client_data=MgmtClientData("00:11:22:33:44:55", Mock()))
    wrapper = HaBleakClientWrapper(ADDRESS)
    wrapper._backend = backend
    fake, _, _ = receiver(css=False)
    backend.services = _bleak_gatt(fake)
    backend._connected = True
    wrapper.read_gatt_char = fake.read_gatt_char
    wrapper.start_notify = fake.start_notify
    wrapper.stop_notify = fake.stop_notify
    monkeypatch.setattr(okin_remote_bts, "_INTERVAL", 0.001)
    movement = codec.frame(1)
    frames = []
    first_sent = asyncio.Event()
    allow_rejection = asyncio.Event()
    retry_admitted = asyncio.Event()

    async def send(pdu):
        assert pdu[0] == ATT_WRITE_REQ
        payload = pdu[3:]
        frames.append(payload)
        if len(frames) == 1:
            first_sent.set()
            await allow_rejection.wait()
            att.data_received(bytes([ATT_ERROR_RSP, pdu[0], *pdu[1:3], ATT_ERR_INSUFFICIENT_ENCRYPTION]))
        else:
            if payload == movement:
                retry_admitted.set()
            att.data_received(bytes([ATT_WRITE_RSP]))

    channel = Mock(security_level=BT_SECURITY_LOW, send=send, set_security_level=Mock(return_value=True))
    backend._sock = channel
    att = backend._att = ATTClient(
        backend._send_pdu, on_disconnect=backend._handle_disconnect, escalate_security=backend._escalate_security,
    )
    coordinator, _, device = await _live_bed(hass, wrapper)
    try:
        motion = asyncio.create_task(_call(hass, "hold_control", device, control="back_up", duration=0.45))
        await asyncio.wait_for(first_sent.wait(), 1)
        active = coordinator.command_scheduler.active
        assert active is not None
        if stop_before_retry:
            stop = asyncio.create_task(_call(hass, "stop_all", device))
            await asyncio.wait_for(active.context.cancel_event.wait(), 1)
            allow_rejection.set()
        else:
            allow_rejection.set()
            await asyncio.wait_for(retry_admitted.wait(), 1)
            stop = asyncio.create_task(_call(hass, "stop_all", device))
        await asyncio.wait_for(stop, 2)
        await asyncio.gather(motion, return_exceptions=True)
        channel.set_security_level.assert_called_once_with(BT_SECURITY_MEDIUM)
        assert frames[0] == movement
        if stop_before_retry:
            assert frames == [movement] + [codec.frame(0)] * 12
        else:
            assert frames[1] == movement
            assert frames[-11:] == [codec.frame(0)] * 11
        assert wrapper.is_connected
        assert att._pending is None
        assert att._send == backend._send_pdu
    finally:
        allow_rejection.set()
        await coordinator.async_shutdown()


async def test_ha_scoped_stop_reports_superseded_hold_cleanup_without_touching_replacement(hass):
    original, trace, clock = receiver(css=False)
    replacement, _, _ = receiver(css=False)
    coordinator, _, device = await _live_bed(hass, original)
    write = original.write_gatt_char
    new_frames = []
    new_started = asyncio.Event()

    async def original_write(char, payload, *, response):
        if payload == codec.frame(0):
            original.is_connected = False
            raise BedNotConnectedError()
        await write(char, payload, response=response)

    async def replacement_write(char, payload, *, response):
        new_frames.append(payload)
        new_started.set()

    original.write_gatt_char = original_write
    replacement.write_gatt_char = replacement_write
    lease = {"hold_owner": "card", "hold_generation": 1}
    try:
        with virtual_time(clock):
            with pytest.raises(BedNotConnectedError) as failed:
                await _call(hass, "hold_control", device, control="back_up", duration=0.3, **lease)
            assert failed.value.translation_key == "okin_remote_bts_stop_unconfirmed"
            assert [payload for _, uuid, _, payload in trace.events if uuid == codec.WRITE_UUID]

            coordinator._client = replacement
            controller = coordinator._controller = await create_controller(coordinator, BED_TYPE, "bedding-all", replacement)
            info = session(replacement)
            info.hass = hass
            await controller.async_on_connect(info)
            coordinator._link_ready = True
            new_lease = {**lease, "hold_generation": 2}
            new_hold = asyncio.create_task(_call(hass, "hold_control", device, control="back_down", duration=0.45, **new_lease))
            await asyncio.wait_for(new_started.wait(), 1)
            with pytest.raises(BedNotConnectedError) as stopped:
                await _call(hass, "stop_all", device, **lease)
            assert stopped.value.translation_key == "bed_stop_unconfirmed"
            assert stopped.value.__cause__ is failed.value
            assert not new_hold.done()
            assert new_frames and all(frame == codec.frame(2) for frame in new_frames)
            await _call(hass, "stop_all", device, **new_lease)
            await asyncio.gather(new_hold, return_exceptions=True)
            assert new_frames[-1] == codec.frame(0)
    finally:
        await coordinator.async_shutdown()


async def test_ha_hold_bounds_the_entire_neutral_tail(hass, monkeypatch):
    from custom_components.adjustable_bed.beds import okin_remote_bts

    client, rec, clock = receiver(css=False)
    coordinator, controller, device = await _live_bed(hass, client)
    write = client.write_gatt_char

    async def delayed_neutral(char, payload, *, response):
        await write(char, payload, response=response)
        if payload == codec.frame(0):
            await asyncio.sleep(0.15)

    monkeypatch.setattr(okin_remote_bts, "_WRITE_TIMEOUT", 0.2)
    monkeypatch.setattr(client, "write_gatt_char", delayed_neutral)
    rec.events.clear()
    try:
        with virtual_time(clock):
            started = clock.time()
            with pytest.raises(BedNotConnectedError) as unconfirmed:
                await _call(hass, "hold_control", device, control="back_up", duration=0.1)
            assert 1.2 <= clock.time() - started < 1.21
            assert unconfirmed.value.translation_key == "okin_remote_bts_stop_unconfirmed"
            assert controller.requires_connection_reset
            frames = [payload for _, uuid, _, payload in rec.events if uuid == codec.WRITE_UUID]
            assert frames[:3] == [codec.frame(1)] * 3
            assert 1 < len(frames[3:]) < 11
            assert all(frame == codec.frame(0) for frame in frames[3:])
            # Stop is still unconfirmed, but it goes out.
            with pytest.raises(BedNotConnectedError):
                await _call(hass, "stop_all", device)
            later = [payload for _, uuid, _, payload in rec.events if uuid == codec.WRITE_UUID][len(frames):]
            assert later and set(later) == {codec.frame(0)}
    finally:
        await coordinator.async_shutdown()


async def test_ha_hold_releases_after_a_key_nobody_answered(hass, monkeypatch):
    from custom_components.adjustable_bed.beds import okin_remote_bts

    client, rec, clock = receiver(css=False)
    coordinator, controller, device = await _live_bed(hass, client)
    write = client.write_gatt_char

    async def silent_key(char, payload, *, response):
        await write(char, payload, response=response)
        if payload == codec.frame(1):
            await asyncio.Event().wait()

    monkeypatch.setattr(okin_remote_bts, "_WRITE_TIMEOUT", 0.2)
    monkeypatch.setattr(client, "write_gatt_char", silent_key)
    rec.events.clear()
    try:
        with virtual_time(clock):
            with pytest.raises(BedNotConnectedError) as unconfirmed:
                await _call(hass, "hold_control", device, control="back_up", duration=0.1)
            assert unconfirmed.value.translation_key == "okin_remote_bts_stop_unconfirmed"
            frames = [payload for _, uuid, _, payload in rec.events if uuid == codec.WRITE_UUID]
            assert frames[0] == codec.frame(1)
            assert len(frames) > 10 and set(frames[1:]) == {codec.frame(0)}
            # The next movement gets a new connection.
            assert controller.requires_connection_reset
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("responds", [True, False])
async def test_ha_stop_settles_original_proxy_reply_or_fences(hass, monkeypatch, responds):
    from aioesphomeapi import APIClient

    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from custom_components.adjustable_bed.beds import okin_remote_bts
    from tests.test_rize_aviada import ProxyClient, ProxyWire

    # Use the installed ESPHome backend against a mock API with address/handle responses.
    api = APIClient("proxy.invalid", 6053, None)
    wire = ProxyWire()
    wire.slot_live = True
    wire.timeout_frame = codec.frame(1)
    wire.write_reply = "success"
    monkeypatch.setattr(api, "_get_connection", lambda: wire)
    monkeypatch.setattr(okin_remote_bts, "_WRITE_TIMEOUT", 0.2)
    fake, _, clock = receiver(css=False)
    entry = entry_for(hass, selection("bedding-all"))
    coordinator = AdjustableBedCoordinator(hass, entry)
    proxy = ProxyClient(api, coordinator)
    proxy._backend.services = fake.services
    proxy.read_gatt_char = fake.read_gatt_char
    proxy.start_notify = fake.start_notify
    proxy.stop_notify = fake.stop_notify

    def untrack():
        proxy._connected_scanner = None

    proxy._untrack_if_down = untrack
    coordinator._client = proxy
    coordinator._link_ready = True
    controller = coordinator._controller = await create_controller(coordinator, BED_TYPE, "bedding-all", proxy)
    info = session(proxy)
    info.hass = hass
    await controller.async_on_connect(info)
    device = await _register_bed(hass, entry, coordinator)
    address_lock = async_get_connect_lock(hass, ADDRESS)
    try:
        with virtual_time(clock):
            motion = asyncio.create_task(_call(hass, "hold_control", device, control="back_up", duration=2))
            await asyncio.wait_for(wire.timeout_started.wait(), 1)
            active = coordinator.command_scheduler.active
            assert active is not None
            stop = asyncio.create_task(_call(hass, "stop_all", device))
            await asyncio.wait_for(active.context.cancel_event.wait(), 1)
            assert address_lock.proxy_write_in_flight
            assert wire.frames == [codec.frame(1)]
            if responds:
                wire.timeout_reply.set()
                await asyncio.wait_for(stop, 2)
                await asyncio.gather(motion, return_exceptions=True)
                assert wire.frames == [codec.frame(1)] + [codec.frame(0)] * 12
                assert not address_lock.proxy_disconnect_pending
            else:
                for operation in (stop, motion):
                    with pytest.raises(BedNotConnectedError) as error:
                        await asyncio.wait_for(operation, 3)
                    assert error.value.translation_key == "okin_remote_bts_stop_unconfirmed"
                assert address_lock.proxy_disconnect_pending
                # The release goes out on this link. Its replies may be the key's,
                # so it stays unconfirmed, and so does a later STOP that repeats it.
                release = [codec.frame(0)] * 12
                assert wire.frames == [codec.frame(1)] + release
                wire.timeout_reply.set()
                with pytest.raises(BedNotConnectedError):
                    await _call(hass, "stop_all", device)
                with pytest.raises(BedNotConnectedError):
                    await controller.hold_control("back_up", 100)
                assert wire.frames == [codec.frame(1)] + release * 2
                assert address_lock.proxy_disconnect_pending
                assert wire.disconnect_requests == 0
                wire.disconnect_behavior = "timeout"
                assert not await coordinator.async_disconnect()
                assert address_lock.proxy_disconnect_pending and wire.slot_live
                wire.disconnect_behavior = "verified"
                assert await coordinator.async_disconnect()
                assert not address_lock.proxy_disconnect_pending and not wire.slot_live
    finally:
        wire.disconnect_behavior = "verified"
        wire.timeout_reply.set()
        await coordinator.async_shutdown()


def _as_proxy(client, *, cached, peer=None, source="proxy"):
    from aioesphomeapi import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    client._connected_scanner = SimpleNamespace(source=source)
    client._backend = Mock(
        spec=ESPHomeClient, _source=source, _client=object(), is_connected=True,
        _address_as_int=int((peer or client.address).replace(":", ""), 16),
        _feature_flags=(
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
            if cached else 0
        ),
    )
    client.clear_cache = AsyncMock(return_value=True)

    async def close():
        client.is_connected = False
        client._backend.is_connected = False

    client.disconnect = AsyncMock(side_effect=close)
    client._backend.disconnect = AsyncMock(side_effect=close)


@pytest.mark.parametrize("phase", ["setup", "runtime", "rename"])
@pytest.mark.parametrize("route", [
    "fresh", "uncached", "wrong_peer", "rerouted", "no_cache_clear", "wrong_peer_after_refresh",
])
async def test_ha_admits_peer_before_proxy_refresh_and_checks_fresh_route(
    hass, monkeypatch, enable_custom_integrations, phase, route, mock_coordinator_connected,
    mock_async_ble_device_from_address, mock_establish_connection,
):
    from custom_components.adjustable_bed.beds import settings_link

    address = SETUP_ADDRESS if phase == "setup" else ADDRESS
    settings = phase == "rename"
    initial, first_trace, _ = receiver(css=False, plain=settings, settings_only=settings)
    fresh, fresh_trace, _ = receiver(css=False, plain=settings, settings_only=settings)
    for client in (initial, fresh):
        client.address = address
        if settings:
            client.services.get_characteristic(app.NAME_WRITE).properties = ["write-without-response"]
    _as_proxy(initial, cached=route != "uncached", peer="11:22:33:44:55:99" if route == "wrong_peer" else None)
    _as_proxy(
        fresh, cached=True, source="other" if route == "rerouted" else "proxy",
        peer="11:22:33:44:55:99" if route == "wrong_peer_after_refresh" else None,
    )
    if route == "no_cache_clear":
        from aioesphomeapi import BluetoothProxyFeature

        initial._backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
    expected_ok = route in ("fresh", "uncached")
    evidence, device = _fresh_gate("proxy", -55)
    device.address = address
    mock_async_ble_device_from_address.return_value = device
    mock_establish_connection.side_effect = [initial, fresh]
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
    monkeypatch.setattr(settings_link, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr(settings_link, "establish_connection", mock_establish_connection)

    if phase == "setup":
        manager = hass.config_entries.flow
        result = await _typed(hass, BED_TYPE)
        flow = result["flow_id"]
        result = await manager.async_configure(flow, {
            const.CONF_PROTOCOL_VARIANT: "bedding-all", SELECTOR: address,
        })
        result = await _settings(hass, result, {"name": "Bed"})
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "verify_connection"
        if expected_ok:
            assert result["data_schema"]({}) is not None
        else:
            with pytest.raises(InvalidData):
                await manager.async_configure(flow, {"action": "finish"})
        manager.async_abort(flow)
        assert not first_trace.events and not fresh_trace.events
    else:
        entry = entry_for(hass, selection("bedding-all"))
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            if phase == "rename":
                device_id = await _register_bed(hass, entry, coordinator)
                if expected_ok:
                    await _call(hass, "rename", device_id, name="New")
                    target_trace = fresh_trace if route == "fresh" else first_trace
                    assert [(char, mode, payload) for _, char, mode, payload in target_trace.events] == [
                        (app.NAME_WRITE, False, b"New"),
                    ]
                else:
                    with pytest.raises(BedNotConnectedError):
                        await _call(hass, "rename", device_id, name="New")
                    assert not first_trace.events and not fresh_trace.events
            else:
                assert await coordinator.async_connect() is expected_ok
                if expected_ok:
                    assert coordinator.client is (fresh if route == "fresh" else initial)
                    writer_trace = fresh_trace if route == "fresh" else first_trace
                    assert writer_trace.events[0][1:3] == (codec.STATUS_UUID, "notify")
                else:
                    assert not first_trace.events and not fresh_trace.events
        finally:
            await coordinator.async_shutdown()

    refresh = route in ("fresh", "rerouted", "wrong_peer_after_refresh")
    assert initial.clear_cache.await_count == (1 if refresh else 0)
    assert mock_establish_connection.await_count == (2 if refresh else 1)
    assert all(call.kwargs["use_services_cache"] is False for call in mock_establish_connection.await_args_list)


@pytest.mark.parametrize("invalid_css", [False, True])
async def test_ha_rename_reports_unclosed_settings_link_and_never_falls_back_from_css(
    hass, monkeypatch, invalid_css,
):
    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from custom_components.adjustable_bed.beds import settings_link

    entry = entry_for(hass, selection("bedding-all"))
    coordinator = AdjustableBedCoordinator(hass, entry)
    device_id = await _register_bed(hass, entry, coordinator)
    client, rec, _ = receiver(css=True, plain=True, settings_only=True)
    client.disconnect = AsyncMock()
    if invalid_css:
        client.services.get_characteristic(codec.SETTINGS_WRITE_UUID).properties = ["read"]
    monkeypatch.setattr(settings_link, "establish_connection", AsyncMock(return_value=client))
    monkeypatch.setattr(
        settings_link, "async_wait_for_advertisement",
        AsyncMock(return_value=(None, SimpleNamespace(address=ADDRESS, name="Receiver"))),
    )
    lock = async_get_connect_lock(hass, ADDRESS)
    try:
        with pytest.raises(HomeAssistantError) as error:
            await _call(hass, "rename", device_id, name="New")
        assert error.value.translation_key == "okin_remote_bts_rename_failed"
        assert lock.retained_setup_client is client
        assert [event[1] for event in rec.events] == ([] if invalid_css else [codec.SETTINGS_WRITE_UUID])
    finally:
        client.is_connected = False
        await coordinator.async_shutdown()


async def test_ha_rename_fences_proxy_until_the_original_peer_confirms_disconnect(hass, monkeypatch):
    from aioesphomeapi import APIClient
    from habluetooth import HaBleakClientWrapper

    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from custom_components.adjustable_bed.beds import settings_link
    from tests.test_rize_aviada import ProxyClient, ProxyWire

    entry = entry_for(hass, selection("bedding-all"))
    coordinator = AdjustableBedCoordinator(hass, entry)
    device = await _register_bed(hass, entry, coordinator)
    api = APIClient("proxy.invalid", 6053, None)
    wire = ProxyWire()
    wire.slot_live = True
    wire.disconnect_behavior = "timeout"
    monkeypatch.setattr(api, "_get_connection", lambda: wire)
    monkeypatch.setattr("habluetooth.wrappers.get_manager", Mock())
    settings_client, _, _ = receiver(css=True, settings_only=True)
    wrappers = []
    for _ in range(2):
        wrapper = HaBleakClientWrapper(ADDRESS)
        backend = ProxyClient(api, coordinator)._backend
        backend.set_disconnected_callback(None)
        backend.services = _bleak_gatt(settings_client)
        wrapper._backend = backend
        wrapper._connected_scanner = SimpleNamespace(source=backend._source, _clients={wrapper})
        wrappers.append(wrapper)

    connect = AsyncMock(side_effect=wrappers)
    monkeypatch.setattr(settings_link, "establish_connection", connect)
    monkeypatch.setattr(
        settings_link, "async_wait_for_advertisement",
        AsyncMock(return_value=(None, SimpleNamespace(address=ADDRESS, name="Receiver"))),
    )
    address_lock = async_get_connect_lock(hass, ADDRESS)
    first, second = (codec.smart_remote_name(name, css=True) for name in ("First", "Second"))
    try:
        with pytest.raises(HomeAssistantError):
            await _call(hass, "rename", device, name="First")
        assert not wrappers[0].is_connected and wire.slot_live
        assert address_lock.proxy_disconnect_pending and wire.frames == [first]
        with pytest.raises(HomeAssistantError):
            await _call(hass, "rename", device, name="Second")
        connect.assert_awaited_once()
        assert wire.frames == [first] and wire.disconnect_requests == 1

        wire.disconnect_behavior = "verified"
        assert await coordinator.async_disconnect()
        assert not address_lock.proxy_disconnect_pending and not wire.slot_live
        wire.slot_live = True
        await _call(hass, "rename", device, name="Second")
        assert wire.frames == [first, second] and wire.disconnect_requests == 3
        assert not wrappers[1].is_connected and not address_lock.proxy_disconnect_pending
    finally:
        wire.disconnect_behavior = "verified"
        await coordinator.async_shutdown()


async def test_ha_okin_smart_remote_options_preserve_the_qualified_handset(hass, enable_custom_integrations):
    entry = entry_for(hass, selection("bedding-all"))
    options = hass.config_entries.options
    menu = await options.async_init(entry.entry_id)
    form = await options.async_configure(menu["flow_id"], {"next_step_id": "settings"})
    assert form["step_id"] == "settings"
    assert set(form["data_schema"].schema[SELECTOR].container) == {ADDRESS}
    assert const.CONF_PROTOCOL_VARIANT not in form["data_schema"].schema
    result = await options.async_configure(form["flow_id"], {const.CONF_CONNECTION_MODE: "release", SELECTOR: ADDRESS})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.data[const.CONF_CONNECTION_MODE] == "release"
    assert entry.data[SELECTOR] == ADDRESS and entry.data[const.CONF_PROTOCOL_VARIANT] == "bedding-all"
