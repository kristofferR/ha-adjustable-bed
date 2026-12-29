"""LP Control on its Richmat receiver: the setup answer and every control it reaches."""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.leggett.lp_control import LpControlRichmatController
from custom_components.adjustable_bed.codec.richmat import command
from custom_components.adjustable_bed.profiles import lp_control
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.test_leggett_family_flow import setup_flow

ADDRESS = "AA:BB:CC:DD:EE:FF"


def _entry(hass: HomeAssistant, **data) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="LP Control bed",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "LP Control bed",
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_WILINKE,
            const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT,
            const.CONF_PRODUCT_TYPE: "pillow_head_feet",
            const.CONF_MOTOR_COUNT: 3,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_HAS_LIGHT: True,
            const.CONF_MOTOR_PULSE_COUNT: 1,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_PREFERRED_ADAPTER: "auto",
            **data,
        },
        unique_id=ADDRESS,
    )
    entry.add_to_hass(hass)
    return entry


def _keys(hass: HomeAssistant, entry: MockConfigEntry, domain: str) -> set[str]:
    return {
        entity.unique_id.removeprefix(f"{ADDRESS}_")
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if entity.domain == domain
    }


def _writes(client) -> list[bytes]:
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


async def _press(hass: HomeAssistant, key: str) -> None:
    entity_id = er.async_get(hass).async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_{key}")
    assert entity_id is not None, key
    await hass.services.async_call("button", "press", {"entity_id": entity_id}, blocking=True)


async def test_the_lp_family_offers_lp_control_on_a_richmat_receiver(hass):
    flow = setup_flow(hass, const.BED_TYPE_LEGGETT_OKIN)
    result = await flow.async_step_leggett_family()
    assert "lp_control_richmat" in result["data_schema"].schema["choice"].config["options"]
    with patch.object(flow, "async_step_profile_questions", new=AsyncMock()) as questions:
        await flow.async_step_leggett_family({"choice": "lp_control_richmat"})
    questions.assert_awaited_once()
    staged = flow._manual_data
    assert staged[const.CONF_BED_TYPE] == const.BED_TYPE_LEGGETT_WILINKE
    assert staged[const.CONF_PROTOCOL_VARIANT] == lp_control.VARIANT


async def test_a_head_only_base_finishes_setup_with_one_motor(hass):
    """Bas-X HC and MFRM 51 have one motor; the final settings accept it."""
    flow = setup_flow(hass, const.BED_TYPE_LEGGETT_OKIN)
    result = await flow.async_step_leggett_family({"choice": "lp_control_richmat"})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions(
        {const.CONF_PRODUCT_TYPE: "head", const.CONF_HAS_MASSAGE: False, const.CONF_HAS_LIGHT: False}
    )
    with patch.object(flow, "_async_finish_family_route", new=AsyncMock()) as finish:
        result = await flow.async_step_finish_settings({CONF_NAME: "Bed"})
    assert result is finish.return_value, result.get("errors")
    saved = flow._manual_data
    assert saved[const.CONF_MOTOR_COUNT] == 1
    assert saved[const.CONF_PROTOCOL_VARIANT] == lp_control.VARIANT


async def test_the_mlrm_answer_leaves_lp_control(hass):
    flow = setup_flow(
        hass, const.BED_TYPE_LEGGETT_WILINKE, **{const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT}
    )
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        await flow.async_step_leggett_family({"choice": "lp_app_mlrm"})
    saved = finish.call_args.args[0]
    assert saved[const.CONF_BED_TYPE] == const.BED_TYPE_LEGGETT_WILINKE
    assert saved.get(const.CONF_PROTOCOL_VARIANT, "auto") == "auto"


@pytest.mark.parametrize(
    ("motors", "covers"),
    [
        ("head", {"back"}),
        ("head_feet", {"back", "legs"}),
        ("pillow_head_feet", {"back", "legs", "pillow"}),
        ("head_lumbar_feet", {"back", "legs", "lumbar"}),
        ("pillow_head_lumbar_feet", {"back", "legs", "pillow", "lumbar"}),
        ("head1_head2_feet", {"back", "second_head", "legs"}),
    ],
)
async def test_each_motor_choice_gets_its_covers(
    hass, mock_coordinator_connected, enable_custom_integrations, motors, covers
):
    entry = _entry(hass, **{const.CONF_PRODUCT_TYPE: motors})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _keys(hass, entry, "cover") == covers


async def test_reconfiguring_a_plain_receiver_retires_the_old_motor(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    original = entry_runtime(hass, entry.entry_id)
    assert entry.data["capabilities"][const.BED_TYPE_LEGGETT_WILINKE]["enhanced"] is False
    registry = er.async_get(hass)
    pillow = registry.async_get_entity_id("cover", const.DOMAIN, f"{ADDRESS}_pillow")
    assert pillow is not None
    registry.async_update_entity(pillow, name="Old pillow setting")
    hass.config_entries.async_update_entry(entry, data={**entry.data, const.CONF_PRODUCT_TYPE: "head_feet"})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry_runtime(hass, entry.entry_id) is not original
    assert registry.async_get(pillow) is None
    assert _keys(hass, entry, "cover") == {"back", "legs"}
    mock_bleak_client.write_gatt_char.reset_mock()
    await hass.services.async_call("cover", "open_cover", {"entity_id": pillow}, blocking=True)
    assert not _writes(mock_bleak_client)


@pytest.mark.parametrize(
    ("method", "code"),
    [
        ("move_head_up", 0x24),
        ("move_feet_down", 0x27),
        ("move_pillow_up", 0x3F),
        ("move_lumbar_down", 0x42),
        ("move_second_head_up", 0xD0),
        ("move_second_head_down", 0xD1),
    ],
)
async def test_a_held_motor_repeats_every_200_ms_and_sends_no_release(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, method, code
):
    layout = "head1_head2_feet" if "second_head" in method else "pillow_head_lumbar_feet"
    entry = _entry(hass, **{const.CONF_PRODUCT_TYPE: layout})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    controller = hass.data[const.DOMAIN][entry.entry_id].controller
    assert isinstance(controller, LpControlRichmatController)
    mock_bleak_client.write_gatt_char.reset_mock()
    with patch.object(controller, "write_command", wraps=controller.write_command) as write:
        await getattr(controller, method)()
    assert write.await_args_list[0].kwargs["repeat_delay_ms"] == lp_control.REFRESH_MS
    assert set(_writes(mock_bleak_client)) == {command(code)}


async def test_presets_memories_and_the_six_second_save(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    buttons = _keys(hass, entry, "button")
    assert {"preset_tv", "preset_lounge", "massage_toggle"}.isdisjoint(buttons)
    for key, code in (
        ("preset_flat", 0x31),
        ("preset_zero_g", 0x45),
        ("preset_anti_snore", 0x46),
        ("preset_memory_1", 0x2E),
        ("preset_memory_2", 0x2F),
    ):
        mock_bleak_client.write_gatt_char.reset_mock()
        await _press(hass, key)
        assert _writes(mock_bleak_client) == [command(code)], key

    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    mock_bleak_client.write_gatt_char.reset_mock()
    with patch("asyncio.sleep", new=AsyncMock()):
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.program_memory(2))
    assert _writes(mock_bleak_client) == [command(0x2C)] * lp_control.SAVE_REPEATS


async def test_massage_and_light_follow_the_user_choice(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    buttons = _keys(hass, entry, "button")
    for key, code in (
        ("massage_head_toggle", 0x32),
        ("massage_foot_toggle", 0x33),
        ("massage_head_up", 0x4C),
        ("massage_head_down", 0x4D),
        ("massage_foot_up", 0x4E),
        ("massage_foot_down", 0x4F),
        ("massage_all_off", 0x47),
        ("lp_control_massage_wave", 0x39),
        ("toggle_light", 0x3C),
    ):
        assert key in buttons, key
        mock_bleak_client.write_gatt_char.reset_mock()
        await _press(hass, key)
        assert _writes(mock_bleak_client) == [command(code)], key
    assert _keys(hass, entry, "light") == {"under_bed_lights_assumed"}


async def test_third_memory_uses_the_ha_actions_with_save_confirmation(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_preset_memory_3")
    target = {"device_id": registry.async_get(entity_id).device_id, "preset": 3}
    mock_bleak_client.write_gatt_char.reset_mock()
    await hass.services.async_call(const.DOMAIN, "goto_preset", target, blocking=True)
    assert _writes(mock_bleak_client) == [bytes.fromhex("6e0100309f")]
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(const.DOMAIN, "save_preset", target, blocking=True)
    assert not _writes(mock_bleak_client)
    with patch("asyncio.sleep", new=AsyncMock()):
        await hass.services.async_call(const.DOMAIN, "save_preset", {**target, "confirmed": True}, blocking=True)
    assert _writes(mock_bleak_client) == [bytes.fromhex("6e01002d9c")] * 30


async def test_without_massage_or_light_their_controls_are_absent(
    hass, mock_coordinator_connected, enable_custom_integrations
):
    entry = _entry(hass, **{const.CONF_HAS_MASSAGE: False, const.CONF_HAS_LIGHT: False})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    buttons = _keys(hass, entry, "button")
    assert not {key for key in buttons if "massage" in key or "light" in key}
    assert not _keys(hass, entry, "light")


async def test_reselecting_mlrm_keeps_the_entry_settings(hass, enable_custom_integrations):
    """An MlRM entry saved without a variant is the MlRM answer's route."""
    from tests.test_leggett_family_flow import entry_for, reconfigure

    entry = entry_for(
        hass,
        **{const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_WILINKE, const.CONF_MOTOR_PULSE_COUNT: 3},
    )
    result = await reconfigure(hass, entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"choice": "lp_app_mlrm"}
    )
    # Nothing changes, so Movement per tap is not reset to the route default.
    assert result["reason"] == "migration_unchanged"
    assert entry.data[const.CONF_MOTOR_PULSE_COUNT] == 3
