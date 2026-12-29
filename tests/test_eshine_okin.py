"""Accepted eShine app vectors and deliberate HA session/framing corrections."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.app_profiles import hidden_generic_fields, per_side_profile
from custom_components.adjustable_bed.bed_traits import bed_traits
from custom_components.adjustable_bed.beds import base
from custom_components.adjustable_bed.beds.base import BedController
from custom_components.adjustable_bed.beds.eshine_okin.controller import EshineOkinController
from custom_components.adjustable_bed.beds.eshine_okin.protocol import (
    COMMANDS,
    HELD,
    NOTIFY_UUID,
    SERVICE_UUID,
    WRITE_UUID,
    alarm_frame,
    clock_frame,
    parse_notification,
)
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.const import (
    BED_TYPE_ESHINE_OKIN,
    CONF_CONNECTION_MODE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_PROTOCOL_VARIANT,
    CONNECTION_MODE_ALWAYS,
    ESHINE_OKIN_PROFILES,
)
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedCommandTimedOutError
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from custom_components.adjustable_bed.validators import get_variants_for_bed_type
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import state_writer

NOW = datetime.fromisoformat("2026-11-03T14:47:09+01:00")


def fake_client(properties=("notify",)):
    write = SimpleNamespace(uuid=WRITE_UUID, properties=["write-without-response"], handle=1)
    notify = SimpleNamespace(uuid=NOTIFY_UUID, properties=list(properties), handle=2)
    client = MagicMock(
        is_connected=True,
        services=[
            SimpleNamespace(
                uuid=SERVICE_UUID,
                characteristics=[write, notify],
            )
        ],
    )
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def make(profile="eshine_e5000", *, properties=("notify",)):
    coordinator = MagicMock(position_started_at=None)
    coordinator.address = "AA:BB:CC:DD:EE:22"
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 3
    coordinator.motor_pulse_delay_ms = 999
    coordinator.controller_state = {}
    coordinator.handle_controller_state_updates.side_effect = state_writer(coordinator.controller_state)
    coordinator.client = fake_client(properties)
    return EshineOkinController(coordinator, profile=profile)


@pytest.fixture
def pauses(monkeypatch):
    delays = []

    async def pause(seconds, cancel):
        delays.append(seconds)
        return cancel.is_set()

    monkeypatch.setattr(EshineOkinController, "_pause", staticmethod(pause))
    return delays


def frames(ctrl):
    return [bytes(c.args[1]).hex() for c in ctrl.client.write_gatt_char.call_args_list]


# All 24 reachable fixed logical constructors. There is a second raw implementation
# of the chord; clock/alarm are the other two logical constructors.
VECTORS = [
    ("query_alarm", "00c0"),
    ("query_state", "00b0"),
    ("disable_alarm", "070500000000000000"),
    ("massage_wave", "05021000000000"),
    ("stop", "05020000000000"),
    ("tv", "05020000400000"),
    ("anti_snore", "05020000800000"),
    ("zero_g", "05020000100000"),
    ("feet_down", "05020000000800"),
    ("feet_up", "05020000000400"),
    ("head_down", "05020000000200"),
    ("head_up", "05020000000100"),
    ("pillow_down", "05020000002000"),
    ("pillow_up", "05020000001000"),
    ("light", "05020002000000"),
    ("flat", "05020800000000"),
    ("reading", "05020000200000"),
    ("memory_1", "05020001000000"),
    ("massage_foot_strength", "05020000040000"),
    ("massage_head_strength", "05020000080000"),
    ("massage_timer", "05020000020000"),
    ("massage_off", "05020200000000"),
    ("massage_on", "05020000010000"),
    ("flat_zero_g", "05020800100000"),
]


@pytest.mark.parametrize(("action", "wire"), VECTORS)
async def test_every_fixed_constructor(action, wire, pauses):
    ctrl = make("eshine_e3101g" if action == "memory_1" else "eshine_e5000")
    await ctrl.async_discover_capabilities()
    ctrl._observed["massage"] = {"enabled": True}
    await ctrl.execute_action(action)
    expected = [wire] * (3 if action in HELD else 1)
    if action in HELD:
        expected.append("05020000000000")
    if action.startswith("massage_") or action == "light":
        expected.append("00b0")
    assert frames(ctrl) == expected
    assert all(c.kwargs["response"] is False for c in ctrl.client.write_gatt_char.call_args_list)
    if action in HELD:
        assert pauses[:3] == [0.3, 0.3, 0.2]
    if action.startswith("massage_"):
        assert pauses == [0.05]


@pytest.mark.parametrize("profile", ESHINE_OKIN_PROFILES)
def test_explicit_profiles_and_entity_contracts(profile):
    ctrl = make(profile)
    options = get_bed_type_options()
    assert any("eShine" in name and "E2000" in name for name in (o["label"] for o in options))
    assert get_variants_for_bed_type(BED_TYPE_ESHINE_OKIN) == ESHINE_OKIN_PROFILES
    assert bed_traits(BED_TYPE_ESHINE_OKIN).no_angle_feedback
    assert {s.key for s in ctrl.motor_control_specs} == (
        {"head", "feet", "pillow"} if profile == "eshine_e5000" else {"head", "feet"}
    )
    assert ctrl.supports_massage == (profile in {"eshine_e30003100", "eshine_e5000"})
    assert ctrl.supports_lights == (profile != "eshine_e2000")
    assert ctrl.memory_slot_count == (1 if profile == "eshine_e3101g" else 0)
    assert ctrl.clock_alarm_preset_options == (
        ("zero_g", "flat", "massage") if ctrl.supports_massage else ("zero_g", "flat")
    )
    assert not ctrl.supports_position_feedback
    assert not ctrl.supports_single_address_pairing
    assert ctrl.motor_pulse_settings() == (3, 300)
    hidden = hidden_generic_fields(BED_TYPE_ESHINE_OKIN, profile)
    assert {CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_MOTOR_PULSE_DELAY_MS} <= hidden
    assert CONF_PROTOCOL_VARIANT not in hidden and CONF_MOTOR_PULSE_COUNT not in hidden
    assert per_side_profile(BED_TYPE_ESHINE_OKIN, profile).variant_owned
    assert {s.key for s in ctrl.controller_state_sensor_specs} == (
        {"eshine_okin_alarm", "eshine_okin_massage"}
        if ctrl.supports_massage
        else {"eshine_okin_alarm"}
    )


@pytest.mark.parametrize("profile", ["auto", "", "unKnown", "e2000", "eshine_e6000"])
def test_no_profile_inference(profile):
    with pytest.raises(ValueError, match="Choose"):
        make(profile)


@pytest.mark.parametrize(
    "action", ["pillow_up", "pillow_down", "light", "massage_on", "massage_wave"]
)
async def test_profile_gates_before_writing(action, pauses):
    ctrl = make("eshine_e2000")
    await ctrl.async_discover_capabilities()
    with pytest.raises(ValueError):
        await ctrl.execute_action(action)
    assert frames(ctrl) == []


@pytest.mark.parametrize("properties", [("notify",), ("indicate",), ("notify", "indicate")])
async def test_session_initial_queries_and_subscription(properties, pauses):
    ctrl = make(properties=properties)
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    await ctrl.start_notify()
    assert frames(ctrl) == ["00b0", "00c0"]
    ctrl.client.start_notify.assert_awaited_once()
    assert pauses == [0.2]
    await ctrl.stop_notify()
    assert ctrl._session is None
    ctrl.client.stop_notify.assert_awaited_once()


@pytest.mark.parametrize("defect", ["service", "write", "notify", "write_mode", "subscribe"])
async def test_exact_gatt_roles_required(defect):
    ctrl = make()
    service = ctrl.client.services[0]
    if defect == "service":
        service.uuid = "0000fff0-0000-1000-8000-00805f9b34fb"
    if defect == "write":
        service.characteristics[0].uuid = NOTIFY_UUID
    if defect == "notify":
        service.characteristics[1].uuid = WRITE_UUID
    if defect == "write_mode":
        service.characteristics[0].properties = ["write"]
    if defect == "subscribe":
        service.characteristics[1].properties = ["read"]
    with pytest.raises(ValueError, match="exact UART"):
        await ctrl.async_discover_capabilities()


async def test_cancellation_release_ignores_cancel_and_never_reuses_mutable_packet(pauses):
    ctrl = make()
    await ctrl.async_discover_capabilities()

    async def cancel_on_write(*args, **kwargs):
        ctrl._coordinator.cancel_command.set()

    ctrl.client.write_gatt_char.side_effect = cancel_on_write
    await ctrl.move_head_up()
    assert frames(ctrl) == ["05020000000100", "05020000000000"]
    assert pauses == [0.2]


async def test_task_cancel_and_ble_error_still_release(pauses):
    for error in (asyncio.CancelledError(), BleakError("write failed")):
        ctrl = make()
        await ctrl.async_discover_capabilities()
        ctrl.client.write_gatt_char.side_effect = [error, None]
        with pytest.raises(type(error)):
            await ctrl.move_head_up()
        assert frames(ctrl) == ["05020000000100", "05020000000000"]


async def test_changed_session_cannot_receive_repeat_or_stop(pauses, monkeypatch):
    ctrl = make()
    await ctrl.async_discover_capabilities()
    original = ctrl.client

    async def swap(seconds, cancel):
        ctrl._coordinator.client = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
        return False

    monkeypatch.setattr(ctrl, "_pause", swap)
    with pytest.raises(ConnectionError):
        await ctrl.move_head_up()
    assert len(original.write_gatt_char.call_args_list) == 1
    ctrl.client.write_gatt_char.assert_not_awaited()


async def test_cancelled_delayed_queries_do_not_survive_operation(pauses, monkeypatch):
    ctrl = make()
    await ctrl.async_discover_capabilities()

    async def cancel(seconds, event):
        event.set()
        return True

    monkeypatch.setattr(ctrl, "_pause", cancel)
    await ctrl.execute_action("massage_on")
    assert frames(ctrl) == ["05020000010000"]


def test_clock_and_alarm_vectors():
    assert clock_frame(NOW).hex() == "07041a0b03020e2f09"
    assert clock_frame(NOW.replace(year=1999)).hex() == "0704ff0b03030e2f09"
    assert alarm_frame(NOW, 16, 30, "zero_g").hex() == "07050401101e000101"
    assert alarm_frame(NOW, 12, 0, "flat").hex() == "070508090c00000101"
    assert alarm_frame(NOW.replace(day=7), 12, 0, "massage").hex() == "070501080c00000101"


@pytest.mark.parametrize(
    ("now", "hour", "day"),
    [
        ("2026-12-26T06:59:00", 7, 0x40),
        ("2026-12-26T07:00:00", 7, 0x01),
        ("2026-12-27T06:01:00", 6, 0x02),
        ("2026-12-28T06:59:59.999999", 7, 0x02),
        ("2026-12-28T07:00:00.000100", 7, 0x04),
    ],
)
def test_alarm_rollover_uses_the_next_local_minute_occurrence(now, hour, day):
    assert alarm_frame(datetime.fromisoformat(now), hour, 0, "zero_g")[2] == day


async def test_alarm_double_set_query_order_and_clock(pauses, monkeypatch):
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.eshine_okin.controller.dt_util.now", lambda: NOW
    )
    ctrl = make()
    await ctrl.async_discover_capabilities()
    await ctrl.configure_clock_alarm(enabled=True, weekdays=(), hour=16, minute=30, preset="flat")
    assert frames(ctrl) == ["07050409101e000101", "00c0", "07050409101e000101", "00c0"]
    assert pauses == [0.2, 0.2]
    ctrl.client.write_gatt_char.reset_mock()
    await ctrl.configure_clock_alarm(enabled=False, weekdays=(), hour=0, minute=0, preset="zero_g")
    assert frames(ctrl) == ["070500000000000000", "00c0"]
    ctrl.client.write_gatt_char.reset_mock()
    await ctrl.sync_clock()
    assert frames(ctrl) == ["07041a0b03020e2f09", "00c0"]


@pytest.mark.parametrize(
    ("seconds", "index"),
    [(0, 0), (1, 1), (599, 1), (600, 1), (601, 2), (1200, 2), (1800, 3), (65535, 110)],
)
def test_timer_and_unclamped_consumer_arithmetic(seconds, index):
    data = bytearray.fromhex("a50b0e00000000ffff000000000100")
    data[4:6] = seconds.to_bytes(2, "big")
    parsed = parse_notification(bytes(data), NOW)
    assert parsed is not None
    group, state = parsed
    assert group == "massage" and state["timer_index"] == index
    assert state["head"] == (6 if index else 0)
    assert state["foot"] == (86 if index else 0)
    assert state["wave"] == (-1 if index else 0)
    assert state["light"] is True and state["combined"] == 86


@pytest.mark.parametrize(
    ("packet", "enabled", "selection"),
    [
        ("a50c0e00000110200001", True, 1),
        ("a50c0e00000910200001", True, 2),
        ("a50c0e00000810200002", True, 3),
        ("a50c0e00000000000001", False, 1),
        ("a50c0e00000000000002", True, 0),
        ("a50c0e000008ffff0001", True, 3),
        ("a50c0e00000810200000", False, 1),
    ],
)
def test_alarm_consumers(packet, enabled, selection):
    parsed = parse_notification(bytes.fromhex(packet), NOW)
    assert parsed is not None
    group, state = parsed
    assert group == "alarm"
    assert state["enabled"] is enabled and state["selection"] == selection
    if packet.endswith("ffff0001"):
        assert state["date"] == "2026-11-13T19:15:09+01:00"


@pytest.mark.parametrize("header,length", [("a50b0e", 14), ("a50c0e", 10)])
def test_truncated_packets_are_atomic_and_unknown_headers_ignored(header, length):
    for n in range(length):
        assert parse_notification((bytes.fromhex(header) + bytes(30))[:n], NOW) is None
    assert parse_notification(bytes.fromhex("fffe16") + bytes(17), NOW) is None
    assert parse_notification(bytes.fromhex("a50b0e000258010101000000000100"), NOW)[0] == "massage"


async def test_receive_state_entity_attributes_stale_callbacks_and_reconnect(pauses):
    ctrl = make()
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    notify, receive = ctrl.client.start_notify.call_args.args
    receive(notify, bytearray.fromhex("a50b0e000258010101000000000100"))
    state = cast(dict[str, Any], ctrl._coordinator.controller_state)
    assert state["under_bed_lights_on"] is True
    assert state["eshine_okin_massage_data"]["head"] == 1
    receive(notify, bytearray.fromhex("fffe16") + bytearray(17))
    receive(notify, bytearray.fromhex("a50c0e00000810200001"))
    assert state["eshine_okin_alarm_data"]["selection"] == 3
    await ctrl.stop_notify()
    receive(notify, bytearray.fromhex("a50b0e000000010101000000000000"))
    assert state["under_bed_lights_on"] is None
    await ctrl.async_discover_capabilities()
    assert state["under_bed_lights_on"] is None
    assert state["eshine_okin_alarm_data"] is None
    await ctrl.start_notify()
    receive(notify, bytearray.fromhex("a50b0e000258010101000000000000"))
    assert state["under_bed_lights_on"] is None



@pytest.mark.parametrize(
    ("press", "reply", "expected"),
    [
        # Light on in the reply, so Off toggles it.
        ("lights_off", "a50b0e000258010101000000000100", ["05020002000000"] * 3 + ["05020000000000", "00b0"]),
        # Massage on in the reply, so the wave steps.
        ("massage_mode_step", "a50b0e000258010101000000000000", ["05021000000000", "00b0"]),
        # Massage on in the reply, so the toggle turns it off.
        ("massage_toggle", "a50b0e000258010101000000000000", ["05020200000000", "00b0"]),
    ],
)
async def test_first_press_after_reconnect_waits_for_the_state_reply(pauses, press, reply, expected):
    ctrl = make()
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    notify, receive = ctrl.client.start_notify.call_args.args
    ctrl.client.write_gatt_char.reset_mock()
    # The connect-time reply has not arrived yet when the control runs.
    pressed = asyncio.create_task(getattr(ctrl, press)())
    async with asyncio.timeout(1):
        while not ctrl.client.write_gatt_char.called:
            await asyncio.sleep(0)
    assert frames(ctrl) == ["00b0"]
    assert not pressed.done()
    receive(notify, bytearray.fromhex(reply))
    async with asyncio.timeout(1):
        await pressed
    assert frames(ctrl) == ["00b0", *expected]


@pytest.mark.parametrize("press", ["lights_off", "massage_mode_step", "massage_toggle"])
@pytest.mark.parametrize("with_report", [False, True])
async def test_stop_while_waiting_for_the_state_reply_returns_quietly(pauses, press, with_report):
    ctrl = make()
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    notify, receive = ctrl.client.start_notify.call_args.args
    ctrl.client.write_gatt_char.reset_mock()

    async def stop_after_query(*args, **kwargs):
        ctrl._coordinator.cancel_command.set()
        if with_report:  # A report arriving with STOP does not resume the control.
            receive(notify, bytearray.fromhex("a50b0e000258010101000000000100"))

    ctrl.client.write_gatt_char.side_effect = stop_after_query
    async with asyncio.timeout(1):
        await getattr(ctrl, press)()
    assert frames(ctrl) == ["00b0"]

async def test_held_named_preset_and_chord_use_same_frames_without_invented_save(pauses):
    ctrl = make()
    await ctrl.async_discover_capabilities()
    await ctrl.hold_control("flat_zero_g", 5500)
    assert set(frames(ctrl)[:-1]) == {"05020800100000"}
    assert frames(ctrl)[-1] == "05020000000000"
    assert pauses[-1] == 0.2
    ctrl.client.write_gatt_char.reset_mock()
    ctrl.client.write_gatt_char.side_effect = TimeoutError("ATT timeout")
    with pytest.raises(TimeoutError):
        await ctrl.hold_control("head_up", 600)
    assert len(frames(ctrl)) == 2  # Failing move followed by attempted release.


@pytest.mark.parametrize("profile", ESHINE_OKIN_PROFILES)
async def test_factory_and_manual_selection(hass, profile):
    from homeassistant.const import CONF_ADDRESS
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.const import CONF_BED_TYPE, DOMAIN
    from custom_components.adjustable_bed.controller_factory import create_controller
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.validators import is_valid_variant_for_bed_type

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:22",
            CONF_BED_TYPE: BED_TYPE_ESHINE_OKIN,
            CONF_PROTOCOL_VARIANT: profile,
        },
    )
    coordinator = AdjustableBedCoordinator(hass, entry)
    controller = await create_controller(
        coordinator, BED_TYPE_ESHINE_OKIN, protocol_variant=profile, client=None
    )
    assert isinstance(controller, EshineOkinController) and controller.profile.key == profile
    assert is_valid_variant_for_bed_type(BED_TYPE_ESHINE_OKIN, profile)
    assert not is_valid_variant_for_bed_type(BED_TYPE_ESHINE_OKIN, "auto")
    from tests.form_helpers import finish_new_bed, start_new_bed

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    result = await start_new_bed(flow, "typed", f"eshine_okin:{profile}", "AA:BB:CC:DD:EE:22")
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert saved[CONF_BED_TYPE] == BED_TYPE_ESHINE_OKIN
    assert saved[CONF_PROTOCOL_VARIANT] == profile


async def _ha_target(hass, profile):
    from homeassistant.config_entries import ConfigEntryState
    from homeassistant.const import CONF_ADDRESS, CONF_NAME
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed import services
    from custom_components.adjustable_bed.const import CONF_BED_TYPE, DOMAIN
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="eShine",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:22",
            CONF_NAME: "eShine",
            CONF_BED_TYPE: BED_TYPE_ESHINE_OKIN,
            CONF_PROTOCOL_VARIANT: profile,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_CONNECTION_MODE: CONNECTION_MODE_ALWAYS,
        },
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._controller = EshineOkinController(coordinator, profile=profile)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.data[CONF_ADDRESS])},
    )
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await services.async_register_services(hass)
    return coordinator, device.id


@pytest.fixture
async def ha_target(hass):
    coordinator, device_id = await _ha_target(hass, "eshine_e5000")
    coordinator.async_execute_controller_command = AsyncMock()
    return coordinator, device_id


@pytest.fixture
async def scheduled_eshine(hass, request):
    coordinator, device_id = await _ha_target(hass, getattr(request, "param", "eshine_e3101g"))
    coordinator._client = client = fake_client()
    ctrl = coordinator._controller
    assert isinstance(ctrl, EshineOkinController)
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    client.write_gatt_char.reset_mock()
    try:
        yield coordinator, ctrl, client, device_id
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("scheduled_eshine", ["eshine_e30003100"], indirect=True)
@pytest.mark.parametrize("leased", [False, True])
async def test_stop_preempts_a_stalled_light_status_write(scheduled_eshine, leased):
    coordinator, ctrl, client, _ = scheduled_eshine
    waiting, unblock = asyncio.Event(), asyncio.Event()
    wire = []

    async def write(_char, data, **_kwargs):
        if data == bytes.fromhex("00b0"):
            waiting.set()
            await unblock.wait()
        wire.append(data.hex())

    async def stop_after_query():
        async with asyncio.timeout(1):
            await waiting.wait()
        await coordinator.async_stop_command()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
        assert ctrl.reconnect_for_explicit_stop
        wire.clear()
        light = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("light", 1000),
                kind=CommandKind.HOLD,
                lease=HoldLease("card", 1, "light", 0.25),
            )
            if leased else coordinator.async_execute_controller_command(lambda ctrl: ctrl.lights_toggle())
        )
        stop = asyncio.create_task(stop_after_query())
        try:
            await asyncio.wait({stop}, timeout=2)
            assert stop.done()
            await stop
            assert wire == ["05020002000000", "05020000000000", "05020000000100", "05020000000000"]
        finally:
            unblock.set()
            await asyncio.gather(light, stop, return_exceptions=True)


@pytest.mark.parametrize("completed", [0, 1])
async def test_confirmed_save_reports_a_stalled_key_write_after_release(
    hass, scheduled_eshine, completed
):
    from custom_components.adjustable_bed.const import DOMAIN

    _, _, client, device_id = scheduled_eshine
    wire = []

    async def write(_char, data, **_kwargs):
        if data == bytes.fromhex("05020001000000") and len(wire) == completed:
            await asyncio.Event().wait()
        wire.append(data.hex())

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(BedCommandTimedOutError):
        await hass.services.async_call(
            DOMAIN, "save_preset", {"device_id": [device_id], "preset": 1, "confirmed": True},
            blocking=True,
        )
    assert wire == ["05020001000000"] * completed + ["05020000000000"]


@pytest.mark.parametrize("fresh", [True, False, None, "late"])
async def test_e3101g_light_uses_a_fresh_report_after_toggle(hass, scheduled_eshine, fresh):
    from custom_components.adjustable_bed.light import _light_entities_for

    coordinator, _, client, _ = scheduled_eshine
    notify, receive = client.start_notify.call_args.args
    (light,) = _light_entities_for(hass, coordinator)
    light.hass = hass
    off = bytearray.fromhex("a50b0e0000000000000000000000")
    on = bytearray.fromhex("a50b0e0000000000000000000001")
    receive(notify, off)
    query_count = 0
    wire = []

    async def write(_char, data, **_kwargs):
        nonlocal query_count
        wire.append(data.hex())
        if data.hex() in {"05020002000000", "05020000000000"} and not query_count:
            receive(notify, off)  # A late report from before this press.
        if data == bytes.fromhex("00b0"):
            query_count += 1
            if query_count == 2 and fresh is not None:
                receive(notify, on if fresh else off)
                assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await light.async_turn_on()
        assert wire == ["05020002000000", "05020000000000", "00b0"]
        wire.clear()
        if fresh == "late":
            receive(notify, on)  # A delayed reply to the first post-release query.
        if fresh is None:
            with pytest.raises(ValueError, match="Refresh light state"):
                await light.async_turn_on()
        else:
            await light.async_turn_on()
        expected = [] if fresh == "late" else ["00b0"]
        if fresh is False:
            expected.extend(["05020002000000", "05020000000000", "00b0"])
        assert wire == expected


@pytest.mark.parametrize("report_before_query_ends", [True, False])
@pytest.mark.parametrize("stopped", [False, True])
async def test_e3101g_light_ignores_reports_from_an_unfinished_query(
    hass, scheduled_eshine, report_before_query_ends, stopped
):
    from custom_components.adjustable_bed.light import _light_entities_for

    coordinator, _, client, _ = scheduled_eshine
    notify, receive = client.start_notify.call_args.args
    (light,) = _light_entities_for(hass, coordinator)
    light.hass = hass
    off = bytearray.fromhex("a50b0e0000000000000000000000")
    on = bytearray.fromhex("a50b0e0000000000000000000001")
    receive(notify, off)
    pending = asyncio.Event()
    queries = 0
    wire = []

    async def write(_char, data, **_kwargs):
        nonlocal queries
        wire.append(data.hex())
        if data != bytes.fromhex("00b0"):
            return
        queries += 1
        if queries == 1:
            if report_before_query_ends:
                receive(notify, off)
            if stopped:
                pending.set()
                await asyncio.Event().wait()
            raise BleakError("status write failed")
        receive(notify, on)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        if stopped:
            turn_on = asyncio.create_task(light.async_turn_on())
            try:
                async with asyncio.timeout(1):
                    await pending.wait()
                await coordinator.async_stop_command()
                await turn_on
            finally:
                if not turn_on.done():
                    turn_on.cancel()
                await asyncio.gather(turn_on, return_exceptions=True)
        else:
            with pytest.raises(BedCommandFailedError, match="status write failed"):
                await light.async_turn_on()
        assert wire[:3] == ["05020002000000", "05020000000000", "00b0"]
        if not report_before_query_ends:
            receive(notify, off)

        wire.clear()
        await light.async_turn_on()
        assert wire == ["00b0"]
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True


async def test_e3101g_light_query_discards_provisional_status_on_link_replacement(pauses):
    ctrl = make("eshine_e3101g")
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    old_client = ctrl.client
    notify, receive = old_client.start_notify.call_args.args
    off = bytearray.fromhex("a50b0e0000000000000000000000")
    on = bytearray.fromhex("a50b0e0000000000000000000001")
    state = ctrl._coordinator.controller_state
    receive(notify, off)

    async def write(_char, data, **_kwargs):
        if data == bytes.fromhex("00b0"):
            receive(notify, on)
            assert state.get(UNDER_BED_LIGHTS_ON) is False
            ctrl.on_disconnect()
            ctrl._coordinator.client = fake_client()
            await ctrl.async_discover_capabilities()

    old_client.write_gatt_char.side_effect = write
    with pytest.raises(ConnectionError, match="session changed"):
        await ctrl.lights_on()
    assert state.get(UNDER_BED_LIGHTS_ON) is None
    await ctrl.start_notify()
    fresh_notify, fresh_receive = ctrl.client.start_notify.call_args.args
    receive(notify, off)
    assert state.get(UNDER_BED_LIGHTS_ON) is None
    fresh_receive(fresh_notify, on)
    ctrl.client.write_gatt_char.reset_mock()
    await ctrl.lights_on()
    assert frames(ctrl) == []


@pytest.mark.parametrize(
    "scheduled_eshine", ["eshine_e30003100", "eshine_e3101g", "eshine_e5000"], indirect=True
)
@pytest.mark.parametrize("direct_refresh", [False, True])
async def test_light_retries_failed_stop_before_querying(hass, scheduled_eshine, direct_refresh):
    from custom_components.adjustable_bed.light import _light_entities_for

    coordinator, ctrl, client, _ = scheduled_eshine

    async def refresh():
        if direct_refresh:
            button = next(
                spec for spec in ctrl.controller_button_specs if spec.key == "eshine_okin_query_state"
            )
            await coordinator.async_execute_controller_command(button.press_fn)
        else:
            await light.async_turn_on()

    notify, receive = client.start_notify.call_args.args
    (light,) = _light_entities_for(hass, coordinator)
    light.hass = hass
    receive(notify, bytearray.fromhex("a50b0e0000000000000000000000"))
    on = bytearray.fromhex("a50b0e0000000000000000000001")
    failures = 2
    wire = []

    async def write(_char, data, **_kwargs):
        nonlocal failures
        wire.append(data.hex())
        if data == bytes.fromhex("05020000000000"):
            receive(notify, on)  # Feedback before a successful release is still ineligible.
            if failures:
                failures -= 1
                raise BleakError("release failed")
        elif data == bytes.fromhex("00b0"):
            receive(notify, on)
            assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        with pytest.raises(BedCommandFailedError, match="release failed"):
            await light.async_turn_on()
        assert wire == ["05020002000000", "05020000000000"]
        assert coordinator.is_connected
        wire.clear()
        with pytest.raises(BedCommandFailedError, match="release failed"):
            await refresh()
        assert wire == ["05020000000000"]
        wire.clear()
        await refresh()
        assert wire == ["05020000000000", "00b0"]
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
        wire.clear()
        await light.async_turn_on()
        assert wire == []


async def test_light_release_recovery_fences_the_query_on_a_replaced_link(hass, scheduled_eshine):
    from custom_components.adjustable_bed.light import _light_entities_for

    coordinator, ctrl, client, _ = scheduled_eshine
    notify, receive = client.start_notify.call_args.args
    (light,) = _light_entities_for(hass, coordinator)
    light.hass = hass
    receive(notify, bytearray.fromhex("a50b0e0000000000000000000000"))
    replacement = fake_client()
    client.write_gatt_char.side_effect = [None, BleakError("release failed")]

    async def replace_on_release(_char, data, **_kwargs):
        assert data == bytes.fromhex("05020000000000")
        client.is_connected = False
        ctrl.on_disconnect()
        coordinator._client = replacement
        await ctrl.async_discover_capabilities()

    with virtual_clock():
        with pytest.raises(BedCommandFailedError, match="release failed"):
            await light.async_turn_on()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = replace_on_release
        with pytest.raises(ConnectionError, match="session changed"):
            await light.async_turn_on()
    assert [call.args[1].hex() for call in client.write_gatt_char.call_args_list] == ["05020000000000"]
    replacement.write_gatt_char.assert_not_awaited()
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None


@pytest.mark.parametrize("profile", ESHINE_OKIN_PROFILES)
async def test_alarm_service_validation_and_serialized_execution(hass, ha_target, profile):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.const import DOMAIN

    coordinator, device_id = ha_target
    coordinator._controller = EshineOkinController(coordinator, profile=profile)
    wake_action = "massage" if coordinator.controller.supports_massage else "flat"
    data = {"device_id": [device_id], "enabled": True, "time": "06:30:00", "wake_action": wake_action}
    await hass.services.async_call(DOMAIN, "set_alarm", data, blocking=True)
    coordinator.async_execute_controller_command.assert_awaited_once()
    command = coordinator.async_execute_controller_command.await_args.args[0]
    assert coordinator.async_execute_controller_command.await_args.kwargs["cancel_running"]
    controller = coordinator.controller
    controller.sync_clock = AsyncMock()
    controller.configure_clock_alarm = AsyncMock()
    await command(controller)
    controller.sync_clock.assert_awaited_once()
    controller.configure_clock_alarm.assert_awaited_once_with(
        enabled=True,
        weekdays=(),
        hour=6,
        minute=30,
        preset=wake_action,
        head_level=0,
        foot_level=0,
    )
    coordinator.async_execute_controller_command.reset_mock()
    for invalid in ({**data, "time": "06:30:01"}, {"device_id": [device_id], "enabled": True}):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "set_alarm", invalid, blocking=True)
    coordinator._controller = EshineOkinController(coordinator, profile="eshine_e2000")
    with raises_key("alarm_wake_action_not_supported", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "set_alarm", {**data, "wake_action": "massage"}, blocking=True
        )
    coordinator._bed_type = "eshine"  # E6000 is a different app, despite shared branding.
    coordinator._controller = MagicMock(
        spec=BedController, requires_disconnected_transport=False, alarm_capability=None
    )
    with pytest.raises(ServiceValidationError, match="has no alarm"):
        await hass.services.async_call(DOMAIN, "set_alarm", data, blocking=True)
    coordinator.async_execute_controller_command.assert_not_awaited()


async def test_e3101g_memory_recall_and_confirmed_save(hass, ha_target, pauses):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
    from custom_components.adjustable_bed.const import DOMAIN

    coordinator, device_id = ha_target
    ctrl = make("eshine_e3101g")
    coordinator._controller = ctrl

    async def dispatch(command, **kwargs):
        await command(ctrl)

    coordinator.async_execute_controller_command.side_effect = dispatch
    await ctrl.async_discover_capabilities()
    buttons = _button_entities_for(hass, coordinator)
    recall = next(
        b for b in buttons
        if hasattr(b, "entity_description") and b.entity_description.key == "preset_memory_1"
    )
    save = next(
        b for b in buttons if isinstance(b, ControllerActionButton) and b._spec.key == "program_memory_1"
    )
    recall.hass = save.hass = hass
    assert recall.extra_state_attributes["held_control"] == "memory_1"
    assert save.extra_state_attributes["requires_confirmation"]
    assert "held_control" not in save.extra_state_attributes
    assert save._spec.card.slot == 1
    data = {"device_id": [device_id], "preset": 1}
    with raises_key("button_confirmation_required", ServiceValidationError):
        await save.async_press()
    with raises_key("button_confirmation_required", ServiceValidationError):
        await save.async_press_confirmed(False)
    with raises_key("button_confirmation_required", ServiceValidationError):
        await hass.services.async_call(DOMAIN, "save_preset", data, blocking=True)
    coordinator.async_execute_controller_command.assert_not_awaited()
    assert frames(ctrl) == []

    await recall.async_press()
    assert frames(ctrl) == ["05020001000000"] * 3 + ["05020000000000"]
    ctrl.client.write_gatt_char.reset_mock()
    await hass.services.async_call(DOMAIN, "goto_preset", data, blocking=True)
    assert frames(ctrl) == ["05020001000000"] * 3 + ["05020000000000"]
    ctrl.client.write_gatt_char.reset_mock()
    await save.async_press_confirmed(True)
    confirmed = frames(ctrl)
    assert len(confirmed) >= 20
    assert set(confirmed[:-1]) == {"05020001000000"}
    assert confirmed[-1] == "05020000000000"
    ctrl.client.write_gatt_char.reset_mock()
    await hass.services.async_call(DOMAIN, "save_preset", {**data, "confirmed": True}, blocking=True)
    assert frames(ctrl) == confirmed


@pytest.mark.parametrize("drop_link", [False, True])
async def test_e3101g_repress_waits_for_an_actual_release(pauses, drop_link):
    ctrl = make("eshine_e3101g")
    await ctrl.async_discover_capabilities()
    initial = ctrl.client
    ctrl._coordinator.motor_pulse_count = 1
    initial.write_gatt_char.side_effect = [None, BleakError("release failed")]
    with pytest.raises(BleakError, match="release failed"):
        await ctrl.preset_memory(1)
    assert frames(ctrl) == ["05020001000000", "05020000000000"]
    initial.write_gatt_char.reset_mock(side_effect=True)
    if drop_link:
        initial.is_connected = False
        ctrl.on_disconnect()
        ctrl._coordinator.client = MagicMock(is_connected=True, services=initial.services)
        ctrl.client.write_gatt_char = AsyncMock()
        await ctrl.async_discover_capabilities()

    await ctrl.preset_memory(1)
    expected = ["05020001000000", "05020000000000"]
    assert frames(ctrl) == (expected if drop_link else ["05020000000000", *expected])
    if drop_link:
        initial.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("replace_link", [False, True])
async def test_e3101g_light_releases_before_cancelled_or_replaced_readback(pauses, monkeypatch, replace_link):
    ctrl = make("eshine_e3101g")
    await ctrl.async_discover_capabilities()
    original = ctrl.client

    async def cancel_on_press(*args, **kwargs):
        if args[1] == bytes.fromhex("05020002000000") and not replace_link:
            ctrl._coordinator.cancel_command.set()

    async def pause(seconds, cancel):
        if replace_link and seconds == 0.1:
            ctrl.on_disconnect()
            ctrl._coordinator.client = MagicMock(is_connected=True, services=original.services)
            ctrl.client.write_gatt_char = AsyncMock()
            await ctrl.async_discover_capabilities()
        return cancel.is_set()

    monkeypatch.setattr(ctrl, "_pause", pause)
    original.write_gatt_char.side_effect = cancel_on_press
    if replace_link:
        with pytest.raises(ConnectionError, match="session changed"):
            await ctrl.lights_toggle()
        ctrl.client.write_gatt_char.assert_not_awaited()
    else:
        await ctrl.lights_toggle()
    assert [call.args[1].hex() for call in original.write_gatt_char.call_args_list] == (
        ["05020002000000"] * (3 if replace_link else 1) + ["05020000000000"]
    )


async def test_e3101g_stop_after_memory_sends_only_the_evidenced_release(pauses):
    ctrl = make("eshine_e3101g")
    ctrl._coordinator.position_sides = {}
    await ctrl.async_discover_capabilities()
    await ctrl.preset_memory(1)
    assert ctrl._coordinator.position_started_at is not None
    assert not ctrl.reconnect_for_explicit_stop
    ctrl.client.write_gatt_char.reset_mock()
    await ctrl.stop_all()
    assert frames(ctrl) == ["05020000000000"]


@pytest.mark.parametrize("profile", ESHINE_OKIN_PROFILES)
async def test_platform_exposure_and_entity_queue(hass, ha_target, profile):
    from custom_components.adjustable_bed import sensor
    from custom_components.adjustable_bed.button import (
        ControllerActionButton,
        _button_entities_for,
    )
    from custom_components.adjustable_bed.cover import _cover_entities_for

    coordinator, _ = ha_target
    coordinator._controller = EshineOkinController(coordinator, profile=profile)
    ctrl = coordinator._controller
    covers = _cover_entities_for(hass, coordinator)
    assert len(covers) == (3 if profile == "eshine_e5000" else 2)
    buttons = _button_entities_for(hass, coordinator)
    keys = {b.entity_description.key for b in buttons if hasattr(b, "entity_description")}
    assert {
        "preset_flat",
        "preset_zero_g",
        "preset_anti_snore",
    } <= keys
    has_memory = profile == "eshine_e3101g"
    assert ("preset_tv" in keys) == (not has_memory)
    assert ("preset_reading" in keys) == (not has_memory)
    assert "toggle_light" not in keys  # Feedback light replaces the estimated toggle button.
    assert ("massage_mode_step" in keys) == ctrl.supports_massage
    assert {key for key in keys if "memory_" in key} == (
        {"preset_memory_1"} if has_memory else set()
    )
    extra = next(
        b
        for b in buttons
        if isinstance(b, ControllerActionButton) and b._spec.key == "eshine_okin_flat_zero_g"
    )
    await extra.async_press()
    coordinator.async_execute_controller_command.assert_awaited_once()
    received = []
    await sensor.async_setup_entry(hass, coordinator.entry, received.extend)
    assert any(s.unique_id == coordinator.entity_unique_id("eshine_okin_alarm") for s in received)
    assert (
        any(s.unique_id == coordinator.entity_unique_id("eshine_okin_massage") for s in received)
        == ctrl.supports_massage
    )


@pytest.mark.parametrize("name", ["Smartbed", "prefix Smartbed suffix", "smartbed", "SMARTBED"])
def test_discovery_candidate_never_selects_a_product(name):
    from custom_components.adjustable_bed.detection import detect_bed_type_detailed

    info = MagicMock(name=name)
    info.name, info.device.name = name, name
    info.address, info.rssi = "AA:BB:CC:DD:EE:22", -60
    info.service_uuids, info.manufacturer_data = [SERVICE_UUID], {}
    result = detect_bed_type_detailed(info)
    candidates = [result.bed_type, *(result.ambiguous_types or ())]
    assert (BED_TYPE_ESHINE_OKIN in candidates) == ("Smartbed" in name)
    assert not any("eshine_e" in signal for signal in result.signals)


async def test_public_hold_sync_and_all_target_alarm_preflight(hass, ha_target, monkeypatch):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed import services as eshine_okin_services
    from custom_components.adjustable_bed.const import DOMAIN, SIDE_BOTH

    coordinator, device_id = ha_target
    await hass.services.async_call(
        DOMAIN,
        "hold_control",
        {
            "device_id": [device_id],
            "control": "flat_zero_g",
            "duration": 5.5,
        },
        blocking=True,
    )
    command = coordinator.async_execute_controller_command.await_args.args[0]
    # The checked controller, so the hold is not checked again.
    fake = coordinator.capability_controller
    fake.hold_control = AsyncMock()
    await command(fake)
    fake.hold_control.assert_awaited_once_with("flat_zero_g", 5500)
    coordinator.async_execute_controller_command.reset_mock()
    await hass.services.async_call(DOMAIN, "sync_clock", {"device_id": [device_id]}, blocking=True)
    coordinator.async_execute_controller_command.assert_awaited_once()
    coordinator.async_execute_controller_command.reset_mock()
    # Two physical targets must both validate before either command is queued.
    other = MagicMock(spec=type(coordinator))
    other.bed_type = BED_TYPE_ESHINE_OKIN
    other.name = "E2000"
    other.capability_controller = make("eshine_e2000")
    other.is_connected = True
    other.async_execute_controller_command = AsyncMock()
    monkeypatch.setattr(
        eshine_okin_services,
        "_call_targets",
        lambda call: [(coordinator, SIDE_BOTH), (other, SIDE_BOTH)],
    )
    with raises_key("alarm_wake_action_not_supported", ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                "device_id": [device_id],
                "enabled": True,
                "time": "06:30:00",
                "wake_action": "massage",
            },
            blocking=True,
        )
    coordinator.async_execute_controller_command.assert_not_awaited()
    other.async_execute_controller_command.assert_not_awaited()


async def test_disconnect_hook_immediately_invalidates_live_state_and_old_callbacks(pauses):
    ctrl = make()
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    notify, receive = ctrl.client.start_notify.call_args.args
    receive(notify, bytearray.fromhex("a50b0e000258010101000000000100"))
    assert ctrl._coordinator.controller_state["under_bed_lights_on"] is True
    ctrl.on_disconnect()
    assert ctrl._coordinator.controller_state["under_bed_lights_on"] is None
    # Some transports deliver a queued callback before updating is_connected.
    receive(notify, bytearray.fromhex("a50b0e000258010101000000000100"))
    assert ctrl._coordinator.controller_state["under_bed_lights_on"] is None
    with pytest.raises(ConnectionError):
        await ctrl.write_command(COMMANDS["query_state"])


@pytest.mark.parametrize("caller_cancel", [False, True])
async def test_coordinator_cancellation_drains_delayed_stop(monkeypatch, caller_cancel):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    ctrl = make()
    await ctrl.async_discover_capabilities()
    first_write = asyncio.Event()
    release_started = asyncio.Event()
    allow_release = asyncio.Event()
    original_pause = ctrl._pause

    async def pause(seconds, cancel):
        if seconds == 0.2:
            release_started.set()
            await allow_release.wait()
            return False
        return await original_pause(seconds, cancel)

    async def record(*args, **kwargs):
        first_write.set()

    monkeypatch.setattr(ctrl, "_pause", pause)
    ctrl.client.write_gatt_char.side_effect = record
    operation = asyncio.create_task(ctrl.move_head_up())
    waiting = asyncio.create_task(
        AdjustableBedCoordinator._async_wait_for_controller_operation(
            ctrl._coordinator,
            operation,
            cancel_event=ctrl._coordinator.cancel_command,
            operation_name="command",
            raise_on_cancel=True,
        )
    )
    try:
        async with asyncio.timeout(1):
            await first_write.wait()
            ctrl._coordinator.cancel_command.set()
            await release_started.wait()
            if caller_cancel:
                waiting.cancel()  # A second cancellation while the release task drains.
            assert frames(ctrl) == ["05020000000100"]
            assert not waiting.done()
            allow_release.set()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        assert operation.done()
        assert frames(ctrl) == ["05020000000100", "05020000000000"]
    finally:
        allow_release.set()
        if not waiting.done():
            waiting.cancel()
        await asyncio.gather(waiting, operation, return_exceptions=True)


@pytest.mark.parametrize("profile", ["eshine_e30003100", "eshine_e3101g", "eshine_e5000"])
async def test_reported_light_drives_enabled_entity_and_safe_desired_state(
    hass, ha_target, pauses, monkeypatch, profile
):
    from custom_components.adjustable_bed.light import AdjustableBedOnOffLight, _light_entities_for

    coordinator, _ = ha_target
    ctrl = make(profile)
    coordinator._controller = ctrl
    # Use the real HA callback registry, not a direct call to the entity handler.
    ctrl._coordinator.handle_controller_state_updates.side_effect = (
        coordinator.handle_controller_state_updates
    )
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    notify, receive = ctrl.client.start_notify.call_args.args
    (entity,) = _light_entities_for(hass, coordinator)
    assert isinstance(entity, AdjustableBedOnOffLight)
    assert entity.entity_registry_enabled_default
    entity.hass = hass
    monkeypatch.setattr(entity, "async_write_ha_state", MagicMock())
    await entity.async_added_to_hass()
    try:
        assert entity.is_on is None
        # A bed that never answers still refuses, after asking once.
        monkeypatch.setattr(base, "LIGHT_REPORT_WAIT_SECONDS", 0)
        ctrl.client.write_gatt_char.reset_mock()
        with pytest.raises(ValueError, match="Refresh light state"):
            await ctrl.lights_on()
        assert frames(ctrl) == ["00b0"]
        receive(notify, bytearray.fromhex("a50b0e000258010101000000000100"))
        assert entity.is_on is True
        assert (coordinator.controller_state.get("eshine_okin_massage_data") is not None) == ctrl.supports_massage
        await ctrl.execute_action("query_state")
        ctrl.client.write_gatt_char.reset_mock()
        await ctrl.lights_on()
        assert frames(ctrl) == []  # Reported state already matches, do not toggle.
        await ctrl.lights_off()
        assert frames(ctrl) == ["05020002000000"] * 3 + ["05020000000000", "00b0"]
        assert entity.is_on is True  # No optimistic inversion without telemetry.
        receive(notify, bytearray.fromhex("a50b0e000258010101000000000000"))
        assert entity.is_on is False
        ctrl.on_disconnect()
        assert entity.is_on is None
    finally:
        await entity.async_will_remove_from_hass()


async def test_profile_change_drops_obsolete_actions(hass, ha_target):
    from custom_components.adjustable_bed.button import _button_entities_for

    coordinator, _ = ha_target
    old_keys = [spec.key for spec in coordinator._controller.controller_button_specs]
    coordinator._controller = EshineOkinController(coordinator, profile="eshine_e2000")
    built = {entity.unique_id for entity in _button_entities_for(hass, coordinator)}
    for key in old_keys:
        assert (coordinator.entity_unique_id(key) not in built) == key.startswith(
            "eshine_okin_massage_"
        )


async def test_motor_covers_publish_controller_owned_hold_metadata(hass, ha_target):
    from custom_components.adjustable_bed.cover import _cover_entities_for

    coordinator, _ = ha_target
    covers = _cover_entities_for(hass, coordinator)
    for cover in covers:
        key = cover.entity_description.key
        assert cover.extra_state_attributes["held_control_up"] == f"{key}_up"
        assert cover.extra_state_attributes["held_control_down"] == f"{key}_down"
        assert cover.extra_state_attributes["hold_release_delay_ms"] == 0


async def test_manual_scan_retains_nonprefixed_name_only_app_candidate(hass, monkeypatch):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from tests.test_detection import _make_service_info

    info = _make_service_info(name="prefix Smartbed suffix")
    monkeypatch.setattr(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
        lambda *args, **kwargs: [info],
    )
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    result = await flow.async_step_user()
    assert result["type"] == "form"
    assert info.address in flow._discovered_devices
