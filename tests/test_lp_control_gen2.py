"""LP Control's Gen2 pages: massage levels, wave speed, lock, sensor sensitivity and light."""

import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.codec.leggett_gen2 import LP_CONTROL_RESPONSE_UUID
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from scripts.wire_snapshot import FakeClock, virtual_time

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


async def test_version_timeout_keeps_late_stm_out_of_esp_diagnostics(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, monkeypatch,
):
    client = mock_bleak_client
    entry = await _setup(hass, 10010)
    registry = er.async_get(hass)
    entity = _entity_id(hass, "button", "leggett_gen2_refresh")
    registry.async_update_entity(entity, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    monkeypatch.setattr("custom_components.adjustable_bed.beds.leggett.gen2._INFO_REPLY_S", 0.02)

    async def refresh():
        return await _call(hass, client, "button", "press", {"entity_id": entity})

    def response_handler():
        return next(
            call.args[1] for call in reversed(client.start_notify.await_args_list)
            if call.args[0] == LP_CONTROL_RESPONSE_UUID
        )

    assert await refresh() == [b"STM VER"]
    late_stm = response_handler()
    late_stm(None, bytearray(b"0.3.2"))
    assert await refresh() == []
    assert _writes(client) == [b"GET STATE"]
    assert coordinator.controller.protocol_diagnostics["stm_version"] == ""
    assert coordinator.controller.protocol_diagnostics["esp_version"] == ""

    await coordinator.async_disconnect("idle_timeout", serialize_with_commands=True)

    async def reply(_uuid, data, **_kwargs):
        if data == b"STM VER":
            late_stm(None, bytearray(b"0.3.2"))
            response_handler()(None, bytearray(b"0.1.0"))
        elif data == b"ESP VER":
            response_handler()(None, bytearray(b"1.4"))

    client.write_gatt_char.side_effect = reply
    assert await refresh() == [b"STM VER", b"ESP VER"]
    assert coordinator.controller.protocol_diagnostics["stm_version"] == "0.1.0"
    assert coordinator.controller.protocol_diagnostics["esp_version"] == "1.4"


async def test_timed_move_releases_the_actuator_once(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    await _setup(hass, 5)
    cover = er.async_get(hass).async_get(_entity_id(hass, "cover", "back"))
    assert cover is not None and cover.device_id
    writes = await _call(
        hass,
        mock_bleak_client,
        const.DOMAIN,
        "timed_move",
        {"device_id": cover.device_id, "motor": "back", "direction": "up", "duration_ms": 250},
    )
    assert writes[-1] == b"M ::0"
    assert set(writes[:-1]) == {b"M :0:"}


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
    back = _entity_id(hass, "cover", "back")
    notify = next(
        call.args[1] for call in mock_bleak_client.start_notify.await_args_list
        if call.args[0] == const.LEGGETT_GEN2_READ_CHAR_UUID
    )
    locked = False

    async def receiver(_uuid, data, **_kwargs):
        nonlocal locked
        if data in (b"LOCK ON", b"LOCK OFF"):
            locked = data == b"LOCK ON"
        elif data == b"GET STATE":
            notify(None, bytearray(12) + bytearray([0x80 if locked else 0]))

    mock_bleak_client.write_gatt_char.side_effect = receiver
    await hass.services.async_call("switch", "turn_on", {"entity_id": lock}, blocking=True)
    assert _writes(mock_bleak_client)[-2:] == [b"LOCK ON", b"GET STATE"]
    assert hass.states.get(lock).state == "on"
    with pytest.raises(HomeAssistantError, match="Control lock"):
        await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    await hass.services.async_call("switch", "turn_off", {"entity_id": lock}, blocking=True)
    assert _writes(mock_bleak_client)[-2:] == [b"LOCK OFF", b"GET STATE"]
    assert hass.states.get(lock).state == "off"
    coordinator = hass.data[const.DOMAIN][er.async_get(hass).async_get(back).config_entry_id]
    with patch.object(coordinator.controller, "leased_hold_refreshes", return_value=1):
        await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    assert _writes(mock_bleak_client)[-2:] == [b"M :0:", b"M ::0"]


async def test_a_model_without_a_lock_has_no_lock_switch(
    hass, mock_coordinator_connected, enable_custom_integrations
):
    entry = await _setup(hass, 10027)
    assert "remote_control_lock" not in _keys(hass, entry, "switch")


async def test_unconfirmed_unlock_stays_unknown_and_blocks_movement(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, monkeypatch,
):
    monkeypatch.setattr("custom_components.adjustable_bed.beds.leggett.gen2._INFO_REPLY_S", 0.01)
    entry = await _setup(hass, 5)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    previous = coordinator.controller
    notify = next(
        call.args[1] for call in mock_bleak_client.start_notify.await_args_list
        if call.args[0] == const.LEGGETT_GEN2_READ_CHAR_UUID
    )
    notify(None, bytearray(12) + bytearray([0x80]))
    lock = _entity_id(hass, "switch", "remote_control_lock")
    back = _entity_id(hass, "cover", "back")
    with pytest.raises(HomeAssistantError, match="did not report"):
        await hass.services.async_call("switch", "turn_off", {"entity_id": lock}, blocking=True)
    assert hass.states.get(lock).state == "unknown"
    with pytest.raises(HomeAssistantError, match="Wait for the bed"):
        await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    assert _writes(mock_bleak_client)[-2:] == [b"LOCK OFF", b"GET STATE"]

    await coordinator.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done()
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(HomeAssistantError, match="Wait for the bed"):
        await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    assert coordinator.controller is not previous
    assert _writes(mock_bleak_client) == [b"GET STATE"]
    assert hass.states.get(lock).state == "unknown"

    notify(None, bytearray(13))
    await hass.async_block_till_done()
    assert hass.states.get(lock).state == "unknown"

    fresh = [
        call.args[1] for call in mock_bleak_client.start_notify.await_args_list
        if call.args[0] == const.LEGGETT_GEN2_READ_CHAR_UUID
    ][-1]
    fresh(None, bytearray(13))
    await hass.async_block_till_done()
    assert hass.states.get(lock).state == "off"
    with patch.object(coordinator.controller, "leased_hold_refreshes", return_value=1):
        await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    assert _writes(mock_bleak_client)[-2:] == [b"M :0:", b"M ::0"]


@pytest.mark.parametrize(
    ("product_id", "options", "option", "frame"),
    [
        (10, ["high", "medium_high", "medium", "medium_low", "low", "off"], "off", b"LPSENS 0:3"),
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


async def test_single_colour_light_keeps_its_model_specific_brightness_control(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    await _setup(hass, 10019)
    light = _entity_id(hass, "light", "under_bed_lights")
    state = hass.states.get(light)
    assert state.state == "unknown"
    assert state.attributes["supported_color_modes"] == ["onoff"]
    level = _entity_id(hass, "number", "light_level")
    assert await _call(
        hass, mock_bleak_client, "number", "set_value", {"entity_id": level, "value": 64}
    ) == [b"RGBSET 0:FFFFFF40"]
    assert hass.states.get(light).state == "on"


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


async def test_gen2_movement_and_frame_sensor_reports_reach_home_assistant(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = await _setup(hass, 12)
    callback = next(
        call.args[1] for call in mock_bleak_client.start_notify.await_args_list
        if call.args[0] == const.LEGGETT_GEN2_READ_CHAR_UUID
    )
    callback(None, bytearray.fromhex("2140c0c2000001ff800080200300c2"))
    await hass.async_block_till_done()
    moving = _entity_id(hass, "binary_sensor", "leggett_gen2_moving")
    assert hass.states.get(moving).state == "on"
    assert hass.states.get(moving).attributes["leggett_gen2_moving_to_memory"] is True
    assert hass.states.get(moving).attributes["leggett_gen2_memory_target"] == 2
    sense = _entity_id(hass, "select", "controller_select_leggett_gen2_lp_sense")
    assert hass.states.get(sense).state == "medium_low"
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    await coordinator.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done()
    assert hass.states.get(moving).state == "unknown"
    assert hass.states.get(moving).attributes.get("leggett_gen2_memory_target") is None


@pytest.mark.parametrize("replacement", ["reverse", "stop", "link"])
async def test_gen2_settles_slow_write_and_releases_only_the_starting_link(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, replacement,
):
    entry = await _setup(hass, 7)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    controller = coordinator.controller
    back = _entity_id(hass, "cover", "back")
    stop = _entity_id(hass, "button", "stop")
    entered = asyncio.Event()
    unblock = asyncio.Event()
    frames = []

    async def slow(_char, frame, **_kwargs):
        frames.append(frame)
        if frame == b"M :0:":
            entered.set()
            await unblock.wait()

    mock_bleak_client.write_gatt_char.side_effect = slow
    with patch.object(controller, "leased_hold_refreshes", return_value=1):
        move = asyncio.create_task(
            hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
        )
        await entered.wait()
        if replacement == "link":
            # The old write returns after HA has already attached a new GATT client.
            mock_bleak_client.is_connected = False
            new_client = AsyncMock()
            new_client.is_connected = True
            original = coordinator.client
            with patch.object(type(coordinator), "client", new_callable=lambda: property(lambda _: new_client)):
                unblock.set()
                result, = await asyncio.gather(move, return_exceptions=True)
                assert isinstance(result, Exception)
                new_client.write_gatt_char.assert_not_awaited()
            assert coordinator.client is original
            assert frames == [b"M :0:"]
            return
        domain, action, entity = (
            ("cover", "close_cover", back) if replacement == "reverse" else ("button", "press", stop)
        )
        next_command = asyncio.create_task(
            hass.services.async_call(domain, action, {"entity_id": entity}, blocking=True)
        )
        await asyncio.sleep(0)
        assert frames == [b"M :0:"]
        unblock.set()
        await asyncio.gather(move, next_command)
    assert frames == (
        [b"M :0:", b"M ::0", b"M 0::", b"M ::0"] if replacement == "reverse"
        else [b"M :0:", b"M ::0", b"STOP"]
    )


async def test_saved_position_tap_and_held_activation_use_distinct_paths(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
):
    await _setup(hass, 5)
    button = _entity_id(hass, "button", "preset_memory_2")
    target = {"device_id": er.async_get(hass).async_get(button).device_id, "preset": 2}
    clock = FakeClock()
    written_at = []

    async def record(_uuid, frame, **_kwargs):
        if frame == b"MEM 2":
            written_at.append(clock.now)

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_time(clock):
        started = clock.now
        assert await _call(hass, mock_bleak_client, const.DOMAIN, "goto_preset", target) == [b"MEM 2"]
        assert written_at == [started]
        assert await _call(
            hass, mock_bleak_client, const.DOMAIN, "goto_preset", {**target, "duration": 0.4}
        ) == []
        started = clock.now
        assert await _call(
            hass, mock_bleak_client, const.DOMAIN, "goto_preset", {**target, "duration": 0.5}
        ) == [b"MEM 2"]
        assert written_at[-1] - started == pytest.approx(0.5)


@pytest.mark.parametrize("product_id", [10014, 10017])
async def test_retired_flat_keeps_a_customized_registry_row(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, product_id,
):
    entry = await _setup(hass, 5)
    registry = er.async_get(hass)
    original = registry.async_update_entity(
        _entity_id(hass, "button", "preset_flat"), new_entity_id="button.bedroom_flat", name="Bedroom Flat",
    )
    with patch(
        "custom_components.adjustable_bed.beds.leggett.gen2.compute_product_id", return_value=product_id,
    ):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
    row = registry.async_get(original.entity_id)
    assert row is not None and row.id == original.id and row.name == "Bedroom Flat"
    assert hass.states.get(row.entity_id).state == "unavailable"
    mock_bleak_client.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": row.entity_id}, blocking=True)
    assert not _writes(mock_bleak_client)
