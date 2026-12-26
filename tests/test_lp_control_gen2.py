"""LP Control's Gen2 pages: massage levels, wave speed, lock, sensor sensitivity and light."""

from unittest.mock import patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)

ADDRESS = "AA:BB:CC:DD:EE:FF"


async def _setup(hass: HomeAssistant, product_id: int, **data) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Gen2 bed",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Gen2 bed",
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            const.CONF_MOTOR_COUNT: 2,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_PREFERRED_ADAPTER: "auto",
            **data,
        },
        unique_id=ADDRESS,
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.adjustable_bed.beds.leggett.gen2.compute_product_id",
        return_value=product_id,
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _keys(hass: HomeAssistant, entry: MockConfigEntry, domain: str) -> set[str]:
    return {
        entity.unique_id.removeprefix(f"{ADDRESS}_")
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if entity.domain == domain
    }


def _entity_id(hass: HomeAssistant, domain: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
    assert entity_id is not None, key
    return entity_id


def _writes(client) -> list[bytes]:
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


async def _call(hass, client, domain: str, service: str, data: dict) -> list[bytes]:
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(domain, service, data, blocking=True)
    return [write for write in _writes(client) if write != b"GET STATE"]


async def test_the_massage_page_sets_levels_and_wave_speed(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 5)
    assert {"massage_head_intensity", "massage_foot_intensity"} <= _keys(hass, entry, "number")
    head = _entity_id(hass, "number", "massage_head_intensity")
    assert await _call(
        hass, mock_bleak_client, "number", "set_value", {"entity_id": head, "value": 2}
    ) == [b"MVI 0:2"]
    speed = _entity_id(hass, "select", "controller_select_leggett_gen2_wave_speed")
    assert await _call(
        hass, mock_bleak_client, "select", "select_option", {"entity_id": speed, "option": "fast"}
    ) == [b"WSP 0:2"]


async def test_a_foot_only_model_has_only_foot_massage(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 10017)
    numbers = _keys(hass, entry, "number")
    assert "massage_foot_intensity" in numbers and "massage_head_intensity" not in numbers
    foot = _entity_id(hass, "number", "massage_foot_intensity")
    assert await _call(
        hass, mock_bleak_client, "number", "set_value", {"entity_id": foot, "value": 3}
    ) == [b"MVI 1:3"]


async def test_the_lock_follows_the_model(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    await _setup(hass, 5)
    lock = _entity_id(hass, "switch", "remote_control_lock")
    assert await _call(hass, mock_bleak_client, "switch", "turn_on", {"entity_id": lock}) == [
        b"LOCK ON"
    ]
    assert await _call(hass, mock_bleak_client, "switch", "turn_off", {"entity_id": lock}) == [
        b"LOCK OFF"
    ]


async def test_a_model_without_a_lock_has_no_lock_switch(
    hass, mock_coordinator_connected, enable_custom_integrations
):
    entry = await _setup(hass, 10027)
    assert "remote_control_lock" not in _keys(hass, entry, "switch")


@pytest.mark.parametrize(
    ("product_id", "options", "option", "frame"),
    [
        (10, ["high", "medium", "low", "off"], "off", b"LPSENS 0:3"),
        (12, ["high", "medium_high", "medium", "medium_low", "low", "off"], "medium_low", b"LPSENS 0:3"),
    ],
)
async def test_the_sensor_sensitivity_follows_the_model(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    product_id, options, option, frame,
):
    await _setup(hass, product_id)
    sense = _entity_id(hass, "select", "controller_select_leggett_gen2_lp_sense")
    assert hass.states.get(sense).attributes["options"] == options
    assert await _call(
        hass, mock_bleak_client, "select", "select_option", {"entity_id": sense, "option": option}
    ) == [frame]


async def test_a_model_without_the_sensor_has_no_sensitivity(
    hass, mock_coordinator_connected, enable_custom_integrations
):
    entry = await _setup(hass, 5)
    assert "controller_select_leggett_gen2_lp_sense" not in _keys(hass, entry, "select")


async def test_the_light_sets_brightness_and_saves_its_default(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    await _setup(hass, 5)
    light = _entity_id(hass, "light", "under_bed_lights")
    assert await _call(
        hass,
        mock_bleak_client,
        "light",
        "turn_on",
        {"entity_id": light, "rgb_color": (10, 20, 30), "brightness": 128},
    ) == [b"RGBSET 0:0A141E80"]
    save = _entity_id(hass, "button", "save_light_default")
    assert await _call(hass, mock_bleak_client, "button", "press", {"entity_id": save}) == [
        f"RGD 0,{10 << 24 | 20 << 16 | 30 << 8 | 0x80}".encode()
    ]


@pytest.mark.parametrize("product_id", [8, 9, 10034])
async def test_a_palette_light_is_a_colour_light_with_brightness(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, product_id
):
    """These profiles ship a ten-colour palette without a palette name: the full lighting page."""
    await _setup(hass, product_id)
    light = _entity_id(hass, "light", "under_bed_lights")
    assert await _call(
        hass, mock_bleak_client, "light", "turn_on", {"entity_id": light, "brightness": 64}
    ) == [b"RGBSET 0:FFFFFF40"]


async def test_save_needs_a_shown_colour_and_keeps_it_after_off(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    """10012's single-colour light has no brightness slider, but its page has Save."""
    entry = await _setup(hass, 10012)
    assert "save_light_default" in _keys(hass, entry, "button")
    controller = hass.data[const.DOMAIN][entry.entry_id].controller
    save = _entity_id(hass, "button", "save_light_default")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button", "press", {"entity_id": save}, blocking=True)
    # A dimmed report, then an off report: Save stores what the light showed.
    on = bytearray(11)
    on[6:11] = bytes([0x01, 0x10, 0x20, 0x30, 0x40])
    off = bytearray(11)
    off[6] = 0x04
    controller._handle_state_notification(None, on)
    controller._handle_state_notification(None, off)
    assert await _call(hass, mock_bleak_client, "button", "press", {"entity_id": save}) == [
        f"RGD 0,{0x10 << 24 | 0x20 << 16 | 0x30 << 8 | 0x40}".encode()
    ]


async def test_light_level_reports_and_powers_the_light(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 5)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    controller = coordinator.controller
    full = bytearray(11)
    full[6:11] = bytes([0x01, 0xFF, 0xFF, 0xFF, 0xFF])
    controller._handle_state_notification(None, full)
    assert coordinator.controller_state.get(LIGHT_LEVEL) == 0xFF
    off = bytearray(11)
    off[6] = 0x04
    controller._handle_state_notification(None, off)
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
    await coordinator.async_execute_controller_command(lambda c: c.set_light_level(32))
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    assert coordinator.controller_state.get(LIGHT_LEVEL) == 32


async def test_brightness_on_a_black_light_turns_it_on_in_white(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    """Black at any brightness is dark, so the light must not be shown as on with it."""
    entry = await _setup(hass, 5)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    await coordinator.async_execute_controller_command(lambda c: c.set_light_color((0, 0, 0)))
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
    await coordinator.async_execute_controller_command(lambda c: c.set_light_level(32))
    assert mock_bleak_client.write_gatt_char.call_args.args[1] == b"RGBSET 0:FFFFFF20"
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True


async def test_massage_off_shows_zero_and_a_step_makes_the_level_unknown(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 5)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    head = massage_intensity("head")
    await coordinator.async_execute_controller_command(lambda c: c.set_massage_intensity("head", 3))
    assert coordinator.controller_state.get(head) == 3
    await coordinator.async_execute_controller_command(lambda c: c.massage_off())
    assert coordinator.controller_state.get(head) == 0
    await coordinator.async_execute_controller_command(lambda c: c.massage_head_up())
    assert coordinator.controller_state.get(head) is None


async def test_wave_speed_follows_the_massage_controls_setting(
    hass, mock_coordinator_connected, enable_custom_integrations
):
    entry = await _setup(hass, 5, **{const.CONF_HAS_MASSAGE: False})
    assert "controller_select_leggett_gen2_wave_speed" not in _keys(hass, entry, "select")


async def test_a_cancelled_colour_never_becomes_the_saved_default(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 5)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    await coordinator.async_execute_controller_command(lambda c: c.set_light_color_with_level((1, 2, 3), 9))

    async def cancelled(c):
        coordinator.cancel_command.set()
        await c.set_light_color((200, 100, 50))

    await coordinator.async_execute_controller_command(cancelled)
    save = _entity_id(hass, "button", "save_light_default")
    assert await _call(hass, mock_bleak_client, "button", "press", {"entity_id": save}) == [
        f"RGD 0,{1 << 24 | 2 << 16 | 3 << 8 | 9}".encode()
    ]


async def test_massage_off_interrupted_after_the_head_still_shows_every_level_off(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 5)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    head, foot = massage_intensity("head"), massage_intensity("foot")
    await coordinator.async_execute_controller_command(lambda c: c.set_massage_intensity("head", 3))
    await coordinator.async_execute_controller_command(lambda c: c.set_massage_intensity("foot", 2))

    async def stop_after_head(_char, data, *args, **kwargs):
        if data == b"MVI 0:0":
            coordinator.cancel_command.set()

    mock_bleak_client.write_gatt_char.side_effect = stop_after_head
    await coordinator.async_execute_controller_command(lambda c: c.massage_off())
    assert coordinator.controller_state.get(head) == 0
    assert coordinator.controller_state.get(foot) == 0


async def test_black_with_brightness_stays_on_so_off_still_toggles(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    await _setup(hass, 5)
    light = _entity_id(hass, "light", "under_bed_lights")
    await _call(
        hass, mock_bleak_client, "light", "turn_on",
        {"entity_id": light, "rgb_color": (0, 0, 0), "brightness": 128},
    )
    assert await _call(hass, mock_bleak_client, "light", "turn_off", {"entity_id": light}) == [
        b"UBL TOGGLE"
    ]
