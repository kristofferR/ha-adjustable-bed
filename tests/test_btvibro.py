"""The BTvibro massage apps: setup, what each app shows, sessions and the held base moves."""

import asyncio
from contextlib import ExitStack
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import ALARM_WRITE_ADMISSION, AlarmRequest
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.btvibro import state, timers
from custom_components.adjustable_bed.codec import btvibro as wire
from custom_components.adjustable_bed.command_scheduler import (
    CommandKind,
    HoldLease,
    current_command_context,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    detect_new_bed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import btvibro as app
from custom_components.adjustable_bed.state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    massage_intensity,
)
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests import btvibro_vectors as frozen
from tests.btvibro_vectors import line
from tests.entity_sends import entity_sends, scenario
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_route_reachability import _btvibro_actions
from tests.test_vibradorm_family_flow import bluetooth_patches
from tests.test_vmatbasic_public import close

BED = const.BED_TYPE_BTVIBRO
OTHER = "0000fff2-0000-1000-8000-00805f9b34fb"


# Codec and profile table


def test_codec_reproduces_the_frozen_lines():
    key = wire.Setting
    numbers = {
        key.MASSAGE: frozen.SHARED["massage"],
        key.AUTOMATIC: frozen.SHARED["automatic"],
        key.TURBO: frozen.SHARED["turbo"],
        key.SLEEP: frozen.SHARED["sleep"],
        key.INTENSITY: frozen.SHARED["intensity"],
        key.DYNAMIC: frozen.SHARED["dynamic"],
        key.PROGRAM: frozen.SHARED["program"],
        key.MASSAGE_MINUTES: frozen.SHARED["minutes"],
        key.SOUND: frozen.SOUND,
        key.QUANTUM: {app.QUANTUM.index(k): v for k, v in frozen.QUANTUM.items()},
        key.LIGHT: {app.LIGHTS.index(k): v for k, v in frozen.LIGHT.items()},
        key.HEAT_MINUTES: {0 if k == "off" else int(k): v for k, v in frozen.HEAT.items()},
        key.HEAT_SIDE: {app.HEAT_SIDES.index(k): v for k, v in frozen.HEAT_SIDE.items()},
    }
    assert set(numbers) == set(key)
    for setting, rows in numbers.items():
        for value, text in rows.items():
            assert wire.setting(setting, value) == line(text)
    for (left, right), text in frozen.SIDES.items():
        assert wire.sides(left=left, right=right) == line(text)
    for (upper, lower), text in frozen.MOTORS.items():
        assert wire.motors(upper=upper, lower=lower) == line(text)
    assert {name: wire.move(**moves) for name, moves in app.CONTROLS.items()} == {
        name: line(text) for name, text in frozen.MOVES.items()
    }
    assert line(frozen.STOP) == wire.STOP
    for parts, text in frozen.CLOCK.items():
        assert wire.clock(datetime(*parts)) == line(text)
    for (enabled, hour, minute, days), text in frozen.ALARM.items():
        assert wire.alarm(enabled=enabled, hour=hour, minute=minute, weekdays=days) == line(text)


@pytest.mark.parametrize("variant", app.APPS)
async def test_each_app_sends_exactly_what_it_shows(variant):
    setup = scenario("btvibro" if variant == "auto" else f"btvibro:{variant}")
    drive = await entity_sends(setup, family_actions=_btvibro_actions)
    sent = {send.payload for send in drive.sends}
    clocks = {payload for payload in sent if payload.startswith(b"AT+H")}
    others = {
        payload
        for payload in sent
        # The table samples these ranges.
        if payload[3:4] in b"BJN" and payload not in frozen.lines(variant).values()
    }
    assert clocks
    assert sent - clocks - others == set(frozen.lines(variant).values())
    assert all(payload[3:4] in b"BJN" for payload in others)


def test_only_the_app_with_a_base_is_a_bed():
    assert bed_traits(BED).kind is DeviceKind.BED
    assert bed_traits(BED, "auto").kind is DeviceKind.BED
    for variant in app.MATTRESSES:
        assert bed_traits(BED, variant).kind is DeviceKind.MATTRESS
    assert {key for key, item in app.APPS.items() if item.movement} == {"auto"}


# Setup


@pytest.mark.parametrize(
    ("name", "uuids", "lead", "offered"),
    [
        ("BTVibro", [frozen.SERVICE], BED, True),
        ("BTVibro  ", [frozen.SERVICE], BED, True),
        # A name alone offers nothing.
        ("BTVibro", [], None, False),
        ("HMSoft", [], None, False),
        # Common module names only add the app to the choices.
        ("HMSoft", [frozen.SERVICE], const.BED_TYPE_OCTO, True),
        ("UP 5.0", [frozen.SERVICE], const.BED_TYPE_OCTO, True),
        ("BLE_DRIVE1", [frozen.SERVICE], const.BED_TYPE_OCTO, True),
        # The apps compare the whole name, with its case.
        ("btvibro", [frozen.SERVICE], const.BED_TYPE_OCTO, False),
        ("BTVibro 2", [frozen.SERVICE], const.BED_TYPE_OCTO, False),
    ],
)
def test_only_a_new_device_is_offered_the_apps(name, uuids, lead, offered):
    info = _make_service_info(name, service_uuids=uuids)
    found = detect_new_bed(info)
    assert found.bed_type == lead
    assert (BED in {found.bed_type, *(found.ambiguous_types or ())}) is offered
    assert found.confidence <= 0.5
    configured = detect_bed_type_detailed(info)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}
    for bed_type in (BED, const.BED_TYPE_OCTO):
        assert recommend_profile({const.CONF_BED_TYPE: bed_type}, info, {}) is None


def test_the_scan_names_never_start_discovery():
    import json
    from pathlib import Path

    manifest = json.loads(
        Path("custom_components/adjustable_bed/manifest.json").read_text(encoding="utf-8")
    )
    patterns = [matcher.get("local_name", "") for matcher in manifest["bluetooth"]]
    from fnmatch import fnmatchcase

    for name in app.SCAN_NAMES:
        assert not any(pattern and fnmatchcase(name, pattern) for pattern in patterns)


def _client(layout="btvibro"):
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(wire_inputs.layouts()[layout]),
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(side_effect=BleakError("not offered")),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize("variant", app.APPS)
async def test_setup_by_app_name_saves_that_app(hass, enable_custom_integrations, variant):
    choice = BED if variant == "auto" else f"{BED}:{variant}"
    label = next(row["label"] for row in get_bed_type_options() if row["value"] == choice)
    assert label.startswith(app.APPS[variant].label)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        bluetooth_patches(stack, _client())
        stack.enter_context(
            patch.object(hass.config_entries, "async_setup", return_value=True)
        )
        flow = (await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER}))["flow_id"]
        await manager.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
        await manager.async_configure(flow, {const.CONF_BED_TYPE: label})
        result = await manager.async_configure(flow, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        result = await finish_check(hass, await manager.async_configure(flow, {CONF_NAME: "Bed"}))
        if result["type"] is not FlowResultType.CREATE_ENTRY:
            result = await manager.async_configure(flow, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED
    assert data.get(const.CONF_PROTOCOL_VARIANT, "auto") == variant
    assert data[const.CONF_HAS_MASSAGE] is True


# A connected unit


@pytest.fixture
async def link(hass):
    coordinators: list[AdjustableBedCoordinator] = []

    async def attach(coordinator, client):
        """Build a fresh controller on a fresh link, as every connection does."""
        variant = coordinator.entry.data[const.CONF_PROTOCOL_VARIANT]
        coordinator._client = client
        coordinator._connection_generation = getattr(coordinator, "_connection_generation", 0) + 1
        controller = await create_controller(coordinator, BED, variant, client)
        coordinator._controller = controller
        await controller.async_on_connect(
            SimpleNamespace(client=client, is_current=lambda: coordinator.client is client)
        )
        coordinator._link_ready = True

    async def connect(variant="auto", client=None):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            title="Mattress",
            data={
                CONF_ADDRESS: ADDRESS,
                CONF_NAME: "Mattress",
                const.CONF_BED_TYPE: BED,
                const.CONF_PROTOCOL_VARIANT: variant,
                const.CONF_MOTOR_COUNT: 2,
                const.CONF_HAS_MASSAGE: True,
                const.CONF_DISABLE_ANGLE_SENSING: True,
                # These tests swap links themselves.
                const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
            },
        )
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinators.append(coordinator)
        await attach(coordinator, client or _client())
        return coordinator

    connect.attach = attach
    try:
        yield connect
    finally:
        for coordinator in coordinators:
            for unload in coordinator.entry._on_unload or ():
                unload()
            await close(coordinator)


def _sent(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


async def _run(coordinator, name, *args):
    await coordinator.async_execute_controller_command(lambda ctrl: getattr(ctrl, name)(*args))


@pytest.mark.parametrize("variant", app.APPS)
async def test_the_clock_opens_every_link_on_the_apps_own_characteristic(link, freezer, variant):
    freezer.move_to("2026-12-23T08:05:00-08:00")
    client = _client("btvibro:other_first")
    await link(variant, client)
    call = client.write_gatt_char.await_args
    assert call.args[1] == wire.clock(dt_util.now())
    fixed = variant in frozen.FIXED_WRITER
    assert call.args[0].uuid == (frozen.WRITE if fixed else OTHER)
    # FFE1 only accepts requests in this table.
    assert call.kwargs["response"] is fixed
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


async def test_a_unit_without_the_apps_characteristic_is_refused(link):
    client = _client()
    for char in client.services.characteristics.values():
        char.properties = ["read", "notify"]
    for variant in ("sol", "mills"):
        with pytest.raises(BedNotConnectedError):
            await link(variant, client)


async def test_a_replaced_command_does_not_hold_back_the_clock(link):
    coordinator = await link("sol")
    coordinator.cancel_command.set()
    client = _client()
    await link.attach(coordinator, client)
    assert _sent(client) == [wire.clock(dt_util.now())]


async def test_massage_on_shows_the_apps_starting_state(link, freezer):
    coordinator = await link("sol")
    client = coordinator.client
    client.write_gatt_char.reset_mock()
    await _run(coordinator, "set_massage", True)
    assert _sent(client) == [line("AT+A01")]
    known = coordinator.controller_state
    assert known[MASSAGE_ACTIVE] and known[state.AUTOMATIC]
    assert all(known[key] for key in (*state.SIDES.values(), *state.MOTORS.values()))
    assert known[massage_intensity("all")] == known[state.DYNAMIC] == known[state.PROGRAM] == 1
    assert known[MASSAGE_TIMER_MINUTES] == 60
    assert known[state.MASSAGE_END] == pytest.approx(dt_util.utcnow().timestamp() + 3600)


async def test_each_half_keeps_the_other_across_connections(link):
    coordinator = await link("sol")
    await _run(coordinator, "set_massage", True)
    await _run(coordinator, "set_side", "left", False)
    await _run(coordinator, "set_motors", "lower", False)
    client = _client()
    await link.attach(coordinator, client)
    client.write_gatt_char.reset_mock()
    await _run(coordinator, "set_side", "right", False)
    await _run(coordinator, "set_motors", "upper", False)
    assert _sent(client) == [line("AT+K00"), line("AT+C0000")]


async def test_the_apps_own_rules_send_nothing(link):
    coordinator = await link("keiko")
    client = coordinator.client
    client.write_gatt_char.reset_mock()

    async def refused(key, name, *args):
        with pytest.raises(ServiceValidationError) as error:
            await _run(coordinator, name, *args)
        assert error.value.translation_key == key

    for name, *args in (
        ("set_automatic", True),
        ("set_turbo", True),
        ("set_side", "left", True),
        ("set_massage_timer", 30),
    ):
        await refused("btvibro_massage_off", name, *args)
    await refused("btvibro_heating_off", "set_heat_side", "left")
    client.write_gatt_char.assert_not_awaited()

    await _run(coordinator, "set_sleep", True)
    for name, *args in (
        ("set_massage", True),
        ("set_massage_intensity", "all", 5),
        ("set_dynamic", 5),
        ("set_program", 5),
        ("set_heat", "30"),
    ):
        await refused("btvibro_sleep_mode", name, *args)
    await _run(coordinator, "set_sleep", False)
    await _run(coordinator, "set_massage", True)
    await refused("btvibro_massage_on", "set_sleep", True)
    assert _sent(client) == [line("AT+D01"), line("AT+D00"), line("AT+A01")]


async def test_alarm_needs_a_day_and_can_be_turned_off(link):
    coordinator = await link("sol")
    client = coordinator.client
    client.write_gatt_char.reset_mock()
    now = dt_util.now()

    def request(enabled, hour, minute, weekdays):
        return AlarmRequest(
            enabled=enabled, hour=hour, minute=minute, weekdays=weekdays, reference_time=now
        )

    with pytest.raises(ServiceValidationError):
        coordinator.controller.validate_alarm(request(True, 7, 30, ()))
    for fields in frozen.ALARM:
        await _run(coordinator, "configure_alarm", request(*fields))
    assert _sent(client) == [line(text) for text in frozen.ALARM.values()]

    # Another bed of the same action was stopped while this one waited to send.
    client.write_gatt_char.reset_mock()
    with (
        ALARM_WRITE_ADMISSION.set(Mock(side_effect=asyncio.CancelledError)),
        pytest.raises(asyncio.CancelledError),
    ):
        await coordinator.controller.configure_alarm(request(*next(iter(frozen.ALARM))))
    assert _sent(client) == []


# Sessions the app ends


async def _pass(hass, freezer, seconds):
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_home_assistant_ends_each_session_once(hass, link, freezer):
    coordinator = await link("keiko")
    timers.watch_timers(hass, coordinator.entry, coordinator)
    await _run(coordinator, "set_massage", True)
    await _run(coordinator, "set_heat", "5")
    await _run(coordinator, "set_massage_timer", 10)
    # Another connection has its own controller. The session goes on.
    client = _client()
    await link.attach(coordinator, client)
    client.write_gatt_char.reset_mock()
    await _pass(hass, freezer, 299)
    assert _sent(client) == []
    await _pass(hass, freezer, 2)
    assert _sent(client) == [line("AT+T00")]
    await _pass(hass, freezer, 300)
    assert _sent(client) == [line("AT+T00"), line("AT+A00")]
    known = coordinator.controller_state
    assert known[MASSAGE_ACTIVE] is False and known[state.HEAT] == "off"
    await _pass(hass, freezer, 7200)
    assert len(_sent(client)) == 2


async def test_a_manual_off_leaves_no_second_off(hass, link, freezer):
    coordinator = await link("sol")
    timers.watch_timers(hass, coordinator.entry, coordinator)
    client = coordinator.client
    client.write_gatt_char.reset_mock()
    await _run(coordinator, "set_massage", True)
    await _run(coordinator, "set_massage_timer", 0)
    await _pass(hass, freezer, 3601)
    assert _sent(client) == [line("AT+A01"), line("AT+A00")]


async def test_a_waiting_off_does_not_cut_an_extended_session(hass, link, freezer):
    coordinator = await link("sol")
    timers.watch_timers(hass, coordinator.entry, coordinator)
    await _run(coordinator, "set_massage", True)
    await _run(coordinator, "set_massage_timer", 5)
    client = coordinator.client
    # The blocked write below has a time limit of its own.
    await _pass(hass, freezer, 299)
    client.write_gatt_char.reset_mock()
    writing, finish = asyncio.Event(), asyncio.Event()

    async def slow(*_, **__):
        writing.set()
        await finish.wait()

    client.write_gatt_char.side_effect = slow
    extend = asyncio.create_task(_run(coordinator, "set_massage_timer", 60))
    await writing.wait()
    freezer.tick(timedelta(seconds=2))
    async_fire_time_changed(hass, dt_util.utcnow())
    await asyncio.sleep(0)
    finish.set()
    await extend
    await hass.async_block_till_done()
    assert _sent(client) == [line("AT+Q60")]


async def test_the_timer_does_not_borrow_the_turn_that_armed_it(hass, link):
    coordinator = await link("sol")
    armed = []

    def arm(*_):
        armed.append(current_command_context())
        return lambda: None

    with patch.object(timers, "async_call_later", arm):
        timers.watch_timers(hass, coordinator.entry, coordinator)
        await _run(coordinator, "set_massage", True)
    assert armed == [None]


async def test_a_lost_off_is_tried_again_for_a_few_minutes(hass, link, freezer, caplog):
    coordinator = await link("sol")
    timers.watch_timers(hass, coordinator.entry, coordinator)
    client = coordinator.client
    await _run(coordinator, "set_massage", True)
    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = [BleakError("busy"), None]
    await _pass(hass, freezer, 3601)
    assert coordinator.controller_state[MASSAGE_ACTIVE] is True
    await _pass(hass, freezer, timers.RETRY_SECONDS + 1)
    assert _sent(client) == [line("AT+A00")] * 2
    assert coordinator.controller_state[MASSAGE_ACTIVE] is False

    client.write_gatt_char.reset_mock(side_effect=True)
    await _run(coordinator, "set_massage", True)
    client.write_gatt_char.side_effect = BleakError("gone")
    await _pass(hass, freezer, 3601)
    for _ in range(timers.ATTEMPTS + 2):
        await _pass(hass, freezer, timers.RETRY_SECONDS + 1)
    assert client.write_gatt_char.await_count == 1 + timers.ATTEMPTS
    assert "Turn it off by hand" in caplog.text
    assert coordinator.controller_state[MASSAGE_ACTIVE] is True


async def test_a_running_session_survives_a_restart(hass, link, freezer):
    before = await link("keiko")
    await _run(before, "set_massage", True)
    await _run(before, "set_heat", "90")
    saved = before.controller.persisted_app_state
    await _run(before, "set_heat", "off")
    assert set(before.controller.persisted_app_state) == {"massage"}

    after = await link("keiko")
    after.controller_state.clear()
    timers.watch_timers(hass, after.entry, after)
    client = after.client
    client.write_gatt_char.reset_mock()
    after.controller.restore_persisted_app_state(saved)
    known = after.controller_state
    assert known[MASSAGE_ACTIVE] and known[MASSAGE_TIMER_MINUTES] == 60
    assert known[state.HEAT] == "90"
    await _pass(hass, freezer, 3601)
    assert _sent(client) == [line("AT+A00")]
    # A later controller must not bring the ended session back.
    after.controller.restore_persisted_app_state(saved)
    assert known[MASSAGE_ACTIVE] is False
    after.controller.restore_persisted_app_state({"massage": ["soon", 7], "heat": 3})


# The held base


@pytest.mark.parametrize("control", frozen.MOVES)
@pytest.mark.parametrize("end", ["release", "stop", "expiry"])
async def test_a_move_is_one_line_and_always_ends_with_stop(link, control, end):
    coordinator = await link()
    client = coordinator.client
    client.write_gatt_char.reset_mock()
    lease = HoldLease(owner="card", generation=1, action="up", duration_s=1)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control(control, 1000), kind=CommandKind.HOLD, lease=lease
            )
        )
        await asyncio.sleep(0.4)
        assert _sent(client) == [line(frozen.MOVES[control])]
        if end == "stop":
            await coordinator.async_stop_command()
        elif end == "release":
            await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(2)
    # Stop itself repeats the line, in case the move's own was lost.
    stops = 2 if end == "stop" else 1
    assert _sent(client) == [line(frozen.MOVES[control]), *[line(frozen.STOP)] * stops]


@pytest.mark.parametrize("failure", ["link", "write"])
async def test_a_bed_that_lost_the_link_is_stopped_on_a_new_one(link, failure):
    coordinator = await link()
    old = coordinator.client
    old.write_gatt_char.reset_mock()
    new = _client()

    async def reconnect(**_):
        if coordinator.client is not new:
            await link.attach(coordinator, new)
        return True

    with virtual_clock(), patch.object(coordinator, "async_ensure_connected", reconnect):
        coordinator._client = old

        async def move():
            with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
                task = asyncio.create_task(_run(coordinator, "hold_control", "back_up", 5000))
                await asyncio.sleep(0.4)
            return task

        task = await move()
        assert _sent(old) == [line("AT+U0001")]
        if failure == "link":
            old.is_connected = False
            coordinator.controller.on_disconnect()
        else:
            old.write_gatt_char.side_effect = BleakError("lost")
            await asyncio.sleep(5)
            old.is_connected = False
        with pytest.raises(HomeAssistantError):
            await task
        for _ in range(100):
            if len(_sent(new)) == 2:
                break
            await asyncio.sleep(0.01)
    assert _sent(new) == [wire.clock(dt_util.now()), line(frozen.STOP)]


@pytest.mark.parametrize("variant", app.MATTRESSES)
async def test_a_mattress_moves_nothing(link, variant):
    coordinator = await link(variant)
    controller, client = coordinator.controller, coordinator.client
    client.write_gatt_char.reset_mock()
    assert controller.motor_control_specs == controller.held_control_options == ()
    assert not controller.supports_stop_all and controller.execution.hold is None
    for name in ("move_back_up", "move_legs_down", "preset_flat"):
        with pytest.raises(ServiceValidationError):
            await _run(coordinator, name)
    await coordinator.async_stop_command()
    client.write_gatt_char.assert_not_awaited()
