"""The S3 mattress of Stareep 1.0.2, driven through its entities and actions."""

from __future__ import annotations

import asyncio
from datetime import time
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.stareep import controller as runtime
from custom_components.adjustable_bed.beds.stareep import mattress as m
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.codec import stareep_mi as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import stareep as app
from custom_components.adjustable_bed.profiles import stareep_s3 as s3
from custom_components.adjustable_bed.redaction import REDACTED
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from tests import stareep_vectors as vectors
from tests.alarm_helpers import call_set_alarm
from tests.hold_lease_wire import virtual_clock
from tests.stareep_102_vectors import R3, S3
from tests.test_bluetooth_matchers import _info
from tests.test_stareep import ADDRESS, NOTIFY, _client, _controller, _notify, _writes


def frame(row: int) -> str:
    return S3[row][2]


def report(client, *items: str) -> None:
    _notify(client, codec.frame(*(bytes.fromhex(item) for item in items)))


@pytest.fixture(autouse=True)
def _no_owed_stops():
    runtime._OWED_STOPS.clear()
    yield
    runtime._OWED_STOPS.clear()


@pytest.fixture
async def bed(hass, request):
    """A connected S3 with its clock, client, coordinator and controller."""
    client = _client(244)
    coordinator, controller = await _controller(hass, getattr(request, "param", "mi30"), client)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        yield client, coordinator, controller


def spec(specs, key):
    return next(item for item in specs if item.key == key)


# Frames


def test_setup_knows_which_models_have_a_mattress():
    assert set(s3.MODELS) == app.S3_MODELS


def test_every_s3_frame_comes_from_the_shared_codec():
    for row, (_, plain, wire) in S3.items():
        body = bytes.fromhex(plain)
        assert codec.seal(body).hex() == wire, row


def test_s3_commands_keep_a_leading_zero_byte():
    # The app's sender drops it, which leaves the bed no whole block to decrypt.
    record = s3.heating_timer("right", time(22), time(6, 30), 0b10111, 35)
    packet = codec.frame(record)
    assert packet.hex() == "aa1015004759d4cf4a0dfef576c01fa8b5ddfa66f2"
    assert codec.Notifications().feed(packet) == (((record[0], record[1:]),),)


def test_the_older_app_adds_no_r3_command():
    """What Stareep 1.0.2 sends an R3 is what the later builds send, or a fault of its own."""
    sent = {model: _r3_frames(model) for model in ("fi10", "fi11", "fi12", "fi21", "fi22")}
    missing = {
        (row, model) for row, (models, wire) in R3.items()
        for model in models.split() if wire not in sent[model]
    }
    everyone, snoring = ("fi10", "fi11", "fi12", "fi21", "fi22"), ("fi11", "fi12", "fi21", "fi22")
    assert missing == {
        # Waist care needs the waist motor, which the R3 Plus lacks. Later builds hide it there.
        (17, "fi12"),
        # Three zeroing frames without their checksum. Later builds send them with it.
        *((row, model) for row in (94, 95, 96) for model in everyone),
        # Snore relief without the sensitivity field, which later builds always fill.
        *((row, model) for row in (135, 136) for model in snoring),
        # The R3 has no massage to ask about.
        (131, "fi10"), (140, "fi10"),
    }


def _r3_frames(model: str) -> set[str]:
    from datetime import datetime

    extra = model in app.FI_EXTRA_MOTORS
    frames = [
        *(f for name, f in app.FI_MOVEMENT.items() if extra or name[:4] in ("back", "legs")),
        app.FI_STOP, app.FI_FLAT, app.FI_ZERO_G, app.FI_TV, app.FI_ANTI_SNORE, app.FI_LIGHT_OFF,
        app.FI_LIGHT_QUERY, app.FI_CHILD_LOCK_QUERY, app.FI_VERSION_QUERY,
        *app.FI_CHILD_LOCK.values(), *app.FI_LIGHT_LEVELS, *app.FI_LIGHT_TIMERS.values(),
        *(f for name, (_, f) in app.FI_QUICK_SCENES.items() if extra or name != "waist_care"),
        *(f for scene in app.FI_SCENES.values() for f, _ in scene.steps(model)),
        *(app.fi_angle(2, back) for back, _ in app.FI_BLIND_BOX_ANGLES),
        *(app.fi_angle(3, legs) for _, legs in app.FI_BLIND_BOX_ANGLES),
        app.fi_clock(datetime(2026, 12, 23, 7, 8, 9)),
        *(
            app.fi_alarm(
                enabled=enabled, hour=7, minute=30, weekdays=days, wake_action=wake,
                massage=extras, buzzer=extras,
            )
            for enabled, days, wake, extras in (
                (True, (0, 1, 2, 3, 4), "zero_g", True), (True, (), "none", False),
                (False, (0, 1, 2, 3, 4), "none", False),
            )
        ),
    ]
    if model in app.FI_SENSOR_MASSAGE_MODELS:
        frames += [
            app.FI_MASSAGE_QUERY, app.FI_SLEEP_MASSAGE_QUERY, app.FI_SNORE_QUERY,
            *app.FI_SLEEP_MASSAGE_WRITES.values(), *app.FI_MASSAGE_TIMERS.values(),
            *app.FI_MASSAGE_FREQUENCY, *(f for zone in app.FI_MASSAGE_FORCE.values() for f in zone),
            *(app.fi_snore_settings(mode, level) for mode in app.SNORE_MODES
              for level in (None, *app.SNORE_SENSITIVITY)),
        ]
    return {f.hex() for f in frames}


# Finding the bed


@pytest.mark.parametrize(
    ("name", "model"),
    [(f"Stareep {code.upper()} 1234", code) for code in app.CHOICES]
    + [
        ("Stareep R3", "fi10"), ("Stareep R3 Pro", "fi11"), ("stareep s3 pro+", "mi21"),
        ("希瑞R3 Pro", "fi11"), ("希瑞S3 Ultra", "mi30"), ("Stareep MI 70", "mi70"), ("希瑞 MI 70", "mi70"),
        ("CNFI11", "fi11"), ("INMI30", "mi30"), ("Stareep mi20 1234", "mi20"), ("Stareep CNFI22 1234", "fi22"),
        ("DEE605A1B2C3", "mi20"), ("DFE980A1B2C3", "mi30"), ("Stareep DEE103A1B2C3 1234", "mi10"),
        ("STAREEP R3 PRO", "fi11"), ("希瑞r3 pro", "fi11"), ("GBFI11", "fi11"),
        ("Stareep MI20", None), ("Stareep MI20 12 34", None), ("Stareep  MI20 1234", None),
        ("Stareep MI99 1234", None), ("Stareep CI08 1234", None), ("Stareep PI31 1234", None),
        ("CNFI99", None), ("INFINITY", None), ("DEE6", None), ("DEE625A1B2C3", None),
        ("DE:E6:05:A1:B2:C3", None), ("DEE601-THERMOMETER", None),
        ("DEWERT OKIN", None), ("Star123", None),
    ],
)
async def test_a_bed_is_found_and_its_model_set_by_name(hass, name, model):
    info = _info(name)
    found = detect_new_bed(info)
    assert (found.bed_type == const.BED_TYPE_STAREEP) is (model is not None)
    assert detect_bed_type_detailed(info).bed_type == found.bed_type
    profile = setup_profile_for({const.CONF_BED_TYPE: const.BED_TYPE_STAREEP})
    assert profile is not None and profile.seed is not None
    assert profile.seed(hass, {}, info).get(const.CONF_PROTOCOL_VARIANT) == model


# A frame without motors


@pytest.mark.parametrize("answer", [vectors.MI_BASE_ABSENT, None])
async def test_a_mattress_without_motors_is_set_up(answer):
    client = _client(response=answer)
    write = client.write_gatt_char.side_effect

    async def reply(*args, **kwargs):
        await write(*args, **kwargs)
        report(client, "68010001")

    client.write_gatt_char.side_effect = reply
    with virtual_clock():
        assert await runtime.probe_receiver(client, ADDRESS, "mi01") is False
        assert await runtime.probe_receiver(_client(), ADDRESS, "mi01") is True


async def test_a_silent_or_foreign_bed_is_not_an_s3(hass):
    client = _client(response=None)
    write = client.write_gatt_char.side_effect

    async def reply(*args, **kwargs):
        await write(*args, **kwargs)
        # The MI 70 answers the same poll.
        report(client, "e7" + "00" * 16)

    client.write_gatt_char.side_effect = reply
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await runtime.probe_receiver(client, ADDRESS, "mi20")


async def test_a_mattress_without_motors_offers_only_the_mattress(hass):
    client = _client(244, response=vectors.MI_BASE_ABSENT)
    coordinator, _ = await _controller(hass, "mi30", client)
    entry = coordinator.entry
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "capabilities": {const.BED_TYPE_STAREEP: {"base": False}}}
    )
    controller = await create_controller(coordinator, const.BED_TYPE_STAREEP, "mi30", client)
    coordinator._controller = controller
    assert controller.motor_control_specs == () and controller.held_control_options == ()
    assert not (
        controller.supports_preset_flat or controller.supports_preset_anti_snore
        or controller.supports_stop_all
    )
    assert [item.key for item in controller.controller_button_specs] == [
        "stareep_lullaby_standard", "stareep_lock", "stareep_unlock", "stareep_refresh",
    ]
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        await controller.lights_off()
        await controller.set_firmness(["left_left_shoulder"], 50)
        assert _writes(client) == [vectors.MI30_NIGHT_OFF, frame(87)]


async def test_motors_wait_for_the_base_but_the_mattress_does_not(hass):
    client = _client(244, response=vectors.MI_BASE_ABSENT)
    _, controller = await _controller(hass, "mi20", client)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        await controller.set_firmness(["left_waist_and_thigh"], 50)
        for move in (controller.preset_anti_snore, controller.move_back_up, controller.preset_flat):
            with pytest.raises(BedNotConnectedError):
                await move()
    assert _writes(client) == [frame(77)]


# Reports


async def test_reports_reach_the_entities(bed):
    client, coordinator, controller = bed
    state = coordinator.controller_state
    pressure = [180, 54, 131, 0, 90] + [72] * 15
    report(client, "8c" + "".join(f"{value:04x}" for value in pressure) + "00" * 60)
    assert state[m.FIRMNESS["left_shoulder"]["left"]] == 100
    assert state[m.FIRMNESS["right_hip"]["left"]] == 30
    assert state[m.FIRMNESS["back"]["left"]] == 73
    assert state[m.FIRMNESS["overall"]["left"]] == 50
    report(client, "68010101", "690f0000")
    assert state[m.AUTO["left"]] is True and state[m.SLEEP_AID["left"]] == "massage"
    assert state[m.SNORE["left"]] is True
    # 0F and 1F are the automatic firmness and leave the automatic adjustment alone.
    assert state[m.AUTO_FIRMNESS["right"]] is False and m.AUTO["right"] not in state
    report(client, "6602001600061e1f232a001e")
    assert state[m.HEATING["right"]] is True and state[m.HEAT_REMAINING["right"]] == 30
    assert state[m.HEAT_TARGET["right"]] == 42 and state[m.HEAT_TIMER["right"]] == "Off"
    report(client, "6620011600061e1f231e01e1")
    # More than 480 minutes is the bed's way of saying off.
    assert state[m.HEATING["left"]] is False
    assert state[m.HEAT_TIMER["left"]] == "22:00 – 06:30 Mon Tue Wed Thu Fri 35 °C"
    report(client, "6a01071e1f0063630200000000" + "00", "9101ff", "9e010a00000000", "900202")
    assert state[m.ALARM_ON[0]["left"]] is True
    assert state[m.ALARM[0]["left"]] == "07:30 Mon Tue Wed Thu Fri"
    assert state[m.ALARM[1]["left"]] == "00:00 Tue"
    assert state[m.ALARM_ACTION["left"]] == "mattress" and state[m.ALARM_ACTION["right"]] is None
    assert state[m.ALARM_LIFT] == "30" and state[m.SNORE_ACTION] == "base"
    report(client, "58070f1600ffffffff", "8d01", "9300", "a501050258000a", "d1020103002d1e020105")
    assert state[m.SCHEDULE["left"]] == "22:00 – 07:15" and m.SCHEDULE["right"] not in state
    assert state[runtime._CHILD_LOCK] is True and state[m.KEY_TONE] is False
    assert state[m.BREATHING] is True and state[m.BREATHING_INTERVAL] == 5
    assert state[m.BREATHING_TIME] == "10_hours"
    assert state[m.PLAYING] is True and state[m.VOLUME] == 45
    assert state[m.MUSIC_TIMER] == "30_minutes" and state[m.MUSIC_REMAINING] == 5
    assert state[m.MUSIC_ORDER] == "shuffle" and state[m.SOURCE] == "Bluetooth"
    report(client, "723c0f0106" + "3d100000")
    assert (state[m.HEART["left"]], state[m.BREATH["left"]]) == (60, 15)
    assert state[m.SNORING["left"]] is True and state[m.MOVEMENT["left"]] is True
    assert state[m.PRESENCE["left"]] is True and state[m.PRESENCE["right"]] is False
    assert state[m.HEART["right"]] is None and state[m.BREATH["right"]] is None
    report(client, "14" + b"00.00.71".hex(), "3f" + b"1.2".hex())
    assert controller.protocol_diagnostics == {
        "motor_base": True, "firmware": "00.00.71", "algorithm": "1.2",
    }


async def test_sleep_readings_stay_out_of_the_log(bed, caplog):
    client, _, _ = bed
    caplog.set_level("DEBUG")
    packet = codec.frame(bytes.fromhex("723c0f01063d100000"))
    _notify(client, packet)
    assert packet.hex() not in caplog.text and f"{len(packet)} bytes" in caplog.text


@pytest.mark.parametrize("size", [247, 20, 1])
async def test_a_support_capture_hides_sleep_readings_but_not_other_reports(hass, size):
    # Without a coordinator, as when capturing a bed by its address.
    runner = BLEDiagnosticRunner(hass, ADDRESS)
    sleep = codec.frame(bytes.fromhex("72" + "3c0f01063d100000" * 2))
    settings = codec.frame(bytes.fromhex("68010101"))
    captured = []
    for packet in (settings, sleep, settings[:10] + sleep, settings):
        runner._notifications.clear()
        for at in range(0, len(packet), size):
            await runner._handle_notification(NOTIFY, packet[at:at + size])
        captured.append([item.data_hex for item in runner._notifications])
    whole, private, broken, later = captured
    assert later[-1] == whole[-1] != REDACTED
    for shown in (private, broken):
        text = "".join(shown)
        assert all(sleep[at:at + 16].hex() not in text for at in (3, 19))
    other = "aa1015" + "11" * 18
    await runner._handle_notification(NOTIFY, bytes.fromhex(other))
    assert runner._notifications[-1].data_hex == other


@pytest.mark.parametrize("bed", ["mi01", "mi10"], indirect=True)
async def test_models_ignore_what_they_do_not_have(bed):
    client, coordinator, _ = bed
    report(client, "723c0f01063d100000", "6620011600061e1f231e001e", "a501050258000a", "900202")
    assert not {
        m.HEART["left"], m.HEATING["left"], m.BREATHING, m.SNORE_ACTION
    } & coordinator.controller_state.keys()


async def test_an_old_report_does_not_undo_a_change(bed):
    client, coordinator, controller = bed
    await controller.set_mode("left", s3.AUTO, 1, m.AUTO["left"](True))
    report(client, "68000000")
    assert coordinator.controller_state[m.AUTO["left"]] is True
    await asyncio.sleep(10)
    report(client, "68000000")
    assert coordinator.controller_state[m.AUTO["left"]] is False


# Commands


async def test_firmness_bedtime_and_heating_timer_actions(hass, bed, monkeypatch):
    client, coordinator, controller = bed
    entry = coordinator.entry
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)}
    )
    await async_register_services(hass)

    async def act(service, **data):
        await hass.services.async_call(
            const.DOMAIN, service, {"device_id": device.id, **data}, blocking=True
        )

    try:
        await act("stareep_set_firmness", zones=["left_left_shoulder", "left_waist"], level=73)
        assert _writes(client) == [frame(103)]
        assert coordinator.controller_state[m.FIRMNESS["waist"]["left"]] == 73
        with pytest.raises(ServiceValidationError):
            await act("stareep_set_firmness", zones=["left_waist_and_thigh"], level=73)
        client.write_gatt_char.reset_mock()
        await act(
            "stareep_set_sleep_schedule", mattress_side="right", start_time="22:00", end_time="07:15"
        )
        assert _writes(client) == [frame(136)] * 2
        client.write_gatt_char.reset_mock()
        await act(
            "stareep_set_heating_timer", mattress_side="left", start_time="22:00", end_time="06:30",
            weekdays=["monday", "tuesday", "wednesday", "thursday", "friday"], temperature=35,
        )
        assert _writes(client) == [frame(108)] * 2
        client.write_gatt_char.reset_mock()
        await act("stareep_set_heating_timer", mattress_side="left", enabled=False)
        assert _writes(client) == [frame(109)]
        with pytest.raises(ServiceValidationError):
            await act("stareep_set_heating_timer", mattress_side="left", start_time="22:00")
    finally:
        coordinator._cancel_disconnect_timer()


async def test_heating_starts_with_the_chosen_time_and_temperature(bed):
    client, coordinator, controller = bed
    report(client, "662000000000001f1e1e0000")
    heat = spec(controller.controller_temperature_specs, "stareep_left_heating")
    chosen = spec(controller.controller_select_specs, "stareep_left_heating_time")
    await heat.set_fn(controller, None, 35)
    await chosen.select_fn(controller, "30_minutes")
    assert _writes(client) == []
    assert coordinator.controller_state[m.HEAT_TARGET["left"]] == 35
    await heat.set_fn(controller, True, None)
    await heat.set_fn(controller, False, None)
    assert _writes(client) == [frame(106), frame(107)]
    # The choice outlives the connection, as it does in the app.
    state = controller.persisted_app_state
    assert state["left_heating"] == [35, "30_minutes"]
    # A change while it heats starts the chosen time again. On a new link the bed says so first.
    client.write_gatt_char.reset_mock()
    assert coordinator.controller_state[m.HEATING["left"]] is False
    controller._heating.clear()
    controller._quiet_until.clear()
    _answer(client, {}, poll="66200000000000001f23000a")
    await heat.set_fn(controller, None, 40)
    assert _writes(client)[0] == vectors.MI_QUERY
    assert codec._elements(bytes.fromhex(_writes(client)[-1])) == (
        (0x66, bytes.fromhex("20ffffffffffffff28001e")),
    )
    fresh = m.MattressController(coordinator, "mi20")
    fresh.restore_persisted_app_state(state)
    assert fresh._heat == {"left": (35, "30_minutes"), "right": (30, "15_minutes")}
    fresh.restore_persisted_app_state({"left_heating": [99, "30_minutes"], "right_heating": "x"})
    assert fresh._heat["left"] == (35, "30_minutes")


def _answer(client, items: dict[str, str], *, poll: str | None = None):
    """Answer each 94 query, and optionally the poll, with one report."""

    async def write(_char, data, *, response):
        if data == codec.BASE_QUERY and poll is not None:
            report(client, poll)
        for op, body in codec._elements(data):
            if op == 0x94 and (answer := items.get(body.hex())):
                report(client, answer)

    client.write_gatt_char.side_effect = write


async def test_set_alarm_keeps_the_other_alarms(hass, bed):
    client, coordinator, controller = bed
    owner = {"bed_type": const.BED_TYPE_STAREEP}
    _answer(client, {"6a": "6a00071e1f000000000000000000"})
    await call_set_alarm(hass, controller, {
        "enabled": False, "time": "08:00:00", "weekdays": ["saturday", "sunday"], "slot": 2,
        "mattress_side": "left",
    }, **owner)
    assert _writes(client) == [frame(129), frame(115), frame(115)]
    assert coordinator.controller_state[m.ALARM[1]["left"]] == "08:00 Sat Sun"
    client.write_gatt_char.reset_mock()
    # A bed that does not answer keeps whatever its other alarms are.
    await call_set_alarm(hass, controller, {
        "enabled": True, "time": "07:30:00", "slot": 1, "mattress_side": "right",
        "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
    }, **owner)
    assert _writes(client) == [frame(130), frame(116), frame(116)]


async def test_heating_changes_wait_for_this_links_report(bed):
    client, coordinator, controller = bed
    # The state from before a reconnect says nothing about the bed now.
    coordinator.handle_controller_state_update(m.HEATING["left"], True)
    with pytest.raises(ServiceValidationError):
        await controller.set_heating("left", None, 40)
    with pytest.raises(ServiceValidationError):
        await controller.set_heating_time("left", "1_hour")
    assert set(_writes(client)) == {vectors.MI_QUERY}
    assert controller._heat["left"] == (30, "15_minutes")


async def test_heating_one_side_still_hears_the_other(bed):
    client, coordinator, controller = bed
    await controller.set_heating("left", True, 35)
    report(client, "662000000000001f1e1e0000", "660200000000001f1e23000a")
    assert coordinator.controller_state[m.HEATING["left"]] is True
    assert coordinator.controller_state[m.HEATING["right"]] is True
    client.write_gatt_char.reset_mock()
    await controller.set_heating("right", None, 40)
    assert codec._elements(bytes.fromhex(_writes(client)[0])) == (
        (0x66, bytes.fromhex("02ffffffffffffff28000f")),
    )


async def test_a_late_report_does_not_undo_the_previous_alarm_change(bed):
    client, _, controller = bed
    old = "6a00071e1f000000000000000000"
    _answer(client, {"6a": old})
    await controller.set_alarm_slot("left", 0, True)
    client.write_gatt_char.reset_mock()
    # The bed still answers with the first alarm off.
    await controller.set_alarm_slot("left", 1, True, bytes((8, 0, 0x60)))
    assert codec._elements(bytes.fromhex(_writes(client)[-1])) == (
        (0x6A, bytes((1, 7, 30, 0x1F, 1, 8, 0, 0x60, 0, 0, 0, 0))),
    )


async def test_an_alarm_switch_needs_the_alarm_it_switches(bed):
    client, _, controller = bed
    switch = spec(controller.controller_switch_specs, "stareep_right_alarm_1_enabled")
    with pytest.raises(ServiceValidationError):
        await switch.set_fn(controller, True)
    assert _writes(client) == [frame(130)]
    client.write_gatt_char.reset_mock()
    _answer(client, {"6b": "6b00071e1fffffffffffffffff00"})
    await switch.set_fn(controller, True)
    assert _writes(client) == [frame(130), frame(116), frame(116)]


async def test_a_stop_while_the_alarms_are_read_writes_nothing(bed):
    client, coordinator, controller = bed

    async def write(_char, data, *, response):
        coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = write
    await controller.set_alarm_slot("left", 0, True, bytes((7, 30, 0x1F)))
    assert _writes(client) == [frame(129)]


async def test_the_breathing_light_and_music_repeat_the_last_report(bed):
    client, _, controller = bed
    light = spec(controller.controller_switch_specs, "stareep_breathing_light")
    timer = spec(controller.controller_select_specs, "stareep_music_timer")
    (player,) = controller.controller_media_player_specs
    for change in (light.set_fn(controller, True), player.play_fn(controller)):
        with pytest.raises(ServiceValidationError):
            await change
    # Each asked the bed for its state first and sent no command.
    assert set(_writes(client)) == {vectors.MI_QUERY}
    report(client, "a5000301e001e0", "d1020003002800000007")
    client.write_gatt_char.reset_mock()
    await light.set_fn(controller, True)
    await spec(controller.controller_number_specs, "stareep_breathing_interval").set_fn(controller, 5)
    await light.set_fn(controller, False)
    assert _writes(client) == [frame(148), frame(167), frame(168)]
    client.write_gatt_char.reset_mock()
    await player.play_fn(controller)
    await timer.select_fn(controller, "30_minutes")
    played, timed = _writes(client)
    assert codec._elements(bytes.fromhex(played)) == ((0xD1, bytes.fromhex("ff01ffffffffffff07")),)
    assert timed == frame(155)


async def test_a_small_link_refuses_only_the_long_firmness_command(hass):
    client = _client()
    _, controller = await _controller(hass, "mi20", client)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        with pytest.raises(BedNotConnectedError) as refused:
            await controller.set_firmness(["left_left_hip"], 50)
        await controller.set_mode("left", s3.AUTO, 1, m.AUTO["left"](True))
    assert refused.value.translation_key == "stareep_write_capacity"
    assert _writes(client) == [frame(37)]


async def test_random_position_never_repeats(bed, monkeypatch):
    client, _, controller = bed
    offered = []

    def choose(pairs):
        offered.append(pairs)
        return (35, 20)

    monkeypatch.setattr(m, "choice", choose)
    button = spec(controller.controller_button_specs, "stareep_mi_random")
    await button.press_fn(controller)
    await button.press_fn(controller)
    assert _writes(client) == [frame(34)] * 2
    assert (35, 20) in offered[0] and (35, 20) not in offered[1]


@pytest.mark.parametrize(("firmware", "rows"), [("00.00.67", (17, 28)), ("00.00.68", (35, 36)), ("", (35, 36))])
async def test_comfort_modes_follow_the_firmware(bed, firmware, rows):
    client, _, controller = bed
    report(client, "14" + firmware.encode().hex())
    for name in ("relax_after_standing", "edema_relief"):
        await spec(controller.controller_button_specs, f"stareep_106_mi_{name}").press_fn(controller)
    assert _writes(client) == [frame(row) for row in rows]


async def test_child_lock_travel_and_calibration_ask_first(bed):
    _, _, controller = bed
    asking = {
        item.key for item in controller.controller_button_specs
        if item.requires_confirmation and item.enforce_confirmation
    }
    assert asking == {
        "stareep_lock", "stareep_unlock", "stareep_calibrate_travel",
        *(f"stareep_{action}_{axis}_travel" for action in ("start", "end", "reset")
          for axis in ("head", "foot")),
    }


# A link that takes no STOP


@pytest.mark.parametrize(
    ("variant", "failure"),
    [("mi20", TimeoutError()), ("fi21", BleakError("rejected")), ("mi30", TimeoutError())],
)
async def test_a_hold_stops_on_a_new_link(hass, monkeypatch, variant, failure):
    client, replacement = _client(), _client()
    coordinator, controller = await _controller(hass, variant, client)
    if variant.startswith("mi"):
        start, stop = vectors.MI_MOTION[0][1], vectors.MI_MOTION[0][0]
    else:
        start, stop = vectors.FI_MOTION["back_up"], vectors.FI_OTHER["FI_STOP"]
    reachable = False

    async def reconnect(*, reset_timer=True):
        if not reachable:
            return False
        coordinator._client = replacement
        fresh = await create_controller(coordinator, const.BED_TYPE_STAREEP, variant, replacement)
        coordinator._controller = fresh
        await fresh.start_notify()
        return True

    async def write(_char, data, *, response):
        if data.hex() == stop:
            raise failure

    monkeypatch.setattr(coordinator, "async_ensure_connected", reconnect)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = write
        with pytest.raises(HomeAssistantError):
            await controller.hold_control("back_up", 300)
        assert _writes(client) == [start, stop]
        assert not client.is_connected
        # The STOP stays owed, so the next link sends it before anything else.
        reachable = True
        await reconnect()
        assert _writes(replacement)[0] == stop
        assert _writes(replacement).count(stop) == 1
        # A link that fails during a hold is replaced at once.
        replacement.write_gatt_char.reset_mock()
        previous, replacement = replacement, _client()
        previous.write_gatt_char.side_effect = write
        await coordinator._controller.hold_control("back_up", 300)
    assert _writes(previous) == [start, stop]
    assert _writes(replacement)[0] == stop


@pytest.mark.parametrize("variant", ["fi21", "mi20"])
async def test_stop_all_succeeds_when_the_hold_stopped_on_a_new_link(hass, monkeypatch, variant):
    client, replacement = _client(), _client()
    coordinator, controller = await _controller(hass, variant, client)
    started = asyncio.Event()
    if variant.startswith("mi"):
        start, stop = vectors.MI_MOTION[0][1], vectors.MI_MOTION[0][0]
    else:
        start, stop = vectors.FI_MOTION["back_up"], vectors.FI_OTHER["FI_STOP"]

    async def reconnect(*, reset_timer=True):
        if coordinator._client is not None:
            return True
        coordinator._client = replacement
        coordinator._position_connection_generation += 1
        coordinator._controller = await create_controller(
            coordinator, const.BED_TYPE_STAREEP, variant, replacement
        )
        await coordinator._controller.start_notify()
        return True

    async def write(_char, data, *, response):
        if data.hex() == start:
            started.set()
        elif data.hex() == stop:
            raise TimeoutError

    monkeypatch.setattr(coordinator, "async_ensure_connected", reconnect)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.side_effect = write
        hold = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("back_up", 1000), resource="motor:back"
        ))
        await started.wait()
        await coordinator.async_stop_command()
        await hold
    writes = _writes(replacement)
    assert writes[0] == stop and writes.count(stop) == 1
    # The legs get their own STOP, because one frame stops one S3 motor.
    assert (vectors.MI_MOTION[1][0] in writes) is (variant == "mi20")


async def test_an_interrupted_stretch_stops_on_a_new_link(hass, monkeypatch):
    client, replacement = _client(), _client()
    coordinator, controller = await _controller(hass, "mi20", client)

    async def reconnect(*, reset_timer=True):
        coordinator._client = replacement
        fresh = await create_controller(coordinator, const.BED_TYPE_STAREEP, "mi20", replacement)
        coordinator._controller = fresh
        await fresh.start_notify()
        return True

    async def write(_char, data, *, response):
        if data.hex() == vectors.MI_STRETCH_STOP:
            raise TimeoutError

    monkeypatch.setattr(coordinator, "async_ensure_connected", reconnect)
    with virtual_clock():
        await controller.start_notify()
        client.write_gatt_char.side_effect = write
        stretch = asyncio.create_task(controller.start_stretch())
        await asyncio.sleep(1)
        coordinator.cancel_command.set()
        await stretch
    assert _writes(replacement)[0] == vectors.MI_STRETCH_STOP
