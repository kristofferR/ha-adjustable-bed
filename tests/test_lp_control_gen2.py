"""LP Control's Gen2 pages: massage levels, wave speed, lock, sensor sensitivity and light."""

from unittest.mock import patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const

ADDRESS = "AA:BB:CC:DD:EE:FF"


async def _setup(hass: HomeAssistant, product_id: int) -> MockConfigEntry:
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
    buttons = _keys(hass, entry, "button")
    assert "massage_foot_up" in buttons and "massage_head_up" not in buttons
    foot = _entity_id(hass, "number", "massage_foot_intensity")
    assert await _call(
        hass, mock_bleak_client, "number", "set_value", {"entity_id": foot, "value": 3}
    ) == [b"MVI 1:3"]


async def test_the_lock_follows_the_model(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 5)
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
