"""Tests for Solace bed controller."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.adjustable_bed.beds.base import controller_as
from custom_components.adjustable_bed.beds.family_actions import YogaPresetActions
from custom_components.adjustable_bed.beds.solace.controller import (
    SolaceCommands,
    SolaceController,
    SolaceProfile,
    build_solace_alarm_command,
    build_solace_clock_command,
    resolve_solace_profile,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_SOLACE,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    SOLACE_CHAR_UUID,
    SOLACE_VARIANT_HOMEKOBO,
    SOLACE_VARIANT_MOTION_FLEX,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.profiles.ff_frame import SOLACE_PROFILES
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.state_helpers import published, state_writer


@pytest.fixture
def mock_solace_config_entry_data() -> dict:
    """Return mock config entry data for Solace bed."""
    return {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
        CONF_NAME: "Solace Test Bed",
        CONF_BED_TYPE: BED_TYPE_SOLACE,
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_PREFERRED_ADAPTER: "auto",
    }


@pytest.fixture
def mock_solace_config_entry(
    hass: HomeAssistant, mock_solace_config_entry_data: dict
) -> MockConfigEntry:
    """Return a mock config entry for Solace bed."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Solace Test Bed",
        data=mock_solace_config_entry_data,
        unique_id="AA:BB:CC:DD:EE:FF",
        entry_id="solace_test_entry",
    )
    entry.add_to_hass(hass)
    return entry


class TestSolaceController:
    """Test Solace controller."""

    async def test_write_command_not_connected(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test writing command when not connected raises error."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        mock_bleak_client.is_connected = False

        with pytest.raises(ConnectionError):
            await coordinator.controller.write_command(SolaceCommands.MOTOR_STOP)


@pytest.mark.parametrize(
    ("variant", "name", "has_audio"),
    [("auto", "SealyMF", True), (SOLACE_VARIANT_MOTION_FLEX, "Room QMS", True),
     (SOLACE_VARIANT_MOTION_FLEX, "QMS2", False), (SOLACE_VARIANT_MOTION_FLEX, "QMS4", True)],
)
async def test_sealy_motionflex_controls_use_the_setup_profile(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, enable_custom_integrations, monkeypatch, variant, name, has_audio,
):
    # This test injects its own reports. Startup reads have separate coverage.
    monkeypatch.setattr(SolaceController, "_async_query_preset_states", AsyncMock())
    mock_async_ble_device_from_address.return_value.name = name
    hass.config_entries.async_update_entry(
        mock_solace_config_entry,
        data={
            **mock_solace_config_entry.data,
            CONF_PROTOCOL_VARIANT: variant, CONF_BLE_DEVICE_NAME: name,
        },
    )
    assert await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)

    def entity(platform, key):
        entity_id = registry.async_get_entity_id(platform, DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}")
        assert entity_id is not None
        return entity_id

    def receive(frame):
        mock_bleak_client.start_notify.await_args.args[1](SOLACE_CHAR_UUID, bytearray.fromhex(frame))

    bedtime = entity("button", "preset_relaxing_bedtime")
    preview = entity("button", "solace_alarm_preview_5")
    assert {hass.states.get(item).state for item in (bedtime, preview)} == {"unavailable"}
    receive("FFFFFFFF0100030B" + ("01" if has_audio else "00"))
    await hass.async_block_till_done()
    assert all((hass.states.get(item).state != "unavailable") == has_audio for item in (bedtime, preview))

    massage = {
        "massage_head_up": "ffffffff0500000010d6cc",
        "massage_head_down": "ffffffff0500000011170c",
        "massage_foot_up": "ffffffff0500000012570d",
        "massage_foot_down": "ffffffff050000001396cd",
        "massage_wave_frequency_up": "ffffffff0500000014d70f",
        "massage_wave_frequency_down": "ffffffff050000001516cf",
    }
    if has_audio:
        massage.update({
            "preset_relaxing_bedtime": "ffffffff050000006a572f",
            "solace_alarm_preview_5": "ffffffff0100130b85a004",
        })
    for button, expected in massage.items():
        await hass.services.async_call(
            "button", "press", {"entity_id": entity("button", button)}, blocking=True,
        )
        assert mock_bleak_client.write_gatt_char.await_args.args[1].hex() == expected

    receive("FFFFFFFF05000002225679")
    await hass.async_block_till_done()
    foot = entity("sensor", "solace_foot_massage_level")
    assert hass.states.get(foot).state == "2"
    timer = entity("select", "massage_timer")
    for expected, option in (
        ("ffffffff050000001656ce", "10 min"),
        ("ffffffff0500000017970e", "20 min"),
        ("ffffffff0500000018d70a", "30 min"),
        ("ffffffff050000001cd6c9", "30 min"),
    ):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": timer, "option": option}, blocking=True,
        )
        assert mock_bleak_client.write_gatt_char.await_args.args[1].hex() == expected
    assert hass.states.get(timer).state == "Off"
    assert hass.states.get(foot).state == "0"

    receive("FFFFFFFF05000100")
    light_timer = entity("select", "light_timer")
    for selected in ("10 min", "Off"):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": light_timer, "option": "10 min"}, blocking=True,
        )
        assert mock_bleak_client.write_gatt_char.await_args.args[1].hex() == "ffffffff050000001916ca"
        assert hass.states.get(light_timer).state == selected

    level = entity("number", "light_level")
    for platform, action, target, data in (
        ("select", "select_option", light_timer, {"option": "Off"}),
        ("number", "set_value", level, {"value": 0}),
    ):
        await hass.services.async_call(
            "number", "set_value", {"entity_id": level, "value": 5}, blocking=True,
        )
        assert float(hass.states.get(level).state) == 5
        await hass.services.async_call(
            "select", "select_option", {"entity_id": light_timer, "option": "8 hours"}, blocking=True,
        )
        await hass.services.async_call(platform, action, {"entity_id": target, **data}, blocking=True)
        assert mock_bleak_client.write_gatt_char.await_args.args[1].hex() == "ffffffff050000002396d9"
        assert float(hass.states.get(level).state) == 0
        assert hass.states.get(light_timer).state == "Off"

    save = entity("button", "program_memory_1")
    assert hass.states.get(save).attributes["requires_confirmation"] is True
    assert registry.async_get(save).translation_key == "solace_program_memory_1"
    with pytest.raises(ServiceValidationError, match="Confirm"):
        await hass.services.async_call("button", "press", {"entity_id": save}, blocking=True)
    receive("FFFFFFFF050000AF0A2AF7")
    await hass.services.async_call(
        DOMAIN, "press_confirmed", {"entity_id": save, "confirmed": True}, blocking=True,
    )
    assert any(
        call.args[1].hex() == "ffffffff050000a00a2f07"
        for call in mock_bleak_client.write_gatt_char.await_args_list
    )
    receive("FFFFFFFF050000AF0A2AF7")
    with pytest.raises(ServiceValidationError, match="Save this memory"):
        await hass.services.async_call(
            "button", "press", {"entity_id": entity("button", "preset_memory_1")}, blocking=True,
        )

    alarm = entity("binary_sensor", "solace_alarm_enabled")
    controller = entry_runtime(hass, mock_solace_config_entry.entry_id).controller
    assert controller.alarm_capability.massage == ("QMS2" not in name)
    device = registry.async_get(alarm).device_id
    assert device is not None
    with patch(
        "custom_components.adjustable_bed.beds.solace.controller.dt_util.now",
        return_value=datetime(2026, 1, 5, 0, 0),
    ):
        await hass.services.async_call(DOMAIN, "sync_clock", {"device_id": device}, blocking=True)
    assert mock_bleak_client.write_gatt_char.await_args.args[1].hex() == "ffffffff01000111000000012601053c04"


@pytest.mark.parametrize(
    ("key", "frame"),
    [("massage_timer", SolaceCommands.MASSAGE_TIMER_10_MIN),
     ("light_timer", SolaceCommands.LIGHT_TIMER_10_MIN)],
)
async def test_motionflex_timer_restarts_expired_duration(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, enable_custom_integrations, key, frame,
):
    mock_async_ble_device_from_address.return_value.name = "SealyMF"
    assert await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, mock_solace_config_entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id("select", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}")
    data = {"entity_id": entity, "option": "10 min"}
    await hass.services.async_call("select", "select_option", data, blocking=True)
    await coordinator.async_disconnect(serialize_with_commands=True)
    await hass.async_block_till_done()
    mock_bleak_client.write_gatt_char.reset_mock()

    async_fire_time_changed(hass, datetime.now(UTC) + timedelta(minutes=11))
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "Off"
    mock_bleak_client.write_gatt_char.assert_not_awaited()

    await hass.services.async_call("select", "select_option", data, blocking=True)
    assert mock_bleak_client.write_gatt_char.await_args.args[1] == frame
    assert hass.states.get(entity).state == "10 min"


async def test_motionflex_timer_replacement_and_unload_cancel_expiry(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, enable_custom_integrations,
):
    from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES

    mock_async_ble_device_from_address.return_value.name = "SealyMF"
    entry_id = mock_solace_config_entry.entry_id
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    entity = er.async_get(hass).async_get_entity_id(
        "select", DOMAIN, "AA:BB:CC:DD:EE:FF_massage_timer",
    )
    assert entity is not None
    for option in ("10 min", "20 min"):
        await hass.services.async_call(
            "select", "select_option", {"entity_id": entity, "option": option}, blocking=True,
        )
    await hass.async_block_till_done()
    mock_bleak_client.write_gatt_char.reset_mock()
    async_fire_time_changed(hass, datetime.now(UTC) + timedelta(minutes=11))
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "20 min"
    mock_bleak_client.write_gatt_char.assert_not_awaited()

    assert await hass.config_entries.async_unload(entry_id)
    before = coordinator.controller_state.get(MASSAGE_TIMER_MINUTES)
    async_fire_time_changed(hass, datetime.now(UTC) + timedelta(minutes=21))
    await hass.async_block_till_done()
    assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == before


@pytest.mark.parametrize(
    ("key", "query", "mark", "clear", "stop"),
    [
        ("program_memory_1", "ffffffff03002800039f09", "ffffffff0306000a", "ffffffff050000af0a2af7", False),
        ("solace_program_tv", "ffffffff03001800039f06", "ffffffff03060005", "ffffffff0500005f052ef3", False),
        ("program_memory_1", "ffffffff03002800039f09", "ffffffff0306000a", "ffffffff050000af0a2af7", True),
    ],
)
async def test_motionflex_confirmed_save_resolves_reconnected_slot(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, enable_custom_integrations, key, query, mark, clear, stop,
):
    mock_async_ble_device_from_address.return_value.name = "SealyMF"
    await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, mock_solace_config_entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id("button", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}")
    assert hass.states.get(entity).attributes["confirmation_key"] == "solace_confirm_save_or_clear"
    await coordinator.async_disconnect(serialize_with_commands=True)
    assert not coordinator.is_connected
    mock_bleak_client.write_gatt_char.reset_mock()
    query_sent = asyncio.Event()

    async def receiver(_, frame, **kwargs):
        if frame.hex() == query:
            callback = mock_bleak_client.start_notify.await_args.args[1]
            callback(SOLACE_CHAR_UUID, bytearray.fromhex(mark))
            query_sent.set()

    mock_bleak_client.write_gatt_char.side_effect = receiver
    task = asyncio.create_task(hass.services.async_call(
        DOMAIN, "press_confirmed", {"entity_id": entity, "confirmed": True}, blocking=True,
    ))
    if stop:
        await asyncio.wait_for(query_sent.wait(), 1)
        stop_id = registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:FF_stop")
        await hass.services.async_call("button", "press", {"entity_id": stop_id}, blocking=True)
        await asyncio.gather(task, return_exceptions=True)
        frames = [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list]
        assert frames == [query, "ffffffff0500000000d700"]
    else:
        await task
        frames = [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list]
        assert frames[:2] == [query, clear]


async def test_motionflex_silent_saved_position_query_requires_explicit_save(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, enable_custom_integrations,
):
    mock_async_ble_device_from_address.return_value.name = "SealyMF"
    registry = er.async_get(hass)
    explicit = registry.async_get_or_create(
        "button", DOMAIN, "AA:BB:CC:DD:EE:FF_solace_save_memory_1",
        config_entry=mock_solace_config_entry, disabled_by=None,
    ).entity_id
    assert await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
    await hass.async_block_till_done()
    toggle = registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:FF_program_memory_1")
    with pytest.raises(ServiceValidationError, match="has not reported whether"):
        await hass.services.async_call(
            DOMAIN, "press_confirmed", {"entity_id": toggle, "confirmed": True}, blocking=True,
        )
    packets = [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list]
    assert "ffffffff03002800039f09" in packets
    assert "ffffffff050000a00a2f07" not in packets
    assert "ffffffff050000af0a2af7" not in packets
    coordinator = entry_runtime(hass, mock_solace_config_entry.entry_id)
    assert coordinator.controller_state.get("solace_memory_1_selected") is None
    callback = mock_bleak_client.start_notify.await_args.args[1]
    callback(SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0306000A"))
    assert not any(call.args[1][4] == 5 for call in mock_bleak_client.write_gatt_char.await_args_list)
    with pytest.raises(ServiceValidationError, match="Confirm saving"):
        await hass.services.async_call("button", "press", {"entity_id": explicit}, blocking=True)
    await hass.services.async_call(
        DOMAIN, "press_confirmed", {"entity_id": explicit, "confirmed": True}, blocking=True,
    )
    assert [
        call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list if call.args[1][4] == 5
    ] == ["ffffffff050000a00a2f07"]
    assert coordinator.controller_state.get("solace_memory_1_selected") is None

    registry.async_update_entity(toggle, disabled_by=er.RegistryEntryDisabler.USER)
    await hass.async_block_till_done()
    assert hass.states.get(toggle) is None
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="All selected buttons must be available"):
        await hass.services.async_call(
            DOMAIN, "press_confirmed", {"entity_id": [toggle, explicit], "confirmed": True},
            blocking=True,
        )
    assert not any(call.args[1][4] == 5 for call in mock_bleak_client.write_gatt_char.await_args_list)


async def test_motionflex_reconnect_cannot_turn_released_save_button_into_clear(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, enable_custom_integrations,
):
    device = mock_async_ble_device_from_address.return_value
    device.name = "QMS2"
    assert await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, mock_solace_config_entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    registry = er.async_get(hass)
    entity = registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:FF_program_memory_1")
    assert not hass.states.get(entity).attributes.get("requires_confirmation")
    await coordinator.async_disconnect(serialize_with_commands=True)
    device.name = "SealyMF"

    async def mark_saved(char, notify):
        notify(char, bytearray.fromhex("FFFFFFFF0306000A"))

    mock_bleak_client.start_notify.side_effect = mark_saved
    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="Confirm"):
        await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)

    writes = [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list]
    assert SolaceCommands.PROGRAM_MEMORY_1 not in writes
    assert SolaceCommands.PROGRAM_MEMORY_1_SELECTED not in writes


async def test_motionflex_qms2_alarm_requires_report_on_the_writing_link(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, mock_establish_connection, enable_custom_integrations, monkeypatch,
):
    mock_async_ble_device_from_address.return_value.name = "QMS2"
    hass.config_entries.async_update_entry(
        mock_solace_config_entry,
        data={
            **mock_solace_config_entry.data,
            CONF_PROTOCOL_VARIANT: SOLACE_VARIANT_MOTION_FLEX, CONF_BLE_DEVICE_NAME: "QMS2",
        },
    )
    registry = er.async_get(hass)
    button = registry.async_get_or_create(
        "button", DOMAIN, "AA:BB:CC:DD:EE:FF_solace_reapply_alarm",
        config_entry=mock_solace_config_entry, disabled_by=None,
    ).entity_id
    await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, mock_solace_config_entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    entity = registry.async_get_entity_id("binary_sensor", DOMAIN, "AA:BB:CC:DD:EE:FF_solace_alarm_enabled")
    device = registry.async_get(entity).device_id
    request = {"device_id": device, "enabled": True, "time": "06:05", "sound": "none"}
    monkeypatch.setattr("custom_components.adjustable_bed.beds.solace.controller._ALARM_ACK_TIMEOUT", 0.15)

    def receive(frame):
        callback = mock_bleak_client.start_notify.await_args.args[1]
        callback(SOLACE_CHAR_UUID, bytearray.fromhex(frame))

    receive("FFFFFFFF010004130F0600000000040100")
    assert hass.states.get(entity).attributes["solace_alarm_mode"] == "zero_g_left"
    assert hass.states.get(button).state != "unavailable"
    # An unrecognised mode must not look like a promise of no movement.
    receive("FFFFFFFF010004130F0600000000070100")
    assert hass.states.get(entity).attributes.get("solace_alarm_mode") is None
    assert hass.states.get(button).state == "unavailable"
    receive("FFFFFFFF010004130F2561000000030100")
    assert hass.states.get(entity).attributes.get("solace_alarm_time") is None
    assert hass.states.get(button).state == "unavailable"

    receive("FFFFFFFF010004130F0600000000030100")
    assert hass.states.get(entity).attributes["solace_alarm_mode"] == "no_action"
    assert hass.states.get(button).state != "unavailable"
    await coordinator.async_disconnect(serialize_with_commands=True)
    mock_async_ble_device_from_address.return_value.name = mock_solace_config_entry.data[CONF_ADDRESS]
    assert hass.states.get(button).state == "unavailable"
    mock_establish_connection.reset_mock()
    await hass.services.async_call(
        DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True,
    )
    mock_establish_connection.assert_not_awaited()

    mock_bleak_client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="preserve its massage"):
        await hass.services.async_call(DOMAIN, "set_alarm", request, blocking=True)
    assert not any(call.args[1][6:8] == b"\x02\x13" for call in mock_bleak_client.write_gatt_char.await_args_list)
    assert coordinator.ble_device_name == "QMS2"

    await coordinator.async_ensure_connected()
    receive("FFFFFFFF010004130F0600000000030100")

    massage = []

    async def reply(_, frame, **kwargs):
        if frame[6:8] == b"\x02\x13":
            massage.append(frame[15])
            receive("FFFFFFFF01000413")

    mock_bleak_client.write_gatt_char.side_effect = reply
    await hass.services.async_call(DOMAIN, "set_alarm", request, blocking=True)
    assert hass.states.get(entity).state == "unknown"
    await hass.services.async_call(
        DOMAIN, "set_alarm", {**request, "time": "06:10"}, blocking=True,
    )
    assert hass.states.get(entity).state == "unknown"
    assert massage == [1, 1]
    receive("FFFFFFFF0100030B00")
    await hass.services.async_call(DOMAIN, "set_alarm", request, blocking=True)
    assert massage == [1, 1, 0]

    controller = coordinator.controller
    assert controller is not None
    queued = asyncio.Event()
    write = controller._write_gatt_with_retry

    async def signal_write(char, frame, **kwargs):
        if frame[6:8] == b"\x02\x13":
            queued.set()
        await write(char, frame, **kwargs)

    monkeypatch.setattr(controller, "_write_gatt_with_retry", signal_write)
    async with controller.ble_lock:
        task = asyncio.create_task(hass.services.async_call(DOMAIN, "set_alarm", request, blocking=True))
        await asyncio.wait_for(queued.wait(), 1)
        receive("FFFFFFFF010004130F0600000000030100")
    with pytest.raises(ServiceValidationError, match="preserve its massage"):
        await task
    assert massage == [1, 1, 0]


async def test_sealy_motionflex_alarm_ack_is_not_an_applied_schedule(
    hass, mock_solace_config_entry, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_bleak_client, enable_custom_integrations, monkeypatch,
):
    mock_async_ble_device_from_address.return_value.name = "SealyMF"
    assert await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, "AA:BB:CC:DD:EE:FF_solace_alarm_enabled")
    assert entity_id is not None
    device = registry.async_get(entity_id).device_id

    def receive(frame):
        callback = mock_bleak_client.start_notify.await_args.args[1]
        callback(SOLACE_CHAR_UUID, bytearray.fromhex(frame))

    previous_report = "FFFFFFFF010004131F0105008A01040115"
    receive(previous_report)
    assert hass.states.get(entity_id).attributes["solace_alarm_time"] == "01:05"

    async def reply(_, frame, **kwargs):
        if frame[4:8] == bytes.fromhex("01000213"):
            receive("FFFFFFFF01000413")

    mock_bleak_client.write_gatt_char.side_effect = reply
    request = {
        "device_id": device, "enabled": True, "time": "06:05", "wake_action": "memory_1",
        "sound": "music_5",
    }
    await hass.services.async_call(DOMAIN, "set_alarm", request, blocking=True)
    assert mock_bleak_client.write_gatt_char.await_args.args[1].hex() == "ffffffff010002130106050000000200153504"
    assert hass.states.get(entity_id).state == "unknown"

    receive("FFFFFFFF010004131F0605000000020015")
    assert hass.states.get(entity_id).state == "on"
    assert hass.states.get(entity_id).attributes["solace_alarm_time"] == "06:05"
    # Home's unset state wins even when the same callback also acknowledges a save.
    receive("FFFFFFFF0100030B01" + previous_report)
    assert hass.states.get(entity_id).state == "off"
    assert hass.states.get(entity_id).attributes.get("solace_alarm_time") is None

    old_callback = mock_bleak_client.start_notify.await_args.args[1]
    controller = entry_runtime(hass, mock_solace_config_entry.entry_id).controller
    await controller.stop_notify()
    await controller.start_notify()
    old_callback(SOLACE_CHAR_UUID, bytearray.fromhex(previous_report))
    assert hass.states.get(entity_id).state == "off"

    monkeypatch.setattr("custom_components.adjustable_bed.beds.solace.controller._ALARM_ACK_TIMEOUT", 0.01)
    mock_bleak_client.write_gatt_char.side_effect = None
    receive("FFFFFFFF0100030B01")
    with pytest.raises(ServiceValidationError, match="did not acknowledge"):
        await hass.services.async_call(DOMAIN, "set_alarm", request, blocking=True)
    assert hass.states.get(entity_id).state == "unknown"
    with pytest.raises(ServiceValidationError, match="valid alarm schedule"):
        await controller.reapply_motion_flex_alarm()


class TestSolaceProfiles:
    """Test evidence-backed device-name routing and capability isolation."""

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("QMS-IQ-123", SOLACE_PROFILES["home_k1"]),
            ("QMS-NQ", SOLACE_PROFILES["home_k1"]),
            ("QMS-JQ-D", SOLACE_PROFILES["home_k2"]),
            ("QMS4", SOLACE_PROFILES["home_k2"]),
            ("QMS4-QMS3", SOLACE_PROFILES["home_k2"]),
            ("QMS-IQ-QMS4", SOLACE_PROFILES["home_k1"]),
            ("QMS2", SOLACE_PROFILES["common"]),
            ("QMS-MQ-123", SOLACE_PROFILES["common"]),
            ("SealyMF Base", SOLACE_PROFILES["motion_flex"]),
            ("My QMS2", SOLACE_PROFILES["common"]),
            ("S4-Y-192-461000AD", SOLACE_PROFILES["legacy_s4_y"]),
            ("S3-Y-192-461000AD", SOLACE_PROFILES["unverified"]),
            ("Other-QMS2", SOLACE_PROFILES["unverified"]),
            ("Other-SealyMF", SOLACE_PROFILES["unverified"]),
            ("Solace Smart Bed", SOLACE_PROFILES["unverified"]),
        ],
    )

    def test_profile_resolution(self, name: str, expected: SolaceProfile) -> None:
        assert resolve_solace_profile(name) is expected

    @pytest.mark.parametrize(
        ("name", "motor_keys", "massage", "lights", "timer"),
        [
            ("QMS-IQ", {"back", "legs", "head", "hip"}, True, False, True),
            ("QMS4", {"back", "legs", "head", "lumbar"}, True, False, True),
            ("QMS2", {"back", "legs"}, False, False, True),
            ("SealyMF", {"back", "legs"}, True, True, True),
            (
                "S4-Y-192-461000AD",
                {"back", "legs", "bed_height", "tilt"},
                False,
                False,
                False,
            ),
            ("Solace Smart Bed", {"back", "legs"}, False, False, False),
        ],
    )

    def test_profile_capabilities(
        self,
        name: str,
        motor_keys: set[str],
        massage: bool,
        lights: bool,
        timer: bool,
    ) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = name
        controller = SolaceController(coordinator)

        assert {spec.key for spec in controller.motor_control_specs} == motor_keys
        assert controller.supports_massage is massage
        assert controller.supports_lights is lights
        assert controller.supports_light_level_control is lights
        assert controller.supports_light_timer is timer
        assert controller.memory_slot_count == (0 if name == "Solace Smart Bed" else 2)
        assert controller.supports_preset_flat is (name != "Solace Smart Bed")
        assert controller.supports_preset_tv is (name != "Solace Smart Bed")
        assert controller.supports_memory_presets is (name != "Solace Smart Bed")

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("QMS-IQ", "q1"),
            ("QMS-JQ-D", "q1"),
            ("QMS-JQ-D-QMS3", "q2"),
            ("QMS-JQ-D-QMS2", "q2"),
            ("QMS2", "q2"),
            ("SealyMF", "q2"),
            ("S4-Y-192-461000AD", None),
            ("Solace Smart Bed", None),
        ],
    )

    def test_query_family(self, name: str, expected: str | None) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = name

        assert SolaceController(coordinator)._query_family == expected

    async def test_offline_profile_uses_persisted_observed_name(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry_data: dict,
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Renamed bedroom bed",
            data={
                **mock_solace_config_entry_data,
                CONF_NAME: "Renamed bedroom bed",
                CONF_BLE_DEVICE_NAME: "SealyMF Base",
            },
            unique_id="AA:BB:CC:DD:EE:11",
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)

        await coordinator.async_prime_offline_controller()

        assert isinstance(coordinator.capability_controller, SolaceController)
        assert coordinator.capability_controller.profile is SOLACE_PROFILES["motion_flex"]

    async def test_observed_name_is_persisted_for_offline_routing(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
    ) -> None:
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        hass.data.setdefault(DOMAIN, {})[mock_solace_config_entry.entry_id] = coordinator

        coordinator._record_observed_ble_device_name("SealyMF Base")

        assert mock_solace_config_entry.data[CONF_BLE_DEVICE_NAME] == "SealyMF Base"
        assert coordinator.consume_internal_entry_update(mock_solace_config_entry) is True

    async def test_unknown_profile_keeps_existing_light_level_entity(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
    ) -> None:
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        registry = er.async_get(hass)
        stale = registry.async_get_or_create(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:FF_light_level",
            config_entry=mock_solace_config_entry,
        )

        assert coordinator.capability_controller is None

        _number_entities_for(hass, coordinator)

        assert registry.async_get(stale.entity_id) is not None

    def test_motionflex_variable_frame_vectors(self) -> None:
        assert build_solace_clock_command(datetime(2023, 12, 31, 23, 59, 58)).hex() == (
            "ffffffff01000111235958072312315005"
        )
        assert build_solace_alarm_command(
            enabled=False,
            hour=0,
            minute=0,
            weekdays=(),
            mode="no_action",
            massage=False,
            sound="none",
        ).hex() == "ffffffff01000213a10000000000030000b604"

    def test_alarm_weekday_mask_ignores_duplicate_days(self) -> None:
        command = build_solace_alarm_command(
            enabled=True,
            hour=6,
            minute=30,
            weekdays=(1, 1, 2),
            mode="zero_g",
            massage=False,
            sound="alarm",
        )

        assert command[12] == (1 << 1) | (1 << 2)

    async def test_motionflex_startup_syncs_clock_before_queries(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "SealyMF Base"
        controller = SolaceController(coordinator)
        coordinator.controller = controller
        controller.write_command = AsyncMock()

        async def execute_query(query_fn, **kwargs):
            return await query_fn(controller)

        coordinator.async_execute_controller_query = AsyncMock(side_effect=execute_query)
        now = datetime(2023, 12, 31, 23, 59, 58)
        with (
            patch("custom_components.adjustable_bed.beds.solace.controller.dt_util.now", return_value=now),
            patch(
                "custom_components.adjustable_bed.beds.solace.controller.asyncio.sleep",
                new_callable=AsyncMock,
            ),
        ):
            await controller._async_query_preset_states("q2")

        assert [call.args[0] for call in controller.write_command.await_args_list] == [
            build_solace_clock_command(now),
            *SolaceCommands.QUERY_Q2,
            SolaceCommands.LIGHT_STATUS_QUERY,
            SolaceCommands.AUDIO_VOLUME_QUERY,
        ]

    async def test_stale_startup_query_does_not_write_to_replacement_controller(
        self,
    ) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "QMS-IQ"
        controller = SolaceController(coordinator)
        replacement = MagicMock()
        replacement.write_command = AsyncMock()
        coordinator.controller = controller

        async def execute_query(query_fn, **kwargs):
            coordinator.controller = replacement
            return await query_fn(replacement)

        coordinator.async_execute_controller_query = AsyncMock(side_effect=execute_query)
        with patch(
            "custom_components.adjustable_bed.beds.solace.controller.asyncio.sleep",
            new_callable=AsyncMock,
        ):
            await controller._async_query_preset_states("q1")

        replacement.write_command.assert_not_awaited()

    async def test_motionflex_audio_commands_match_artifact_vectors(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "SealyMF Base"
        controller = SolaceController(coordinator)
        controller._notification_token = object()
        controller._write_gatt_with_retry = AsyncMock()

        controller._parse_notification(bytes.fromhex("FFFFFFFF0100030B01"))
        await controller.solace_select_music(3)
        await controller.solace_set_audio_volume(4)

        assert [call.args[1].hex() for call in controller._write_gatt_with_retry.await_args_list] == [
            "ffffffff0100130b031e04",
            "ffffffff0100140b042004",
            # The bed reports its volume only when asked.
            "ffffffff0100150b001d04",
        ]

    async def test_motionflex_light_writes_publish_selected_level(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "SealyMF Base"
        coordinator.controller_state = {"solace_light_timer_deadline": 600.0}
        controller = SolaceController(coordinator)
        controller.write_command = AsyncMock()

        await controller.set_light_level(4)
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {
            "light_level": 4
        }

        coordinator.handle_controller_state_updates.reset_mock()
        await controller.lights_off()
        assert coordinator.handle_controller_state_updates.call_count == 1
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {
            "light_level": 0,
            "light_timer_option": "Off",
            "solace_light_timer_deadline": None,
        }

    def test_motionflex_notification_parser_tracks_audio_and_alarm(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "SealyMF Base"
        controller = SolaceController(coordinator)

        controller._parse_notification(bytes.fromhex("FF FF FF FF 01 00 15 0B 03 00 00"))
        assert coordinator.handle_controller_state_updates.call_count == 1
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {"solace_audio_volume": 3}

        # A non-decimal nibble aborts the app update. A decimal digit outside 1–5
        # is a receiver value with no corresponding HA volume setting.
        coordinator.handle_controller_state_updates.reset_mock()
        controller._parse_notification(bytes.fromhex("FF FF FF FF 01 00 15 0B AF 00 00"))
        coordinator.handle_controller_state_updates.assert_not_called()
        controller._parse_notification(bytes.fromhex("FF FF FF FF 01 00 15 0B A9 00 00"))
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {"solace_audio_volume": None}

        coordinator.handle_controller_state_updates.reset_mock()
        controller._parse_notification(bytes.fromhex("FF FF FF FF 05 00 01 FE 00 00 00"))
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {"light_level": None}

        coordinator.handle_controller_state_updates.reset_mock()
        controller._parse_notification(
            bytes.fromhex("FF FF FF FF 01 00 04 13 0F 06 45 00 8A 01 02 01 15")
        )
        assert coordinator.handle_controller_state_updates.call_count == 1
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {
                "solace_alarm_enabled": True,
                "solace_alarm_time": "06:45",
                "solace_alarm_weekdays": "1,3,7",
                "solace_alarm_mode": "memory_1",
                "solace_alarm_massage": True,
                "solace_alarm_sound": "none",
                "solace_audio_available": False,
            }

        for status, enabled, speaker in (
            ("1F", True, True), ("A1", False, True), ("AF", False, False),
        ):
            coordinator.handle_controller_state_updates.reset_mock()
            controller._parse_notification(
                bytes.fromhex(f"FF FF FF FF 01 00 04 13 {status} 06 45 00 8A 01 02 01 15")
            )
            seen = published(*coordinator.handle_controller_state_updates.call_args.args)
            assert (seen["solace_alarm_enabled"], seen["solace_audio_available"]) == (enabled, speaker)

    async def test_music_track_and_speaker_send_and_show_the_reported_level(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """The music panel's track picker, and the Speaker at the volume the bed reports."""
        del mock_coordinator_connected, enable_custom_integrations
        mock_async_ble_device_from_address.return_value.name = "SealyMF Base"
        hass.config_entries.async_update_entry(
            mock_solace_config_entry,
            data={
                **mock_solace_config_entry.data,
                CONF_CONNECTION_MODE: "release",
            },
        )

        await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
        await hass.async_block_till_done()
        mock_bleak_client.disconnect.reset_mock()

        registry = er.async_get(hass)
        track = registry.async_get_entity_id(
            "select", DOMAIN, "AA:BB:CC:DD:EE:FF_controller_select_solace_music_track"
        )
        speaker = registry.async_get_entity_id(
            "media_player", DOMAIN, "AA:BB:CC:DD:EE:FF_controller_media_player_speaker"
        )
        assert track is not None and speaker is not None
        assert hass.states.get(speaker).state == "unavailable"
        notify_callback = mock_bleak_client.start_notify.await_args.args[1]
        notify_callback(SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0100030B01"))
        await hass.async_block_till_done()
        await hass.services.async_call(
            "select", "select_option", {"entity_id": track, "option": "3"}, blocking=True
        )
        # Level 4 of 1-5, then the query the bed answers with its volume.
        await hass.services.async_call(
            "media_player", "volume_set", {"entity_id": speaker, "volume_level": 0.75}, blocking=True
        )
        writes = [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list]
        assert writes[-3:] == [
            "ffffffff0100130b031e04",
            "ffffffff0100140b042004",
            "ffffffff0100150b001d04",
        ]
        assert hass.states.get(track).state == "3"
        for level, frame in ((0.0, "ffffffff0100140b011d04"), (1.0, "ffffffff0100140b052104")):
            await hass.services.async_call(
                "media_player", "volume_set", {"entity_id": speaker, "volume_level": level}, blocking=True,
            )
            assert [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list[-2:]] == [
                frame, "ffffffff0100150b001d04",
            ]

        notify_callback = mock_bleak_client.start_notify.await_args.args[1]
        notify_callback(
            SOLACE_CHAR_UUID,
            bytearray.fromhex("FF FF FF FF 01 00 15 0B 05 00 00"),
        )
        await hass.async_block_till_done()
        assert hass.states.get(speaker).state == "on"
        assert hass.states.get(speaker).attributes["volume_level"] == 1.0
        # One of the bed's five levels, for the card's slider.
        assert hass.states.get(speaker).attributes["volume_step"] == 0.25

        notify_callback(
            SOLACE_CHAR_UUID,
            bytearray.fromhex("FF FF FF FF 01 00 04 13 0F 06 45 00 8A 01 02 01 15"),
        )
        alarm_entity_id = registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            "AA:BB:CC:DD:EE:FF_solace_alarm_enabled",
        )
        assert alarm_entity_id is not None
        alarm_state = hass.states.get(alarm_entity_id)
        assert alarm_state is not None
        assert alarm_state.state == "on"
        assert alarm_state.attributes["solace_alarm_time"] == "06:45"
        assert alarm_state.attributes["solace_alarm_weekdays"] == "1,3,7"
        assert alarm_state.attributes["solace_alarm_mode"] == "memory_1"
        assert alarm_state.attributes["solace_alarm_massage"] is True
        assert alarm_state.attributes["solace_alarm_sound"] == "none"

        # 0F: this bed has no speaker, so nothing of the music panel works.
        music = [track, speaker] + [
            registry.async_get_entity_id("button", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}")
            for key in ("solace_music_toggle", "solace_music_off")
        ]
        assert {hass.states.get(entity).state for entity in music} == {"unavailable"}
        notify_callback(
            SOLACE_CHAR_UUID,
            bytearray.fromhex("FF FF FF FF 01 00 04 13 1F 06 45 00 8A 01 02 01 15"),
        )
        assert "unavailable" not in {hass.states.get(entity).state for entity in music}

        notify_callback(
            SOLACE_CHAR_UUID,
            bytearray.fromhex("FF FF FF FF 05 00 01 07 00 00 00"),
        )
        light_entity_id = registry.async_get_entity_id(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:FF_light_level",
        )
        assert light_entity_id is not None
        light_state = hass.states.get(light_entity_id)
        assert light_state is not None
        assert light_state.state == "7.0"

    async def test_speaker_follows_a_reported_no_audio_bed(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """The speaker becomes available only after the bed reports audio."""
        from homeassistant.exceptions import HomeAssistantError

        from custom_components.adjustable_bed.runtime_data import entry_runtime

        del mock_coordinator_connected, enable_custom_integrations
        mock_async_ble_device_from_address.return_value.name = "SealyMF Base"
        hass.config_entries.async_update_entry(
            mock_solace_config_entry,
            data={**mock_solace_config_entry.data, CONF_CONNECTION_MODE: "release"},
        )
        await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
        await hass.async_block_till_done()
        speaker = er.async_get(hass).async_get_entity_id(
            "media_player", DOMAIN, "AA:BB:CC:DD:EE:FF_controller_media_player_speaker"
        )
        assert speaker is not None
        assert hass.states.get(speaker).state == "unavailable"
        mock_bleak_client.start_notify.await_args.args[1](
            SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0100030B01")
        )
        await hass.async_block_till_done()
        assert hass.states.get(speaker).state != "unavailable"

        notify_callback = mock_bleak_client.start_notify.await_args.args[1]
        notify_callback(SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0100030B000B04"))
        await hass.async_block_till_done()
        assert hass.states.get(speaker).state == "unavailable"
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "media_player", "volume_set", {"entity_id": speaker, "volume_level": 0.5}, blocking=True
        )
        # A queued or scripted call that reaches the controller is refused too.
        controller = entry_runtime(hass, mock_solace_config_entry.entry_id).controller
        with pytest.raises(HomeAssistantError):
            await controller.solace_set_audio_volume(3)
        mock_bleak_client.write_gatt_char.assert_not_awaited()

    async def test_motor_command_preempting_startup_still_gets_the_volume_asked(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """A movement during the startup queries does not leave the Speaker's volume unknown."""
        del mock_coordinator_connected, enable_custom_integrations
        mock_async_ble_device_from_address.return_value.name = "SealyMF Base"
        hass.config_entries.async_update_entry(
            mock_solace_config_entry,
            data={**mock_solace_config_entry.data, CONF_CONNECTION_MODE: "always"},
        )
        held = asyncio.Event()
        real_sleep = asyncio.sleep

        async def sleep(delay: float, *args: object) -> None:
            # Hold the batch after its first query, where a movement preempts it.
            if delay == 0.5 and not held.is_set():
                held.set()
                await asyncio.Event().wait()
            await real_sleep(0)

        with patch("custom_components.adjustable_bed.beds.solace.controller.asyncio.sleep", sleep):
            await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
            await hass.async_block_till_done(wait_background_tasks=False)
            async with asyncio.timeout(5):
                await held.wait()
            registry = er.async_get(hass)
            flat = registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:FF_preset_flat")
            assert flat is not None
            await hass.services.async_call("button", "press", {"entity_id": flat}, blocking=True)
            await hass.async_block_till_done()
        writes = [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list]
        # The movement preempted the batch after its first query; the volume query follows it.
        assert writes[1:] == [
            SolaceCommands.QUERY_Q2[0].hex(),
            resolve_solace_profile("SealyMF Base").flat.hex(),
            "ffffffff0100150b001d04",
        ]
        await hass.config_entries.async_unload(mock_solace_config_entry.entry_id)

    async def test_non_motionflex_setup_removes_motionflex_only_entities(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """A narrowed Solace profile should remove its old broad brightness entity."""
        del mock_coordinator_connected, enable_custom_integrations
        mock_async_ble_device_from_address.return_value.name = "QMS-IQ"
        registry = er.async_get(hass)
        stale = registry.async_get_or_create(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:FF_light_level",
            config_entry=mock_solace_config_entry,
        )
        stale_audio = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            "AA:BB:CC:DD:EE:FF_solace_audio_volume",
            config_entry=mock_solace_config_entry,
        )
        stale_alarm = registry.async_get_or_create(
            "binary_sensor",
            DOMAIN,
            "AA:BB:CC:DD:EE:FF_solace_alarm_enabled",
            config_entry=mock_solace_config_entry,
        )

        await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
        await hass.async_block_till_done()

        assert registry.async_get(stale.entity_id) is None
        assert registry.async_get(stale_audio.entity_id) is None
        assert registry.async_get(stale_alarm.entity_id) is None

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("QMS2", "home_w4"),
            ("QMS-MQ-123", "home_w4"),
            ("My QMS2", "home_w4"),
            ("QMS-IQ-123", "home_k1"),
            ("QMS-JQ-D", "home_k2"),
            ("QMS4-QMS2", "home_k2"),
            ("Solace Smart Bed", "unverified"),
        ],
    )
    def test_homekobo_app_adds_massage_only_to_common_names(self, name: str, expected: str) -> None:
        assert resolve_solace_profile(name, homekobo=True) is SOLACE_PROFILES[expected]

    @pytest.mark.parametrize(
        ("name", "hip", "lumbar"),
        [("QMS-IQ", True, False), ("QMS-JQ-D", False, True), ("QMS4-QMS3", False, True)],
    )
    def test_fourth_cycle_zone_follows_the_layout(self, name: str, hip: bool, lumbar: bool) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = name
        controller = SolaceController(coordinator)

        assert controller.supports_circulation_massage
        assert controller.supports_hip_circulation_massage is hip
        assert controller.supports_lumbar_circulation_massage is lumbar

    async def _press(self, hass: HomeAssistant, key: str) -> None:
        entity_id = er.async_get(hass).async_get_entity_id(
            "button", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}"
        )
        assert entity_id is not None, key
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    async def test_home_k2_cycle_buttons_send_homekobo_frames(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """HomeKobo 1.4 W2 offers four cycles (CMD-043..045, CMD-047)."""
        del mock_coordinator_connected, enable_custom_integrations
        mock_async_ble_device_from_address.return_value.name = "QMS-JQ-D-1520"
        await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        assert (
            registry.async_get_entity_id(
                "button", DOMAIN, "AA:BB:CC:DD:EE:FF_massage_circulation_hip"
            )
            is None
        )
        for key, frame in (
            ("massage_circulation_full_body", "FFFFFFFF05000500E4C74A"),
            ("massage_circulation_head", "FFFFFFFF05000500E38688"),
            ("massage_circulation_leg", "FFFFFFFF05000500E5068A"),
            ("massage_circulation_lumbar", "FFFFFFFF05000500E6468B"),
        ):
            mock_bleak_client.write_gatt_char.reset_mock()
            await self._press(hass, key)
            mock_bleak_client.write_gatt_char.assert_any_call(
                SOLACE_CHAR_UUID, bytes.fromhex(frame), response=True
            )
            # The app's cycles raise and lower the bed. They were released as massage.
            entity_id = registry.async_get_entity_id("button", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}")
            assert entity_id is not None
            state = hass.states.get(entity_id)
            assert state is not None and state.attributes["card_section"] == "presets"
            assert str(state.attributes["friendly_name"]).endswith("movement loop")

    async def test_homekobo_app_exposes_massage_on_common_names(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """HomeKobo always instantiates massage (CMD-063..074), also for QMS-MQ and QMS2."""
        del mock_coordinator_connected, enable_custom_integrations
        mock_async_ble_device_from_address.return_value.name = "QMS-MQ-1520"
        hass.config_entries.async_update_entry(
            mock_solace_config_entry,
            data={**mock_solace_config_entry.data, CONF_PROTOCOL_VARIANT: SOLACE_VARIANT_HOMEKOBO},
        )
        await hass.config_entries.async_setup(mock_solace_config_entry.entry_id)
        await hass.async_block_till_done()

        for key, frame in (
            ("massage_wave_frequency_down", "FFFFFFFF050000001516CF"),
            ("massage_wave_frequency_up", "FFFFFFFF0500000014D70F"),
            ("massage_head_down", "FFFFFFFF0500000011170C"),
            ("massage_head_up", "FFFFFFFF0500000010D6CC"),
            ("massage_foot_down", "FFFFFFFF050000001396CD"),
            ("massage_foot_up", "FFFFFFFF0500000012570D"),
        ):
            mock_bleak_client.write_gatt_char.reset_mock()
            await self._press(hass, key)
            mock_bleak_client.write_gatt_char.assert_any_call(
                SOLACE_CHAR_UUID, bytes.fromhex(frame), response=True
            )
        timer = er.async_get(hass).async_get_entity_id(
            "select", DOMAIN, "AA:BB:CC:DD:EE:FF_massage_timer"
        )
        assert timer is not None
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "select", "select_option", {"entity_id": timer, "option": "20 min"}, blocking=True
        )
        mock_bleak_client.write_gatt_char.assert_any_call(
            SOLACE_CHAR_UUID, bytes.fromhex("FFFFFFFF0500000017970E"), response=True
        )

    async def test_failed_resubscription_preserves_reported_memory(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "QMS-IQ"
        coordinator.controller_state = {}
        coordinator.handle_controller_state_updates = state_writer(coordinator.controller_state)
        controller = SolaceController(coordinator)
        coordinator.controller = controller
        controller.write_command = AsyncMock()
        controller._parse_notification(bytes.fromhex("FFFFFFFF031200AA"))

        coordinator.client.start_notify = AsyncMock(side_effect=BleakError("not subscribed"))
        await controller.start_notify()
        await controller.program_memory(1)

        controller.write_command.assert_awaited_once_with(SolaceCommands.PROGRAM_MEMORY_1_SELECTED)

    async def test_query_sequence_is_serialized_with_app_pacing(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "QMS-IQ"
        controller = SolaceController(coordinator)
        coordinator.controller = controller
        coordinator.client.start_notify = AsyncMock()
        controller.write_command = AsyncMock()

        async def execute_query(query_fn, **kwargs):
            assert kwargs["skip_disconnect"] is True
            assert kwargs["preemptible"] is True
            assert callable(kwargs["run_if"])
            return await query_fn(controller)

        coordinator.async_execute_controller_query = AsyncMock(side_effect=execute_query)
        sleep = AsyncMock()
        with patch("custom_components.adjustable_bed.beds.solace.controller.asyncio.sleep", sleep):
            await controller.start_notify()
            assert controller._query_task is not None
            await controller._query_task

        assert [call.args[0] for call in controller.write_command.await_args_list] == list(
            SolaceCommands.QUERY_Q1
        )
        assert [call.args[0] for call in sleep.await_args_list] == [
            0.3,
            0.5,
            0.5,
            0.5,
            0.5,
        ]
        assert coordinator.handle_controller_state_updates.call_count == 1
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {
                "solace_tv_selected": False,
                "solace_zero_g_selected": False,
                "solace_memory_1_selected": False,
                "solace_memory_2_selected": False,
                "solace_anti_snore_selected": False,
            }

    def test_notification_parser_tracks_preset_selection(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "QMS2"
        controller = SolaceController(coordinator)

        controller._parse_notification(bytes.fromhex("00 FF FF FF FF 03 06 00 09 00"))
        assert coordinator.handle_controller_state_updates.call_count == 1
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {"solace_zero_g_selected": True}

        coordinator.handle_controller_state_updates.reset_mock()
        controller._parse_notification(SolaceCommands.PROGRAM_MEMORY_1)
        assert coordinator.handle_controller_state_updates.call_count == 1
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {"solace_memory_1_selected": True}

    @pytest.mark.parametrize(
        ("name", "tv_selected"), [("QMS-IQ", True), ("QMS-JQ-D", False)]
    )
    async def test_homekobo_q1_saved_slots_change_the_next_command(
        self, name: str, tv_selected: bool
    ) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = name
        state: dict[str, object] = {}
        coordinator.controller_state = state
        coordinator.handle_controller_state_updates = state_writer(state)
        controller = SolaceController(coordinator)
        controller.write_command = AsyncMock()

        controller._parse_notification(bytes.fromhex("FFFFFFFF03060005"))
        assert not state
        for marker in ("AA", "AB", "A5", "A9", "AF"):
            controller._parse_notification(bytes.fromhex(f"00 FFFFFFFF031200 {marker} 00"))
        assert state == {
            "solace_memory_1_selected": True,
            "solace_memory_2_selected": True,
            "solace_zero_g_selected": True,
            "solace_anti_snore_selected": True,
            **({"solace_tv_selected": True} if tv_selected else {}),
        }
        await controller.program_memory(2)
        await controller.preset_tv()
        controller._parse_notification(bytes.fromhex("FFFFFFFF05000050052B03"))
        await controller.preset_tv()
        assert [call.args[0].hex() for call in controller.write_command.await_args_list] == [
            "ffffffff050000bf0be6f7",
            "ffffffff05000051052a93" if tv_selected else "ffffffff05000000051703",
            "ffffffff05000051052a93",
        ]

    def test_compound_home_k2_name_uses_only_q2_slot_replies(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "QMS4-QMS2"
        controller = SolaceController(coordinator)
        controller._parse_notification(bytes.fromhex("FFFFFFFF031200AB"))
        coordinator.handle_controller_state_updates.assert_not_called()
        controller._parse_notification(bytes.fromhex("FFFFFFFF03060005"))
        assert published(*coordinator.handle_controller_state_updates.call_args.args) == {
            "solace_tv_selected": True,
        }

    async def test_named_presets_use_selected_branch_after_status_reply(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "QMS2"
        coordinator.controller_state = {
            "solace_tv_selected": True,
            "solace_zero_g_selected": True,
            "solace_anti_snore_selected": True,
        }
        controller = SolaceController(coordinator)
        controller.write_command = AsyncMock()

        await controller.preset_tv()
        await controller.preset_zero_g()
        await controller.preset_anti_snore()

        assert [call.args[0] for call in controller.write_command.await_args_list] == [
            SolaceCommands.PRESET_TV_SELECTED,
            SolaceCommands.PRESET_ZERO_G_SELECTED,
            SolaceCommands.PRESET_ANTI_SNORE_SELECTED,
        ]

    async def test_program_memory_uses_selected_state_branch(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "QMS2"
        coordinator.controller_state = {
            "solace_memory_1_selected": True,
            "solace_memory_2_selected": False,
        }
        controller = SolaceController(coordinator)
        controller.write_command = AsyncMock()

        await controller.program_memory(1)
        await controller.program_memory(2)

        assert [call.args[0] for call in controller.write_command.await_args_list] == [
            SolaceCommands.PROGRAM_MEMORY_1_SELECTED,
            SolaceCommands.PROGRAM_MEMORY_2,
        ]


class TestSolacePresets:
    """Test Solace preset commands."""

    async def test_preset_flat(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test preset flat command."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_flat()

        calls = mock_bleak_client.write_gatt_char.call_args_list
        assert [call.args[1] for call in calls] == [SolaceCommands.PRESET_FLAT_BED]

    async def test_s4_y_uses_deployed_legacy_all_flat_variant(self) -> None:
        coordinator = MagicMock()
        coordinator.ble_device_name = "S4-Y-192-461000AD"
        controller = SolaceController(coordinator)
        controller.write_command = AsyncMock()

        await controller.preset_flat()

        controller.write_command.assert_awaited_once()
        assert controller.write_command.await_args.args[0] == SolaceCommands.PRESET_LEGACY_ALL_FLAT

    async def test_preset_zero_g(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test preset zero gravity command."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_zero_g()

        calls = mock_bleak_client.write_gatt_char.call_args_list
        assert [call.args[1] for call in calls] == [SolaceCommands.PRESET_ZERO_G]

    async def test_preset_tv(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test preset TV command."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_tv()

        calls = mock_bleak_client.write_gatt_char.call_args_list
        assert [call.args[1] for call in calls] == [SolaceCommands.PRESET_TV]

    async def test_preset_anti_snore(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test preset anti-snore command."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_anti_snore()

        calls = mock_bleak_client.write_gatt_char.call_args_list
        assert [call.args[1] for call in calls] == [SolaceCommands.PRESET_ANTI_SNORE]

    async def test_preset_yoga(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Yoga stays unavailable until its separate APK passes APK Protocol Audit."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        assert controller_as(coordinator.controller, YogaPresetActions) is None
        mock_bleak_client.write_gatt_char.assert_not_called()

    @pytest.mark.parametrize(
        "memory_num,expected_command",
        [
            (1, SolaceCommands.PRESET_MEMORY_1),
            (2, SolaceCommands.PRESET_MEMORY_2),
        ],
    )

    async def test_preset_memory(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        memory_num: int,
        expected_command: bytes,
    ):
        """Test preset memory commands."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_memory(memory_num)

        calls = mock_bleak_client.write_gatt_char.call_args_list
        assert [call.args[1] for call in calls] == [expected_command]

    @pytest.mark.parametrize(
        "memory_num,expected_command",
        [
            (1, SolaceCommands.PROGRAM_MEMORY_1),
            (2, SolaceCommands.PROGRAM_MEMORY_2),
        ],
    )

    async def test_program_memory(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        memory_num: int,
        expected_command: bytes,
    ):
        """Test program memory commands."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.program_memory(memory_num)

        mock_bleak_client.write_gatt_char.assert_called_with(
            SOLACE_CHAR_UUID, expected_command, response=True
        )


class TestSolacePositionNotifications:
    """Test Solace position notification handling."""

    async def test_start_notify_no_support(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
    ):
        """Test start_notify stores callback without BLE subscription."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        callback = MagicMock()
        await coordinator.controller.start_notify(callback)

        assert coordinator.controller._notify_callback is callback

    async def test_read_positions_noop(
        self,
        hass: HomeAssistant,
        mock_solace_config_entry,
        mock_coordinator_connected,
    ):
        """Test read_positions does nothing (not supported)."""
        coordinator = AdjustableBedCoordinator(hass, mock_solace_config_entry)
        await coordinator.async_connect()

        # Should complete without error
        await coordinator.controller.read_positions()


