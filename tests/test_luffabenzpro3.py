"""Exercise the explicitly selected LUFFABENZPRO3 route through the scheduler."""

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.keeson import luffabenzpro3 as control
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedNotConnectedError
from custom_components.adjustable_bed.profiles import keeson_qualified as admission
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.luffabenzpro3_vectors import FRAMES
from tests.test_config_flow import _advance_progress, _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, gatt, written
from tests.test_langjue import register_bed_device
from tests.test_soflier import _advertise

BED_TYPE = const.BED_TYPE_LUFFABENZPRO3
CONFIRMED_ADDRESS = const.CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS
OTHER_ADDRESS = "AA:BB:CC:DD:EE:01"


def _gatt(client, properties=("write",)):
    client.address = ADDRESS
    client.services = gatt("p1")
    client.services[0].uuid = codec.JALON_WRITE_SERVICE
    client.services[1].uuid = codec.JALON_NOTIFY_SERVICE
    writer = client.services[0].characteristics[0]
    writer.properties = list(properties)
    client.services[1].characteristics.clear()
    return writer


@pytest.fixture
def runtime(
    hass, monkeypatch, mock_coordinator_connected, mock_bleak_client, mock_async_ble_device_from_address,
):
    _advertise(monkeypatch, "Any receiver")
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Bed", unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED_TYPE, CONFIRMED_ADDRESS: ADDRESS},
    )
    entry.add_to_hass(hass)
    return AdjustableBedCoordinator(hass, entry), mock_bleak_client


@pytest.mark.parametrize("name", ["Luffabenz", "OKIN-BLE", "Any receiver"])
def test_shared_advertisements_never_select_this_route(mock_bluetooth_service_info, name):
    info = mock_bluetooth_service_info
    info.name = info.device.name = name
    info.service_uuids = [codec.JALON_WRITE_SERVICE, codec.JALON_NOTIFY_SERVICE]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert BED_TYPE not in result.ambiguous_types


async def test_manual_setup_requires_address_confirmation_and_live_verification(
    hass, enable_custom_integrations, monkeypatch,
):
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
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    for answer in ({}, {CONFIRMED_ADDRESS: OTHER_ADDRESS}):
        result = await flow.async_step_profile_questions(answer)
        assert result["errors"] == {CONFIRMED_ADDRESS: "luffabenzpro3_address_confirmation"}
    probe.assert_not_awaited()

    result = await flow.async_step_profile_questions({CONFIRMED_ADDRESS: ADDRESS.lower()})
    await finish_new_bed(flow, result)
    probe.assert_awaited_once()
    assert admission.LUFFABENZPRO3_RECEIVER.is_confirmed(flow._pending_entry, ADDRESS)

    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_luffabenzpro3_receiver"
    assert (await flow.async_step_retry_luffabenzpro3_receiver({"action": "finish"}))["type"] == "form"
    create.assert_not_awaited()

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(
            connected=True, writable_count=1, qualified_keeson_receiver_valid=True,
        ),
    )
    assert (await flow.async_step_verify_connection({"action": "finish"}))["type"] == "create_entry"
    assert admission.LUFFABENZPRO3_RECEIVER.is_confirmed(create.await_args.kwargs["data"], ADDRESS)


@pytest.mark.parametrize(("app_type", "confirmation_key"), [
    (BED_TYPE, CONFIRMED_ADDRESS),
    (const.BED_TYPE_OKIN_COWAY, const.CONF_OKIN_COWAY_CONFIRMED_ADDRESS),
])
@pytest.mark.parametrize("right_service", [True, False])
async def test_reconfigure_checks_the_endpoint_without_writing(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, right_service, app_type, confirmation_key,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, version=5, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_JALON_BED},
    )
    entry.add_to_hass(hass)
    _advertise(monkeypatch)
    _gatt(mock_bleak_client, ("write", "write-without-response"))
    if not right_service:
        mock_bleak_client.services[0].uuid = codec.JALON_NOTIFY_SERVICE
    freshness, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: app_type})
    result = await manager.async_configure(result["flow_id"], {confirmation_key: ADDRESS})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if right_service else "migration_check_failed")
    if not right_service:
        expected = "command and status channels" if app_type == BED_TYPE else "write channel"
        assert expected in result["description_placeholders"]["detail"]
    assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_JALON_BED
    manager.async_abort(result["flow_id"])
    assert establish.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("problem", ["missing-confirmation", "wrong-peer", "read-only", "duplicate", "wrong-service"])
async def test_runtime_rejects_unqualified_links(runtime, hass, problem):
    target, client = runtime
    writer = _gatt(client)
    if problem == "missing-confirmation":
        hass.config_entries.async_update_entry(
            target.entry, data={**target.entry.data, CONFIRMED_ADDRESS: OTHER_ADDRESS},
        )
    elif problem == "wrong-peer":
        client.address = OTHER_ADDRESS
    elif problem == "read-only":
        writer.properties = ["read"]
    elif problem == "duplicate":
        client.services[0].characteristics.append(writer)
    else:
        client.services[0].uuid = codec.JALON_NOTIFY_SERVICE
    assert not await target.async_connect()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("properties", "response"), [
    (("write",), True),
    (("write-without-response",), False),
    (("write", "write-without-response"), False),
])
async def test_exact_endpoint_and_android_default_write_type(runtime, properties, response):
    target, client = runtime
    writer = _gatt(client, properties)
    # A duplicate UUID in FFE0 is neither this route nor a reason to reject it.
    client.services[1].characteristics.append(
        Mock(uuid=codec.JALON_WRITE, properties=["write"], handle=7, descriptors=[]),
    )
    assert await target.async_connect()
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    await target.async_execute_controller_command(lambda ctrl: ctrl.lights_on())
    client.write_gatt_char.assert_awaited_once_with(writer, FRAMES["light-on"], response=response)


@pytest.mark.parametrize(("backend", "key"), [
    ("hci_management", "luffabenzpro3_management_backend"),
    ("esphome_proxy", "luffabenzpro3_proxy_write"),
])
def test_reject_backends_that_cannot_fence_queued_motion(mock_bleak_client, monkeypatch, backend, key):
    _gatt(mock_bleak_client)
    monkeypatch.setattr(admission, f"client_uses_{backend}", lambda client: True)
    with pytest.raises(BedNotConnectedError) as raised:
        admission.LUFFABENZPRO3_RECEIVER.resolve_roles(mock_bleak_client, ADDRESS)
    assert raised.value.translation_key == key


async def test_response_only_proxy_sends_stop_but_no_key_after_uncertain_write(runtime, monkeypatch):
    target, client = runtime
    writer = _gatt(client)
    client._backend = Mock(
        spec=ESPHomeClient, address=ADDRESS, _address_as_int=int(ADDRESS.replace(":", ""), 16),
        _source="AA:BB:CC:DD:EE:02", _client=object(),
    )
    monkeypatch.setattr(target, "_async_refresh_proxy_gatt_client", AsyncMock())
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, control.Luffabenzpro3Controller)
    client.write_gatt_char.side_effect = TimeoutError
    with pytest.raises(BedNotConnectedError):
        await controller.hold_control("back_up", 100)
    release = [FRAMES["driver-stop"]] * 2
    assert written(client) == [FRAMES["head-up"], *release]
    # Even an answered STOP stays unconfirmed: the reply may be the key's.
    client.write_gatt_char.side_effect = None
    with pytest.raises(BedNotConnectedError) as unconfirmed:
        await target.async_stop_command()
    assert unconfirmed.value.translation_key == "bed_stop_unconfirmed"
    target.cancel_command.clear()
    with pytest.raises(BedNotConnectedError):
        await controller.hold_control("back_up", 100)
    assert written(client) == [FRAMES["head-up"], *release, FRAMES["position-stop"], *release]
    assert all(call.args[0] is writer and call.kwargs == {"response": True}
               for call in client.write_gatt_char.await_args_list)
    target._cancel_disconnect_timer()


async def test_unavailable_presets_do_not_write(runtime):
    target, client = runtime
    _gatt(client)
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, control.Luffabenzpro3Controller)
    with pytest.raises(ServiceValidationError, match="the Zero G preset"):
        await controller.preset_zero_g()
    with pytest.raises(ServiceValidationError, match="the TV preset"):
        await controller.preset_tv()
    client.write_gatt_char.assert_not_awaited()


async def test_frozen_motion_presets_and_programming(runtime):
    target, client = runtime
    _gatt(client)
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, control.Luffabenzpro3Controller)
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs"]
    assert not controller.supports_clock_sync
    assert not controller.supports_single_address_pairing

    with virtual_clock() as clock:
        frames = []

        async def write(_char, frame, *, response):
            frames.append((round(1000 * (clock.time() - start)), frame))

        client.write_gatt_char.side_effect = write
        for direction, move in zip(
            ("back_up", "back_down", "legs_up", "legs_down"),
            ("head-up", "head-down", "foot-up", "foot-down"), strict=True,
        ):
            start = clock.time()
            frames.clear()
            await target.async_execute_controller_command(
                lambda ctrl, direction=direction: ctrl.hold_control(direction, 240),
            )
            assert frames == [
                (0, FRAMES[move]), (100, FRAMES[move]), (200, FRAMES[move]),
                (240, FRAMES["driver-stop"]), (240, FRAMES["driver-stop"]),
            ]

    client.write_gatt_char.side_effect = None
    client.write_gatt_char.reset_mock()
    for slot, name in enumerate("abcd", start=1):
        await target.async_execute_controller_command(lambda ctrl, slot=slot: ctrl.preset_memory(slot))
        await target.async_execute_controller_command(lambda ctrl, slot=slot: ctrl.preset_memory(slot))
        save = next(spec for spec in controller.controller_button_specs if spec.key == f"program_memory_{slot}")
        assert save.requires_confirmation and save.enforce_confirmation and save.hold is None
        await target.async_execute_controller_command(save.press_fn)
        assert written(client)[-4:] == [
            FRAMES[f"recall-{name}"], FRAMES["position-stop"], *([FRAMES[f"save-{name}"]] * 2),
        ]
    await target.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    await target.async_stop_command()
    await target.async_stop_command()
    flat_save = next(spec for spec in controller.controller_button_specs if spec.key == "program_flat")
    await target.async_execute_controller_command(flat_save.press_fn)
    assert written(client)[-6:] == [
        FRAMES["flat"], FRAMES["position-stop"], *([FRAMES["driver-stop"]] * 2),
        *([FRAMES["save-flat"]] * 2),
    ]


async def test_cover_stop_stops_a_pending_preset(runtime):
    target, client = runtime
    _gatt(client)
    await target.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    await target.async_execute_controller_command(lambda ctrl: ctrl.move_head_stop())
    assert written(client) == [FRAMES["flat"], FRAMES["position-stop"]]


@pytest.mark.parametrize("moved", [False, True])
async def test_stop_after_a_reconnect_also_stops_a_preset(runtime, moved):
    target, client = runtime
    _gatt(client)
    await target.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    await target.async_disconnect()
    _gatt(client)
    client.is_connected = True
    assert await target.async_connect()
    with virtual_clock():
        if moved:  # Proves nothing about the preset.
            await target.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
        await target.async_stop_command()
    assert written(client)[0] == FRAMES["flat"]
    assert written(client)[-3:] == [FRAMES[k] for k in ("position-stop", "driver-stop", "driver-stop")]


async def test_save_preserves_repeat_recall_stop(runtime):
    target, client = runtime
    _gatt(client)
    await target.async_execute_controller_command(lambda ctrl: ctrl.preset_memory(1))
    await target.async_execute_controller_command(lambda ctrl: ctrl.program_memory(1))
    await target.async_execute_controller_command(lambda ctrl: ctrl.preset_memory(1))
    assert written(client) == [
        FRAMES["recall-a"], FRAMES["save-a"], FRAMES["save-a"], FRAMES["position-stop"],
    ]


async def test_manual_control_stops_a_pending_preset_first(runtime):
    target, client = runtime
    _gatt(client)
    await target.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    with virtual_clock():
        await target.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
    assert written(client) == [
        FRAMES["flat"], FRAMES["position-stop"], FRAMES["head-up"],
        FRAMES["driver-stop"], FRAMES["driver-stop"],
    ]


@pytest.mark.parametrize("replace_link", [False, True])
async def test_stop_settles_the_move_and_never_writes_on_a_new_link(runtime, replace_link):
    target, client = runtime
    _gatt(client)
    assert await target.async_connect()
    submitted, finish = asyncio.Event(), asyncio.Event()
    replacement = Mock(is_connected=True, write_gatt_char=AsyncMock())

    async def write(_char, frame, *, response):
        if frame == FRAMES["head-up"]:
            submitted.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    async with asyncio.timeout(2):
        movement = asyncio.create_task(target.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("back_up", 500),
        ))
        await submitted.wait()
        stopped = target.admit_stop_command()
        if replace_link:
            target._client = replacement
        assert written(client) == [FRAMES["head-up"]]
        finish.set()
        if replace_link:
            with pytest.raises(BedNotConnectedError):
                await stopped
            await asyncio.gather(movement, return_exceptions=True)
        else:
            await stopped
            await movement
    assert written(client) == [
        FRAMES["head-up"],
        *([] if replace_link else map(FRAMES.get, ("driver-stop", "driver-stop", "position-stop"))),
    ]
    replacement.write_gatt_char.assert_not_awaited()


async def test_release_attempts_both_zero_frames_after_first_failure(runtime):
    target, client = runtime
    _gatt(client)
    assert await target.async_connect()
    client.write_gatt_char.side_effect = [None, BleakError("first STOP failed"), None]
    with virtual_clock(), pytest.raises(BedCommandFailedError, match="first STOP failed"):
        await target.async_execute_controller_command(lambda ctrl: ctrl.move_back_up())
    assert written(client) == [FRAMES["head-up"], FRAMES["driver-stop"], FRAMES["driver-stop"]]


async def test_accessories_send_and_publish_only_commanded_state(runtime):
    target, client = runtime
    _gatt(client)
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, control.Luffabenzpro3Controller)
    number, = controller.controller_number_specs
    massage_type, sleep_duration = controller.controller_select_specs
    switch, = controller.controller_switch_specs
    yoga = next(spec for spec in controller.controller_button_specs if spec.key.endswith("_yoga"))
    for level in range(4):
        await target.async_execute_controller_command(lambda ctrl, level=level: number.set_fn(ctrl, level))
        assert target.controller_state.get(control.MASSAGE_LEVEL) == level
    for option in massage_type.options:
        await target.async_execute_controller_command(
            lambda ctrl, option=option: massage_type.select_fn(ctrl, option),
        )
        assert target.controller_state.get(control.MASSAGE_TYPE) == option
    await target.async_execute_controller_command(lambda ctrl: ctrl.lights_off())
    await target.async_execute_controller_command(lambda ctrl: ctrl.lights_on())
    assert target.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    for enabled in (True, False):
        await target.async_execute_controller_command(lambda ctrl, enabled=enabled: switch.set_fn(ctrl, enabled))
        assert target.controller_state.get(control.REGULAR_SLEEP) is enabled
    for option in sleep_duration.options:
        await target.async_execute_controller_command(
            lambda ctrl, option=option: sleep_duration.select_fn(ctrl, option),
        )
        assert target.controller_state.get(control.SLEEP_DURATION) == option
    await target.async_execute_controller_command(yoga.press_fn)
    assert written(client) == [FRAMES[key] for key in (
        "massage-off", "massage-level-1", "massage-level-2", "massage-level-3",
        "massage-type-1", "massage-type-2", "massage-type-3", "light-off", "light-on",
        "sleep-on", "sleep-off", "timer-30", "timer-60", "timer-90", "yoga",
    )]


@pytest.mark.parametrize(("case", "now", "target_time", "days"), [
    ("everyday", datetime(2026, 12, 1, 13, 42, 59), (6, 30), tuple(range(7))),
    ("workdays", datetime(2026, 12, 4, 22, 7, 8), (7, 5), tuple(range(5))),
    ("custom", datetime(2026, 12, 6, 6, 9, 10), (20, 45), (5, 6)),
    ("once-today", datetime(2026, 12, 2, 8, 10, 11), (8, 11), ()),
    ("once-equality", datetime(2026, 12, 2, 8, 10, 11), (8, 10), ()),
    ("once-wrap", datetime(2026, 12, 5, 23, 59, 58), (0, 0), ()),
    ("disabled-midnight", datetime(2026, 12, 6, 0, 0, 0), (0, 0), ()),
    ("disabled", datetime(2026, 12, 5, 23, 58, 57), (0, 0), ()),
])
async def test_alarm_vectors_sent_twice(runtime, monkeypatch, case, now, target_time, days):
    target, client = runtime
    _gatt(client)
    monkeypatch.setattr(control.dt_util, "now", lambda: now)
    request = AlarmRequest(
        enabled=not case.startswith("disabled"),
        reference_time=now, hour=target_time[0], minute=target_time[1], weekdays=days,
    )
    await target.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(request))
    assert written(client) == [FRAMES[f"alarm-{case}"]] * 2


async def test_alarm_resamples_live_clock_without_moving_the_one_shot_day(runtime, monkeypatch):
    target, client = runtime
    _gatt(client)
    saturday = datetime(2026, 12, 5, 23, 59, 58)
    sunday = datetime(2026, 12, 6, 0, 0, 0)
    now = Mock(side_effect=[saturday, sunday])
    monkeypatch.setattr(control, "dt_util", Mock(now=now))
    request = AlarmRequest(enabled=True, reference_time=saturday, hour=0)
    await target.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(request))
    assert written(client) == [
        FRAMES["alarm-once-wrap"], bytes.fromhex("EB FE 16 00 00 00 00 00 00 01 11 11 FF DE"),
    ]
    assert now.call_count == 2


async def test_shared_save_preset_requires_confirmation(runtime, hass):
    target, client = runtime
    _gatt(client)
    assert await target.async_connect()
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    data = {"device_id": device_id, "preset": 1}

    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(const.DOMAIN, "save_preset", data, blocking=True)
    assert raised.value.translation_key == "button_confirmation_required"
    client.write_gatt_char.assert_not_awaited()

    await hass.services.async_call(
        const.DOMAIN, "save_preset", {**data, "confirmed": True}, blocking=True,
    )
    assert written(client) == [FRAMES["save-a"], FRAMES["save-a"]]


async def test_shared_alarm_action_validates_options_and_sends_the_two_frames(runtime, hass, monkeypatch):
    target, client = runtime
    _gatt(client)
    assert await target.async_connect()
    device_id = register_bed_device(hass, target, ADDRESS)
    await async_register_services(hass)
    monkeypatch.setattr(control.dt_util, "now", lambda: datetime(2026, 12, 4, 22, 7, 8))
    data = {
        "device_id": device_id, "enabled": True, "time": "07:05:00",
        "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
    }
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {**data, "wake_action": "flat"}, blocking=True,
        )
    assert raised.value.translation_key == "alarm_option_not_supported"
    client.write_gatt_char.assert_not_awaited()
    await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
    assert written(client) == [FRAMES["alarm-workdays"]] * 2
