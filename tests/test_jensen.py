"""Tests for the Jensen JMC400 controller.

Frame vectors live in ``tests/jmc_vectors.py``; position reports and calibration
come from the JMC400 support bundle and capture in issue #631.
"""

from __future__ import annotations

import asyncio
import json
import re
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.jensen.controller import (
    FOOT_POS_FLAT,
    FOOT_POS_MAX,
    HEAD_POS_FLAT,
    HEAD_POS_MAX,
    JensenController,
    JensenFeatureFlags,
)
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner, DiagnosticReport
from custom_components.adjustable_bed.codec import jmc
from custom_components.adjustable_bed.const import (
    BED_TYPE_JENSEN,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_JENSEN_PIN,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    DOMAIN,
    JENSEN_CHAR_UUID,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.state_keys import massage_intensity
from custom_components.adjustable_bed.support_bundle import generate_support_bundle
from custom_components.adjustable_bed.support_logs import async_setup_support_logs
from tests.state_helpers import published

from .conftest import make_controller_mock

JENSEN_MODULE = "custom_components.adjustable_bed.beds.jensen.controller"
READ_POSITION = jmc.command(jmc.POSITION_QUERY)
STOP = jmc.command(jmc.STOP)
FLAT = jmc.command(jmc.FLAT)


def report(state: int, head: int, foot: int) -> bytearray:
    """Build a 0x10 position report the way the JMC400 sends it."""
    return bytearray([0x10, state, *head.to_bytes(2, "little"), *foot.to_bytes(2, "little")])


@pytest.fixture
def _shorten_mocked_config_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep mocked response timeouts while avoiding five-second waits."""
    monkeypatch.setattr(f"{JENSEN_MODULE}._CONFIG_RESPONSE_TIMEOUT", 0.01)
    monkeypatch.setattr(f"{JENSEN_MODULE}._POSITION_RESPONSE_TIMEOUT", 0.01)


@pytest.fixture
def _fast_movement_monitor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shrink the movement monitor's safeguards so tests run quickly."""
    monkeypatch.setattr(f"{JENSEN_MODULE}._MOVEMENT_START_SECONDS", 0.05)
    monkeypatch.setattr(f"{JENSEN_MODULE}._MOVEMENT_STALL_SECONDS", 0.05)
    monkeypatch.setattr(f"{JENSEN_MODULE}._POSITION_RESPONSE_TIMEOUT", 0.05)
    monkeypatch.setattr(f"{JENSEN_MODULE}._SETTLE_READ_INTERVAL_SECONDS", 0.01)


def reply_to_reads(controller: JensenController, *positions: tuple[int, int]) -> None:
    """Answer each position query with the next (head, foot), then repeat the last."""
    replies = list(positions)

    async def write(_uuid: str, frame: bytes, **_kwargs: object) -> None:
        if frame == READ_POSITION:
            head, foot = replies.pop(0) if len(replies) > 1 else replies[0]
            asyncio.get_running_loop().call_soon(
                controller._handle_notification, MagicMock(), report(0xFF, head, foot)
            )

    controller._write_gatt_with_retry.side_effect = write


@pytest.fixture
def mock_jensen_config_entry_data() -> dict:
    """Return mock config entry data for Jensen bed."""
    return {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
        CONF_NAME: "Jensen Test Bed",
        CONF_BED_TYPE: BED_TYPE_JENSEN,
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_PREFERRED_ADAPTER: "auto",
    }


@pytest.fixture
def mock_jensen_config_entry(
    hass: HomeAssistant,
    mock_jensen_config_entry_data: dict,
    _shorten_mocked_config_timeout: None,
) -> MockConfigEntry:
    """Return a mock config entry for Jensen bed."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Jensen Test Bed",
        data=mock_jensen_config_entry_data,
        unique_id="AA:BB:CC:DD:EE:FF",
        entry_id="jensen_test_entry",
    )
    entry.add_to_hass(hass)
    return entry


def make_controller(hass: HomeAssistant | None = None) -> JensenController:
    """Build a controller whose writes are recorded instead of sent."""
    coordinator = MagicMock()
    coordinator.hass = hass
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.disable_angle_sensing = False
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 1
    coordinator.motor_pulse_delay_ms = 1
    controller = JensenController(coordinator)
    controller._write_gatt_with_retry = AsyncMock()
    controller.motor_pulse_settings = MagicMock(return_value=(1, 1))
    return controller


def written(controller: JensenController) -> list[bytes]:
    """Return every frame the controller wrote, in order."""
    mock = controller._write_gatt_with_retry
    assert isinstance(mock, AsyncMock)
    return [write_call.args[1] for write_call in mock.await_args_list]


class TestJensenController:
    """Controller setup and PIN handling."""

    async def test_default_pin_is_3060(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
        mock_coordinator_connected,
    ):
        """Test default PIN is 3060 when not configured."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        await coordinator.async_connect()

        assert coordinator.controller.control_characteristic_uuid == JENSEN_CHAR_UUID
        assert coordinator.controller._build_pin_unlock_command().hex() == "1e03000600"

    async def test_custom_pin_from_config(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry_data: dict,
        mock_coordinator_connected,
        _shorten_mocked_config_timeout: None,
    ):
        """Test custom PIN from config entry."""
        mock_jensen_config_entry_data[CONF_JENSEN_PIN] = "1234"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Jensen Test Bed",
            data=mock_jensen_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="jensen_test_entry_pin",
        )

        coordinator = AdjustableBedCoordinator(hass, entry)
        await coordinator.async_connect()

        assert coordinator.controller._build_pin_unlock_command().hex() == "1e01020304"

    def test_invalid_pin_falls_back_to_default(self, caplog: pytest.LogCaptureFixture):
        """A PIN without digits sends the default PIN."""
        controller = JensenController(MagicMock(), pin="abc")

        assert controller._build_pin_unlock_command().hex() == "1e03000600"
        assert "Invalid Jensen PIN" in caplog.text

    def test_rejected_pin_is_logged(self, caplog: pytest.LogCaptureFixture):
        """The bed's PIN reply warns when it did not unlock."""
        controller = make_controller()

        controller._handle_notification(MagicMock(), bytearray([0x1E, 0x01]))
        assert "rejected the configured PIN" not in caplog.text

        controller._handle_notification(MagicMock(), bytearray([0x1E, 0x00]))
        assert "rejected the configured PIN" in caplog.text


class TestJensenWriteMode:
    """The app writes without response."""

    @pytest.mark.parametrize(
        ("properties", "expected_response"),
        [
            (["write", "write-without-response", "notify"], False),
            (["write-without-response", "notify"], False),
            (["write", "notify"], True),
        ],
    )
    async def test_write_mode_follows_characteristic(
        self, properties: list[str], expected_response: bool
    ):
        """Write without response unless the characteristic only supports writes."""
        characteristic = MagicMock()
        characteristic.uuid = JENSEN_CHAR_UUID
        characteristic.properties = properties
        service = MagicMock()
        service.uuid = "00001234-0000-1000-8000-00805f9b34fb"
        service.characteristics = [characteristic]
        controller = make_controller()
        client = controller._coordinator.client
        client.is_connected = True
        client.services = [service]
        client.start_notify = AsyncMock()
        controller.read_positions = AsyncMock()

        await controller.start_notify(None)

        pin_write = controller._write_gatt_with_retry.await_args_list[0]
        assert pin_write.args == (JENSEN_CHAR_UUID, jmc.pin("3060"))
        assert pin_write.kwargs["response"] is expected_response


class TestJensenNotificationStartup:
    """Test Jensen notification startup behavior."""

    async def test_start_notify_sends_pin_then_read_position(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Callback-less startup still unlocks and warms up command acceptance."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()

        await coordinator.controller.start_notify(None)

        calls = mock_bleak_client.write_gatt_char.call_args_list
        assert calls[0].args == (JENSEN_CHAR_UUID, jmc.pin("3060"))
        assert calls[1].args == (JENSEN_CHAR_UUID, READ_POSITION)
        assert calls[0].kwargs == {"response": False}

    async def test_start_notify_waits_for_read_position_response(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """No later operation can inherit the warm-up query's response."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char = AsyncMock()

        notify_task = asyncio.create_task(coordinator.controller.start_notify(None))
        await asyncio.sleep(0)

        assert not notify_task.done()
        assert mock_bleak_client.write_gatt_char.call_args_list[-1].args == (
            JENSEN_CHAR_UUID,
            READ_POSITION,
        )

        coordinator.controller._handle_notification(MagicMock(), report(0xFF, 30000, 30000))
        await notify_task

    async def test_start_notify_continues_without_warmup_response(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        caplog: pytest.LogCaptureFixture,
    ):
        """A missing warm-up response must not prevent command startup."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        await coordinator.async_connect()
        mock_bleak_client.write_gatt_char = AsyncMock()

        await coordinator.controller.start_notify(None)

        mock_bleak_client.start_notify.assert_awaited()
        assert "Timeout waiting for Jensen warm-up position response" in caplog.text

    async def test_start_notify_none_keeps_position_updates_ignored(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
    ):
        """Callback-less startup does not publish positions."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        await coordinator.async_connect()

        await coordinator.controller.start_notify(None)
        coordinator.controller._handle_notification(MagicMock(), report(0x00, 30400, 29700))

        assert coordinator.controller._notify_callback is None
        assert coordinator._position_data == {}


class TestJensenCoordinatorAuthRefresh:
    """Test command paths refresh the controller's auth first."""

    async def test_refresh_auth_sends_pin(self, hass: HomeAssistant, mock_jensen_config_entry):
        """Jensen re-sends its PIN unlock on a reused link."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        controller = JensenController(coordinator)
        with patch.object(controller, "send_pin", new=AsyncMock()) as send_pin:
            await controller.async_refresh_auth()
        send_pin.assert_awaited_once_with()

    async def test_async_execute_controller_command_refreshes_pin(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
    ):
        """Test coordinator refreshes Jensen PIN before controller command execution."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._controller = make_controller_mock()
        coordinator._controller.async_refresh_auth = AsyncMock()
        coordinator._controller.command_called = AsyncMock()

        async def _command_fn(_controller):
            await _controller.command_called()

        await coordinator.async_execute_controller_command(_command_fn, cancel_running=False)

        coordinator._controller.assert_has_calls(
            [call.async_refresh_auth(), call.command_called()],
            any_order=False,
        )

    async def test_async_stop_command_refreshes_pin(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
    ):
        """Test coordinator refreshes Jensen PIN before stop command execution."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._controller = make_controller_mock()
        coordinator._controller.async_refresh_auth = AsyncMock()
        coordinator._controller.stop_all = AsyncMock()

        await coordinator.async_stop_command()

        refresh_idx = coordinator._controller.mock_calls.index(call.async_refresh_auth())
        stop_all_idx = coordinator._controller.mock_calls.index(call.stop_all())
        assert refresh_idx < stop_all_idx

    async def test_async_stop_command_continues_when_auth_refresh_fails(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
    ):
        """Test stop still runs when Jensen auth refresh raises an error."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._controller = MagicMock()
        coordinator._controller.async_refresh_auth = AsyncMock(side_effect=BleakError("PIN failed"))
        coordinator._controller.stop_all = AsyncMock()

        await coordinator.async_stop_command()

        coordinator._controller.async_refresh_auth.assert_awaited_once()
        coordinator._controller.stop_all.assert_awaited_once()

    async def test_async_seek_position_uses_direct_control(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
    ):
        """Seeks go straight to the go-to command after refreshing the PIN."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        coordinator._client = MagicMock()
        coordinator._client.is_connected = True
        coordinator._controller = make_controller_mock()
        coordinator._controller.async_refresh_auth = AsyncMock()
        coordinator._controller.supports_direct_position_control = True
        coordinator._controller.angle_to_native_position = MagicMock(return_value=55)
        coordinator._controller.set_motor_position = AsyncMock()

        move = AsyncMock()
        await coordinator.async_seek_position(
            "back", 20.0, lambda c: move(c), lambda c: move(c), lambda c: move(c)
        )

        refresh_idx = coordinator._controller.mock_calls.index(call.async_refresh_auth())
        set_position_idx = coordinator._controller.mock_calls.index(
            call.set_motor_position("back", 55)
        )
        assert refresh_idx < set_position_idx
        move.assert_not_awaited()


class TestJensenConfig:
    """Config report decoding."""

    async def _query(self, controller: JensenController, config: bytes) -> None:
        controller._coordinator.client.is_connected = True
        task = asyncio.create_task(controller.query_config())
        await asyncio.sleep(0)
        controller._handle_notification(MagicMock(), bytearray(config))
        await task

    async def test_issue_631_config(self):
        """The #631 JMC400 reports head and foot massage on box type 1."""
        controller = make_controller()

        await self._query(controller, bytes.fromhex("0a0503080175"))

        assert controller.has_massage_head and controller.has_massage_foot
        assert not controller.supports_lights
        assert not controller.has_fan
        assert controller._box_type == 1
        assert controller.memory_slot_count == 4
        assert controller.massage_intensity_zones == ["head", "foot", "wave"]
        assert controller.supports_massage_intensity_control

    async def test_config_bytes_are_read_as_hex_text(self):
        """A report byte of 16 means flags 0x16, the way the app reads it."""
        controller = make_controller()

        await self._query(controller, bytes([0x0A, 0x00, 16, 0x00, 0x04, 0x00]))

        assert controller._features == (
            JensenFeatureFlags.MASSAGE_FOOT | JensenFeatureFlags.LIGHT | JensenFeatureFlags.FAN
        )
        assert controller.uses_device_memory
        assert controller.memory_slot_count == 1

    async def test_under_bed_flag_drives_the_single_light(self):
        """The app drives every light kind through the same output."""
        controller = make_controller()

        await self._query(controller, bytes([0x0A, 0x00, 40, 0x00, 0x01, 0x00]))

        assert controller._features == JensenFeatureFlags.LIGHT_UNDERBED
        assert controller.supports_lights
        assert controller.supports_light_level_control
        assert not controller.supports_under_bed_lights

    async def test_full_features_assumed_on_timeout(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
        mock_coordinator_connected,
    ):
        """Without a config reply or a stored one, every feature stays available."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        await coordinator.async_connect()

        controller = coordinator.controller
        assert controller.supports_lights is True
        assert controller.has_massage is True
        assert controller.has_fan is True
        assert controller.memory_slot_count == 4
        assert controller.capability_snapshot() is None
        assert "capabilities" not in mock_jensen_config_entry.data

    async def test_stored_config_is_used_on_timeout(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry,
        mock_coordinator_connected,
    ):
        """An unanswered request keeps the last report instead of guessing."""
        hass.config_entries.async_update_entry(
            mock_jensen_config_entry,
            data={
                **mock_jensen_config_entry.data,
                "capabilities": {"jensen": {"features": 0x01, "box_type": 4}},
            },
        )
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        await coordinator.async_connect()

        controller = coordinator.controller
        assert controller.has_massage_head
        assert not controller.has_fan
        assert not controller.supports_lights
        assert controller.memory_slot_count == 1

    async def test_changed_report_is_persisted(
        self, hass: HomeAssistant, mock_jensen_config_entry
    ):
        """A new report is stored once, so the entry reload rebuilds entities."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        controller = make_controller()
        await self._query(controller, bytes.fromhex("0a0503080175"))
        coordinator._controller = controller

        with patch.object(
            hass.config_entries,
            "async_update_entry",
            wraps=hass.config_entries.async_update_entry,
        ) as update_entry:
            coordinator._persist_capability_snapshot()
            coordinator._persist_capability_snapshot()

        update_entry.assert_called_once()
        # Not loaded here, so no listener could consume a deferred reload.
        assert not coordinator._pending_capability_reload
        assert mock_jensen_config_entry.data["capabilities"]["jensen"] == {
            "features": 0x03,
            "box_type": 1,
        }


    async def test_runtime_report_defers_the_reload(
        self, hass: HomeAssistant, mock_jensen_config_entry
    ):
        """A report found while loaded reloads after the command, not during it."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
        hass.data.setdefault(DOMAIN, {})[mock_jensen_config_entry.entry_id] = coordinator
        controller = make_controller()
        await self._query(controller, bytes.fromhex("0a0503080175"))
        coordinator._controller = controller

        coordinator._persist_capability_snapshot()

        assert coordinator._pending_capability_reload
        assert coordinator.consume_internal_entry_update(mock_jensen_config_entry)
        assert mock_jensen_config_entry.data["capabilities"]["jensen"]["box_type"] == 1


    def test_snapshot_sets_capabilities_before_the_report(self):
        """A stored report drives capabilities until this connection's report."""
        controller = JensenController(
            make_controller()._coordinator,
            capability_snapshot={"features": 0x10, "box_type": 4},
        )

        assert controller.has_fan
        assert not controller.has_massage
        assert controller.memory_slot_count == 1

    async def test_offline_side_mints_from_the_stored_report(
        self, hass: HomeAssistant, mock_jensen_config_entry
    ):
        """An unreachable side with a stored report still gets its entities."""
        hass.config_entries.async_update_entry(
            mock_jensen_config_entry,
            data={
                **mock_jensen_config_entry.data,
                "capabilities": {"jensen": {"features": 0x04, "box_type": 1}},
            },
        )
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)

        await coordinator.async_prime_offline_controller()

        controller = coordinator.capability_controller
        assert isinstance(controller, JensenController)
        assert controller.supports_lights
        assert not controller.has_fan

    async def test_offline_side_without_a_report_is_not_minted(
        self, hass: HomeAssistant, mock_jensen_config_entry
    ):
        """Without a stored report there is nothing safe to build entities from."""
        coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)

        await coordinator.async_prime_offline_controller()

        assert coordinator.capability_controller is None


class TestJensenPositionParsing:
    """Position reports from the #631 support bundle."""

    def test_reports_are_little_endian_and_calibrated(self):
        """Head rises with its value, foot falls; both map to 0-100 %."""
        controller = make_controller()
        callback = MagicMock()
        controller._notify_callback = callback

        controller._handle_notification(MagicMock(), bytearray.fromhex("10ff1e771575"))

        assert controller._raw_positions == (30494, 29973)
        assert controller._motion_state == 0xFF
        back = callback.call_args_list[0].args
        legs = callback.call_args_list[1].args
        assert back[0] == "back"
        assert back[1] == pytest.approx((30494 - 30000) / 804 * 100)
        assert legs[0] == "legs"
        assert legs[1] == pytest.approx((29973 - 30000) / (29369 - 30000) * 100)

    def test_foot_raising_increases_percentage(self):
        """Bundle frames while the foot rises report a growing legs value."""
        controller = make_controller()
        callback = MagicMock()
        controller._notify_callback = callback

        for frame in ("1010e477fe74", "1010e477e774", "1010e477d274", "1010e477bc74"):
            controller._handle_notification(MagicMock(), bytearray.fromhex(frame))

        legs = [c.args[1] for c in callback.call_args_list if c.args[0] == "legs"]
        assert legs == sorted(legs)
        assert legs[-1] > legs[0]

    @pytest.mark.parametrize(
        ("head", "foot", "back_pct", "legs_pct"),
        [
            (HEAD_POS_FLAT, FOOT_POS_FLAT, 0.0, 0.0),
            (HEAD_POS_MAX, FOOT_POS_MAX, 100.0, 100.0),
            (29000, 31000, 0.0, 0.0),
            (31500, 29000, 100.0, 100.0),
        ],
    )
    def test_calibration_anchors_and_clamping(self, head, foot, back_pct, legs_pct):
        """Anchors map to 0 and 100 %, and values beyond them clamp."""
        controller = make_controller()
        callback = MagicMock()
        controller._notify_callback = callback

        controller._handle_notification(MagicMock(), report(0x00, head, foot))

        assert callback.call_args_list == [call("back", back_pct), call("legs", legs_pct)]

    def test_short_report_is_ignored(self):
        """A truncated 0x10 frame is not treated as a position."""
        controller = make_controller()

        controller._handle_notification(MagicMock(), bytearray([0x10, 0x00, 0x30]))

        assert controller._raw_positions is None

    def test_notification_signals_waiter_before_callback(self):
        """A callback failure must not hide a received position response."""
        controller = make_controller()
        controller._position_received = asyncio.Event()
        controller._notify_callback = MagicMock(side_effect=RuntimeError("callback failed"))

        with pytest.raises(RuntimeError, match="callback failed"):
            controller._handle_notification(MagicMock(), report(0xFF, 30000, 30000))

        assert controller._position_received.is_set()

    async def test_read_positions_waits_for_notification_response(self):
        """The query is incomplete until its asynchronous position frame arrives."""
        controller = make_controller()
        controller._coordinator.client.is_connected = True
        controller._notify_callback = MagicMock()

        read_task = asyncio.create_task(controller.read_positions())
        await asyncio.sleep(0)

        assert written(controller) == [READ_POSITION]
        assert not read_task.done()

        controller._handle_notification(MagicMock(), report(0xFF, 30000, 30000))
        await read_task

        assert controller._position_received is None
        assert controller._notify_callback.call_count == 2

    async def test_read_positions_serializes_overlapping_queries(self):
        """Each overlapping reader must wait for its own position response."""
        controller = make_controller()
        controller._send_position_query = AsyncMock(return_value=True)

        first_read = asyncio.create_task(controller.read_positions())
        await asyncio.sleep(0)
        second_read = asyncio.create_task(controller.read_positions())
        await asyncio.sleep(0)

        controller._send_position_query.assert_awaited_once()
        controller._handle_notification(MagicMock(), report(0xFF, 30000, 30000))
        await first_read
        await asyncio.sleep(0)

        assert controller._send_position_query.await_count == 2
        assert not second_read.done()

        controller._handle_notification(MagicMock(), report(0xFF, 30000, 30000))
        await second_read

    async def test_read_positions_times_out_without_notification_response(
        self,
        _shorten_mocked_config_timeout: None,
    ):
        """A missing response must not block serialized controller operations."""
        controller = make_controller()
        controller._coordinator.client.is_connected = True

        with pytest.raises(TimeoutError):
            await controller.read_positions()

        assert controller._position_received is None

    async def test_read_positions_raises_when_query_fails(self):
        """A failed query must not look like a successful position refresh."""
        controller = make_controller()
        controller._send_position_query = AsyncMock(return_value=False)

        with pytest.raises(ConnectionError, match="Failed to send Jensen position query"):
            await controller.read_positions()

    async def test_send_position_query_handles_disconnect_during_write(self):
        """A disconnect race follows the explicit failed-query path."""
        controller = make_controller()
        controller._coordinator.client.is_connected = True
        controller._write_gatt_with_retry = AsyncMock(side_effect=ConnectionError("gone"))

        assert await controller._send_position_query() is False


class TestJensenHeldMovement:
    """Held controls repeat their frame and always release with STOP."""

    @pytest.mark.parametrize(
        ("method", "frame"),
        [
            ("move_head_up", jmc.motion(True, None)),
            ("move_back_down", jmc.motion(False, None)),
            ("move_legs_up", jmc.motion(None, True)),
            ("move_feet_down", jmc.motion(None, False)),
        ],
    )
    async def test_held_move_ends_with_stop(self, method: str, frame: bytes):
        """The motion frame repeats, then STOP follows."""
        controller = make_controller()
        controller.motor_pulse_settings = MagicMock(return_value=(4, 300))

        await getattr(controller, method)()

        assert written(controller) == [frame, STOP]
        motion_write = controller._write_gatt_with_retry.await_args_list[0]
        assert motion_write.kwargs["repeat_count"] == 4
        assert motion_write.kwargs["repeat_delay_ms"] == 300

    async def test_stop_sent_when_held_move_fails(self):
        """A failed motion write still releases the motor."""
        controller = make_controller()
        controller._write_gatt_with_retry.side_effect = [BleakError("drop"), None]

        with pytest.raises(BleakError):
            await controller.move_head_up()

        assert written(controller)[-1] == STOP

    @pytest.mark.parametrize(
        ("first", "second", "frame"),
        [
            (("back", True), ("legs", True), "101100000000"),
            (("legs", False), ("back", True), "102100000000"),
            (("back", False), ("legs", True), "101200000000"),
            (("back", False), ("legs", False), "102200000000"),
        ],
    )
    async def test_simultaneous_movement(self, first, second, frame):
        """Back and legs combine into one motion frame for the requested time."""
        controller = make_controller()
        controller.motor_pulse_settings = MagicMock(return_value=(4, 300))

        await controller.move_simultaneously(*first, *second, duration_ms=900)

        assert [f.hex() for f in written(controller)] == [frame, "100000000000"]
        assert controller._write_gatt_with_retry.await_args_list[0].kwargs["repeat_count"] == 4

    async def test_simultaneous_movement_rejects_other_axes(self):
        """Only back and legs can be combined."""
        controller = make_controller()

        assert controller.simultaneous_movement_axes == ("back", "legs")
        with pytest.raises(ValueError, match="back and legs"):
            await controller.move_simultaneously("back", True, "head", True)


@pytest.mark.usefixtures("_fast_movement_monitor")
class TestJensenMovementMonitoring:
    """Autonomous moves hold the command until reports show they finished."""

    async def _run(self, controller: JensenController, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        await asyncio.sleep(0)
        return task

    async def test_flat_waits_through_reports_until_idle(self):
        """Ack first, initial value held, then intermediate and final reports."""
        controller = make_controller()
        controller._coordinator.client.is_connected = True
        callback = MagicMock()
        controller._notify_callback = callback
        controller._raw_positions = (30600, 29500)

        task = await self._run(controller, controller.preset_flat())
        assert written(controller)[0] == FLAT
        assert not task.done()

        # The first report may just restate the start; it does not end the move.
        controller._handle_notification(MagicMock(), report(0x00, 30600, 29500))
        await asyncio.sleep(0.02)
        assert not task.done()

        for head, foot in ((30400, 29700), (30100, 29950)):
            controller._handle_notification(MagicMock(), report(0x81, head, foot))
            await asyncio.sleep(0.01)
            assert not task.done()

        reply_to_reads(controller, (30000, 30000))
        controller._handle_notification(MagicMock(), report(0x00, 30000, 30000))
        await asyncio.sleep(0.01)
        assert not task.done()  # a changed position still counts as movement
        controller._handle_notification(MagicMock(), report(0x00, 30000, 30000))
        await task

        # The settled move ends with two agreeing measured reads.
        assert written(controller)[-2:] == [READ_POSITION] * 2

        assert STOP not in written(controller)
        legs = [c.args[1] for c in callback.call_args_list if c.args[0] == "legs"]
        assert legs[0] > legs[-1] == 0.0

    async def test_move_ends_when_reports_stop(self, monkeypatch: pytest.MonkeyPatch):
        """Silence after movement leads to settle reads, not an immediate finish."""
        monkeypatch.setattr(f"{JENSEN_MODULE}._POSITION_RESPONSE_TIMEOUT", 5.0)
        controller = make_controller()
        controller._coordinator.client.is_connected = True
        controller._raw_positions = (30000, 30000)

        task = await self._run(controller, controller.set_motor_position("back", 12))
        controller._handle_notification(MagicMock(), report(0x00, 30100, 30000))
        await asyncio.sleep(0.2)

        assert written(controller)[-1] == READ_POSITION
        assert not task.done()
        reply_to_reads(controller, (30100, 30000))
        controller._handle_notification(MagicMock(), report(0xFF, 30100, 30000))
        await task

    async def test_quiet_bed_is_read_until_it_settles(self):
        """Issue #631: reports pause mid-flat, so reads continue until two agree."""
        controller = make_controller()
        callback = MagicMock()
        controller._notify_callback = callback
        controller._raw_positions = (30250, 29600)
        reply_to_reads(
            controller, (30062, 29784), (30033, 29813), (30000, 30000), (30000, 30000)
        )

        task = await self._run(controller, controller.preset_flat())
        for head, foot in ((30224, 29629), (30198, 29652), (30175, 29675)):
            controller._handle_notification(MagicMock(), report(0x81, head, foot))
            await asyncio.sleep(0.01)
        await task

        reads = [f for f in written(controller) if f == READ_POSITION]
        assert len(reads) == 4
        assert callback.call_args_list[-2:] == [call("back", 0.0), call("legs", 0.0)]
        assert STOP not in written(controller)

    async def test_long_sweep_is_read_until_it_settles(self):
        """Issue #631: a full head sweep takes about 20 s of changing reads."""
        controller = make_controller()
        callback = MagicMock()
        controller._notify_callback = callback
        controller._raw_positions = (30000, 29490)
        climb = [(30106 + 21 * step, 29490) for step in range(26)]
        reply_to_reads(controller, *climb, (30643, 29490), (30643, 29490))

        await controller.set_motor_position("back", 80)

        reads = [f for f in written(controller) if f == READ_POSITION]
        assert len(reads) == len(climb) + 2
        assert callback.call_args_list[-2][0] == ("back", pytest.approx(80.0, abs=0.1))
        assert STOP not in written(controller)

    async def test_settle_reads_share_the_movement_bound(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ):
        """A position that never agrees ends at the movement bound with STOP."""
        monkeypatch.setattr(f"{JENSEN_MODULE}._MOVEMENT_FEEDBACK_TIMEOUT_SECONDS", 0.2)
        controller = make_controller()
        controller._raw_positions = (30000, 30000)
        reply_to_reads(controller, *((30000 + step, 30000) for step in range(1, 200)))

        await controller.preset_flat()

        reads = [f for f in written(controller) if f == READ_POSITION]
        assert 2 <= len(reads) < 199
        assert "still reported movement" in caplog.text
        assert written(controller)[-1] == STOP

    async def test_cancel_during_settle_reads_sends_stop(self):
        """Stop while settling still ends the move with STOP."""
        controller = make_controller()
        controller._raw_positions = (30000, 30000)
        reply_to_reads(controller, *((30000 + step, 30000) for step in range(1, 200)))

        task = await self._run(controller, controller.preset_flat())
        await asyncio.sleep(0.08)
        assert not task.done()
        controller._coordinator.cancel_command.set()

        with pytest.raises(asyncio.CancelledError):
            await task
        assert written(controller)[-1] == STOP

    async def test_no_movement_reported_ends_after_start_window(self):
        """A bed already at the target sends nothing; the command still finishes."""
        controller = make_controller()
        controller._send_position_query = AsyncMock(return_value=False)

        await controller.preset_flat()

        assert written(controller)[0] == FLAT

    async def test_cancel_sends_stop_and_propagates(self):
        """A stop or replacement request ends the move with STOP."""
        controller = make_controller()
        controller._raw_positions = (30500, 30000)

        task = await self._run(controller, controller.preset_flat())
        controller._handle_notification(MagicMock(), report(0x81, 30400, 30000))
        await asyncio.sleep(0)
        controller._coordinator.cancel_command.set()

        with pytest.raises(asyncio.CancelledError):
            await task
        assert written(controller)[-1] == STOP

    async def test_task_cancellation_sends_stop(self):
        """Task cancellation (reload, shutdown) still releases the motors."""
        controller = make_controller()

        task = await self._run(controller, controller.preset_flat())
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task
        assert written(controller)[-1] == STOP

    async def test_cancellation_survives_a_disconnected_stop(self):
        """A STOP that cannot reach the bed does not replace the cancellation."""
        controller = make_controller()
        stop_error = ConnectionError("Not connected to bed")
        controller._write_gatt_with_retry.side_effect = [None, stop_error]

        task = await self._run(controller, controller.preset_flat())
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task
        assert written(controller)[-1] == STOP

    async def test_bounded_timeout_releases_command(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ):
        """Endless movement reports cannot hold the command forever; the bed is stopped."""
        monkeypatch.setattr(f"{JENSEN_MODULE}._MOVEMENT_FEEDBACK_TIMEOUT_SECONDS", 0.1)
        controller = make_controller()

        async def keep_moving() -> None:
            head = 30000
            while True:
                head += 10
                controller._handle_notification(MagicMock(), report(0x81, head, 30000))
                await asyncio.sleep(0.01)

        mover = asyncio.create_task(keep_moving())
        try:
            await controller.preset_flat()
        finally:
            mover.cancel()

        assert "still reported movement" in caplog.text
        assert written(controller)[-1] == STOP

    async def test_disabled_angle_sensing_skips_monitoring(self):
        """With feedback disabled the frame is sent and the command returns."""
        controller = make_controller()
        controller._coordinator.disable_angle_sensing = True

        await controller.preset_flat()

        assert set(written(controller)) == {FLAT}


class TestJensenDirectPosition:
    """Go-to targets keep the other section where it is."""

    @pytest.mark.usefixtures("_fast_movement_monitor")
    async def test_target_preserves_other_axis(self):
        """Moving the back sends the measured foot back unchanged."""
        controller = make_controller()
        controller._coordinator.disable_angle_sensing = True
        controller._raw_positions = (30000, 29700)

        await controller.set_motor_position("back", 50)

        assert written(controller) == [jmc.goto(jmc.position(30402, 29700))]

    @pytest.mark.usefixtures("_fast_movement_monitor")
    async def test_legs_target_uses_falling_scale(self):
        """Raising the legs lowers the raw foot value."""
        controller = make_controller()
        controller._coordinator.disable_angle_sensing = True
        controller._raw_positions = (30300, 30000)

        await controller.set_motor_position("legs", 100)

        assert written(controller) == [jmc.goto(jmc.position(30300, FOOT_POS_MAX))]

    async def test_unknown_position_is_read_first(self):
        """Without a report, the current position is queried before moving."""
        controller = make_controller()
        controller._coordinator.disable_angle_sensing = True
        controller._coordinator.client.is_connected = True

        task = asyncio.create_task(controller.set_motor_position("legs", 0))
        await asyncio.sleep(0)
        assert written(controller) == [READ_POSITION]
        controller._handle_notification(MagicMock(), report(0xFF, 30500, 29600))
        await task

        assert written(controller)[-1] == jmc.goto(jmc.position(30500, FOOT_POS_FLAT))

    async def test_unknown_motor_is_rejected(self):
        """Only back/head and legs/feet exist."""
        controller = make_controller()

        with pytest.raises(ValueError, match="Unknown Jensen motor"):
            await controller.set_motor_position("tilt", 10)


class TestJensenMemory:
    """Device memory on box type 4, app-stored positions otherwise."""

    async def test_device_memory_slot(self):
        """Box type 4 saves and recalls its single device slot."""
        controller = make_controller()
        controller._coordinator.disable_angle_sensing = True
        controller._box_type = 4

        await controller.program_memory(1)
        await controller.preset_memory(1)

        assert written(controller) == [
            jmc.command(jmc.MEMORY_SAVE),
            jmc.command(jmc.MEMORY_RECALL),
        ]
        with pytest.raises(ValueError, match="one memory slot"):
            await controller.preset_memory(2)

    async def test_app_memory_is_saved_and_recalled(self, hass: HomeAssistant):
        """Other boxes store the measured position and replay it as a go-to."""
        controller = make_controller(hass)
        controller._coordinator.disable_angle_sensing = True
        controller._coordinator.client.is_connected = True
        controller._box_type = 1

        task = asyncio.create_task(controller.program_memory(3))
        await asyncio.sleep(0)
        assert written(controller) == [READ_POSITION]
        controller._handle_notification(MagicMock(), report(0xFF, 30771, 30000))
        await task

        # A new connection's controller loads the saved slot.
        reloaded = make_controller(hass)
        reloaded._coordinator.disable_angle_sensing = True
        reloaded._box_type = 1
        await reloaded.async_discover_capabilities()
        await reloaded.preset_memory(3)

        assert written(reloaded) == [bytes.fromhex("100433783075")]

    async def test_paired_sides_keep_their_own_slots(self, hass: HomeAssistant):
        """Concurrent saves on two beds cannot overwrite each other's slots."""
        left = make_controller(hass)
        right = make_controller(hass)
        right._coordinator.address = "AA:BB:CC:DD:EE:00"
        left._memory_slots = {1: (30100, 30000)}
        right._memory_slots = {1: (30200, 29900)}

        # Separate files: neither save reads and rewrites the other bed's slots.
        assert left._memory_store().key != right._memory_store().key
        await asyncio.gather(left._save_memory_slots(), right._save_memory_slots())

        for saved, expected in ((left, (30100, 30000)), (right, (30200, 29900))):
            reloaded = make_controller(hass)
            reloaded._coordinator.address = saved._coordinator.address
            await reloaded.async_discover_capabilities()
            assert reloaded._memory_slots == {1: expected}

    async def test_unreadable_slots_are_skipped(self, hass: HomeAssistant):
        """A damaged store entry cannot break setup; readable slots still load."""
        controller = make_controller(hass)
        await controller._memory_store().async_save(
            {"1": [30100, 30000], "2": "bad", "x": [1, 2], "3": [5]}
        )

        await controller.async_discover_capabilities()

        assert controller._memory_slots == {1: (30100, 30000)}

    async def test_unsaved_app_memory_is_rejected(self, hass: HomeAssistant):
        """Recalling an empty slot says so instead of moving."""
        controller = make_controller(hass)
        await controller.async_discover_capabilities()

        with pytest.raises(ValueError, match="has not been saved"):
            await controller.preset_memory(2)
        assert written(controller) == []

    async def test_app_memory_slot_range(self):
        """App-stored memory has four slots."""
        controller = make_controller()

        with pytest.raises(ValueError, match="slots are 1-4"):
            await controller.program_memory(5)


class TestJensenLightsAndFan:
    """Light and fan levels."""

    async def test_light_levels(self):
        """Level frames, on at the last level, and off."""
        controller = make_controller()
        controller._features = JensenFeatureFlags.LIGHT

        await controller.lights_on()
        await controller.set_light_level(4)
        await controller.lights_toggle()
        await controller.lights_toggle()

        assert [f.hex() for f in written(controller)] == [
            "13020a000000",
            "130204000000",
            "130200000032",
            "130204000000",
        ]
        assert published(*controller._coordinator.handle_controller_state_updates.call_args.args) == {"light_level": 4, "under_bed_lights_on": True}

    async def test_lights_require_feature(self):
        """Beds without a light raise instead of writing."""
        controller = make_controller()

        with pytest.raises(NotImplementedError):
            await controller.lights_on()
        assert not controller.supports_light_level_control

    async def test_fan_levels(self):
        """Fan level frames, with 0 turning it off."""
        controller = make_controller()
        controller._features = JensenFeatureFlags.FAN

        assert controller.supports_fan_level_control
        assert controller.fan_level_max == 10
        await controller.set_fan_level(12)
        await controller.set_fan_level(0)

        assert [f.hex() for f in written(controller)] == ["140a00000050", "140000000050"]

    async def test_fan_requires_feature(self):
        """Beds without a fan raise instead of writing."""
        controller = make_controller()

        assert not controller.supports_fan_level_control
        with pytest.raises(NotImplementedError):
            await controller.set_fan_level(3)


class TestJensenMassage:
    """Massage frames carry all three levels."""

    async def test_zone_levels_keep_the_other_zones(self):
        """Each change resends head, foot and wave together."""
        controller = make_controller()
        controller._features = JensenFeatureFlags.MASSAGE_HEAD | JensenFeatureFlags.MASSAGE_FOOT

        await controller.set_massage_intensity("head", 6)
        await controller.set_massage_intensity("wave", 10)
        await controller.set_massage_intensity("foot", 3)
        await controller.set_massage_intensity("head", 0)

        assert [f.hex() for f in written(controller)] == [
            "120600000000",
            "1206000a0000",
            "1206030a0000",
            "1200030a0000",
        ]
        state = published(*controller._coordinator.handle_controller_state_updates.call_args.args)
        assert state[massage_intensity("wave")] == 10

    async def test_toggles(self):
        """Toggles switch a zone between level 5 and off."""
        controller = make_controller()
        controller._features = JensenFeatureFlags.MASSAGE_HEAD | JensenFeatureFlags.MASSAGE_FOOT

        await controller.massage_head_toggle()
        await controller.massage_foot_toggle()
        await controller.massage_toggle()
        await controller.massage_toggle()

        assert [f.hex() for f in written(controller)] == [
            "120500000000",
            "120505000000",
            "120000000000",
            "120505000000",
        ]

    async def test_massage_changes_are_published(self):
        """The level sliders refresh after toggles and off, not just their own writes."""
        controller = make_controller()
        controller._features = JensenFeatureFlags.MASSAGE_HEAD
        publish = controller._coordinator.handle_controller_state_updates

        await controller.massage_head_toggle()
        assert published(*publish.call_args.args)[massage_intensity("head")] == 5

        await controller.massage_off()
        assert published(*publish.call_args.args)[massage_intensity("head")] == 0

    async def test_massage_requires_feature(self):
        """Beds without massage raise instead of writing."""
        controller = make_controller()

        with pytest.raises(NotImplementedError):
            await controller.massage_toggle()
        with pytest.raises(ValueError, match="Unknown Jensen massage zone"):
            await controller.set_massage_intensity("lumbar", 1)


class TestJensenEntities:
    """Entities follow the config report."""

    async def test_fan_slider_removed_when_report_has_no_fan(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry_data: dict,
        mock_coordinator_connected,
        enable_custom_integrations,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """Fan and light sliders from the fallback go away once the bed reports neither."""
        del mock_coordinator_connected, enable_custom_integrations
        from homeassistant.helpers import entity_registry as er

        async def reported_config(self: JensenController) -> None:
            self._features = JensenFeatureFlags.MASSAGE_HEAD
            self._box_type = 1
            self._config_loaded = True

        monkeypatch.setattr(JensenController, "query_config", reported_config)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Jensen Test Bed",
            data=mock_jensen_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="jensen_stale_fan_entry",
        )
        entry.add_to_hass(hass)
        registry = er.async_get(hass)
        for key in ("fan_level", "light_level"):
            registry.async_get_or_create(
                "number", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}", config_entry=entry
            )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for key in ("fan_level", "light_level"):
            assert registry.async_get_entity_id("number", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}") is None

    async def test_config_driven_entities(
        self,
        hass: HomeAssistant,
        mock_jensen_config_entry_data: dict,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """Fan, light, massage and four app-stored memory slots are exposed."""
        del mock_coordinator_connected, enable_custom_integrations

        async def reported_config(self: JensenController) -> None:
            self._features = (
                JensenFeatureFlags.FAN
                | JensenFeatureFlags.LIGHT
                | JensenFeatureFlags.MASSAGE_HEAD
            )
            self._box_type = 1
            self._config_loaded = True

        monkeypatch.setattr(JensenController, "query_config", reported_config)
        mock_jensen_config_entry_data[CONF_HAS_MASSAGE] = True
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Jensen Test Bed",
            data=mock_jensen_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="jensen_entities_entry",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)

        def entity_id(domain: str, key: str) -> str | None:
            return registry.async_get_entity_id(domain, DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}")

        for key in ("fan_level", "light_level", "massage_head_intensity", "massage_wave_intensity"):
            assert entity_id("number", key) is not None, key
        assert entity_id("number", "massage_foot_intensity") is None
        assert entity_id("button", "preset_memory_4") is not None
        assert entity_id("button", "program_memory_4") is not None
        assert entity_id("button", "preset_memory_5") is None

        fan = entity_id("number", "fan_level")
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "number", "set_value", {"entity_id": fan, "value": 5}, blocking=True
        )
        await hass.async_block_till_done()

        frames = [c.args[1] for c in mock_bleak_client.write_gatt_char.call_args_list]
        assert bytes.fromhex("140500000050") in frames
        state = hass.states.get(fan)
        assert state is not None and float(state.state) == 5


@pytest.mark.parametrize("massage", [True, False])
async def test_a_jmc400_set_up_through_the_family_row_keeps_its_massage_buttons(
    hass: HomeAssistant,
    mock_jensen_config_entry_data: dict,
    mock_coordinator_connected,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
    massage: bool,
):
    """The family row's form is drawn for Svane, so the JMC400 route asks massage itself."""
    from unittest.mock import AsyncMock as _AsyncMock
    from unittest.mock import patch as _patch

    from homeassistant.helpers import entity_registry as er

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.const import BED_TYPE_SVANE

    del mock_coordinator_connected, enable_custom_integrations

    async def reported_config(self: JensenController) -> None:
        self._features = JensenFeatureFlags.MASSAGE_HEAD
        self._box_type = 1
        self._config_loaded = True

    monkeypatch.setattr(JensenController, "query_config", reported_config)
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    # What the generic form saves for the family row, which Svane's profile owns.
    flow._manual_data = {
        **mock_jensen_config_entry_data,
        CONF_BED_TYPE: BED_TYPE_SVANE,
        CONF_HAS_MASSAGE: False,
    }
    result = await flow.async_step_jensen_family({"choice": "jensen_jmc400"})
    assert result["step_id"] == "profile_questions"
    with _patch.object(flow, "_finish_with_verify", new=_AsyncMock()) as finish:
        await flow.async_step_profile_questions({CONF_HAS_MASSAGE: massage})
    saved = finish.call_args.args[0]
    assert saved[CONF_BED_TYPE] == BED_TYPE_JENSEN
    assert saved[CONF_HAS_MASSAGE] is massage

    entry = MockConfigEntry(
        domain=DOMAIN, title="Jensen Test Bed", data=saved, unique_id="AA:BB:CC:DD:EE:FF"
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    massage_buttons = [
        item.unique_id
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if item.domain == "button" and "_massage_" in item.unique_id
    ]
    assert bool(massage_buttons) is massage


async def test_support_bundle_never_contains_the_pin(
    hass: HomeAssistant,
    mock_jensen_config_entry_data: dict,
    mock_coordinator_connected,
    _shorten_mocked_config_timeout: None,
) -> None:
    """The PIN frame is in no trace, log line or notification of a bundle (PRIV-1)."""
    mock_jensen_config_entry_data[CONF_JENSEN_PIN] = "8264"
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=mock_jensen_config_entry_data,
        unique_id="AA:BB:CC:DD:EE:FF",
        entry_id="jensen_bundle_entry",
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    logs = async_setup_support_logs(hass)
    with logs.capture_debug():
        await coordinator.async_connect()
        await coordinator.async_execute_controller_command(lambda _controller: asyncio.sleep(0))
    pin_frame = jmc.pin("8264")
    # The bed echoes nothing secret, but a capture records whatever it receives.
    reply = {"characteristic": JENSEN_CHAR_UUID, "timestamp": "t", "data_hex": "1e01"}
    capture = DiagnosticReport(
        metadata={},
        device={"address": entry.data[CONF_ADDRESS]},
        advertisement=None,
        advertisements_by_source=[],
        detection={},
        gatt_services=[],
        gatt_summary={},
        device_information={},
        notifications=[reply],
        notification_summary={},
        adapter_details={},
        connection_history={},
        connection_attempt_details=[],
        command_trace=list(coordinator.command_trace),
        errors=[],
    )
    with (
        patch.object(BLEDiagnosticRunner, "run_diagnostics", new=AsyncMock(return_value=capture)),
        patch(
            "custom_components.adjustable_bed.support_bundle.bluetooth.async_current_scanners",
            return_value=[],
        ),
    ):
        report = await generate_support_bundle(
            hass,
            address=entry.data[CONF_ADDRESS],
            capture_duration=0,
            include_logs=True,
            coordinator=coordinator,
            entry=entry,
        )

    assert sum(
        trace["payload"]["hex"] == "**REDACTED**" for trace in report["command_trace"]
    ) >= 2, "the PIN was sent on connect and before the command"
    assert any("GATT write to" in log["message"] for log in report["recent_logs"])
    dumped = json.dumps(report)
    assert pin_frame.hex() not in dumped
    assert re.search(r"(?<!\d)8264(?!\d)", dumped) is None


# Jensen 2.0.37 getComfortMode, TV020-TV067: the frames and the delay before each.
COMFORT_FRAMES = [
    "108100000000", "12000000000a", "100475eeea60", "100475ee740e", "130204000a02", "12010000000a",
    "130200000a02", "12010100000a", "1201010a000a", "12010105000a", "12010105000a", "12020205000a",
    "12030305000a", "12040405000a", "12050505000a", "100476f7740e", "100476f70100", "12050505000a",
    "12060505000a", "12070505000a", "12080505000a", "12090505000a", "120a0505000a", "12090505000a",
    "12080505000a", "12070505000a", "12060505000a", "12050505000a", "12050505000a", "12050605000a",
    "12050705000a", "12050805000a", "12050905000a", "12050a05000a", "12050905000a", "12050805000a",
    "12050705000a", "12050505000a", "12050501000a", "12050505000a", "100401000100", "12050500000a",
    "12020200000a", "10040100ea60", "130206000a02", "12000000000a", "130200000a02", "108100000000",
]
COMFORT_DELAYS = [
    0, 100, 3000, 10000, 10000, 1000, 10000, 10000, 12000, 400, 400, 400, 400, 5000, 100,
    14900, 400, 400, 400, 400, 400, 5000, 400, 400, 400, 400, 500, 400, 400, 400, 400, 500,
    5000, 400, 400, 400, 5000, 5000, 60000, 35000, 10000, 10000, 14000, 6000, 5000, 100,
    100, 100,
]


def record_pauses(controller: JensenController, *, cancel_after: int | None = None) -> list[int]:
    """Replace the sequence pause; optionally request a new command after N pauses."""
    pauses: list[int] = []

    async def pause(delay_ms: int) -> None:
        pauses.append(delay_ms)
        if cancel_after is not None and len(pauses) >= cancel_after:
            raise asyncio.CancelledError

    controller._sequence_pause = pause
    return pauses


class TestJensenComfortProgram:
    """Box type 2 lists the app's Comfort favourite."""

    @pytest.mark.parametrize("box_type", [None, 0, 1, 2, 3, 4, 5])
    def test_comfort_button_only_on_box_type_2(self, box_type):
        controller = make_controller()
        controller._box_type = box_type
        keys = [spec.key for spec in controller.controller_button_specs]
        assert keys == (["jensen_comfort_program"] if box_type == 2 else [])

    async def test_box_type_2_runs_the_app_sequence(self):
        controller = make_controller()
        controller._coordinator.disable_angle_sensing = True
        controller._box_type = 2
        pauses = record_pauses(controller)
        spec = controller.controller_button_specs[0]
        assert spec.name == "Comfort program"
        await spec.press_fn(controller)
        assert [frame.hex() for frame in written(controller)] == COMFORT_FRAMES
        assert pauses == [delay for delay in COMFORT_DELAYS if delay]
        assert sum(COMFORT_DELAYS) == 245400
        # The last frames switch the light and massage off before going flat.
        state = published(*controller._coordinator.handle_controller_state_updates.call_args_list[-1].args)
        assert state == {"light_level": 0, "under_bed_lights_on": False}
        assert controller._massage_levels == {"head": 0, "foot": 0, "wave": 0}

    async def test_comfort_shows_the_massage_it_sends(self):
        controller = make_controller()
        controller._box_type = 2
        record_pauses(controller, cancel_after=9)
        with pytest.raises(asyncio.CancelledError):
            await controller.run_comfort_program()
        # Nine frames went out; the ninth is massage head 1, foot 1, wave 10.
        assert written(controller)[8].hex() == "1201010a000a"
        assert controller._massage_levels == {"head": 1, "foot": 1, "wave": 10}

    async def test_interrupted_comfort_sends_stop(self):
        controller = make_controller()
        controller._box_type = 2
        record_pauses(controller, cancel_after=3)
        with pytest.raises(asyncio.CancelledError):
            await controller.run_comfort_program()
        assert [frame.hex() for frame in written(controller)] == [
            *COMFORT_FRAMES[:3], jmc.command(jmc.STOP).hex(),
        ]


class TestJensenFavouriteLevels:
    """App-stored favourites replay the massage, fan and light levels saved with them."""

    async def _save(self, hass, *, massage=(5, 5, 0), fan=3, light=4, features=0x57):
        controller = make_controller(hass)
        controller._coordinator.disable_angle_sensing = True
        controller._coordinator.client.is_connected = True
        controller._box_type = 1
        controller._features = JensenFeatureFlags(features)
        controller._massage_levels = dict(zip(("head", "foot", "wave"), massage, strict=True))
        controller._fan_level, controller._light_level = fan, light
        task = asyncio.create_task(controller.program_memory(2))
        await asyncio.sleep(0)
        controller._handle_notification(MagicMock(), report(0xFF, 30771, 30000))
        await task
        reloaded = make_controller(hass)
        reloaded._coordinator.disable_angle_sensing = True
        reloaded._box_type = 1
        reloaded._features = JensenFeatureFlags(features)
        await reloaded.async_discover_capabilities()
        return reloaded

    async def test_favourite_replays_changed_levels_before_the_position(self, hass: HomeAssistant):
        controller = await self._save(hass)
        pauses = record_pauses(controller)
        await controller.preset_memory(2)
        assert [frame.hex() for frame in written(controller)] == [
            "120505000000", "140300000050", "130204000000", "100433783075",
        ]
        assert pauses == [800, 800, 800]
        assert controller._fan_level == 3 and controller._light_level == 4

    async def test_unchanged_levels_send_only_the_position(self, hass: HomeAssistant):
        controller = await self._save(hass, massage=(0, 0, 0), fan=0, light=0)
        pauses = record_pauses(controller)
        await controller.preset_memory(2)
        assert written(controller) == [bytes.fromhex("100433783075")]
        assert pauses == []

    async def test_replayed_light_off_uses_the_fixed_frame(self, hass: HomeAssistant):
        controller = await self._save(hass, massage=(0, 0, 0), fan=0, light=0)
        controller._light_level = 4
        record_pauses(controller)
        await controller.preset_memory(2)
        assert [frame.hex() for frame in written(controller)] == ["130200000032", "100433783075"]

    async def test_levels_of_absent_features_are_not_saved(self, hass: HomeAssistant):
        controller = await self._save(hass, features=0x01)
        assert controller._memory_accessories[2].fan is None
        assert controller._memory_accessories[2].light is None
        controller._fan_level, controller._light_level = 7, 7
        record_pauses(controller)
        await controller.preset_memory(2)
        assert [frame.hex() for frame in written(controller)] == ["120505000000", "100433783075"]

    async def test_position_only_slots_still_recall(self, hass: HomeAssistant):
        controller = make_controller(hass)
        controller._coordinator.disable_angle_sensing = True
        controller._box_type = 1
        await controller._memory_store().async_save({"1": [30771, 30000]})
        await controller.async_discover_capabilities()
        controller._massage_levels = {"head": 5, "foot": 5, "wave": 5}
        await controller.preset_memory(1)
        assert written(controller) == [bytes.fromhex("100433783075")]


async def test_comfort_lets_any_command_end_it_and_needs_box_type_2():
    controller = make_controller()
    controller._box_type = 2
    seen: list[bool] = []

    async def pause(_delay_ms: int) -> None:
        seen.append(controller.commands_share_timer)
        raise asyncio.CancelledError

    controller._sequence_pause = pause
    assert not controller.commands_share_timer
    with pytest.raises(asyncio.CancelledError):
        await controller.run_comfort_program()
    assert seen == [True] and not controller.commands_share_timer
    controller._box_type = 1
    with pytest.raises(ServiceValidationError):
        await controller.run_comfort_program()


async def test_sent_levels_survive_a_new_connection(hass: HomeAssistant):
    """The app keeps its last sent levels with the bed; favourites compare and save them."""
    first = make_controller(hass)
    first._features = JensenFeatureFlags(0x57)
    await first.set_light_level(4)
    await first.set_fan_level(3)
    await first.set_massage_intensity("head", 6)
    state = dict(first.persisted_app_state or {})
    assert state == {"massage": [6, 0, 0], "light": 4, "last_light": 4, "fan": 3}

    second = make_controller(hass)
    second._features = JensenFeatureFlags(0x57)
    second.restore_persisted_app_state(state)
    assert (second._light_level, second._fan_level) == (4, 3)
    assert second._massage_levels == {"head": 6, "foot": 0, "wave": 0}
    shown = published(*second._coordinator.handle_controller_state_updates.call_args.args)
    assert shown == {"light_level": 4, "under_bed_lights_on": True, "fan_level": 3}
    with pytest.raises(ValueError):
        second.restore_persisted_app_state({**state, "light": 11})


async def test_comfort_stop_runs_with_normal_queueing_and_bad_levels_are_rejected():
    controller = make_controller()
    controller._box_type = 2
    record_pauses(controller, cancel_after=1)
    during_stop: list[bool] = []
    send_stop = controller._send_stop

    async def stop() -> None:
        during_stop.append(controller.commands_share_timer)
        await send_stop()

    controller._send_stop = stop
    with pytest.raises(asyncio.CancelledError):
        await controller.run_comfort_program()
    assert during_stop == [False]
    with pytest.raises(ValueError):
        controller.restore_persisted_app_state({"massage": [0, 0, 0]})


async def test_comfort_keeps_the_levels_of_a_frame_that_did_not_go_out():
    controller = make_controller()
    controller._box_type = 2
    record_pauses(controller)

    async def write(_uuid, frame, *_args, **_kwargs) -> None:
        if frame.hex() == "1201010a000a":
            raise BleakError("write failed")

    controller._write_gatt_with_retry.side_effect = write
    with pytest.raises(BleakError):
        await controller.run_comfort_program()
    # The last delivered massage frame was head 1, foot 1, wave 0.
    assert controller._massage_levels == {"head": 1, "foot": 1, "wave": 0}


async def test_comfort_button_runs_through_home_assistant_on_a_box_type_2_bed(
    hass: HomeAssistant,
    mock_jensen_config_entry,
    mock_coordinator_connected,
    mock_bleak_client: MagicMock,
):
    """Setup reads box type 2, offers the Comfort button, and its press runs the program."""
    from custom_components.adjustable_bed.button import ControllerActionButton

    coordinator = AdjustableBedCoordinator(hass, mock_jensen_config_entry)
    write = mock_bleak_client.write_gatt_char.side_effect

    async def answer(char, data, *args, **kwargs):
        result = await write(char, data, *args, **kwargs) if write else None
        if bytes(data) == jmc.CONFIG_REQUEST:
            # The bed's configuration report: box type 2.
            asyncio.get_running_loop().call_soon(
                coordinator.controller._handle_notification,
                MagicMock(),
                bytearray.fromhex("0a0503080275"),
            )
        return result

    mock_bleak_client.write_gatt_char.side_effect = answer
    await coordinator.async_connect()
    controller = coordinator.controller
    assert isinstance(controller, JensenController)
    spec = next(s for s in controller.controller_button_specs if s.key == "jensen_comfort_program")
    pauses = record_pauses(controller)
    mock_bleak_client.write_gatt_char.reset_mock()
    await ControllerActionButton(coordinator, spec).async_press()
    sent = [bytes(c.args[1]).hex() for c in mock_bleak_client.write_gatt_char.call_args_list]
    assert sent[-len(COMFORT_FRAMES):] == COMFORT_FRAMES
    assert pauses == [delay for delay in COMFORT_DELAYS if delay]
    await coordinator.async_disconnect()
