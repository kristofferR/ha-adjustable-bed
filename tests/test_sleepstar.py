"""Tests for the SleepSpa S9000AI SLEEPSTAR protocol."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.sleepstar import (
    SleepStarCommands,
    SleepStarController,
    build_anti_snore_config,
    build_cb37_config_query,
    build_cb37_time,
    build_daily_report_query,
    build_environment_address_query,
    build_environment_duration_query,
    build_environment_register_query,
    build_monthly_report_query,
    build_sensor_version_query,
    build_sleep_query_config,
    build_sleep_zone_config,
    build_wrapped_star_time,
    resolve_sleepstar_variant,
    wrap_control_box,
    wrap_environment,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.card import CARD_AUDIO, CARD_MASSAGE
from custom_components.adjustable_bed.codec import okin_5a as star
from custom_components.adjustable_bed.const import (
    BED_TYPE_SLEEPSTAR,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    DOMAIN,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.select import AdjustableBedControllerSelect
from scripts.wire_snapshot import FakeClock, FakeServices, virtual_time
from tests.state_helpers import published


@pytest.fixture
def sleepstar_controller() -> tuple[SleepStarController, MagicMock, MagicMock]:
    """Return a connected controller with a minimal coordinator."""
    client = MagicMock()
    client.is_connected = True
    client.services = []
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()

    coordinator = MagicMock()
    coordinator.client = client
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 1
    coordinator.motor_pulse_delay_ms = 100
    coordinator.address = "AA:BB:CC:DD:EE:47"
    coordinator.handle_controller_state_update = MagicMock()
    coordinator.handle_controller_state_updates = MagicMock()
    coordinator.record_command_trace = MagicMock()
    controller = SleepStarController(coordinator)
    # Tests assert on what the bed reports, not the sonic levels published at construction.
    coordinator.handle_controller_state_updates.reset_mock()
    return controller, coordinator, client


@pytest.mark.parametrize(
    ("actual", "expected"),
    [
        (star.normal(0x03103001), "5A0103103001A5"),
        (star.extended(13, 9, 1), "5AE0040D090100A5"),
        (star.position_target(7, 0), "5AF003070000A5"),
        (star.request(0xD0), "5AD000A5"),
        (SleepStarCommands.STOP, "AA00000902075A010310300FA5"),
        (build_sleep_query_config(), "2A0000078100"),
        (build_sensor_version_query(), "2A0000088100"),
        (build_environment_duration_query(), "2A000009810101"),
        (
            build_anti_snore_config(enabled=True, sensitivity=2, motor=3, duration=4),
            "AA00000701080204010300000000",
        ),
        (
            build_sleep_zone_config(zone_type=1, left=2, right=3),
            "AA0000070403030102",
        ),
        (
            build_monthly_report_query(side=0, year=2026, month=7),
            "2A00000786021A07",
        ),
        (
            build_daily_report_query(side=1, year=2026, month=7, day=16),
            "2A00000785031A0710",
        ),
        (build_cb37_config_query(2), "2A000005810902FFFF00002225124B"),
        (build_environment_address_query(), "AA0000090308000200000001B81B"),
        (build_environment_register_query(1), "AA0000090308010300020007A5C8"),
    ],
)
def test_frozen_clean_room_vectors(actual: bytes, expected: str) -> None:
    """Production builders must preserve the frozen APK Protocol Audit packet oracles."""
    assert actual.hex().upper() == expected


def test_time_calibration_frames() -> None:
    """Both CB37 and tunneled Star date/time frames use local wall-clock fields."""
    local = datetime(2026, 7, 16, 13, 45, 30, tzinfo=timezone(timedelta(hours=2)))
    assert build_cb37_time(local).hex().upper() == "AA00000301081A0710040D2D1E02"
    assert build_wrapped_star_time(local).hex().upper() == "AA000009020B5A14074A0710040D2D1EA5"


def _reference_crc16_modbus(data: bytes) -> int:
    """The controller's former private CRC-16/MODBUS, kept as a differential oracle."""
    crc = 0xFFFF
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = ((crc >> 1) ^ 0xA001) if crc & 1 else crc >> 1
    return crc & 0xFFFF


def _reference_environment_frame(payload: bytes) -> bytes:
    crc = _reference_crc16_modbus(payload)
    return wrap_environment(payload + bytes([crc & 0xFF, crc >> 8]))


def test_environment_crc_is_inner_modbus_only() -> None:
    """The shared FFFF codec CRC matches the former inner MODBUS CRC on every reachable input."""
    assert _reference_crc16_modbus(bytes.fromhex("000200000001")) == 0x1BB8
    assert build_environment_address_query() == _reference_environment_frame(
        bytes.fromhex("000200000001")
    )
    for address in range(256):
        assert build_environment_register_query(address) == _reference_environment_frame(
            bytes([address & 0xFF, 3, 0, 2, 0, 7])
        )


@pytest.mark.parametrize(
    ("manufacturer_data", "expected"),
    [
        ({0xB2: b"\0\0\0\0\0\0\x88"}, "single"),
        ({0xB2: b"\0\0\0\0\0\0\x86"}, "dual"),
        ({0xB2: b"\0\0\0\0\0\0\x99"}, "dual_fallback"),
        ({}, "dual_fallback"),
    ],
)
def test_sleep_monitor_variant_selection(
    manufacturer_data: dict[int, bytes], expected: str
) -> None:
    """Subtype selection exactly follows the SleepSpa S9000AI factory."""
    assert resolve_sleepstar_variant(manufacturer_data) == expected


async def test_factory_builds_distinct_controller(hass) -> None:
    """The new protocol must never pass through the direct BOX25 controller."""
    coordinator = MagicMock(hass=hass)
    controller = await create_controller(
        coordinator,
        BED_TYPE_SLEEPSTAR,
        None,
        None,
        manufacturer_data={0xB2: b"\0\0\0\0\0\0\x88"},
    )
    assert isinstance(controller, SleepStarController)
    assert controller.sleep_monitor_variant == "single"
    assert [spec.key for spec in controller.motor_control_specs] == [
        "head",
        "feet",
        "lumbar",
        "sleepstar_part4",
        "sleepstar_part5",
    ]


async def test_session_subscribes_then_sends_complete_startup_sequence(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """Session setup preserves the app's notification-first 100 ms ordering."""
    controller, _coordinator, client = sleepstar_controller
    local = datetime(2026, 7, 16, 13, 45, 30, tzinfo=timezone(timedelta(hours=2)))
    with (
        patch(
            "custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS",
            0,
        ),
        patch(
            "custom_components.adjustable_bed.beds.sleepstar.dt_util.now",
            return_value=local,
        ),
    ):
        await controller.start_notify()

    client.start_notify.assert_awaited_once()
    assert client.start_notify.await_args.args[0] == NORDIC_UART_READ_CHAR_UUID
    writes = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert writes[0] == build_cb37_config_query(1)
    assert writes[1] == build_cb37_time(local)
    assert writes[2] == build_wrapped_star_time(local)
    assert writes[3:] == [
        build_sensor_version_query(),
        SleepStarCommands.QUERY_MOTORS,
        SleepStarCommands.QUERY_LIGHT,
        build_sleep_query_config(),
        build_environment_duration_query(),
        build_environment_address_query(),
        SleepStarCommands.QUERY_ALARMS,
    ]
    assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)
    await controller.stop_notify()


async def test_config_page_notification_does_not_interleave_startup_writes(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """Missing-page writes wait until the ordered startup sequence completes."""
    controller, _coordinator, client = sleepstar_controller
    page1 = bytes([0x2A, 0, 0, 5, 0x81, 9, 0b00001011, 1, 0x1F, 2, 3, 4, 5]) + bytes(7)
    delivered_page1 = False
    local = datetime(2026, 7, 16, 13, 45, 30, tzinfo=timezone(timedelta(hours=2)))

    async def deliver_page1_during_first_write(*_args: object, **_kwargs: object) -> None:
        nonlocal delivered_page1
        if not delivered_page1:
            delivered_page1 = True
            controller._on_notification(1, bytearray(page1))

    client.write_gatt_char.side_effect = deliver_page1_during_first_write
    with (
        patch(
            "custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS",
            0,
        ),
        patch(
            "custom_components.adjustable_bed.beds.sleepstar.dt_util.now",
            return_value=local,
        ),
    ):
        await controller.start_notify()
        assert controller._config_pages_task is not None
        await controller._config_pages_task

    writes = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert writes[:4] == [
        build_cb37_config_query(1),
        build_cb37_time(local),
        build_wrapped_star_time(local),
        build_sensor_version_query(),
    ]
    assert writes[4:-2] == [
        SleepStarCommands.QUERY_MOTORS,
        SleepStarCommands.QUERY_LIGHT,
        build_sleep_query_config(),
        build_environment_duration_query(),
        build_environment_address_query(),
        SleepStarCommands.QUERY_ALARMS,
    ]
    assert writes[-2:] == [
        build_cb37_config_query(2),
        build_cb37_config_query(4),
    ]
    await controller.stop_notify()


async def test_movement_preset_and_memory_cadence(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """Movement and recall guarantee STOP while store uses the app's 55 writes."""
    controller, _coordinator, _client = sleepstar_controller
    controller._session_initialized = True
    controller._notify_started = True
    with (
        patch.object(controller, "write_command", AsyncMock()) as write,
        patch(
            "custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS",
            0,
        ),
    ):
        await controller.move_head_up()
        await controller.preset_zero_g()
        await controller.program_memory(2)

    assert write.await_args_list[0].args == (SleepStarCommands.HEAD_UP,)
    assert write.await_args_list[0].kwargs == {
        "repeat_count": 1,
        "repeat_delay_ms": 100,
    }
    assert write.await_args_list[1].args == (SleepStarCommands.STOP,)
    assert write.await_args_list[2].args == (SleepStarCommands.PRESET_ZERO_G,)
    assert write.await_args_list[2].kwargs["repeat_count"] == 3
    assert write.await_args_list[3].args == (SleepStarCommands.STOP,)
    assert write.await_args_list[4].args == (SleepStarCommands.STORE_MEMORY_2,)
    assert write.await_args_list[4].kwargs["repeat_count"] == 55


async def test_sonic_intensity_and_timer_use_two_writes_then_stop(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """Sonic controls retain the S9000AI repeat and release behavior."""
    controller, _coordinator, _client = sleepstar_controller
    with (
        patch.object(controller, "write_command", AsyncMock()) as write,
        patch(
            "custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS",
            0,
        ),
    ):
        await controller.set_massage_intensity("all", 6)
        await controller.set_massage_timer(20)

    assert write.await_args_list[0].args[0] == wrap_control_box(star.extended(0x11, 6, 6))
    assert write.await_args_list[0].kwargs["repeat_count"] == 2
    assert write.await_args_list[1].args == (SleepStarCommands.STOP,)
    assert write.await_args_list[2].args[0] == wrap_control_box(star.extended(0x0B, 2))
    assert write.await_args_list[3].args == (SleepStarCommands.STOP,)
    intensity_updates = published(*_coordinator.handle_controller_state_updates.call_args_list[0].args)
    assert intensity_updates == {"massage_all_intensity": 6}
    timer_updates = published(*_coordinator.handle_controller_state_updates.call_args_list[1].args)
    assert timer_updates == {"massage_timer": 20, "massage_active": True}


async def test_repeated_command_holds_sender_lock_against_background_query(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """A background recovery query cannot interleave repeated user frames."""
    controller, _coordinator, client = sleepstar_controller
    controller._session_initialized = True
    controller._notify_started = True
    command = bytes.fromhex("AA00000902075A0103103094A5")
    writes: list[bytes] = []
    first_write_started = asyncio.Event()
    release_first_write = asyncio.Event()

    async def hold_first_write(_uuid: str, frame: bytes, **_kwargs: object) -> None:
        writes.append(frame)
        if len(writes) == 1:
            first_write_started.set()
            await release_first_write.wait()

    client.write_gatt_char.side_effect = hold_first_write
    repeated = asyncio.create_task(
        controller.write_command(command, repeat_count=3, repeat_delay_ms=0)
    )
    await first_write_started.wait()
    recovery = asyncio.create_task(controller._query_device_config(reset=False))
    await asyncio.sleep(0)
    release_first_write.set()
    await asyncio.gather(repeated, recovery)

    assert writes == [
        command,
        command,
        command,
        build_cb37_config_query(1),
    ]


def _reported(inner: bytes) -> bytearray:
    """The envelope of the box's own reports."""
    return bytearray(bytes((0x2A, 0, 0, 9, 2, len(inner))) + inner)


async def test_direct_and_wrapped_motor_notifications_are_parsed(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """Both notification routes map all six proven position bytes."""
    controller, coordinator, _client = sleepstar_controller
    callback = MagicMock()
    controller._notify_callback = callback
    inner = bytes.fromhex("A50D00000A141E28323C46") + bytes(7)

    controller._on_notification(1, bytearray(inner))
    wrapped = _reported(inner)
    wrapped[5] = 7  # The app never reads the length byte.
    controller._on_notification(1, wrapped)

    expected = {
        "head": 10.0,
        "feet": 30.0,
        "lumbar": 50.0,
        "sleepstar_part4": 70.0,
        "sleepstar_part5": 20.0,
    }
    assert controller._positions == expected
    assert callback.call_count == 10
    updates = published(*coordinator.handle_controller_state_updates.call_args.args)
    assert updates == {
        "sleepstar_part6_position": 40,
        "sleepstar_positions": {key: int(value) for key, value in expected.items()},
    }


async def test_config_bitmap_requests_only_missing_pages(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """Page 1 capability bitmap fans out to each advertised config page once."""
    controller, coordinator, _client = sleepstar_controller
    page1 = bytes([0x2A, 0, 0, 5, 0x81, 9, 0b00001011, 1, 0x1F, 2, 3, 4, 5]) + bytes(7)
    with (
        patch.object(controller, "_write_frame", AsyncMock()) as write,
        patch(
            "custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS",
            0,
        ),
    ):
        controller._on_notification(1, bytearray(page1))
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    assert [call.args[0] for call in write.await_args_list] == [
        build_cb37_config_query(2),
        build_cb37_config_query(4),
    ]
    updates = published(*coordinator.handle_controller_state_updates.call_args.args)
    assert updates["sleepstar_motor_mask"] == 0x1F
    assert updates["sleepstar_config_loaded"] is False
    await controller.stop_keepalive()


def test_a_short_position_report_is_ignored(
    sleepstar_controller: tuple[SleepStarController, MagicMock, MagicMock],
) -> None:
    """Every position byte must be there."""
    controller, coordinator, _client = sleepstar_controller
    truncated = bytes.fromhex("2A000009020BA50D00000A")
    controller._on_notification(1, bytearray(truncated))
    coordinator.handle_controller_state_updates.assert_not_called()


def test_control_box_wrapper_rejects_oversized_payload() -> None:
    """The one-byte wrapper length cannot encode payloads larger than 255 bytes."""
    with pytest.raises(ValueError, match="too long"):
        wrap_control_box(bytes(256))


async def _runtime(hass) -> AdjustableBedCoordinator:
    """A loaded SLEEPSTAR coordinator whose session is already initialized."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="SLEEPSTAR",
        data={
            "address": "AA:BB:CC:DD:EE:47",
            "name": "SLEEPSTAR",
            CONF_BED_TYPE: BED_TYPE_SLEEPSTAR,
            CONF_CONNECTION_MODE: "idle",
            # Without this the coordinator reads the motors after each command.
            CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    layout = {
        "services": {
            NORDIC_UART_SERVICE_UUID: [NORDIC_UART_WRITE_CHAR_UUID, NORDIC_UART_READ_CHAR_UUID]
        }
    }
    coordinator._client = SimpleNamespace(
        is_connected=True,
        services=FakeServices(layout),
        write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )
    controller = await create_controller(
        coordinator, BED_TYPE_SLEEPSTAR, None, coordinator.client
    )
    assert isinstance(controller, SleepStarController)
    controller._session_initialized = controller._notify_started = True
    coordinator._controller = controller
    coordinator.async_ensure_connected = AsyncMock(return_value=True)
    coordinator._async_refresh_controller_auth = AsyncMock()
    return coordinator


def _frames(coordinator: AdjustableBedCoordinator) -> list[str]:
    calls = coordinator.client.write_gatt_char.await_args_list
    return [call.args[1].hex().upper() for call in calls]


STOP_HEX = "AA00000902075A010310300FA5"
COLOR_MODE_HEX = "AA00000902075A010310308AA5"


@pytest.mark.parametrize(
    ("key", "option", "frame", "before"),
    [
        # The light page's third and last swatches (orange, purple). A light in white
        # mode takes no color, so the app's key for the color mode goes first.
        ("sleepstar_light_color", "3", "AA00000902085AE00401030000A5", [COLOR_MODE_HEX, STOP_HEX]),
        ("sleepstar_light_color", "7", "AA00000902085AE00401070000A5", [COLOR_MODE_HEX, STOP_HEX]),
        # The sonic massage frequency slider's 30, 40 and 50 Hz stops.
        ("sleepstar_massage_frequency", "30", "AA00000902085AE00409050000A5", []),
        ("sleepstar_massage_frequency", "40", "AA00000902085AE00409090000A5", []),
        ("sleepstar_massage_frequency", "50", "AA00000902085AE004090D0000A5", []),
    ],
)
async def test_selects_send_the_app_frame_twice_then_stop(
    hass, key, option, frame, before
) -> None:
    """The light color and massage frequency selects write the app's sequence."""
    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_select_specs if s.key == key)
    select = AdjustableBedControllerSelect(coordinator, spec)
    select.hass, select.async_write_ha_state = hass, MagicMock()
    with virtual_time(FakeClock()):
        await select.async_select_option(option)
    assert _frames(coordinator) == [*before, frame, frame, STOP_HEX]
    assert select.current_option == option


async def test_light_color_shows_what_reached_the_bed(hass) -> None:
    """A color whose frames went out still shows when the closing STOP fails."""
    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_select_specs if s.key == "sleepstar_light_color")
    select = AdjustableBedControllerSelect(coordinator, spec)
    select.hass, select.async_write_ha_state = hass, MagicMock()

    sent: list[str] = []

    async def stop_fails(_char, frame, **_kwargs) -> None:
        sent.append(frame.hex().upper())
        if sent[-1] == STOP_HEX and COLOR_MODE_HEX not in sent[-2:]:
            raise RuntimeError("link lost")

    with virtual_time(FakeClock()):
        await select.async_select_option("3")
        coordinator.client.write_gatt_char.side_effect = stop_fails
        with pytest.raises(RuntimeError):
            await select.async_select_option("7")
    assert select.current_option == "7"


def _button(coordinator: AdjustableBedCoordinator, key: str, hass) -> ControllerActionButton:
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_button_specs if s.key == key)
    button = ControllerActionButton(coordinator, spec)
    button.hass = hass
    return button


@pytest.mark.parametrize(
    ("key", "frame"),
    [
        ("sleepstar_save_tv", "AA00000902075A0103103092A5"),
        ("sleepstar_save_zero_g", "AA00000902075A0103103090A5"),
        ("sleepstar_save_lounge", "AA00000902075A0103103091A5"),
    ],
)
async def test_preset_saves_repeat_like_the_memory_store(hass, key, frame) -> None:
    """Flat held with TV, ZG or Reading in the app saves that preset, 55 writes."""
    coordinator = await _runtime(hass)
    button = _button(coordinator, key, hass)
    with virtual_time(FakeClock()):
        await button.async_press_confirmed(True)
    assert _frames(coordinator) == [frame] * 55


async def test_reset_saved_positions_needs_confirmation(hass) -> None:
    """Reading held with ZG in the app resets saved positions; HA asks first."""
    coordinator = await _runtime(hass)
    button = _button(coordinator, "sleepstar_reset_memory", hass)
    with pytest.raises(ServiceValidationError):
        await button.async_press()
    assert _frames(coordinator) == []
    with virtual_time(FakeClock()):
        await button.async_press_confirmed(True)
    assert _frames(coordinator) == ["AA00000902075A0103103096A5"] * 55


def _key(key: int) -> str:
    return f"AA00000902075A01{key:08X}A5"


async def test_sonic_mode_selects_massage_or_music_and_shows_what_reached_the_bed(hass) -> None:
    """changeSonicMassageType: massage (0) or music (1), twice, then STOP."""
    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_select_specs if s.key == "sleepstar_sonic_mode")
    assert spec.options == ("massage", "music")
    assert spec.card == CARD_MASSAGE
    assert spec.entity_registry_enabled_default
    select = AdjustableBedControllerSelect(coordinator, spec)
    select.hass, select.async_write_ha_state = hass, MagicMock()
    assert select.current_option is None
    with virtual_time(FakeClock()):
        await select.async_select_option("music")
        assert _frames(coordinator) == [_key(0x03104013)] * 2 + [STOP_HEX]
        assert select.current_option == "music"
        coordinator.client.write_gatt_char.reset_mock()
        await select.async_select_option("massage")
    assert _frames(coordinator) == [_key(0x03104012)] * 2 + [STOP_HEX]
    assert select.current_option == "massage"


async def test_usb_music_switch_plays_and_leaves_usb_playback(hass) -> None:
    """playUSBMusic twice then STOP turns it on; exitUSBMode twice turns it off."""
    from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch

    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_switch_specs if s.key == "sleepstar_usb_music")
    assert spec.card == CARD_AUDIO
    assert not spec.entity_registry_enabled_default
    switch = AdjustableBedControllerSwitch(coordinator, spec)
    switch.hass, switch.async_write_ha_state = hass, MagicMock()
    assert switch.assumed_state
    assert switch.is_on is None
    with virtual_time(FakeClock()):
        await switch.async_turn_on()
        assert _frames(coordinator) == [_key(0x03105003)] * 2 + [STOP_HEX]
        assert switch.is_on is True
        coordinator.client.write_gatt_char.reset_mock()
        await switch.async_turn_off()
    assert _frames(coordinator) == [_key(0x03104031)] * 2
    assert switch.is_on is False


async def test_usb_music_held_back_keeps_what_was_last_sent(hass) -> None:
    """A USB command whose frames never reached the bed does not show."""
    from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch

    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_switch_specs if s.key == "sleepstar_usb_music")
    switch = AdjustableBedControllerSwitch(coordinator, spec)
    switch.hass, switch.async_write_ha_state = hass, MagicMock()
    with virtual_time(FakeClock()):
        await switch.async_turn_on()
        coordinator.client.write_gatt_char.side_effect = RuntimeError("link lost")
        with pytest.raises(RuntimeError):
            await switch.async_turn_off()
    assert switch.is_on is True


@pytest.mark.parametrize(
    ("key", "frames"),
    [
        # prev, play and next: twice, then STOP.
        ("sleepstar_previous_track", [_key(0x03104018)] * 2 + [STOP_HEX]),
        ("sleepstar_play_pause", [_key(0x0310401A)] * 2 + [STOP_HEX]),
        ("sleepstar_next_track", [_key(0x03104019)] * 2 + [STOP_HEX]),
        # The volume keys repeat while held; one press is one tap, then the
        # button-up's STOP.
        ("sleepstar_volume_up", [_key(0x03104016), STOP_HEX]),
        ("sleepstar_volume_down", [_key(0x03104017), STOP_HEX]),
    ],
)
async def test_acoustic_page_keys_send_the_app_sequence(hass, key, frames) -> None:
    coordinator = await _runtime(hass)
    button = _button(coordinator, key, hass)
    with virtual_time(FakeClock()):
        await button.async_press()
    assert _frames(coordinator) == frames


async def test_reset_sound_asks_first_then_sends_the_app_sequence(hass) -> None:
    """resetSoundEffect discards the sound settings: confirmed, then twice, no STOP."""
    coordinator = await _runtime(hass)
    button = _button(coordinator, "sleepstar_reset_sound", hass)
    with pytest.raises(ServiceValidationError):
        await button.async_press()
    assert _frames(coordinator) == []
    with virtual_time(FakeClock()):
        await button.async_press_confirmed(True)
    assert _frames(coordinator) == [_key(0x03104035)] * 2


@pytest.mark.parametrize(
    ("key", "option", "frames"),
    [
        # playNoise: NoiseType none stops it, white/pink/brown play; twice, then STOP.
        ("sleepstar_noise_sound", "off", [_key(0x03104023)] * 2 + [STOP_HEX]),
        ("sleepstar_noise_sound", "white", [_key(0x03104020)] * 2 + [STOP_HEX]),
        ("sleepstar_noise_sound", "brown", [_key(0x03104022)] * 2 + [STOP_HEX]),
        # changeSoundEffectPresetMode: PresetEQMode classical (1) and game (6), twice.
        ("sleepstar_sound_preset", "classical", [_key(0x03104033)] * 2),
        ("sleepstar_sound_preset", "game", [_key(0x0310403C)] * 2),
    ],
)
async def test_sound_selects_send_the_app_sequence(hass, key, option, frames) -> None:
    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_select_specs if s.key == key)
    select = AdjustableBedControllerSelect(coordinator, spec)
    select.hass, select.async_write_ha_state = hass, MagicMock()
    with virtual_time(FakeClock()):
        await select.async_select_option(option)
    assert _frames(coordinator) == frames
    assert select.current_option == option


async def test_a_sound_preset_held_back_keeps_the_last_one(hass) -> None:
    """A preset whose frames never reached the bed does not show."""
    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_select_specs if s.key == "sleepstar_sound_preset")
    select = AdjustableBedControllerSelect(coordinator, spec)
    select.hass, select.async_write_ha_state = hass, MagicMock()
    with virtual_time(FakeClock()):
        await select.async_select_option("jazz")
        coordinator.client.write_gatt_char.side_effect = RuntimeError("link lost")
        with pytest.raises(RuntimeError):
            await select.async_select_option("relax")
    assert select.current_option == "jazz"


async def test_reset_sound_clears_the_preset(hass) -> None:
    """resetSoundEffect returns the equalizer to its defaults."""
    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_select_specs if s.key == "sleepstar_sound_preset")
    select = AdjustableBedControllerSelect(coordinator, spec)
    select.hass, select.async_write_ha_state = hass, MagicMock()
    with virtual_time(FakeClock()):
        await select.async_select_option("pop")
        await _button(coordinator, "sleepstar_reset_sound", hass).async_press_confirmed(True)
    assert select.current_option is None


@pytest.mark.parametrize("level", [1, 5])
async def test_noise_volume_sends_the_level_twice_then_stop(hass, level) -> None:
    """noiseVolumeSet: the page's 1-5 level as extended key 0x0A, twice, then STOP."""
    from custom_components.adjustable_bed.number import AdjustableBedControllerNumber

    coordinator = await _runtime(hass)
    controller = coordinator.controller
    assert controller is not None
    spec = next(s for s in controller.controller_number_specs if s.key == "sleepstar_noise_volume")
    assert (spec.native_min_value, spec.native_max_value, spec.native_step) == (1, 5, 1)
    number = AdjustableBedControllerNumber(coordinator, spec)
    number.hass, number.async_write_ha_state = hass, MagicMock()
    with virtual_time(FakeClock()):
        await number.async_set_native_value(level)
    frame = f"AA00000902085AE0040A{level:02X}0000A5"
    assert _frames(coordinator) == [frame, frame, STOP_HEX]
    assert number.native_value == level


def _alarm_report(sleep_on: int, wake_up_on: int) -> bytearray:
    """A 0x0C report: the sleep alarm at 22:15 (anti-snore, white light), the
    wake-up alarm at 07:30 (flat, sonic massage 3, 30 minutes)."""
    sleep = bytes((0xFF, 4, 1, 99, 99, 0, 1, 22, 15))
    wake_up = bytes((0xFF, 0, 99, 3, 99, 0, 3, 7, 30))
    return _reported(bytes((0xA5, 0x0C, 0x16)) + sleep + bytes((0, sleep_on)) + wake_up + bytes((0, wake_up_on)))


@pytest.fixture
def alarm_controller(sleepstar_controller):
    controller, coordinator, client = sleepstar_controller
    controller._session_initialized = controller._notify_started = True
    # The session's alarm query was answered with both alarms off.
    controller._on_notification(MagicMock(), _alarm_report(sleep_on=0, wake_up_on=0))
    coordinator.handle_controller_state_updates.reset_mock()
    return controller, coordinator, client


async def test_set_alarm_turns_the_wake_up_alarm_on_after_a_clock_calibration(
    hass, alarm_controller
) -> None:
    """turnOnAdvancedAlarm: calibrationTime, then the alarm frame twice."""
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = alarm_controller
    local = datetime(2026, 7, 16, 13, 45, 30, tzinfo=timezone(timedelta(hours=2)))
    with (
        patch("custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS", 0),
        patch("custom_components.adjustable_bed.beds.sleepstar.dt_util.now", return_value=local),
    ):
        await call_set_alarm(
            hass,
            controller,
            {
                "enabled": True,
                "time": "07:30:00",
                "slot": 2,
                "wake_action": "flat",
                "light": True,
                "massage": True,
                "massage_intensity": 2,
                "duration": 20,
            },
        )
    writes = [bytes(call.args[1]).hex().upper() for call in client.write_gatt_char.await_args_list]
    # Repeat FF, flat 00, light 01, sonic massage 02, no sound 63, massage off 00,
    # 20 minutes 02, 07:30, then the on flag.
    alarm = "AA000009020F5A160BFF00010263000207" + "1E" + "0001A5"
    assert writes == [build_wrapped_star_time(local).hex().upper(), alarm, alarm]


async def test_set_alarm_defaults_and_the_sleep_slot(hass, alarm_controller) -> None:
    """Slot 1 is the sleep alarm (5A 15). Without choices: no position, light or
    massage, and the required duration's 10-minute default."""
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = alarm_controller
    with patch("custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS", 0):
        await call_set_alarm(hass, controller, {"enabled": True, "time": "22:15:00", "slot": 1})
    frame = bytes(client.write_gatt_char.await_args_list[-1].args[1])
    assert frame[6:] == bytes.fromhex("5A150BFF636363630001160F0001A5")
    # The page's light "off" choice, then anti-snore for 30 minutes.
    with patch("custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS", 0):
        await call_set_alarm(
            hass,
            controller,
            {
                "enabled": True,
                "time": "22:15:00",
                "slot": 1,
                "wake_action": "anti_snore",
                "light_effect": "turn_off",
                "duration": 30,
            },
        )
    frame = bytes(client.write_gatt_char.await_args_list[-1].args[1])
    assert frame[6:] == bytes.fromhex("5A150BFF040063630003160F0001A5")
    with pytest.raises(ServiceValidationError):
        await call_set_alarm(
            hass,
            controller,
            {"enabled": True, "time": "22:15:00", "slot": 1, "light": True, "light_effect": "turn_off"},
        )
    # The sent alarm becomes the state a later off frame and conflict check use.
    assert controller._alarms[1] == (bytes.fromhex("FF040063630003160F"), True)


async def test_turning_an_alarm_off_sends_its_reported_fields(hass, alarm_controller) -> None:
    """turnOffAdvancedAlarm re-sends the reported alarm with the on flag clear,
    or the app's default alarm when nothing was reported."""
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = alarm_controller
    controller._on_notification(MagicMock(), _alarm_report(sleep_on=1, wake_up_on=1))
    await call_set_alarm(hass, controller, {"enabled": False, "slot": 2})
    reported_off = "AA000009020F5A160BFF00630363000307" + "1E" + "0000A5"
    writes = [bytes(call.args[1]).hex().upper() for call in client.write_gatt_char.await_args_list]
    assert writes == [reported_off, reported_off]


async def test_an_unreported_alarm_asks_first_then_turns_off_the_default(
    hass, sleepstar_controller
) -> None:
    """Without this session's report the action queries it, as the alarm page does,
    and with no answer turns off the app's default alarm."""
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = sleepstar_controller
    controller._session_initialized = controller._notify_started = True
    with patch("custom_components.adjustable_bed.beds.sleepstar._ALARM_REPORT_WAIT_SECONDS", 0):
        await call_set_alarm(hass, controller, {"enabled": False, "slot": 1})
    query = SleepStarCommands.QUERY_ALARMS.hex().upper()
    default_off = "AA000009020F5A150B0063636363630100000000A5"
    writes = [bytes(call.args[1]).hex().upper() for call in client.write_gatt_char.await_args_list]
    # The live check asks, then the write link asks again before the default.
    assert writes == [query] * 4 + [default_off, default_off]


@pytest.mark.parametrize(
    ("frame", "enabled"),
    [("5A160BFF000102630002071E0001A5", True), ("5A150B0063636363630100000000A5", False)],
)
def test_alarm_setting_codec_reproduces_the_frozen_frames(frame, enabled) -> None:
    """StarCodeDataPack.getAlarmSettingData: slot, nine fields, 00, then the on flag."""
    from custom_components.adjustable_bed.codec import okin_5a as star

    raw = bytes.fromhex(frame)
    assert star.alarm_setting(raw[1], raw[3:12], enabled=enabled) == raw
    with pytest.raises(ValueError):
        star.alarm_setting(raw[1], raw[3:11], enabled=enabled)


async def test_turning_on_needs_this_connections_alarm_report(hass, sleepstar_controller) -> None:
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = sleepstar_controller
    controller._session_initialized = controller._notify_started = True
    with (
        patch("custom_components.adjustable_bed.beds.sleepstar._ALARM_REPORT_WAIT_SECONDS", 0),
        pytest.raises(ServiceValidationError) as err,
    ):
        await call_set_alarm(hass, controller, {"enabled": True, "time": "07:30:00", "slot": 2})
    assert err.value.translation_key == "sleepstar_alarm_unreported"
    assert client.write_gatt_char.await_count == 2  # Only the alarm query was sent.

    # A retry asks again, and a reply that repeats the last report still counts.
    controller._on_notification(MagicMock(), _alarm_report(sleep_on=0, wake_up_on=0))
    controller._alarm_report.clear()

    async def answer(_char, frame, **_kwargs) -> None:
        if bytes(frame) == SleepStarCommands.QUERY_ALARMS:
            controller._on_notification(MagicMock(), _alarm_report(sleep_on=0, wake_up_on=0))

    client.write_gatt_char.side_effect = answer
    with patch("custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS", 0):
        await call_set_alarm(hass, controller, {"enabled": True, "time": "07:30:00", "slot": 2})
    writes = [bytes(call.args[1]) for call in client.write_gatt_char.await_args_list[2:]]
    assert writes[:2] == [SleepStarCommands.QUERY_ALARMS, SleepStarCommands.QUERY_ALARMS]
    assert len(writes) == 5  # Both queries, the calibration and the alarm twice.


async def test_a_new_write_link_asks_for_the_alarms_again(alarm_controller) -> None:
    """A sequential pair checks on one link and writes on the next one."""
    from homeassistant.util import dt as dt_util

    from custom_components.adjustable_bed.alarm import AlarmRequest

    controller, _coordinator, client = alarm_controller
    controller._alarm_report.clear()  # The write link has not reported yet.

    async def answer(_char, frame, **_kwargs) -> None:
        if bytes(frame) == SleepStarCommands.QUERY_ALARMS:
            controller._on_notification(MagicMock(), _alarm_report(sleep_on=0, wake_up_on=0))

    client.write_gatt_char.side_effect = answer
    with patch("custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS", 0):
        await controller.configure_alarm(
            AlarmRequest(enabled=True, hour=7, minute=30, slot=2, reference_time=dt_util.now())
        )
    writes = [bytes(call.args[1]) for call in client.write_gatt_char.await_args_list]
    assert writes[:2] == [SleepStarCommands.QUERY_ALARMS, SleepStarCommands.QUERY_ALARMS]
    assert len(writes) == 5  # The query twice, the calibration and the alarm twice.


async def test_a_report_during_the_clock_calibration_stops_a_conflict(hass, alarm_controller) -> None:
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = alarm_controller

    async def answer(*_args, **_kwargs) -> None:
        controller._on_notification(MagicMock(), _alarm_report(sleep_on=1, wake_up_on=0))

    client.write_gatt_char.side_effect = answer
    with (
        patch("custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS", 0),
        pytest.raises(ServiceValidationError),
    ):
        await call_set_alarm(hass, controller, {"enabled": True, "time": "22:15:00", "slot": 2})
    assert client.write_gatt_char.await_count == 1  # The calibration, not the alarm.


async def test_a_late_report_still_refuses_a_conflicting_time(hass, sleepstar_controller) -> None:
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = sleepstar_controller
    controller._session_initialized = controller._notify_started = True

    async def answer(*_args, **_kwargs) -> None:
        controller._on_notification(MagicMock(), _alarm_report(sleep_on=0, wake_up_on=1))

    client.write_gatt_char.side_effect = answer
    with pytest.raises(ServiceValidationError) as err:
        await call_set_alarm(hass, controller, {"enabled": True, "time": "07:30:00", "slot": 1})
    assert err.value.translation_key == "sleepstar_alarm_same_time"
    assert client.write_gatt_char.await_count == 2  # Only the alarm query was sent.


async def test_an_alarm_change_that_never_went_out_keeps_the_known_alarm(
    hass, alarm_controller
) -> None:
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = alarm_controller
    controller._on_notification(MagicMock(), _alarm_report(sleep_on=1, wake_up_on=0))
    known = controller._alarms[1]
    client.write_gatt_char.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        await call_set_alarm(hass, controller, {"enabled": False, "slot": 1})
    assert controller._alarms[1] == known


async def test_alarm_report_shows_both_alarms(alarm_controller) -> None:
    from custom_components.adjustable_bed.beds.sleepstar import (
        ALARM_ON,
        ALARM_TIME,
        ALARM_WAKE_ACTION,
    )

    controller, coordinator, _client = alarm_controller
    controller._on_notification(MagicMock(), _alarm_report(sleep_on=0, wake_up_on=1))
    updates = {u.key: u.value for u in coordinator.handle_controller_state_updates.call_args.args}
    assert updates == {
        ALARM_ON[1]: False,
        ALARM_TIME[1]: "22:15",
        ALARM_WAKE_ACTION[1]: "anti_snore",
        ALARM_ON[2]: True,
        ALARM_TIME[2]: "07:30",
        ALARM_WAKE_ACTION[2]: "flat",
    }
    assert [spec.translation_key for spec in controller.controller_state_binary_sensor_specs] == [
        "sleepstar_sleep_alarm",
        "sleepstar_wake_up_alarm",
    ]


async def test_alarms_on_at_the_same_time_are_refused(hass, alarm_controller) -> None:
    """The app refuses a time the other alarm is on at."""
    from tests.alarm_helpers import call_set_alarm

    controller, _coordinator, client = alarm_controller
    controller._on_notification(MagicMock(), _alarm_report(sleep_on=0, wake_up_on=1))
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError) as err:
        await call_set_alarm(hass, controller, {"enabled": True, "time": "07:30:00", "slot": 1})
    assert err.value.translation_key == "sleepstar_alarm_same_time"
    # The sleep alarm is off, so the wake-up alarm may take its time.
    with patch("custom_components.adjustable_bed.beds.sleepstar._SENDER_CADENCE_SECONDS", 0):
        await call_set_alarm(hass, controller, {"enabled": True, "time": "22:15:00", "slot": 2})
    assert client.write_gatt_char.await_count == 3

