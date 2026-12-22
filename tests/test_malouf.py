"""Tests for Malouf bed controllers (NEW_OKIN and LEGACY_OKIN protocols)."""

from __future__ import annotations

import asyncio
import contextlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.malouf.controller import (
    MaloufCommands,
    _save_memory_command,
)
from custom_components.adjustable_bed.beds.malouf.state import MASSAGE_REMAINING_MINUTES
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec import malouf as malouf_codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_MALOUF_LEGACY_OKIN,
    BED_TYPE_MALOUF_NEW_OKIN,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_MALOUF_LAYOUT,
    CONF_MALOUF_MEMORY_SLOTS,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    DOMAIN,
    MALOUF_LAYOUT_FOUR_MOTOR,
    MALOUF_LAYOUT_HILO,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.light import (
    AdjustableBedAssumedLight,
    AdjustableBedOnOffLight,
    _light_entities_for,
)
from custom_components.adjustable_bed.sensor import _sensor_entities_for
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock


def _new_okin_frame(word: int) -> bytes:
    return malouf_codec.command("okin_new", word)


@pytest.fixture
def mock_malouf_new_config_entry_data() -> dict:
    """Return mock config entry data for Malouf NEW_OKIN bed."""
    return {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
        CONF_NAME: "Malouf Test Bed",
        CONF_BED_TYPE: BED_TYPE_MALOUF_NEW_OKIN,
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_PREFERRED_ADAPTER: "auto",
    }


@pytest.fixture
def mock_malouf_new_config_entry(
    hass: HomeAssistant, mock_malouf_new_config_entry_data: dict
) -> MockConfigEntry:
    """Return a mock config entry for Malouf NEW_OKIN bed."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Malouf Test Bed",
        data=mock_malouf_new_config_entry_data,
        unique_id="AA:BB:CC:DD:EE:FF",
        entry_id="malouf_new_test_entry",
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def mock_malouf_legacy_config_entry_data() -> dict:
    """Return mock config entry data for Malouf LEGACY_OKIN bed."""
    return {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
        CONF_NAME: "Malouf Legacy Test Bed",
        CONF_BED_TYPE: BED_TYPE_MALOUF_LEGACY_OKIN,
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_PREFERRED_ADAPTER: "auto",
    }


@pytest.fixture
def mock_malouf_legacy_config_entry(
    hass: HomeAssistant, mock_malouf_legacy_config_entry_data: dict
) -> MockConfigEntry:
    """Return a mock config entry for Malouf LEGACY_OKIN bed."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Malouf Legacy Test Bed",
        data=mock_malouf_legacy_config_entry_data,
        unique_id="AA:BB:CC:DD:EE:FF",
        entry_id="malouf_legacy_test_entry",
    )
    entry.add_to_hass(hass)
    return entry


class TestMaloufCommands:
    """Test Malouf command constants."""

    def test_dual_commands_combine_flags(self):
        """Test dual motor commands are combinations of single flags."""
        assert MaloufCommands.DUAL_UP == MaloufCommands.HEAD_UP | MaloufCommands.FOOT_UP
        assert MaloufCommands.DUAL_DOWN == MaloufCommands.HEAD_DOWN | MaloufCommands.FOOT_DOWN

    def test_preset_command_values(self):
        """Test preset command values."""
        assert MaloufCommands.ALL_FLAT == 0x8000000
        assert MaloufCommands.ZERO_G == 0x1000
        assert MaloufCommands.LOUNGE == 0x2000
        assert MaloufCommands.ANTI_SNORE == 0x8000
        assert MaloufCommands.TV_READ == 0x4000
        assert MaloufCommands.MEMORY_1 == 0x10000
        assert MaloufCommands.MEMORY_2 == 0x40000


class TestMaloufNewOkinController:
    """Test Malouf NEW_OKIN controller."""

    async def test_coordinator_preserves_observed_ble_name(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """APK name-specific commands use advertising name, not the entry title."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert coordinator.name == "Malouf Test Bed"
        assert coordinator.ble_device_name == "Test Bed"


class TestMaloufNewOkinPresets:
    """Test Malouf NEW_OKIN preset commands."""

    async def test_preset_flat(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test preset flat sends command then STOP."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_flat()

        calls = mock_bleak_client.write_gatt_char.call_args_list
        sent_commands = [call.args[1] for call in calls]
        expected_preset = _new_okin_frame(MaloufCommands.ALL_FLAT)
        expected_stop = _new_okin_frame(MaloufCommands.STOP)
        assert expected_preset in sent_commands
        assert sent_commands[-1] == expected_stop

    async def test_preset_zero_g(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test preset zero-G sends command then STOP."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_zero_g()

        calls = mock_bleak_client.write_gatt_char.call_args_list
        sent_commands = [call.args[1] for call in calls]
        expected_preset = _new_okin_frame(MaloufCommands.ZERO_G)
        expected_stop = _new_okin_frame(MaloufCommands.STOP)
        assert expected_preset in sent_commands
        assert sent_commands[-1] == expected_stop

    async def test_preset_memory_1(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test preset memory 1 sends command then STOP."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_memory(1)

        calls = mock_bleak_client.write_gatt_char.call_args_list
        sent_commands = [call.args[1] for call in calls]
        expected_preset = _new_okin_frame(MaloufCommands.MEMORY_1)
        expected_stop = _new_okin_frame(MaloufCommands.STOP)
        assert expected_preset in sent_commands
        assert sent_commands[-1] == expected_stop

    async def test_preset_memory_2(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Test an explicitly configured second memory sends command then STOP."""
        hass.config_entries.async_update_entry(
            mock_malouf_new_config_entry,
            data={
                **mock_malouf_new_config_entry.data,
                CONF_MALOUF_MEMORY_SLOTS: 2,
            },
        )
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.preset_memory(2)

        calls = mock_bleak_client.write_gatt_char.call_args_list
        sent_commands = [call.args[1] for call in calls]
        expected_preset = _new_okin_frame(MaloufCommands.MEMORY_2)
        expected_stop = _new_okin_frame(MaloufCommands.STOP)
        assert expected_preset in sent_commands
        assert sent_commands[-1] == expected_stop


class TestMaloufMemoryProgramming:
    """Test the long-press sequences recovered from Lucid Base 1.3.3."""

    async def test_new_okin_programs_55_times_without_stop(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """NEW_OKIN uses 55 writes at 100 ms and emits no trailing STOP."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()

        with patch(
            "custom_components.adjustable_bed.beds.malouf.controller.asyncio.sleep",
            new_callable=AsyncMock,
        ):
            await coordinator.controller.program_memory(1)

        expected = _new_okin_frame(MaloufCommands.MEMORY_1)
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            expected
        ] * 55

    async def test_legacy_smartbed238_uses_modified_save_and_no_stop(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        mock_async_ble_device_from_address: MagicMock,
    ):
        """The configured Smartbed238 name remains a fallback for the save command."""
        hass.config_entries.async_update_entry(
            mock_malouf_legacy_config_entry,
            data={
                **mock_malouf_legacy_config_entry.data,
                CONF_NAME: "Smartbed238001234",
            },
        )
        mock_async_ble_device_from_address.return_value.name = None
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        await coordinator.async_connect()
        assert coordinator.ble_device_name == "Smartbed238001234"
        assert coordinator.observed_ble_device_name is None
        mock_bleak_client.write_gatt_char.reset_mock()

        with patch(
            "custom_components.adjustable_bed.beds.malouf.controller.asyncio.sleep",
            new_callable=AsyncMock,
        ):
            await coordinator.controller.program_memory(1)

        expected = coordinator.controller._build_command(MaloufCommands.SAVE_MEMORY_1_SMARTBED238)
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            expected
        ] * 85

    async def test_new_okin_program_memory_streams_save(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """Test NEW_OKIN programming streams the save command at 55x100ms."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        controller = coordinator.controller

        with patch.object(controller, "write_command", new=AsyncMock()) as mock_write:
            await controller.program_memory(1)

        mock_write.assert_called_once()
        save_call = mock_write.call_args
        assert save_call.args[0] == _new_okin_frame(MaloufCommands.SAVE_MEMORY_1)
        assert save_call.kwargs["repeat_count"] == 55
        assert save_call.kwargs["repeat_delay_ms"] == 100

    async def test_legacy_okin_program_memory_streams_save(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
    ):
        """Test LEGACY_OKIN programming streams the save command at 85x150ms."""
        hass.config_entries.async_update_entry(
            mock_malouf_legacy_config_entry,
            data={
                **mock_malouf_legacy_config_entry.data,
                CONF_MALOUF_MEMORY_SLOTS: 2,
            },
        )
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        await coordinator.async_connect()
        controller = coordinator.controller

        with patch.object(controller, "write_command", new=AsyncMock()) as mock_write:
            await controller.program_memory(2)

        mock_write.assert_called_once()
        save_call = mock_write.call_args
        assert save_call.args[0] == controller._build_command(MaloufCommands.SAVE_MEMORY_2)
        assert save_call.kwargs["repeat_count"] == 85
        assert save_call.kwargs["repeat_delay_ms"] == 150

    async def test_program_memory_invalid_slot_writes_nothing(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
    ):
        """Test invalid memory slots are rejected without any BLE writes."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        await coordinator.async_connect()
        controller = coordinator.controller

        with (
            patch.object(controller, "write_command", new=AsyncMock()) as mock_write,
            raises_key("feature_not_supported", ServiceValidationError),
        ):
            await controller.program_memory(3)

        mock_write.assert_not_called()

    def test_save_memory_command_values(self):
        """Test save values match the app (slot 1 recall value, slot 2 save bit)."""
        assert _save_memory_command(1, "OKIN-BLE00017786") == 0x10000
        assert _save_memory_command(1, "Smartbed238-0042") == 0x80010000
        assert _save_memory_command(2, "OKIN-BLE00017786") == 0x80040000
        assert _save_memory_command(2, "Smartbed238-0042") == 0x80040000
        assert _save_memory_command(3, "OKIN-BLE00017786") is None
        assert _save_memory_command(1, None) == 0x10000


class TestMaloufCapabilities:
    """Test Malouf capability properties."""

    async def test_two_motor_layout_does_not_expose_lumbar(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """A two-motor L600-style layout must not invent lumbar support."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert coordinator.controller.has_lumbar_support is False

    async def test_two_motor_layout_does_not_expose_tilt(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """A two-motor L600-style layout must not invent tilt support."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert coordinator.controller.has_tilt_support is False

    async def test_supports_lights_toggle_only(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """Test Malouf supports lights but only toggle control."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert coordinator.controller.supports_lights is True
        assert coordinator.controller.supports_discrete_light_control is False

    async def test_two_motor_layout_defaults_to_one_memory_slot(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """The confirmed Lucid L600 app profile exposes one memory position."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert coordinator.controller.memory_slot_count == 1

    async def test_new_okin_two_motor_layout_is_not_hilo(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """NEW_OKIN protocol alone must not imply a Hi-Lo actuator layout."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        specs = coordinator.controller.motor_control_specs

        assert [spec.key for spec in specs] == ["back", "legs"]

    async def test_legacy_okin_two_motor_layout_is_not_hilo(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
    ):
        """LEGACY_OKIN protocol alone must not imply extra L600 actuators."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        await coordinator.async_connect()

        specs = coordinator.controller.motor_control_specs

        assert [spec.key for spec in specs] == ["back", "legs"]

    async def test_supports_memory_programming(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
    ):
        """The official app implements timed memory programming."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert coordinator.controller.supports_memory_programming is True

    @pytest.mark.parametrize(
        ("bed_type", "layout", "expected"),
        [
            (
                BED_TYPE_MALOUF_NEW_OKIN,
                MALOUF_LAYOUT_FOUR_MOTOR,
                ["back", "legs", "tilt", "lumbar"],
            ),
            (
                BED_TYPE_MALOUF_LEGACY_OKIN,
                MALOUF_LAYOUT_HILO,
                ["back", "legs", "tilt", "lumbar", "bed_height"],
            ),
        ],
    )

    async def test_explicit_layout_is_independent_of_protocol(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        bed_type: str,
        layout: str,
        expected: list[str],
    ):
        """The same command family can expose different physical layouts."""
        hass.config_entries.async_update_entry(
            mock_malouf_new_config_entry,
            data={
                **mock_malouf_new_config_entry.data,
                CONF_BED_TYPE: bed_type,
                CONF_MOTOR_COUNT: 4,
                CONF_MALOUF_LAYOUT: layout,
            },
        )
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert [spec.key for spec in coordinator.controller.motor_control_specs] == expected

    @pytest.mark.parametrize("bed_type", [BED_TYPE_MALOUF_NEW_OKIN, BED_TYPE_MALOUF_LEGACY_OKIN])
    async def test_auto_four_motor_layout_does_not_infer_hilo_from_protocol(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        bed_type: str,
    ):
        """Hi-Lo requires explicit hardware evidence from the user's remote."""
        hass.config_entries.async_update_entry(
            mock_malouf_new_config_entry,
            data={
                **mock_malouf_new_config_entry.data,
                CONF_BED_TYPE: bed_type,
                CONF_MOTOR_COUNT: 4,
            },
        )
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        assert [spec.key for spec in coordinator.controller.motor_control_specs] == [
            "back",
            "legs",
            "tilt",
            "lumbar",
        ]
        assert coordinator.controller.has_bed_height_support is False


class TestMaloufStateFeedback:
    """Test startup state interrogation, notification parsing, and stateful light controls."""

    async def test_new_okin_connect_subscribes_and_queries_status(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Connecting to NEW_OKIN subscribes to 6e400003 and sends 00 B0."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        notify_uuid = malouf_codec.TRANSPORTS["okin_new"].notify_characteristic
        mock_bleak_client.start_notify.assert_awaited_once()
        assert mock_bleak_client.start_notify.await_args.args[0] == notify_uuid
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            malouf_codec.STATUS_QUERY
        ]

    async def test_legacy_okin_connect_subscribes_without_status_query(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Connecting to LEGACY_OKIN subscribes to ffe4 and writes no query packet."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        await coordinator.async_connect()

        notify_uuid = malouf_codec.TRANSPORTS["okin_legacy"].notify_characteristic
        mock_bleak_client.start_notify.assert_awaited_once()
        assert mock_bleak_client.start_notify.await_args.args[0] == notify_uuid
        assert mock_bleak_client.write_gatt_char.call_args_list == []

    async def test_new_okin_notification_updates_light_and_massage_state(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """0x0B notifications populate light state, massage timer, and idempotent on/off."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()

        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_new"].notify_characteristic)
        # Light ON via byte 9, massage timer 20 min via byte 4 = 3
        coordinator.controller._notification_handler(
            sender, bytearray.fromhex("000b0000030000000001")
        )

        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 20
        assert coordinator.controller.protocol_diagnostics == {
            "massage_remaining_minutes": 20,
            "underbed_light_status": 1,
        }

        # Turning on when already on is a no-op
        await coordinator.controller.lights_on()
        assert mock_bleak_client.write_gatt_char.call_args_list == []

        # Turning off sends light toggle followed by 00 B0 status query
        await coordinator.controller.lights_off()
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            _new_okin_frame(MaloufCommands.LIGHT_SWITCH),
            malouf_codec.STATUS_QUERY,
        ]

        # Disconnect clears both light and massage state
        coordinator.controller.on_disconnect()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is None
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] is None

    async def test_new_okin_waits_for_inflight_connect_reply_before_lights_off(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """lights_off waits briefly for an in-flight connect 00 B0 reply."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()

        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_new"].notify_characteristic)

        async def deliver_reply() -> None:
            coordinator.controller._notification_handler(
                sender, bytearray.fromhex("000b000000000000000000000001")
            )

        hass.loop.call_soon(lambda: hass.async_create_task(deliver_reply()))
        await coordinator.controller.lights_off()

        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            malouf_codec.STATUS_QUERY,
            _new_okin_frame(MaloufCommands.LIGHT_SWITCH),
            malouf_codec.STATUS_QUERY,
        ]

    @pytest.mark.parametrize(
        ("method", "word"),
        [
            ("lights_toggle", MaloufCommands.LIGHT_SWITCH),
            ("massage_head_up", MaloufCommands.MASSAGE_HEAD),
            ("massage_head_down", MaloufCommands.MASSAGE_HEAD_MINUS),
            ("massage_foot_up", MaloufCommands.MASSAGE_FOOT),
            ("massage_foot_down", MaloufCommands.MASSAGE_FOOT_MINUS),
            ("massage_toggle", MaloufCommands.MASSAGE_TIMER),
            ("massage_off", MaloufCommands.MASSAGE_OFF),
        ],
    )
    async def test_new_okin_light_and_massage_actions_query_status(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        method: str,
        word: int,
    ):
        """Every NEW_OKIN light and massage command follows with 00 B0."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()

        await getattr(coordinator.controller, method)()

        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            _new_okin_frame(word),
            malouf_codec.STATUS_QUERY,
        ]

    @pytest.mark.parametrize(
        ("length", "light_offset", "timer_offset", "light_byte", "timer_byte", "is_on", "minutes"),
        [
            (10, 7, 8, 0x40, 0x01, True, 10),
            (16, 13, 14, 0x80, 0x02, True, 20),
            (20, 18, 19, 0x00, 0x03, False, 30),
        ],
    )
    async def test_legacy_okin_notifications_update_light_and_massage_state(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        length: int,
        light_offset: int,
        timer_offset: int,
        light_byte: int,
        timer_byte: int,
        is_on: bool,
        minutes: int,
    ):
        """LEGACY_OKIN decodes 10-, 16-, and 20-byte status notifications."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        await coordinator.async_connect()

        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_legacy"].notify_characteristic)
        payload = bytearray(length)
        payload[light_offset] = light_byte
        payload[timer_offset] = timer_byte
        coordinator.controller._notification_handler(sender, payload)

        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is is_on
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == minutes

        # Idempotent light control follows reported state
        if is_on:
            await coordinator.controller.lights_on()
            assert mock_bleak_client.write_gatt_char.call_args_list == []
            await coordinator.controller.lights_off()
        else:
            await coordinator.controller.lights_off()
            assert mock_bleak_client.write_gatt_char.call_args_list == []
            await coordinator.controller.lights_on()
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            coordinator.controller._build_command(MaloufCommands.LIGHT_SWITCH)
        ]

    @pytest.mark.parametrize("bed_type", [BED_TYPE_MALOUF_NEW_OKIN, BED_TYPE_MALOUF_LEGACY_OKIN])
    async def test_exposes_stateful_light_toggle_button_and_massage_timer_sensor(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        bed_type: str,
    ):
        """Both OKIN routes expose stateful light, stateless toggle button, and timer sensor."""
        hass.config_entries.async_update_entry(
            mock_malouf_new_config_entry,
            data={**mock_malouf_new_config_entry.data, CONF_BED_TYPE: bed_type},
        )
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()

        lights = _light_entities_for(hass, coordinator)
        assert len(lights) == 1
        assert isinstance(lights[0], AdjustableBedOnOffLight)
        assert lights[0].entity_description.key == "under_bed_lights"

        buttons = _button_entities_for(hass, coordinator)
        toggle_buttons = [btn for btn in buttons if btn.entity_description.key == "toggle_light"]
        assert len(toggle_buttons) == 1
        assert toggle_buttons[0].extra_state_attributes["light_toggle_fallback"] is True

        sensors = _sensor_entities_for(hass, coordinator)
        assert any(
            sensor.unique_id is not None and sensor.unique_id.endswith("_malouf_massage_remaining")
            for sensor in sensors
        )

    @pytest.mark.parametrize("bed_type", [BED_TYPE_MALOUF_NEW_OKIN, BED_TYPE_MALOUF_LEGACY_OKIN])
    async def test_missing_notify_characteristic_retains_assumed_light(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        bed_type: str,
    ):
        """A receiver without the notify characteristic retains assumed light control."""
        hass.config_entries.async_update_entry(
            mock_malouf_new_config_entry,
            data={**mock_malouf_new_config_entry.data, CONF_BED_TYPE: bed_type},
        )
        mock_bleak_client.start_notify.side_effect = BleakError("Characteristic not found")
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        assert await coordinator.async_connect() is True
        assert mock_bleak_client.write_gatt_char.call_args_list == []

        assert coordinator.controller.supports_light_state_feedback is False
        lights = _light_entities_for(hass, coordinator)
        assert len(lights) == 1
        assert isinstance(lights[0], AdjustableBedAssumedLight)
        assert lights[0].entity_description.key == "under_bed_lights_assumed"
        sensors = _sensor_entities_for(hass, coordinator)
        assert not any(
            sensor.unique_id is not None and sensor.unique_id.endswith("_malouf_massage_remaining")
            for sensor in sensors
        )

        # Light on/off still toggles rather than failing indefinitely without feedback.
        await coordinator.controller.lights_on()
        assert len(mock_bleak_client.write_gatt_char.call_args_list) == 1

    async def test_legacy_ffe5_only_gatt_services_keep_assumed_light_and_no_snapshot_reload(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Legacy FFE5/FFE9-only receivers never subscribe to FFE4 or migrate to feedback light."""
        ffe9_service = MagicMock(uuid="0000ffe5-0000-1000-8000-00805f9b34fb")
        ffe9_service.get_characteristic.return_value = None
        mock_bleak_client.services = [ffe9_service]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        assert await coordinator.async_connect() is True
        mock_bleak_client.start_notify.assert_not_awaited()
        assert coordinator.controller.supports_light_state_feedback is False
        assert coordinator.controller.capability_snapshot() is None

        lights = _light_entities_for(hass, coordinator)
        assert len(lights) == 1
        assert isinstance(lights[0], AdjustableBedAssumedLight)

    async def test_legacy_with_ffe4_persists_feedback_capability_snapshot(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Legacy receiver exposing FFE4 discovers and persists feedback capability."""
        ffe0_service = MagicMock(uuid="0000ffe0-0000-1000-8000-00805f9b34fb")
        ffe4_char = MagicMock(
            uuid="0000ffe4-0000-1000-8000-00805f9b34fb", properties=["notify"]
        )
        ffe0_service.get_characteristic.side_effect = (
            lambda u: ffe4_char if u == ffe4_char.uuid else None
        )
        mock_bleak_client.services = [ffe0_service]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        assert await coordinator.async_connect() is True
        assert coordinator.controller.supports_light_state_feedback is True
        assert coordinator.controller.capability_snapshot() == {"feedback_channel": True}

    async def test_legacy_with_ffe4_waits_for_initial_notification_before_lights_off(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Subscribed legacy receivers wait briefly for their first FFE4 notification."""
        ffe0_service = MagicMock(uuid="0000ffe0-0000-1000-8000-00805f9b34fb")
        ffe4_char = MagicMock(
            uuid="0000ffe4-0000-1000-8000-00805f9b34fb", properties=["notify"]
        )
        ffe0_service.get_characteristic.side_effect = (
            lambda u: ffe4_char if u == ffe4_char.uuid else None
        )
        mock_bleak_client.services = [ffe0_service]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        assert await coordinator.async_connect() is True
        mock_bleak_client.write_gatt_char.reset_mock()

        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_legacy"].notify_characteristic)
        payload = bytearray(10)
        payload[7] = 0x40
        hass.loop.call_soon(coordinator.controller._notification_handler, sender, payload)

        await coordinator.controller.lights_off()
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            coordinator.controller._build_command(MaloufCommands.LIGHT_SWITCH)
        ]

    async def test_silent_feedback_link_rejects_after_timeout_and_returns_on_stop(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """A silent feedback link rejects after waiting, and returns quietly on STOP."""
        ffe0_service = MagicMock(uuid="0000ffe0-0000-1000-8000-00805f9b34fb")
        ffe4_char = MagicMock(
            uuid="0000ffe4-0000-1000-8000-00805f9b34fb", properties=["notify"]
        )
        ffe0_service.get_characteristic.side_effect = (
            lambda u: ffe4_char if u == ffe4_char.uuid else None
        )
        mock_bleak_client.services = [ffe0_service]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        assert await coordinator.async_connect() is True

        from homeassistant.exceptions import ServiceValidationError

        with (
            patch(
                "custom_components.adjustable_bed.beds.malouf.state.LEGACY_LIGHT_REPORT_WAIT_SECONDS",
                0,
            ),
            pytest.raises(ServiceValidationError) as err,
        ):
            await coordinator.controller.lights_off()
        assert err.value.translation_key == "light_state_unknown"

        coordinator.cancel_command.set()
        await coordinator.controller.lights_on()
        assert mock_bleak_client.write_gatt_char.call_args_list == []

    @pytest.mark.parametrize(
        ("bed_type", "service_uuid", "notify_uuid"),
        [
            (
                BED_TYPE_MALOUF_NEW_OKIN,
                "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
                "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
            ),
            (
                BED_TYPE_MALOUF_LEGACY_OKIN,
                "0000ffe0-0000-1000-8000-00805f9b34fb",
                "0000ffe4-0000-1000-8000-00805f9b34fb",
            ),
        ],
    )
    async def test_present_notify_characteristic_failure_propagates_for_retry(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        bed_type: str,
        service_uuid: str,
        notify_uuid: str,
    ):
        """A subscription error on a known-present notify channel propagates for retry."""
        hass.config_entries.async_update_entry(
            mock_malouf_new_config_entry,
            data={**mock_malouf_new_config_entry.data, CONF_BED_TYPE: bed_type},
        )
        service = MagicMock(uuid=service_uuid)
        notify_char = MagicMock(uuid=notify_uuid, properties=["notify"])
        service.get_characteristic.side_effect = (
            lambda u: notify_char if u == notify_uuid else None
        )
        mock_bleak_client.services = [service]
        mock_bleak_client.start_notify.side_effect = [BleakError("CCCD write failed"), None]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        assert await coordinator.async_connect() is True
        assert mock_bleak_client.start_notify.await_count == 2
        assert coordinator.controller._notify_uuid == notify_uuid

    async def test_serialized_light_commands_sync_state_before_next_notification(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Delivery updates cached light state so back-to-back commands stay accurate."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()

        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_new"].notify_characteristic)
        coordinator.controller._notification_handler(
            sender, bytearray.fromhex("000b0000000000000000")
        )
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False

        # First turn_on sends toggle + query and flips cached state to on immediately.
        await coordinator.controller.lights_on()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            _new_okin_frame(MaloufCommands.LIGHT_SWITCH),
            malouf_codec.STATUS_QUERY,
        ]
        mock_bleak_client.write_gatt_char.reset_mock()

        # Second turn_on before any notification arrives is a no-op (does not toggle back off).
        await coordinator.controller.lights_on()
        assert mock_bleak_client.write_gatt_char.call_args_list == []

        # Following turn_off before any notification arrives sends the off toggle.
        await coordinator.controller.lights_off()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False
        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            _new_okin_frame(MaloufCommands.LIGHT_SWITCH),
            malouf_codec.STATUS_QUERY,
        ]
        mock_bleak_client.write_gatt_char.reset_mock()

        # A failed toggle write before reaching the bed leaves cached state unchanged.
        mock_bleak_client.write_gatt_char.side_effect = BleakError("Write failed")
        with pytest.raises(BleakError):
            await coordinator.controller.lights_on()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False

        # Authoritative bed notification overrides cached state if hardware differs.
        coordinator.controller._notification_handler(
            sender, bytearray.fromhex("000b0000000000000001")
        )
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True

    async def test_unchanged_inflight_status_report_preserves_delivered_toggle_state(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """An unchanged status report during a toggle write must not suppress Delivery.SENT."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()

        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_new"].notify_characteristic)
        off_frame = bytearray.fromhex("000b0000000000000000")
        coordinator.controller._notification_handler(sender, off_frame)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False

        async def write_with_stale_report(
            _uuid: str, data: bytes, *, response: bool = True
        ) -> None:
            if data == _new_okin_frame(MaloufCommands.LIGHT_SWITCH):
                coordinator.controller._notification_handler(sender, off_frame)

        mock_bleak_client.write_gatt_char.side_effect = write_with_stale_report

        await coordinator.controller.lights_on()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        mock_bleak_client.write_gatt_char.reset_mock()
        mock_bleak_client.write_gatt_char.side_effect = None

        # Second turn_on before the post-toggle response arrives must be a no-op.
        await coordinator.controller.lights_on()
        assert mock_bleak_client.write_gatt_char.call_args_list == []

    @pytest.mark.parametrize(("answer", "toggles"), [("01", 0), ("00", 1), (None, 0)])
    async def test_new_okin_asks_again_when_a_report_disputes_a_fresh_toggle(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        answer: str | None,
        toggles: int,
    ):
        """A late reply may predate the toggle, so it never decides the next one."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        controller = coordinator.controller
        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_new"].notify_characteristic)

        def report(light: str) -> None:
            controller._notification_handler(
                sender, bytearray.fromhex(f"000b00000000000000{light}")
            )

        async def reply(_uuid: str, data: bytes, *, response: bool = True) -> None:
            if data == malouf_codec.STATUS_QUERY and answer is not None:
                report(answer)

        with virtual_clock():
            report("00")
            await controller.lights_on()
            report("00")
            report("00")
            assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False
            mock_bleak_client.write_gatt_char.reset_mock()
            mock_bleak_client.write_gatt_char.side_effect = reply
            with contextlib.nullcontext() if answer else raises_key("light_state_unknown"):
                await controller.lights_on()

        sent = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
        assert sent[0] == malouf_codec.STATUS_QUERY
        assert sent.count(_new_okin_frame(MaloufCommands.LIGHT_SWITCH)) == toggles

    async def test_native_toggle_does_not_trust_a_disputed_report(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """turn_on, a stale report and the native toggle leave the light off."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        controller = coordinator.controller
        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_new"].notify_characteristic)
        off = bytearray.fromhex("000b0000000000000000")

        async def reply(_uuid: str, data: bytes, *, response: bool = True) -> None:
            if data == malouf_codec.STATUS_QUERY:
                controller._notification_handler(sender, off)

        with virtual_clock():
            controller._notification_handler(sender, off)
            await controller.lights_on()
            controller._notification_handler(sender, off)
            await controller.lights_toggle()
            mock_bleak_client.write_gatt_char.reset_mock()
            mock_bleak_client.write_gatt_char.side_effect = reply
            await controller.lights_off()

        sent = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
        assert sent == [malouf_codec.STATUS_QUERY]

    @pytest.mark.parametrize("during_write", ["01", None])
    async def test_native_toggle_with_an_open_result_is_asked_after_the_window(
        self,
        hass: HomeAssistant,
        mock_malouf_new_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        during_write: str | None,
    ):
        """A report during the write, or none at all, leaves the result open."""
        coordinator = AdjustableBedCoordinator(hass, mock_malouf_new_config_entry)
        await coordinator.async_connect()
        controller = coordinator.controller
        sender = MagicMock(uuid=malouf_codec.TRANSPORTS["okin_new"].notify_characteristic)
        toggle = _new_okin_frame(MaloufCommands.LIGHT_SWITCH)

        def report(light: str) -> None:
            controller._notification_handler(
                sender, bytearray.fromhex(f"000b00000000000000{light}")
            )

        async def write(_uuid: str, data: bytes, *, response: bool = True) -> None:
            if data == toggle and during_write is not None:
                report(during_write)

        async def reply(_uuid: str, data: bytes, *, response: bool = True) -> None:
            if data == malouf_codec.STATUS_QUERY:
                report("00")

        with virtual_clock():
            mock_bleak_client.write_gatt_char.side_effect = write
            await controller.lights_toggle()
            mock_bleak_client.write_gatt_char.reset_mock()
            mock_bleak_client.write_gatt_char.side_effect = reply
            await controller.lights_off()

        sent = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
        assert sent == [malouf_codec.STATUS_QUERY]

    async def test_legacy_okin_reassembles_split_f4_frames_and_resets_on_disconnect(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """MTU-23 split 19+4 F4 FE 16 frames and full 23-byte frames decode cleanly."""
        ffe0_service = MagicMock(uuid="0000ffe0-0000-1000-8000-00805f9b34fb")
        ffe4_char = MagicMock(
            uuid="0000ffe4-0000-1000-8000-00805f9b34fb", properties=["notify"]
        )
        ffe0_service.get_characteristic.side_effect = (
            lambda u: ffe4_char if u == ffe4_char.uuid else None
        )
        mock_bleak_client.services = [ffe0_service]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        assert await coordinator.async_connect() is True
        sender = MagicMock(uuid=ffe4_char.uuid)

        # 19 + 4 split (OKIN-BLE GCBT40-1S under BlueZ MTU=23): light ON (0x40), timer 20m (0x02)
        prefix_on = bytearray.fromhex("f4fe1600000000000000001000000000000040")
        tail_20m = bytearray.fromhex("020001a4")
        coordinator.controller._notification_handler(sender, prefix_on)
        assert UNDER_BED_LIGHTS_ON not in coordinator.controller_state
        coordinator.controller._notification_handler(sender, tail_20m)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 20

        # 20 + 3 split parses immediately on the 20-byte chunk; trailing 3 bytes are ignored
        chunk_20_off = bytearray.fromhex("f4fe1600000000000000001000000000000020ff")
        coordinator.controller._notification_handler(sender, chunk_20_off)
        coordinator.controller._notification_handler(sender, bytearray.fromhex("0001c7"))
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 0

        # Complete 23-byte high-MTU notification decodes directly
        full_23_on = bytearray.fromhex("f4fe1600000000000000001000000000000040030001a3")
        coordinator.controller._notification_handler(sender, full_23_on)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 30

        # Disconnect mid-fragment clears the buffered prefix so a later tail cannot combine
        coordinator.controller._notification_handler(sender, prefix_on)
        coordinator.controller.on_disconnect()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is None
        coordinator.controller._notification_handler(sender, tail_20m)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is None

    async def test_legacy_okin_await_report_uses_passive_wait_and_aborts_on_disconnect(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Legacy OKIN waits for a delayed split F4 frame and aborts immediately on disconnect."""
        ffe0_service = MagicMock(uuid="0000ffe0-0000-1000-8000-00805f9b34fb")
        ffe4_char = MagicMock(
            uuid="0000ffe4-0000-1000-8000-00805f9b34fb", properties=["notify"]
        )
        ffe0_service.get_characteristic.side_effect = (
            lambda u: ffe4_char if u == ffe4_char.uuid else None
        )
        mock_bleak_client.services = [ffe0_service]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        assert await coordinator.async_connect() is True
        sender = MagicMock(uuid=ffe4_char.uuid)

        # Even if LIGHT_REPORT_WAIT_SECONDS is 0, passive legacy OKIN uses LEGACY_LIGHT_REPORT_WAIT_SECONDS.
        async def deliver_split_report() -> None:
            await asyncio.sleep(0.02)
            coordinator.controller._notification_handler(
                sender, bytearray.fromhex("f4fe1600000000000000001000000000000040")
            )
            coordinator.controller._notification_handler(sender, bytearray.fromhex("ff0001a7"))

        with patch("custom_components.adjustable_bed.beds.base.LIGHT_REPORT_WAIT_SECONDS", 0):
            hass.loop.call_soon(lambda: hass.async_create_task(deliver_split_report()))
            await coordinator.controller.lights_off()

        assert [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list] == [
            coordinator.controller._build_command(MaloufCommands.LIGHT_SWITCH)
        ]

        # If the BLE link drops mid-wait, await_report returns immediately instead of waiting 6s.
        from homeassistant.exceptions import ServiceValidationError

        coordinator.controller.on_disconnect()
        mock_bleak_client.is_connected = False
        async with asyncio.timeout(0.5):
            with pytest.raises(ServiceValidationError) as err:
                await coordinator.controller.lights_on()
        assert err.value.translation_key == "light_state_unknown"

    async def test_legacy_okin_retention_and_stale_toggle_bounce_suppression(
        self,
        hass: HomeAssistant,
        mock_malouf_legacy_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Legacy OKIN keeps its last report for a while and ignores brief in-flight stale frames."""
        ffe0_service = MagicMock(uuid="0000ffe0-0000-1000-8000-00805f9b34fb")
        ffe4_char = MagicMock(
            uuid="0000ffe4-0000-1000-8000-00805f9b34fb", properties=["notify"]
        )
        ffe0_service.get_characteristic.side_effect = (
            lambda u: ffe4_char if u == ffe4_char.uuid else None
        )
        mock_bleak_client.services = [ffe0_service]

        coordinator = AdjustableBedCoordinator(hass, mock_malouf_legacy_config_entry)
        assert await coordinator.async_connect() is True
        ctrl = coordinator.controller
        assert ctrl.diagnostic_poll_interval is None  # It streams; there is nothing to ask.
        assert ctrl.light_state_retention_seconds == 180.0
        assert ctrl.light_state_uses_retained_fast_toggle is True

        sender = MagicMock(uuid=ffe4_char.uuid)
        off_chunk = bytearray.fromhex("f4fe1600000000000000001000000000000000ff")
        on_chunk = bytearray.fromhex("f4fe1600000000000000001000000000000040ff")
        ctrl._notification_handler(sender, off_chunk)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False

        # Deliver light toggle -> state becomes True, settle window suppresses immediate stale OFF.
        await ctrl.lights_on()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        ctrl._notification_handler(sender, off_chunk)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True

        # A matching ON report may itself be stale, so OFF counts only after the window.
        ctrl._notification_handler(sender, on_chunk)
        ctrl._notification_handler(sender, off_chunk)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        with patch.object(ctrl, "_loop_time", return_value=ctrl._loop_time() + 1):
            ctrl._notification_handler(sender, off_chunk)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False

        # Stateless lights_toggle after disconnect publishes monotonic toggle sequence.
        from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_TOGGLED

        ctrl.on_disconnect()
        await ctrl.lights_toggle()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_TOGGLED] == 1
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is None
        await ctrl.lights_toggle()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_TOGGLED] == 2
        # The light's state was unknown, so a report this soon is shown but not trusted.
        ctrl._notification_handler(sender, off_chunk)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False
        assert ctrl.light_state_reported_at is None

        # massage_off immediately publishes 0 and suppresses a brief in-flight
        # nonzero frame during its settle window.
        ctrl._notification_handler(
            sender, bytearray.fromhex("f4fe160000000000000000100000000000000002")
        )
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 20

        await ctrl.massage_off()
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 0
        # Brief stale 20-min frame during settle window is ignored.
        ctrl._notification_handler(
            sender, bytearray.fromhex("f4fe160000000000000000100000000000000002")
        )
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 0
        # Confirming 0 clears settle window; subsequent 10-min report is accepted.
        ctrl._notification_handler(
            sender, bytearray.fromhex("f4fe160000000000000000100000000000000000")
        )
        ctrl._notification_handler(
            sender, bytearray.fromhex("f4fe160000000000000000100000000000000001")
        )
        assert coordinator.controller_state[MASSAGE_REMAINING_MINUTES] == 10

        # Retained-state fast toggle synchronizes controller _light_status and settle window
        # so an immediate stale OFF frame does not cause a second turn_on to double-toggle.
        ctrl.on_disconnect()
        mock_bleak_client.write_gatt_char.reset_mock()
        await ctrl.lights_set_from_retained(True)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        ctrl._notification_handler(sender, off_chunk)
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        mock_bleak_client.write_gatt_char.reset_mock()
        await ctrl.lights_on()
        assert mock_bleak_client.write_gatt_char.call_args_list == []

