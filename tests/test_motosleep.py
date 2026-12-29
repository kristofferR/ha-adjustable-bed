"""Tests for MotoSleep, Power Bob, and binary MOTO model routing."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from time import monotonic
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, call, patch

import pytest
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from homeassistant.const import ATTR_NAME, CONF_ADDRESS, CONF_DEVICE_ID, CONF_NAME
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.bed_traits import DeviceKind
from custom_components.adjustable_bed.beds import motosleep, proxy_write
from custom_components.adjustable_bed.beds.motosleep import (
    FAN_LEVEL,
    MASSAGE_LEVELS,
    MUSIC_MODE,
    MotoSleepController,
    _MotoStatusReceiver,
)
from custom_components.adjustable_bed.button import (
    _button_entities_for,
    _combined_motor_buttons_for,
)
from custom_components.adjustable_bed.codec.motomotion import ascii_command, binary_command
from custom_components.adjustable_bed.const import (
    BED_TYPE_MOTOSLEEP,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MODE,
    CONF_SIDE,
    DOMAIN,
    MOTOSLEEP_CHAR_UUID,
    MOTOSLEEP_SERVICE_UUID,
    PAIR_MODE_SEPARATE_ADDRESS,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _build_cover_description, _cover_entities_for
from custom_components.adjustable_bed.detection import _is_motosleep_local_name
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import get_child
from custom_components.adjustable_bed.profiles.motosleep import (
    MotoSleepTransport,
    resolve_motosleep_profile,
)
from custom_components.adjustable_bed.select import _select_entities_for
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from tests import test_bedgear as bedgear
from tests.hold_lease_wire import virtual_clock

runtime = bedgear.runtime

_ZERO = bytes.fromhex("24230000000000410d")
_ALT_STOP = bytes.fromhex("24239088000119410d")
_LIFT_UP = bytes.fromhex("24230008000008410d")


@asynccontextmanager
async def _receiver(hass, name: str, *, side: int = 0):
    address = f"AA:BB:CC:DD:EE:{side:02X}"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Receiver",
        unique_id=address,
        data={
            CONF_ADDRESS: address,
            CONF_NAME: "Receiver",
            CONF_BED_TYPE: BED_TYPE_MOTOSLEEP,
            CONF_BLE_DEVICE_NAME: name,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_CONNECTION_MODE: "idle",
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    link = bedgear.client()
    coordinator._client = link
    coordinator._controller = await create_controller(coordinator, BED_TYPE_MOTOSLEEP, "auto", link)
    assert isinstance(coordinator.controller, MotoSleepController)
    await coordinator.controller.start_notify()

    async def connect(*args, **kwargs):
        link.is_connected = True
        return True

    async def disconnect(*args, **kwargs):
        link.is_connected = False
        return True

    with (
        patch.object(coordinator, "async_ensure_connected", side_effect=connect),
        patch.object(coordinator, "async_connect", side_effect=connect),
        patch.object(coordinator, "async_disconnect", side_effect=disconnect),
        patch.object(coordinator, "_async_refresh_controller_auth", AsyncMock()),
    ):
        try:
            yield coordinator, link
        finally:
            await coordinator.async_shutdown()


def _notify_moto(client, values: dict[int, str]) -> None:
    characteristic, listener = client.start_notify.await_args.args
    packet = _report(89, values).removesuffix(b"\r") + b"R\r\n"
    listener(characteristic, bytearray(b"$" + packet[:32]))
    listener(characteristic, bytearray(packet[32:]))


async def _idle_reconnect(co, client):
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    assert await type(co).async_disconnect(co, reason="idle_timeout")
    replacement = bedgear.client()
    co._client = replacement
    co._controller = await create_controller(co, BED_TYPE_MOTOSLEEP, "auto", replacement)
    await co.controller.start_notify()
    return replacement


def _entity(entities, key, hass):
    entity = next(entity for entity in entities if entity.unique_id.endswith(f"_{key}"))
    entity.hass = hass
    entity.async_write_ha_state = MagicMock()
    return entity


@pytest.mark.parametrize("page", "024578")
@pytest.mark.parametrize(
    ("feature", "mode", "values", "head", "foot"),
    [
        ("c", "0", {78: "2"}, "24238217000095410d", "24238217000095410d"),
        ("U", "2", {76: "1", 77: "2"}, "2423840a00008e410d", "24238415000091410d"),
        ("Q", "1", {18: "25", 19: "35"}, "242382de00005c410d", "242383430000c0410d"),
        ("U", "0", {78: "2"}, "", ""),
    ],
)
async def test_wrs_vibration_buttons_follow_notification_mode_and_model(
    hass, page, feature, mode, values, head, foot,
) -> None:
    async with _receiver(hass, _moto_name(page, feature=feature)) as (co, client):
        entities = _button_entities_for(hass, co)
        for index, expected in enumerate((head, foot)):
            _notify_moto(client, {**values, 88: mode})
            button = _entity(entities, f"motosleep_vibration_{index}", hass)
            client.write_gatt_char.reset_mock()
            await button.async_press()
            assert bedgear.writes(co) == ([bytes.fromhex(expected)] if expected else [])
        if mode == "0" and feature == "c":
            assert co.controller_state.get(MASSAGE_LEVELS[2]) == 3
    assert _is_motosleep_local_name(_moto_name(page, feature=feature).lower())


@pytest.mark.parametrize(
    ("page", "speeds", "level", "expected", "first", "second"),
    [
        ("A", ("000", "189"), 0, 1, "2423812000c869410d", "2423812100c868410d"),
        ("A", ("190", "244"), 1, 2, "2423812000ff5e410d", "2423812100ff5f410d"),
        ("A", ("245", "255"), 2, 0, "242381200000a1410d", "242381210000a0410d"),
        ("B", ("000", "002"), 0, 2, "2423812007d076410d", "2423812107d077410d"),
        ("B", ("003", "024"), 1, 0, "242381200000a1410d", "242381210000a0410d"),
        ("B", ("025", "255"), 2, 1, "24238120000eaf410d", "24238121000eae410d"),
    ],
)
async def test_headboard_fan_button_uses_its_own_feedback_table(
    hass, page, speeds, level, expected, first, second,
) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name(page, feature="I")) as (co, client):
            assert co.controller.static_traits.kind is DeviceKind.HEADBOARD
            assert not _cover_entities_for(hass, co)
            button = _entity(_button_entities_for(hass, co), "motosleep_fan", hass)
            for speed in speeds:
                _notify_moto(client, {18: speed, 20: "255"})
                assert co.controller_state.get(FAN_LEVEL) == level
                client.write_gatt_char.reset_mock()
                await button.async_press()
                assert bedgear.writes(co) == [bytes.fromhex(first), bytes.fromhex(second)]
                assert co.controller_state.get(FAN_LEVEL) == expected


@pytest.mark.parametrize(
    ("page", "first", "second"),
    [
        ("A", "2423812000c869410d", "2423812100c868410d"),
        ("B", "24238120000eaf410d", "24238121000eae410d"),
    ],
)
async def test_headboard_fan_waits_for_feedback_to_advance(hass, page, first, second) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name(page, feature="I")) as (co, _):
            button = _entity(_button_entities_for(hass, co), "motosleep_fan", hass)
            await button.async_press()
            await button.async_press()
            assert bedgear.writes(co) == [bytes.fromhex(first), bytes.fromhex(second)] * 2
            assert co.controller_state.get(FAN_LEVEL) == 1


async def test_headboard_fan_keeps_display_but_restarts_cycle_after_idle(hass) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name("A", feature="I")) as (co, client):
            button = _entity(_button_entities_for(hass, co), "motosleep_fan", hass)
            _notify_moto(client, {18: "245"})
            assert co.controller_state.get(FAN_LEVEL) == 2
            replacement = await _idle_reconnect(co, client)
            assert co.controller_state.get(FAN_LEVEL) == 2
            replacement.write_gatt_char.reset_mock()
            await button.async_press()
            assert bedgear.writes(co) == [
                bytes.fromhex("2423812000c869410d"),
                bytes.fromhex("2423812100c868410d"),
            ]
            assert co.controller_state.get(FAN_LEVEL) == 1
            _notify_moto(replacement, {18: "000"})
            assert co.controller_state.get(FAN_LEVEL) == 0


async def test_headboard_fan_feedback_wins_during_the_second_write(hass) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name("A", feature="I")) as (co, client):
            button = _entity(_button_entities_for(hass, co), "motosleep_fan", hass)

            async def report(*_args, **_kwargs):
                if client.write_gatt_char.await_count == 2:
                    _notify_moto(client, {18: "255"})

            client.write_gatt_char.side_effect = report
            await button.async_press()
            assert co.controller_state.get(FAN_LEVEL) == 2
            await button.async_press()
            assert bedgear.writes(co)[-2:] == [
                bytes.fromhex("242381200000a1410d"), bytes.fromhex("242381210000a0410d"),
            ]


async def test_sync_select_shows_delivered_mode_until_receiver_feedback(hass) -> None:
    async with _receiver(hass, "HHC0000095CM0X") as (co, client):
        mode = _entity(_select_entities_for(hass, co), "motosleep_sync_connection", hass)
        await mode.async_select_option("wired")
        assert bedgear.writes(co) == [b"$#330490000100012R\r"]
        assert mode.current_option == "wired"
        characteristic, listener = client.start_notify.await_args.args
        listener(characteristic, bytearray(b"$" + _report(39, {24: "00000"}) + b"R\r\n"))
        assert mode.current_option == "wireless"


async def test_sync_select_rejects_delivery_on_a_replaced_connection(hass) -> None:
    async with _receiver(hass, "HHC0000095CM0X") as (co, client):
        mode = _entity(_select_entities_for(hass, co), "motosleep_sync_connection", hass)

        async def replace(*_args, **_kwargs):
            co._position_connection_generation += 1
            co.handle_controller_state_update(motosleep.SYNC_MODE, "wireless")

        client.write_gatt_char.side_effect = replace
        await mode.async_select_option("wired")
        assert mode.current_option == "wireless"


async def test_wr219_let_go_and_stop_differ_even_with_a_slow_write(hass) -> None:
    with virtual_clock() as clock:
        async with _receiver(hass, _moto_name("9")) as (co, client):
            cover = _entity(_cover_entities_for(hass, co), "head_tilt", hass)
            refresh = bytes.fromhex("242390310000a1410d")
            writes = []
            start = clock.time()

            async def delayed(_characteristic, frame, **kwargs):
                writes.append((round((clock.time() - start) * 1000), frame))
                if frame == refresh:
                    await asyncio.sleep(0.16)

            client.write_gatt_char.side_effect = delayed
            await cover.async_open_cover()
            assert [time for time, frame in writes if frame == refresh] == [100, 300, 500, 700, 900]
            assert [frame for _, frame in writes[-6:]] == [_ALT_STOP] * 6
            writes.clear()
            start = clock.time()
            movement = asyncio.create_task(cover.async_open_cover())
            await asyncio.sleep(0.15)
            await cover.async_stop_cover()
            await movement
            assert writes == [(100, refresh), *((260 + i * 100, _ZERO) for i in range(6))]


async def test_wr219_cleanup_stays_on_the_starting_link(hass) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name("9")) as (co, client):
            replacement = bedgear.client()
            cover = _entity(_cover_entities_for(hass, co), "head_tilt", hass)

            async def replace_link(*args, **kwargs):
                co._client = replacement
                client.is_connected = False

            client.write_gatt_char.side_effect = replace_link
            with pytest.raises(Exception, match="previous BLE connection"):
                await cover.async_open_cover()
            replacement.write_gatt_char.assert_not_awaited()


async def test_wrapped_panel_zero_short_home_and_tilt_down_use_direction_continuation(hass) -> None:
    with virtual_clock():
        async with _receiver(hass, "HHC0000000CM00") as (co, client):
            cover = _entity(_cover_entities_for(hass, co), "tilt", hass)
            home = _entity(_button_entities_for(hass, co), "preset_flat", hass)
            await home.async_press()
            assert bedgear.writes(co) == [b"$#$OR\r"] * 3
            client.write_gatt_char.reset_mock()
            with patch.object(type(co), "motor_pulse_count", 2):
                await cover.async_close_cover()
            assert bedgear.writes(co) == [b"$#$QR\r"] * 5


async def test_sequential_pair_releases_active_wr219_before_switching(hass) -> None:
    with virtual_clock():
        async with (
            _receiver(hass, _moto_name("9"), side=1) as (left, left_client),
            _receiver(hass, _moto_name("T"), side=2) as (right, right_client),
        ):
            right_client.is_connected = False
            pair_entry = MockConfigEntry(domain=DOMAIN, data={"pair_id": "motosleep-sequential"})
            pair_entry.add_to_hass(hass)
            pair = PairedBedCoordinator(
                hass, pair_entry, {SIDE_LEFT: left, SIDE_RIGHT: right}, connection_mode="sequential",
            )
            specs = left.controller.motor_control_specs
            tilt = next(spec for spec in specs if spec.key == "head_tilt")
            movement = asyncio.create_task(pair.async_execute_controller_command(
                tilt.open_fn, side=SIDE_LEFT, resource="motor:head_tilt"
            ))
            await asyncio.sleep(0.25)
            await pair.async_stop_motor(tilt.stop_fn, "motor:head_tilt", side=SIDE_LEFT)
            await movement
            assert bedgear.writes(left) == [bytes.fromhex("242390310000a1410d")] * 2 + [_ZERO] * 6
            right_client.write_gatt_char.assert_not_awaited()
            assert right.controller.static_traits.kind is DeviceKind.LIFT
            lift = right.controller.motor_control_specs[0]
            await pair.async_execute_controller_command(
                lift.close_fn, side=SIDE_RIGHT, resource="motor:lift"
            )
            assert bedgear.writes(right) == [bytes.fromhex("24230004000004410d")] * right.motor_pulse_count + [_ZERO] * 6
            assert bedgear.writes(left)[-6:] == [_ZERO] * 6


@pytest.mark.parametrize("ending", ["release", "cancel", "expire", "failed_release"])
async def test_concurrent_wr219_releases_both_through_hold_service(hass, ending) -> None:
    await async_register_services(hass)
    with virtual_clock():
        async with (
            _receiver(hass, _moto_name("9"), side=1) as (left, _),
            _receiver(hass, _moto_name("9"), side=2) as (right, right_client),
        ):
            pair_entry = MockConfigEntry(domain=DOMAIN, data={"pair_id": "motosleep-concurrent"})
            pair_entry.add_to_hass(hass)
            pair = PairedBedCoordinator(
                hass, pair_entry, {SIDE_LEFT: left, SIDE_RIGHT: right}, connection_mode="concurrent",
            )
            hold = {"device_id": ["pair"], "hold_owner": "card", "hold_generation": 1}

            async def right_write(_char, frame, **kwargs):
                if frame == _ALT_STOP:
                    await asyncio.sleep(0.025)
                    if ending == "failed_release":
                        raise ConnectionError("Right release write failed")

            right_client.write_gatt_char.side_effect = right_write
            with patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(pair, "both")], []),
            ):
                movement = asyncio.create_task(hass.services.async_call(
                    DOMAIN, "hold_control",
                    {
                        **hold, "control": "head_tilt_up",
                        "duration": 0.25 if ending == "expire" else 1,
                    },
                    blocking=True,
                ))
                await asyncio.sleep(0.25)
                if ending == "expire":
                    result = await movement
                else:
                    release, result = await asyncio.gather(
                        hass.services.async_call(
                            DOMAIN, "stop_all",
                            {**hold, "hold_cancelled": ending == "cancel"},
                            blocking=True,
                        ),
                        movement,
                        return_exceptions=True,
                    )
                    if ending != "failed_release":
                        assert release is None
            if ending == "failed_release":
                assert isinstance(result, Exception)
                assert "Right release write failed" in str(result)
            else:
                assert result is None
                stop = _ALT_STOP if ending == "release" else _ZERO
                expected = [bytes.fromhex("242390310000a1410d")] * 2 + [stop] * 6
                assert bedgear.writes(left) == bedgear.writes(right) == expected


@pytest.mark.parametrize("page", "AB")
async def test_headboard_desired_power_requires_current_report(hass, page) -> None:
    async with _receiver(hass, _moto_name(page, led="B")) as (co, client):
        light = _entity(_light_entities_for(hass, co), "under_bed_lights", hass)
        with pytest.raises(ServiceValidationError) as error:
            await light.async_turn_off()
        assert error.value.translation_key == "light_state_unknown"
        client.write_gatt_char.assert_not_awaited()

        await light.async_toggle()
        assert bedgear.writes(co) == [bytes.fromhex("242388c400004c410d")]
        client.write_gatt_char.reset_mock()
        _notify_moto(client, {20: "255"})
        await light.async_turn_on()
        client.write_gatt_char.assert_not_awaited()
        replacement = await _idle_reconnect(co, client)
        assert co.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        _notify_moto(client, {20: "255"})
        with pytest.raises(ServiceValidationError) as error:
            await light.async_turn_off()
        assert error.value.translation_key == "light_state_unknown"
        replacement.write_gatt_char.assert_not_awaited()
        _notify_moto(replacement, {20: "255"})
        await light.async_turn_off()
        assert bedgear.writes(co) == [bytes.fromhex("242388c400004c410d")]
        with pytest.raises(ServiceValidationError):
            await light.async_turn_off()
        assert len(bedgear.writes(co)) == 1


@pytest.mark.parametrize("brightness", [20, 255])
async def test_wrs_level_number_scales_last_selected_binary_color(hass, brightness) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name("0")) as (co, client):
            light = _entity(_light_entities_for(hass, co), "under_bed_lights", hass)
            level = _entity(_number_entities_for(hass, co), "light_level", hass)
            assert not level.should_poll
            remove_listener = co.register_controller_state_callback(light._handle_light_state)
            try:
                await light.async_turn_on(rgb_color=(255, 0, 0), brightness=brightness)
                assert light.is_on is (brightness == 255)
                assert co.controller_state.get(UNDER_BED_LIGHTS_ON) is (brightness == 255)
                assert co.controller_state.get(UNDER_BED_LIGHTS_RGB) == (255, 0, 0)
                if brightness == 20:
                    assert bedgear.writes(co) == [
                        bytes.fromhex("242381220000a3410d"),
                        bytes.fromhex("242381230000a2410d"),
                        bytes.fromhex("242381240000a5410d"),
                    ]
                client.write_gatt_char.reset_mock()
                await level.async_set_native_value(128)
                assert light.is_on is True
                assert light.rgb_color == (255, 0, 0)
                assert bedgear.writes(co) == [
                    bytes.fromhex("24238122008023410d"),
                    bytes.fromhex("242381230000a2410d"),
                    bytes.fromhex("242381240000a5410d"),
                ]
            finally:
                remove_listener()


@pytest.mark.parametrize("page", "AB")
async def test_rgb_headboard_feedback_preserves_color_across_light_commands(hass, page) -> None:
    red_green_blue = [
        bytes.fromhex("24238122008023410d"),
        bytes.fromhex("242381230040e2410d"),
        bytes.fromhex("24238124002085410d"),
    ]
    off = [
        bytes.fromhex("242381220000a3410d"),
        bytes.fromhex("242381230000a2410d"),
        bytes.fromhex("242381240000a5410d"),
    ]
    with virtual_clock():
        async with _receiver(hass, _moto_name(page)) as (co, client):
            light = _entity(_light_entities_for(hass, co), "under_bed_lights", hass)
            level = _entity(_number_entities_for(hass, co), "light_level", hass)
            remove_listener = co.register_controller_state_callback(light._handle_light_state)
            try:
                await light.async_turn_on(rgb_color=(255, 128, 64), brightness=128)
                assert bedgear.writes(co) == red_green_blue
                _notify_moto(client, {20: "128", 21: "064", 22: "032"})
                client.write_gatt_char.reset_mock()
                await light.async_turn_on(brightness=128)
                assert bedgear.writes(co) == red_green_blue
                assert light.rgb_color == (255, 128, 64)
                assert light.brightness == 128

                client.write_gatt_char.reset_mock()
                await light.async_turn_off()
                assert bedgear.writes(co) == off
                _notify_moto(client, {})
                assert light.is_on is False
                assert light.rgb_color == (255, 128, 64)
                assert light.brightness == 128
                client.write_gatt_char.reset_mock()
                await light.async_turn_on()
                assert bedgear.writes(co) == red_green_blue

                replacement = await _idle_reconnect(co, client)
                _notify_moto(client, {})
                assert light.is_on is True
                _notify_moto(replacement, {20: "000", 21: "352", 22: "048"})
                assert light.rgb_color == (0, 255, 128)
                assert light.brightness == 96
                await level.async_set_native_value(128)
                assert bedgear.writes(co) == [
                    bytes.fromhex("242381220000a3410d"),
                    bytes.fromhex("24238123008022410d"),
                    bytes.fromhex("242381240040e5410d"),
                ]
            finally:
                remove_listener()


@pytest.mark.parametrize("page", "AB")
@pytest.mark.parametrize(
    ("color", "brightness", "output", "output_at_128"),
    [
        ((255, 128, 0), 40, (40, 0, 0), (128, 64, 0)),
        ((235, 23, 70), 255, (235, 0, 70), (118, 0, 35)),
    ],
)
async def test_rgb_headboard_echo_keeps_selected_color_and_brightness(
    hass, page, color, brightness, output, output_at_128,
) -> None:
    registers = (0x8122, 0x8123, 0x8124)
    with virtual_clock():
        async with _receiver(hass, _moto_name(page)) as (co, client):
            light = _entity(_light_entities_for(hass, co), "under_bed_lights", hass)
            remove_listener = co.register_controller_state_callback(light._handle_light_state)
            previous_color = (255, 255, 255)
            _notify_moto(client, {20: "255", 21: "255", 22: "255"})
            assert light.rgb_color == previous_color
            assert light.brightness == 255

            report = {index: str(channel) for index, channel in enumerate(output, start=20)}
            pending_states = []

            async def receive_echo(*_args, **_kwargs):
                if client.write_gatt_char.await_count == 3:
                    _notify_moto(client, report)
                    pending_states.append((light.rgb_color, light.brightness))

            client.write_gatt_char.side_effect = receive_echo
            try:
                await light.async_turn_on(rgb_color=color, brightness=brightness)
                assert bedgear.writes(co) == [
                    binary_command(register, value)
                    for register, value in zip(registers, output, strict=True)
                ]
                assert pending_states == [(previous_color, 255)]
                assert (light.rgb_color, light.brightness) == (color, brightness)

                _notify_moto(client, report)
                assert (light.rgb_color, light.brightness) == (color, brightness)
                client.write_gatt_char.side_effect = None
                client.write_gatt_char.reset_mock()
                await light.async_turn_on(brightness=128)
                assert bedgear.writes(co) == [
                    binary_command(register, value)
                    for register, value in zip(registers, output_at_128, strict=True)
                ]
            finally:
                remove_listener()


@pytest.mark.parametrize("invalid_rgb", ["invalid", "0x60", "-96", "6é4"])
async def test_rgb_headboard_ignores_incomplete_and_invalid_color_reports(hass, invalid_rgb) -> None:
    async with _receiver(hass, _moto_name("A")) as (co, client):
        characteristic, listener = client.start_notify.await_args.args
        valid_packet = _report(89, {20: "128", 21: "064", 22: "032"})
        listener(characteristic, bytearray(b"$prefix  " + valid_packet + b"R\r\n"))
        assert co.controller_state.get(UNDER_BED_LIGHTS_ON) is True
        assert co.controller_state.get(UNDER_BED_LIGHTS_RGB) == (255, 128, 64)
        assert co.controller_state.get(LIGHT_LEVEL) == 128

        packet = _report(89, {18: "2x00", 20: "035", 21: invalid_rgb, 22: "073"})
        listener(characteristic, bytearray(b"$prefix  " + packet))
        assert co.controller_state.get(FAN_LEVEL) == 0
        listener(characteristic, bytearray(b"R\r\n"))
        assert co.controller_state.get(FAN_LEVEL) == 1
        assert co.controller_state.get(UNDER_BED_LIGHTS_ON) is True
        assert co.controller_state.get(UNDER_BED_LIGHTS_RGB) == (255, 128, 64)
        assert co.controller_state.get(LIGHT_LEVEL) == 128


@pytest.mark.parametrize(("stop_ms", "channels"), [(45, 1), (145, 2), (245, 3)])
async def test_rgb_stop_only_publishes_a_complete_channel_write(hass, stop_ms, channels) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name("0")) as (co, client):
            light = _entity(_light_entities_for(hass, co), "under_bed_lights", hass)
            color = (255, 128, 64)
            command = asyncio.create_task(light.async_turn_on(rgb_color=color, brightness=200))
            await asyncio.sleep(stop_ms / 1000)
            await co.async_stop_command()
            await command
            assert [frame[3] for frame in bedgear.writes(co)[:channels]] == [0x22, 0x23, 0x24][:channels]
            assert bedgear.writes(co)[channels:] == [_ZERO] * 6
            assert co.controller_state.get(UNDER_BED_LIGHTS_RGB) == (color if channels == 3 else None)
            assert co.controller_state.get(LIGHT_LEVEL) == (200 if channels == 3 else None)


@pytest.mark.parametrize("setting", ["rgb", "vibration", "fan"])
async def test_settings_from_previous_connection_cannot_replace_feedback(hass, setting) -> None:
    with virtual_clock():
        async with _receiver(hass, _moto_name("A" if setting == "fan" else "0")) as (co, client):
            if setting == "rgb":
                key, fresh, skip = UNDER_BED_LIGHTS_RGB, (255, 0, 0), 2
                entity = _entity(_light_entities_for(hass, co), "under_bed_lights", hass)
                operation = entity.async_turn_on(rgb_color=(40, 255, 8))
            else:
                key, fresh, skip = (FAN_LEVEL, 2, 1) if setting == "fan" else (MASSAGE_LEVELS[0], 3, 0)
                entity = _entity(
                    _button_entities_for(hass, co),
                    "motosleep_fan" if setting == "fan" else "motosleep_vibration_0",
                    hass,
                )
                operation = entity.async_press()

            async def write(*_args, **_kwargs):
                if client.write_gatt_char.await_count == skip + 1:
                    co._position_connection_generation += 1
                    co.handle_controller_state_update(key, fresh)

            client.write_gatt_char.side_effect = write
            await operation
            assert co.controller_state.get(key) == fresh


@pytest.mark.parametrize(
    ("name", "motor", "refresh", "release", "release_count", "enabled", "ending", "release_ms"),
    [
        ("HHC0000096CM00", "auxiliary", b"$#$PR\r", b"$#$bR\r", 5, False, "finish", 250),
        ("HHC0000096CM00", "lumbar", b"$#$pR\r", b"$#$bR\r", 5, False, "finish", 250),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "finish", 250),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "slow", 250),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "stall", 250),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "settle", 260),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "blocked", 270),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "native_busy", 250),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "proxy", 260),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "proxy_stall", 700),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "proxy_tap", 700),
        ("MOTOB00T4DQNX0", "lift", _LIFT_UP, _ZERO, 6, True, "stop", 225),
    ],
)
async def test_timed_move_uses_advertised_hold_until_requested_deadline(
    hass, monkeypatch, name, motor, refresh, release, release_count, enabled, ending, release_ms,
) -> None:
    await async_register_services(hass)
    with virtual_clock() as clock:
        async with _receiver(hass, name) as (co, client):
            services = client.services
            if ending in {"proxy", "proxy_stall", "proxy_tap", "native_busy"}:
                client.services = MagicMock()
                client.services.__iter__.side_effect = lambda: iter(services)
                client.services.get_characteristic.return_value = services[0].characteristics[0]
            if ending in {"proxy", "proxy_stall", "proxy_tap"}:
                proxy = SimpleNamespace(
                    _client=object(),
                    _address_as_int=int(co.address.replace(":", ""), 16),
                    _source="proxy",
                    is_connected=True,
                )
                monkeypatch.setattr(motosleep, "esphome_peer", lambda *_: proxy)
                monkeypatch.setattr(proxy_write, "esphome_backend", lambda _: proxy)
                monkeypatch.setattr(proxy_write, "client_source", lambda _: proxy._source)
            cover = _entity(_cover_entities_for(hass, co), motor, hass)
            assert cover.entity_registry_enabled_default is enabled
            writes = []
            start = clock.time()
            writing = False
            rejected_writes = []

            if ending == "native_busy":
                from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS

                async def reject(message):
                    assert message.body[0] == refresh
                    rejected_writes.append(round((clock.time() - start) * 1000))
                    return SimpleNamespace(error_name=BLUEZ_ERROR_IN_PROGRESS)

                services[0].characteristics[0].obj = ("/test/characteristic",)
                native = SimpleNamespace(_bus=SimpleNamespace(call=reject))
                client._backend = native
                monkeypatch.setattr(motosleep, "native_bluez_backend", lambda _: native)

            async def write(_char, frame, **kwargs):
                nonlocal writing
                assert not writing
                writing = True
                writes.append((round((clock.time() - start) * 1000), frame))
                try:
                    if ending in {"slow", "proxy"} and len(writes) == 2:
                        await asyncio.sleep(0.06)
                    elif ending in {"stall", "settle", "proxy_stall", "proxy_tap"} and len(writes) == 2:
                        try:
                            await asyncio.Event().wait()
                        finally:
                            if ending == "settle":
                                await asyncio.sleep(0.01)
                finally:
                    writing = False

            client.write_gatt_char.side_effect = write
            with patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(co, "both")], []),
            ):
                if ending == "blocked":
                    await co.controller._ble_lock.acquire()
                operation = cover.async_open_cover() if ending == "proxy_tap" else hass.services.async_call(
                    DOMAIN, "timed_move",
                    {"device_id": ["bed"], "motor": motor, "direction": "up", "duration_ms": 250},
                    blocking=True,
                )
                movement = asyncio.create_task(operation)
                if ending == "stop":
                    await asyncio.sleep(0.225)
                    await hass.services.async_call(
                        DOMAIN, "stop_all", {"device_id": ["bed"]}, blocking=True,
                    )
                elif ending == "blocked":
                    await asyncio.sleep(0.27)
                    co.controller._ble_lock.release()
                if ending in {"proxy_stall", "proxy_tap"}:
                    with pytest.raises(HomeAssistantError) as error:
                        await movement
                    assert error.value.translation_key == "bed_stop_unconfirmed"
                else:
                    await movement
            moves = [] if ending in {"blocked", "native_busy"} else [(100, refresh), (200, refresh)]
            assert writes[:len(moves) + 1] == [*moves, (release_ms, release)]
            assert [frame for _, frame in writes[len(moves):]] == [release] * release_count
            if ending == "native_busy":
                assert rejected_writes == list(range(100, 250, 10))
            elif ending == "proxy_tap":
                assert motosleep.async_get_connect_lock(hass, co.address).proxy_disconnect_pending
                with pytest.raises(HomeAssistantError):
                    await cover.async_close_cover()
                assert len(writes) == 8


async def test_wrapped_mixer_mode_keeps_delivered_volume_after_idle_reconnect(hass) -> None:
    async with _receiver(hass, "HHC0000095CM00") as (co, client):
        volume = _entity(_number_entities_for(hass, co), "motosleep_volume", hass)
        mode = _entity(_select_entities_for(hass, co), "motosleep_sound_mode", hass)
        await volume.async_set_native_value(12)
        assert bedgear.writes(co) == [b"$#M12\rR\r"]
        await mode.async_select_option("cinema")
        await _idle_reconnect(co, client)
        assert co.controller_state.get(MUSIC_MODE) == "cinema"
        await mode.async_select_option("vocal")
        assert bedgear.writes(co) == [b"$#M12\r$#T15\r$#B19\r$#V17\rR\r"]


def test_moto_status_framing_same_chunk_and_split_reports() -> None:
    receiver = _MotoStatusReceiver()
    assert receiver.feed(b"$1 2") == []
    assert receiver.feed(b" 3R\r\n$00065 x4R\r\n$9") == ["1 2 3", "00065 x4"]
    assert receiver.feed(b" 8R\r\n") == ["9 8"]


@pytest.mark.parametrize("name", ["MOTOB0004DQNX0", "MOTOUnknown"])
async def test_configuration_service_requires_confirmation_and_writes_exact_fields(hass, name) -> None:
    await async_register_services(hass)
    with virtual_clock():
        async with _receiver(hass, name) as (co, client):
            writes = []
            start = asyncio.get_running_loop().time()

            async def record(_, frame, **kwargs):
                writes.append((round((asyncio.get_running_loop().time() - start) * 1000), frame))

            client.write_gatt_char.side_effect = record
            with patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(co, "both")], []),
            ):
                async def configure(new_name, confirmed):
                    await hass.services.async_call(DOMAIN, "motosleep_configure_receiver", {
                        CONF_DEVICE_ID: ["bed"], ATTR_NAME: new_name, "confirmed": confirmed,
                    }, blocking=True)

                with pytest.raises(ServiceValidationError):
                    await configure("MOTOB0005DRNN0", False)
                with pytest.raises(ServiceValidationError):
                    await configure("MOTOB00T5DRNN0", True)
                assert writes == []
                await configure("MOTOB0005DRNN0", True)
            assert writes == [
                (index * 200, bytes.fromhex(frame))
                for index, frame in enumerate((
                    "242381ab004268410d", "242381ac00301d410d", "242381ad00301c410d",
                    "242381ae00301f410d", "242381af00351b410d", "242381b0004475410d",
                    "242381b1005262410d", "242381b2004e7d410d", "242381b3004e7c410d",
                    "242381b4003005410d",
                ))
            ]


@pytest.mark.parametrize("feature, expected_stop", [("A", []), ("Q", [_ZERO] * 6)])
async def test_wr219_uses_default_stop_until_status_applies_model_flag(hass, feature, expected_stop):
    with virtual_clock():
        async with _receiver(hass, _moto_name("9", feature=feature)) as (co, client):
            cover = _entity(_cover_entities_for(hass, co), "back", hass)
            await cover.async_open_cover()
            assert bedgear.writes(co)[-6:] == [_ZERO] * 6
            client.write_gatt_char.reset_mock()
            _notify_moto(client, {})
            await cover.async_open_cover()
            assert bedgear.writes(co) == [bytes.fromhex("2423000a00000a410d")] * co.motor_pulse_count + expected_stop


def _moto_name(page: str, *, feature: str = "Q", led: str = "D") -> str:
    """Build an exact-length name accepted by MotoPageModel."""
    return f"MOTOB00{page}4{led}{feature}NX0"


@pytest.mark.parametrize(
    ("name", "profile_id"),
    [
        ("HHC0000015CDEF", "power_bob_a15"),
        ("HHC0000035CDEF", "power_bob_d345"),
        ("HHC0000040CDEF", "power_bob_four"),
        ("HHC0000095CDEF", "power_bob_wr1140"),
        ("HHC0000000CDEF", "power_bob_zero"),
        ("HHC0000010CDEF", "power_bob_one"),
        ("HHC0000020CDEF", "power_bob_two"),
        ("HHC0000030CDEF", "power_bob_three"),
        ("HHC0000050CDEF", "power_bob_five"),
        ("HHC0000060CDEF", "power_bob_six"),
        ("HHC0000070CDEF", "power_bob_seven"),
        ("HHC0000080CDEF", "power_bob_eight"),
        ("HHC0000090CDEF", "power_bob_nine"),
        ("HHC00000D0CDEF", "power_bob_six_zg"),
        ("HHC0000065CDEF", "power_bob_three"),
        ("HHC0000075CDEF", "power_bob_three"),
    ],
)
def test_power_bob_selector_matrix(name: str, profile_id: str) -> None:
    """Every root selector from Power Bob 2.0.3 resolves independently."""
    assert len(name) == 14
    assert resolve_motosleep_profile(name).profile_id == profile_id
    assert resolve_motosleep_profile(name.lower()).profile_id == profile_id


def test_issue_445_name_routes_pq_to_lumbar() -> None:
    """The reported A15 name uses P/Q, not p/q, for manual lumbar."""
    profile = resolve_motosleep_profile("HHC0069815CDEF")

    assert profile.profile_id == "power_bob_a15"
    assert profile.transport is MotoSleepTransport.POWER_BOB_ASCII
    assert profile.motors["lumbar"] == ("P", "Q")
    assert "auxiliary" not in profile.motors


async def test_issue_468_short_panel_eight_keeps_home_preset() -> None:
    """The reported short HHC PanelEight bed retains its working Home action."""
    controller, client = _controller("HHC0120182CDEH")

    assert controller.profile.profile_id == "power_bob_eight"
    assert controller.supports_preset_flat is True

    await controller.preset_flat()

    client.write_gatt_char.assert_awaited_once_with(MOTOSLEEP_CHAR_UUID, b"$O", response=False)


@pytest.mark.parametrize(
    ("name", "profile_id"),
    [
        pytest.param("HHC0120182CDEH", "power_bob_eight", id="issue_470_panel_eight"),
        pytest.param("HHC0005772CDEF", "power_bob_seven", id="issue_973_panel_seven"),
        pytest.param("HHC4197815CDEF", "power_bob_a15", id="panel_a15_cb18b"),
        pytest.param("HHC0000082CDEI", "power_bob_eight", id="power_bob_eight_ignores_i"),
    ],
)
async def test_reported_short_panels_keep_toggle_only_light(name: str, profile_id: str) -> None:
    """The reported beds use their root light toggle, not generic RGB."""
    controller, client = _controller(name)

    assert controller.profile.profile_id == profile_id
    assert controller.profile.light_toggle == "A"
    assert controller.profile.rgb_light is False
    assert controller.supports_lights is True
    assert controller.supports_light_toggle_control is True
    assert controller.supports_light_color_control is False
    assert controller.supports_discrete_light_control is False

    await controller.lights_toggle()

    client.write_gatt_char.assert_awaited_once_with(MOTOSLEEP_CHAR_UUID, b"$A", response=False)


def test_power_bob_accepts_exact_length_name_containing_hhc() -> None:
    """Power Bob filters for a case-sensitive HHC substring, not a prefix."""
    profile = resolve_motosleep_profile("XXHHC000150000")

    assert len("XXHHC000150000") == 14
    assert profile.profile_id == "power_bob_a15"


@pytest.mark.parametrize("name", ["HHC5070345CDEF", "MOTOB0044DQNX0"])
def test_a_name_padded_with_empty_bytes_is_the_same_bed(name: str) -> None:
    assert resolve_motosleep_profile(f"{name}\0\0") == resolve_motosleep_profile(name)
    assert _is_motosleep_local_name(f"{name}\0\0".lower())


def test_unknown_model_gets_the_apps_default_panel() -> None:
    profile = resolve_motosleep_profile("XXHHC000X00000")

    assert profile.profile_id == "motosleep_hhc_one"
    assert set(profile.motors) == {"back", "neck", "legs"}


def test_power_bob_capabilities_are_not_universal() -> None:
    """PanelFive has one motor and Home, without lumbar, memory or lights."""
    profile = resolve_motosleep_profile("HHC0000050CDEF")

    assert profile.motors == {"back": ("K", "L")}
    assert profile.presets == {"flat": "O"}
    assert not profile.memory_recall
    assert profile.light_toggle is None


@pytest.mark.parametrize("name", ["HHC0000010CDEF", "HHC0000050CDEF"])
def test_power_bob_minimal_panels_keep_orthogonal_rgb_settings(name: str) -> None:
    """Mood/Night PanelRGB routing is independent of the root motor panel."""
    profile = resolve_motosleep_profile(name)
    controller, _client = _controller(name)

    assert profile.profile_id in {"power_bob_one", "power_bob_five"}
    assert profile.rgb_light is True
    assert profile.light_toggle is None
    assert controller.supports_light_color_control is True
    assert controller.supports_light_toggle_control is False


async def test_motosleep_shows_its_color_wheel_for_a_d_and_waits_longer(monkeypatch) -> None:
    """MotoSleep 5.1.7 `panel_rgb.dart`: the wheel is there for D, with 100 ms steps."""
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep", sleep)
    for name, step in (("HHC00000G0DDEF", 0.1), ("HHC0000000CDEF", 0.02)):
        controller, _client = _controller(name)
        assert controller.supports_light_color_control is True
        waits.clear()
        await controller.set_light_color((255, 0, 0))
        assert set(waits) == {step}


@pytest.mark.parametrize(("page", "rgb"), [("C", True), ("D", False)])
def test_power_bob_light_page_keeps_the_remote_toggle(page: str, rgb: bool) -> None:
    """Index 10 D selects Night (timer only), anything else Mood (colour).

    Either page sits beside the panel's own $A button, so the toggle stays.
    """
    from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, _should_add_button

    controller, _client = _controller(f"HHC0000000{page}DEF")
    toggle = next(d for d in BUTTON_DESCRIPTIONS if d.key == "toggle_light")

    assert controller.profile.profile_id == "power_bob_zero"
    assert controller.profile.rgb_light is rgb
    assert controller.supports_light_color_control is rgb
    assert controller.profile.motion_timer is True
    assert controller.profile.light_toggle == "A"
    assert _should_add_button(toggle, controller, False) is True


K, M, P, LOW = ("K", "L"), ("M", "N"), ("P", "Q"), ("p", "q")
BACK, LEGS = {"back": ("back", K)}, {"legs": ("legs", M)}


@pytest.mark.parametrize(
    ("name", "motors", "spare"),
    [
        # Names from owners' reports.
        ("HHC0069815CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", P)}, ()),
        ("HHC0069835CDEF", {**BACK, **LEGS, "auxiliary": ("neck", P)}, ()),
        ("HHC5070345CDEF", {**BACK, **LEGS, "auxiliary": ("lumbar", P)}, ()),
        ("HHC3611243CDEF", {**BACK, **LEGS, "auxiliary_2": ("neck", P)}, ("auxiliary_1",)),
        ("HHC2920282CDEF", {**BACK, **LEGS}, ()),
        ("HHC0005772CDEF", {**BACK, **LEGS}, ()),
        # The other models with a third or fourth motor.
        ("HHC0000000CDEF", {**BACK, **LEGS, "lumbar": ("head_feet", LOW), "tilt": ("tilt", P)}, ()),
        ("HHC0000011CDEF", BACK, ()),
        ("HHC0000016CDEF", {**BACK, **LEGS, "tilt": ("tilt", P)}, ()),
        ("HHC0000023CDEF", {**BACK, **LEGS, "auxiliary_2": ("neck", P)}, ("auxiliary_1",)),
        ("HHC0000025CDEF", {**BACK, **LEGS, "auxiliary_2": ("lumbar", P)}, ("auxiliary_1",)),
        ("HHC0000034CDEF", {**BACK, **LEGS, "neck": ("neck", P), "lumbar": ("lumbar", LOW)}, ()),
        ("HHC0000036CDEF", {**BACK, **LEGS, "tilt": ("tilt", P)}, ()),
        ("HHC0000041CDEF", BACK, ("legs", "auxiliary_1", "auxiliary_2")),
        ("HHC0000042CDEF", {**BACK, **LEGS}, ("auxiliary_1", "auxiliary_2")),
        (
            "HHC0000044CDEF",
            {**BACK, **LEGS, "auxiliary_1": ("lumbar", LOW), "auxiliary_2": ("neck", P)},
            (),
        ),
        ("HHC0000046CDEF", {**BACK, **LEGS, "auxiliary_2": ("tilt", P)}, ("auxiliary_1",)),
        (
            "HHC0000055CDEF",
            {**BACK, **LEGS, "auxiliary_1": ("tilt", LOW), "auxiliary_2": ("neck", P)},
            (),
        ),
        ("HHC0000065CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", P)}, ()),
        ("HHC0000075CDEF", {**BACK, **LEGS, "neck": ("neck", P), "lumbar": ("lumbar", LOW)}, ()),
        ("HHC0000085CDEF", {**BACK, **LEGS, "auxiliary": ("tilt", P)}, ()),
        ("HHC0000095CDEF", {**BACK, **LEGS, "auxiliary": ("tilt", P)}, ("lumbar",)),
        ("HHC0000096CDEF", {**BACK, **LEGS}, ("lumbar", "auxiliary")),
        (
            "HHC0000097CDEF",
            {**BACK, **LEGS, "auxiliary": ("neck", P), "lumbar": ("lumbar", LOW)},
            (),
        ),
        ("HHC0000098CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", LOW)}, ("auxiliary",)),
        ("HHC00000C0CDEF", {**BACK, **LEGS, "auxiliary": ("neck", P)}, ()),
        ("HHC00000G0CDEF", {**BACK, **LEGS, "lumbar": ("lumbar", LOW)}, ()),
        ("HHC00000H0CDEF", {**BACK, **LEGS, "tilt": ("tilt", LOW)}, ()),
        ("HHC00000I0CDEF", BACK, ()),
        # "H" as character 13 puts the third motor of these panels on the other keys.
        ("HHC0000015CDEH", {**BACK, **LEGS, "lumbar": ("lumbar", LOW)}, ()),
        ("HHC0000035CDEH", {**BACK, **LEGS, "auxiliary": ("neck", LOW)}, ()),
        ("HHC0000045CDHF", {**BACK, **LEGS, "auxiliary": ("lumbar", LOW)}, ()),
        # Wrapped keys move the same motors.
        ("HHC0000043CMEF", {**BACK, **LEGS, "auxiliary_2": ("neck", P)}, ("auxiliary_1",)),
    ],
)
def test_each_model_has_the_motors_its_app_draws(name, motors, spare) -> None:
    """Released motors keep their key and get the app's name. One that the app does
    not draw on this model stays too, off for new setups."""
    controller, _client = _controller(name)
    profile = controller.profile

    assert {key: (profile.motor_labels[key], pair) for key, pair in profile.motors.items()} == motors
    descriptions = [_build_cover_description(spec) for spec in controller.motor_control_specs]
    assert {(d.key, d.translation_key, d.entity_registry_enabled_default) for d in descriptions} == {
        *((key, label, True) for key, (label, _pair) in motors.items()),
        *((key, key, False) for key in spare),
    }


@pytest.mark.parametrize("name", ["HHC0000043CDEF", "HHC0000043CMEF", "HHC00000G0CDEF", "HHC00000J0CEEF"])
def test_every_hhc_model_keeps_power_bobs_settings(name: str) -> None:
    controller, _client = _controller(name)

    assert controller.supports_light_color_control and controller.supports_light_level_control
    assert controller.controller_number_specs[0].key == "power_bob_motion_sensor_timer"
    assert controller.supports_clock_sync is (name[11] == "E")


@pytest.mark.parametrize(
    ("models", "labels", "enabled"),
    [
        (("35", "35"), {"back", "legs", "neck"}, {"back", "legs", "neck"}),
        # Neck on one side and Lumbar on the other keep the released neutral name.
        (("35", "45"), {"back", "legs", "auxiliary"}, {"back", "legs", "auxiliary"}),
        # Only model 43 draws the second pair, whichever side comes first.
        (("43", "41"), {"back", "legs", "auxiliary_1", "auxiliary_2"}, {"back"}),
        (("41", "43"), {"back", "legs", "auxiliary_1", "auxiliary_2"}, {"back"}),
    ],
)
def test_pair_buttons_of_two_different_models(models, labels, enabled) -> None:
    sides = [
        SimpleNamespace(
            controller_side=None, capability_controller=_controller(f"HHC00000{model}CDEF")[0]
        )
        for model in models
    ]
    buttons = _combined_motor_buttons_for(MagicMock(pair_id="pair", device_info={}), sides)
    up = [b for b in buttons if b._attr_unique_id.endswith("_up_both")]

    assert {b._attr_translation_key.removesuffix("_up") for b in up} == labels
    assert {
        b._attr_translation_key.removesuffix("_up")
        for b in up
        if b._attr_entity_registry_enabled_default
    } == enabled


@pytest.mark.parametrize("name", ["HHC0000036CDEF", "HHC0000036CDHF", "HHC0000036CDEH"])
def test_neither_app_draws_massage_on_model_36(name: str) -> None:
    profile, other = resolve_motosleep_profile(name), resolve_motosleep_profile("HHC0000035CDEF")
    assert not profile.massage
    assert set(profile.presets) > set(other.presets)
    assert set(other.massage) == {"head_toggle", "foot_toggle", "off"}


def test_panel_j_pair_identifies_each_rocker_in_both_directions() -> None:
    sides = [
        SimpleNamespace(
            controller_side=None, capability_controller=_controller("HHC00000J0CDEF")[0]
        )
        for _ in range(2)
    ]
    buttons = _combined_motor_buttons_for(MagicMock(pair_id="pair", device_info={}), sides)
    assert {
        button.unique_id: (button.translation_key, button.translation_placeholders)
        for button in buttons
    } == {
        f"pair_rocker_{number}_{direction}_both": (
            f"motosleep_rocker_{direction}", {"number": str(number)}
        )
        for number in (1, 2, 3)
        for direction in ("up", "down")
    }


def test_panel_j_uses_binary_stop_and_the_swing_page_has_one_memory() -> None:
    assert resolve_motosleep_profile("HHC00000J0CDEF").stop == (0, 6, 100)
    swing = resolve_motosleep_profile(_moto_name("8"))
    assert (swing.memory_recall, swing.memory_save) == ((0x800C,), (0x811D,))


@pytest.mark.parametrize(
    ("name", "timer", "red"),
    [
        ("HHC0000000CDEF", [b"$z", b"$#003190003000008R\r"], [b"$z", b"$#003150012000004R\r"]),
        ("HHC00000G0CDEF", [b"$z", b"$#003190003000008R\r"], [b"$z", b"$#003150012000004R\r"]),
        ("HHC00000G0BDEF", [b"$z", b"$#003190003000008R\r"], [b"$z", b"$#003150012000004R\r"]),
        ("HHC0000000CMEF", [b"$#003190003000008R\r"], [b"$#003150012000004R\r"]),
    ],
)
async def test_settings_frames_follow_the_name(name, timer, red) -> None:
    """Both apps put the register first. MotoSleep's writer drops $z for wrapped names."""
    controller, client = _controller(name)
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await controller.set_motion_timer(30)
        assert [c.args[1] for c in client.write_gatt_char.await_args_list] == timer
        client.write_gatt_char.reset_mock()
        await controller.set_light_color((255, 0, 0))
        assert [c.args[1] for c in client.write_gatt_char.await_args_list][: len(red)] == red


@pytest.mark.parametrize(
    ("properties", "report"),
    [
        ({"ffe1": ["write", "notify"]}, "ffe1"),  # The bed of issue #445.
        ({"ffe1": ["write"], "ffe2": ["notify"]}, "ffe2"),
        ({"ffe1": ["write-without-response", "notify"]}, "ffe1"),
        ({"ffe1": []}, "ffe1"),
    ],
)
def test_reports_come_from_the_channel_that_can_notify(properties, report) -> None:
    controller, client = _controller("HHC0069815CDEF")
    chars = [MagicMock(uuid=uuid, properties=props) for uuid, props in properties.items()]
    client.services = [MagicMock(uuid="ffe0", characteristics=chars)]
    characteristic = controller._report_characteristic()
    assert characteristic is not None and characteristic.uuid == report


@pytest.mark.parametrize(
    ("name", "profile_id"),
    [
        ("HHC00000F0CDEF", "motosleep_hhc_f"),
        ("HHC00000G0CDEF", "motosleep_hhc_g"),
        ("HHC00000H0CDEF", "motosleep_hhc_h"),
        ("HHC00000E0CDEF", "motosleep_hhc_e"),
        ("HHC0000035CMEF", "motosleep_hhc_d345"),
        ("HHC0000050CDEI", "power_bob_five_new"),
        ("HHC0000060CDEI", "power_bob_six_new"),
        ("HHC0000080CDEI", "power_bob_eight"),
    ],
)
def test_motosleep_only_models_and_options(name: str, profile_id: str) -> None:
    assert resolve_motosleep_profile(name).profile_id == profile_id
    assert resolve_motosleep_profile(name.lower()).profile_id == profile_id


async def test_character_11_selects_the_wrapped_frames() -> None:
    """The app wraps every key when it is an M."""
    controller, client = _controller("HHC0000015CMEF")
    await controller.preset_flat()
    assert client.write_gatt_char.await_args_list == [
        call(MOTOSLEEP_CHAR_UUID, b"$#$OR\r", response=True)
    ] * 3


def test_panel_e_can_save_the_anti_snore_position() -> None:
    assert resolve_motosleep_profile("HHC00000E0CDEF").auxiliary_action == "W"


@pytest.mark.parametrize(
    ("page", "profile_id"),
    [
        ("0", "motosleep_moto_wrs23ms"),
        ("1", "motosleep_moto_wrs14dmm"),
        ("2", "motosleep_moto_wrs18ms"),
        ("3", "motosleep_moto_wrs14ms"),
        ("4", "motosleep_moto_wrs20ms"),
        ("5", "motosleep_moto_wrs16ms"),
        ("6", "motosleep_moto_wrc30mms"),
        ("7", "motosleep_moto_wrs27ms"),
        ("8", "motosleep_moto_wrs20ms_swing"),
        ("9", "motosleep_moto_wr219"),
        ("A", "motosleep_moto_headboard_a"),
        ("B", "motosleep_moto_headboard_b"),
        ("T", "motosleep_moto_lift_table"),
    ],
)
def test_binary_moto_selector_matrix(page: str, profile_id: str) -> None:
    """All ten binary bed pages resolve from local-name index 7."""
    name = _moto_name(page)

    assert len(name) == 14
    assert resolve_motosleep_profile(name).profile_id == profile_id


@pytest.mark.parametrize(
    ("page", "expected_motors"),
    [
        (
            "0",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "head": (0x0020, 0x0010),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        ("1", {"back": (0x0020, 0x0010), "legs": (0x0200, 0x0100), "head": (0x0002, 0x0001)}),
        (
            "2",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        ("3", {"back": (0x0002, 0x0001), "legs": (0x0200, 0x0100), "feet": (0x0008, 0x0004)}),
        (
            "4",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "head": (0x0020, 0x0010),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        ("5", {"back": (0x0002, 0x0001), "legs": (0x0200, 0x0100), "feet": (0x0008, 0x0004)}),
        (
            "6",
            {
                "neck": (0x0020, 0x0010),
                "back": (0x0002, 0x0001),
                "lumbar": (0x0080, 0x0040),
                "legs": (0x0008, 0x0004),
            },
        ),
        ("7", {"back": (0x000A, 0x0005), "legs": (0x00A0, 0x0050), "lumbar": (0x0200, 0x0100)}),
        (
            "8",
            {
                "back": (0x0002, 0x0001),
                "legs": (0x0200, 0x0100),
                "head": (0x0020, 0x0010),
                "lumbar": (0x0080, 0x0040),
                "feet": (0x0008, 0x0004),
            },
        ),
        (
            "9",
            {
                "back": (0x000A, 0x0005), "lumbar": (0x0200, 0x0100), "legs": (0x00A0, 0x0050),
                "head_tilt": (0x9031, 0x9032), "lift": (0x9033, 0x9034), "foot_tilt": (0x9035, 0x9036),
            },
        ),
        ("A", {}),
        ("B", {}),
        ("T", {"lift": (0x0008, 0x0004)}),
    ],
)
async def test_binary_moto_motor_matrix(hass, page: str, expected_motors: dict[str, tuple[int, int]]) -> None:
    """Drive the app's direction words and both STOP policies through the covers."""
    expected_fixed = {
        "0": {"back", "legs"}, "1": {"back", "legs"}, "2": {"back", "legs"},
        "3": {"back", "legs"}, "4": {"back", "legs"}, "5": {"back", "legs"},
        "6": set(), "7": {"back", "legs"}, "8": {"back", "legs"}, "9": set(), "T": {"lift"},
    }.get(page, set())
    with virtual_clock():
        async with _receiver(hass, _moto_name(page, feature="A")) as (co, client):
            assert co.controller.profile.motors == expected_motors
            covers = _cover_entities_for(hass, co)
            for initial in (True, False):
                if not initial:
                    _notify_moto(client, {})
                for motor, (up, down) in expected_motors.items():
                    cover = _entity(covers, motor, hass)
                    for move, opcode in ((cover.async_open_cover, up), (cover.async_close_cover, down)):
                        client.write_gatt_char.reset_mock()
                        await move()
                        word = opcode.to_bytes(2, "big")
                        frame = b"$#" + word + bytes((0, 0, word[0] ^ word[1], 65, 13))
                        stop = _ALT_STOP if motor in {"head_tilt", "lift", "foot_tilt"} and page == "9" else _ZERO
                        tail = [stop] * 6 if initial or motor in expected_fixed else []
                        assert bedgear.writes(co) == [frame] * co.motor_pulse_count + tail


def test_binary_moto_unknown_name_is_conservative() -> None:
    """MOTO-like audio/amplifier names do not inherit bed controls."""
    profile = resolve_motosleep_profile("MOTOAMP")

    assert profile.profile_id == "motosleep_moto_unknown"
    assert not profile.motors
    assert profile.stop is None


def test_binary_moto_unmapped_page_uses_wrs23ms() -> None:
    profile = resolve_motosleep_profile(_moto_name("X"))

    assert profile.profile_id == "motosleep_moto_wrs23ms"
    assert profile.transport is MotoSleepTransport.MOTO_BINARY
    assert profile.motors == resolve_motosleep_profile(_moto_name("0")).motors


def test_lowercase_moto_name_routes_to_the_exact_binary_profile() -> None:
    """Case-insensitive detection and profile routing select the same model."""
    profile = resolve_motosleep_profile(_moto_name("4").lower())

    assert profile.profile_id == "motosleep_moto_wrs20ms"
    assert profile.transport is MotoSleepTransport.MOTO_BINARY
    assert profile.motors["lumbar"] == (0x0080, 0x0040)
    assert profile.stop == (0, 6, 100)


@pytest.mark.parametrize(
    ("command", "data", "expected"),
    [
        (0x0000, 0, "24230000000000410d"),
        (0x0002, 0, "24230002000002410d"),
        (0x8009, 0, "24238009000089410d"),
        (0x9088, 1, "24239088000119410d"),
    ],
)
def test_binary_frame_matches_clean_room_vectors(command: int, data: int, expected: str) -> None:
    """Binary framing and XOR match the frozen MotoSleep APK vectors."""
    assert binary_command(command, data).hex() == expected


def test_numeric_frame_order_differs_between_apps() -> None:
    """Power Bob and MotoSleep place selector/value fields in opposite order."""
    assert ascii_command(319, 128) == b"$#003190012800000R\r"
    assert ascii_command(128, 319) == b"$#001280031900000R\r"
    assert ascii_command(15) == b"$#000150000000004R\r"


def _controller(name: str) -> tuple[MotoSleepController, MagicMock]:
    client = MagicMock()
    client.is_connected = True
    client.services = []
    client.write_gatt_char = AsyncMock()
    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:FF"
    coordinator.client = client
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 1
    coordinator.record_command_trace = MagicMock()
    return MotoSleepController(coordinator, device_name=name), client


async def test_issue_445_manual_lumbar_writes_raw_p_uppercase() -> None:
    """A15 manual lumbar uses the Power Bob no-response P command, then the app's stop."""
    controller, client = _controller("HHC0069815CDEF")

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await controller.move_lumbar_up()

    assert sleep.await_args_list[0] == call(0.1)
    assert client.write_gatt_char.await_args_list == [
        call(MOTOSLEEP_CHAR_UUID, frame, response=False) for frame in (b"$P", *[b"$b"] * 5)
    ]


async def test_factory_passes_device_name_into_profile_routing(hass) -> None:
    """Controller creation retains the advertised name used by both APK routers."""
    coordinator = MagicMock(hass=hass)
    controller = await create_controller(
        coordinator,
        BED_TYPE_MOTOSLEEP,
        protocol_variant=None,
        client=None,
        device_name="HHC0069815CDEF",
    )

    assert isinstance(controller, MotoSleepController)
    assert controller.profile.profile_id == "power_bob_a15"


@pytest.mark.parametrize("raw", [_moto_name("4", feature="c"), None])
async def test_factory_prefers_receiver_name_to_platform_alias(hass, raw) -> None:
    stored = _moto_name("0", feature="c") if raw is None else "HHC0000015CDEF"
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_BLE_DEVICE_NAME: stored})
    coordinator = MagicMock(hass=hass, entry=entry)
    controller = await create_controller(
        coordinator, BED_TYPE_MOTOSLEEP, None, bedgear.client(),
        device_name="MOTOB0044DCNX0", advertisement_name="MOTOB0044DCNX0",
        advertisement_local_name=raw,
    )
    assert isinstance(controller, MotoSleepController)
    assert controller.profile == resolve_motosleep_profile(raw or stored)
    assert entry.data[CONF_BLE_DEVICE_NAME] == stored
    coordinator.persist_internal_entry_data.assert_not_called()


@pytest.mark.parametrize("stored_name", [None, "MOTOB0044CENX0"])
@pytest.mark.parametrize("paired", [False, True])
async def test_learned_packet_name_survives_reconnect(
    hass, monkeypatch, mock_establish_connection, mock_async_ble_device_from_address,
    enable_custom_integrations, stored_name, paired,
) -> None:
    left_name, right_name = "MOTOB0044CeNX0", "MOTOB0024CdNX0"
    left_address, right_address = "AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:02"

    def data(address, side):
        return {
            CONF_BED_TYPE: BED_TYPE_MOTOSLEEP,
            CONF_ADDRESS: address,
            CONF_NAME: "Bed",
            CONF_SIDE: side,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_CONNECTION_MODE: "idle",
        }

    left_data = data(left_address, SIDE_LEFT)
    if stored_name is not None:
        left_data[CONF_BLE_DEVICE_NAME] = stored_name
    if paired:
        entry_data = {
            CONF_BED_TYPE: BED_TYPE_MOTOSLEEP,
            CONF_PAIR_ID: "learn-names",
            CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
            CONF_PAIR_CHILDREN: [left_data, data(right_address, SIDE_RIGHT)],
            CONF_BLE_DEVICE_NAME: "HHC0000015CDEF",
        }
        options = {CONF_BLE_DEVICE_NAME: "HHC0000082CDEI"}
    else:
        entry_data = left_data
        options = {}
    entry = MockConfigEntry(
        domain=DOMAIN, data=entry_data, options=options, version=4, minor_version=3,
        unique_id=entry_data.get(CONF_PAIR_ID, left_address),
    )
    entry.add_to_hass(hass)

    devices = {
        address: SimpleNamespace(address=address, name=name.upper(), details={"source": "local"})
        for address, name in ((left_address, left_name), (right_address, right_name))
    }
    packet_names = {}
    if paired and stored_name is not None:
        packet_names[right_address] = "MOTOAMP"
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_: devices[address]

    def advertisement(_hass, address, **kwargs):
        name = packet_names.get(address)
        if name is None:
            return None
        octets = name.encode()
        return SimpleNamespace(
            name=devices[address].name,
            raw=bytes((len(octets) + 1, 0x09)) + octets,
            address=address,
            source="local",
            time=monotonic(),
            connectable=True,
            manufacturer_data={},
            service_data={},
            service_uuids=[MOTOSLEEP_SERVICE_UUID],
            rssi=-50,
            device=devices[address],
        )

    async def establish(_client_class, device, *_args, **_kwargs):
        client = bedgear.client()
        client.address = device.address
        client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        service = BleakGATTService(None, 1, MOTOSLEEP_SERVICE_UUID)
        client.services = BleakGATTServiceCollection()
        client.services.add_service(service)
        client.services.add_characteristic(BleakGATTCharacteristic(
            None, 2, MOTOSLEEP_CHAR_UUID, ["write", "notify"], lambda: 20, service,
        ))
        return client

    mock_establish_connection.side_effect = establish
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.bluetooth.async_last_service_info",
        advertisement,
    )
    reload_entry = AsyncMock()
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_entry)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = hass.data[DOMAIN][entry.entry_id]
    children = runtime.children if paired else {SIDE_LEFT: runtime}
    registry = er.async_get(hass)

    def stored(side):
        descriptor = get_child(entry.data, side) if paired else entry.data
        assert descriptor is not None
        return descriptor.get(CONF_BLE_DEVICE_NAME)

    def profile(side):
        controller = children[side].controller
        assert isinstance(controller, MotoSleepController)
        return controller.profile

    try:
        assert entry.version == 5
        rgb_id = children[SIDE_LEFT].entity_unique_id("under_bed_lights")
        assert registry.async_get_entity_id("light", DOMAIN, rgb_id) is None
        await runtime.async_disconnect()
        packet_names[left_address] = left_name
        assert await runtime.async_connect()
        await hass.async_block_till_done()
        assert stored(SIDE_LEFT) == left_name
        assert profile(SIDE_LEFT).speaker and profile(SIDE_LEFT).rgb_light
        light = registry.async_get_entity_id("light", DOMAIN, rgb_id)
        assert light is not None and hass.states.get(light) is not None
        assert hass.states.get(light).attributes["supported_color_modes"] == ["rgb"]
        if paired:
            assert stored(SIDE_RIGHT) is None
            assert CONF_BLE_DEVICE_NAME not in children[SIDE_RIGHT].entry.data
            assert profile(SIDE_RIGHT) == resolve_motosleep_profile(
                packet_names.get(right_address, right_name.upper())
            )
            assert entry.data[CONF_BLE_DEVICE_NAME] == "HHC0000015CDEF"
        await hass.async_block_till_done()
        reload_entry.assert_not_awaited()

        await runtime.async_disconnect()
        packet_names.pop(left_address)
        packet_names[right_address] = right_name
        assert await runtime.async_connect()
        assert profile(SIDE_LEFT) == resolve_motosleep_profile(left_name)
        if paired:
            assert stored(SIDE_RIGHT) == right_name
            assert profile(SIDE_RIGHT) == resolve_motosleep_profile(right_name)
            assert stored(SIDE_LEFT) == left_name
        await hass.async_block_till_done()
        reload_entry.assert_not_awaited()

        vibration_id = registry.async_get_entity_id(
            "button", DOMAIN, children[SIDE_LEFT].entity_unique_id("motosleep_vibration_0"),
        )
        assert vibration_id is not None
        registry.async_update_entity(vibration_id, disabled_by=None)
        assert await hass.config_entries.async_unload(entry.entry_id)
        packet_names.clear()
        assert await hass.config_entries.async_setup(entry.entry_id)
        runtime = hass.data[DOMAIN][entry.entry_id]
        children = runtime.children if paired else {SIDE_LEFT: runtime}
        assert await runtime.async_connect()
        assert profile(SIDE_LEFT) == resolve_motosleep_profile(left_name)
        if paired:
            assert profile(SIDE_RIGHT) == resolve_motosleep_profile(right_name)
        assert hass.states.get(vibration_id) is not None

        await runtime.async_disconnect()
        packet_names[left_address] = _moto_name("T", led="B")
        await asyncio.gather(
            hass.services.async_call("button", "press", {"entity_id": vibration_id}, blocking=True),
            return_exceptions=True,
        )
        await hass.async_block_till_done()
        assert profile(SIDE_LEFT) == resolve_motosleep_profile(packet_names[left_address])
        children[SIDE_LEFT].client.write_gatt_char.assert_not_awaited()
        assert registry.async_get_entity_id("light", DOMAIN, rgb_id) is None
        if paired:
            assert stored(SIDE_RIGHT) == right_name
    finally:
        if entry.entry_id in hass.data.get(DOMAIN, {}):
            await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_current_hhc_wraps_short_actions_and_stops_five_times() -> None:
    """MotoSleep HHC writes wrapped actions and the recovered release schedule."""
    controller, client = _controller("HHC00000G0CMEF")

    await controller.move_lumbar_up()

    calls = client.write_gatt_char.await_args_list
    assert calls[0].args[1] == b"$#$pR\r"
    assert [call.args[1] for call in calls[1:]] == [b"$#$bR\r"] * 5
    assert all(call.kwargs["response"] is True for call in calls)


async def test_panel_e_auxiliary_action_writes_exact_frame() -> None:
    """The neutral PanelE action follows its model's exact raw transport."""
    controller, client = _controller("HHC00000E0CDEF")

    await controller.auxiliary_action()

    client.write_gatt_char.assert_awaited_once_with(MOTOSLEEP_CHAR_UUID, b"$W", response=True)


@pytest.mark.parametrize(
    "last", ["ffe0", "ffe2_compatibility", "fff0", "incomplete", "propertyless", "dual", "indicate"]
)
async def test_moto_gatt_selects_last_coherent_route(hass, last) -> None:
    def char(uuid, *properties):
        return SimpleNamespace(uuid=uuid, properties=properties)

    ffe1 = char("0000ffe1-0000-1000-8000-00805f9b34fb", "write", "notify")
    ffe_writer = char(ffe1.uuid, "write")
    ffe2 = char("0000ffe2-0000-1000-8000-00805f9b34fb", "notify")
    fff1 = char("0000fff1-0000-1000-8000-00805f9b34fb", "write")
    fff2 = char("0000fff2-0000-1000-8000-00805f9b34fb", "notify")
    dual = char("fff1fff2-0000-1000-8000-00805f9b34fb", "write", "notify")
    indicate = char(ffe1.uuid, "write", "indicate")
    ffe = SimpleNamespace(uuid="0000ffe0-0000-1000-8000-00805f9b34fb", characteristics=[ffe1])
    ffe_compatibility = SimpleNamespace(uuid=ffe.uuid, characteristics=[ffe_writer, ffe2])
    fff = SimpleNamespace(uuid="0000fff0-0000-1000-8000-00805f9b34fb", characteristics=[fff1, fff2])
    stale = SimpleNamespace(uuid=fff.uuid, characteristics=[fff1])
    propertyless = SimpleNamespace(uuid=fff.uuid, characteristics=[char(fff1.uuid)])
    indicate_service = SimpleNamespace(uuid=ffe.uuid, characteristics=[indicate])
    dual_service = SimpleNamespace(uuid=fff.uuid, characteristics=[fff1, fff2, dual])
    services, writer, reader = {
        "ffe0": ([fff, ffe], ffe1, ffe1),
        "ffe2_compatibility": ([ffe_compatibility], ffe_writer, ffe2),
        "fff0": ([ffe, fff], fff1, fff2),
        "incomplete": ([ffe, stale], ffe1, ffe1),
        "propertyless": ([ffe, propertyless], ffe1, ffe1),
        "dual": ([ffe, dual_service], dual, dual),
        "indicate": ([indicate_service], indicate, indicate),
    }[last]

    async with _receiver(hass, _moto_name("9")) as (co, client):
        client.services = services
        client.start_notify.reset_mock()
        await co.controller.start_notify()
        client.start_notify.assert_awaited_once_with(reader, ANY)
        home = _entity(_button_entities_for(hass, co), "preset_flat", hass)
        await home.async_press()
        assert client.write_gatt_char.await_args.args[0] is writer
        assert bedgear.writes(co) == [bytes.fromhex("24235555000000410d")]


@pytest.mark.parametrize("name", ["HHC0000015CDEF", "Unidentified receiver"])
async def test_legacy_write_waiting_on_gatt_resolves_current_ffe1(hass, name):
    async with _receiver(hass, name) as (co, client):
        def services(handle):
            misleading = SimpleNamespace(
                uuid="0000fff0-0000-1000-8000-00805f9b34fb",
                characteristics=[SimpleNamespace(
                    uuid="fff1ffe1-0000-1000-8000-00805f9b34fb", handle=12, properties=["write"]
                )],
            )
            writer = SimpleNamespace(uuid=MOTOSLEEP_CHAR_UUID, handle=handle, properties=["write", "indicate"])
            return [misleading, SimpleNamespace(uuid=MOTOSLEEP_SERVICE_UUID, characteristics=[writer])], writer

        client.services, first = services(11)
        assert co.controller.control_characteristic_uuid == first.uuid
        async with co.controller._ble_lock:
            button = _entity(_button_entities_for(hass, co), "preset_flat", hass)
            action = asyncio.create_task(button.async_press())
            await hass.async_block_till_done()
            client.write_gatt_char.assert_not_awaited()
            client.services, refreshed = services(21)
        await action
        frame = b"$O" if name.startswith("HHC") else b"$#$OR\r"
        client.write_gatt_char.assert_awaited_once_with(refreshed, frame, response=not name.startswith("HHC"))


async def test_wr219_reads_stop_permission_on_an_indication_only_channel(hass):
    with virtual_clock():
        async with _receiver(hass, _moto_name("9", feature="A")) as (co, client):
            characteristic = client.services[0].characteristics[0]
            characteristic.properties = ["write", "indicate"]
            await co.controller.stop_notify()
            client.start_notify.reset_mock()
            await co.controller.start_notify()
            _notify_moto(client, {})
            tilt = _entity(_cover_entities_for(hass, co), "head_tilt", hass)
            await tilt.async_open_cover()
            assert bedgear.writes(co) == [bytes.fromhex("242390310000a1410d")] * co.motor_pulse_count


async def test_wr219_refresh_and_release_resolve_live_proxy_handles(hass, monkeypatch):
    with virtual_clock():
        async with _receiver(hass, _moto_name("9")) as (co, client):
            def services(handle, *, reuse=False):
                service = BleakGATTService(None, 1, MOTOSLEEP_SERVICE_UUID)
                table = BleakGATTServiceCollection()
                table.add_service(service)
                table.add_characteristic(BleakGATTCharacteristic(
                    None, handle, MOTOSLEEP_CHAR_UUID, ["write", "notify"], lambda: 20, service,
                ))
                if reuse:
                    table.add_characteristic(BleakGATTCharacteristic(
                        None, 11, "00002a24-0000-1000-8000-00805f9b34fb", ["write"], lambda: 20, service,
                    ))
                return table

            client.services = services(11)
            proxy = SimpleNamespace(
                _client=object(), _address_as_int=int(co.address.replace(":", ""), 16),
                _source="proxy", is_connected=True,
            )
            monkeypatch.setattr(motosleep, "esphome_peer", lambda *_: proxy)
            monkeypatch.setattr(proxy_write, "esphome_backend", lambda _: proxy)
            monkeypatch.setattr(proxy_write, "client_source", lambda _: proxy._source)
            handles = []

            async def write(characteristic, _data, *, response):
                assert response
                handles.append(characteristic.handle)
                if len(handles) == 1:
                    client.services = services(21, reuse=True)

            client.write_gatt_char.side_effect = write
            cover = _entity(_cover_entities_for(hass, co), "head_tilt", hass)
            await cover.async_open_cover()
            assert handles == [11, *[21] * (co.motor_pulse_count - 1 + 6)]


async def test_moto_command_does_not_write_to_a_matching_uuid_under_an_unrelated_service(hass):
    async with _receiver(hass, _moto_name("9")) as (co, client):
        stray = SimpleNamespace(uuid=MOTOSLEEP_CHAR_UUID, properties=["write", "notify"])
        client.services = [SimpleNamespace(
            uuid="0000180a-0000-1000-8000-00805f9b34fb", characteristics=[stray]
        )]
        home = _entity(_button_entities_for(hass, co), "preset_flat", hass)
        with pytest.raises(HomeAssistantError):
            await home.async_press()
        client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("no_foot", [False, True])
@pytest.mark.parametrize("zero_gravity", [False, True])
@pytest.mark.parametrize("mode", ["0", "M"])
async def test_panel_seven_separate_massage_and_second_slot_gates(hass, no_foot, zero_gravity, mode):
    name = f"HHC0000070C{mode}{'H' if no_foot else '0'}{'Z' if zero_gravity else '0'}"
    with virtual_clock():
        async with _receiver(hass, name) as (co, client):
            buttons = _button_entities_for(hass, co)
            expected = {
                "massage_head_toggle": ["C"],
                "massage_all_off": ["D"],
                "program_memory_1": ["Z"],
                "preset_memory_1": ["U"],
            }
            if not no_foot:
                expected["massage_foot_toggle"] = ["B"]
            if zero_gravity:
                expected["preset_zero_g"] = ["T"] * 3
            else:
                expected.update({"preset_memory_2": ["V"], "program_memory_2": ["a"]})
            keys = {button.entity_description.key for button in buttons if hasattr(button, "entity_description")}
            assert ("massage_foot_toggle" in keys) is (not no_foot)
            assert ("preset_zero_g" in keys) is zero_gravity
            assert ("preset_memory_2" in keys) is (not zero_gravity)
            assert ("program_memory_2" in keys) is (not zero_gravity)
            for key, letters in expected.items():
                client.write_gatt_char.reset_mock()
                await _entity(buttons, key, hass).async_press()
                assert bedgear.writes(co) == [
                    (f"$#${letter}R\r" if mode == "M" else f"${letter}").encode() for letter in letters
                ]


@pytest.mark.parametrize(
    ("ending", "delay", "expected"),
    [("release", 0.05, [50, 150, 250]), ("release", 0.25, [100, 200, 250, 350, 450]),
     ("release", 0.55, [100, 200, 300, 400, 500]), ("cancel", 0.05, []), ("expire", 0.1, []),
     ("stop_during_tail", 0.05, [50]), ("slow", 0.55, [100]),
     ("slow", 0.25, [100, 600, 700, 800]), ("queued", 0.55, [500]),
     ("renewed", 0.55, [500])],
)
async def test_panel_seven_zero_gravity_card_lease(hass, ending, delay, expected):
    await async_register_services(hass)
    with virtual_clock() as clock:
        async with _receiver(hass, "hhc0000070c0hz") as (co, client):
            buttons = _button_entities_for(hass, co)
            button = _entity(buttons, "preset_zero_g", hass)
            assert button.extra_state_attributes["held_control"] == "preset_zero_g"
            assert not any(b.unique_id.endswith("_massage_foot_toggle") for b in buttons)
            hold = {"device_id": ["bed"], "hold_owner": "card", "hold_generation": 1}
            started = clock.time()
            attempts = []

            async def write(_char, frame, **kwargs):
                assert frame == b"$T" or (ending == "stop_during_tail" and frame == b"$b")
                if frame == b"$T":
                    attempts.append(round((clock.time() - started) * 1000))
                    if ending == "slow" and len(attempts) == 1:
                        await asyncio.sleep(0.5)

            client.write_gatt_char.side_effect = write
            with patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=([(co, "both")], []),
            ):
                movement = asyncio.create_task(hass.services.async_call(
                    DOMAIN, "hold_control",
                    {**hold, "control": "preset_zero_g", "duration": delay if ending == "expire" else 1},
                    blocking=True,
                ))
                if ending in ("queued", "renewed"):
                    async with co._command_lock:
                        await asyncio.sleep(0.4)
                    if ending == "renewed":
                        await hass.services.async_call(
                            DOMAIN, "hold_control", {**hold, "control": "preset_zero_g", "duration": 1},
                            blocking=True,
                        )
                if ending != "expire":
                    await asyncio.sleep(started + delay - clock.time())
                    release = asyncio.create_task(hass.services.async_call(
                        DOMAIN, "stop_all", {**hold, "hold_cancelled": ending == "cancel"}, blocking=True,
                    ))
                    if ending == "stop_during_tail":
                        await asyncio.sleep(0.025)
                        await hass.services.async_call(
                            DOMAIN, "stop_all", {"device_id": ["bed"]}, blocking=True,
                        )
                    await release
                await movement
            assert attempts == expected


@pytest.mark.parametrize("cancelled", [False, True])
async def test_panel_seven_short_card_release_during_connection(hass, cancelled):
    await async_register_services(hass)
    with virtual_clock():
        async with _receiver(hass, "HHC0000070CMHZ") as (co, client):
            client.is_connected = False
            preparing = asyncio.Event()
            ready = asyncio.Event()

            async def connect(**_kwargs):
                preparing.set()
                await ready.wait()
                client.is_connected = True
                co._link_ready = True
                return True

            gesture = {"device_id": ["bed"], "hold_owner": "cold-card", "hold_generation": 1}
            with (
                patch.object(co, "async_ensure_connected", side_effect=connect),
                patch(
                    "custom_components.adjustable_bed.services._resolve_sided_targets",
                    return_value=([(co, "both")], []),
                ),
            ):
                movement = asyncio.create_task(hass.services.async_call(
                    DOMAIN, "hold_control", {**gesture, "control": "preset_zero_g", "duration": 1},
                    blocking=True,
                ))
                await asyncio.wait_for(preparing.wait(), 1)
                await asyncio.sleep(0.05)
                release = asyncio.create_task(hass.services.async_call(
                    DOMAIN, "stop_all", {**gesture, "hold_cancelled": cancelled}, blocking=True,
                ))
                await asyncio.sleep(0.025)
                client.write_gatt_char.assert_not_awaited()
                ready.set()
                await asyncio.gather(movement, release)
            assert bedgear.writes(co) == ([] if cancelled else [b"$#$TR\r"] * 3)


@pytest.mark.parametrize("secondary", "5678")
async def test_wr1140_save_buttons_never_recall_a_position(hass, secondary):
    with virtual_clock() as clock:
        async with _receiver(hass, f"HHC000009{secondary}CM00") as (co, client):
            buttons = _button_entities_for(hass, co)
            for slot, save, recall in ((1, b"$#$ZR\r", b"$#$UR\r"), (2, b"$#$aR\r", b"$#$VR\r")):
                client.write_gatt_char.reset_mock()
                start = clock.now
                await _entity(buttons, f"program_memory_{slot}", hass).async_press()
                assert clock.now == start
                assert bedgear.writes(co) == [save]
                await _entity(buttons, f"preset_memory_{slot}", hass).async_press()
                assert clock.now == pytest.approx(start + 0.1)
                assert bedgear.writes(co) == [save, recall]


@pytest.mark.parametrize("model", "FGH")
async def test_hhc_massage_mode_has_a_binary_action_and_clear(hass, model):
    with virtual_clock():
        async with _receiver(hass, f"HHC00000{model}0CM00") as (co, _):
            await _entity(_button_entities_for(hass, co), "motosleep_massage_mode", hass).async_press()
            assert bedgear.writes(co) == [
                bytes.fromhex("242382e2000060410d"),
                bytes.fromhex("242381290000a8410d"),
            ]


@pytest.mark.parametrize("page", "012345678")
async def test_wrs_named_preset_saves_are_confirmed_and_do_not_recall(hass, page):
    async with _receiver(hass, _moto_name(page)) as (co, client):
        buttons = _button_entities_for(hass, co)
        frames = {
            "anti_snore": "2423811a00009b410d",
            "tv": "2423811b00009a410d",
            "zero_g": "2423811c00009d410d",
        }
        if page in "023456":
            frames["flat"] = "2423811f00009e410d"
        assert {
            button.unique_id.rsplit("motosleep_save_", 1)[1]
            for button in buttons if "motosleep_save_" in button.unique_id
        } == set(frames)
        for name, expected in frames.items():
            button = _entity(buttons, f"motosleep_save_{name}", hass)
            client.write_gatt_char.reset_mock()
            with pytest.raises(ServiceValidationError):
                await button.async_press()
            client.write_gatt_char.assert_not_awaited()
            await button.async_press_confirmed(True)
            assert bedgear.writes(co) == [bytes.fromhex(expected)]


@pytest.mark.parametrize(
    ("zone", "status", "frame", "release"),
    [(0, 76, "2423840b00008f410d", []), (1, 77, "24238415000091410d", [_ZERO] * 6)],
)
async def test_wr219_massage_reads_feedback_at_first_tick(hass, zone, status, frame, release):
    with virtual_clock():
        async with _receiver(hass, _moto_name("9", feature="U")) as (co, client):
            button = _entity(_button_entities_for(hass, co), f"motosleep_vibration_{zone}", hass)
            press = asyncio.create_task(button.async_press())
            await asyncio.sleep(0.05)
            client.write_gatt_char.assert_not_awaited()
            _notify_moto(client, {status: "2"})
            await press
            assert bedgear.writes(co) == [bytes.fromhex(frame), *release]


@pytest.mark.parametrize(
    ("feature", "values"),
    [("U", {76: "1", 77: "2"}), ("A", {18: "25", 19: "35", 25: "1200"})],
)
async def test_wr219_report_drives_massages_and_timer(hass, feature, values):
    with virtual_clock():
        async with _receiver(hass, _moto_name("9", feature=feature)) as (co, client):
            _notify_moto(client, {**values, 88: "0"})
            buttons = _button_entities_for(hass, co)
            head = _entity(buttons, "motosleep_vibration_0", hass)
            foot = _entity(buttons, "motosleep_vibration_1", hass)
            await head.async_press()
            await head.async_press()
            await foot.async_press()
            assert bedgear.writes(co) == [
                *[bytes.fromhex("2423840a00008e410d")] * 2,
                bytes.fromhex("24238415000091410d"),
                *[_ZERO] * 6,
            ]
            timer = _entity(_select_entities_for(hass, co), "massage_timer", hass)
            assert timer.options == ["10 min", "20 min", "30 min"]
            if feature == "A":
                assert timer.current_option == "20 min"
            client.write_gatt_char.reset_mock()
            for minutes, frame in (
                (10, "242381340258ef410d"), (20, "2423813404b001410d"), (30, "242381340708ba410d")
            ):
                await timer.async_select_option(f"{minutes} min")
                assert co.controller_state.get(MASSAGE_TIMER_MINUTES) == minutes
                assert bedgear.writes(co)[-1] == bytes.fromhex(frame)
            replacement = await _idle_reconnect(co, client)
            assert timer.current_option is None
            await head.async_press()
            assert replacement.write_gatt_char.await_args.args[1] == bytes.fromhex("2423840900008d410d")


async def test_power_bob_presets_and_memory_are_single_raw_no_response_writes() -> None:
    """Power Bob action buttons use their exact raw one-shot transport."""
    controller, client = _controller("HHC0069815CDEF")

    await controller.preset_flat()
    await controller.preset_memory(2)
    await controller.program_memory(1)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$O",
        b"$V",
        b"$Z",
    ]
    assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)


async def test_hhc_massage_uses_only_profile_proven_controls() -> None:
    """HHC massage capabilities and bytes come from the selected panel."""
    controller, client = _controller("HHC00000F0CMEF")

    assert controller.auto_enable_massage is True
    assert controller.supports_head_massage_toggle_control is True
    assert controller.supports_head_massage_intensity_step_control is False
    await controller.massage_head_toggle()
    await controller.massage_off()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$#$CR\r",
        b"$#$DR\r",
    ]


async def test_hhc_zero_profile_uses_separate_massage_intensity_actions() -> None:
    """PanelZero retains its extended head and foot massage command family."""
    controller, client = _controller("HHC0000000CDEF")

    assert controller.supports_head_massage_intensity_step_control is True
    assert controller.supports_foot_massage_intensity_step_control is True
    await controller.massage_head_up()
    await controller.massage_foot_down()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$G",
        b"$F",
    ]


async def test_hhc_zero_profile_routes_zone_on_off_actions_as_toggles() -> None:
    """PanelZero J/I actions retain their APK-proven on-off semantics."""
    controller, client = _controller("HHC0000000CDEF")

    assert controller.profile.massage["head_toggle"] == "J"
    assert controller.profile.massage["foot_toggle"] == "I"
    assert controller.supports_head_massage_toggle_control is True
    assert controller.supports_foot_massage_toggle_control is True
    await controller.massage_head_toggle()
    await controller.massage_foot_toggle()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$J",
        b"$I",
    ]


async def test_power_bob_rgb_matches_clean_room_channel_vectors() -> None:
    """Power Bob writes $z before each selector-before-value channel, 20 ms apart."""
    # Panel D345: A15 is toggle-only since its reported single-colour light.
    controller, client = _controller("HHC0069835CDEF")

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await controller.set_light_color((255, 128, 0))

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$z",
        b"$#003150012000004R\r",
        b"$z",
        b"$#003160006000002R\r",
        b"$z",
        b"$#003170000000005R\r",
    ]
    assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)
    assert sleep.await_args_list == [call(0.02)] * 5


async def test_rgb_off_uses_absolute_zero_channels() -> None:
    """RGB profiles expose idempotent off instead of the unrelated $A toggle."""
    controller, client = _controller("HHC0000050BMEI")

    assert controller.supports_discrete_light_control is True
    assert controller.supports_explicit_light_on_control is False
    await controller.lights_off()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        ascii_command(selector, 0) for selector in (315, 316, 317)
    ]


async def test_hhc_sync_uses_distinct_enable_and_disable_opcodes() -> None:
    """Current MainPanel bind state maps to the two proven numeric frames."""
    controller, client = _controller("HHC00000G0CMEF")

    assert controller.supports_synchro is True
    await controller.set_synchro(True)
    await controller.set_synchro(False)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$#000120000000003R\r",
        b"$#000150000000004R\r",
    ]


async def test_binary_preset_and_memory_frames_are_model_specific() -> None:
    """Normal MOTO pages use binary preset recall and save commands."""
    controller, client = _controller(_moto_name("4"))

    await controller.preset_tv()
    await controller.preset_memory(1)
    await controller.program_memory(2)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        binary_command(0x800A),
        binary_command(0x800C),
        binary_command(0x811E),
    ]


async def test_binary_standard_release_uses_six_zero_stop_frames() -> None:
    controller, client = _controller(_moto_name("4"))

    await controller.move_back_up()

    assert [call.args[1] for call in client.write_gatt_char.await_args_list[1:]] == [
        binary_command(0x0000, 0)
    ] * 6


async def test_binary_wr219_uses_second_stop_vector() -> None:
    """WR219 movement ends with six 0x9088/data=1 STOP frames."""
    controller, client = _controller(_moto_name("9"))

    await controller.hold_control("head_tilt_up", 150)

    calls = client.write_gatt_char.await_args_list
    assert calls[0].args[1] == bytes.fromhex("242390310000a1410d")
    assert [call.args[1] for call in calls[1:]] == [binary_command(0x9088, 1)] * 6


def test_swing_is_only_exposed_by_swing_models() -> None:
    """Binary swing commands are model-specific bed functions, not audio."""
    swing = _controller(_moto_name("8"))[0]
    wr219 = _controller(_moto_name("9"))[0]
    normal = _controller(_moto_name("4"))[0]

    assert swing.supports_preset_swing is True
    assert swing.profile.swing == 0x8014
    assert wr219.profile.swing == 0x9089
    assert normal.supports_preset_swing is False


async def test_power_bob_motion_sensor_timer_matches_app_vectors() -> None:
    """The timer writes $z, then register 319 with whole seconds 50 ms later."""
    controller, client = _controller("HHC0005772CDEF")

    (spec,) = controller.controller_number_specs
    assert (spec.native_min_value, spec.native_max_value, spec.native_step) == (0, 540, 1)
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await controller.set_motion_timer(30)
        await controller.set_motion_timer(0)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"$z",
        b"$#003190003000008R\r",
        b"$z",
        b"$#003190000000011R\r",
    ]
    assert sleep.await_args_list == [call(0.05), call(0.05)]
    assert resolve_motosleep_profile("MOTOB0044DQNX0").motion_timer is False


async def test_power_bob_brightness_scales_the_mood_light_channels(runtime) -> None:
    """Brightness scales each channel, like the app's slider, across a reconnect."""
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight

    hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    light.async_get_last_state = AsyncMock(return_value=None)
    await light.async_added_to_hass()
    co.client.write_gatt_char.reset_mock()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await light.async_turn_on(rgb_color=(255, 128, 0), brightness=128)
        # A reconnect builds a new controller; the colour comes from published state.
        co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
        await light.async_turn_on(brightness=64)
        await co.async_execute_controller_command(lambda ctrl: ctrl.set_light_level(0))

    channels = [w for w in bedgear.writes(co) if w != b"$z"]
    assert channels == [
        ascii_command(315, 60),
        ascii_command(316, 30),
        ascii_command(317, 0),
        ascii_command(315, 30),
        ascii_command(316, 15),
        ascii_command(317, 0),
        ascii_command(315, 0),
        ascii_command(316, 0),
        ascii_command(317, 0),
    ]
    assert light.is_on is False
    assert light.rgb_color == (255, 128, 0)


async def test_power_bob_motion_timer_cut_off_after_prefix_keeps_the_last_value(runtime) -> None:
    """Only `$z` reached the bed, so the bed keeps, and shows, its last timer."""
    from custom_components.adjustable_bed.beds.motosleep import MOTION_TIMER

    _hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await co.async_execute_controller_command(lambda ctrl: ctrl.set_motion_timer(60))
    co.client.write_gatt_char.reset_mock()

    async def cancel(_seconds: float) -> None:
        co.cancel_command.set()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep", cancel):
        await co.async_execute_controller_command(lambda ctrl: ctrl.set_motion_timer(30))

    assert bedgear.writes(co) == [b"$z"]
    assert co.controller_state[MOTION_TIMER] == 60


async def test_power_bob_light_power_follows_what_reached_the_channels(runtime) -> None:
    """A dim turn-on stays lit; a cut-off turn-off leaves power unknown."""
    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight
    from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON

    hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    light.async_get_last_state = AsyncMock(return_value=None)
    await light.async_added_to_hass()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await light.async_turn_on(rgb_color=(255, 128, 0), brightness=1)
        assert [w for w in bedgear.writes(co) if w != b"$z"] == [
            ascii_command(315, 1),
            ascii_command(316, 0),
            ascii_command(317, 0),
        ]
        assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
        assert light.is_on is True

        await light.async_turn_on(rgb_color=(255, 0, 0), brightness=255)
        assert light.is_on is True
        co.client.write_gatt_char.reset_mock()

        async def cut_off(_char, _data, **_kwargs) -> None:
            if co.client.write_gatt_char.await_count == 2:
                co.cancel_command.set()

        co.client.write_gatt_char.side_effect = cut_off
        await light.async_turn_off()

    assert bedgear.writes(co) == [b"$z", ascii_command(315, 0)]
    assert light.is_on is None


def _report(count: int, values: dict[int, str]) -> bytes:
    tokens = ["00000"] * count
    for index, value in values.items():
        tokens[index] = value
    return " ".join(tokens).encode()


def test_power_bob_status_framing_follows_the_app() -> None:
    """A `$` latches; a later notification ends the report at its CR, never the same one."""
    from custom_components.adjustable_bed.beds.motosleep import _StatusReceiver

    receiver = _StatusReceiver()
    assert receiver.feed(b"noise $12 34") is None
    assert receiver.feed(b" 56\r$78") == "12 34 56"
    assert receiver.feed(b" 90\r") == "78 90"
    assert _StatusReceiver().feed(b"$12 34\r") is None


async def test_power_bob_report_fills_in_only_unknown_state(runtime) -> None:
    """A report sets what Home Assistant does not know; later reports leave it."""
    from types import SimpleNamespace

    from custom_components.adjustable_bed.beds.motosleep import (
        ALARM_STRENGTH,
        ALARM_TIME,
        MOTION_TIMER,
    )
    from custom_components.adjustable_bed.state_keys import (
        LIGHT_LEVEL,
        UNDER_BED_LIGHTS_ON,
        UNDER_BED_LIGHTS_RGB,
    )

    _hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    char = SimpleNamespace(uuid=MOTOSLEEP_CHAR_UUID)
    values = {8: "06", 9: "30", 11: "00002", 28: "00060", 29: "00030", 54: "00600"}
    bed._on_notification(char, bytearray(b"$" + _report(75, values)))
    bed._on_notification(char, bytearray(b"\r"))

    assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
    assert co.controller_state[UNDER_BED_LIGHTS_RGB] == (255, 126, 0)
    assert co.controller_state[LIGHT_LEVEL] == 127
    assert co.controller_state[MOTION_TIMER] == 540
    assert co.controller_state[ALARM_TIME] == "06:30"
    assert co.controller_state[ALARM_STRENGTH] == 2

    bed._on_notification(char, bytearray(b"$" + _report(39, {18: "00120", 30: "00010"})))
    bed._on_notification(char, bytearray(b"\r"))
    assert co.controller_state[UNDER_BED_LIGHTS_RGB] == (255, 126, 0)
    assert co.controller_state[MOTION_TIMER] == 540


async def test_power_bob_black_report_fills_each_unknown_value(runtime) -> None:
    """A dark report fills each unknown value on its own; an invalid alarm time stays unknown."""
    from types import SimpleNamespace

    from custom_components.adjustable_bed.beds.motosleep import ALARM_TIME
    from custom_components.adjustable_bed.state_keys import (
        LIGHT_LEVEL,
        UNDER_BED_LIGHTS_ON,
        UNDER_BED_LIGHTS_RGB,
    )

    _hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    bed.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(True))
    char = SimpleNamespace(uuid=MOTOSLEEP_CHAR_UUID)
    bed._on_notification(char, bytearray(b"$" + _report(75, {8: "", 9: "30"})))
    bed._on_notification(char, bytearray(b"\r"))

    assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
    assert co.controller_state[LIGHT_LEVEL] == 0
    assert co.controller_state.get(UNDER_BED_LIGHTS_RGB) is None
    assert co.controller_state.get(ALARM_TIME) is None


async def test_power_bob_sets_the_clock_after_connecting(runtime) -> None:
    """Names with E at index 11 write `$z` and the local time 500 ms after connecting."""
    from datetime import datetime
    from types import SimpleNamespace

    hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    co.client.write_gatt_char.reset_mock()
    session = SimpleNamespace(hass=hass, is_current=lambda: True)

    with (
        patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep,
        patch(
            "custom_components.adjustable_bed.beds.motosleep.dt_util.now",
            return_value=datetime(2026, 1, 1, 7, 5, 9),
        ),
    ):
        await bed._startup(session)

    assert bedgear.writes(co) == [b"$z", b"$#759110000011A\r"]
    assert sleep.await_args_list == [call(0.5)]
    assert MotoSleepController(co, device_name="HHC0000000CDEF").supports_clock_sync is False

    # The app subscribes to FFE1 under FFE0 and sets the clock only once it finds it.
    co.client.start_notify.reset_mock()
    await bed.start_notify()
    report = co.client.services[0].characteristics[0]
    co.client.start_notify.assert_awaited_once_with(report, ANY)
    co.client.services = []
    co.client.write_gatt_char.reset_mock()
    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await bed._startup(session)
    assert bedgear.writes(co) == []


async def test_power_bob_alarm_matches_app_vectors(runtime) -> None:
    """The alarm writes `$z`, then HHMM00 and the strength code 50 ms later."""
    from homeassistant.util import dt as dt_util

    from custom_components.adjustable_bed.alarm import AlarmRequest
    from custom_components.adjustable_bed.beds.motosleep import ALARM_STRENGTH, ALARM_TIME

    _hass, co = runtime
    bed = MotoSleepController(co, device_name="HHC0000000CEEF")
    co._controller = bed
    co.client.write_gatt_char.reset_mock()
    now = dt_util.now()
    on = AlarmRequest(enabled=True, hour=6, minute=30, massage_intensity=2, reference_time=now)
    off = AlarmRequest(enabled=False, reference_time=now, time_provided=False)

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep") as sleep:
        await co.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(on))
        await co.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(off))
        bed.forward_controller_state_updates(ALARM_TIME(None))
        await co.async_execute_controller_command(lambda ctrl: ctrl.configure_alarm(off))

    assert bedgear.writes(co) == [
        b"$z",
        b"$#063000021900015R\r",
        b"$z",
        b"$#063000001700003R\r",
        b"$z",
        b"$#000000001700006R\r",
    ]
    assert sleep.await_args_list == [call(0.05)] * 3
    assert co.controller_state[ALARM_STRENGTH] == 0
    assert [spec.key for spec in bed.controller_state_sensor_specs] == [
        "power_bob_alarm",
        "power_bob_alarm_strength",
    ]
    assert MotoSleepController(co, device_name="HHC0000000CDEF").alarm_capability is None


async def test_power_bob_restored_light_keeps_colour_and_brightness(runtime) -> None:
    """After a restart, changing brightness keeps the restored colour, and vice versa."""
    from homeassistant.core import State

    from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight

    hass, co = runtime
    co._controller = MotoSleepController(co, device_name="HHC0000000CDEF")
    light = AdjustableBedLight(co, LIGHT_DESCRIPTION)
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    restored = State("light.bed", "on", {"rgb_color": (255, 0, 0), "brightness": 128})
    light.async_get_last_state = AsyncMock(return_value=restored)
    await light.async_added_to_hass()
    co.client.write_gatt_char.reset_mock()

    with patch("custom_components.adjustable_bed.beds.motosleep.asyncio.sleep"):
        await light.async_turn_on(brightness=64)
        await light.async_turn_on(rgb_color=(0, 255, 0))

    assert [w for w in bedgear.writes(co) if w != b"$z"] == [
        ascii_command(315, 30),
        ascii_command(316, 0),
        ascii_command(317, 0),
        ascii_command(315, 0),
        ascii_command(316, 30),
        ascii_command(317, 0),
    ]
