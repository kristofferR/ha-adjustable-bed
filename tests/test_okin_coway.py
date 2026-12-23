"""The three-motor Coway remote through setup, commands and live alarm feedback."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.alarm import WEEKDAYS, AlarmRequest
from custom_components.adjustable_bed.beds.keeson import okin_coway as control
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles.keeson_qualified import OKIN_COWAY_RECEIVER
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.state_keys import ALARM_WAKE_ACTION, ALARM_WEEKDAYS
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.okin_coway_vectors import ALARMS, DISABLE, END_REPORT, REMOTE
from tests.test_dynasty_base_a import ADDRESS, gatt, written
from tests.test_langjue import register_bed_device
from tests.test_soflier import _advertise

BED_TYPE = const.BED_TYPE_OKIN_COWAY
CONFIRM = const.CONF_OKIN_COWAY_CONFIRMED_ADDRESS
OTHER = "AA:BB:CC:DD:EE:01"


@pytest.fixture
def runtime(
    hass, monkeypatch, mock_coordinator_connected, mock_bleak_client, mock_async_ble_device_from_address,
):
    _advertise(monkeypatch, "Any name")
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Bed", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED_TYPE, CONFIRM: ADDRESS,
              const.CONF_MOTOR_COUNT: 3},
    )
    entry.add_to_hass(hass)
    client = mock_bleak_client
    client.address = ADDRESS
    client.services = gatt("p1")
    return AdjustableBedCoordinator(hass, entry), client


async def test_manual_selection_and_mandatory_verification(
    hass, enable_custom_integrations, mock_bluetooth_service_info, monkeypatch,
):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "OKIN motion Bed"
    info.service_uuids = [codec.JALON_WRITE_SERVICE, codec.JALON_NOTIFY_SERVICE]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE and BED_TYPE not in result.ambiguous_types

    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    probe = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "async_step_setup_progress", probe)
    create = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: BED_TYPE})
    step = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert step["step_id"] == "profile_questions"
    for answer in ({}, {CONFIRM: OTHER}):
        step = await flow.async_step_profile_questions(answer)
        assert step["errors"] == {CONFIRM: "okin_coway_address_confirmation"}
    probe.assert_not_awaited()
    step = await flow.async_step_profile_questions({CONFIRM: ADDRESS.lower()})
    await finish_new_bed(flow, step)
    probe.assert_awaited_once()
    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_okin_coway_receiver"
    assert (await flow.async_step_retry_okin_coway_receiver({"action": "finish"}))["type"] == "form"
    create.assert_not_awaited()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(
            connected=True, writable_count=1, qualified_keeson_receiver_valid=True,
        ),
    )
    assert (await flow.async_step_verify_connection({"action": "finish"}))["type"] == "create_entry"
    data = create.await_args.kwargs["data"]
    assert OKIN_COWAY_RECEIVER.is_confirmed(data, ADDRESS)
    assert data[const.CONF_MOTOR_COUNT] == 3


@pytest.mark.parametrize("problem", ["confirmation", "peer", "service", "duplicate", "properties"])
async def test_wrong_or_ambiguous_receiver(runtime, hass, problem):
    target, client = runtime
    service = client.services[0]
    if problem == "confirmation":
        hass.config_entries.async_update_entry(target.entry, data={**target.entry.data, CONFIRM: OTHER})
    elif problem == "peer":
        client.address = OTHER
    elif problem == "service":
        service.uuid = codec.JALON_NOTIFY_SERVICE
    elif problem == "duplicate":
        service.characteristics *= 2
    else:
        service.characteristics[0].properties = ["read"]
    assert not await target.async_connect()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("feedback", ["wrong_service", "unavailable", "timeout", "notify"])
async def test_optional_feedback_and_exact_control_channel(runtime, feedback):
    target, client = runtime
    writer = client.services[0].characteristics[0]
    if feedback == "wrong_service":
        client.services[1].uuid = "other"
    elif feedback == "unavailable":
        client.start_notify.side_effect = BleakError("subscription rejected")
    elif feedback == "timeout":
        client.start_notify.side_effect = TimeoutError
    else:
        writer.properties += ["write-without-response"]
    assert await target.async_connect()
    assert client.start_notify.await_count == int(feedback != "wrong_service")
    if feedback == "timeout":
        client.start_notify.side_effect = None
        await target.controller.start_notify()
        assert client.start_notify.await_count == 2
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    assert [spec.translation_key for spec in target.controller.motor_control_specs] == [
        "back", "legs", "head_tilt",
    ]
    await target.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    client.write_gatt_char.assert_awaited_once_with(
        writer, bytes.fromhex(REMOTE["flat"]), response=feedback != "notify",
    )


async def test_hold_release_and_save_confirmation(runtime, hass):
    target, client = runtime
    assert await target.async_connect()
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    service = hass.services.async_call
    save = {"device_id": device_id, "preset": 1}
    with pytest.raises(ServiceValidationError) as error:
        await service(const.DOMAIN, "save_preset", save, blocking=True)
    assert error.value.translation_key == "button_confirmation_required"
    client.write_gatt_char.assert_not_awaited()
    with virtual_clock():
        await service(const.DOMAIN, "save_preset", {**save, "confirmed": True}, blocking=True)
        assert written(client) == [bytes.fromhex(REMOTE["memory_1"])] * 70
        for name in ("zero_g", "tv", "memory_1", "memory_2"):
            spec = next(b for b in target.controller.controller_button_specs if b.key == f"program_{name}")
            assert spec.requires_confirmation and spec.enforce_confirmation and spec.hold is None
            client.write_gatt_char.reset_mock()
            button = ControllerActionButton(target, spec)
            with pytest.raises(ServiceValidationError) as error:
                await button.async_press()
            assert error.value.translation_key == "button_confirmation_required"
            # Adjacent 3.5 second streams could otherwise reproduce a full save.
            with pytest.raises(ServiceValidationError) as error:
                await service(
                    const.DOMAIN, "hold_control",
                    {"device_id": device_id, "control": name, "duration": 3.5}, blocking=True,
                )
            assert error.value.translation_key == "held_control_not_supported"
            client.write_gatt_char.assert_not_awaited()
            await button.async_press_confirmed(True)
            assert written(client) == [bytes.fromhex(REMOTE[name])] * 70

        client.write_gatt_char.reset_mock()
        await target.async_execute_controller_command(lambda ctrl: ctrl.hold_control("head_up", 240))
        assert written(client) == [bytes.fromhex(REMOTE["head_up"])] * 3 + [bytes.fromhex(REMOTE["stop"])] * 2


async def test_release_and_stop_go_out_after_an_unanswered_proxy_write(runtime, monkeypatch):
    target, client = runtime
    client._backend = Mock(
        spec=ESPHomeClient, address=ADDRESS, _address_as_int=int(ADDRESS.replace(":", ""), 16),
        _source="AA:BB:CC:DD:EE:02", _client=object(),
    )
    client.services[0].characteristics[0].properties = ["write"]
    client.start_notify = AsyncMock()
    monkeypatch.setattr(target, "_async_refresh_proxy_gatt_client", AsyncMock())
    assert await target.async_connect()
    key, stop = bytes.fromhex(REMOTE["head_up"]), bytes.fromhex(REMOTE["stop"])

    async def silent_key(_char, frame, *, response):
        if frame == key:
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = silent_key
    with virtual_clock():
        with pytest.raises(BedNotConnectedError):
            await target.async_execute_controller_command(lambda ctrl: ctrl.hold_control("head_up", 240))
        assert written(client) == [key, stop, stop]
        with pytest.raises(BedNotConnectedError) as unconfirmed:
            await target.async_stop_command()
        assert unconfirmed.value.translation_key == "bed_stop_unconfirmed"
        assert written(client) == [key, stop, stop, stop, stop]
        target.cancel_command.clear()
        with pytest.raises(BedNotConnectedError):
            await target.controller.hold_control("head_up", 240)
        assert len(written(client)) == 5
    target._cancel_disconnect_timer()


async def test_cancel_confirmed_save_ends_preset_refresh_without_stop(runtime):
    target, client = runtime
    assert await target.async_connect()
    spec = next(b for b in target.controller.controller_button_specs if b.key == "program_tv")

    async def release(_char, frame, *, response):
        if client.write_gatt_char.await_count == 3:
            target.request_command_cancel()

    client.write_gatt_char.side_effect = release
    with virtual_clock():
        await ControllerActionButton(target, spec).async_press_confirmed(True)
    assert written(client) == [bytes.fromhex(REMOTE["tv"])] * 3


async def test_shared_alarm_exact_timing_modes_and_weekdays(runtime, hass, monkeypatch):
    target, client = runtime
    assert await target.async_connect()
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    day_names = {day[:3]: day for day in WEEKDAYS}
    frames = []
    with virtual_clock() as clock:
        async def write(_char, frame, *, response):
            frames.append((round(1000 * (clock.time() - start)), frame))

        client.write_gatt_char.side_effect = write
        for wake, hour, minute, days, now, frame in ALARMS:
            if days and all(day.isnumeric() for day in days):
                continue  # Clearing the numeric weekdays requires a report.
            monkeypatch.setattr(control, "dt_util", Mock(now=Mock(return_value=now)))
            data = {
                "device_id": device_id, "enabled": True, "time": f"{hour:02d}:{minute:02d}:00",
                "weekdays": [day_names[day] for day in days if day in day_names],
                "wake_action": wake,
            }
            frames.clear()
            start = clock.time()
            await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
            assert frames == [(0, codec.clock(now)), (120, bytes.fromhex(frame)), (120, bytes.fromhex(frame))]
        frames.clear()
        start = clock.time()
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": device_id, "enabled": False}, blocking=True,
        )
        assert frames == [(0, bytes.fromhex(DISABLE))] * 2


async def test_reports_are_connection_scoped_and_reuse_numeric_days(runtime, hass):
    target, client = runtime
    assert await target.async_connect()
    sender, notify = client.start_notify.await_args.args
    ctrl = target.controller
    assert not ctrl.controller_button_available(control.CLEAR_DAYS)
    weekly = bytearray.fromhex("ed8003061eaa10000000000000000000")
    notify(Mock(handle=77), weekly)
    for chunk in (
        "aa", "f4fe1600000000000000", "010203", "ed800300000000000000", "aa",
        "f4fe16ff", "11223344", "ed800400000000000000000000000000", "ed8003061eaa0f00000000",
    ):
        notify(sender, bytearray.fromhex(chunk))
    await hass.async_block_till_done()
    client.write_gatt_char.assert_not_awaited()
    notify(sender, weekly)
    await hass.async_block_till_done()
    assert written(client) == [bytes.fromhex(END_REPORT)]
    assert target.controller_state.get(control.ALARM_TIME) == "06:30"
    assert target.controller_state.get(control.ALARM_ENABLED)
    assert target.controller_state.get(ALARM_WEEKDAYS) == ("monday", "wednesday", "friday")
    assert target.controller_state.get(ALARM_WAKE_ACTION) == "memory_1"
    clear_days = next(b for b in ctrl.controller_button_specs if b.key == control.CLEAR_DAYS)
    assert ctrl.controller_button_available(control.CLEAR_DAYS) and clear_days.enforce_confirmation
    available = []
    remove = target.register_controller_state_callback(
        lambda _state: available.append(ctrl.controller_button_available(control.CLEAR_DAYS)),
    )
    with virtual_clock():
        await ControllerActionButton(target, clear_days).async_press_confirmed(True)
    remove()
    assert available == [True, False]
    assert written(client)[-2:] == [bytes.fromhex(ALARMS[-2][-1])] * 2

    client.write_gatt_char.reset_mock()
    notify(sender, bytearray.fromhex("ed8003ffff00fe000000000000000000"))
    assert target.controller_state.get(control.ALARM_TIME) == "23:59"
    assert not target.controller_state.get(control.ALARM_ENABLED)
    assert not ctrl.controller_button_available(control.CLEAR_DAYS)
    with pytest.raises(ServiceValidationError):
        await ControllerActionButton(target, clear_days).async_press_confirmed(True)
    assert target.controller_state.get(ALARM_WAKE_ACTION) == "memory_1"
    notify(sender, bytearray.fromhex("ed80030705041b000000000000000000"))
    assert not ctrl.controller_button_available(control.CLEAR_DAYS)
    assert target.controller_state.get(ALARM_WEEKDAYS) == ()
    assert target.controller_state.get(ALARM_WAKE_ACTION) == "foot_up"
    await hass.async_block_till_done()
    assert written(client) == [bytes.fromhex(END_REPORT)] * 2
    notify(sender, weekly)
    ctrl.on_disconnect()
    notify(sender, weekly)
    await hass.async_block_till_done()
    assert not ctrl.controller_button_available(control.CLEAR_DAYS)
    assert len(written(client)) == 2


async def test_report_during_clear_supplies_next_wake_action(runtime, hass):
    target, client = runtime
    assert await target.async_connect()
    sender, notify = client.start_notify.await_args.args
    notify(sender, bytearray.fromhex("ed8003061eaa10000000000000000000"))
    await hass.async_block_till_done()
    clear = next(b for b in target.controller.controller_button_specs if b.key == control.CLEAR_DAYS)
    button = ControllerActionButton(target, clear)
    settings = []

    async def write(_char, frame, *, response):
        if frame.startswith(b"\xed\x80\x03"):
            settings.append(frame[3:7])
            if len(settings) == 2:
                notify(sender, bytearray.fromhex("ed80030705841b000000000000000000"))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await button.async_press_confirmed(True)
        assert target.controller_state.get(ALARM_WAKE_ACTION) == "foot_up"
        await button.async_press_confirmed(True)
    assert settings == [bytes.fromhex("061e8010")] * 2 + [bytes.fromhex("0705801b")] * 2
    notify(sender, bytearray.fromhex("ed800307058400000000000000000000"))
    await hass.async_block_till_done()
    assert target.controller_state.get(ALARM_WAKE_ACTION) == "foot_up"


async def test_disable_invalidates_report_received_while_waiting_for_gatt(runtime, hass, monkeypatch):
    target, client = runtime
    assert await target.async_connect()
    sender, notify = client.start_notify.await_args.args
    ctrl = target.controller
    lane = ctrl._gatt_write_lane

    @asynccontextmanager
    async def waiting(skip):
        if not written(client):
            notify(sender, bytearray.fromhex("ed8003061eaa10000000000000000000"))
        async with lane(skip) as acquired:
            yield acquired

    monkeypatch.setattr(ctrl, "_gatt_write_lane", waiting)
    await target.async_execute_controller_command(
        lambda bed: bed.configure_alarm(AlarmRequest(enabled=False, reference_time=ALARMS[0][4])),
    )
    await hass.async_block_till_done()
    assert written(client)[:2] == [bytes.fromhex(DISABLE)] * 2
    assert not ctrl.controller_button_available(control.CLEAR_DAYS)
    assert target.controller_state.get(ALARM_WEEKDAYS) is None


@pytest.mark.parametrize("failed_first_attempt", [False, True])
async def test_clear_does_not_enable_an_alarm_disabled_while_waiting_for_gatt(
    runtime, hass, monkeypatch, failed_first_attempt,
):
    target, client = runtime
    assert await target.async_connect()
    sender, notify = client.start_notify.await_args.args
    ctrl = target.controller
    notify(sender, bytearray.fromhex("ed8003061eaa10000000000000000000"))
    await hass.async_block_till_done()
    client.write_gatt_char.reset_mock()
    clear = next(b for b in ctrl.controller_button_specs if b.key == control.CLEAR_DAYS)
    lane = ctrl._gatt_write_lane
    attempts = 0

    @asynccontextmanager
    async def waiting(skip):
        nonlocal attempts
        if len(written(client)) == 1 and attempts <= int(failed_first_attempt):
            attempts += 1
            if failed_first_attempt and attempts == 1:
                raise BleakError("busy before admission")
            notify(sender, bytearray.fromhex("ed8003061e0000000000000000000000"))
        async with lane(skip) as acquired:
            yield acquired

    monkeypatch.setattr(ctrl, "_gatt_write_lane", waiting)
    with virtual_clock(), pytest.raises(ServiceValidationError) as error:
        await ControllerActionButton(target, clear).async_press_confirmed(True)
    assert error.value.translation_key == "okin_coway_alarm_missing"
    await hass.async_block_till_done()
    assert not target.controller_state.get(control.ALARM_ENABLED)
    assert not any(frame.startswith(b"\xed\x80\x03") for frame in written(client))


@pytest.mark.parametrize("stop", [False, True])
async def test_queued_report_reply_survives_replacement_and_yields_to_stop(runtime, hass, stop):
    target, client = runtime
    assert await target.async_connect()
    sender, notify = client.start_notify.await_args.args
    async with target._command_lock:
        notify(sender, bytearray.fromhex("ed8003061eaa10000000000000000000"))
        await asyncio.sleep(0)
        previous = target.cancel_counter
        command = target.admit_stop_command() if stop else asyncio.create_task(
            target.async_execute_controller_command(lambda ctrl: ctrl.preset_flat()),
        )
        async with asyncio.timeout(1):
            while target.cancel_counter == previous:
                await asyncio.sleep(0)
    await command
    await hass.async_block_till_done()
    expected = [REMOTE["stop"], REMOTE["stop"], END_REPORT] if stop else [END_REPORT, REMOTE["flat"]]
    assert [frame.hex() for frame in written(client)] == expected


async def test_losing_original_connection_after_clock_aborts_alarm(runtime):
    target, client = runtime
    assert await target.async_connect()
    ctrl = target.controller
    client.write_gatt_char.side_effect = lambda *args, **kwargs: ctrl.on_disconnect()
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await ctrl.configure_alarm(AlarmRequest(enabled=True, hour=8, reference_time=ALARMS[0][4]))
    assert len(written(client)) == 1
