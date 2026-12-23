"""Dream Motion 2.4.3 setup, reports and controls on all 24 configurations the app offers."""

from __future__ import annotations

import asyncio
from datetime import datetime
from itertools import product
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, services
from custom_components.adjustable_bed.beds.jiecang import neomotion
from custom_components.adjustable_bed.beds.jiecang.dream_motion import (
    DreamMotionController,
    select_receiver,
)
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import jiecang as profiles
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.hold_lease_wire import virtual_clock
from tests.jiecang_vectors import DREAM_MOTION, DREAM_MOTION_REPORTS
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_duroflex_wave import receiver, wire
from tests.test_hold_lease_service import _timed
from tests.test_neomotion import entity_id, mixed_receiver, service_wire
from tests.test_setup_routes import ADDRESS, _typed

W, R = DREAM_MOTION, DREAM_MOTION_REPORTS
RELEASE = W["release"]
SPLIT = "standard_3_split_upper"
_HEAD, _FOOT, _NECK = ("back", "head"), ("legs", "foot"), ("head", "neck_or_hilow")
MOVES = {
    "standard_2": (_HEAD, _FOOT),
    "standard_3_neck": (_NECK, _HEAD, _FOOT),
    "standard_3_lumbar": (_HEAD, ("lumbar", "lumbar"), _FOOT),
    "standard_3_hi_low": (_HEAD, _FOOT, ("bed_height", "neck_or_hilow")),
    SPLIT: (_HEAD, ("right_back", "right_head"), ("both_backs", "split_heads"), _FOOT),
    "standard_4_legacy": (_NECK, _HEAD, ("lumbar", "lumbar"), _FOOT),
}
CONFIGURATIONS = tuple(product(MOVES, (False, True), (False, True)))
# Flag-clear, flag-set and Yoga reports; the last has both.
CLEAR, COLOR, YOGA, ALL = (
    R["capability 02"], R["capability 05"], R["capability 02"], R["capability A2"],
)
LIGHT_REPORT, HUMAN_ON, HUMAN_OFF = R["light state"], R["human sensor"], "f2f253010100557e"


def report(client, channel, payload: str) -> None:
    client.callbacks[channel.handle](channel, bytearray.fromhex(payload))


def unique_keys(hass) -> set[str]:
    return {
        entry.unique_id.removeprefix(f"{ADDRESS}_") for entry in er.async_get(hass).entities.values()
        if (state := hass.states.get(entry.entity_id)) is not None and state.state != "unavailable"
    }


def modes(hass) -> list[str]:
    return hass.states.get(entity_id(hass, "light", "under_bed_lights")).attributes["supported_color_modes"]


def bed_target(hass) -> dict[str, str | None]:
    return {"device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id}


@pytest.fixture
async def live(request, hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection):
    layout, massage, light = getattr(request, "param", ("standard_2", True, True))
    client, _, data, _ = receiver()
    mock_establish_connection.side_effect = [client]
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_DREAM_MOTION,
            const.CONF_PROTOCOL_VARIANT: layout,
            const.CONF_MOTOR_COUNT: profiles.motor_count(layout), const.CONF_MOTOR_PULSE_COUNT: 1,
            const.CONF_HAS_LIGHT: light, const.CONF_HAS_MASSAGE: massage,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    with patch.object(DreamMotionController, "_pause", return_value=False):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    try:
        yield client, data, layout
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("layout", "massage", "light"), CONFIGURATIONS)
async def test_setup_asks_the_app_questions_and_checks_without_writing(
    hass, enable_custom_integrations, monkeypatch, layout, massage, light,
):
    client, *_ = receiver("g3")
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    result = await _typed(hass, const.BED_TYPE_DREAM_MOTION)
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
    assert data[const.CONF_MOTOR_COUNT] == {"standard_2": 2, "standard_4_legacy": 4}.get(layout, 3)
    client.start_notify.assert_not_called()
    client.write_gatt_char.assert_not_called()


def test_the_last_complete_service_wins_and_a_bad_peer_is_refused():
    client, write, data, name = mixed_receiver()
    selected = select_receiver(client, ADDRESS)
    assert (selected.write, selected.data, selected.name) == (write, data, name)
    with pytest.raises(BedNotConnectedError):
        select_receiver(client, "F0:FF:FF:FF:FF:FF")
    with pytest.raises(BedNotConnectedError):
        select_receiver(receiver(status="bad_notify")[0], ADDRESS)


@pytest.mark.parametrize("live", CONFIGURATIONS, indirect=True, ids=str)
async def test_every_configuration_reaches_exactly_its_controls(hass, live):
    client, data, layout = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    massage, light = entry.data[const.CONF_HAS_MASSAGE], entry.data[const.CONF_HAS_LIGHT]
    report(client, data, ALL)
    await hass.async_block_till_done()
    covers = {
        entity.unique_id.removeprefix(f"{ADDRESS}_")
        for entity in er.async_get(hass).entities.values() if entity.domain == "cover"
    }
    assert covers == {key for key, _ in MOVES[layout]}
    for key, vector in MOVES[layout]:
        for action, direction in (("open_cover", "up"), ("close_cover", "down")):
            assert await service_wire(hass, client, "cover", action, {"entity_id": entity_id(hass, "cover", key)}) == [
                (0, W[f"{vector}_{direction}"]), (100, RELEASE),
            ]
    for key, vector in (
        ("preset_flat", "flat"), ("preset_zero_g", "zero_gravity"), ("preset_anti_snore", "anti_snore"),
        ("preset_yoga", "yoga"), ("preset_memory_1", "memory1_recall"), ("preset_memory_2", "memory2_recall"),
    ):
        # One frame, and never a release.
        assert await service_wire(hass, client, "button", "press", {"entity_id": entity_id(hass, "button", key)}) == [
            (0, W[vector]),
        ], key

    keys = unique_keys(hass)
    zones = {"left": "back", "right": "right"} if layout == SPLIT else {"head": "back", "foot": "leg"}
    assert {key for key in keys if "massage" in key} == (
        {*(f"massage_{zone}_intensity" for zone in zones), "massage_mode_step", "massage_all_off"} if massage else set()
    )
    if massage:
        for zone, vector in zones.items():
            number = {"entity_id": entity_id(hass, "number", f"massage_{zone}_intensity")}
            for level, wire_level in enumerate((0, 2, 3, 4)):
                assert await service_wire(hass, client, "number", "set_value", {**number, "value": level}) == [
                    (0, W[f"massage_{vector}_{wire_level}"]),
                ]
        for key, vector in (("massage_mode_step", "massage_mode"), ("massage_all_off", "massage_stop")):
            assert await service_wire(
                hass, client, "button", "press", {"entity_id": entity_id(hass, "button", key)},
            ) == [(0, W[vector])]

    assert ("under_bed_lights" in keys) is light
    assert ("dream_motion_automatic_light" in keys) is light
    if light:
        assert modes(hass) == ["rgb"]
        assert await service_wire(hass, client, "button", "press", {
            "entity_id": entity_id(hass, "button", "dream_motion_automatic_light"),
        }) == [(0, W["human_sensor_toggle"])]


async def test_yoga_needs_the_beds_report(hass, live):
    client, data, _ = live
    assert "preset_yoga" not in unique_keys(hass)
    report(client, data, YOGA)
    await hass.async_block_till_done()
    assert "preset_yoga" in unique_keys(hass)
    report(client, data, COLOR)
    await hass.async_block_till_done()
    assert "preset_yoga" not in unique_keys(hass)


@pytest.mark.parametrize(("reports", "color", "sensor"), [
    ((), False, None),
    ((LIGHT_REPORT,), True, None),
    ((COLOR,), True, "button"),
    # A flag-clear 0E hides both and outranks every later 52 ...
    ((LIGHT_REPORT, CLEAR), False, None),
    ((CLEAR, LIGHT_REPORT), False, None),
    # ... but 53 still brings back the sensor, and only the sensor.
    ((HUMAN_ON,), False, "switch"),
    ((CLEAR, HUMAN_ON), False, "switch"),
    ((CLEAR, HUMAN_ON, LIGHT_REPORT), False, "switch"),
    ((HUMAN_ON, CLEAR), False, None),
    # A flag-set 0E restores both.
    ((CLEAR, COLOR), True, "button"),
    ((CLEAR, HUMAN_ON, COLOR), True, "switch"),
])
async def test_reports_decide_which_light_controls_are_shown(hass, live, reports, color, sensor):
    client, data, _ = live
    for payload in reports:
        report(client, data, payload)
    await hass.async_block_till_done()
    keys = unique_keys(hass)
    assert modes(hass) == (["rgb"] if color else ["onoff"])
    assert ("light_timer" in keys) is color
    assert ("dream_motion_automatic_light" in keys) is (sensor == "button")
    assert ("automatic_light" in keys) is (sensor == "switch")


async def test_the_light_button_and_color_picker_frames(hass, live):
    client, data, _ = live
    light = {"entity_id": entity_id(hass, "light", "under_bed_lights")}
    white = codec.rgb(255, 255, 255, 100, 0, True).hex()
    assert await service_wire(hass, client, "light", "turn_on", light) == [(0, white), (200, W["light_toggle"])]
    report(client, data, LIGHT_REPORT)
    await hass.async_block_till_done()
    assert hass.states.get(light["entity_id"]).attributes["rgb_color"] == (0x12, 0xAB, 0x9F)
    timer = {"entity_id": entity_id(hass, "select", "light_timer")}
    assert hass.states.get(timer["entity_id"]).state == "1800"
    # The full state goes out with the light flipped, then the toggle.
    assert await service_wire(hass, client, "light", "turn_off", light) == [
        (0, codec.rgb(0x12, 0xAB, 0x9F, 73, 1800, False).hex()), (200, W["light_toggle"]),
    ]
    red = codec.rgb(255, 0, 0, 73, 1800, True).hex()
    assert await service_wire(hass, client, "light", "turn_on", {**light, "rgb_color": [255, 0, 0]}) == [(0, red)]
    dim = codec.rgb(255, 0, 0, 20, 1800, True).hex()
    assert await service_wire(hass, client, "light", "turn_on", {**light, "brightness_pct": 20}) == [
        (0, dim), (100, dim), (200, dim),
    ]
    short = codec.rgb(255, 0, 0, 20, 300, True).hex()
    assert await service_wire(hass, client, "select", "select_option", {**timer, "option": "300"}) == [
        (0, short), (100, short),
    ]


async def test_the_sensor_switch_follows_the_report(hass, live):
    client, data, _ = live
    report(client, data, HUMAN_ON)
    await hass.async_block_till_done()
    switch = {"entity_id": entity_id(hass, "switch", "automatic_light")}
    assert hass.states.get(switch["entity_id"]).state == "on"
    assert await service_wire(hass, client, "switch", "turn_off", switch) == [(0, W["human_sensor_toggle"])]
    report(client, data, HUMAN_OFF)
    await hass.async_block_till_done()
    assert hass.states.get(switch["entity_id"]).state == "off"


async def test_a_released_hold_ends_with_one_last_frame_and_one_release(hass, live, monkeypatch):
    client, *_ = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    co = entry_runtime(hass, entry.entry_id)
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_args, **_kwargs: ([(co, "both")], []))
    client.writes.clear()
    with virtual_clock() as clock:
        task = asyncio.create_task(_timed(hass, generation=1, duration_ms=5000))
        while not client.writes:
            await asyncio.sleep(0.01)
        start = client.writes[0][0]
        await asyncio.sleep(start + 0.35 - clock.time())
        await hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": ["bed"], "hold_owner": "card", "hold_generation": 1, "hold_cancelled": False,
        }, blocking=True)
        await task
    up = W["head_up"]
    assert wire(client, start) == [(0, up), (100, up), (200, up), (300, up), (350, up), (450, RELEASE)]


async def test_holding_flat_repeats_it_without_a_release(hass, live):
    client, *_ = live
    assert await service_wire(hass, client, const.DOMAIN, "hold_control", {
        **bed_target(hass), "control": "flat", "duration": 0.3,
    }) == [(offset, W["flat"]) for offset in (0, 100, 200, 300)]


async def test_saving_a_memory_needs_confirmation_and_sends_three_frames(hass, live):
    client, *_ = live
    for slot in (1, 2):
        save = {**bed_target(hass), "preset": slot}
        client.writes.clear()
        with pytest.raises(Exception, match="Confirm this action"):
            await hass.services.async_call(const.DOMAIN, "save_preset", save, blocking=True)
        assert not client.writes
        assert await service_wire(hass, client, const.DOMAIN, "save_preset", {**save, "confirmed": True}) == [
            (offset, W[f"memory{slot}_save"]) for offset in (0, 30, 60)
        ]


@pytest.mark.parametrize("live", [
    ("standard_2", True, False), (SPLIT, True, False), ("standard_4_legacy", False, False),
], indirect=True, ids=str)
async def test_the_alarm_follows_its_gates(hass, live):
    client, data, layout = live
    massage = hass.config_entries.async_entries(const.DOMAIN)[0].data[const.CONF_HAS_MASSAGE]
    alarm = {**bed_target(hass), "time": "07:00:00", "enabled": True, "wake_action": "zero_g"}

    async def refused(values) -> None:
        client.writes.clear()
        with pytest.raises(Exception):  # noqa: B017
            await hass.services.async_call(const.DOMAIN, "set_alarm", values, blocking=True)
        assert not client.writes

    await refused(alarm)  # The bed has not reported an alarm.
    report(client, data, "f2f25101000000")  # Seven bytes show the alarm before it carries settings.
    await hass.async_block_till_done()
    # Without massage the app still sends the stored levels: 1 and 1 until the bed reports its own.
    levels = {"head_massage_level": 1, "foot_massage_level": 1} if massage else {}
    frame = codec.frame(0x51, bytes((1, 0, 0, 7, 0, 2, 1, 1))).hex()
    assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {**alarm, **levels}) == [(0, frame)]
    await refused({**alarm, "wake_action": "yoga"})
    if not massage:
        await refused({**alarm, "head_massage_level": 2})

    report(client, data, R["alarm"])
    report(client, data, YOGA)
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, "sensor", "dream_motion_alarm_time"))
    assert state.state == "07:05"
    assert (state.attributes["wake_action"], state.attributes["weekdays"]) == ("memory_2", ("monday", "sunday"))
    # The app names the split sides one way for massage and the other way for the alarm.
    names = ("first", "second") if layout == SPLIT else ("head", "foot")
    assert [state.attributes[f"{name}_massage_level"] for name in names] == [2, 0]
    assert sum(key.endswith("_massage_level") for key in state.attributes) == 2

    levels = {"head_massage_level": 2, "foot_massage_level": 0} if massage else {}
    for action, code in (("yoga", 6), ("flat", 0), ("anti_snore", 1)):
        assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {
            **alarm, "weekdays": ["monday", "sunday"], "wake_action": action, **levels,
        }) == [(0, codec.frame(0x51, bytes((1, 1, 0x82, 7, 0, code, 2, 0))).hex())]


async def test_each_clock_request_is_answered(hass, live, monkeypatch):
    client, data, _ = live
    monkeypatch.setattr(neomotion.dt_util, "now", lambda: datetime(2026, 12, 23, 7, 5, 9))
    client.writes.clear()
    for _ in range(2):
        report(client, data, R["time request"])
    await hass.async_block_till_done()
    assert [frame for _, _, frame, _ in client.writes] == ["f1f15007380c1703070509ca7e"] * 2


@pytest.mark.parametrize("live", [("standard_2", True, True), (SPLIT, True, True)], indirect=True, ids=str)
async def test_status_reports_massage_levels_and_light(hass, live):
    client, data, layout = live
    report(client, data, R["status 06"])
    await hass.async_block_till_done()
    zones = ("left", "right") if layout == SPLIT else ("head", "foot")
    assert [float(hass.states.get(entity_id(hass, "number", f"massage_{zone}_intensity")).state) for zone in zones] == [
        2, 3,
    ]
    light = entity_id(hass, "light", "under_bed_lights")
    assert hass.states.get(light).state == "on"
    report(client, data, R["status 05"])
    await hass.async_block_till_done()
    assert hass.states.get(light).state == "off"
