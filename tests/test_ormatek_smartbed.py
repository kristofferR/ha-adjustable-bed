"""Frozen OrmatekSmartBed layouts, app actions and session boundaries."""

from __future__ import annotations

import asyncio
import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmError, AlarmRequest
from custom_components.adjustable_bed.beds import okin_wake
from custom_components.adjustable_bed.beds.ormatek_smartbed import controller as app
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles import ormatek_smartbed as profiles
from scripts import wire_contract, wire_store
from scripts.wire_beds.ormatek_smartbed import layouts, vectors
from tests.form_helpers import start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_controller_contract import _FactoryCoordinator

BED = const.BED_TYPE_ORMATEK_SMARTBED
ZERO = vectors()["release"][0]
POSITION = {
    "Zero Gravity": "zero_g",
    "TV": "tv",
    "QS": "anti_snore",
    "M1": "memory_1",
    "M2": "memory_2",
    "None": "none",
}
NOW = datetime(2026, 12, 15, 7, 12, 34, 123456, tzinfo=ZoneInfo("Europe/Oslo"))
VECTORS = json.loads((Path(__file__).parent / "fixtures/ormatek_smartbed/vectors.json").read_text())


@pytest.mark.parametrize(
    ("index", "code"),
    [(row["index"], code) for row in layouts() for code in (None, *row["aliases"])]
    + [(None, "94939")],
)
async def test_manual_and_picture_routes(hass, index, code):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._verification_possible = lambda: False
    result = await start_new_bed(flow, "typed", BED)
    assert result["step_id"] == "profile_questions"
    answers = (
        {const.CONF_PROTOCOL_VARIANT: f"ormatek_{index}"}
        if code is None
        else {const.CONF_PROTOCOL_VARIANT: profiles.CODE_ENTRY, profiles.REMOTE_CODE: code}
    )
    result = await flow.async_step_profile_questions(answers)
    if index is None:
        assert result["errors"] == {profiles.REMOTE_CODE: "apex_remote_code"}
        return
    assert result["step_id"] == "finish_settings"
    result = await flow.async_step_finish_settings({})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result.get("errors")
    assert result["data"][const.CONF_BED_TYPE] == BED
    assert result["data"][const.CONF_PROTOCOL_VARIANT] == f"ormatek_{index}"


@pytest.mark.parametrize("row", layouts(), ids=lambda row: str(row["index"]))
async def test_remote_capabilities(row):
    selected = f"ormatek_{row['index']}"
    fixture = _FactoryCoordinator()
    for code in row["aliases"]:
        fixture.entry.data[profiles.REMOTE_CODE] = code
        by_code = await create_controller(fixture, BED, "15", None)
        assert by_code.profile is profiles.PROFILES[selected]
    controller = await create_controller(fixture, BED, selected, None)
    assert controller.supports_lights is row["system_underbed"]
    assert controller.remote.massage_page_light is row["massage_underbed"]
    assert controller.supports_massage is row["massage_tab"]
    assert controller.memory_slot_count == len(row["favorites_recall_and_save"])
    assert controller.supports_preset_flat is ("flat" in row["system_bottom"])
    assert controller.supports_preset_zero_g is ("zero_gravity" in row["favorites_presets"])
    assert controller.supports_preset_tv is ("tv" in row["favorites_presets"])
    assert controller.alarm_capability.wake_actions == tuple(
        POSITION[choice] for choice in row["wake_ups"]["position_choices"]
    )
    assert controller.alarm_capability.light is row["wake_ups"]["light"]
    assert controller.alarm_capability.massage is row["wake_ups"]["massage"]
    assert not controller.supports_position_feedback


@pytest.mark.parametrize(
    "row",
    [row for row in VECTORS if row["inputs"]["kind"] in ("control", "alarm")],
    ids=lambda row: row["id"],
)
def test_literal_codec_vectors(row):
    params = row["inputs"]
    if params["kind"] == "control":
        frame = codec.frame(params["mask"])
    else:
        frame = codec.schedule_step(
            params["slot"],
            params["step"],
            params["delay_ticks"],
            int(params["payload"], 16),
            int(params["hold"], 16),
        )
    assert frame == vectors()[row["id"]][0]


@pytest.fixture
def bed(hass, monkeypatch, request):
    monkeypatch.setattr(dt_util, "now", lambda: NOW)
    monkeypatch.setattr(dt_util, "utcnow", lambda: NOW.astimezone(UTC))

    async def build(index):
        client = MagicMock(is_connected=True)
        client.services = [
            SimpleNamespace(
                uuid=codec.SERVICE_UUID,
                characteristics=[
                    SimpleNamespace(uuid=codec.WRITE_UUID, properties=["write"]),
                    SimpleNamespace(uuid=okin_wake.NOTIFY_UUID, properties=["notify"]),
                ],
            )
        ]
        client.write_gatt_char = AsyncMock()
        client.start_notify = AsyncMock()
        fixture = _FactoryCoordinator()
        fixture.client = client
        fixture.handle_controller_state_updates = MagicMock()
        fixture.record_command_trace = MagicMock()
        fixture.hold_command_connection = nullcontext
        fixture.hass = hass
        controller = await create_controller(fixture, BED, f"ormatek_{index}", client)
        request.addfinalizer(controller.on_app_state_replaced)
        await controller.async_discover_capabilities()
        return controller, fixture, client

    return build


def _bytes(client):
    return tuple(call.args[1] for call in client.write_gatt_char.await_args_list)


def _alarm(slot: int, **kwargs) -> AlarmRequest:
    fields = {"hour": 7, "minute": 15, "reference_time": NOW, "enabled": True, "slot": slot}
    return AlarmRequest(**{**fields, **kwargs})


def _published(coordinator):
    return {
        update.key: update.value
        for call in coordinator.handle_controller_state_updates.call_args_list
        for update in call.args
    }


@pytest.mark.parametrize("outcome", ("ready", "vendor_rejected", "disconnected"))
async def test_service_changed_is_optional_but_vendor_notify_is_required(bed, outcome):
    c, _, client = await bed(0)
    changed = SimpleNamespace(uuid=okin_wake.SERVICE_CHANGED, properties=["indicate"])
    client.services.append(
        SimpleNamespace(uuid="00001801-0000-1000-8000-00805f9b34fb", characteristics=[changed])
    )
    await c.async_discover_capabilities()
    notify = c._live().notify

    async def subscribe(char, _callback):
        if outcome == "disconnected" and client.start_notify.await_count == 2:
            client.is_connected = False
        if char is changed or outcome == "vendor_rejected":
            raise BleakError("subscription rejected")

    client.start_notify.side_effect = subscribe
    with virtual_clock():
        if outcome == "ready":
            await c.start_notify()
            assert c._subscriptions == [notify]
        else:
            with pytest.raises(ConnectionError if outcome == "disconnected" else BleakError):
                await c.start_notify()
        expected = {"ready": 1, "vendor_rejected": 2, "disconnected": 0}
        assert [call.args[0] for call in client.start_notify.await_args_list] == [
            changed,
            changed,
            *([notify] * expected[outcome]),
        ]
        c.on_disconnect()


@pytest.mark.parametrize("row", layouts(), ids=lambda row: str(row["index"]))
async def test_each_scheduled_effect_reaches_the_configured_receiver(bed, row):
    c, _, client = await bed(row["index"])
    control = vectors()
    presets = {"Zero Gravity": "zero_gravity", "TV": "tv", "QS": "qs", "M1": "m1", "M2": "m2"}
    with virtual_clock():
        for slot, action in enumerate(row["wake_ups"]["position_choices"], 1):
            client.write_gatt_char.reset_mock()
            await c.configure_alarm(_alarm(slot, wake_action=POSITION[action]))
            writes = _bytes(client)
            assert writes[0][2:8] == bytes([slot, 0, 0, 0, 5, 170])
            if action == "None":
                assert len(writes) == 1
            else:
                assert writes[-1][8:] == control[presets[action]][0][2:] + b"\x05"
        client.write_gatt_char.reset_mock()
        for effect in ("light", "massage"):
            alarm = _alarm(99, **{effect: True})
            if row["wake_ups"][effect]:
                await c.configure_alarm(alarm)
                target = (
                    control["bed_light" if effect == "light" else "massage_head"][0][2:] + b"\x00"
                )
                assert _bytes(client)[-1][8:] == target
            else:
                with pytest.raises(AlarmError):
                    await c.configure_alarm(alarm)
        c.on_disconnect()


@pytest.mark.parametrize("mode", ("head", "feet", "both", "wave"))
@pytest.mark.parametrize("duration", (10, 20, 30))
@pytest.mark.parametrize("level", (1, 2, 3))
async def test_live_massage_start_words_and_pacing(bed, mode, duration, level):
    c, _, client = await bed(3)
    writes = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda _, data, **__: writes.append(
            (round(clock.elapsed * 1000), data)
        )
        await c.set_massage_timer(duration)
        await c.set_massage_mode(mode)
        if mode == "wave":
            c.restore_persisted_app_state(
                {"massage": {"duration": duration, "mode": mode, "level": level}}
            )
        else:
            for _ in range(level - 1):
                await c.step_massage()
        await c.set_massage(True)
        v = vectors()
        actions = [v["massage_timer_kick"][0]] * (duration // 10)
        for zone in {
            "head": ("head",),
            "feet": ("foot",),
            "both": ("head", "foot"),
            "wave": ("wave",),
        }[mode]:
            actions += [v[f"massage_{zone}"][0]] * (1 if mode == "wave" else level)
        expected = [part for action in actions for part in (ZERO, action)]
        assert writes == list(zip(range(0, 200 * len(expected), 200), expected, strict=True))
        assert round(clock.elapsed * 1000) == 200 * (len(expected) - int(mode == "wave"))
        c.on_disconnect()


@pytest.mark.parametrize(
    "mode,level,expected",
    [
        ("head", 1, ("massage_zero", "massage_head")),
        ("feet", 1, ("massage_zero", "massage_foot")),
        ("both", 1, ("massage_head", "massage_zero", "massage_foot")),
        ("wave", 3, ("massage_zero", "massage_wave")),
    ],
)
async def test_incremental_pacing(bed, mode, level, expected):
    c, _, client = await bed(4)
    await c.set_massage_mode(mode)
    with virtual_clock() as clock:
        await c.set_massage(True)
        assert c._massage.level == level
        await asyncio.sleep(1)
        writes = []
        start = clock.elapsed
        client.write_gatt_char.side_effect = lambda _, data, **__: writes.append(
            (round((clock.elapsed - start) * 1000), data)
        )
        await c.step_massage()
        assert writes == [(i * 200, vectors()[key][0]) for i, key in enumerate(expected)]
        c.on_disconnect()


@pytest.mark.parametrize("expiry_fails", [False, True])
async def test_failed_massage_stop_keeps_expiry_and_can_be_retried(bed, hass, expiry_fails):
    c, coordinator, client = await bed(3)

    async def execute(operation, **_kwargs):
        with pytest.raises(BleakError) if expiry_fails else nullcontext():
            await operation(c)

    coordinator.async_execute_controller_query = execute
    with virtual_clock():
        end = NOW.astimezone(UTC) + timedelta(seconds=1)
        c._start_countdown(c._live(), app.Massage(), end, 1)
        client.write_gatt_char.side_effect = BleakError("stop failed")
        with pytest.raises(BleakError, match="stop failed"):
            await c.set_massage(False)
        assert client.write_gatt_char.await_count == 4
        assert _published(coordinator)[app.MASSAGE_ACTIVE] is None
        assert _published(coordinator)[app.MASSAGE_END] == end

        if not expiry_fails:
            client.write_gatt_char.side_effect = None
        await asyncio.sleep(2.2)
        await hass.async_block_till_done()
        assert (
            _bytes(client)[4:]
            == (vectors()["massage_off"][0], vectors()["massage_off_sequence"][0]) * 2
        )
        if expiry_fails:
            assert _published(coordinator)[app.MASSAGE_ACTIVE] is None
            client.write_gatt_char.side_effect = None
            client.write_gatt_char.reset_mock()
            with pytest.raises(ServiceValidationError):
                await c.step_massage()
            client.write_gatt_char.assert_not_awaited()
            assert _published(coordinator)[app.MASSAGE_ACTIVE] is None
            assert _published(coordinator)[app.MASSAGE_END] == end
            await c.set_massage(False)
            assert client.write_gatt_char.await_count == 4
        assert _published(coordinator)[app.MASSAGE_ACTIVE] is False
        c.on_disconnect()


async def test_reconnect_after_expiry_rejects_intensity_step_with_stale_ticks(bed, monkeypatch):
    c, coordinator, client = await bed(3)
    with virtual_clock():
        end = NOW.astimezone(UTC) + timedelta(seconds=2)
        c._start_countdown(c._live(), app.Massage(), end, 2)
        client.write_gatt_char.side_effect = BleakError("stop failed")
        with pytest.raises(BleakError):
            await c.set_massage(False)
        c.on_disconnect()
        monkeypatch.setattr(dt_util, "utcnow", lambda: end)
        client.write_gatt_char.side_effect = None
        await c.async_discover_capabilities()
        await c.async_on_connect(SimpleNamespace(async_start_notify=AsyncMock()))
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError):
            await c.step_massage()
        client.write_gatt_char.assert_not_awaited()
        assert _published(coordinator)[app.MASSAGE_ACTIVE] is None
        c.on_disconnect()


async def test_interrupted_massage_with_failed_cleanup_stays_unknown_until_stopped(bed):
    c, coordinator, client = await bed(3)
    with virtual_clock():
        client.write_gatt_char.side_effect = [None, *([BleakError("link busy")] * 5)]
        with pytest.raises(BleakError, match="link busy"):
            await c.set_massage(True)
        assert _published(coordinator)[app.MASSAGE_ACTIVE] is None
        saved = c.persisted_app_state
        c.on_disconnect()
        replacement, coordinator, client = await bed(3)
        replacement.restore_persisted_app_state(saved)
        assert _published(coordinator)[app.MASSAGE_ACTIVE] is None
        await replacement.set_massage(False)
        assert len(_bytes(client)) == 4
        assert _published(coordinator)[app.MASSAGE_ACTIVE] is False
        replacement.on_disconnect()


async def test_edit_past_time_does_not_clear_an_existing_slot(bed, monkeypatch):
    c, _, client = await bed(3)
    with virtual_clock():
        alarm = _alarm(1, wake_action="memory_1", light=True)
        await c.configure_alarm(alarm)
        assert _bytes(client) == vectors()["same-day-light-and-M1"]
        monkeypatch.setattr(dt_util, "now", lambda: NOW.replace(minute=16))
        client.write_gatt_char.reset_mock()
        with pytest.raises(AlarmError, match="passed"):
            await c.configure_alarm(alarm)
        assert not _bytes(client)
        assert c.persisted_app_state["wakes"]["1"]["enabled"]
        c.on_disconnect()


@pytest.mark.parametrize(
    "invalidate",
    [
        "disable",
        "edit",
        "disconnect",
        "disconnect_during_stop",
        "edit_during_stop",
        "stop_failed",
        None,
    ],
)
async def test_wake_massage_callback_bound_to_current_program(bed, hass, invalidate):
    c, coordinator, client = await bed(12)

    async def execute(operation, *, run_if, **_kwargs):
        if invalidate in ("disable", "edit"):
            c._cancel_timer(12)
        elif invalidate == "disconnect":
            c.on_disconnect()
        if run_if():
            with pytest.raises(BleakError) if invalidate == "stop_failed" else nullcontext():
                await operation(c)

    coordinator.async_execute_controller_query = execute

    async def invalidate_on_final_write(*_args, **_kwargs):
        if invalidate == "stop_failed":
            raise BleakError("stop failed")
        if client.write_gatt_char.await_count == 4:
            if invalidate == "disconnect_during_stop":
                client.is_connected = False
                c.on_disconnect()
            elif invalidate == "edit_during_stop":
                c._cancel_timer(12)

    client.write_gatt_char.side_effect = invalidate_on_final_write
    wake = app.Wake(NOW + timedelta(seconds=2), "M1", False, app.Massage(), (7, 15))
    with virtual_clock():
        c._wakes[12] = wake
        c._arm_wake(12, wake, c._live(), NOW + timedelta(milliseconds=100))
        await asyncio.sleep(0.4)
        await hass.async_block_till_done()
        off = (vectors()["massage_off"][0], vectors()["massage_off_sequence"][0]) * 2
        assert _bytes(client) == (() if invalidate in ("disable", "edit", "disconnect") else off)
        if invalidate is None:
            assert c._massage_end == wake.target + timedelta(minutes=10)
        else:
            assert c._massage_tick is None
            assert c.persisted_app_state["massage_end"] is None
            if invalidate == "stop_failed":
                assert _published(coordinator)[app.MASSAGE_ACTIVE] is None
        c.on_disconnect()


async def test_restores_wake_records_without_arming_them(bed):
    c, _, client = await bed(12)
    with virtual_clock():
        await c.configure_alarm(_alarm(12, massage=True))
        saved = c.persisted_app_state
        assert 12 in c._timers
        c.on_disconnect()
        replacement, _, new_client = await bed(12)
        replacement.restore_persisted_app_state(saved)
        await replacement.async_on_connect(SimpleNamespace(async_start_notify=AsyncMock()))
        assert not replacement._timers
        assert not _bytes(new_client)
        await replacement.change_wake(12, "disable")
        await replacement.change_wake(12, "enable")
        assert _bytes(new_client)[0] == bytes.fromhex("0b0d1200000000000000000000")
        assert replacement._timers.keys() == {12}
        replacement.on_disconnect()


async def test_enabled_wakes_expire_without_traffic_but_keep_the_saved_time(bed, monkeypatch):
    c, coordinator, client = await bed(0)
    with virtual_clock() as clock:
        start = NOW.replace(minute=14, second=57, microsecond=0)
        monkeypatch.setattr(
            dt_util, "utcnow", lambda: start.astimezone(UTC) + timedelta(seconds=clock.elapsed)
        )
        monkeypatch.setattr(dt_util, "now", lambda: dt_util.utcnow().astimezone(NOW.tzinfo))
        await c.configure_alarm(_alarm(1, light=True, reference_time=start))
        await c.configure_alarm(_alarm(2, minute=30, light=True, reference_time=start))
        assert _published(coordinator)[app.WAKE_SLOTS] == (1, 2)
        saved = c.persisted_app_state
        client.write_gatt_char.reset_mock()
        c.on_disconnect()
        await asyncio.sleep(3)
        assert _published(coordinator)[app.WAKE_COUNT] == 1
        assert _published(coordinator)[app.WAKE_SLOTS] == (2,)
        assert {
            update.key for update in coordinator.handle_controller_state_updates.call_args.args
        } == {app.WAKE_COUNT, app.WAKE_SLOTS}
        assert not _bytes(client)
        c.on_app_state_replaced()
        replacement, coordinator, client = await bed(0)
        replacement.restore_persisted_app_state(saved)
        await replacement.async_on_connect(SimpleNamespace(async_start_notify=AsyncMock()))
        assert _published(coordinator)[app.WAKE_SLOTS] == (2,)
        assert not _bytes(client)
        await replacement.change_wake(1, "enable")
        assert _published(coordinator)[app.WAKE_SLOTS] == (1, 2)
        assert _bytes(client)[-1][8:] == vectors()["bed_light"][0][2:] + b"\x00"
        replacement.on_disconnect()
        replacement.on_app_state_replaced()


async def test_releases_cannot_follow_a_replaced_link(bed):
    c, coordinator, client = await bed(3)
    replacement = MagicMock(is_connected=True, services=client.services)
    replacement.write_gatt_char = AsyncMock()
    with virtual_clock():
        hold = asyncio.create_task(c.hold_control("light", 225))
        await asyncio.sleep(0.15)
        c.on_disconnect()
        coordinator.client = replacement
        await c.async_discover_capabilities()
        with pytest.raises(ConnectionError, match="session changed"):
            await hold
        assert _bytes(client) == (vectors()["bed_light"][0],) * 2
        assert not _bytes(replacement)
    c.on_disconnect()


def test_wire_capture_admits_every_layout_with_notifications_and_two_instants():
    snapshot = wire_store.load(family=BED)
    assert set(snapshot["scenarios"]) == {
        BED,
        f"{BED}:code",
        *(f"{BED}:ormatek_{i}" for i in range(15)),
    }
    for case in snapshot["scenarios"].values():
        wire_store.require_full(case)
        for instant in (0, 1):
            stream = wire_contract.timeline(case, snapshot["chars"], instant)
            assert {op.payload for op in stream.operations if op.kind is True} >= {
                vectors()["head_up"][0],
                ZERO,
            }


@pytest.fixture
async def wake_services(hass, bed, monkeypatch):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed import services
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    _, _, client = await bed(1)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FE",
            const.CONF_BED_TYPE: BED,
            const.CONF_PROTOCOL_VARIANT: "ormatek_1",
            const.CONF_MOTOR_PULSE_COUNT: 3,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    await coordinator.async_prime_offline_controller()
    coordinator._client = client
    controller = await create_controller(coordinator, BED, "ormatek_1", client)
    coordinator._controller = controller
    await coordinator._async_restore_app_state(controller)
    await controller.async_discover_capabilities()
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(coordinator, "_async_refresh_controller_auth", AsyncMock())
    monkeypatch.setattr(
        services,
        "_resolve_sided_targets",
        lambda *_args, **_kwargs: ([(coordinator, "both")], []),
    )
    await services.async_register_services(hass)
    data = {
        "device_id": "receiver",
        "slot": 12,
        "enabled": True,
        "time": "07:15",
        "wake_action": "memory_2",
        "confirm_custom_position": True,
    }
    yield coordinator, controller, client, data
    if not coordinator.is_shutting_down:
        controller.on_disconnect()
        coordinator._client = coordinator._controller = None
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("motor", "prefix"), [("back", "head"), ("legs", "foot")])
@pytest.mark.parametrize("direction", ["up", "down"])
async def test_cover_taps_use_configured_pulses(hass, wake_services, motor, prefix, direction):
    from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description

    coordinator, controller, client, _ = wake_services
    spec = next(spec for spec in controller.motor_control_specs if spec.key == motor)
    cover = AdjustableBedCover(coordinator, _build_cover_description(spec))
    cover.hass = hass
    cover.async_write_ha_state = MagicMock()
    action = cover.async_open_cover if direction == "up" else cover.async_close_cover
    writes = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda _, data, **__: writes.append(
            (round(clock.elapsed * 1000), data)
        )
        await action()
    frame = vectors()[f"{prefix}_{direction}"][0]
    assert writes == [(0, frame), (100, frame), (200, frame), (400, ZERO), (500, ZERO)]


async def test_only_motor_buttons_repeat_with_movement_per_tap(bed):
    controller, coordinator, client = await bed(4)
    coordinator.motor_pulse_count = 3
    buttons = {button.key: button for button in controller.controller_button_specs}
    with virtual_clock():
        await buttons["ormatek_smartbed_lumbar_up"].press_fn(controller)
        await buttons["ormatek_smartbed_qs"].press_fn(controller)
        await controller.preset_zero_g()
        await controller.lights_toggle()
    frames = vectors()
    assert _bytes(client) == (
        (frames["m3_up"][0],) * 3
        + (ZERO, ZERO)
        + (frames["qs"][0], ZERO, ZERO)
        + (frames["zero_gravity"][0], ZERO, ZERO)
        + (frames["bed_light"][0], ZERO, ZERO)
    )


async def test_tilt_repeats_like_the_two_motors_it_runs(bed):
    controller, coordinator, client = await bed(6)
    coordinator.motor_pulse_count = 3
    tilt = next(b for b in controller.controller_button_specs if b.key == "ormatek_smartbed_tilt")
    with virtual_clock():
        await tilt.press_fn(controller)
    # Section 3 up (0x10) and section 4 down (0x80).
    assert _bytes(client) == (bytes.fromhex("040200000090"),) * 3 + (ZERO, ZERO)


@pytest.mark.parametrize("operation", ("enable", "delete"))
async def test_saved_memory_wake_requires_confirmation_before_writing(
    hass, wake_services, operation
):
    _, controller, client, data = wake_services
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
        saved = controller.persisted_app_state
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call(
                const.DOMAIN,
                "ormatek_smartbed_change_wake_up",
                {"device_id": "receiver", "slot": 12, "operation": operation},
                blocking=True,
            )
        assert error.value.translation_key == "confirmation_required"
        client.write_gatt_char.assert_not_awaited()
        assert controller.persisted_app_state == saved


async def test_stop_during_wake_service_import_prevents_deletion(hass, wake_services, monkeypatch):
    from custom_components.adjustable_bed.beds.ormatek_smartbed import services

    coordinator, controller, client, data = wake_services

    async def import_with_stop(*_args):
        scheduler = coordinator.command_scheduler
        scheduler.finish_stop(scheduler.request_stop())

    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
        client.write_gatt_char.reset_mock()
        monkeypatch.setattr(services, "async_import_modules", import_with_stop)
        await hass.services.async_call(
            const.DOMAIN,
            "ormatek_smartbed_change_wake_up",
            {"device_id": "receiver", "slot": 12, "operation": "delete", "confirmed": True},
            blocking=True,
        )
        client.write_gatt_char.assert_not_awaited()
        assert controller.persisted_app_state["wakes"]["12"]["enabled"]


async def test_set_alarm_and_saved_wake_actions_use_the_normal_ha_dispatch(
    hass, wake_services, monkeypatch
):
    coordinator, controller, client, data = wake_services
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
        assert _bytes(client)[-1][8:] == bytes.fromhex("0000200005")
        original = _bytes(client)
        client.write_gatt_char.reset_mock()
        for operation in ("disable", "delete"):
            with pytest.raises(ServiceValidationError) as error:
                await hass.services.async_call(
                    const.DOMAIN,
                    "ormatek_smartbed_change_wake_up",
                    {"device_id": "receiver", "slot": 12.9, "operation": operation},
                    blocking=True,
                )
            assert error.value.translation_key == "whole_number_required"
        assert not _bytes(client)
        controller.on_disconnect()
        coordinator._client = coordinator._controller = None
        assert coordinator.capability_controller is controller

        async def reconnect(**_kwargs):
            coordinator._client, coordinator._controller = client, controller
            await controller.async_discover_capabilities()
            return True

        monkeypatch.setattr(coordinator, "async_ensure_connected", reconnect)
        await hass.services.async_call(
            const.DOMAIN,
            "ormatek_smartbed_change_wake_up",
            {"device_id": "receiver", "slot": 12.0, "operation": "enable", "confirmed": True},
            blocking=True,
        )
        clear = bytes.fromhex("0b0d1200000000000000000000")
        assert _bytes(client) == (clear, *original)
        assert all(frame[2] == 0x12 for frame in original)
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN,
            "ormatek_smartbed_change_wake_up",
            {"device_id": "receiver", "slot": 12, "operation": "delete", "confirmed": True},
            blocking=True,
        )
        assert _bytes(client) == (clear,)
        assert "12" not in controller.persisted_app_state["wakes"]


@pytest.mark.parametrize("operation", ("edit", "enable"))
@pytest.mark.parametrize("stop_after,awaiting_ack", ((1, False), (2, False), (2, True)))
async def test_stop_interrupting_a_wake_service_is_reported(
    hass, wake_services, operation, stop_after, awaiting_ack
):
    coordinator, controller, client, data = wake_services
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
        client.write_gatt_char.reset_mock()

        async def stop(*_args, **_kwargs):
            if client.write_gatt_char.await_count == stop_after:
                asyncio.get_running_loop().call_later(0.05, coordinator.request_command_cancel)
                if awaiting_ack:
                    await asyncio.sleep(0.5)

        client.write_gatt_char.side_effect = stop
        if operation == "edit":
            service = "set_alarm"
        else:
            service = "ormatek_smartbed_change_wake_up"
            data = {"device_id": "receiver", "slot": 12, "operation": "enable", "confirmed": True}
        with pytest.raises(HomeAssistantError, match="interrupted"):
            await hass.services.async_call(const.DOMAIN, service, data, blocking=True)
        assert not controller.persisted_app_state["wakes"]["12"]["enabled"]
        writes = _bytes(client)
        assert writes[0] == writes[-1] == bytes.fromhex("0b0d1200000000000000000000")
        assert len(writes) == (1 if stop_after == 1 else 3)


async def test_unload_retires_the_offline_wake_display(hass, wake_services):
    coordinator, controller, _, data = wake_services
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", data, blocking=True)
        controller.on_disconnect()
        coordinator._client = coordinator._controller = None
        expiry = controller._wake_expiry
        assert expiry is not None
        await coordinator.async_shutdown()
        await asyncio.sleep(0)
        assert expiry.cancelled()


def test_discovery_shared_service_is_an_app_choice():
    from unittest.mock import MagicMock

    from custom_components.adjustable_bed.detection import detect_bed_type_detailed
    from custom_components.adjustable_bed.pairing import standalone_only_app

    service = SimpleNamespace(
        name="Generic base",
        address="AA:BB:CC:DD:EE:FF",
        rssi=-50,
        manufacturer_data={},
        service_data={},
        service_uuids=[codec.SERVICE_UUID],
        source="local",
        device=MagicMock(name="Generic base"),
        advertisement=SimpleNamespace(
            local_name="Generic base",
            manufacturer_data={},
            service_data={},
            service_uuids=[codec.SERVICE_UUID],
        ),
    )
    match = detect_bed_type_detailed(service)
    assert match.bed_type != BED
    assert standalone_only_app(BED) == "OrmatekSmartBed"
    assert BED in match.ambiguous_types
    service.service_uuids = []
    service.advertisement.service_uuids = []
    service.name = service.advertisement.local_name = "OrmatekSmartBed"
    assert BED not in (detect_bed_type_detailed(service).ambiguous_types or [])


@pytest.mark.parametrize(
    "row",
    [
        row
        for row in VECTORS
        if row["inputs"]["kind"] == "wake_program"
        and row["inputs"]["ticks"] > 0
        and "calendar_parts" not in row["inputs"]
    ],
    ids=lambda row: row["id"],
)
def test_complete_frozen_wake_programs(row):
    params = row["inputs"]
    now = datetime.fromisoformat(params["now"])
    if "target_offset_minutes" in params:
        now = now.astimezone(ZoneInfo("Europe/Oslo"))
    massage_params = params.get("massage")
    request = AlarmRequest(
        enabled=True,
        reference_time=now,
        hour=params["hour"],
        minute=params["minute"],
        slot=params["slot"],
        wake_action=POSITION[params.get("position", "None")],
        light=params.get("light", False),
        massage=massage_params is not None,
        massage_duration=10 * (massage_params["duration"] + 1) if massage_params else None,
        massage_intensity=massage_params["intensity"] + 1 if massage_params else 1,
        massage_zone=profiles.MASSAGE_MODES[massage_params["mode"]] if massage_params else None,
    )
    wake = app.Wake.from_alarm(request)
    ticks = okin_wake.delay_ticks(wake.target, now)
    assert ticks == params["ticks"]
    expected = vectors()[row["id"]]
    if params.get("clear_first"):
        assert codec.schedule_step(request.slot, 0, 0, 0, 0) == expected[0]
        expected = expected[1:]
    assert wake.frames(profiles.REMOTES[params.get("layout", 3)], request.slot, ticks) == expected


@pytest.mark.parametrize("case", ("head-tap", "head-cancel", "underbed-hold"))
async def test_nominal_gesture_vectors(bed, case):
    params = next(row["inputs"] for row in VECTORS if row["id"] == case)
    c, coordinator, client = await bed(3)
    writes = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda _, data, **__: writes.append(
            (round(clock.elapsed * 1000), data)
        )
        duration = params["held_until_ms"]
        if params["event"] == "cancel":
            asyncio.get_running_loop().call_later(duration / 1000, coordinator.cancel_command.set)
            duration = 1000
        name = "head_up" if params["control"] == "head_up" else "light"
        await c.hold_control(name, duration)
    assert writes == list(zip(params["nominal_ms"], vectors()[case], strict=True))
    c.on_disconnect()


@pytest.mark.parametrize("edit", (False, True))
async def test_wake_frames_stay_spaced_when_the_write_lock_is_busy(bed, edit):
    c, _, client = await bed(3)
    with virtual_clock() as clock:
        if edit:
            await c.configure_alarm(_alarm(1, wake_action="memory_1"))

        sent: list[tuple[int, bytes]] = []
        origin = clock.elapsed
        client.write_gatt_char.side_effect = lambda _char, data, **_kwargs: sent.append(
            (round((clock.elapsed - origin) * 1000), data)
        )
        async with c._ble_lock:
            write = asyncio.create_task(c.configure_alarm(_alarm(1, wake_action="memory_2")))
            await asyncio.sleep(0.25)
        await write

        assert [at for at, _ in sent] == list(range(250, 650 if edit else 550, 100))
        assert sent[0][1][-1] == (0 if edit else 5)
        assert sent[-1][1][8:] == bytes.fromhex("0000200005")
        c.on_disconnect()


async def test_slow_clear_restores_the_old_future_wake_program(bed, monkeypatch):
    c, _, client = await bed(3)
    previous = _alarm(1, minute=30, wake_action="memory_1", light=True)
    near = NOW.replace(minute=14, second=58, microsecond=500_000)
    with virtual_clock() as clock:
        await c.configure_alarm(previous)
        start = clock.elapsed
        monkeypatch.setattr(dt_util, "now", lambda: near + timedelta(seconds=clock.elapsed - start))
        client.write_gatt_char.reset_mock()

        async def delayed_delete(_char, data, **_kwargs):
            if data == bytes.fromhex("0b0d0100000000000000000000"):
                await asyncio.sleep(2)

        client.write_gatt_char.side_effect = delayed_delete
        with pytest.raises(AlarmError, match="passed"):
            await c.configure_alarm(_alarm(1, reference_time=near, wake_action="memory_2"))
        sent = _bytes(client)
        assert sent[0] == bytes.fromhex("0b0d0100000000000000000000")
        assert sent[-1][8:] == bytes.fromhex("0000100005")
        saved = c.persisted_app_state["wakes"]["1"]
        assert saved["enabled"] and saved["preset"] == "M1"
        c.on_disconnect()


async def test_set_alarm_and_enable_use_the_second_occurrence_after_clock_rollback(
    bed, monkeypatch
):
    c, _, client = await bed(0)
    now = datetime(2026, 10, 25, 2, 30, tzinfo=ZoneInfo("Europe/Oslo"))
    monkeypatch.setattr(dt_util, "now", lambda: now)
    monkeypatch.setattr(dt_util, "utcnow", lambda: now.astimezone(UTC))
    with virtual_clock():
        await c.configure_alarm(_alarm(1, hour=2, reference_time=now, light=True))
        expected = codec.schedule_step(1, 0, 45 * 60 * 10, 0, 5)
        assert _bytes(client)[0] == expected
        await c.change_wake(1, "disable")
        client.write_gatt_char.reset_mock()
        await c.change_wake(1, "enable")
        assert _bytes(client)[0] == expected
        c.on_disconnect()


@pytest.mark.parametrize("level", (1, 2, 3))
async def test_wake_wave_level_controls_the_first_live_step(bed, hass, monkeypatch, level):
    c, coordinator, client = await bed(3)
    start = NOW.replace(minute=14, second=58, microsecond=0)

    async def execute(operation, **_kwargs):
        await operation(c)

    coordinator.async_execute_controller_query = execute
    with virtual_clock() as clock:
        monkeypatch.setattr(
            dt_util, "utcnow", lambda: start.astimezone(UTC) + timedelta(seconds=clock.elapsed)
        )
        monkeypatch.setattr(dt_util, "now", lambda: dt_util.utcnow().astimezone(NOW.tzinfo))
        await c.configure_alarm(
            _alarm(
                1, reference_time=start, massage=True, massage_zone="wave", massage_intensity=level
            )
        )
        assert len(_bytes(client)) == 5
        assert _bytes(client)[-1][8:] == vectors()["massage_wave"][0][2:] + b"\x00"
        await asyncio.sleep(2.4)
        await hass.async_block_till_done()
        assert _published(coordinator)[app.WAKE_SLOTS] == ()
        assert _published(coordinator)[app.MASSAGE_LEVEL] == str(level)
        client.write_gatt_char.reset_mock()
        await c.step_massage()
        if level == 1:
            assert _published(coordinator)[app.MASSAGE_ACTIVE] is False
            assert (
                _bytes(client)
                == (vectors()["massage_off"][0], vectors()["massage_off_sequence"][0]) * 2
            )
        else:
            assert _published(coordinator)[app.MASSAGE_LEVEL] == str(level - 1)
            # The first one-second tick has not yet reduced the 600-second timer.
            assert _bytes(client) == (
                ZERO,
                vectors()["massage_timer_kick"][0],
                ZERO,
                vectors()["massage_wave"][0],
            )
        c.on_disconnect()


async def test_massage_step_restarts_the_one_second_tick(bed):
    c, _, client = await bed(3)
    end = NOW.astimezone(UTC) + timedelta(seconds=601)
    with virtual_clock():
        c._start_countdown(c._live(), app.Massage(20), end, 601)
        await asyncio.sleep(0.9)
        await c.step_massage()
        await asyncio.sleep(0.1)
        client.write_gatt_char.reset_mock()
        await c.step_massage()
        assert _bytes(client) == (ZERO, vectors()["massage_head"][0])
        assert c._massage_remaining == 601
        c.on_disconnect()


async def test_scheduled_wave_defaults_and_requested_time_survive_restore(bed, monkeypatch):
    from custom_components.adjustable_bed.services import _check_alarm

    c, coordinator, _ = await bed(12)
    coordinator.hold_command_connection = MagicMock(side_effect=AssertionError("pinned link"))
    spring = datetime(2026, 3, 29, 0, tzinfo=ZoneInfo("Europe/Oslo"))
    monkeypatch.setattr(dt_util, "now", lambda: spring)
    monkeypatch.setattr(dt_util, "utcnow", lambda: spring.astimezone(UTC))
    request = _alarm(
        12, hour=2, minute=15, reference_time=spring, massage=True, massage_zone="wave"
    )
    given = {"slot", "wake_action", "massage", "massage_zone"}
    assert _check_alarm("Bed", c, request, given).massage_intensity == 3
    assert _check_alarm("Bed", c, request, given | {"massage_intensity"}).massage_intensity == 1
    with virtual_clock():
        await c.configure_alarm(_check_alarm("Bed", c, request, given))
        saved = c.persisted_app_state
        assert datetime.fromisoformat(saved["wakes"]["12"]["target"]).hour == 3
        assert saved["wakes"]["12"]["massage"]["level"] == 3
        c.on_disconnect()

        following = spring + timedelta(days=1)
        replacement, _, _ = await bed(12)
        monkeypatch.setattr(dt_util, "now", lambda: following)
        monkeypatch.setattr(dt_util, "utcnow", lambda: following.astimezone(UTC))
        replacement.restore_persisted_app_state(saved)
        assert not replacement._timers
        await replacement.change_wake(12, "enable")
        saved = replacement.persisted_app_state
        assert datetime.fromisoformat(saved["wakes"]["12"]["target"]).hour == 2
        replacement.on_disconnect()
