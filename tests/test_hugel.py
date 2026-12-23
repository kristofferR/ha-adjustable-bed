"""Offline proof of the selected Hugel profile and native BlueZ lifecycle."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak import BleakClient
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast import Message, MessageType
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.keeson import hugel
from custom_components.adjustable_bed.beds.keeson.hugel_status import MassageStatusAssembler
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.card import CARD_LIGHTING
from custom_components.adjustable_bed.codec import keeson
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import hugel as app
from custom_components.adjustable_bed.profiles.keeson_qualified import HUGEL_RECEIVER
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    massage_intensity,
)
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, gatt
from tests.test_langjue import register_bed_device
from tests.test_soflier import _advertise

_VECTORS = json.loads((Path(__file__).parent / "fixtures/hugel/vectors.json").read_text())
_ORDINARY = {row["id"]: bytes.fromhex(row["expected_bytes"]) for row in _VECTORS["test_vectors"]}
CONFIRM = _ORDINARY["startup-confirmation"]
MOVE = _ORDINARY["head-up"]
STOP = _ORDINARY["stop"]
STATUS = bytes.fromhex(_VECTORS["notification_vectors"][0]["chunks"][0])
OTHER_ADDRESS = "AA:BB:CC:DD:EE:01"


def test_all_signed_frames_use_keeson_e6_or_its_checksum():
    vectors = [*_VECTORS["test_vectors"], *_VECTORS["conditional_vectors"]]
    assert len(vectors) == 25
    for row in vectors:
        prefix = bytes.fromhex(row["prefix_hex"])
        actual = (
            keeson.checked(prefix)
            if row["id"] == "startup-confirmation"
            else keeson.frame(int.from_bytes(prefix[3:7], "little"), header=0xE6, side=prefix[7])
        )
        assert actual.hex() == row["expected_bytes"], row["id"]
    assert app.CONFIRMATION == CONFIRM
    assert {app.encode(action) for action in app.Action} == {
        value for name, value in _ORDINARY.items() if name != "startup-confirmation"
    }


@pytest.mark.parametrize("row", _VECTORS["notification_vectors"], ids=lambda row: row["id"])
def test_signed_notification_fixtures(row):
    parser = MassageStatusAssembler()
    for fragment in row["chunks"][:-1]:
        assert parser.receive(bytes.fromhex(fragment)) is None
    status = parser.receive(bytes.fromhex(row["chunks"][-1]))
    assert status is not None
    assert {
        **asdict(status),
        "total_strength": status.total_strength,
        "timer_active": int(status.timer_mode != 0),
    } == row["expected"]
    assert status.timer_minutes == 20


def test_status_rejects_partial_updates_and_keeps_mode_four_unknown():
    parser = MassageStatusAssembler()
    assert parser.receive(STATUS[:20]) is None
    assert parser.receive(STATUS[:21]) is None
    assert parser.receive(STATUS[:18]) is None
    assert parser.receive(STATUS[19:]) is None
    assert parser.receive(STATUS[18:]) is None  # The eligible short tail consumed the prefix.
    assert parser.receive(STATUS[:19]) is None
    assert parser.receive(b"\xed\x80\x03") is None
    status = parser.receive(b"\x04\x00\x03")
    assert status is not None and status.timer_mode == 4 and status.timer_minutes is None
    clamped = parser.receive(bytes.fromhex("f4fe160000000000000000a509000000000000b70005"))
    assert clamped is not None
    assert (clamped.timer_mode, clamped.wave) == (0, 0)
    assert (clamped.head_strength, clamped.foot_strength, clamped.total_strength) == (3, 5, 5)


def _bluez_client(client, *, address=ADDRESS):
    client.address = address
    client.services = gatt("p1")
    writer = client.services[0].characteristics[0]
    writer.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002", {})
    client.start_notify = AsyncMock()
    client._backend = Mock(spec=BleakClientBlueZDBus)
    bus = client._backend._bus = SimpleNamespace(
        call=AsyncMock(return_value=Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)),
    )
    return writer, client.services[1].characteristics[0], bus


def _writes(bus):
    return [call.args[0].body[0] for call in bus.call.await_args_list]


async def _reconnect_with_new_bluez(target, establish):
    replacement = Mock(spec=BleakClient, is_connected=True)
    _writer, _notify, bus = _bluez_client(replacement)
    establish.side_effect = None
    establish.return_value = replacement
    assert await target.async_connect()
    assert target.client is replacement
    assert _writes(bus) == [CONFIRM] * 5
    bus.call.reset_mock()
    return bus


@pytest.fixture
def runtime(hass, monkeypatch, mock_coordinator_connected, mock_bleak_client,
            mock_async_ble_device_from_address):
    _advertise(monkeypatch, "Receiver", raw_available=False)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_HUGEL,
            const.CONF_HUGEL_CONFIRMED_ADDRESS: ADDRESS,
            const.CONF_MOTOR_COUNT: 3,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    writer, notify, bus = _bluez_client(mock_bleak_client)
    return AdjustableBedCoordinator(hass, entry), mock_bleak_client, writer, notify, bus


def test_shared_name_and_ffe_services_never_select_hugel(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Hugel / Motion Plus"
    info.service_uuids = [keeson.JALON_WRITE_SERVICE, keeson.JALON_NOTIFY_SERVICE]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != const.BED_TYPE_HUGEL
    assert const.BED_TYPE_HUGEL not in (result.ambiguous_types or ())


async def test_setup_binds_confirmation_and_requires_positive_probe(
    hass, enable_custom_integrations, monkeypatch,
):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    progress = AsyncMock(return_value={"type": "progress"})
    create = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "async_step_setup_progress", progress)
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Hugel / Motion Plus"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    rejected = await flow.async_step_profile_questions({const.CONF_HUGEL_CONFIRMED_ADDRESS: OTHER_ADDRESS})
    assert rejected["errors"] == {const.CONF_HUGEL_CONFIRMED_ADDRESS: "hugel_address_confirmation"}
    progress.assert_not_awaited()

    result = await flow.async_step_profile_questions({const.CONF_HUGEL_CONFIRMED_ADDRESS: ADDRESS.lower()})
    await finish_new_bed(flow, result)
    progress.assert_awaited_once()
    assert HUGEL_RECEIVER.is_confirmed(flow._pending_entry, ADDRESS)
    assert flow._pending_entry[const.CONF_MOTOR_COUNT] == 3
    assert flow._pending_entry[const.CONF_HAS_MASSAGE] is True

    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_hugel_receiver"
    assert (await flow.async_step_retry_hugel_receiver({"action": "finish"}))["type"] == "form"
    create.assert_not_awaited()

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(
            connected=True, writable_count=1, qualified_keeson_receiver_valid=True,
        ),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "verify_connection"
    assert (await flow.async_step_verify_connection({}))["type"] == "create_entry"


async def test_setup_probe_is_fresh_and_sends_no_frames(runtime, hass, monkeypatch):
    _target, client, _writer, _notify, bus = runtime
    freshness, device = _fresh_gate("hci0", -90)
    device.address = ADDRESS
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    establish = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    report = await flow._probe_capabilities(
        ADDRESS, const.ADAPTER_AUTO, const.BED_TYPE_HUGEL, None, qualified_keeson_confirmed=True,
    )
    assert report.qualified_keeson_receiver_valid is True
    assert establish.await_args.kwargs["use_services_cache"] is False
    bus.call.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.disconnect.assert_awaited()


@pytest.mark.parametrize("defect", ["wrong-parent", "duplicate", "no-response", "no-notify", "backend", "peer"])
def test_exact_role_admission(runtime, defect):
    _target, client, writer, notify, _bus = runtime
    if defect == "wrong-parent":
        client.services[0].uuid = keeson.JALON_NOTIFY_SERVICE
    elif defect == "duplicate":
        client.services[0].characteristics.append(writer)
    elif defect == "no-response":
        writer.properties = ["write-without-response"]
    elif defect == "no-notify":
        notify.properties = ["read"]
    elif defect == "backend":
        client._backend = Mock()
    else:
        client.address = OTHER_ADDRESS
    with pytest.raises((BleakError, BedNotConnectedError)):
        HUGEL_RECEIVER.resolve_roles(client, ADDRESS)


async def test_session_confirmation_and_finite_control_cadence(runtime):
    target, client, writer, notify, bus = runtime
    writer.properties = ["write", "write-without-response"]
    notify.properties = ["indicate"]
    events = []

    async def subscribe(*args):
        events.append(("subscribe", asyncio.get_running_loop().time()))

    async def reply(message):
        assert message.path == writer.obj[0]
        assert message.body[1]["type"].value == "request"
        events.append((message.body[0], asyncio.get_running_loop().time()))
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    client.start_notify.side_effect = subscribe
    bus.call.side_effect = reply
    with virtual_clock():
        assert await target.async_connect()
        assert isinstance(target.controller, hugel.HugelController)
        assert events[0][0] == "subscribe"
        assert [event[0] for event in events[1:]] == [CONFIRM] * 5
        assert [time - events[1][1] for _, time in events[1:]] == pytest.approx([0, 1, 2, 3, 4])
        assert client.start_notify.await_args.args[0] is notify
        start = asyncio.get_running_loop().time()
        await target.async_execute_controller_command(lambda c: c.hold_control("back_up", 1050))
        assert [event[0] for event in events[6:]] == [MOVE, MOVE, MOVE, STOP]
        assert [time - start for _, time in events[6:]] == pytest.approx([.3, .6, .9, 1.15])
        await target.async_execute_controller_command(lambda c: c.preset_memory(4))
        assert [event[0] for event in events[-2:]] == [_ORDINARY["memory-d"], STOP]
        await target.async_execute_controller_command(lambda c: c.massage_mode_step())
        assert events[-1][0] == _ORDINARY["massage-timer-switch"]
    target._cancel_disconnect_timer()


async def test_esphome_save_requires_confirmation_and_holds_slot(runtime, monkeypatch):
    target, client, writer, _notify, _bus = runtime
    client._backend = Mock(
        spec=ESPHomeClient, address=ADDRESS, _address_as_int=int(ADDRESS.replace(":", ""), 16),
        _source="AA:BB:CC:DD:EE:02", _client=object(),
    )
    monkeypatch.setattr(
        target, "_async_refresh_proxy_gatt_client", AsyncMock(),
    )
    with virtual_clock() as clock:
        assert await target.async_connect()
        assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [CONFIRM] * 5
        client.write_gatt_char.reset_mock()
        controller = target.controller
        assert isinstance(controller, hugel.HugelController)
        save = next(spec for spec in controller.controller_button_specs if spec.key == "program_memory_4")
        assert save.enforce_confirmation and save.hold is None
        with pytest.raises(ServiceValidationError):
            await controller.program_memory(4)
        client.write_gatt_char.assert_not_awaited()
        start = clock.time()
        await target.async_execute_controller_command(save.press_fn)
        writes = client.write_gatt_char.await_args_list
        assert clock.time() - start == pytest.approx(5.3)
        assert [call.args[1] for call in writes] == [_ORDINARY["memory-d"]] * 17 + [STOP]
        assert all(call.args[0] is writer and call.kwargs == {"response": True} for call in writes)
    target._cancel_disconnect_timer()


async def test_release_and_stop_go_out_after_an_unanswered_proxy_write(runtime, monkeypatch):
    target, client, _writer, _notify, _bus = runtime
    client._backend = Mock(
        spec=ESPHomeClient, address=ADDRESS, _address_as_int=int(ADDRESS.replace(":", ""), 16),
        _source="AA:BB:CC:DD:EE:02", _client=object(),
    )
    monkeypatch.setattr(target, "_async_refresh_proxy_gatt_client", AsyncMock())
    frames = []

    async def silent_key(_char, frame, *, response):
        frames.append(frame)
        if frame == MOVE:
            await asyncio.Event().wait()

    with virtual_clock():
        assert await target.async_connect()
        client.write_gatt_char.side_effect = silent_key
        with pytest.raises(BedNotConnectedError):
            await target.async_execute_controller_command(lambda c: c.hold_control("back_up", 1050))
        assert frames == [MOVE, STOP]
        for sent in ([MOVE, STOP, STOP], [MOVE, STOP, STOP, STOP]):
            with pytest.raises(BedNotConnectedError) as unconfirmed:
                await target.async_stop_command()
            assert unconfirmed.value.translation_key == "bed_stop_unconfirmed"
            assert frames == sent
        target.cancel_command.clear()
        with pytest.raises(BedNotConnectedError):
            await target.controller.hold_control("back_up", 1050)
        assert frames == sent
    target._cancel_disconnect_timer()


async def test_under_bed_light_button_uses_admitted_writer_and_release(runtime):
    target, _client, writer, _notify, bus = runtime
    events = []

    async def reply(message):
        assert message.path == writer.obj[0]
        assert message.body[1]["type"].value == "request"
        events.append((message.body[0], asyncio.get_running_loop().time()))
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    bus.call.side_effect = reply
    with virtual_clock():
        assert await target.async_connect()
        assert [frame for frame, _ in events] == [CONFIRM] * 5
        spec = next(
            spec for spec in target.controller.controller_button_specs
            if spec.key == "hugel_under_bed_light"
        )
        assert spec.card == CARD_LIGHTING
        assert spec.hold is None
        start = asyncio.get_running_loop().time()
        await ControllerActionButton(target, spec).async_press()
        assert [frame for frame, _ in events[5:]] == [_ORDINARY["light"], STOP]
        assert [time - start for _, time in events[5:]] == pytest.approx([.3, .55])
    target._cancel_disconnect_timer()


async def test_notify_retry_and_status_are_bound_to_subscription(runtime):
    target, client, _writer, notify, bus = runtime
    callbacks = []

    async def subscribe(characteristic, callback):
        callbacks.append(callback)
        if len(callbacks) == 1:
            callback(characteristic, bytearray(STATUS[:19]))
            raise BleakError("subscription rejected")

    client.start_notify.side_effect = subscribe
    with virtual_clock():
        assert await target.async_connect()
    assert len(callbacks) == 2 and _writes(bus) == [CONFIRM] * 5
    controller = target.controller
    callbacks[0](notify, bytearray(STATUS))
    callbacks[1](Mock(uuid=notify.uuid), bytearray(STATUS))
    callbacks[1](notify, bytearray(STATUS[19:]))
    assert controller.protocol_diagnostics == {}
    keys = (MASSAGE_TIMER_MINUTES, MASSAGE_PATTERN, massage_intensity("head"), MASSAGE_ACTIVE)
    assert [target.controller_state.get(key) for key in keys] == [None, None, None, None]

    callbacks[1](notify, bytearray(STATUS))
    assert controller.protocol_diagnostics["timer_mode"] == 2
    assert [target.controller_state.get(key) for key in keys] == [20, 3, 2, True]

    report = bytearray(STATUS)
    report[11:13] = b"\x00\x00"
    callbacks[1](notify, report)
    assert [target.controller_state.get(key) for key in keys] == [20, 3, 0, False]

    report[12] = 1
    report[19] = 0
    callbacks[1](notify, report)
    assert [target.controller_state.get(key) for key in keys] == [0, 3, 0, True]

    await controller.stop_notify()
    callbacks[1](notify, bytearray(STATUS))
    assert controller.protocol_diagnostics == {}
    assert [target.controller_state.get(key) for key in keys] == [None, None, None, None]
    target._cancel_disconnect_timer()


async def test_short_gesture_can_end_before_first_refresh(runtime):
    target, _client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        await target.async_execute_controller_command(lambda c: c.hold_control("neck_down", 200))
        assert _writes(bus) == [STOP]
    target._cancel_disconnect_timer()


@pytest.mark.parametrize(("reply_delay", "drop_after_release"), [(0.03, False), (0.22, False), (0.03, True)])
async def test_stop_waits_for_correlated_write_and_honors_release_delay(
    runtime, registered_bed, monkeypatch, reply_delay, drop_after_release,
):
    target, client, _writer, notify, bus = runtime
    if drop_after_release:
        finish = target._async_finish_controller_operation
        monkeypatch.setattr(target, "_auto_reconnect_enabled", lambda: False)

        async def finish_then_disconnect(**kwargs):
            if _writes(bus) == [MOVE, STOP] and client.is_connected:
                client.is_connected = False
                target._on_disconnect(client)
            await finish(**kwargs)

        monkeypatch.setattr(target, "_async_finish_controller_operation", finish_then_disconnect)
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        submitted = asyncio.Event()
        ack = asyncio.Event()
        requests = []

        async def reply(message):
            requests.append((message.body[0], asyncio.get_running_loop().time()))
            if message.body[0] == MOVE:
                submitted.set()
                await ack.wait()
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

        bus.call.side_effect = reply
        move = asyncio.create_task(registered_bed("hold_control", control="back_up", duration=1.6))
        await submitted.wait()
        stopped = asyncio.get_running_loop().time()
        stop = asyncio.create_task(registered_bed("stop_all"))
        await asyncio.sleep(reply_delay)
        client.start_notify.await_args.args[1](notify, bytearray(STATUS))
        assert target.controller.protocol_diagnostics["timer_mode"] == 2
        assert _writes(bus) == [MOVE]
        ack.set()
        await move
        await stop
        assert _writes(bus) == [MOVE, STOP]
        assert requests[-1][1] - stopped == pytest.approx(max(.1, reply_delay))
        if drop_after_release:
            assert target.client is None
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("end", ["stop", "task_cancel"])
async def test_bluez_backpressure_cannot_retry_after_hold_ends(runtime, end):
    target, _client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        submitted = asyncio.Event()
        rejection = asyncio.Event()

        async def reply(message):
            if message.body[0] == MOVE:
                submitted.set()
                await rejection.wait()
                return Message(
                    message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS,
                )
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

        bus.call.side_effect = reply
        if end == "stop":
            move = asyncio.create_task(
                target.async_execute_controller_command(lambda c: c.hold_control("back_up", 1600)),
            )
            await submitted.wait()
            stop = target.admit_stop_command()
            rejection.set()
            await move
            await stop
        else:
            move = asyncio.create_task(target.controller.hold_control("back_up", 1600))
            await submitted.wait()
            move.cancel()
            rejection.set()
            with pytest.raises(asyncio.CancelledError):
                await move
        assert _writes(bus) == [MOVE, STOP]
    target._cancel_disconnect_timer()


async def test_uncorrelated_timeout_retires_link_without_writing_stop(runtime):
    target, client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        submitted = asyncio.Event()

        async def no_reply(message):
            submitted.set()
            await asyncio.Event().wait()

        bus.call.side_effect = no_reply
        move = asyncio.create_task(
            target.async_execute_controller_command(lambda c: c.hold_control("back_up", 1600)),
        )
        await submitted.wait()
        stop = target.admit_stop_command()
        with pytest.raises(HomeAssistantError):
            await move
        with pytest.raises(HomeAssistantError):
            await stop
        assert _writes(bus) == [MOVE]
        client.disconnect.assert_awaited()
        with pytest.raises(BedNotConnectedError):
            await target.controller.stop_all()
    target._cancel_disconnect_timer()


async def test_release_and_old_notify_cannot_cross_replaced_link(runtime):
    target, client, _writer, notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        callback = client.start_notify.await_args.args[1]
        callback(notify, bytearray(STATUS[:19]))
        replacement = Mock(is_connected=True)
        _writer, _new_notify, replacement_bus = _bluez_client(replacement)

        async def replace_during_release_delay():
            await asyncio.sleep(.49)  # An ordinary press ends at .45, release is due at .55.
            target._client = replacement
            target._position_connection_generation += 1

        swap = asyncio.create_task(replace_during_release_delay())
        with pytest.raises(BedNotConnectedError):
            await target.async_execute_controller_command(lambda c: c.move_back_up())
        await swap
        callback(notify, bytearray(STATUS[19:]))
        assert target.controller.protocol_diagnostics == {}
        assert _writes(bus) == [MOVE]
        assert _writes(replacement_bus) == []
    target._cancel_disconnect_timer()


@pytest.fixture
async def registered_bed(hass, runtime):
    target, *_ = runtime
    await async_register_services(hass)
    device_id = register_bed_device(hass, target, target.address)

    async def call(service, **data):
        await hass.services.async_call(
            const.DOMAIN, service, {"device_id": device_id, **data}, blocking=True,
        )

    return call


async def test_registered_dashboard_hold_renews_to_the_profile_ceiling(runtime, registered_bed):
    target, _client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        events = []

        async def reply(message):
            events.append((asyncio.get_running_loop().time(), message.body[0]))
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

        bus.call.side_effect = reply
        with pytest.raises(ServiceValidationError) as explicit_error:
            await registered_bed("hold_control", control="back_up", duration=5.001)
        assert explicit_error.value.translation_key == "hugel_hold_duration"
        assert not events

        data = {"control": "back_up", "duration": .75, "hold_owner": "card", "hold_generation": 1}
        started = asyncio.get_running_loop().time()
        hold = asyncio.create_task(registered_bed("hold_control", **data))
        for _ in range(11):
            await asyncio.sleep(.45)
            await registered_bed("hold_control", **data)
        await hold
        assert [frame for _, frame in events] == [MOVE] * 16 + [STOP]
        assert [at - started for at, _ in events] == pytest.approx(
            [.3 * tick for tick in range(1, 17)] + [5.1],
        )
        with pytest.raises(ServiceValidationError) as renewal_error:
            await registered_bed("hold_control", **data)
        assert renewal_error.value.translation_key == "hold_ended"
        assert len(events) == 17
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("replaced", [False, True])
async def test_registered_stop_reports_retired_movement(
    runtime, registered_bed, monkeypatch, mock_establish_connection, replaced,
):
    target, client, _writer, _notify, bus = runtime
    monkeypatch.setattr(target, "_auto_reconnect_enabled", lambda: False)
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()

        async def disconnect():
            client.is_connected = False
            target._on_disconnect(client)

        async def no_reply(message):
            await asyncio.Event().wait()

        client.disconnect.side_effect = disconnect
        bus.call.side_effect = no_reply
        with pytest.raises(HomeAssistantError):
            await registered_bed("hold_control", control="back_up", duration=1)
        assert target.client is None
        assert _writes(bus) == [MOVE]
        replacement_bus = (
            await _reconnect_with_new_bluez(target, mock_establish_connection) if replaced else None
        )
        with pytest.raises(HomeAssistantError) as error:
            await registered_bed("stop_all")
        assert error.value.translation_key == "bed_stop_unconfirmed"
        assert _writes(bus) == [MOVE]
        if replacement_bus is not None:
            replacement_bus.call.assert_not_awaited()
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("replaced", [False, True])
async def test_registered_stop_cannot_follow_the_link_during_settlement(
    runtime, registered_bed, monkeypatch, mock_establish_connection, replaced,
):
    target, client, _writer, _notify, bus = runtime
    monkeypatch.setattr(target, "_auto_reconnect_enabled", lambda: False)
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        submitted = asyncio.Event()
        ack = asyncio.Event()

        async def reply(message):
            if message.body[0] == MOVE:
                submitted.set()
                await ack.wait()
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

        bus.call.side_effect = reply
        move = asyncio.create_task(registered_bed("hold_control", control="back_up", duration=1.6))
        await submitted.wait()
        epoch = target.command_scheduler.stop_epoch
        stop = asyncio.create_task(registered_bed("stop_all"))
        await asyncio.sleep(.03)
        assert target.command_scheduler.stop_epoch > epoch
        assert _writes(bus) == [MOVE]

        client.is_connected = False
        target._on_disconnect(client)
        ack.set()
        replacement_bus = (
            await _reconnect_with_new_bluez(target, mock_establish_connection) if replaced else None
        )
        with pytest.raises(HomeAssistantError):
            await move
        with pytest.raises(HomeAssistantError) as error:
            await stop
        assert error.value.translation_key == "bed_stop_unconfirmed"
        assert _writes(bus) == [MOVE]
        if replacement_bus is not None:
            replacement_bus.call.assert_not_awaited()
    target._cancel_disconnect_timer()


async def test_registered_idle_stop_confirms_on_the_live_link(runtime, registered_bed):
    target, _client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        await registered_bed("stop_all")
        assert _writes(bus) == [STOP]
    target._cancel_disconnect_timer()


async def test_registered_standalone_stop_timeout_is_translated(runtime, registered_bed):
    target, _client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()

        async def no_reply(message):
            await asyncio.Event().wait()

        bus.call.side_effect = no_reply
        with pytest.raises(HomeAssistantError) as error:
            await registered_bed("stop_all")
        assert error.value.translation_key == "bed_stop_unconfirmed"
        assert _writes(bus) == [STOP]
    target._cancel_disconnect_timer()


async def _card_trace(hass, target, press_ms):
    device_id = register_bed_device(hass, target, target.address)
    cover = next(
        entity for entity in _cover_entities_for(hass, target)
        if entity.entity_description.key == "back"
    )
    driver = Path(__file__).parents[1] / "custom_components/adjustable_bed/frontend/src/fixtures/hugel-card-driver.ts"
    attributes = cover.capability_attributes | cover.extra_state_attributes
    result = await asyncio.to_thread(
        subprocess.run, ["bun", str(driver), json.dumps(attributes), device_id, str(press_ms)],
        cwd=driver.parents[2], capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.splitlines()[-1])


@pytest.mark.skipif(shutil.which("bun") is None, reason="Cross-runtime card test requires Bun")
async def test_card_key_renews_registered_hold_until_keyup(hass, runtime, registered_bed):
    target, _client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
    calls = await _card_trace(hass, target, 1300)
    bus.call.reset_mock()
    frames = []

    async def reply(message):
        frames.append((asyncio.get_running_loop().time(), message.body[0]))
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    bus.call.side_effect = reply
    with virtual_clock():
        started = asyncio.get_running_loop().time()

        async def dispatch(call):
            await asyncio.sleep(call["at"] / 1000)
            await hass.services.async_call(call["domain"], call["service"], call["data"], blocking=True)

        await asyncio.gather(*(dispatch(call) for call in calls))
        assert [at - started for at, _ in frames] == pytest.approx([.3, .6, .9, 1.2, 1.4])
        assert [frame for _, frame in frames] == [MOVE] * 4 + [STOP]
    assert [call["at"] for call in calls] == [0, 250, 500, 750, 1000, 1250, 1300]
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("after_expiry", [False, True])
async def test_matching_registered_release_waits_for_pending_write(
    runtime, registered_bed, after_expiry,
):
    target, _client, _writer, _notify, bus = runtime
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        submitted = asyncio.Event()

        async def no_reply(message):
            submitted.set()
            await asyncio.Event().wait()

        bus.call.side_effect = no_reply
        token = {"hold_owner": "card", "hold_generation": 2}
        start = asyncio.create_task(
            registered_bed("hold_control", control="back_up", duration=.75, **token)
        )
        await submitted.wait()
        active = target.command_scheduler.active
        assert active is not None
        for owner, generation in [("other-card", 2), ("card", 1), ("card", 3)]:
            await registered_bed("stop_all", hold_owner=owner, hold_generation=generation)
        assert target.command_scheduler.active is active
        assert not active.context.cancel_event.is_set()
        if after_expiry:
            await asyncio.sleep(.5)
        release = asyncio.create_task(registered_bed("stop_all", **token))
        try:
            await asyncio.sleep(.05)
            assert not release.done()
            assert _writes(bus) == [MOVE]
        finally:
            movement, stopped = await asyncio.gather(start, release, return_exceptions=True)
        assert isinstance(movement, HomeAssistantError)
        assert isinstance(stopped, HomeAssistantError)
        assert stopped.translation_key == "bed_stop_unconfirmed"
        assert _writes(bus) == [MOVE]
        with pytest.raises(HomeAssistantError) as repeated:
            await registered_bed("stop_all", **token)
        assert repeated.value.translation_key == "bed_stop_unconfirmed"
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("settles", [False, True])
async def test_registered_stop_keeps_its_generation_when_next_press_reserves(
    runtime, registered_bed, monkeypatch, settles,
):
    target, client, _writer, _notify, bus = runtime
    monkeypatch.setattr(target, "_auto_reconnect_enabled", lambda: False)
    with virtual_clock():
        assert await target.async_connect()
    monkeypatch.setattr(hugel, "_IO_TIMEOUT_S", .25)
    bus.call.reset_mock()
    first_submitted = asyncio.Event()
    allow_first_reply = asyncio.Event()
    second_submitted = asyncio.Event()
    release_submitted = asyncio.Event()
    allow_release_reply = asyncio.Event()
    old = {"hold_owner": "card", "hold_generation": 1}
    new = {"hold_owner": "card", "hold_generation": 2}

    async def reply(message):
        frame = message.body[0]
        if frame == MOVE:
            if first_submitted.is_set():
                second_submitted.set()
            else:
                first_submitted.set()
                await allow_first_reply.wait()
        if frame == STOP and not release_submitted.is_set():
            release_submitted.set()
            await allow_release_reply.wait()
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    async def disconnect():
        client.is_connected = False
        target._on_disconnect(client)

    client.disconnect.side_effect = disconnect
    bus.call.side_effect = reply
    with virtual_clock():
        try:
            async with asyncio.timeout(3):
                first = asyncio.create_task(
                    registered_bed("hold_control", control="back_up", duration=.75, **old)
                )
                await first_submitted.wait()
                active = target.command_scheduler.active
                assert active is not None
                await registered_bed("stop_all", hold_owner="other", hold_generation=1)
                await registered_bed("stop_all", **new)
                assert not active.context.cancel_event.is_set()
                stop = asyncio.create_task(registered_bed("stop_all", **old))
                # STOP starts first, but resolves its child in a separate task.
                second = asyncio.create_task(
                    registered_bed("hold_control", control="back_up", duration=.75, **new)
                )
                try:
                    done, _ = await asyncio.wait((stop,), timeout=.025)
                    assert not done
                    assert _writes(bus) == [MOVE]
                    if settles:
                        allow_first_reply.set()
                        await release_submitted.wait()
                        assert not stop.done()
                        allow_release_reply.set()
                        await stop
                        await second_submitted.wait()
                        await registered_bed("stop_all", **old)
                        assert _writes(bus) == [MOVE, STOP, MOVE]
                        await registered_bed("stop_all", **new)
                finally:
                    allow_release_reply.set()
                    movement, stopped, next_movement = await asyncio.gather(
                        first, stop, second, return_exceptions=True,
                    )

                if settles:
                    assert (movement, stopped, next_movement) == (None, None, None)
                    assert _writes(bus) == [MOVE, STOP, MOVE, STOP]
                else:
                    assert isinstance(movement, HomeAssistantError)
                    assert isinstance(stopped, HomeAssistantError)
                    assert stopped.translation_key == "bed_stop_unconfirmed"
                    assert next_movement is None
                    assert target.client is None
                    assert _writes(bus) == [MOVE]
                    with pytest.raises(HomeAssistantError) as late:
                        await registered_bed("stop_all", **old)
                    assert late.value.translation_key == "bed_stop_unconfirmed"

                for owner, generation in [("other", 1), ("card", 3)]:
                    await registered_bed("stop_all", hold_owner=owner, hold_generation=generation)
                assert _writes(bus) == ([MOVE, STOP, MOVE, STOP] if settles else [MOVE])
        finally:
            target._cancel_disconnect_timer()


async def test_releasing_a_cold_lease_during_preflight_prevents_late_movement(
    runtime, registered_bed, mock_establish_connection,
):
    target, client, _writer, _notify, bus = runtime
    attempting = asyncio.Event()
    allow_connect = asyncio.Event()

    async def establish(*args, **kwargs):
        attempting.set()
        await allow_connect.wait()
        return client

    mock_establish_connection.side_effect = establish
    token = {"hold_owner": "cold-card", "hold_generation": 1}
    with virtual_clock():
        start = asyncio.create_task(
            registered_bed("hold_control", control="back_up", duration=.75, **token)
        )
        await attempting.wait()
        await registered_bed("stop_all", **token)
        allow_connect.set()
        with pytest.raises(ServiceValidationError):
            await start
        assert _writes(bus) == [CONFIRM] * 5
        with pytest.raises(ServiceValidationError) as renewal_error:
            await registered_bed("hold_control", control="back_up", duration=.75, **token)
        assert renewal_error.value.translation_key == "hold_ended"
        assert _writes(bus) == [CONFIRM] * 5
    target._cancel_disconnect_timer()


@pytest.mark.parametrize("acknowledged", [False, True])
async def test_stale_release_cannot_end_new_generation_on_replacement(
    runtime, registered_bed, monkeypatch, mock_establish_connection, acknowledged,
):
    target, client, _writer, _notify, bus = runtime
    monkeypatch.setattr(target, "_auto_reconnect_enabled", lambda: False)
    expired = {"hold_owner": "card", "hold_generation": 1}
    fresh = {"hold_owner": "card", "hold_generation": 2}
    with virtual_clock():
        assert await target.async_connect()
        bus.call.reset_mock()
        if acknowledged:
            await registered_bed("hold_control", control="back_up", duration=.4, **expired)
            assert _writes(bus) == [MOVE, STOP]
        else:
            async def no_reply(message):
                await asyncio.Event().wait()

            bus.call.side_effect = no_reply
            with pytest.raises(HomeAssistantError):
                await registered_bed("hold_control", control="back_up", duration=.4, **expired)
            assert _writes(bus) == [MOVE]
        client.is_connected = False
        target._on_disconnect(client)
        replacement_bus = await _reconnect_with_new_bluez(target, mock_establish_connection)
        start = asyncio.create_task(
            registered_bed("hold_control", control="back_up", duration=.75, **fresh)
        )
        await asyncio.sleep(.35)
        assert _writes(replacement_bus) == [MOVE]
        if acknowledged:
            await registered_bed("stop_all", **expired)
        else:
            with pytest.raises(HomeAssistantError) as stopped:
                await registered_bed("stop_all", **expired)
            assert stopped.value.translation_key == "bed_stop_unconfirmed"
        await asyncio.sleep(.30)
        assert _writes(replacement_bus) == [MOVE, MOVE]
        await registered_bed("stop_all", **fresh)
        await start
        assert _writes(replacement_bus) == [MOVE, MOVE, STOP]
    target._cancel_disconnect_timer()
