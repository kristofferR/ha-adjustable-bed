"""Frozen Ortho Falcon and Titan vectors and their live command boundaries."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.ortho_falcon import state
from custom_components.adjustable_bed.beds.ortho_falcon.controller import OrthoFalconController
from custom_components.adjustable_bed.bluetooth_freshness import FreshnessStatus
from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, _should_add_button
from custom_components.adjustable_bed.card import CARD_MASSAGE
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    CapabilityReport,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import ortho_falcon as app
from custom_components.adjustable_bed.profiles.keeson import encode
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate
from tests.test_controller_contract import _FactoryCoordinator

V1 = const.BED_TYPE_ORTHO_FALCON
V102 = const.BED_TYPE_ORTHO_FALCON_102
TITAN = const.BED_TYPE_ORTHO_TITAN
FIXTURES = Path(__file__).parent / "fixtures/ortho_falcon"
VECTORS = {
    V1: json.loads((FIXTURES / "vectors.json").read_text()),
    V102: json.loads((FIXTURES / "vectors_102.json").read_text()),
}
LITERALS = {row["id"]: bytes.fromhex(row["expected_bytes"]) for row in VECTORS[V1]}
LITERALS_102 = {row["id"]: bytes.fromhex(row["expected_bytes"]) for row in VECTORS[V102]}
TITAN_VECTORS = json.loads((FIXTURES / "vectors_titan.json").read_text())
TITAN_LITERALS = {row["id"]: bytes.fromhex(row["expected_bytes"]) for row in TITAN_VECTORS}
STOP = LITERALS["stopDriver"]
SATURDAY = datetime(2026, 11, 28, 22, 0, tzinfo=UTC)
MOTOR_COMMANDS = {
    "footOut": "move_feet_up",
    "footIn": "move_feet_down",
    "waistIn": "move_lumbar_down",
    "headIn": "move_head_down",
    "headOut": "move_head_up",
    "waistOut": "move_lumbar_up",
}
TAP_COMMANDS = {
    "allFlat": "preset_flat",
    "zeroG": "preset_zero_g",
    "memory2": "preset_reading",
    "memory4": "preset_anti_snore",
    "lightSwitch": "lights_toggle",
    "massageAll": "massage_toggle",
    "massageTimerSet": "massage_mode_step",
    "massageFeet": "massage_foot_up",
    "massageFeetMinus": "massage_foot_down",
    "massageHead": "massage_head_up",
    "massageHeadMinus": "massage_head_down",
    "massageWaist": "massage_wave_next",
    "massageWaistMinus": "massage_wave_previous",
    "clock-query": "refresh_alarm",
}


@pytest.mark.parametrize(
    ("route", "row"),
    [
        pytest.param(route, row, id=f"{route}-{row['id']}")
        for route, rows in VECTORS.items()
        for row in rows
    ],
)
def test_frozen_vector(route, row):
    values = row["inputs"]
    builder = values["builder"]
    expected = bytes.fromhex(row["expected_bytes"])
    profile = app.PROFILES[route]
    if builder == "control":
        assert encode(profile.wire, values["command"]) == expected
    elif builder == "clock_sync":
        now = datetime(
            *(values[key] for key in ("year", "month", "day", "hour", "minute", "second"))
        )
        assert codec.clock(now) == expected
    elif builder == "alarm_schedule":
        # November 22, 2026 was Sunday, the app's first weekday.
        now = datetime(2026, 11, 21 + values["now_day"], values["now_hour"], values["now_minute"])
        assert (
            app.alarm_frame(now, enabled=True, hour=values["hour"], minute=values["minute"])
            == expected
        )
    elif builder == "alarm_write":
        assert app.alarm_frame(SATURDAY, enabled=False, hour=0, minute=0) == expected
    elif builder == "alarm_query":
        assert expected == codec.FALCON_ALARM_QUERY
    else:
        assert builder == "notification"
        assembler = codec.FalconAssembler(complete_status=profile.complete_status)
        assert [
            packet
            for chunk in values["chunks"]
            if (packet := assembler.feed(bytes.fromhex(chunk))) is not None
        ] == [expected]
        parsed = row["expected_parse"]
        status = codec.parse_jalon_status(expected)
        assert (status.timer_minutes, status.light_value) == (
            parsed["timer_minutes"],
            parsed["ubb_raw"],
        )
        report = codec.parse_falcon_report(expected)
        if "alarm" in parsed:
            alarm = parsed["alarm"]
            assert isinstance(report, codec.FalconAlarm)
            assert (report.hour, report.minute, report.week, report.enabled) == (
                alarm["hour"],
                alarm["minute"],
                alarm["week"],
                alarm["switch_checked"],
            )
            assert (
                report.wake_action
                == {
                    "None": "none",
                    "Massage": "massage",
                    "Memory A": "memory_1",
                    "Memory B": "memory_2",
                }[alarm["type"]]
            )
            assert [day + 1 for day in range(7) if report.week & (1 << day)] == alarm[
                "days_sunday_1"
            ]
        elif "massage" in parsed:
            massage = parsed["massage"]
            assert isinstance(report, codec.FalconMassage)
            assert (report.head_level, report.foot_level, report.wave) == (
                massage["head_level"],
                massage["foot_level"],
                massage["wave_raw"],
            )
        else:
            assert report is None


@pytest.mark.parametrize("row", TITAN_VECTORS, ids=lambda row: row["id"])
def test_titan_frozen_vector(row):
    inputs = row["inputs"]
    expected = TITAN_LITERALS[row["id"]]
    profile = app.PROFILES[TITAN]
    if "word" in inputs:
        assert profile.wire.side == inputs["model"]
        assert encode(profile.wire, int(inputs["word"], 16)) == expected
    elif "phone_clock" in inputs:
        assert codec.clock(datetime.fromisoformat(inputs["phone_clock"].removesuffix(" local"))) == expected
    elif "now" in inputs:
        now = datetime.fromisoformat(inputs["now"].removesuffix(" local"))
        assert app.alarm_frame(now, enabled=True, hour=inputs["hour"], minute=inputs["minute"]) == expected
    elif row["id"] == "alarm-clear":
        assert app.alarm_frame(SATURDAY, enabled=False, hour=0, minute=0) == expected
    elif row["id"] == "alarm-read":
        assert expected == codec.FALCON_ALARM_QUERY
    else:
        assembler = codec.FalconAssembler(complete_status=profile.complete_status)
        assert [
            packet
            for chunk in inputs["notification_values"]
            if (packet := assembler.feed(bytes.fromhex(chunk))) is not None
        ] == [expected]
        report = codec.parse_falcon_report(expected)
        parsed = inputs["expected_decode"]
        if "weekday_mask" in parsed:
            assert isinstance(report, codec.FalconAlarm)
            assert (report.hour, report.minute, report.week, report.kind, report.enabled) == (
                parsed["hour"], parsed["minute"], parsed["weekday_mask"], parsed["type"], parsed["enabled"]
            )
            assert [day + 1 for day in range(7) if report.week & (1 << day)] == parsed["days"]
            assert report.wake_action == "memory_1"
        else:
            status = codec.parse_jalon_status(expected)
            assert (status.timer_minutes, status.light_value) == (parsed["minutes"], parsed["ubb_signed"])
            if "wave" in parsed:
                assert isinstance(report, codec.FalconMassage)
                assert (report.head_level, report.foot_level, report.wave) == (
                    parsed["head"], parsed["foot"], parsed["wave"]
                )
            else:
                assert report is None


def fake_client(*, response=True, write_service=codec.JALON_WRITE_SERVICE):
    client = SimpleNamespace(
        is_connected=True,
        services=FakeServices(
            {
                "services": {
                    write_service: [codec.JALON_WRITE],
                    codec.JALON_NOTIFY_SERVICE: [codec.JALON_NOTIFY],
                },
                "properties": {
                    codec.JALON_WRITE: ["write"] if response else ["write-without-response"],
                    codec.JALON_NOTIFY: ["notify"],
                },
            }
        ),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def wire(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


def connect(coordinator, controller, client):
    coordinator.client = client
    generation = coordinator.connection_generation
    return controller.async_on_connect(
        SimpleNamespace(
            client=client,
            is_current=lambda: (
                coordinator.client is client
                and client.is_connected
                and coordinator.connection_generation == generation
            ),
            async_start_notify=controller.start_notify,
        )
    )


@pytest.fixture
def offline_controller():
    coordinator = _FactoryCoordinator()
    coordinator.connection_generation = 1
    coordinator.motor_pulse_count = 2
    coordinator.record_command_trace = Mock()
    coordinator.handle_controller_state_updates = lambda *updates: (
        coordinator.controller_state.update({update.key: update.value for update in updates})
    )
    return coordinator, OrthoFalconController(coordinator, app_key=V1)


@pytest.mark.parametrize("response", [True, False])
@pytest.mark.parametrize(
    ("route", "memories"),
    [
        (V1, (LITERALS["memoryA"], LITERALS["memoryB"])),
        (V102, (LITERALS_102["memory-a"], LITERALS_102["memory-b"])),
    ],
)
async def test_normal_runtime_uses_the_frozen_operations(
    offline_controller, response, route, memories
):
    coordinator, _ = offline_controller
    ctrl = OrthoFalconController(coordinator, app_key=route)
    client = fake_client(response=response)
    await connect(coordinator, ctrl, client)
    assert wire(client) == []
    for vector, method in MOTOR_COMMANDS.items():
        client.write_gatt_char.reset_mock()
        with virtual_clock():
            await getattr(ctrl, method)()
        assert wire(client) == [LITERALS[vector], LITERALS[vector], STOP, STOP]
    for vector, method in TAP_COMMANDS.items():
        client.write_gatt_char.reset_mock()
        await getattr(ctrl, method)()
        assert wire(client) == [LITERALS[vector]]
        write = client.write_gatt_char.await_args
        assert write.args[0] is client.services.get_characteristic(codec.JALON_WRITE)
        assert write.kwargs["response"] is response

    client.write_gatt_char.reset_mock()
    await ctrl.preset_memory(1)
    await ctrl.preset_memory(2)
    assert wire(client) == list(memories)

    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await ctrl.hold_control("memory_1", 200)
        await ctrl.hold_control("memory_2", 200)
    assert wire(client) == [memories[0], memories[0], memories[1], memories[1]]

    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await ctrl.hold_control("reading", 30000)
    assert wire(client) == [LITERALS["memory2"]] * 60
    assert ctrl.standard_button_hold_spec("preset_flat") is None
    assert not ctrl.supports_memory_programming


async def test_titan_wave_and_memory_controls(offline_controller):
    coordinator, _ = offline_controller
    ctrl = OrthoFalconController(coordinator, app_key=TITAN)
    client = fake_client()
    await connect(coordinator, ctrl, client)

    assert not any(
        _should_add_button(description, ctrl, has_massage=True)
        for description in BUTTON_DESCRIPTIONS
        if description.key in ("massage_wave_next", "massage_wave_previous")
    )
    wave, = (spec for spec in ctrl.controller_button_specs if spec.card == CARD_MASSAGE)
    assert wave.name == "Wave"
    await wave.press_fn(ctrl)
    assert wire(client) == [TITAN_LITERALS["massage-wave-minus"]]

    client.write_gatt_char.reset_mock()
    await ctrl.preset_memory(1)
    await ctrl.preset_memory(2)
    with virtual_clock():
        await ctrl.hold_control("memory_1", 200)
        await ctrl.hold_control("memory_2", 30000)
    assert wire(client) == (
        [TITAN_LITERALS["memory-a"], TITAN_LITERALS["memory-b"]]
        + [TITAN_LITERALS["memory-a"]] * 2
        + [TITAN_LITERALS["memory-b"]] * 60
    )
    assert not ctrl.supports_memory_programming


@pytest.mark.parametrize("route", [V1, TITAN])
async def test_write_requires_ready_current_endpoints(offline_controller, route):
    coordinator, _ = offline_controller
    ctrl = OrthoFalconController(coordinator, app_key=route)
    wrong_service = fake_client(write_service="0000180a-0000-1000-8000-00805f9b34fb")
    with pytest.raises(BedNotConnectedError, match="FFE5/FFE9"):
        await connect(coordinator, ctrl, wrong_service)
    with pytest.raises(BedNotConnectedError):
        await ctrl.preset_flat()

    no_subscription = fake_client()
    no_subscription.start_notify.side_effect = BleakError("cannot subscribe")
    with pytest.raises(BleakError, match="cannot subscribe"):
        await connect(coordinator, ctrl, no_subscription)
    with pytest.raises(BedNotConnectedError):
        await ctrl.preset_flat()
    no_subscription.write_gatt_char.assert_not_called()

    client = fake_client()
    subscribed, accept = asyncio.Event(), asyncio.Event()

    async def subscribe(sender, receive):
        receive(sender, bytearray(LITERALS["notify-alarm"]))
        subscribed.set()
        await accept.wait()

    client.start_notify.side_effect = subscribe
    setup = asyncio.create_task(connect(coordinator, ctrl, client))
    await subscribed.wait()
    assert coordinator.controller_state[state.ALARM_ON] is True
    with pytest.raises(BedNotConnectedError):
        await ctrl.preset_flat()
    coordinator.connection_generation += 1
    accept.set()
    with pytest.raises(BedNotConnectedError):
        await setup
    client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("route", [V1, TITAN])
async def test_receive_is_session_owned_and_never_causes_writes(offline_controller, route):
    coordinator, _ = offline_controller
    ctrl = OrthoFalconController(coordinator, app_key=route)
    client = fake_client()
    await connect(coordinator, ctrl, client)
    sender, old_callback = client.start_notify.await_args.args
    split = LITERALS["notify23"]
    old_callback(sender, bytearray(split[:20]))
    coordinator.connection_generation += 1
    # The same client and ATT handles can be reused across different generations.
    await connect(coordinator, ctrl, client)
    sender, callback = client.start_notify.await_args.args
    callback(sender, bytearray(split[20:]))
    old_callback(sender, bytearray(LITERALS["notify-alarm"]))
    callback(SimpleNamespace(handle=999), bytearray(LITERALS["notify-alarm"]))
    assert all(value is None for value in coordinator.controller_state.values())

    callback(sender, bytearray(split[:20]))
    callback(sender, bytearray(LITERALS["notify10"]))
    assert coordinator.controller_state.get(state.MASSAGE_TIMER) is None
    assert ctrl.protocol_diagnostics["reported_timer_bucket"] == 20
    callback(sender, bytearray(split[20:]))
    assert {
        key: value for key, value in coordinator.controller_state.items() if value is not None
    } == {
        state.MASSAGE_HEAD: 2,
        state.MASSAGE_FOOT: 3,
        state.MASSAGE_TIMER: 30,
        state.MASSAGE_WAVE: 4,
        state.MASSAGE_ON: True,
    }
    callback(sender, bytearray(b"\x00\x01\x00"))
    assert coordinator.controller_state[state.MASSAGE_WAVE] == 4

    callback(sender, bytearray(LITERALS["notify-alarm"]))
    assert coordinator.controller_state[state.ALARM_ON] is True
    assert coordinator.controller_state[state.ALARM_TIME] == "06:30"
    assert coordinator.controller_state[state.ALARM_WEEKDAYS] == ("monday",)
    assert coordinator.controller_state[state.ALARM_WAKE_ACTION] == "memory_2"
    callback(sender, bytearray(LITERALS["notify-alarm-clear"]))
    assert coordinator.controller_state[state.ALARM_ON] is False
    client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("alarm_vector", ["alarm-response", "alarm-response-10"])
async def test_titan_alarm_readback_preserves_pending_status(offline_controller, alarm_vector):
    coordinator, _ = offline_controller
    ctrl = OrthoFalconController(coordinator, app_key=TITAN)
    client = fake_client()
    await connect(coordinator, ctrl, client)
    sender, callback = client.start_notify.await_args.args
    alarm = TITAN_LITERALS[alarm_vector]
    assert codec.parse_falcon_report(alarm[:6]) is None
    callback(sender, bytearray(alarm[:6]))
    assert coordinator.controller_state.get(state.ALARM_ON) is None

    status = TITAN_LITERALS["status-23-fragmented"]
    callback(sender, bytearray(status[:20]))
    callback(sender, bytearray(alarm))
    callback(sender, bytearray(status[20:]))
    assert coordinator.controller_state[state.ALARM_ON] is True
    assert coordinator.controller_state[state.ALARM_TIME] == "06:29"
    assert coordinator.controller_state[state.ALARM_WEEKDAYS] == ("sunday", "tuesday", "saturday")
    assert coordinator.controller_state[state.ALARM_WAKE_ACTION] == "memory_1"
    assert coordinator.controller_state[state.MASSAGE_TIMER] == 20
    client.write_gatt_char.assert_not_awaited()


async def test_restarting_notifications_clears_state_and_retires_old_callback(offline_controller):
    coordinator, ctrl = offline_controller
    client = fake_client()
    await connect(coordinator, ctrl, client)
    sender, old_callback = client.start_notify.await_args.args
    old_callback(sender, bytearray(LITERALS["notify-alarm"]))
    assert coordinator.controller_state[state.ALARM_ON] is True

    await ctrl.stop_notify()
    assert coordinator.controller_state[state.ALARM_ON] is None
    await ctrl.start_notify()
    sender, callback = client.start_notify.await_args.args
    old_callback(sender, bytearray(LITERALS["notify-alarm"]))
    assert coordinator.controller_state[state.ALARM_ON] is None
    callback(sender, bytearray(LITERALS["notify-alarm-clear"]))
    assert coordinator.controller_state[state.ALARM_ON] is False
    client.stop_notify.assert_awaited_once_with(sender)


@pytest.mark.parametrize(("route", "accepts_complete"), [(V1, False), (V102, True), (TITAN, True)])
async def test_complete_prefixed_status_is_version_specific(
    offline_controller,
    route,
    accepts_complete,
):
    coordinator, _ = offline_controller
    client = fake_client()
    ctrl = OrthoFalconController(coordinator, app_key=route)
    await connect(coordinator, ctrl, client)
    sender, callback = client.start_notify.await_args.args
    callback(sender, bytearray(LITERALS_102["notify-23"]))
    assert (state.MASSAGE_HEAD in coordinator.controller_state) is accepts_complete
    if accepts_complete:
        assert coordinator.controller_state[state.MASSAGE_FOOT] == 3


async def test_movement_release_after_cancellation_and_no_release_on_new_link(offline_controller):
    coordinator, ctrl = offline_controller
    client = fake_client()
    await connect(coordinator, ctrl, client)

    async def cancel_after_movement(_char, frame, **_kwargs):
        if frame != STOP:
            coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = cancel_after_movement
    with virtual_clock():
        await ctrl.move_head_up()
    assert wire(client) == [LITERALS["headOut"], STOP, STOP]

    coordinator.cancel_command.clear()
    client.write_gatt_char.reset_mock()

    async def retire_link(*args, **kwargs):
        coordinator.connection_generation += 1

    client.write_gatt_char.side_effect = retire_link
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await ctrl.move_head_up()
    assert wire(client) == [LITERALS["headOut"]]


@pytest.mark.parametrize("route", [V1, TITAN])
async def test_queued_alarm_does_not_retarget_on_reconnect(offline_controller, route):
    coordinator, _ = offline_controller
    ctrl = OrthoFalconController(coordinator, app_key=route)
    client = fake_client()
    await connect(coordinator, ctrl, client)
    replacement = fake_client()
    reconnect_tasks: list[asyncio.Task[None]] = []

    async def reconnect(*args, **kwargs):
        coordinator.connection_generation += 1
        reconnect_tasks.append(asyncio.create_task(connect(coordinator, ctrl, replacement)))

    client.write_gatt_char.side_effect = reconnect
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await ctrl.configure_alarm(
            AlarmRequest(
                enabled=True,
                hour=6,
                minute=30,
                reference_time=SATURDAY,
            )
        )
    assert wire(client) == [codec.clock(SATURDAY)]
    assert len(reconnect_tasks) == 1
    await reconnect_tasks[0]
    replacement.write_gatt_char.assert_not_called()


async def test_cancel_during_first_movement_stop_settles_both_writes(offline_controller):
    coordinator, ctrl = offline_controller
    client = fake_client()
    await connect(coordinator, ctrl, client)
    submitted, complete = asyncio.Event(), asyncio.Event()

    async def write(_char, frame, **_kwargs):
        if frame != STOP:
            coordinator.cancel_command.set()
        elif not submitted.is_set():
            submitted.set()
            await complete.wait()

    client.write_gatt_char.side_effect = write
    movement = asyncio.create_task(ctrl.move_head_up())
    await submitted.wait()
    movement.cancel()
    complete.set()
    with pytest.raises(asyncio.CancelledError):
        await movement
    assert wire(client) == [LITERALS["headOut"], STOP, STOP]


@pytest.mark.parametrize("cancel", [False, True])
async def test_alarm_clear_sends_stop_when_first_record_settles(offline_controller, cancel):
    coordinator, ctrl = offline_controller
    client = fake_client()
    await connect(coordinator, ctrl, client)
    first, complete = asyncio.Event(), asyncio.Event()
    request = AlarmRequest(enabled=False, reference_time=SATURDAY)
    clear = app.alarm_frame(SATURDAY, enabled=False, hour=0, minute=0)

    async def write(_char, frame, **_kwargs):
        if frame != clear:
            return
        if not first.is_set():
            first.set()
            await complete.wait()
        else:
            raise TimeoutError

    client.write_gatt_char.side_effect = write
    operation = asyncio.create_task(ctrl.configure_alarm(request))
    await first.wait()
    if cancel:
        operation.cancel()
    complete.set()
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        await operation
    assert wire(client) == ([clear] if cancel else [clear, clear]) + [STOP]


@pytest.mark.parametrize("clear_alarm", [False, True])
@pytest.mark.parametrize(("route", "error"), [(V1, TimeoutError), (TITAN, BleakError)])
async def test_first_write_error_preserves_redundancy_on_same_link(offline_controller, clear_alarm, route, error):
    coordinator, _ = offline_controller
    ctrl = OrthoFalconController(coordinator, app_key=route)
    client = fake_client()
    await connect(coordinator, ctrl, client)
    clear = app.alarm_frame(SATURDAY, enabled=False, hour=0, minute=0)
    failing_frame = clear if clear_alarm else STOP
    first = True

    async def write(_char, frame, **_kwargs):
        nonlocal first
        if frame != STOP and not clear_alarm:
            coordinator.cancel_command.set()
        if first and frame == failing_frame:
            first = False
            raise error("first write did not settle")

    client.write_gatt_char.side_effect = write
    with pytest.raises(error, match="first write did not settle"):
        if clear_alarm:
            await ctrl.configure_alarm(AlarmRequest(enabled=False, reference_time=SATURDAY))
        else:
            await ctrl.move_head_up()
    assert wire(client) == (
        [clear, clear, STOP] if clear_alarm else [LITERALS["headOut"], STOP, STOP]
    )


@pytest.mark.parametrize("route", [V1, V102, TITAN])
async def test_shared_alarm_action_orders_enable_and_clear_without_feedback_writes(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    route,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Ortho Falcon",
        data={
            const.CONF_BED_TYPE: route,
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            const.CONF_MOTOR_COUNT: app.PROFILES[route].motor_count,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = fake_client()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    assert await coordinator.async_connect()
    assert isinstance(coordinator.controller, OrthoFalconController)
    await async_register_services(hass)

    time_sent, continue_alarm = asyncio.Event(), asyncio.Event()

    async def dispatch(_char, frame, **_kwargs):
        if frame[:3] == b"\xe7\x80\x01":
            time_sent.set()
            await continue_alarm.wait()

    client.write_gatt_char.side_effect = dispatch
    try:
        with (
            patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(coordinator, "both")], []),
            ),
            patch("custom_components.adjustable_bed.services.dt_util.now", return_value=SATURDAY),
            virtual_clock(),
        ):
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    const.DOMAIN,
                    "set_alarm",
                    {
                        "device_id": "bed",
                        "enabled": True,
                        "time": "06:30:00",
                        "weekdays": ["monday"],
                    },
                    blocking=True,
                )
            assert wire(client) == []

            enable = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN,
                    "set_alarm",
                    {
                        "device_id": "bed",
                        "enabled": True,
                        "time": "06:30:00",
                    },
                    blocking=True,
                )
            )
            await time_sent.wait()
            clear = asyncio.create_task(
                hass.services.async_call(
                    const.DOMAIN,
                    "set_alarm",
                    {
                        "device_id": "bed",
                        "enabled": False,
                    },
                    blocking=True,
                )
            )
            sender, callback = client.start_notify.await_args.args
            callback(sender, bytearray(LITERALS["notify-alarm"]))
            await asyncio.sleep(0)
            assert wire(client) == [codec.clock(SATURDAY)]
            continue_alarm.set()
            await asyncio.gather(enable, clear)
    finally:
        await coordinator.async_shutdown()

    assert wire(client) == [
        codec.clock(SATURDAY),
        LITERALS["alarm-wrap"],
        STOP,
        LITERALS["alarm-clear"],
        LITERALS["alarm-clear"],
        STOP,
    ]


@pytest.mark.parametrize("advertises_service", [False, True])
def test_shared_name_is_only_an_explicit_candidate(mock_bluetooth_service_info, advertises_service):
    service = mock_bluetooth_service_info
    service.name = service.device.name = "Receiver okIN-BLe 01"
    service.service_uuids = [codec.JALON_WRITE_SERVICE] if advertises_service else []
    match = detect_bed_type_detailed(service)
    assert TITAN in (match.ambiguous_types or ())
    assert {V1, V102} <= {match.bed_type, *(match.ambiguous_types or ())}
    assert _confident_auto_detect(match) is None
    if advertises_service:
        assert match.bed_type == const.BED_TYPE_OKIN_FFE


def test_shared_name_cannot_question_extended_nordic_receiver(mock_bluetooth_service_info):
    service = mock_bluetooth_service_info
    service.name = service.device.name = "Receiver OKIN-BLE 01"
    service.service_uuids = [const.KEESON_EXTENDED_NORDIC_SERVICE_UUID]
    result = detect_bed_type_detailed(service)
    assert result.bed_type == const.BED_TYPE_KEESON
    assert not {V1, V102, TITAN}.intersection(result.ambiguous_types or ())
    assert recommend_profile({const.CONF_BED_TYPE: const.BED_TYPE_KEESON}, service, {}) is None


def test_shared_gatt_advertisement_does_not_identify_titan(mock_bluetooth_service_info):
    service = mock_bluetooth_service_info
    service.name = service.device.name = "Receiver"
    service.service_uuids = [codec.JALON_WRITE_SERVICE, codec.JALON_NOTIFY_SERVICE]
    result = detect_bed_type_detailed(service)
    assert TITAN not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize("route", [V1, TITAN])
async def test_setup_probe_rejects_missing_report_channel(hass, monkeypatch, route):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    client = fake_client()
    notify = client.services.get_characteristic(codec.JALON_NOTIFY)
    notify.properties = ["read"]
    monkeypatch.setattr(flow, "_verification_possible", lambda: True)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    monkeypatch.setattr("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock())
    with _patch_gate("hci0", -55):
        progress = await flow._finish_with_verify(
            {CONF_ADDRESS: "AA:BB:CC:DD:EE:35", const.CONF_BED_TYPE: route}, "Ortho"
        )
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
    form = await flow.async_step_verify_connection()
    assert "FFE0/FFE4" in form["description_placeholders"]["capabilities"]
    assert (await flow.async_step_verify_connection({"action": "finish"}))["type"] == "form"

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.NOT_ADVERTISING,
        payload=CapabilityReport(freshness=FreshnessStatus.MISSING),
    )
    assert (await flow.async_step_verify_connection())["type"] == "form"
    assert (await flow.async_step_verify_connection({"action": "finish"}))["type"] == "form"

    create_entry = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create_entry)
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=CapabilityReport(
            connected=True, writable_count=1, ortho_falcon_transport_valid=True
        ),
    )
    assert (await flow.async_step_verify_connection())["type"] == "form"
    assert (await flow.async_step_verify_connection({"action": "finish"}))["type"] == "create_entry"
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("route", "label", "axes"),
    [
        (V1, "Ortho Falcon 1.0 app", ["head", "feet", "lumbar"]),
        (V102, "Ortho Falcon 1.0.2 app", ["head", "feet", "lumbar"]),
        (TITAN, "Ortho Titan 1.0.2 app", ["head", "feet"]),
    ],
)
async def test_manual_app_selection_applies_fixed_profile(hass, route, label, axes):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    form = await flow.async_step_select_app()
    picker = next(
        value for key, value in form["data_schema"].schema.items() if key == const.CONF_BED_TYPE
    )
    labels = {value: label for label, value in picker.rows().items()}
    assert labels[route] == label
    await flow.async_step_select_app({const.CONF_BED_TYPE: labels[route]})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: "AA:BB:CC:DD:EE:35"})
    assert result["step_id"] == "finish_settings"
    await finish_new_bed(flow, result)
    data = flow._finish_with_verify.await_args.args[0]
    assert data[const.CONF_BED_TYPE] == route
    assert data[const.CONF_MOTOR_COUNT] == len(axes)
    assert data[const.CONF_HAS_MASSAGE]
    assert data[const.CONF_HAS_LIGHT]
    assert resolve_profile_id(data) == route
    controller = await create_controller(_FactoryCoordinator(), route, None, None)
    assert isinstance(controller, OrthoFalconController)
    assert controller.profile.key == route
    assert not controller.supports_position_feedback
    assert [axis.translation_key for axis in controller.motor_control_specs] == axes


async def test_titan_connect_does_not_accept_cached_roles(
    hass, mock_coordinator_connected, mock_establish_connection,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={CONF_ADDRESS: "AA:BB:CC:DD:EE:FF", const.CONF_BED_TYPE: TITAN},
    )
    entry.add_to_hass(hass)
    cached = fake_client()
    fresh = fake_client()
    fresh.services.get_characteristic(codec.JALON_NOTIFY).properties = ["read"]

    async def connect(*args, use_services_cache, **kwargs):
        return cached if use_services_cache else fresh

    mock_establish_connection.side_effect = connect
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    try:
        assert not await coordinator.async_connect()
    finally:
        await coordinator.async_shutdown()
    assert mock_establish_connection.await_args.kwargs["use_services_cache"] is False
    cached.start_notify.assert_not_awaited()
    fresh.start_notify.assert_not_awaited()
    fresh.write_gatt_char.assert_not_awaited()


async def test_reconfigure_falcon_to_titan_settles_fixed_motor_count(
    hass, enable_custom_integrations,
):
    address = "AA:BB:CC:DD:EE:35"
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Ortho bed", unique_id=address, version=5,
        data={CONF_ADDRESS: address, const.CONF_BED_TYPE: V102, const.CONF_MOTOR_COUNT: 3},
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    assert result["step_id"] == "reconfigure_bed_type"
    client = fake_client()
    with (
        _patch_gate("hci0", -55),
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=True),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: TITAN})
        result = await _advance_progress(hass, result)
    assert entry.data[const.CONF_MOTOR_COUNT] == 3
    assert result["step_id"] == "migration_confirm"
    await manager.async_configure(result["flow_id"], {"action": "apply"})
    assert entry.data[const.CONF_BED_TYPE] == TITAN
    assert entry.data[const.CONF_MOTOR_COUNT] == 2
    client.write_gatt_char.assert_not_awaited()
