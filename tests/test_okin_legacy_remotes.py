"""Offline vectors and write admission for the opt-in legacy Okin remotes."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aioesphomeapi.core import BluetoothGATTAPIError
from aioesphomeapi.model import BluetoothGATTError
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast import Message, MessageType
from dbus_fast.aio import MessageBus
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.beds.okin_legacy_remotes import (
    LegacyRemoteController,
    verify_receiver,
)
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.command_scheduler import CommandIntent, Delivery, delivered
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import okin_legacy_remotes as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.test_controller_contract import _FactoryCoordinator

ADDRESS = "AA:BB:CC:DD:EE:FF"
FROLI = const.BED_TYPE_FROLI_REMOTE
ROEWA = const.BED_TYPE_ROEWA_LEGACY
LAYOUTS = wire_inputs.layouts()
OK = SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN, body=[])
BUSY = SimpleNamespace(error_name="org.bluez.Error.InProgress", message_type=MessageType.ERROR, body=[])
FAILED = SimpleNamespace(
    error_name="org.bluez.Error.Failed", message_type=MessageType.ERROR, body=["receiver rejected write"],
)
# Literal ordinary movement and neutral vectors frozen for both apps.
FRAMES = {
    "r0": (
        "e5fe160000000006", "e5fe160000000105", "e5fe160000000204",
        "e5fe160000000402", "e5fe1600000008fe", "e5fe1600000010f6",
        "e5fe1600000020e6", "e5fe1600000040c6", "e5fe160000008086",
    ),
    "r1": (
        "040200000000", "040200000001", "040200000002", "040200000004",
        "040200000008", "040200000010", "040200000020", "040200000040", "040200000080",
    ),
}


def selection(bed=FROLI, variant="four_axes"):
    return {
        CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: bed, const.CONF_PROTOCOL_VARIANT: variant,
        app.PROFILES[bed].receiver_key: ADDRESS,
    }


def receiver(route="r1", *, native=True):
    table = FakeServices(LAYOUTS[f"okin_legacy_remote:{route}"])
    chars = {char.uuid: char for char in table.characteristics.values()}
    by_path = {}
    for char in chars.values():
        path = f"/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/char{char.handle:04x}"
        char.obj = (path,)
        by_path[path] = char.uuid
    calls = []
    callbacks = {}
    result = SimpleNamespace(reply=AsyncMock(return_value=OK), calls=calls, chars=chars, callbacks=callbacks)

    async def write(message):
        calls.append((
            asyncio.get_running_loop().time(), by_path[message.path],
            message.body[1]["type"].value, bytes(message.body[0]).hex(),
        ))
        return await result.reply(message)

    async def subscribe(char, callback):
        calls.append((asyncio.get_running_loop().time(), char.uuid, "notify", ""))
        callbacks[char.uuid] = callback

    client = result.client = SimpleNamespace(
        address=ADDRESS, services=table, is_connected=True,
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(), pair=AsyncMock(),
        start_notify=AsyncMock(side_effect=subscribe), stop_notify=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    if native:
        client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=write))
    return result


def proxy_receiver(route):
    device = receiver(route, native=False)
    client = device.client

    async def disconnect():
        backend.is_connected = client.is_connected = False

    backend = client._backend = Mock(
        spec=ESPHomeClient, address=ADDRESS, _address_as_int=int(ADDRESS.replace(":", ""), 16),
        _source="AA:BB:CC:DD:EE:01", _client=object(), is_connected=True,
        disconnect=AsyncMock(side_effect=disconnect),
    )
    return device


@pytest.mark.parametrize(("bed", "variant", "route", "with_response", "direction"), [
    (FROLI, "four_axes", "r0", False, FRAMES["r0"][1]),
    (ROEWA, "hs3", "r1_aux", True, FRAMES["r1"][3]),
])
async def test_esphome_startup_and_release_after_superseded_motion(bed, variant, route, with_response, direction):
    device = proxy_receiver(route)
    client = device.client
    with virtual_clock():
        coordinator, controller = await controller_for(device, selection(bed, variant))
        notifications = [call.args[0] for call in client.start_notify.await_args_list]
        if bed == ROEWA:
            assert notifications == [device.chars[app.AUX_NOTIFY], device.chars[codec.STATUS_UUID]]
            aux_writer = device.chars[app.AUX_WRITE]
            client.write_gatt_char.assert_awaited_once_with(
                aux_writer, app.AUX_STARTUP, response="write" in aux_writer.properties,
            )
        else:
            assert notifications == [device.chars[codec.STATUS_UUID]]
            client.write_gatt_char.assert_not_awaited()
        client.write_gatt_char.reset_mock()
        writer = device.chars[codec.WRITE_UUID]

        async def stop_after_first_refresh(char, data, *, response):
            assert char is writer and response is with_response
            if data == bytes.fromhex(direction):
                coordinator.cancel_command.set()

        client.write_gatt_char.side_effect = stop_after_first_refresh
        await controller.hold_control("back_up", 1000)

    neutral = FRAMES["r1" if with_response else "r0"][0]
    frames = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    assert frames == [direction, *([neutral] * app.RELEASE_BEFORE_REFRESH)]


async def test_uncertain_esphome_response_blocks_new_keys_but_not_stop(
    hass, mock_coordinator_connected, mock_establish_connection, monkeypatch,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = proxy_receiver("r1")
    client = device.client
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    coordinator = AdjustableBedCoordinator(hass, entry)
    monkeypatch.setattr(coordinator, "_async_refresh_proxy_gatt_client", AsyncMock())

    async def never_replies(*args, **kwargs):
        await asyncio.Event().wait()

    try:
        with virtual_clock():
            assert await coordinator.async_connect()
            controller = coordinator.controller
            assert isinstance(controller, LegacyRemoteController)
            lock = async_get_connect_lock(hass, ADDRESS)
            client.write_gatt_char.side_effect = never_replies
            client.write_gatt_char.reset_mock()
            start = asyncio.get_running_loop().time()
            with pytest.raises(BedNotConnectedError, match="confirm"):
                await coordinator.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("back_up", 500), resource="motor:back",
                )
            assert lock.proxy_disconnect_pending
            # The normal release follows the one second the key's reply may take.
            release_s = app.RELEASE_BEFORE_REFRESH * app.REFRESH_MS / 1000
            assert asyncio.get_running_loop().time() - start == pytest.approx(1 + release_s, abs=0.01)
            with pytest.raises(BedNotConnectedError):
                await coordinator.async_stop_command()
            with pytest.raises(BedNotConnectedError):
                await controller.hold_control("back_up", 90)
            neutral, move, *_ = FRAMES["r1"]
            writes = client.write_gatt_char.await_args_list
            assert {(call.args[0], call.kwargs["response"]) for call in writes} == {
                (device.chars[codec.WRITE_UUID], True),
            }
            sent = [call.args[1].hex() for call in writes]
            assert sent == [move] + [neutral] * (app.RELEASE_BEFORE_REFRESH + app.RELEASE_AFTER_REFRESH)
            assert lock.proxy_disconnect_pending
            await lock.async_confirm_proxy_disconnect()
            client._backend.disconnect.assert_awaited_once()
            assert not lock.proxy_disconnect_pending
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("loss", "position"), [("unanswered", 1), ("unanswered", 3), ("refused", 1)])
async def test_one_lost_neutral_does_not_hold_back_the_rest_of_the_release(loss, position):
    device = proxy_receiver("r1")
    neutral, move, *_ = FRAMES["r1"]
    sent = []

    async def lose_one(_char, data, *, response):
        sent.append(data.hex())
        if data.hex() == neutral and sent.count(neutral) == position:
            if loss == "refused":
                raise BleakError("refused") from BluetoothGATTAPIError(BluetoothGATTError.from_dict({
                    "address": device.client._backend._address_as_int,
                    "handle": device.chars[codec.WRITE_UUID].handle, "error": 3,
                }))
            await asyncio.Event().wait()

    with virtual_clock() as clock:
        _, controller = await controller_for(device, selection())
        device.client.write_gatt_char.side_effect = lose_one
        start = clock.time()
        with pytest.raises(BleakError if loss == "refused" else BedNotConnectedError):
            await controller.hold_control("back_up", 200)
        assert sent == [move] * 3 + [neutral] * app.RELEASE_AFTER_REFRESH
        # At most one write's own wait on top of the hold and its normal release.
        assert clock.time() - start <= 0.2 + 1 + app.RELEASE_AFTER_REFRESH * app.REFRESH_MS / 1000


@pytest.mark.parametrize(("bed", "variant", "key", "command"), [
    (FROLI, "four_axes", "auxiliary_memory_3", "040200003000"),
    (ROEWA, "hs2", "memory_store", "040200010000"),
])
async def test_optional_handset_memory_keys(bed, variant, key, command):
    device = receiver()
    with virtual_clock():
        _, controller = await controller_for(device, selection(bed, variant))
        button = next(spec for spec in controller.controller_button_specs if spec.key == key)
        assert button.entity_registry_enabled_default is False
        await button.press_fn(controller)
    writes = [event[3] for event in device.calls if event[3]]
    assert writes == [command, *([FRAMES["r1"][0]] * app.RELEASE_BEFORE_REFRESH)]


def session(coordinator, client):
    generation = coordinator.connection_generation
    return SimpleNamespace(
        address=ADDRESS, client=client,
        is_current=lambda: coordinator.client is client and coordinator.connection_generation == generation,
    )


async def controller_for(device, data):
    coordinator = _FactoryCoordinator()
    coordinator.address = ADDRESS
    coordinator.client = device.client
    coordinator.connection_generation = 1
    coordinator.record_command_trace = Mock()
    coordinator.entry.data.update(data)
    controller = await create_controller(
        coordinator, data[const.CONF_BED_TYPE], data[const.CONF_PROTOCOL_VARIANT], device.client,
    )
    coordinator.controller = controller
    assert isinstance(controller, LegacyRemoteController)
    await controller.async_on_connect(session(coordinator, device.client))
    return coordinator, controller


def frames(device):
    return [frame for _, _, mode, frame in device.calls if mode != "notify"]


@pytest.mark.parametrize("route,mode", [("r0", "command"), ("r1", "request")])
@pytest.mark.parametrize(("bed", "variant", "axes"), [
    (FROLI, "four_axes", ("back", "legs", "head", "feet")),
    (ROEWA, "hs2", ("back", "legs")),
    (ROEWA, "hs3", ("back", "legs", "feet")),
    (ROEWA, "hs4", ("head", "back", "legs", "feet")),
])
async def test_every_offered_direction_matches_signed_bytes_and_neutral_cadence(route, mode, bed, variant, axes):
    device = receiver(route)
    signed_axes = ("back", "legs", "head", "feet") if bed == FROLI else ("head", "back", "legs", "feet")
    with virtual_clock():
        _, bed_controller = await controller_for(device, selection(bed, variant))
        assert tuple(spec.key for spec in bed_controller.motor_control_specs) == axes
        assert not bed_controller.supports_preset_flat
        assert not bed_controller.supports_massage
        assert not bed_controller.supports_position_feedback
        assert bed_controller.supports_stop_all
        assert bed_controller.execution.declared == {"hold"}
        for axis in axes:
            for offset, direction in enumerate(("up", "down"), 1):
                device.calls.clear()
                start = asyncio.get_running_loop().time()
                await bed_controller.hold_control(f"{axis}_{direction}", 200)
                await bed_controller.stop_all()
                frame = FRAMES[route][2 * signed_axes.index(axis) + offset]
                assert frames(device) == [frame] * 3 + [FRAMES[route][0]] * 11
                assert all(uuid == codec.WRITE_UUID and kind == mode for _, uuid, kind, _ in device.calls)
                assert [round((time - start) * 1000) for time, *_ in device.calls] == [
                    0, 90, 180, *range(200, 1101, 90),
                ]
        with pytest.raises(ServiceValidationError):
            await bed_controller.hold_control("combined_up", 200)
        with pytest.raises(ServiceValidationError):
            await bed_controller.write_command(codec.frame(0x10000))
    device.client.write_gatt_char.assert_not_awaited()
    device.client.read_gatt_char.assert_not_awaited()
    device.client.pair.assert_not_awaited()


@pytest.mark.parametrize(("bed", "variant", "slots"), [(FROLI, "four_axes", 3), (ROEWA, "hs2", 4)])
@pytest.mark.parametrize("route", ["r0", "r1"])
async def test_legacy_handset_recall_all_down_light_and_confirmed_save(bed, variant, slots, route):
    device = receiver(route)
    recall = {
        "r0": ("e5fe1600001000f6", "e5fe1600002000e6", "e5fe1600004000c6", "e5fe160000800086"),
        "r1": ("040200001000", "040200002000", "040200004000", "040200008000"),
    }[route]
    all_down, light, arm = {
        "r0": ("e5fe16000000aa5c", "e5fe160002000004", "e5fe160001000005"),
        "r1": ("0402000000aa", "040200020000", "040200010000"),
    }[route]
    with virtual_clock():
        _, controller = await controller_for(device, selection(bed, variant))
        assert controller.memory_slot_count == slots
        assert controller.supports_lights
        assert not controller.supports_preset_flat
        for slot, frame in enumerate(recall[:slots], 1):
            device.calls.clear()
            await controller.recall_memory(slot, hold_ms=200)
            assert frames(device) == [frame] * 3 + [FRAMES[route][0]] * 11
        device.calls.clear()
        with pytest.raises(ServiceValidationError):
            await controller.preset_memory(slots + 1)
        with pytest.raises(ServiceValidationError):
            await controller.program_memory(1)
        assert frames(device) == []
        await controller.hold_control("all_down", 90)
        assert frames(device) == [all_down] + [FRAMES[route][0]] * 12
        device.calls.clear()
        await controller.lights_toggle()
        assert frames(device) == [light] + [FRAMES[route][0]] * 12
        device.calls.clear()
        if bed == ROEWA:
            assert not controller.supports_memory_programming
            with pytest.raises(ServiceValidationError):
                await controller.program_memory_confirmed(1)
            assert frames(device) == []
            return
        assert controller.memory_programming_requires_confirmation
        for slot, frame in enumerate(recall[:slots], 1):
            device.calls.clear()
            start = asyncio.get_running_loop().time()
            await controller.program_memory_confirmed(slot)
            assert frames(device) == [arm] * 9 + [frame] * 5
            assert [round((time - start) * 1000) for time, *_ in device.calls] == list(range(0, 1260, 90))


@pytest.mark.parametrize(("key", "r0", "r1"), [
    ("toggle_sync", "e5fe160000010005", "040200000100"),
    ("toggle_outlet", "e5fe160000020004", "040200000200"),
    ("toggle_child_lock", "e5fe1608000000fe", "040208000000"),
    ("massage_mode_1", "e5fe1620000000e6", "040220000000"),
    ("massage_mode_2", "e5fe1640000000c6", "040240000000"),
    ("massage_mode_3", "e5fe168000000086", "040280000000"),
    ("massage_off", "e5fe160000040002", "040200000400"),
    ("head_massage", "e5fe1600080000fe", "040200080000"),
    ("foot_massage", "e5fe1600100000f6", "040200100000"),
])
async def test_froli_accessory_tap_uses_the_signed_key_and_neutral(key, r0, r1):
    for route, frame in (("r0", r0), ("r1", r1)):
        device = receiver(route)
        with virtual_clock():
            _, controller = await controller_for(device, selection())
            spec = next(spec for spec in controller.controller_button_specs if spec.key == key)
            assert not spec.entity_registry_enabled_default
            assert spec.hold is None
            await spec.press_fn(controller)
            assert frames(device) == [frame] + [FRAMES[route][0]] * 12


async def test_froli_reported_lock_blocks_save_and_interrupted_arm_releases():
    device = receiver("r1")
    with virtual_clock():
        coordinator, controller = await controller_for(device, selection())
        led = device.chars[codec.STATUS_UUID]
        callback = device.callbacks[led.uuid]
        callback(led, bytearray.fromhex("e5fe060400000012"))
        with pytest.raises(ServiceValidationError):
            await controller.program_memory_confirmed(1)
        assert frames(device) == []
        callback(led, bytearray.fromhex("e5fe070400000011"))

        def stop_on_arm(_):
            if len(frames(device)) == 1:
                coordinator.cancel_command.set()
            return OK

        device.reply.side_effect = stop_on_arm
        await controller.program_memory_confirmed(1)
        assert frames(device) == ["040200010000"] + [FRAMES["r1"][0]] * 12


@pytest.mark.parametrize(("interrupt", "index"), [("stop", 13), ("stop", 14), ("caller", 14)])
async def test_froli_interrupted_save_releases_once(
    hass, mock_coordinator_connected, mock_establish_connection, interrupt, index,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver("r1")
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    coordinator = AdjustableBedCoordinator(hass, entry)
    final_write = asyncio.Event()
    finish_reply = asyncio.Event()
    finished = asyncio.Event()
    outcomes = []

    async def reply(_message):
        if len(frames(device)) == index:
            final_write.set()
            await finish_reply.wait()
            if interrupt == "caller":
                task.cancel()
        return OK

    async def save(ctrl):
        try:
            with delivered(outcomes.append):
                await ctrl.program_memory_confirmed(1)
        finally:
            finished.set()

    device.reply.side_effect = reply
    try:
        assert await coordinator.async_connect()
        with virtual_clock():
            task = asyncio.create_task(coordinator.async_execute_controller_command(save))
            await final_write.wait()
            if interrupt == "stop":
                stop = coordinator.admit_stop_command()
                finish_reply.set()
                await asyncio.gather(task, stop)
            else:
                finish_reply.set()
                with pytest.raises(asyncio.CancelledError):
                    await task
                await finished.wait()
        neutral = FRAMES["r1"][0]
        assert neutral not in frames(device)[:index]
        assert frames(device)[index:] == [neutral] * 11
        assert outcomes == [Delivery.PARTIAL if index < 14 else Delivery.SENT]
        mock_establish_connection.assert_awaited_once()
    finally:
        finish_reply.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("arm_frames", "neutral_frames"), [(1, 12), (2, 11)])
async def test_froli_scheduler_shutdown_between_save_frames_reports_partial(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
    arm_frames, neutral_frames,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver("r1")
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    coordinator = AdjustableBedCoordinator(hass, entry)
    pacing = asyncio.Event()
    outcomes = []

    async def save(context):
        wait_for_cancel = context.cancel_event.wait

        async def wait_between_frames():
            if len(frames(device)) == arm_frames:
                pacing.set()
            return await wait_for_cancel()

        monkeypatch.setattr(context.cancel_event, "wait", wait_between_frames)
        with delivered(outcomes.append):
            await controller.program_memory_confirmed(1)

    try:
        assert await coordinator.async_connect()
        controller = coordinator.controller
        assert isinstance(controller, LegacyRemoteController)
        scheduler = coordinator.command_scheduler
        with virtual_clock():
            task = asyncio.create_task(scheduler.execute(CommandIntent(save)))
            await pacing.wait()
            await scheduler.async_shutdown()
            await task
        assert outcomes == [Delivery.PARTIAL]
        assert frames(device) == ["040200010000"] * arm_frames + [FRAMES["r1"][0]] * neutral_frames
        mock_establish_connection.assert_awaited_once()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("raw", "old", "new"), [
    ("e5fe060002000014", 0x200, 0x20200),
    ("e5fe070400000011", 0x04020200, 0x20200),
    ("e5fe081000000004", 0x200, 0x10000200),
    ("e5fe090000020011", 0x20200, 0x20000),
    ("e5fe0600020fff06", 0, 0x20000),
    ("e7fe0800001000000002", 0x200, 0x200),
    ("e9fe0b1402000010020000e5", 0x08080200, 0x10020200),
    ("eafe0b01000202000002020003", 0x04000000, 0x20000),
])
def test_froli_feedback_vectors_apply_to_either_outgoing_revision(raw, old, new):
    for revision in (False, True):
        assert codec.legacy_handset_feedback(
            bytes.fromhex(raw), old, froli=True, revision_one=revision,
        ) == (new, None)


@pytest.mark.parametrize(("q0", "q1", "old", "new", "status"), [
    ("e3fe060030e8", "02060030", 17, 49, None),
    ("e3fe070030e7", "02070030", 51, 3, None),
    ("e3fe080030e6", "02080030", 17, 33, None),
    ("e7fe08000000000030e2", "0608000000000030", 17, 17, None),
    ("e3fe090030e5", "02090030", 51, 3, None),
    ("e3fe0a0030e4", "020a0030", 51, 51, None),
    ("e5fe0b00330013cb", "040b00330013", 32768, 19, None),
    ("e6fe0b00330013a525", "050b00330013a5", 32768, 19, 165),
])
def test_roewa_feedback_vectors_use_revision_specific_offsets(q0, q1, old, new, status):
    for revision, raw in ((False, q0), (True, q1)):
        assert codec.legacy_handset_feedback(
            bytes.fromhex(raw), old, froli=False, revision_one=revision,
        ) == (new, status)


async def test_froli_memory_and_light_through_home_assistant(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={**selection(), const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS},
    )
    entry.add_to_hass(hass)
    device = receiver("r0")
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entities = {
        entity.unique_id.removeprefix(f"{ADDRESS}_"): entity
        for entity in er.async_get(hass).entities.values()
        if entity.config_entry_id == entry.entry_id
    }
    assert "preset_memory_4" not in entities
    light = entities["toggle_light"]
    save = entities["program_memory_3"]
    save_state = hass.states.get(save.entity_id)
    assert save_state and save_state.attributes["requires_confirmation"] is True
    targets = {"device_id": save.device_id, "preset": 3}
    with virtual_clock():
        device.calls.clear()
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call("button", "press", {"entity_id": save.entity_id}, blocking=True)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(const.DOMAIN, "save_preset", targets, blocking=True)
        assert frames(device) == []
        save_frames = ["e5fe160001000005"] * 9 + ["e5fe1600004000c6"] * 5
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed",
            {"entity_id": save.entity_id, "confirmed": True}, blocking=True,
        )
        assert frames(device) == save_frames
        device.calls.clear()
        await hass.services.async_call(
            const.DOMAIN, "save_preset", {**targets, "confirmed": True}, blocking=True,
        )
        assert frames(device) == save_frames
        device.calls.clear()
        await hass.services.async_call(const.DOMAIN, "goto_preset", targets, blocking=True)
        assert frames(device) == ["e5fe1600004000c6"] * 12 + [FRAMES["r0"][0]] * 11
        device.calls.clear()
        await hass.services.async_call("button", "press", {"entity_id": light.entity_id}, blocking=True)
        assert frames(device) == ["e5fe160002000004"] + [FRAMES["r0"][0]] * 12


@pytest.mark.parametrize("issue", ["address", "confirmation", "layout", "proxy", "duplicate", "parent", "notify", "aux"])
def test_probe_rejects_unqualified_routes_without_io(issue):
    data = selection(ROEWA, "hs2")
    device = receiver("r1_aux", native=issue != "proxy")
    if issue == "address":
        device.client.address = "11:22:33:44:55:66"
    elif issue == "confirmation":
        data.pop(const.CONF_ROEWA_LEGACY_RECEIVER)
    elif issue == "layout":
        data[const.CONF_PROTOCOL_VARIANT] = "auto"
    elif issue == "duplicate":
        device.client.services.get_service(codec.SERVICE_UUID).characteristics.append(device.chars[codec.WRITE_UUID])
    elif issue == "parent":
        device.chars[codec.WRITE_UUID].service_handle = 999
    elif issue == "notify":
        device.chars[codec.STATUS_UUID].properties = ["indicate"]
    elif issue == "aux":
        device.client.services.get_service(app.AUX_SERVICE).characteristics.remove(device.chars[app.AUX_WRITE])
    with pytest.raises(BedNotConnectedError):
        verify_receiver(device.client, ADDRESS, data)
    assert device.calls == []
    device.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("bed,variant", [(FROLI, "four_axes"), (ROEWA, "hs2")])
async def test_aux_is_legacy_roewa_only_and_callbacks_expire_on_link_replacement(bed, variant):
    first, second = receiver("r1_aux"), receiver("r0")
    data = selection(bed, variant)
    verify_receiver(first.client, ADDRESS, data)
    assert not first.calls  # Setup probe checks roles without starting the session.
    with virtual_clock():
        coordinator, controller = await controller_for(first, data)
        main = (codec.STATUS_UUID, "notify", "")
        assert [call[1:] for call in first.calls] == ([
            (app.AUX_NOTIFY, "notify", ""), (app.AUX_WRITE, "command", "0102"), main,
        ] if bed == ROEWA else [main])
        rx = first.chars[codec.STATUS_UUID]
        callback = first.callbacks[codec.STATUS_UUID]
        callback(first.chars[app.AUX_NOTIFY], bytearray.fromhex("ff"))
        assert controller.protocol_diagnostics == {"revision": "R1"}
        callback(rx, bytearray.fromhex("5500060002000000"))
        assert controller.protocol_diagnostics["led"] == "5500060002000000"
        if bed == ROEWA:
            first.callbacks[app.AUX_NOTIFY](first.chars[app.AUX_NOTIFY], bytearray.fromhex("0103d8"))
            assert controller.protocol_diagnostics["aux"] == "0103d8"
            assert controller.protocol_diagnostics["auxiliary_range"] == -40
        coordinator.client = second.client
        coordinator.connection_generation += 1
        await controller.async_on_connect(session(coordinator, second.client))
        callback(rx, bytearray.fromhex("ff"))
        assert controller.protocol_diagnostics == {"revision": "R0"}


async def test_marker_in_another_service_does_not_select_r1():
    device = receiver("r1_aux")
    table = device.client.services
    marker = device.chars[codec.REVISION_SELECTOR_UUID]
    table.get_service(codec.SERVICE_UUID).characteristics.remove(marker)
    table.get_service(app.AUX_SERVICE).characteristics.append(marker)
    device.chars[codec.WRITE_UUID].properties.append("write-without-response")
    with virtual_clock():
        _, bed = await controller_for(device, selection())
        await bed.move_back_up()
    assert frames(device) == [FRAMES["r0"][1]] + [FRAMES["r0"][0]] * 12
    assert all(mode == "request" for _, _, mode, _ in device.calls if mode != "notify")


@pytest.mark.parametrize("change", ["backend", "bus", "services", "handle", "generation", "client"])
async def test_replacement_closes_both_native_retry_and_original_link_release(change):
    first, second = receiver(), receiver()
    with virtual_clock():
        coordinator, controller = await controller_for(first, selection())
        submitted = asyncio.Event()
        reply = asyncio.Event()

        async def busy(_message):
            submitted.set()
            await reply.wait()
            return BUSY

        first.reply.side_effect = busy
        move = asyncio.create_task(controller.hold_control("back_up", 400))
        await submitted.wait()
        if change == "backend":
            first.client._backend = second.client._backend
        elif change == "bus":
            first.client._backend._bus = second.client._backend._bus
        elif change == "services":
            first.client.services = second.client.services
        elif change == "handle":
            char = first.chars[codec.WRITE_UUID]
            first.client.services.characteristics[char.handle] = second.chars[codec.WRITE_UUID]
        elif change == "generation":
            coordinator.connection_generation += 1
        else:
            coordinator.client = second.client
            coordinator.connection_generation += 1
            await controller.async_on_connect(session(coordinator, second.client))
        reply.set()
        with pytest.raises((BedNotConnectedError, ConnectionError)):
            await move
    assert frames(first) == [FRAMES["r1"][1]]
    assert frames(second) == []


@pytest.mark.parametrize("end", ["terminal", "cancel", "expiry", "pre_admission_expiry"])
async def test_intent_releases_once_after_submission_and_never_after_queued_expiry(end):
    device = receiver()
    with virtual_clock():
        _, controller = await controller_for(device, selection())
        if end == "pre_admission_expiry":
            async with controller._ble_lock:
                await controller.hold_control("back_up", 45)
            assert not frames(device)
            return

        submitted = asyncio.Event()
        may_finish = asyncio.Event()

        async def write(message):
            if bytes(message.body[0]).hex() == FRAMES["r1"][1]:
                submitted.set()
                if end == "terminal":
                    return FAILED
                if end == "expiry":
                    await asyncio.sleep(0.23)
                else:
                    await may_finish.wait()
            return OK

        device.reply.side_effect = write
        move = asyncio.create_task(controller.hold_control("back_up", 45 if end == "expiry" else 400))
        await submitted.wait()
        if end == "cancel":
            move.cancel()
            may_finish.set()
        if end == "terminal":
            with pytest.raises(BleakError):
                await move
        elif end == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await move
        else:
            await move
        await controller.stop_all()
    assert frames(device) == [FRAMES["r1"][1]] + [FRAMES["r1"][0]] * 12


async def test_scheduler_early_stop_waits_for_exactly_one_same_link_release(
    hass, mock_coordinator_connected, mock_establish_connection,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    coordinator = AdjustableBedCoordinator(hass, entry)
    submitted = asyncio.Event()
    reply = asyncio.Event()

    async def write(message):
        if bytes(message.body[0]).hex() == FRAMES["r1"][1]:
            submitted.set()
            await reply.wait()
        return OK

    try:
        assert await coordinator.async_connect()
        device.reply.side_effect = write
        with virtual_clock():
            movement = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 1000), resource="motor:back",
            ))
            await submitted.wait()
            stop = coordinator.admit_stop_command()
            await asyncio.sleep(0)
            assert not stop.done()
            reply.set()
            await asyncio.gather(movement, stop, return_exceptions=True)
        assert stop.exception() is None
        mock_establish_connection.assert_awaited_once()
        assert mock_establish_connection.await_args.kwargs["use_services_cache"] is False
        assert frames(device) == [FRAMES["r1"][1]] + [FRAMES["r1"][0]] * 12
    finally:
        reply.set()
        await coordinator.async_shutdown()


def test_explicit_profiles_choose_layout_and_exact_receiver_independently(hass):
    choices = {option["value"] for option in get_bed_type_options()}
    assert {FROLI, ROEWA, "roewa"} <= choices
    for bed, variant in [(FROLI, "four_axes"), (ROEWA, "hs3")]:
        data = selection(bed, variant)
        profile = setup_profile_for(data)
        assert profile is not None
        assert profile.errors(data, FlowContext(hass)) == {}
        assert resolve_profile_id(data) == f"{bed}:{variant}"
        for field in (const.CONF_PROTOCOL_VARIANT, app.PROFILES[bed].receiver_key):
            assert profile.errors({key: value for key, value in data.items() if key != field}, FlowContext(hass)).keys() == {field}


@pytest.mark.parametrize("valid", (True, False))
async def test_manual_setup_requires_explicit_choices_and_read_only_native_probe(
    hass, enable_custom_integrations, monkeypatch, valid,
):
    from homeassistant.data_entry_flow import FlowResultType, InvalidData

    from custom_components.adjustable_bed import config_flow
    from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
    from tests.test_setup_routes import ADDRESS as SETUP_ADDRESS
    from tests.test_setup_routes import _typed

    device = receiver("r1_aux", native=valid)
    device.client.address = SETUP_ADDRESS
    evidence, advertised = _fresh_gate("hci0", -55)
    advertised.address = SETUP_ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, advertised)))
    connect = AsyncMock(return_value=device.client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    manager = hass.config_entries.flow

    result = await _typed(hass, ROEWA)
    assert result["step_id"] == "profile_questions"
    flow = result["flow_id"]
    result = await manager.async_configure(flow, {
        const.CONF_PROTOCOL_VARIANT: "hs3", const.CONF_ROEWA_LEGACY_RECEIVER: SETUP_ADDRESS,
    })
    result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    if valid:
        result = await manager.async_configure(flow, {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][const.CONF_ROEWA_LEGACY_RECEIVER] == SETUP_ADDRESS
        assert result["data"][const.CONF_MOTOR_COUNT] == 3
        assert result["result"].data[const.CONF_PROFILE_ID] == f"{ROEWA}:hs3"
    else:
        assert result["description_placeholders"]["capabilities"]
        with pytest.raises(InvalidData):
            await manager.async_configure(flow, {"action": "finish"})
        manager.async_abort(flow)
    assert connect.await_args.kwargs["use_services_cache"] is False
    assert device.calls == []
    device.client.read_gatt_char.assert_not_awaited()
    device.client.pair.assert_not_awaited()


async def test_expired_lease_releases_a_refreshed_intent_at_the_same_cadence():
    wire = await leased_hold(
        "froli_remote", lambda ctrl: ctrl.hold_control("back_up", 90),
        end_after_s=0.21, end="expire",
    )
    assert [item.at_ms for item in wire.held] == [0, 90, 180]
    assert [item.data.hex() for item in wire.held] == [FRAMES["r0"][1]] * 3
    assert [item.at_ms for item in wire.after] == list(range(210, 1111, 90))
    assert [item.data.hex() for item in wire.after] == [FRAMES["r0"][0]] * 11


async def test_aux_busy_retry_cannot_start_a_replacement_session():
    device = receiver("r1_aux")
    role = device.chars[app.AUX_WRITE]

    async def busy(message):
        assert message.path == role.obj[0]
        device.client._backend._bus = None
        return BUSY

    device.reply.side_effect = busy
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await controller_for(device, selection(ROEWA, "hs3"))
    assert [call[1:] for call in device.calls] == [
        (app.AUX_NOTIFY, "notify", ""), (app.AUX_WRITE, "command", "0102"),
    ]


class _PendingWriteBus:
    """Keep the remote method pending even if the installed D-Bus waiter is cancelled."""

    call = MessageBus.call
    _reply_handler = MessageBus._reply_handler

    def __init__(self, device, *, delayed_frame, latency, terminal):
        self._loop = asyncio.get_running_loop()
        self.device = device
        self.delayed_frame = delayed_frame
        self.latency = latency
        self.terminal = terminal
        self.pending = False
        self.started = asyncio.Event()
        self.settled = asyncio.Event()
        self.serial = 0

    def _call(self, msg, callback):
        loop = asyncio.get_running_loop()
        self.serial += 1
        msg.serial = self.serial
        assert msg.member == "WriteValue" and msg.interface == "org.bluez.GattCharacteristic1"
        assert msg.path == self.device.chars[codec.WRITE_UUID].obj[0]
        frame = bytes(msg.body[0]).hex()
        self.device.calls.append((loop.time(), codec.WRITE_UUID, msg.body[1]["type"].value, frame))
        if self.pending:
            callback(Message.new_error(msg, "org.bluez.Error.InProgress", "Another write is pending"), None)
        elif frame == self.delayed_frame and not self.started.is_set():
            self.pending = True
            self.started.set()
            if self.latency is not None:
                def finish():
                    self.pending = False
                    match self.terminal:
                        case "success":
                            callback(Message.new_method_return(msg), None)
                        case "rejected":
                            callback(Message.new_error(msg, "org.bluez.Error.Failed", "Write rejected"), None)
                        case "busy":
                            callback(Message.new_error(msg, "org.bluez.Error.InProgress", "Pending elsewhere"), None)
                        case "no_reply":
                            callback(Message.new_error(msg, "org.freedesktop.DBus.Error.NoReply", "Reply vanished"), None)
                        case "bus_lost":
                            callback(None, BrokenPipeError("D-Bus disconnected"))
                        case "malformed":
                            callback(None, None)
                    self.settled.set()

                loop.call_later(self.latency, finish)
        else:
            callback(Message.new_method_return(msg), None)


@pytest.mark.parametrize("route,mode", [("r0", "command"), ("r1", "request")])
@pytest.mark.parametrize("terminal", ["success", "rejected", "busy"])
async def test_stop_waits_for_delayed_native_write_reply(
    hass, mock_coordinator_connected, mock_establish_connection, route, mode, terminal,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver(route)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    coordinator = AdjustableBedCoordinator(hass, entry)
    move_frame, neutral = FRAMES[route][1], FRAMES[route][0]
    try:
        assert await coordinator.async_connect()
        with virtual_clock():
            bus = _PendingWriteBus(device, delayed_frame=move_frame, latency=0.23, terminal=terminal)
            device.client._backend._bus = bus
            # Qualify the test bus as the original transport.
            controller = coordinator.controller
            assert isinstance(controller, LegacyRemoteController)
            await controller.async_on_connect(session(coordinator, device.client))
            start = asyncio.get_running_loop().time()
            movement = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 1000), resource="motor:back",
            ))
            await bus.started.wait()
            stop = coordinator.admit_stop_command()
            await asyncio.sleep(0.2)
            during_reply_wait = (bus.pending, frames(device), stop.done())
            motion_result, stop_result = await asyncio.gather(movement, stop, return_exceptions=True)
            await bus.settled.wait()
        assert during_reply_wait == (True, [move_frame], False)
        assert stop_result is None
        if terminal == "rejected":
            assert isinstance(motion_result, BleakError)
        expected = [] if terminal == "busy" else [neutral] * 12
        assert frames(device) == [move_frame, *expected]
        writes = [(round((time - start) * 1000), form) for time, _, form, _ in device.calls if form != "notify"]
        assert writes == [(0, mode), *[(230 + i * 90, mode) for i in range(len(expected))]]
        mock_establish_connection.assert_awaited_once()
        device.client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("route,mode", [("r0", "command"), ("r1", "request")])
@pytest.mark.parametrize("fault,latency,failed_frame", [
    ("success", None, "motion"),
    ("success", 1.23, "motion"),
    ("no_reply", 0.23, "motion"),
    ("malformed", 0.23, "motion"),
    ("bus_lost", 0.23, "motion"),
    ("success", None, "neutral"),
])
async def test_unconfirmed_native_write_retires_link_and_fails_stop(
    hass, mock_coordinator_connected, mock_establish_connection, route, mode, fault, latency, failed_frame,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    device = receiver(route)
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = device.client
    coordinator = AdjustableBedCoordinator(hass, entry)
    move_frame, neutral = FRAMES[route][1], FRAMES[route][0]
    try:
        assert await coordinator.async_connect()
        with virtual_clock():
            bus = _PendingWriteBus(
                device, delayed_frame=move_frame if failed_frame == "motion" else neutral,
                latency=latency, terminal=fault,
            )
            device.client._backend._bus = bus
            controller = coordinator.controller
            assert isinstance(controller, LegacyRemoteController)
            await controller.async_on_connect(session(coordinator, device.client))
            loop = asyncio.get_running_loop()
            movement = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("back_up", 45), resource="motor:back",
            ))
            await bus.started.wait()
            submitted_at = loop.time()
            stop = coordinator.admit_stop_command()
            _, stop_result = await asyncio.gather(movement, stop, return_exceptions=True)
            assert isinstance(stop_result, BedNotConnectedError)
            assert stop_result.translation_key == "okin_legacy_write_unconfirmed"
            expected_elapsed = 1.0 if fault == "success" else latency
            # Then the release tries on for as long as a normal one takes, plus one answer.
            assert expected_elapsed <= loop.time() - submitted_at < expected_elapsed + 2.2
            assert controller.requires_connection_reset
            assert controller.protocol_diagnostics == {}
            with pytest.raises(BedNotConnectedError) as late_move:
                await controller.hold_control("back_up", 90)
            assert late_move.value.translation_key == "okin_legacy_write_unconfirmed"
            late_at = len([None for _, _, form, _ in device.calls if form != "notify"])
            with pytest.raises(BedNotConnectedError) as late_stop:
                await coordinator.async_stop_command()
            assert late_stop.value.translation_key == "okin_legacy_write_unconfirmed"
            if latency is not None:
                await bus.settled.wait()
        sent = [(form, frame) for _, _, form, frame in device.calls if form != "notify"]
        assert sent[0] == (mode, move_frame)
        # The release goes out on the same link, and again with the later Stop.
        assert set(sent[1:late_at]) == set(sent[late_at:]) == {(mode, neutral)}
        mock_establish_connection.assert_awaited_once()
        device.client.write_gatt_char.assert_not_called()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("route", ["r0", "r1"])
async def test_late_native_success_ends_motion_even_without_a_stop_request(route):
    device = receiver(route)
    move, neutral = FRAMES[route][1], FRAMES[route][0]
    with virtual_clock():
        bus = _PendingWriteBus(device, delayed_frame=move, latency=0.23, terminal="success")
        device.client._backend._bus = bus
        _, controller = await controller_for(device, selection())
        start = asyncio.get_running_loop().time()
        await controller.hold_control("back_up", 1000)
        assert bus.settled.is_set()
    assert frames(device) == [move] + [neutral] * 12
    assert [round((time - start) * 1000) for time, _, mode, _ in device.calls if mode != "notify"] == [
        0, *range(230, 1310, 90),
    ]


@pytest.mark.parametrize("route,bed,variant", [("r0", FROLI, "four_axes"), ("r1", ROEWA, "hs2")])
@pytest.mark.parametrize("stop_at", ["in_flight", "retired", "replacement"])
async def test_registered_stop_paths_report_unconfirmed_motion_after_disconnect(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
    route, bed, variant, stop_at,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={**selection(bed, variant), const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_RELEASE},
    )
    entry.add_to_hass(hass)
    device, replacement = receiver(route), receiver(route)
    move_frame, neutral = FRAMES[route][1 if bed == FROLI else 3], FRAMES[route][0]
    bus = _PendingWriteBus(device, delayed_frame=move_frame, latency=None, terminal="success")
    device.client._backend._bus = bus
    mock_establish_connection.side_effect = [device.client, replacement.client]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    cover = next(
        entity for entity in er.async_get(hass).entities.values()
        if entity.config_entry_id == entry.entry_id and entity.unique_id == f"{ADDRESS}_back"
    )

    async def stop_bed():
        await hass.services.async_call(
            const.DOMAIN, "stop_all", {"device_id": cover.device_id}, blocking=True,
        )

    async def stop_motor():
        await hass.services.async_call("cover", "stop_cover", {"entity_id": cover.entity_id}, blocking=True)

    async def move():
        await coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("back_up", 90), resource="motor:back",
        )

    try:
        with virtual_clock():
            loop = asyncio.get_running_loop()
            start = loop.time()
            movement = asyncio.create_task(move())
            await bus.started.wait()
            await asyncio.sleep(0.4)
            assert bus.pending and not movement.done()
            device.client.is_connected = False
            coordinator._on_disconnect(device.client)
            assert coordinator.controller is None
            if stop_at == "in_flight":
                results = await asyncio.gather(movement, stop_bed(), stop_motor(), return_exceptions=True)
            else:
                results = await asyncio.gather(movement, return_exceptions=True)
                if stop_at == "replacement":
                    assert await coordinator.async_connect()
                    assert coordinator.client is replacement.client
                results.extend(await asyncio.gather(stop_bed(), stop_motor(), return_exceptions=True))
            assert loop.time() - start == pytest.approx(1.0)
            assert frames(device) == [move_frame]
            assert not frames(replacement)
            expected_connects = 2 if stop_at == "replacement" else 1
            assert mock_establish_connection.await_count == expected_connects

            assert [getattr(error, "translation_key", None) for error in results] == [
                "okin_legacy_write_unconfirmed",
                "okin_legacy_write_unconfirmed",
                "okin_legacy_write_unconfirmed",
            ]

            # A new user movement can still reconnect and establish a successful release.
            await move()
            assert frames(replacement) == [move_frame] + [neutral] * 12
            replacement.client.is_connected = False
            coordinator._on_disconnect(replacement.client)
            await stop_bed()
            await stop_motor()
            assert frames(replacement) == [move_frame] + [neutral] * 12
            assert mock_establish_connection.await_count == 2
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
