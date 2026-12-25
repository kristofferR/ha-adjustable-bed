"""Ergo Wellness wire evidence and the session gates around its real controls."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.keeson import ergo_wellness as runtime
from custom_components.adjustable_bed.beds.keeson.ergo_wellness import (
    ErgoWellnessController,
    async_check_access,
    build_controller,
)
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner, CharacteristicInfo
from custom_components.adjustable_bed.bluetooth_freshness import FreshnessStatus
from custom_components.adjustable_bed.codec import keeson
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow, CapabilityReport
from custom_components.adjustable_bed.const import (
    BED_TYPE_ERGO_WELLNESS,
    CONF_BED_TYPE,
    CONF_ERGO_WELLNESS_BED_ID,
    DOMAIN,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError, failed
from custom_components.adjustable_bed.profiles import ergo_wellness as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from tests.keeson_ergo_wellness_vectors import DURATION, INDICATIONS, REMOTE, SERIALIZER

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED_ID = "KSWF19S123456789"
TRANSPORT = keeson.TRANSPORTS["json"]


@pytest.mark.parametrize("_id,action,bed_id,expected", REMOTE, ids=[row[0] for row in REMOTE])
def test_frozen_remote_writes(_id, action, bed_id, expected):
    assert app.remote_frame(action, bed_id) == expected


@pytest.mark.parametrize("_id,setting,minutes,expected", DURATION, ids=[row[0] for row in DURATION])
def test_frozen_duration_writes(_id, setting, minutes, expected):
    assert app.duration_frame(setting, minutes, "DEMO") == expected


@pytest.mark.parametrize("_id,bed_id,expected", SERIALIZER, ids=[row[0] for row in SERIALIZER])
def test_codec_preserves_gson_null_and_empty_bed_id(_id, bed_id, expected):
    fields = {"ctrm": 0, "key": "00000001", "keykt": 1, "km": 5}
    assert keeson.json_packet(2, fields, bed_id, gson=True) == expected
    assert b'"dvid":"A\\u003c\\u0027\\u2028"' in keeson.json_packet(
        2, fields, "A<'\u2028", gson=True
    )


@pytest.mark.parametrize("_id,payload,expected", INDICATIONS, ids=[row[0] for row in INDICATIONS])
def test_frozen_indication_shapes(_id, payload, expected):
    assert app.reply_shape(payload) == expected


def test_indication_shape_requires_one_complete_unambiguous_object():
    payload = b'{"data":{"si":0,"lb":0,"hr":65,"br":14}}'
    assert app.reply_shape(payload) == "telemetry"
    for frame in (
        b'{"data":{"MAC":"fixture","dspsen":3}}',
        b'{"data":{"ver":123}}',
        b'{"data":{"timer":8}}',
        b'{"chkStatu":1,"headPlus":9,"data":{}}',
        b'{"data":{"timer":false,"key":"0x20000000"}}',
        payload.replace(b'"si":0,', b""),
        payload.replace(b'"hr":65', b'"hr":false'),
        payload.replace(b'"hr":65', b'"hr":"65"'),
        payload.replace(b'"hr":65', b'"hr":2147483648'),
        payload.replace(b'"lb":0', b'"lb":1,"lb":0'),
        b'{"wifiConnect":1,' + payload[1:],
        b'{"di":"\xff",' + payload[1:],
        payload[:20],
        payload[20:],
        payload + payload,
    ):
        assert app.reply_shape(frame) is None, frame


def _client(write=("write",), indicate=("indicate",), *, mtu=260, unacknowledged_size=257):
    writer = SimpleNamespace(
        uuid=TRANSPORT.write_uuid,
        properties=write,
        handle=2,
        max_write_without_response_size=unacknowledged_size,
    )
    receiver = SimpleNamespace(uuid=TRANSPORT.notify_uuid, properties=indicate, handle=4)
    service = SimpleNamespace(uuid=TRANSPORT.service_uuid, characteristics=[writer, receiver])
    return SimpleNamespace(
        is_connected=True,
        mtu_size=mtu,
        services=[service],
        _backend=object(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )


def _coordinator(client):
    return SimpleNamespace(
        client=client,
        connection_generation=1,
        position_sides={},
        position_started_at=None,
        cancel_command=asyncio.Event(),
        address=ADDRESS,
        record_command_trace=Mock(),
        handle_controller_state_updates=Mock(),
        entry=SimpleNamespace(data={CONF_ERGO_WELLNESS_BED_ID: BED_ID}),
    )


@pytest.fixture(autouse=True)
def _immediate_indication_readiness(monkeypatch):
    monkeypatch.setattr(app, "CONNECT_WAIT", 0)
    monkeypatch.setattr(app, "INDICATION_WAIT", 0)


@pytest.mark.parametrize("addressed_name", [None, BED_ID.lower(), "smart_dfu-" + BED_ID])
async def test_build_rejects_missing_spoofed_or_wrong_case_packet_name(addressed_name):
    client = _client()
    ctx = BuildContext(
        coordinator=_coordinator(client),
        bed_type=BED_TYPE_ERGO_WELLNESS,
        variant=None,
        client=client,
        device_name=BED_ID,
        advertisement_name=BED_ID,
        advertisement_local_name=addressed_name,
    )
    with pytest.raises(HomeAssistantError) as raised:
        await build_controller(ctx)
    assert raised.value.translation_key == "ergo_wellness_name_mismatch"
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_factory_preserves_advertised_id_separately_from_mac():
    client = _client()
    coordinator = _coordinator(client)
    ctx = BuildContext(
        coordinator=coordinator,
        bed_type=BED_TYPE_ERGO_WELLNESS,
        variant=None,
        client=client,
        advertisement_local_name="Bedroom-" + BED_ID,
    )
    controller = await build_controller(ctx)
    await controller.start_notify()
    await controller.preset_zero_g()
    assert json.loads(client.write_gatt_char.await_args.args[1])["dvid"] == BED_ID
    assert BED_ID not in str(coordinator.record_command_trace.call_args)
    assert app.known_bed_id("") is None
    assert app.known_bed_id(ADDRESS.lower()) is None
    assert app.known_bed_id(ADDRESS.replace(":", "")) is None


def test_setup_needs_the_full_case_sensitive_id_in_a_packet(monkeypatch):
    from homeassistant.components import bluetooth

    adv = SimpleNamespace(local_name="Bedroom-" + BED_ID, platform_data=(object(),))
    primary = SimpleNamespace(
        advertisement=SimpleNamespace(local_name=None, platform_data=(object(),)),
        manufacturer_data={1: b"\x01"},
    )
    monkeypatch.setattr(
        bluetooth,
        "async_last_service_info",
        lambda *args, connectable=True: (
            primary if connectable else SimpleNamespace(advertisement=adv)
        ),
    )
    data = {CONF_BED_TYPE: BED_TYPE_ERGO_WELLNESS, CONF_ADDRESS: ADDRESS}
    profile = setup_profile_for(data)
    context = FlowContext(SimpleNamespace())
    assert profile is not None
    for entered, error in (
        ("", "ergo_wellness_bed_id"),
        (ADDRESS, "ergo_wellness_bed_id"),
        ("Bedroom-", "ergo_wellness_bed_id"),
        ("KSWF19S", "ergo_wellness_bed_id"),
        (BED_ID.lower(), "ergo_wellness_bed_id"),
        (BED_ID[:-1] + "0", "ergo_wellness_name_mismatch"),
        (BED_ID, None),
    ):
        result = profile.errors({**data, CONF_ERGO_WELLNESS_BED_ID: entered}, context)
        assert result.get(CONF_ERGO_WELLNESS_BED_ID) == error
    adv.platform_data = ()
    assert profile.errors({**data, CONF_ERGO_WELLNESS_BED_ID: BED_ID}, context)


@pytest.mark.parametrize("redact", [redact_data, redact_bundle])
def test_export_masks_bed_id_inside_names_and_logs(redact):
    report = {
        CONF_ERGO_WELLNESS_BED_ID: BED_ID,
        "advertisement": {"device_name": f"Bedroom-{BED_ID}-Bed"},
        "recent_logs": [{"message": f"Found {BED_ID.lower()}."}],
    }
    result = redact(report, ergo_wellness_ids={BED_ID})
    assert result[CONF_ERGO_WELLNESS_BED_ID] == REDACTED
    assert result["advertisement"]["device_name"] == f"Bedroom-{REDACTED}-Bed"
    assert result["recent_logs"][0]["message"] == f"Found {REDACTED}."


async def test_first_setup_cannot_finish_after_failed_live_check(hass, monkeypatch):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.flow_id = "test-ergo-wellness"
    flow.context = {}
    flow._pending_entry = {
        CONF_ADDRESS: ADDRESS,
        CONF_BED_TYPE: BED_TYPE_ERGO_WELLNESS,
        CONF_ERGO_WELLNESS_BED_ID: BED_ID,
    }
    flow.async_begin_operation()
    reason = "ergo_wellness_att_size"
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=CapabilityReport(
            device_found=True, ergo_wellness_error=reason, error=str(failed(reason))
        ),
    )
    create_entry = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create_entry)
    form = await flow.async_step_verify_connection()
    assert form["step_id"] == "retry_ergo_wellness"
    assert "cannot send the complete Ergo Wellness command" in form["description_placeholders"][
        "capabilities"
    ]
    for payload in ({}, {"action": "finish"}):
        assert (await flow.async_step_retry_ergo_wellness(payload))["type"] == FlowResultType.FORM
    create_entry.assert_not_awaited()

    for freshness, message in (
        (FreshnessStatus.MISSING, "The bed isn't advertising"),
        (FreshnessStatus.DEVICE_UNRESOLVED, "The bed is advertising"),
    ):
        flow.operation.result = OperationResult(
            outcome=OperationOutcome.CONNECTION_FAILED,
            payload=CapabilityReport(freshness=freshness),
        )
        retry = await flow.async_step_retry_ergo_wellness()
        assert retry["step_id"] == "retry_ergo_wellness"
        assert message in retry["description_placeholders"]["capabilities"]

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=CapabilityReport(device_found=True, connected=True, writable_count=1),
    )
    verify = await flow.async_step_verify_connection()
    assert verify["step_id"] == "verify_connection"
    assert "accepts no commands" not in verify["description_placeholders"]["capabilities"]
    assert (await flow.async_step_verify_connection({}))["type"] == FlowResultType.CREATE_ENTRY


async def test_setup_does_not_skip_the_probe_without_a_scanner(hass, monkeypatch):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    progress = AsyncMock()
    monkeypatch.setattr(flow, "async_step_setup_progress", progress)
    create_entry = AsyncMock()
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create_entry)
    await flow._finish_with_verify(
        {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_ERGO_WELLNESS}, "Bed"
    )
    progress.assert_awaited_once()
    create_entry.assert_not_awaited()


def test_shared_name_suggests_ergo_wellness_without_selecting_it():
    info = SimpleNamespace(
        name=f"Bedroom-{BED_ID}", service_uuids=[], manufacturer_data={}, address=ADDRESS
    )
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type == "agingplace"
    assert BED_TYPE_ERGO_WELLNESS in detected.ambiguous_types
    info.name = info.name.lower()
    assert BED_TYPE_ERGO_WELLNESS not in (detect_bed_type_detailed(info).ambiguous_types or ())


async def test_setup_probe_subscribes_without_writing_a_control():
    client = _client()
    await async_check_access(client, BED_ID)
    client.start_notify.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()


async def test_bluez_acknowledged_write_uses_characteristic_mtu_metadata():
    client = _client(mtu=23)
    client._backend = SimpleNamespace(_mtu_size=None, _acquire_mtu=AsyncMock())
    await async_check_access(client, BED_ID)
    client._backend._acquire_mtu.assert_not_awaited()
    client.start_notify.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "write,indicate,mtu,char_size,error",
    [
        (("read",), ("indicate",), 260, 257, "ergo_wellness_write_mode"),
        (("write", "write-without-response"), ("indicate",), 260, 257, "ergo_wellness_write_mode"),
        (("write",), ("notify",), 260, 257, "ergo_wellness_indications"),
        (("write",), ("notify", "indicate"), 260, 257, "ergo_wellness_indications"),
        (("write",), ("indicate",), 23, 257, "ergo_wellness_att_size"),
        (("write-without-response",), ("indicate",), 260, 20, "ergo_wellness_att_size"),
    ],
)
async def test_incompatible_links_never_write(write, indicate, mtu, char_size, error):
    client = _client(write, indicate, mtu=mtu, unacknowledged_size=char_size)
    controller = ErgoWellnessController(_coordinator(client), BED_ID, timed_modes=True)
    with pytest.raises(HomeAssistantError) as raised:
        await controller.start_notify()
    assert raised.value.translation_key == error
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("write,response", [("write", True), ("write-without-response", False)])
async def test_exact_write_mode_only_after_indication_setup(write, response):
    client = _client((write,))
    controller = ErgoWellnessController(_coordinator(client), BED_ID, timed_modes=True)
    subscribed = asyncio.Event()
    finish_subscribe = asyncio.Event()

    async def subscribe(*_args):
        subscribed.set()
        await finish_subscribe.wait()

    client.start_notify.side_effect = subscribe
    setup = asyncio.create_task(controller.start_notify())
    await subscribed.wait()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    finish_subscribe.set()
    await setup
    await controller.preset_flat()
    writer, indications = client.services[0].characteristics
    assert client.start_notify.await_args.args[0] is indications
    client.write_gatt_char.assert_awaited_once_with(
        writer, app.remote_frame("flat", BED_ID), response=response
    )


async def test_subscription_cannot_grant_readiness_to_a_retired_generation():
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=True)

    async def retire(*_args):
        coordinator.connection_generation += 1

    client.start_notify.side_effect = retire
    with pytest.raises(BedNotConnectedError):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    client.write_gatt_char.assert_not_awaited()


async def test_stale_queued_write_and_release_do_not_reach_a_replacement_link():
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=True)
    await controller.start_notify()
    async with controller.ble_lock:
        held = asyncio.create_task(controller.hold_control("foot_down", 1000))
        await asyncio.sleep(0)
        coordinator.connection_generation += 1
        coordinator.client = replacement = _client()
    with pytest.raises(BedNotConnectedError):
        await held
    client.write_gatt_char.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("cover_stop", [False, True])
async def test_public_stop_does_not_write_to_a_replacement_link(
    hass, mock_config_entry_data, monkeypatch, cover_stop
):
    entry = MockConfigEntry(
        domain=DOMAIN, data={**mock_config_entry_data, CONF_BED_TYPE: BED_TYPE_ERGO_WELLNESS}
    )
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = old_client = _client()
    coordinator._controller = controller = ErgoWellnessController(
        coordinator, BED_ID, timed_modes=False
    )
    await controller.start_notify()
    reconnect = AsyncMock()
    monkeypatch.setattr(coordinator, "async_ensure_connected", reconnect)

    async with coordinator._command_lock:
        if cover_stop:
            stop = asyncio.create_task(
                coordinator.async_stop_motor(lambda control: control.stop_all(), "back")
            )
        else:
            stop = coordinator.admit_stop_command()
        await asyncio.sleep(0)
        old_client.is_connected = False
        coordinator._position_connection_generation += 1
        coordinator._client = replacement = _client()
        coordinator._controller = new_controller = ErgoWellnessController(
            coordinator, BED_ID, timed_modes=False
        )
        await new_controller.start_notify()
    await stop
    old_client.write_gatt_char.assert_not_awaited()
    replacement.write_gatt_char.assert_not_awaited()
    reconnect.assert_not_awaited()


async def test_motor_covers_and_remote_buttons_send_their_own_app_keys():
    client = _client()
    controller = ErgoWellnessController(_coordinator(client), BED_ID, timed_modes=False)
    await controller.start_notify()
    assert [
        (spec.key, spec.hold.up_control, spec.hold.down_control)
        for spec in controller.motor_control_specs
    ] == [
        ("back", "head_up", "head_down"),
        ("legs", "foot_up", "foot_down"),
        ("head_extension", "head_out", "head_in"),
        ("lumbar", "waist_out", "waist_in"),
    ]
    for action, word in (
        ("head_up", 1),
        ("head_down", 2),
        ("foot_up", 4),
        ("foot_down", 8),
        ("head_out", 16),
        ("head_in", 32),
        ("waist_out", 64),
        ("waist_in", 128),
    ):
        await controller.hold_control(action, 1)
        held, released = (
            json.loads(call.args[1])["cmd"] for call in client.write_gatt_char.await_args_list[-2:]
        )
        assert held == {"ctrm": 0, "key": f"{word:08x}", "keykt": 1, "km": 5}
        assert released == {"ctrm": 0, "key": "00000000", "keykt": 0, "km": 1}
    for press, word in (
        (controller.massage_head_toggle, 0x800),
        (controller.massage_mode_step, 0x200),
        (controller.massage_foot_toggle, 0x400),
        (controller.lights_toggle, 0x20000),
        (lambda: controller.preset_memory(1), 0x2000),
        (controller.preset_zero_g, 0x1000),
        (lambda: controller.preset_memory(2), 0x4000),
        (lambda: controller.preset_memory(3), 0x10000),
        (controller.preset_flat, 0x8000000),
    ):
        client.write_gatt_char.reset_mock()
        await press()
        client.write_gatt_char.assert_awaited_once()
        assert json.loads(client.write_gatt_char.await_args.args[1])["cmd"] == {
            "ctrm": 1,
            "key": f"{word:08x}",
            "keykt": 0,
            "km": 1,
        }


async def test_cancelled_hold_drains_an_inflight_frame_before_a_single_release():
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=False)
    await controller.start_notify()
    trace = []
    first_submitted = asyncio.Event()
    finish_first = asyncio.Event()

    async def write(_char, frame, **_kwargs):
        trace.append(("submit", frame))
        if len(trace) == 1:
            first_submitted.set()
            await finish_first.wait()
        trace.append(("finish", frame))

    client.write_gatt_char.side_effect = write
    held = asyncio.create_task(controller.hold_control("head_out", 9000))
    await first_submitted.wait()
    coordinator.cancel_command.set()
    held.cancel()
    await asyncio.sleep(0)
    assert client.write_gatt_char.await_count == 1
    finish_first.set()
    with pytest.raises(asyncio.CancelledError):
        await held
    move, release = app.remote_frame("head_out", BED_ID), app.remote_frame("release", BED_ID)
    assert trace == [("submit", move), ("finish", move), ("submit", release), ("finish", release)]


async def test_stalled_write_releases_the_lane_and_ends_the_hold(monkeypatch):
    monkeypatch.setattr(runtime, "_WRITE_TIMEOUT", 0.01)
    client = _client()
    controller = ErgoWellnessController(_coordinator(client), BED_ID, timed_modes=False)
    await controller.start_notify()

    async def write(_char, frame, **_kwargs):
        if frame == app.remote_frame("head_up", BED_ID):
            await asyncio.Future()

    client.write_gatt_char.side_effect = write
    with pytest.raises(TimeoutError):
        await controller.hold_control("head_up", 9000)
    await controller.preset_flat()
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.remote_frame(action, BED_ID) for action in ("head_up", "release", "flat")
    ]


async def test_settings_and_timed_controls_do_not_inherit_dawn_house_features(caplog):
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=False)
    await controller.start_notify()
    assert {spec.key for spec in controller.controller_button_specs} == {"ergo_wellness_self_check"}
    with pytest.raises(HomeAssistantError):
        await controller.start_timed_mode("sleep")
    assert {spec.key for spec in controller.controller_state_sensor_specs} == {
        "ergo_wellness_heart_rate", "ergo_wellness_breathing_rate",
        "ergo_wellness_body_movement_count", "ergo_wellness_self_check_status",
    }
    assert not controller.supports_memory_programming
    assert not controller.supports_single_address_pairing
    assert not controller.startup_verifies_control_access
    assert controller.massage_timer_options == list(range(1, 61))
    assert not controller.massage_timer_can_turn_off
    assert controller.light_timer_options == [f"{minutes} min" for minutes in range(1, 31)]
    for bad in (0, 61, 1.5, True):
        with pytest.raises(HomeAssistantError):
            await controller.set_massage_timer(bad)
    client.write_gatt_char.assert_not_awaited()
    await controller.set_massage_timer(60)
    await controller.set_light_timer("30 min")
    await controller.set_brightness(99)
    assert [json.loads(call.args[1])["cmd"] for call in client.write_gatt_char.await_args_list] == [
        {"bright": 0, "cmd": 16, "dummy": 0, "key": "00000000", "massagT": 3600},
        {"bright": 0, "cmd": 17, "dummy": 0, "key": "00000000", "massagT": 1800},
        {"B": 0, "G": 0, "R": 0, "bright": 8, "cmd": 187, "dummy": 0, "key": "00000000"},
    ]
    # A synthetic mode or telemetry indication cannot create entity state.
    coordinator.handle_controller_state_updates.reset_mock()
    capture = Mock()
    controller.set_raw_notify_callback(capture)
    sender, callback = client.start_notify.await_args.args
    payload = b'{"data":{"timer":45,"key":"0x20000000"}}'
    with caplog.at_level("DEBUG", logger="custom_components.adjustable_bed.beds.base"):
        callback(sender, bytearray(payload))
    assert payload.hex() not in caplog.text
    assert f"{len(payload)} bytes" in caplog.text
    capture.assert_called_once_with(TRANSPORT.notify_uuid, payload)
    coordinator.connection_generation += 1
    callback(sender, bytearray(payload))
    assert capture.call_count == 1
    coordinator.handle_controller_state_updates.assert_not_called()

    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=True)
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    for spec in controller.controller_button_specs:
        if not spec.requires_confirmation:
            await spec.press_fn(controller)
    await controller.preset_flat()
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.remote_frame(action, BED_ID) for action in (*app.TIMED_MODES, "flat")
    ]


async def test_self_check_requires_confirmation_and_uses_frozen_order():
    client = _client()
    controller = ErgoWellnessController(_coordinator(client), BED_ID, timed_modes=False)
    await controller.start_notify()
    spec = next(spec for spec in controller.controller_button_specs if spec.key == "ergo_wellness_self_check")
    assert spec.enforce_confirmation and spec.requires_confirmation and spec.hold is None
    with pytest.raises(HomeAssistantError):
        await spec.press_fn(controller)
    client.write_gatt_char.assert_not_awaited()
    assert spec.confirmed_press_fn is not None
    await spec.confirmed_press_fn(controller)
    assert client.write_gatt_char.await_args.args[1] == (
        b'{"code":4,"dvid":"KSWF19S123456789","cmd":{"key":"00400000","km":2}}'
    )


async def test_support_capture_masks_private_json_indications(hass):
    MockConfigEntry(domain=DOMAIN, data={CONF_ERGO_WELLNESS_BED_ID: BED_ID}).add_to_hass(hass)
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    payloads = (
        b'{"data":{"timer":45,"key":"0x20000000"}}',
        json.dumps({"data": {"name": f"Bedroom-{BED_ID}"}}).encode(),
        json.dumps({"data": {"name": f"Bedroom-{BED_ID}"}}).replace("123456789", "\\u003123456789").encode(),
        b'{"dvid":"private","data":{"timer":45}}',
        b'{"data":{"name":"' + BED_ID.encode() + b'","name":"Bedroom"}}',
        b'{"data":{"incomplete"',
    )
    for payload in payloads:
        await runner._handle_notification(TRANSPORT.notify_uuid, payload)
    assert [notification.data_hex for notification in runner._notifications] == [
        payloads[0].hex(), REDACTED, REDACTED, REDACTED, REDACTED, REDACTED,
    ]


@pytest.mark.parametrize("route", ("configured", "raw_configured", "raw_dawn_house", "raw_unknown"))
async def test_support_capture_only_exports_exact_timer_replies_for_wellness(hass, caplog, route):
    other_address = "AA:BB:CC:DD:EE:01"
    coordinator = None
    if route == "configured":
        coordinator = _coordinator(_client())
        coordinator.bed_type = BED_TYPE_ERGO_WELLNESS
    saved_address = ADDRESS.lower() if route == "raw_configured" else other_address
    MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: saved_address,
            CONF_BED_TYPE: BED_TYPE_ERGO_WELLNESS,
            CONF_ERGO_WELLNESS_BED_ID: BED_ID,
        },
    ).add_to_hass(hass)
    if route == "raw_dawn_house":
        MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: "agingplace"},
        ).add_to_hass(hass)

    runner = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coordinator)
    timer = INDICATIONS[0][1]
    telemetry = INDICATIONS[5][1]
    payloads = (
        timer,
        telemetry,
        b'{"data":{"hr":"sensitive-reading","lb":0}}',
        b'{"di":"unrelated-identifier","data":{"timer":45,"key":"0x20000000"}}',
        b'{"data":{"timer":45,"key":"0x20000000","hr":62}}',
        b'{"data":{"si":1,"hr":62',
    )
    with caplog.at_level("DEBUG", logger="custom_components.adjustable_bed.ble_diagnostics"):
        for payload in payloads:
            if route == "configured":
                runner._raw_notify_callback(TRANSPORT.notify_uuid, payload)
            else:
                runner._notification_handler_sync(
                    TRANSPORT.notify_uuid, object(), bytearray(payload)
                )
        await asyncio.gather(*runner._background_tasks)

    protected = route in ("configured", "raw_configured")
    secret_payloads = payloads[1:] if protected else payloads[-1:]
    assert [item.data_hex for item in runner._notifications] == [
        REDACTED if payload in secret_payloads else payload.hex() for payload in payloads
    ]
    summary = runner._build_notification_summary()["by_characteristic"][TRANSPORT.notify_uuid]
    assert summary["count"] == len(payloads)
    assert summary["observed_payload_lengths"] == sorted({len(payload) for payload in payloads})
    assert timer.decode() in summary["ascii_previews"]
    for payload in secret_payloads:
        assert payload.hex() not in json.dumps(summary)
        assert payload.decode()[:45] not in "\n".join(summary["ascii_previews"])
        assert payload.hex() not in caplog.text


@pytest.mark.parametrize(("uuid", "payload"), [
    (TRANSPORT.notify_uuid, INDICATIONS[5][1]),
    (TRANSPORT.write_uuid, b'{"dvid":"example-bed-id","code":1}'),
])
async def test_raw_capture_hides_wellness_readback(hass, uuid, payload):
    MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_ERGO_WELLNESS,
            CONF_ERGO_WELLNESS_BED_ID: BED_ID,
        },
    ).add_to_hass(hass)
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    runner._client = SimpleNamespace(
        is_connected=True, read_gatt_char=AsyncMock(return_value=payload)
    )
    info = CharacteristicInfo(uuid, 4, ["read"])

    await runner._read_characteristic(info.uuid, info, runner._client)

    assert info.read_result == {"hex": REDACTED, "length": len(payload), "ascii_preview": None}


async def test_indication_counts_are_scoped_to_the_current_subscription():
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=False)
    timer = bytearray(INDICATIONS[0][1])
    telemetry = bytearray(INDICATIONS[5][1])

    async def early_indication(sender, callback):
        callback(sender, telemetry)

    client.start_notify.side_effect = early_indication
    await controller.start_notify()
    expected = {"timer_shape_frames": 0, "telemetry_shape_frames": 0}
    assert controller.protocol_diagnostics == expected
    sender, old_callback = client.start_notify.await_args.args
    old_callback(SimpleNamespace(handle=sender.handle), telemetry)
    assert controller.protocol_diagnostics == expected
    old_callback(sender, timer)
    old_callback(sender, telemetry)
    assert controller.protocol_diagnostics == {"timer_shape_frames": 1, "telemetry_shape_frames": 1}
    coordinator.connection_generation += 1
    old_callback(sender, telemetry)
    assert controller.protocol_diagnostics == {}

    await controller.start_notify()
    assert controller.protocol_diagnostics == expected
    old_callback(sender, timer)
    assert controller.protocol_diagnostics == expected
    sender, callback = client.start_notify.await_args.args
    callback(sender, timer)
    assert controller.protocol_diagnostics == {"timer_shape_frames": 1, "telemetry_shape_frames": 0}
    coordinator.address = "AA:BB:CC:DD:EE:01"
    callback(sender, telemetry)
    assert controller.protocol_diagnostics == {}
    controller.on_disconnect()
    assert controller.protocol_diagnostics == {}
    assert all(
        update.value is None for update in coordinator.handle_controller_state_updates.call_args.args
    )
    client.write_gatt_char.assert_not_awaited()


async def test_sleep_and_timer_updates_follow_side_occupancy_and_disconnect(monkeypatch):
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=True, dual_readings=True)
    now = datetime(2026, 12, 5, 8, tzinfo=UTC)
    monkeypatch.setattr("homeassistant.util.dt.utcnow", lambda: now)
    await controller.start_notify()
    sender, receive = client.start_notify.await_args.args

    def update(payload: bytes):
        receive(sender, bytearray(payload))
        return {item.key: item.value for item in coordinator.handle_controller_state_updates.call_args.args}

    assert update(INDICATIONS[5][1]) == {
        "ergo_wellness_left_bed_presence": True,
        "ergo_wellness_left_heart_rate": 62,
        "ergo_wellness_left_breathing_rate": 15,
        "ergo_wellness_left_body_movement_count": 1,
    }
    assert update(INDICATIONS[6][1]) == {
        "ergo_wellness_right_bed_presence": False,
        "ergo_wellness_right_heart_rate": None,
        "ergo_wellness_right_breathing_rate": None,
        "ergo_wellness_right_body_movement_count": 0,
    }
    assert update(INDICATIONS[0][1]) == {
        "ergo_wellness_circulation_ends": now + timedelta(seconds=45),
    }
    assert update(INDICATIONS[1][1]) == {
        "ergo_wellness_circulation_ends": None,
        "ergo_wellness_sleep_ends": None,
        "ergo_wellness_relax_ends": None,
    }
    await controller.stop_notify()
    assert coordinator.handle_controller_state_updates.call_args.args[0].key == "ergo_wellness_right_bed_presence"
    assert coordinator.handle_controller_state_updates.call_args.args[0].value is None



async def test_movement_count_follows_the_live_view():
    # followup-20261203 ANALYSIS.md:60: with lb=0, exactly bm=4 counts one movement.
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=False)
    await controller.start_notify()
    sender, receive = client.start_notify.await_args.args

    def count(bm: int, lb: int = 0) -> object:
        payload = b'{"data":{"si":0,"hr":60,"br":14,"bm":%d,"lb":%d}}' % (bm, lb)
        receive(sender, bytearray(payload))
        updates = coordinator.handle_controller_state_updates.call_args.args
        return next(u.value for u in updates if u.key == "ergo_wellness_body_movement_count")

    assert [count(4), count(3), count(4), count(4, lb=1), count(0)] == [1, 1, 2, 2, 2]
    await controller.stop_notify()
    await controller.start_notify()
    sender, receive = client.start_notify.await_args.args
    assert count(4) == 1


async def test_self_check_status_follows_the_diagnostic_screen():
    # ANALYSIS.md:270: 1 <= chkStatu < 49152 starts or updates a run; 49152+ ends it.
    client = _client()
    coordinator = _coordinator(client)
    controller = ErgoWellnessController(coordinator, BED_ID, timed_modes=False)
    await controller.start_notify()
    sender, receive = client.start_notify.await_args.args
    states = []
    coordinator.handle_controller_state_updates.side_effect = lambda *updates: states.extend(
        u.value for u in updates if u.key == "ergo_wellness_self_check_status"
    )
    for status in (49152, 0, 1, 300, 49152, 49153):
        receive(sender, bytearray(b'{"chkStatu":%d,"headPlus":9,"data":{}}' % status))
    assert states == ["running", "running", "complete"]
