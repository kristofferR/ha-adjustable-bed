"""Dream Comfort 1.0.0 setup, reports and controls on every layout the app offers."""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, services
from custom_components.adjustable_bed.beds.jiecang import neomotion
from custom_components.adjustable_bed.beds.jiecang.dream_comfort import (
    DreamComfortController,
    select_receiver,
)
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import jiecang as profiles
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.jiecang_vectors import DREAM_COMFORT as W
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_duroflex_wave import receiver, wire
from tests.test_hold_lease_service import _timed
from tests.test_neomotion import entity_id, mixed_receiver, service_wire
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_DREAM_COMFORT
SHORT, LONG = W["release_short"], W["release_long"]
SPLIT, DIVIDED = "standard_3_split_upper", "standard_4_bilateral"
_HEAD, _FOOT, _NECK, _LUMBAR = ("back", "back"), ("legs", "leg"), ("head", "neck"), ("lumbar", "lumbar")
# Cover keys and the report's frame names.
MOVES = {
    "standard_2": (_HEAD, _FOOT),
    "standard_3_neck": (_NECK, _HEAD, _FOOT),
    "standard_3_lumbar": (_HEAD, _LUMBAR, _FOOT),
    "standard_3_hi_low": (_HEAD, _FOOT, ("bed_height", "neck")),
    SPLIT: (_HEAD, ("both_backs", "both_backs"), ("right_back", "right_back"), _FOOT),
    "standard_4_legacy": (_NECK, _HEAD, _LUMBAR, _FOOT),
    DIVIDED: (
        ("back", "v7_left_head"), ("both_backs", "v7_both_head"), ("right_back", "v7_right_head"),
        ("legs", "v7_left_foot"), ("both_legs", "v7_both_foot"), ("right_legs", "v7_right_foot"),
    ),
}
LAYOUTS = tuple(MOVES)
FLAG, NO_FLAG, YOGA = "f2f20e02a000007e", "f2f20e020000007e", "f2f20e020200007e"
PERSON, COLOR = "f2f253020100007e", "f2f2520733221132070801017e"
PAGE, OFF, ALARM = "f2f20f020000007e", "f2f2060600000000007e", "f2f2510801013e0700020102a57e"


def held(frame: str) -> list[tuple[int, str]]:
    """One press of a preset: a hold of 30 seconds, then the release."""
    return [*((at, frame) for at in range(0, 30000, 200)), (30000, LONG)]


def report(client, channel, *payloads: str) -> None:
    for payload in payloads:
        client.callbacks[channel.handle](channel, bytearray.fromhex(payload))


@pytest.fixture
async def live(request, hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection):
    layout, massage, light = getattr(request, "param", ("standard_2", True, True))
    client, _, data, _ = receiver()
    mock_establish_connection.side_effect = [client]
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED, const.CONF_PROTOCOL_VARIANT: layout,
            const.CONF_MOTOR_COUNT: profiles.motor_count(layout), const.CONF_MOTOR_PULSE_COUNT: 1,
            const.CONF_HAS_LIGHT: light, const.CONF_HAS_MASSAGE: massage,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    with patch.object(DreamComfortController, "_pause", return_value=False):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    try:
        yield client, data, layout
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


def target(hass) -> dict[str, str | None]:
    return {"device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id}


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize(("massage", "light"), [(False, False), (True, True)])
async def test_setup_asks_the_app_questions_and_checks_without_writing(
    hass, enable_custom_integrations, monkeypatch, layout, massage, light,
):
    client, *_ = receiver("g3")
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    result = await _typed(hass, BED)
    assert result["step_id"] == "profile_questions"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        const.CONF_PROTOCOL_VARIANT: layout, const.CONF_HAS_MASSAGE: massage, const.CONF_HAS_LIGHT: light,
    })
    result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert (data[const.CONF_PROTOCOL_VARIANT], data[const.CONF_HAS_MASSAGE], data[const.CONF_HAS_LIGHT]) == (
        layout, massage, light,
    )
    assert data[const.CONF_MOTOR_COUNT] == (2 if layout == "standard_2" else 4 if "standard_4" in layout else 3)
    client.start_notify.assert_not_called()
    client.write_gatt_char.assert_not_called()


def test_the_last_complete_service_wins_and_a_bad_peer_is_refused():
    client, write, data, name = mixed_receiver()
    selected = select_receiver(client, ADDRESS)
    assert (selected.write, selected.data, selected.name) == (write, data, name)
    with raises_key("dream_comfort_address", BedNotConnectedError):
        select_receiver(client, "F0:FF:FF:FF:FF:FF")
    with raises_key("dream_comfort_gatt", BedNotConnectedError):
        select_receiver(receiver(status="bad_notify")[0], ADDRESS)


@pytest.mark.parametrize("live", [(layout, True, True) for layout in LAYOUTS], indirect=True, ids=LAYOUTS)
async def test_every_layout_reaches_its_movement_presets_and_massage(hass, live):
    client, data, layout = live
    report(client, data, YOGA)
    await hass.async_block_till_done()
    divided = layout == DIVIDED
    prefix = "v7_" if divided else ""
    covers = {
        entry.unique_id.removeprefix(f"{ADDRESS}_")
        for entry in er.async_get(hass).entities.values() if entry.domain == "cover"
    }
    assert covers == {key for key, _ in MOVES[layout]}
    for key, part in MOVES[layout]:
        for action, direction in (("open_cover", "up"), ("close_cover", "down")):
            cover = {"entity_id": entity_id(hass, "cover", key)}
            assert await service_wire(hass, client, "cover", action, cover) == [
                (0, W[f"{part}_{direction}"]), (100, SHORT), (800, LONG),
            ]
    for key, vector in (
        ("preset_flat", f"{prefix}flat"), ("preset_zero_g", f"{prefix}zg"), ("preset_anti_snore", f"{prefix}anti_snore"),
        ("preset_yoga", "yoga"), ("preset_memory_1", "memory1_go"), ("preset_memory_2", "memory2_go"),
    ):
        button = {"entity_id": entity_id(hass, "button", key)}
        assert await service_wire(hass, client, "button", "press", button) == held(W[vector]), key

    sides = divided or layout == SPLIT
    zones = {"left": "left" if divided else "first", "right": "right"} if sides else {"head": "first", "foot": "leg"}
    for zone, vector in zones.items():
        number = {"entity_id": entity_id(hass, "number", f"massage_{zone}_intensity")}
        for level, wire_level in enumerate((0, 2, 3, 4)):
            assert await service_wire(hass, client, "number", "set_value", {**number, "value": level}) == [
                (0, W[f"{prefix}massage_{vector}_{wire_level}"]), *([(800, LONG)] if divided else []),
            ]
    mode, off = (entity_id(hass, "button", key) for key in ("massage_mode_step", "massage_all_off"))
    assert await service_wire(hass, client, "button", "press", {"entity_id": mode}) == [
        (0, W[f"{prefix}massage_mode"]), (1000, LONG),
    ]
    assert await service_wire(hass, client, "button", "press", {"entity_id": off}) == [(0, W[f"{prefix}massage_stop"])]


@pytest.mark.parametrize("live", [("standard_2", False, False)], indirect=True)
async def test_unfitted_massage_and_light_add_no_controls(hass, live):
    client, data, _ = live
    report(client, data, FLAG, PERSON, COLOR, "f2f2060603000200407e")
    await hass.async_block_till_done()
    keys = {entry.unique_id for entry in er.async_get(hass).entities.values()}
    assert not any("massage" in key or "light" in key for key in keys)


@pytest.mark.parametrize(("press", "frame", "interval", "ending"), [
    # A motor adds one last frame as the finger lifts, and then both releases. A preset is released at once.
    (None, "back_up", 100, [(350, "back_up"), (450, "release_short"), (1150, "release_long")]),
    ("preset_flat", "flat", 200, [(350, "release_long")]),
])
async def test_letting_go_releases_a_motor_and_a_preset_differently(
    hass, live, monkeypatch, press, frame, interval, ending,
):
    client, *_ = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    co = entry_runtime(hass, entry.entry_id)
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_args, **_kwargs: ([(co, "both")], []))
    client.writes.clear()
    with virtual_clock() as clock:
        if press is None:
            task = asyncio.create_task(_timed(hass, generation=1, duration_ms=5000))
        else:
            task = asyncio.create_task(hass.services.async_call(const.DOMAIN, "hold_control", {
                "device_id": ["bed"], "control": "flat", "duration": 5, "hold_owner": "card", "hold_generation": 1,
            }, blocking=True))
        while not client.writes:
            await asyncio.sleep(0.01)
        start = client.writes[0][0]
        await asyncio.sleep(start + 0.35 - clock.time())
        await hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": ["bed"], "hold_owner": "card", "hold_generation": 1, "hold_cancelled": False,
        }, blocking=True)
        await task
    assert wire(client, start) == [
        *((at, W[frame]) for at in range(0, 350, interval)), *((at, W[key]) for at, key in ending),
    ]


async def test_stop_ends_a_pressed_preset_with_its_release(hass, live):
    client, *_ = live
    client.writes.clear()
    with virtual_clock() as clock:
        task = asyncio.create_task(hass.services.async_call(
            "button", "press", {"entity_id": entity_id(hass, "button", "preset_memory_1")}, blocking=True,
        ))
        while not client.writes:
            await asyncio.sleep(0.01)
        start = client.writes[0][0]
        await asyncio.sleep(start + 1.1 - clock.time())
        await hass.services.async_call(const.DOMAIN, "stop_all", target(hass), blocking=True)
        await task
    frames = wire(client, start)
    assert frames[:7] == [*((at, W["memory1_go"]) for at in range(0, 1100, 200)), (1100, LONG)]
    assert W["memory1_go"] not in [frame for _, frame in frames[7:]]


async def test_yoga_waits_for_the_bed_to_report_it(hass, live):
    client, data, _ = live
    hold = {**target(hass), "control": "yoga", "duration": 0.5}
    with pytest.raises(ServiceValidationError):
        await service_wire(hass, client, const.DOMAIN, "hold_control", hold)
    assert not client.writes
    report(client, data, YOGA)
    await hass.async_block_till_done()
    assert await service_wire(hass, client, const.DOMAIN, "hold_control", hold) == [
        (0, W["yoga"]), (200, W["yoga"]), (400, W["yoga"]), (500, LONG),
    ]


async def test_saving_a_memory_needs_confirmation_and_sends_three_frames(hass, live):
    client, *_ = live
    for slot in (1, 2):
        with pytest.raises(ServiceValidationError):
            await service_wire(hass, client, const.DOMAIN, "save_preset", {**target(hass), "preset": slot})
        assert not client.writes
        assert await service_wire(hass, client, const.DOMAIN, "save_preset", {
            **target(hass), "preset": slot, "confirmed": True,
        }) == [(offset, W[f"memory{slot}_save"]) for offset in (0, 30, 60)]


@pytest.mark.parametrize(("live", "reports", "color"), [
    (("standard_2", True, True), reports, color) for reports, color in (
        ((FLAG,), True), ((NO_FLAG,), False), ((PERSON,), True), ((NO_FLAG, PERSON), True),
        ((PERSON[:12],), False), ((COLOR,), True), ((NO_FLAG, COLOR), False),
        # Without the flag, a redraw while the light is off hides color again.
        ((PERSON, PAGE), False), ((COLOR, OFF), False), ((FLAG, PAGE, OFF), True),
    )
] + [((DIVIDED, True, True), (FLAG, PERSON, COLOR), False)], indirect=["live"])
async def test_color_follows_the_apps_conditions_and_the_person_button_stays_out(hass, live, reports, color):
    client, data, _ = live
    report(client, data, *reports)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, "light", "under_bed_lights"))
    assert state.attributes["supported_color_modes"] == (["rgb"] if color else ["onoff"])
    keys = {entry.unique_id for entry in er.async_get(hass).entities.values()}
    assert not any("automatic" in key for key in keys)


async def test_light_button_color_brightness_and_timer(hass, live):
    client, data, _ = live
    light = {"entity_id": entity_id(hass, "light", "under_bed_lights")}
    assert await service_wire(hass, client, "light", "turn_on", light) == [
        (0, W["light_white"]), (150, W["light_toggle"]), (230, SHORT), (230, LONG),
    ]
    report(client, data, COLOR)
    await hass.async_block_till_done()
    assert hass.states.get(light["entity_id"]).attributes["rgb_color"] == (0x11, 0x22, 0x33)
    timer = {"entity_id": entity_id(hass, "select", "light_timer")}
    assert hass.states.get(timer["entity_id"]).state == "1800"
    assert await service_wire(hass, client, "light", "turn_on", {**light, "rgb_color": [255, 0, 0]}) == [
        (0, codec.rgb(255, 0, 0, 50, 1800, True).hex()),
    ]
    late = codec.rgb(255, 0, 0, 50, 600, True).hex()
    assert await service_wire(hass, client, "select", "select_option", {**timer, "option": "600"}) == [
        (0, late), (100, late),
    ]


@pytest.mark.parametrize("live", [
    ("standard_2", True, False), (SPLIT, True, False), (DIVIDED, True, False), ("standard_2", False, False),
], indirect=True)
async def test_alarm_positions_and_massage_levels(hass, live):
    client, data, layout = live
    massage = hass.config_entries.async_entries(const.DOMAIN)[0].data[const.CONF_HAS_MASSAGE]
    # A short report shows the alarm before it carries any settings.
    report(client, data, "f2f25101000000")
    await hass.async_block_till_done()
    days = ["monday", "tuesday", "wednesday", "thursday", "friday"]
    alarm = {**target(hass), "time": "07:00:00", "enabled": True, "weekdays": days, "wake_action": "zero_g"}
    levels = {"head_massage_level": 1, "foot_massage_level": 1} if massage else {}
    # Without massage the app sends its stored levels, 1 and 1 at first.
    assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {**alarm, **levels}) == [
        (0, W["alarm_massage_default_1_1"]),
    ]
    with pytest.raises(ServiceValidationError):
        await service_wire(hass, client, const.DOMAIN, "set_alarm", {**alarm, "wake_action": "yoga"})

    report(client, data, YOGA, ALARM)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, "sensor", "dream_comfort_alarm_time"))
    assert (state.state, state.attributes["wake_action"]) == ("07:00", "zero_g")
    # The app's two screens disagree on the sides, so neither level is called left or right.
    names = ("first", "second") if layout in (SPLIT, DIVIDED) else ("head", "foot")
    assert {key: value for key, value in state.attributes.items() if key.endswith("_massage_level")} == dict(
        zip((f"{name}_massage_level" for name in names), (1, 2), strict=True)
    )
    if massage:
        assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {
            **target(hass), "time": "23:45:00", "enabled": True, "wake_action": "memory_1",
            "confirm_custom_position": True, "head_massage_level": 2, "foot_massage_level": 3,
        }) == [(0, W["alarm_once"])]
    else:
        assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {**alarm, "wake_action": "yoga"}) == [
            (0, codec.frame(0x51, bytes((1, 1, 0x3E, 7, 0, 6, 1, 2))).hex()),
        ]


@pytest.mark.parametrize(("now", "expected"), [
    (datetime(2026, 12, 23, 14, 5, 9), W["clock_wed"]),
    # The app's own Sunday checksum is 7 too low; its fields are the same.
    (datetime(2026, 12, 27, 14, 5, 9), W["clock_sun"][:-4] + "d97e"),
])
async def test_each_clock_request_is_answered(hass, live, monkeypatch, now, expected):
    client, data, _ = live
    monkeypatch.setattr(neomotion.dt_util, "now", lambda: now)
    client.writes.clear()
    report(client, data, "f2f250000000")
    await hass.async_block_till_done()
    assert [frame for _, _, frame, _ in client.writes] == [expected]
    assert await service_wire(hass, client, const.DOMAIN, "sync_clock", target(hass)) == [(0, expected)]


@pytest.mark.parametrize("live", [("standard_2", True, True), (SPLIT, True, True), (DIVIDED, True, True)], indirect=True)
async def test_status_reports_massage_levels_and_light(hass, live):
    client, data, layout = live
    report(client, data, "f2f2060603000200407e")
    await hass.async_block_till_done()
    zones = ("head", "foot") if layout == "standard_2" else ("left", "right")
    levels = [hass.states.get(entity_id(hass, "number", f"massage_{zone}_intensity")).state for zone in zones]
    assert [float(level) for level in levels] == [2, 1]
    light = entity_id(hass, "light", "under_bed_lights")
    assert hass.states.get(light).state == "on"
    report(client, data, "f2f2050600000000007e")
    await hass.async_block_till_done()
    assert hass.states.get(light).state == "off"
