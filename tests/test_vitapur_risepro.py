"""Vitapur RisePro 1.0.1 setup, reports and controls on every layout the app offers."""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, services
from custom_components.adjustable_bed.beds.jiecang import neomotion
from custom_components.adjustable_bed.beds.jiecang.vitapur import (
    VitapurController,
    select_receiver,
)
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import jiecang as profiles
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.hold_lease_wire import virtual_clock
from tests.jiecang_vectors import VITAPUR_REPORTS, VITAPUR_VECTORS
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_duroflex_wave import receiver, wire
from tests.test_hold_lease_service import _timed
from tests.test_neomotion import entity_id, mixed_receiver, service_wire
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_VITAPUR_RISEPRO
W = VITAPUR_VECTORS
SHORT, LONG = W["ANY-4E0"], W["NEW-4E"]
SPLIT, DIVIDED = "standard_3_split_upper", "standard_4_bilateral"
_HEAD, _FOOT, _NECK, _LUMBAR = ("back", 0x01), ("legs", 0x03), ("head", 0x19), ("lumbar", 0x1B)
_SPLIT_HEADS = (_HEAD, ("both_backs", 0x23), ("right_back", 0x20))
MOVES = {
    "standard_2": (_HEAD, _FOOT),
    "standard_3_neck": (_NECK, _HEAD, _FOOT),
    "standard_3_lumbar": (_HEAD, _LUMBAR, _FOOT),
    "standard_3_hi_low": (_HEAD, _FOOT, ("bed_height", 0x19)),
    SPLIT: (*_SPLIT_HEADS, _FOOT),
    "standard_4_legacy": (_NECK, _HEAD, _LUMBAR, _FOOT),
    DIVIDED: (*_SPLIT_HEADS, _FOOT, ("both_legs", 0x2C), ("right_legs", 0x2A)),
}
LAYOUTS = tuple(MOVES)


def tapped(frame: str) -> list[tuple[int, str]]:
    return [(0, frame), (800, LONG)]


def report(client, channel, payload: str) -> None:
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
    with patch.object(VitapurController, "_pause", return_value=False):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    try:
        yield client, data, layout
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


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
    with pytest.raises(BedNotConnectedError):
        select_receiver(client, "F0:FF:FF:FF:FF:FF")
    with pytest.raises(BedNotConnectedError):
        select_receiver(receiver(status="bad_notify")[0], ADDRESS)


@pytest.mark.parametrize("live", [(layout, True, True) for layout in LAYOUTS], indirect=True, ids=LAYOUTS)
async def test_every_layout_reaches_its_movement_presets_and_massage(hass, live):
    client, _, layout = live
    divided = layout == DIVIDED
    prefix = "NEW" if divided else "OLD"
    covers = {
        entry.unique_id.removeprefix(f"{ADDRESS}_")
        for entry in er.async_get(hass).entities.values() if entry.domain == "cover"
    }
    assert covers == {key for key, _ in MOVES[layout]}
    for key, opcode in MOVES[layout]:
        for offset, action in enumerate(("open_cover", "close_cover")):
            target = {"entity_id": entity_id(hass, "cover", key)}
            assert await service_wire(hass, client, "cover", action, target) == [
                (0, W[f"{prefix}-{opcode + offset:02X}"]), (100, SHORT), (800, LONG),
            ]
    # On the four-motor new type these two frames are the right foot's arrows, not positions.
    own = {"vitapur_sleep": "NEW-2A", "vitapur_wake_up": "NEW-2B"}
    buttons = {
        entry.unique_id.removeprefix(f"{ADDRESS}_")
        for entry in er.async_get(hass).entities.values() if entry.domain == "button"
    }
    assert buttons & own.keys() == (set() if divided else own.keys())
    for key, vector in (
        ("preset_flat", f"{prefix}-08"), ("preset_zero_g", f"{prefix}-07"), ("preset_anti_snore", f"{prefix}-09"),
        ("preset_yoga", "OLD-28"), ("preset_memory_1", "ANY-0B"), ("preset_memory_2", "ANY-0D"),
        *(() if divided else own.items()),
    ):
        target = {"entity_id": entity_id(hass, "button", key)}
        assert await service_wire(hass, client, "button", "press", target) == tapped(W[vector]), key

    zones = {"left": 0x12, "right": 0x22} if divided or layout == SPLIT else {"head": 0x12, "foot": 0x14}
    for zone, opcode in zones.items():
        number = {"entity_id": entity_id(hass, "number", f"massage_{zone}_intensity")}
        for level, wire_level in enumerate((0, 2, 3, 4)):
            frame = W[f"{prefix}-{opcode:02X}-{wire_level}"]
            assert await service_wire(hass, client, "number", "set_value", {**number, "value": level}) == (
                tapped(frame) if divided else [(0, frame)]
            )
    mode, off = (entity_id(hass, "button", key) for key in ("massage_mode_step", "massage_all_off"))
    assert await service_wire(hass, client, "button", "press", {"entity_id": mode}) == [
        (0, W[f"{prefix}-16"]), (1000, LONG),
    ]
    assert await service_wire(hass, client, "button", "press", {"entity_id": off}) == [(0, W[f"{prefix}-11"])]


@pytest.mark.parametrize("live", [("standard_2", False, False)], indirect=True)
async def test_unfitted_massage_and_light_add_no_controls(hass, live):
    client, data, _ = live
    report(client, data, VITAPUR_REPORTS[8])
    report(client, data, VITAPUR_REPORTS[6])
    await hass.async_block_till_done()
    keys = {entry.unique_id for entry in er.async_get(hass).entities.values()}
    assert not any("massage" in key or "light" in key for key in keys)


async def test_a_released_hold_ends_with_one_last_frame_and_both_releases(hass, live, monkeypatch):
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
    up = W["OLD-01"]
    assert wire(client, start) == [
        (0, up), (100, up), (200, up), (300, up), (350, up), (450, SHORT), (1150, LONG),
    ]


async def test_holding_flat_repeats_it_without_a_release(hass, live):
    client, *_ = live
    device = er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id
    assert await service_wire(hass, client, const.DOMAIN, "hold_control", {
        "device_id": device, "control": "flat", "duration": 0.3,
    }) == [(offset, W["OLD-08"]) for offset in (0, 100, 200, 300)]


async def test_saving_a_memory_needs_confirmation_and_sends_three_frames(hass, live):
    client, *_ = live
    target = {"device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id}
    for slot, vector in ((1, "ANY-0A"), (2, "ANY-0C")):
        assert await service_wire(hass, client, const.DOMAIN, "save_preset", {
            **target, "preset": slot, "confirmed": True,
        }) == [(offset, W[vector]) for offset in (0, 30, 60)]


@pytest.mark.parametrize("live", [
    ("standard_2", True, True), (SPLIT, True, True), (DIVIDED, True, True),
], indirect=True)
async def test_light_button_and_the_color_picker_gate(hass, live):
    client, data, layout = live
    light = entity_id(hass, "light", "under_bed_lights")
    toggle = [(150, W["ANY-0F"]), (230, SHORT), (230, LONG)]
    assert await service_wire(hass, client, "light", "turn_on", {"entity_id": light}) == [
        (0, W["LIGHT-1"]), *toggle,
    ]
    report(client, data, VITAPUR_REPORTS[8])
    await hass.async_block_till_done()
    if layout == DIVIDED:
        assert hass.states.get(light).attributes["supported_color_modes"] == ["onoff"]
        return
    assert hass.states.get(light).attributes["rgb_color"] == (0xC0, 0x60, 0x30)
    timer = {"entity_id": entity_id(hass, "select", "light_timer")}
    assert hass.states.get(timer["entity_id"]).state == "600"
    red = codec.rgb(255, 0, 0, 50, 600, True).hex()
    assert red == W["LIGHT-2"]
    assert await service_wire(hass, client, "light", "turn_on", {"entity_id": light, "rgb_color": [255, 0, 0]}) == [
        (0, red),
    ]
    late = codec.rgb(255, 0, 0, 50, 1800, True).hex()
    assert await service_wire(hass, client, "select", "select_option", {**timer, "option": "1800"}) == [
        (0, late), (100, late),
    ]
    # A failed light test hides the picker, and later color reports do not bring it back.
    report(client, data, VITAPUR_REPORTS[1])
    report(client, data, VITAPUR_REPORTS[8])
    await hass.async_block_till_done()
    assert hass.states.get(light).attributes["supported_color_modes"] == ["onoff"]


async def test_automatic_light_before_and_after_the_bed_reports_it(hass, live):
    client, data, _ = live
    report(client, data, VITAPUR_REPORTS[3])
    await hass.async_block_till_done()
    button = {"entity_id": entity_id(hass, "button", "vitapur_automatic_light")}
    assert await service_wire(hass, client, "button", "press", button) == [(0, W["ANY-29"])]
    report(client, data, VITAPUR_REPORTS[10])
    await hass.async_block_till_done()
    switch = {"entity_id": entity_id(hass, "switch", "automatic_light")}
    assert hass.states.get(switch["entity_id"]).state == "on"
    assert await service_wire(hass, client, "switch", "turn_off", switch) == [(0, W["ANY-29"])]
    report(client, data, VITAPUR_REPORTS[11])
    await hass.async_block_till_done()
    assert hass.states.get(switch["entity_id"]).state == "off"


@pytest.mark.parametrize("live", [
    ("standard_2", True, False), (SPLIT, True, False), (DIVIDED, True, False), ("standard_2", False, False),
], indirect=True)
async def test_alarm_positions_and_massage_sides(hass, live):
    client, data, layout = live
    massage = hass.config_entries.async_entries(const.DOMAIN)[0].data[const.CONF_HAS_MASSAGE]
    target = {"device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id}
    # A short report shows the alarm before it carries any settings.
    report(client, data, "f2f25101000000")
    await hass.async_block_till_done()
    levels = {"head_massage_level": 1, "foot_massage_level": 1} if massage else {}
    assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {
        **target, "time": "07:00:00", "enabled": True, "wake_action": "zero_g", **levels,
    }) == [(0, W["ALARM-1"])]

    report(client, data, VITAPUR_REPORTS[9])
    await hass.async_block_till_done()
    alarm = hass.states.get(entity_id(hass, "sensor", "vitapur_alarm_time"))
    assert alarm.state == "06:30"
    assert alarm.attributes["wake_action"] == "wake_up"
    first, second = ("right", "left") if layout in (SPLIT, DIVIDED) else ("head", "foot")
    assert (alarm.attributes[f"{first}_massage_level"], alarm.attributes[f"{second}_massage_level"]) == (0, 3)
    assert f"{'head' if first == 'right' else 'right'}_massage_level" not in alarm.attributes

    # The third report byte pair is kept for a bed without massage, as the app does.
    levels = {"head_massage_level": 0, "foot_massage_level": 3} if massage else {}
    days = ["monday", "tuesday", "wednesday", "thursday", "friday"]
    for action, code in (("wake_up", 8), ("sleep", 7), ("yoga", 6)):
        assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {
            **target, "time": "06:30:00", "enabled": True, "weekdays": days, "wake_action": action, **levels,
        }) == [(0, codec.frame(0x51, bytes((1, 1, 0x3E, 6, 30, code, 0, 3))).hex())]


async def test_each_clock_request_is_answered(hass, live, monkeypatch):
    client, data, _ = live
    monkeypatch.setattr(neomotion.dt_util, "now", lambda: datetime(2026, 12, 22, 21, 5, 9))
    client.writes.clear()
    report(client, data, VITAPUR_REPORTS[5])
    await hass.async_block_till_done()
    assert [frame for _, _, frame, _ in client.writes] == [W["TIME-1"]]


@pytest.mark.parametrize("live", [("standard_2", True, True), (SPLIT, True, True), (DIVIDED, True, True)], indirect=True)
async def test_status_reports_massage_levels_and_light(hass, live):
    client, data, layout = live
    report(client, data, VITAPUR_REPORTS[6])
    await hass.async_block_till_done()
    first, second = ("head", "foot") if layout == "standard_2" else ("left", "right")
    levels = [hass.states.get(entity_id(hass, "number", f"massage_{zone}_intensity")).state for zone in (first, second)]
    assert [float(level) for level in levels] == [1, 2]
    light = entity_id(hass, "light", "under_bed_lights")
    assert hass.states.get(light).state == "on"
    report(client, data, VITAPUR_REPORTS[7])
    await hass.async_block_till_done()
    assert hass.states.get(light).state == "off"
