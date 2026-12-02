"""Calma's frozen vectors, discovery and session-local write timing."""

import asyncio
import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.calma import ALARM_ENABLED, ALARM_TIME, CalmaController
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.command_scheduler import CommandIntent, DeviceCommandScheduler
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import calma
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_sleeptime import _client
from tests.test_vmatbasic_public import close, invoke

_VECTORS = {
    vector_id: (bytes.fromhex(frame), expected)
    for vector_id, frame, *expected in json.loads(
        Path(__file__).with_name("fixtures").joinpath("calma_vectors.json").read_text()
    )
}
FROZEN = tuple(
    _VECTORS[key][0].hex() for key in ("head-up", "head-down", "foot-up", "foot-down", "stop")
)
SUNDAY = datetime(2026, 11, 29, 6, 30, 51, tzinfo=UTC)


def test_frozen_frames():
    assert tuple(codec.frame40(key) for key in (*calma.MOVEMENT.values(), calma.STOP)) == tuple(
        bytes.fromhex(frame) for frame in FROZEN
    )


@pytest.mark.parametrize("suffix", [b"\0\0", b"\0\1", b"\0\x31", b"\0\2", b"\0\4"])
def test_discovery_offers_explicit_app_choice(suffix):
    info = _make_service_info(manufacturer_data={31: b"DOT\x01\x05", 65534: b"DOT" + suffix + b"x"})
    result = detect_bed_type_detailed(info)
    assert "calma" in (result.bed_type, *(result.ambiguous_types or ()))
    assert _confident_auto_detect(result) != "calma"


@pytest.mark.parametrize("payload", [b"DOT\0", b"DOT\0\x03", b"DOT\x01\x05", b"DOX\0\0"])
def test_unknown_discovery_payload(payload):
    assert not calma.matches_advertisement({65534: payload})


@pytest.mark.parametrize(
    ("advertised", "platform", "payload", "offered"),
    [
        ("sMaRtBeD5", "sMaRtBeD5", b"xDOT\0\0", True),
        ("SMARTBED", "SMARTBED4-Room", b"xDOT\0\x04", True),
        ("SmArTbEd94", "SMARTBED94", b"DOT\0\0", False),
        ("SMARTBED", "SMARTBED94", b"DOT\0\0", False),
        ("star254205", "Remembered", b"DOT\0\0", False),
        ("SMARTBED4", "SMARTBED4", b"", False),
        ("Other", "Other", b"xDOT\0\0", False),
    ],
)
def test_selector_preserves_safe_discovery(advertised, platform, payload, offered):
    info = _make_service_info(
        name=platform, service_uuids=[const.NORDIC_UART_SERVICE_UUID],
        manufacturer_data={65534: payload},
    )
    info.advertisement.local_name = advertised
    result = detect_new_bed(info)
    assert ("calma" in (result.bed_type, *(result.ambiguous_types or ()))) is offered
    assert _confident_auto_detect(result) != "calma"


def test_classifier_name_only_extends_an_exact_case_prefix():
    assert calma.receiver_name("SMARTBED", "smartbed4-Room") == "SMARTBED"
    assert calma.receiver_name(None, "sMaRtBeD0") == "SMARTBED0"
    assert calma.receiver_name("Other", "SMARTBED94") == "OTHER"


@pytest.mark.parametrize("name", ["SmArTbEd94", "star254205"])
async def test_factory_rejects_known_other_receiver_even_on_valid_uart(name):
    coordinator = _FactoryCoordinator()
    coordinator.client = _client()
    with pytest.raises(BedNotConnectedError) as error:
        await create_controller(
            coordinator, const.BED_TYPE_CALMA, "auto", coordinator.client,
            device_name="Remembered", advertisement_local_name=name,
        )
    assert error.value.translation_key == "calma_incompatible_receiver"
    coordinator.client.start_notify.assert_not_awaited()
    coordinator.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("wrong_service", [False, True])
async def test_rejects_wrong_gatt_role(wrong_service):
    coordinator = _FactoryCoordinator()
    coordinator.client = (
        _client(service_uuid="180a") if wrong_service else _client(write_property="write")
    )
    controller = CalmaController(coordinator)
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    coordinator.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("reconnect", [False, True])
async def test_release_waits_for_busy_write_and_uses_original_link(reconnect):
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)
    submitted = []

    async def write(characteristic, data, *, response):
        assert not response
        submitted.append((round(asyncio.get_running_loop().time() * 1000), data))
        if len(submitted) == 1:
            await asyncio.sleep(0.16)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await asyncio.sleep(0.035)
        movement = asyncio.create_task(controller.hold_control("motor_1_out", 1000))
        await asyncio.sleep(0.09)
        if reconnect:
            coordinator.client = _client()
            await controller.async_discover_capabilities()
        movement.cancel()
        with pytest.raises(asyncio.CancelledError):
            await movement

    assert submitted == (
        [(100, bytes.fromhex(FROZEN[0]))]
        if reconnect
        else [(100, bytes.fromhex(FROZEN[0])), (300, bytes.fromhex(FROZEN[-1]))]
    )
    if reconnect:
        coordinator.client.write_gatt_char.assert_not_awaited()


async def test_stop_discards_replacement_and_reuses_the_active_holds_release():
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)
    scheduler = DeviceCommandScheduler("Calma")
    lane = asyncio.Lock()
    wrote = asyncio.Event()
    sent = []

    async def write(_characteristic, data, *, response):
        assert not response
        sent.append(data)
        wrote.set()
        if len(sent) == 1:
            await asyncio.sleep(0.16)

    async def move(context, control):
        async with lane:
            coordinator.cancel_command = context.cancel_event
            await controller.hold_control(control, 1000)

    async def stop(context):
        async with lane:
            coordinator.cancel_command = context.cancel_event
            await controller.stop_all()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        active = asyncio.create_task(
            scheduler.execute(CommandIntent(lambda ctx: move(ctx, "motor_1_out")))
        )
        await wrote.wait()
        replacement = asyncio.create_task(
            scheduler.execute(CommandIntent(lambda ctx: move(ctx, "motor_2_in")))
        )
        await asyncio.sleep(0)
        await scheduler.admit_stop(stop)
        await asyncio.gather(active, replacement)

    assert sent == [bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])]


def test_public_discovery_keeps_unnamed_dot_and_confident_routes():
    manufacturer = {65534: b"DOT\0\1"}
    unnamed = _make_service_info(
        name="AA:BB:CC:DD:EE:FF",
        service_uuids=[const.NORDIC_UART_SERVICE_UUID],
        manufacturer_data=manufacturer,
    )
    result = detect_new_bed(unnamed)
    assert result.bed_type == "calma"
    assert _confident_auto_detect(result) is None

    named = _make_service_info(name="Jiecang", service_uuids=[const.NORDIC_UART_SERVICE_UUID])
    baseline = detect_new_bed(named)
    assert _confident_auto_detect(baseline) is not None
    named.manufacturer_data = manufacturer
    result = detect_new_bed(named)
    assert "calma" in (result.ambiguous_types or ())
    assert _confident_auto_detect(result) == _confident_auto_detect(baseline)


@pytest.mark.parametrize("stalled", [0, -1], ids=["movement", "stop"])
async def test_stalled_write_is_bounded_and_cleanup_runs(stalled):
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)
    frames = []

    async def write(_char, data, *, response):
        frames.append(data)
        if data == bytes.fromhex(FROZEN[stalled]):
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        start = asyncio.get_running_loop().time()
        with pytest.raises(TimeoutError):
            await controller.hold_control("motor_1_out", 110)
        assert asyncio.get_running_loop().time() - start < 1.4

    assert frames == [bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])]


async def test_timed_move_at_tick_boundary_reports_missed_movement(hass):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    client = coordinator.client
    try:
        with virtual_clock():
            await coordinator.controller.async_discover_capabilities()
            with pytest.raises(BedCommandTimedOutError):
                await invoke(
                    hass, [(coordinator, const.SIDE_BOTH)], "timed_move",
                    motor="motor_1", direction="up", duration_ms=100,
                )
        client.write_gatt_char.assert_awaited_once()
        assert client.write_gatt_char.await_args.args[1] == bytes.fromhex(FROZEN[-1])
    finally:
        await close(coordinator)


@pytest.mark.parametrize("reset_frame", [FROZEN[0], FROZEN[-1]], ids=["movement", "stop"])
async def test_timed_move_reports_submitted_reset_after_session_changes(hass, reset_frame):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    original = coordinator.client
    successor = _client()

    async def reset(_char, data, *, response):
        if data != bytes.fromhex(reset_frame):
            return
        coordinator._client = successor
        await coordinator.controller.async_discover_capabilities()
        raise ConnectionResetError("original backend write reset")

    original.write_gatt_char.side_effect = reset
    try:
        with virtual_clock():
            await coordinator.controller.async_discover_capabilities()
            with pytest.raises(ConnectionResetError, match="original backend write reset"):
                await invoke(
                    hass, [(coordinator, const.SIDE_BOTH)], "timed_move",
                    motor="motor_1", direction="up", duration_ms=150,
                )
        expected = [FROZEN[0]] if reset_frame == FROZEN[0] else [FROZEN[0], FROZEN[-1]]
        assert [call.args[1] for call in original.write_gatt_char.await_args_list] == [
            bytes.fromhex(frame) for frame in expected
        ]
        successor.write_gatt_char.assert_not_awaited()
    finally:
        await close(coordinator)


@pytest.mark.parametrize("successor", [False, True])
async def test_release_handles_client_change_while_waiting_for_write_lock(successor):
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)

    async def write(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[-1]):
            raise ConnectionError("captured link write failed")

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        movement = asyncio.create_task(controller.hold_control("motor_1_out", 110))
        await asyncio.sleep(0.15)
        async with controller._ble_lock:
            await asyncio.sleep(0.08)
            if successor:
                coordinator.client = _client()

        if successor:
            await movement
            coordinator.client.write_gatt_char.assert_not_awaited()
            client.write_gatt_char.assert_awaited_once()
        else:
            with pytest.raises(ConnectionError, match="captured link write failed"):
                await movement


def _receiver(hass, address):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            CONF_ADDRESS: address,
            CONF_NAME: "Calma",
            const.CONF_BED_TYPE: const.BED_TYPE_CALMA,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = _client()
    coordinator._controller = CalmaController(coordinator)
    return coordinator


@pytest.mark.parametrize(
    ("vector", "action", "argument", "attempts"),
    [
        ("flat", "preset_flat", (), 1),
        ("recall-m1", "preset_memory", (1,), 1),
        ("recall-m2", "preset_memory", (2,), 1),
        ("recall-zg", "preset_zero_g", (), 1),
        ("recall-as", "preset_anti_snore", (), 1),
        ("recall-tv", "preset_tv", (), 1),
        ("save-m1", "program_memory", (1,), 55),
        ("save-m2", "program_memory", (2,), 55),
        ("save-zg", "calma_save_zero_g", (), 55),
        ("save-as", "calma_save_anti_snore", (), 55),
        ("save-tv", "calma_save_tv", (), 55),
        ("reset-memory", "calma_reset_memory", (), 55),
    ],
)
async def test_frozen_presets_on_sender_ticks(vector, action, argument, attempts):
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)
    frames = []

    async def write(_char, data, *, response):
        assert not response
        frames.append((round(asyncio.get_running_loop().time() * 1000), data))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        if action.startswith("calma_"):
            spec = next(spec for spec in controller.controller_button_specs if spec.key == action)
            assert spec.hold is None
            assert spec.enforce_confirmation is (action == "calma_reset_memory")
            await spec.press_fn(controller)
        else:
            await getattr(controller, action)(*argument)

    assert frames == [(100 * (index + 1), _VECTORS[vector][0]) for index in range(attempts)]


async def test_cancelled_memory_save_drops_queued_attempts(hass):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    controller = coordinator.controller
    try:
        with virtual_clock():
            await controller.async_discover_capabilities()
            save = asyncio.create_task(controller.program_memory(1))
            await asyncio.sleep(0.35)
            coordinator.cancel_command.set()
            await save
        assert [call.args[1] for call in coordinator.client.write_gatt_char.await_args_list] == [
            _VECTORS["save-m1"][0]
        ] * 3
    finally:
        await close(coordinator)


@pytest.mark.parametrize(
    ("vector", "now"),
    [("clock-sun", SUNDAY), ("clock-tue", datetime(2026, 12, 1, 15, 7, 8, tzinfo=UTC))],
)
def test_frozen_clock_vector(vector, now):
    assert calma.clock_frame(now) == _VECTORS[vector][0]


@pytest.mark.parametrize("vector", ["rx-alarm", "rx-light", "rx-status"])
def test_frozen_notifications(vector):
    frame, (expected,) = _VECTORS[vector]
    report = codec.parse_calma_feedback(frame)
    if vector == "rx-alarm":
        assert {"alarm": 0, **asdict(report)} == expected
    elif vector == "rx-light":
        assert {"light": report} == expected
    else:
        assert asdict(report) == expected
    assert codec.parse_calma_feedback(frame[:-1]) is None
    assert codec.parse_calma_feedback(b"\x05" + frame[1:]) is None


async def test_startup_and_reconnect_subscribe_before_clock_and_query(hass):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    controller = coordinator.controller
    old_client = coordinator.client
    events = []

    async def subscribe(_char, _callback):
        events.append(("notify", round(asyncio.get_running_loop().time() * 1000)))
        await asyncio.sleep(0.035)

    async def write(_char, data, *, response):
        assert not response
        events.append((data, round(asyncio.get_running_loop().time() * 1000)))

    try:
        with virtual_clock(), patch(
            "custom_components.adjustable_bed.beds.calma.dt_util.now", return_value=SUNDAY,
        ):
            for client in (old_client, _client()):
                coordinator._client = client
                client.start_notify.side_effect = subscribe
                client.write_gatt_char.side_effect = write
                await controller.async_discover_capabilities()
                await controller.async_on_connect(coordinator)
        assert events == [
            ("notify", 0), (_VECTORS["clock-sun"][0], 135), (_VECTORS["alarm-read"][0], 635),
            ("notify", 635), (_VECTORS["clock-sun"][0], 770), (_VECTORS["alarm-read"][0], 1270),
        ]
        assert controller.supports_clock_sync
    finally:
        await close(coordinator)


@pytest.mark.parametrize(
    ("vector", "cached", "enabled", "action", "time", "weekdays", "changed_alarm_byte"),
    [
        ("alarm-enable-as", False, True, "anti_snore", "06:30:00", ["sunday"], None),
        ("alarm-enable-flat", False, True, "flat", "23:59:00", ["saturday"], None),
        ("alarm-enable-flat", False, True, "flat", "23:59:00", ["saturday"], 4),
        ("alarm-enable-flat", False, True, "flat", "23:59:00", ["saturday"], 5),
        ("alarm-disable", True, False, None, None, [], None),
        ("alarm-disable-empty", False, False, None, None, [], None),
    ],
)
async def test_shared_alarm_action_sends_and_verifies_frozen_settings(
    hass, vector, cached, enabled, action, time, weekdays, changed_alarm_byte,
):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    controller, client = coordinator.controller, coordinator.client
    frames = []
    expected = _VECTORS[vector][0]
    query = _VECTORS["alarm-read"][0]
    report = b"\xa5\x0c\0\0" + expected[2:6] + b"\0" + expected[7:8] + bytes(7)

    async def write(_char, data, *, response):
        assert not response
        frames.append(data)
        if data == _VECTORS["clock-sun"][0]:
            old = bytearray(report if action == "flat" else _VECTORS["rx-alarm"][0])
            if action != "flat":
                old[9] = 0
            client.start_notify.await_args.args[1](None, old)
        if data == (expected if enabled else query):
            # The app accepts eligible feedback before its delayed query. The query still runs.
            feedback = bytearray(report)
            if changed_alarm_byte is not None:
                feedback[changed_alarm_byte] = 0x81 if changed_alarm_byte == 4 else 4
            client.start_notify.await_args.args[1](None, feedback)

    fields = {
        "time": time, "wake_action": action, "weekdays": weekdays,
        "confirm_custom_position": True,
    } if enabled else {}
    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock(), patch(
            "custom_components.adjustable_bed.beds.calma.dt_util.now", return_value=SUNDAY,
        ):
            await controller.async_discover_capabilities()
            await controller.start_notify()
            if cached:
                client.start_notify.await_args.args[1](None, bytearray(_VECTORS["rx-alarm"][0]))
            if action == "anti_snore":
                with pytest.raises(ServiceValidationError) as error:
                    await invoke(
                        hass, [(coordinator, const.SIDE_BOTH)], "set_alarm", enabled=True,
                        **{**fields, "confirm_custom_position": False},
                    )
                assert error.value.translation_key == "alarm_confirmation_required"
                assert frames == []
            if changed_alarm_byte is not None:
                with pytest.raises(ServiceValidationError) as error:
                    await invoke(hass, [(coordinator, const.SIDE_BOTH)], "set_alarm", enabled=enabled, **fields)
                assert error.value.translation_key == "calma_alarm_not_confirmed"
            else:
                await invoke(hass, [(coordinator, const.SIDE_BOTH)], "set_alarm", enabled=enabled, **fields)
        assert frames == ([_VECTORS["clock-sun"][0]] if enabled else []) + [expected, query]
        assert coordinator.controller_state.get(ALARM_ENABLED) is enabled
        assert coordinator.controller_state.get(ALARM_TIME) == f"{expected[4]:02}:{expected[5]:02}"
    finally:
        await close(coordinator)


@pytest.mark.parametrize("mismatch", [False, True])
async def test_alarm_reply_timeout_and_mismatch_are_reported(hass, mismatch):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    controller, client = coordinator.controller, coordinator.client
    alarm = AlarmRequest(enabled=False, reference_time=SUNDAY)

    async def write(_char, data, *, response):
        if mismatch and data == _VECTORS["alarm-read"][0]:
            client.start_notify.await_args.args[1](None, bytearray(_VECTORS["rx-alarm"][0]))

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            await controller.async_discover_capabilities()
            await controller.start_notify()
            with pytest.raises(ServiceValidationError if mismatch else TimeoutError):
                await controller.configure_alarm(alarm)
            assert asyncio.get_running_loop().time() == pytest.approx(0.6 if mismatch else 5.5)
    finally:
        await close(coordinator)


@pytest.mark.parametrize("receiver_toggles", [False, True])
async def test_light_query_and_toggle_use_reported_state(hass, receiver_toggles):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    controller, client = coordinator.controller, coordinator.client
    toggle, query = (_VECTORS[key][0] for key in ("light-toggle", "light-read"))
    frames = []
    on = False

    async def write(_char, data, *, response):
        nonlocal on
        frames.append(data)
        if data == toggle:
            if receiver_toggles:
                on = not on
            else:
                return
        elif receiver_toggles and len(frames) > 1:
            # The status arrived during the toggle write, before the refresh.
            return
        reply = bytearray(_VECTORS["rx-light"][0])
        reply[13] = int(on)
        client.start_notify.await_args.args[1](None, reply)

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            await controller.async_discover_capabilities()
            await controller.start_notify()
            await controller.lights_on()
            assert frames == [query, toggle, query]
            assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is receiver_toggles
            if receiver_toggles:
                await controller.lights_on()
                await controller.lights_off()
                assert frames == [query, toggle, query, toggle, query]
                assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
    finally:
        await close(coordinator)


async def test_session_deduplication_keeps_old_subscriptions_out():
    coordinator = _FactoryCoordinator()
    coordinator.client = _client()
    coordinator.handle_controller_state_updates = MagicMock(
        side_effect=lambda *updates: coordinator.controller_state.update(
            (update.key, update.value) for update in updates
        )
    )
    controller = CalmaController(coordinator)
    status_frame = bytearray(_VECTORS["rx-status"][0])
    alarm_frame = bytearray(_VECTORS["rx-alarm"][0])
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        old = coordinator.client.start_notify.await_args.args[1]
        old(None, status_frame)
        await asyncio.sleep(0.19)
        old(None, status_frame)
        assert coordinator.handle_controller_state_updates.call_count == 1
        await asyncio.sleep(0.02)
        old(None, status_frame)
        assert coordinator.handle_controller_state_updates.call_count == 2
        assert controller.protocol_diagnostics["bed_status"]["timer_bucket"] == 2

        coordinator.client = _client()
        await controller.async_discover_capabilities()
        await controller.start_notify()
        old(None, alarm_frame)
        assert coordinator.handle_controller_state_updates.call_count == 3
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        assert controller.protocol_diagnostics == {}
        coordinator.client.start_notify.await_args.args[1](None, status_frame)
        assert coordinator.handle_controller_state_updates.call_count == 4


@pytest.mark.parametrize("successor, stop_times_out", [(False, False), (True, False), (False, True)])
async def test_paired_abort_releases_original_once_and_never_writes_to_successor(
    hass, successor, stop_times_out
):
    left = _receiver(hass, "AA:BB:CC:DD:EE:01")
    right = _receiver(hass, "AA:BB:CC:DD:EE:02")
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "calma-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT,
    )
    original = left.client
    wrote = asyncio.Event()

    async def write_left(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[0]):
            if successor:
                left._client = _client()
                await left.controller.async_discover_capabilities()
            wrote.set()

    async def write_right(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[0]):
            await wrote.wait()
            raise BleakError("right motor write failed")
        if stop_times_out:
            await asyncio.sleep(2)

    original.write_gatt_char.side_effect = write_left
    right.client.write_gatt_char.side_effect = write_right
    try:
        with virtual_clock():
            for child in (left, right):
                await child.controller.async_discover_capabilities()
            with pytest.raises(PairedSideError, match="right motor write failed"):
                await pair.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("motor_1_out", 1000)
                )
        frames = [call.args[1] for call in original.write_gatt_char.await_args_list]
        move, stop = bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])
        if stop_times_out:
            # The other side can refresh while the failing side settles its STOP.
            assert frames[-1] == stop
            assert frames.count(stop) == 1
            assert all(frame == move for frame in frames[:-1])
        else:
            assert frames == ([move] if successor else [move, stop])
        assert [call.args[1] for call in right.client.write_gatt_char.await_args_list] == [
            bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])
        ]
        if successor:
            left.client.write_gatt_char.assert_not_awaited()
    finally:
        await close(left)
        await close(right)


@pytest.mark.parametrize(
    ("failure", "error_type"),
    [
        ("movement reset", ConnectionResetError),
        ("stop reset", ConnectionResetError),
        ("stop timeout", TimeoutError),
        ("clean stop", None),
    ],
)
async def test_paired_timed_move_reports_sibling_failure_during_abort(hass, failure, error_type):
    left = _receiver(hass, "AA:BB:CC:DD:EE:01")
    right = _receiver(hass, "AA:BB:CC:DD:EE:02")
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "calma-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT,
    )
    original = left.client
    successor = _client()
    started = asyncio.Event()
    move, stop = bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])

    async def reset():
        left._client = successor
        await left.controller.async_discover_capabilities()
        raise ConnectionResetError(failure)

    async def write_left(_char, data, *, response):
        if data == move:
            started.set()
            if failure == "movement reset":
                await left.cancel_command.wait()
                await reset()
        elif failure == "stop reset":
            await reset()
        elif failure == "stop timeout":
            await asyncio.Event().wait()

    async def write_right(_char, data, *, response):
        if data == move:
            await started.wait()
            raise BleakError("right motor write failed")

    original.write_gatt_char.side_effect = write_left
    right.client.write_gatt_char.side_effect = write_right
    try:
        with virtual_clock():
            for child in (left, right):
                await child.controller.async_discover_capabilities()
            with pytest.raises(PairedSideError, match="right motor write failed") as raised:
                await invoke(
                    hass, [(pair, const.SIDE_BOTH)], "timed_move",
                    motor="motor_1", direction="up", duration_ms=1000,
                )
        errors = raised.value.side_errors
        assert set(errors) == ({const.SIDE_RIGHT, const.SIDE_LEFT} if error_type else {
            const.SIDE_RIGHT
        })
        if error_type:
            assert isinstance(errors[const.SIDE_LEFT], error_type)
        assert [call.args[1] for call in original.write_gatt_char.await_args_list] == (
            [move] if failure == "movement reset" else [move, stop]
        )
        assert [call.args[1] for call in right.client.write_gatt_char.await_args_list] == [
            move, stop
        ]
        successor.write_gatt_char.assert_not_awaited()
    finally:
        await close(left)
        await close(right)


@pytest.mark.parametrize("write_property", ["write", "write-without-response"])
async def test_setup_checks_exact_uart_roles_without_writes(hass, write_property):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    client = _client(write_property=write_property, indicate=True)
    with (
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        report = await flow._probe_capabilities("AA:BB:CC:DD:EE:FF", "auto", const.BED_TYPE_CALMA)

    assert report.calma_uart_valid is (write_property == "write-without-response")
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


async def test_setup_rejects_other_receiver_before_connecting(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    with (
        _patch_gate("hci0", -55),
        patch(
            "custom_components.adjustable_bed.config_flow.bluetooth.async_last_service_info",
            return_value=SimpleNamespace(name="SmArTbEd94"),
        ),
        patch("bleak_retry_connector.establish_connection", AsyncMock()) as connect,
    ):
        report = await flow._probe_capabilities("AA:BB:CC:DD:EE:FF", "auto", const.BED_TYPE_CALMA)
    assert report.calma_uart_valid is False
    assert report.error == "calma_incompatible_receiver"
    connect.assert_not_awaited()


async def test_reconfigure_does_not_save_confirmed_uart_mismatch(hass, enable_custom_integrations):
    address = "AA:BB:CC:DD:EE:FF"
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Existing bed",
        data={CONF_ADDRESS: address, CONF_NAME: "Existing bed", const.CONF_BED_TYPE: "linak"},
        unique_id=address,
    )
    entry.add_to_hass(hass)
    previous = dict(entry.data)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))

    client = _client(write_property="write")
    with (
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await manager.async_configure(
            result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_CALMA}
        )
        result = await _advance_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "calma_receiver_mismatch"
    assert dict(entry.data) == previous
    client.write_gatt_char.assert_not_awaited()


async def test_discovered_setup_does_not_save_confirmed_uart_mismatch(
    hass, enable_custom_integrations
):
    info = _make_service_info(
        name="AA:BB:CC:DD:EE:FF",
        service_uuids=[const.NORDIC_UART_SERVICE_UUID],
        manufacturer_data={65534: b"DOT\0\1"},
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": "bluetooth"}, data=info)
    assert result["step_id"] == "bluetooth_disambiguate"
    result = await manager.async_configure(
        result["flow_id"], {"bed_type_choice": const.BED_TYPE_CALMA}
    )
    assert result["step_id"] == "bluetooth_confirm"
    result = await manager.async_configure(
        result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_CALMA}
    )
    assert result["step_id"] == "finish_settings"

    client = _client(write_property="write")
    with (
        _patch_gate("hci0", -55),
        patch("homeassistant.components.bluetooth.async_scanner_count", return_value=1),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await manager.async_configure(result["flow_id"], {})
        result = await _advance_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "calma_receiver_mismatch"
    assert not hass.config_entries.async_entries(const.DOMAIN)
    client.write_gatt_char.assert_not_awaited()


async def test_sequential_pair_cancellation_does_not_stop_a_new_session(hass):
    left = _receiver(hass, "AA:BB:CC:DD:EE:01")
    right = _receiver(hass, "AA:BB:CC:DD:EE:02")
    right.client.is_connected = False
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "calma-sequential"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    original = left.client
    wrote = asyncio.Event()

    async def write(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[0]):
            wrote.set()

    original.write_gatt_char.side_effect = write
    with (
        patch.object(left, "async_connect", AsyncMock(return_value=True)),
        patch.object(right, "async_connect", AsyncMock()) as connect_right,
        virtual_clock(),
    ):
        try:
            await left.controller.async_discover_capabilities()
            active = asyncio.create_task(pair.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("motor_1_out", 1000)
            ))
            await wrote.wait()
            right._client = successor = _client()
            await right.controller.async_discover_capabilities()
            active.cancel()
            with pytest.raises(asyncio.CancelledError):
                await active

            assert [call.args[1] for call in original.write_gatt_char.await_args_list] == [
                bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])
            ]
            successor.write_gatt_char.assert_not_awaited()
            connect_right.assert_not_awaited()
        finally:
            await close(left)
            await close(right)
