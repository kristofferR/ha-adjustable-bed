"""Dreams by Hollywood through setup, entities, actions and its bed's reports."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.bedgear.controller import ALARM, STRENGTH
from custom_components.adjustable_bed.beds.bedgear.hollywood_dreams import (
    HollywoodDreamsController,
)
from custom_components.adjustable_bed.beds.bedgear.vivasleep import SYNC_ENABLED, SYNC_MODE
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import setup_stopped
from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles.hollywood_dreams import HollywoodDreamsProfile
from custom_components.adjustable_bed.state_keys import LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_ON
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from tests import hollywood_dreams_vectors as v
from tests import test_bedgear as bedgear
from tests.form_helpers import answer_app
from tests.test_bedgear import notification, writes
from tests.test_moodbase import advertise

runtime = bedgear.runtime
clock = bedgear.clock
BED_TYPE = const.BED_TYPE_HOLLYWOOD_DREAMS
KEYS = {
    "O": "preset_flat",
    "R": "preset_anti_snore",
    "S": "preset_tv",
    "T": "preset_zero_g",
    "U": "memory_1",
    "V": "memory_2",
    "A": "light_toggle",
    "C": "massage_head",
    "B": "massage_foot",
    "D": "massage_stop",
    "G": "massage_head_up",
    "H": "massage_head_down",
    "J": "massage_head_stop",
    "E": "massage_foot_up",
    "F": "massage_foot_down",
    "I": "massage_foot_stop",
}


async def install(co, selected: str) -> HollywoodDreamsController:
    await co.controller.stop_notify()
    co.hass.config_entries.async_update_entry(
        co.entry,
        data={
            **co.entry.data,
            const.CONF_BED_TYPE: BED_TYPE,
            const.CONF_BLE_DEVICE_NAME: selected,
        },
    )
    bed = await create_controller(co, BED_TYPE, None, co.client, advertisement_local_name=selected)
    assert isinstance(bed, HollywoodDreamsController)
    co._controller = bed
    await bed.start_notify()
    co.client.write_gatt_char.reset_mock()
    return bed


def button(co, key: str) -> ControllerActionButton:
    spec = next(s for s in co.controller.controller_button_specs if s.key == key)
    entity = ControllerActionButton(co, spec)
    entity.hass = co.hass
    return entity


async def test_setup_asks_for_the_name_that_selects_the_panel(hass, enable_custom_integrations):
    selected = v.name("44", page="E", flag="X")
    with patch(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[]
    ):
        flow = await hass.config_entries.flow.async_init(const.DOMAIN, context={"source": "user"})
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {CONF_ADDRESS: "manual"}
        )
        flow = await answer_app(hass, flow, BED_TYPE)
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {CONF_ADDRESS: "AA:BB:CC:DD:EE:12"}
        )
    assert flow["step_id"] == "profile_questions"
    for wrong in ("My bed", selected.lower(), selected + "0"):
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {const.CONF_BLE_DEVICE_NAME: wrong}
        )
        assert flow["errors"] == {const.CONF_BLE_DEVICE_NAME: "hollywood_dreams_profile"}
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {const.CONF_BLE_DEVICE_NAME: selected}
    )
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False),
        patch("custom_components.adjustable_bed.async_setup_entry", return_value=True),
    ):
        flow = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {CONF_NAME: "My bed", const.CONF_PREFERRED_ADAPTER: "auto"}
        )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert flow["data"][const.CONF_BED_TYPE] == BED_TYPE
    assert flow["data"][const.CONF_BLE_DEVICE_NAME] == selected
    assert not reads_positions(flow["data"])
    with patch("custom_components.adjustable_bed.async_unload_entry", return_value=True):
        await hass.config_entries.async_unload(flow["result"].entry_id)


def test_discovery_offers_the_app_without_choosing_it():
    result = detect_bed_type_detailed(advertise(v.name()))
    assert BED_TYPE in (result.ambiguous_types or ())
    assert _confident_auto_detect(result) != BED_TYPE
    # Neither a shorter HHC name nor the common FFE0 service alone is this app's bed.
    for other in ("HHC-short", "Some speaker"):
        info = advertise(other)
        info.service_uuids = ["0000ffe0-0000-1000-8000-00805f9b34fb"]
        assert BED_TYPE not in (detect_bed_type_detailed(info).ambiguous_types or ())


@pytest.mark.parametrize("bed_type", ("motosleep", "bedgear", "l2motion", "moodbase", BED_TYPE))
def test_a_configured_bed_is_not_questioned_about_this_app(bed_type):
    data = {const.CONF_BED_TYPE: bed_type, const.CONF_BLE_DEVICE_NAME: v.name()}
    found = recommend_profile(data, advertise(v.name()), {})
    assert found is None or BED_TYPE not in found.choices


@pytest.mark.parametrize("wrapped", (False, True), ids=("plain", "wrapped"))
@pytest.mark.parametrize("row", v.PANELS, ids=lambda row: row.selector + row.flag)
async def test_every_name_offers_its_panel_with_the_app_gestures(runtime, clock, row, wrapped):
    _hass, co = runtime
    bed = await install(co, v.name(row.selector, page="M" if wrapped else "0", flag=row.flag))
    stop = v.letter("b", wrapped=wrapped)
    offered = {control.key for control in bed.profile.controls}
    expected = {}
    for axis in row.axes.split():
        part, keys = axis.split("=")
        for direction, key in zip(("up", "down"), keys, strict=True):
            frame = v.letter(key, wrapped=wrapped)
            tail = [frame] * 3 if (row.panel, key) == ("Zero", "Q") else [stop] * 5
            expected[f"{part}_{direction}"] = [frame] * 2 + tail
    for key in row.fallback:
        expected[KEYS[key]] = [v.letter(key, wrapped=wrapped)] * 5
    for key in row.held:
        expected[KEYS[key]] = [v.letter(key, wrapped=wrapped)] * 2
    for key in row.tap:
        if key not in "ZaW":
            expected[KEYS[key]] = [v.letter(key, wrapped=wrapped)]
    assert offered == set(expected)
    for control in bed.profile.controls:
        co.client.write_gatt_char.reset_mock()
        await co.async_execute_controller_command(
            (lambda ctrl, key=control.key: ctrl.hold_control(f"{BED_TYPE}_{key}", 250))
            if control.held
            else (lambda ctrl, key=control.key: ctrl.press(key))
        )
        assert writes(co) == expected[control.key], control.key


@pytest.mark.parametrize("row", v.PANELS, ids=lambda row: row.selector + row.flag)
async def test_saving_a_position_needs_confirmation(runtime, row):
    hass, co = runtime
    bed = await install(co, v.name(row.selector, flag=row.flag))
    saves = {key: v.letter(key) for key in row.tap if key in "ZaW"}
    for slot, key in enumerate("Za", 1):
        press = button(co, f"program_memory_{slot}") if key in saves else None
        call = {"device_id": ["bed"], "preset": slot}
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(const.DOMAIN, "save_preset", call, blocking=True)
        with pytest.raises(ServiceValidationError):
            await bed.program_memory(slot)
        if press is None:
            with pytest.raises(ServiceValidationError):
                await bed.program_memory_confirmed(slot)
            continue
        assert press.extra_state_attributes["requires_confirmation"] is True
        with pytest.raises(ServiceValidationError):
            await press.async_press()
        assert not writes(co)
        await press.async_press_confirmed(True)
        await hass.services.async_call(
            const.DOMAIN, "save_preset", {**call, "confirmed": True}, blocking=True
        )
        assert writes(co) == [saves[key]] * 2
        co.client.write_gatt_char.reset_mock()
    names = [s.key for s in bed.controller_button_specs]
    assert (f"{BED_TYPE}_save_snore" in names) is ("W" in saves)
    if "W" in saves:
        press = button(co, f"{BED_TYPE}_save_snore")
        with pytest.raises(ServiceValidationError):
            await press.async_press()
        assert not writes(co)
        await press.async_press_confirmed(True)
        assert writes(co) == [saves["W"]]


async def test_panel_zeros_third_motor_has_a_neutral_name(runtime):
    _hass, co = runtime
    motors = {s.key: s.translation_key for s in (await install(co, v.name("00"))).motor_control_specs}
    assert motors == {
        "head": "head",
        "feet": "feet",
        "both": "bedgear_combined",
        "tilt": "motor_3",
    }
    motors = {s.key: s.translation_key for s in (await install(co, v.name("95"))).motor_control_specs}
    assert motors["tilt"] == "tilt"


@pytest.mark.parametrize("light", ("B", "0", "D"))
async def test_the_name_decides_the_light_page(runtime, clock, light):
    _hass, co = runtime
    bed = await install(co, v.name(light=light))
    assert bed.supports_light_timer is (light != "B")
    assert bed.supports_light_color_control is bed.supports_light_level_control is (light == "D")
    if light == "B":
        with pytest.raises(ServiceValidationError):
            await bed.set_light_timer("10 min")
    else:
        for option, frame in (
            ("10 min", v.LIGHT_10_MINUTES),
            ("90 min", v.LIGHT_90_MINUTES),
            ("Off", v.LIGHT_OFF),
        ):
            co.client.write_gatt_char.reset_mock()
            await co.async_execute_controller_command(lambda ctrl, o=option: ctrl.set_light_timer(o))
            assert writes(co) == [b"$z", frame]
            assert co.controller_state[LIGHT_TIMER_OPTION] == option
    if light != "D":
        with pytest.raises(ServiceValidationError):
            await bed.set_light_color((255, 0, 0))


async def test_light_color_is_the_wheel_color_times_the_brightness(runtime, clock):
    hass, co = runtime
    await install(co, v.name(page="M"))
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    for rgb, brightness, frames in (
        ((255, 0, 0), 255, v.RED),
        ((255, 255, 255), 255, v.WHITE),
        ((40, 120, 126), 128, v.CUT_OFF),
    ):
        co.client.write_gatt_char.reset_mock()
        await light.async_turn_on(rgb_color=rgb, brightness=brightness)
        assert writes(co) == list(frames)
    # A plain name gets the wake key before each of the three frames.
    await install(co, v.name())
    await co.async_execute_controller_command(lambda ctrl: ctrl.set_light_color((255, 0, 0)))
    assert writes(co) == [frame for color in v.RED for frame in (b"$z", color)]


async def test_colors_sent_quickly_go_out_whole_and_end_on_the_last(runtime, clock):
    hass, co = runtime
    await install(co, v.name(page="M"))
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    await asyncio.gather(
        light.async_turn_on(rgb_color=(255, 0, 0), brightness=255),
        light.async_turn_on(rgb_color=(255, 255, 255), brightness=255),
    )
    assert writes(co) == [*v.RED, *v.WHITE]
    assert co.controller.current_light_rgb_color == (255, 255, 255)


async def test_reports_fill_the_light_alarm_and_sync_entities(runtime, clock):
    _hass, co = runtime
    bed = await install(co, v.name(page="E", flag="X"))
    for count, color, timer in ((75, 28, 54), (71, 18, 30), (44, 18, 30), (39, 18, 30)):
        tokens = ["0"] * count
        tokens[color : color + 3], tokens[timer] = ["120", "60", "30"], "00010"
        if count == 75:
            tokens[8], tokens[9], tokens[11] = "07", "30", "2"
        if count == 39:
            tokens[24], tokens[27] = "00001", "00065"
        notification(bed, tokens)
        assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert bed.current_light_rgb_color == (255, 127, 63)
        assert co.controller_state[LIGHT_TIMER_OPTION] == "10 min"
        co.controller_state.clear()
        if count == 75:
            assert bed._reported_alarm_time == ("07", "30")
    notification(bed, tokens)
    assert co.controller_state[ALARM] == "07:30"
    assert co.controller_state[STRENGTH] == 2
    assert co.controller_state[SYNC_ENABLED] is True
    assert co.controller_state[SYNC_MODE] == "wired"


async def test_alarm_keeps_the_time_when_turned_off(runtime, clock):
    hass, co = runtime
    await install(co, v.name(page="E"))
    for data, frame in (
        ({"enabled": True, "time": "07:30:00", "massage_intensity": 1}, v.ALARM_1_0730),
        ({"enabled": True, "time": "22:05:00", "massage_intensity": 2}, v.ALARM_2_2205),
        ({"enabled": False, "time": "07:30:00"}, v.ALARM_OFF_0730),
    ):
        co.client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": ["bed"], **data}, blocking=True
        )
        assert writes(co) == [b"$z", frame]
    assert (await install(co, v.name(page="0"))).alarm_capability is None


async def test_sync_waits_for_the_bed_and_its_type_needs_confirmation(runtime):
    _hass, co = runtime
    bed = await install(co, v.name(flag="X"))
    (spec,) = bed.controller_switch_specs
    sync = AdjustableBedControllerSwitch(co, spec)
    assert not sync.available
    with pytest.raises(ServiceValidationError):
        await co.async_execute_controller_command(lambda ctrl: ctrl.set_sync(True))
    tokens = ["0"] * 39
    tokens[27] = "00066"
    notification(bed, tokens)
    assert sync.available
    await co.async_execute_controller_command(lambda ctrl: ctrl.set_sync(True))
    await co.async_execute_controller_command(lambda ctrl: ctrl.set_sync(False))
    assert writes(co) == [v.SYNC_ON, v.SYNC_OFF]
    co.client.write_gatt_char.reset_mock()
    for mode in ("wireless", "wired"):
        press = button(co, f"{BED_TYPE}_sync_{mode}")
        with pytest.raises(ServiceValidationError):
            await press.async_press()
        await press.async_press_confirmed(True)
    assert writes(co) == [v.SYNC_WIRELESS, v.SYNC_WIRED]
    keys = {s.key for s in (await install(co, v.name())).controller_button_specs}
    assert not keys & {f"{BED_TYPE}_sync_wireless", f"{BED_TYPE}_sync_wired"}


async def test_the_last_matching_characteristic_carries_both_directions(runtime):
    _hass, co = runtime
    last = SimpleNamespace(
        uuid="0000ffe1-0000-1000-8000-00805f9b34fb", handle=9, properties=[],
        max_write_without_response_size=244,
    )
    co.client.services.append(SimpleNamespace(uuid="0000ffe0", characteristics=[last]))
    co.client.start_notify.reset_mock()
    bed = await install(co, v.name())
    await bed.press("light_toggle")
    assert [call.args[0] for call in co.client.start_notify.await_args_list] == [last]
    assert [call.args[0] for call in co.client.write_gatt_char.await_args_list] == [last]


async def test_another_advertised_name_stops_setup(runtime):
    _hass, co = runtime
    await install(co, v.name("15"))
    with pytest.raises(type(setup_stopped("vivasleep_name_mismatch"))):
        await create_controller(
            co, BED_TYPE, None, co.client, advertisement_local_name=v.name("00")
        )
    with pytest.raises(ValueError):
        HollywoodDreamsProfile("HHC-short")
