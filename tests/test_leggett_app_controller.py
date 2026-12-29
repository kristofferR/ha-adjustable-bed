"""Profile-specific BLE behavior from the four accepted Leggett app reports."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.leggett.okin import STATUS_UUID, LeggettOkinController
from custom_components.adjustable_bed.const import (
    LEGGETT_OKIN_CHAR_UUID,
    LEGGETT_OKIN_NOTIFY_CHAR_UUID,
    LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID,
    LEGGETT_OKIN_SERVICE_UUID,
    OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID,
    OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
)
from tests.error_helpers import raises_key
from tests.state_helpers import published


def make_controller(profile: str = "prodigy4", revision: int = 1) -> LeggettOkinController:
    coordinator = MagicMock()
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 3
    coordinator.motor_pulse_delay_ms = 100
    uuids = [LEGGETT_OKIN_CHAR_UUID, LEGGETT_OKIN_NOTIFY_CHAR_UUID]
    if revision:
        uuids.append(LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID)
    coordinator.client = SimpleNamespace(
        is_connected=True,
        services=[
            SimpleNamespace(
                uuid=LEGGETT_OKIN_SERVICE_UUID,
                characteristics=[SimpleNamespace(uuid=uuid) for uuid in uuids],
            )
        ],
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(),
    )
    controller = LeggettOkinController(coordinator, app_profile=profile)
    controller.write_command = AsyncMock()
    controller._wait_hold_deadline = AsyncMock()
    return controller


@pytest.mark.parametrize(
    ("profile", "axes", "memories", "settings"),
    [
        ("prodigy2l", {"head", "feet", "lumbar"}, 4, True),
        ("prodigy2", {"head", "feet", "pillow"}, 4, True),
        ("prodigy4", {"head", "feet", "pillow", "lumbar"}, 4, True),
        ("useries", {"head", "feet", "pillow"}, 2, False),
    ],
)
def test_profile_capabilities_do_not_inherit_unreachable_controls(
    profile, axes, memories, settings
):
    controller = make_controller(profile)
    assert {spec.key for spec in controller.motor_control_specs} == axes
    assert controller.memory_slot_count == memories
    assert controller.supports_control_mode_configuration is settings
    assert controller.supports_memory_programming is settings
    assert controller.supports_massage
    assert ("store" in controller.held_control_options) is (profile == "useries")
    held = [option for option in controller.held_control_options if option.startswith("memory")]
    assert held == [f"memory_{slot}" for slot in range(1, memories + 1)]


async def test_unavailable_axes_and_useries_settings_never_write():
    no_pillow = make_controller("prodigy2l")
    with pytest.raises(NotImplementedError, match="pillow"):
        await no_pillow.move_pillow_up()
    no_pillow.write_command.assert_not_awaited()
    useries = make_controller("useries")
    with pytest.raises(NotImplementedError, match="lumbar"):
        await useries.move_lumbar_up()
    with pytest.raises(NotImplementedError, match="settings"):
        await useries.set_control_mode_press_and_hold()
    await useries.program_memory(1)
    await useries.preset_memory(3)
    useries.write_command.assert_not_awaited()


@pytest.mark.parametrize("profile", ["prodigy2l", "prodigy2", "prodigy4"])
async def test_prodigy_sleep_remains_compact_on_revision_zero(profile):
    controller = make_controller(profile, revision=0)
    await controller.set_sleep_timer(90, 3)
    controller.write_command.assert_awaited_once_with(
        bytes.fromhex("0402ff02005a"), repeat_count=10, repeat_delay_ms=100,
        expected_client=controller.client,
    )


@pytest.mark.parametrize(
    ("revision", "sleep", "alarm_stop"),
    [(0, "e5fe16ff10000fe8", "e5fe16fd00000009"), (1, "0402ff10000f", "0402fd000000")],
)
async def test_useries_timers_use_live_revision_builder_and_alarm_stop(revision, sleep, alarm_stop):
    controller = make_controller("useries", revision)
    await controller.set_sleep_timer(15, 0)
    await controller.cancel_alarm_timer()
    assert [item.args[0].hex() for item in controller.write_command.await_args_list] == [
        sleep,
        alarm_stop,
    ]
    assert all(
        item.kwargs["repeat_count"] == 10 for item in controller.write_command.await_args_list
    )


async def test_useries_memory_and_store_are_held_not_prodigy_favorite_sequences():
    controller = make_controller("useries")
    await controller.hold_control("memory_1", 1000)
    press, release = controller.write_command.await_args_list
    assert press.args[0] == bytes.fromhex("040200001000")
    assert {key: value for key, value in press.kwargs.items() if key != "deadline"} == {
        "repeat_count": 10,
        "repeat_delay_ms": 100,
        "expected_client": controller.client,
    }
    assert release.args[0] == bytes.fromhex("040200000000")
    assert release.kwargs["repeat_count"] == 4
    assert release.kwargs["expected_client"] is controller.client
    controller.write_command.reset_mock()
    await controller.hold_control("store", 500)
    press, release = controller.write_command.await_args_list
    assert press.args[0] == bytes.fromhex("040200010000")
    assert press.kwargs["repeat_count"] == 5
    assert release.kwargs["repeat_count"] == 4


async def test_a_base_set_to_press_and_hold_can_have_its_memory_held():
    controller = make_controller()
    await controller.hold_control("memory_2", 30000)
    press, release = controller.write_command.await_args_list
    assert (press.args[0], press.kwargs["repeat_count"]) == (bytes.fromhex("040200002000"), 300)
    assert release.args[0] == bytes.fromhex("040200000000")


async def test_prodigy_snore_has_distinct_recall_and_held_paths():
    controller = make_controller()
    await controller.preset_anti_snore()
    controller.write_command.assert_awaited_once_with(
        bytes.fromhex("040200004000"), repeat_count=10, repeat_delay_ms=100,
        expected_client=controller.client,
    )
    controller.write_command.reset_mock()
    await controller.hold_control("snore", 500)
    press, release = controller.write_command.await_args_list
    assert press.args[0] == bytes.fromhex("040200004000")
    assert press.kwargs["repeat_count"] == 5
    assert release.kwargs["repeat_count"] == 4


@pytest.mark.parametrize("profile", ["prodigy2", "prodigy2l"])
async def test_the_boxes_without_a_stop_of_their_own_need_a_position_button_held(profile):
    """Their manual: "Press and hold to adjust base to the programmed position"."""
    controller = make_controller(profile)
    controller._coordinator.motor_pulse_delay_ms = 100
    for go, word in (
        (controller.preset_flat, "08000000"),
        (controller.preset_anti_snore, "00004000"),
        (lambda: controller.preset_memory(1), "00001000"),
        (lambda: controller.preset_memory(4), "00008000"),
    ):
        controller.write_command.reset_mock()
        await go()
        press, release = controller.write_command.await_args_list
        assert press.args[0] == bytes.fromhex("0402" + word)
        assert press.kwargs["repeat_count"] * press.kwargs["repeat_delay_ms"] == 30_000
        assert release.args[0] == bytes.fromhex("040200000000")
        assert release.kwargs["repeat_count"] == 4


@pytest.mark.parametrize("interruption", ["cancel_event", "task_cancel", "write_failure"])
async def test_interrupted_recall_sends_proven_release_with_fresh_event(interruption):
    controller = make_controller()

    async def interrupt(packet, **kwargs):
        if packet == bytes.fromhex("040200001000"):
            if interruption == "cancel_event":
                controller._coordinator.cancel_command.set()
            elif interruption == "task_cancel":
                raise asyncio.CancelledError
            else:
                raise BleakError("recall failed")

    controller.write_command = AsyncMock(side_effect=interrupt)
    if interruption == "cancel_event":
        await controller.preset_memory(1)
    else:
        with pytest.raises(asyncio.CancelledError if interruption == "task_cancel" else BleakError):
            await controller.preset_memory(1)
    release = controller.write_command.await_args_list[-1]
    assert release.args[0] == bytes.fromhex("040200000000")
    assert release.kwargs["repeat_count"] == 4
    assert not release.kwargs["cancel_event"].is_set()


async def test_invalid_held_controls_and_durations_never_write():
    controller = make_controller()
    for action, duration in [("store", 500), ("snore", 99), ("flat", 60001), ("flat", True)]:
        with pytest.raises(ValueError):
            await controller.hold_control(action, duration)
    controller.write_command.assert_not_awaited()


@pytest.mark.parametrize("profile", ["prodigy2l", "prodigy2", "prodigy4", "useries"])
async def test_notify_bootstrap_and_serial_device_information(profile):
    controller = make_controller(profile)
    client = controller.client
    fields = ["2a29", "2a24", "2a25", "2a27", "2a26", "2a28"]
    info_uuids = [f"0000{field}-0000-1000-8000-00805f9b34fb" for field in fields]
    client.services[0].characteristics += [
        SimpleNamespace(uuid=uuid)
        for uuid in [
            OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID,
            OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID,
            *info_uuids,
        ]
    ]
    client.read_gatt_char.side_effect = [b"maker", b"model", b"serial", b"hw", b"fw", b"sw"]
    controller._write_gatt_with_retry = AsyncMock()
    await controller.start_notify()
    subscribed = [item.args[0] for item in client.start_notify.await_args_list]
    assert subscribed == (
        [LEGGETT_OKIN_NOTIFY_CHAR_UUID]
        if profile == "useries"
        else [LEGGETT_OKIN_NOTIFY_CHAR_UUID, OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID]
    )
    if profile == "useries":
        controller._write_gatt_with_retry.assert_not_awaited()
    else:
        controller._write_gatt_with_retry.assert_awaited_once_with(
            OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID, b"\x01\x02", response=True, log_errors=False
        )
    assert [item.args[0] for item in client.read_gatt_char.await_args_list] == info_uuids
    assert controller.protocol_diagnostics["device_information"] == {
        "manufacturer": "maker",
        "model": "model",
        "serial": "serial",
        "hardware": "hw",
        "firmware": "fw",
        "software": "sw",
    }
    await controller.start_notify()
    assert client.read_gatt_char.await_count == 6
    controller._handle_notification(
        LEGGETT_OKIN_NOTIFY_CHAR_UUID, bytearray.fromhex("0600060000017f0002")
    )
    assert published(*controller._coordinator.handle_controller_state_updates.call_args.args) == {
            "leggett_led_mask": 0x077F0003,
            "leggett_status": 127,
            "leggett_alarm_indicator": False,
            "leggett_sleep_timer_indicator": False,
        }


@pytest.mark.parametrize("duration_ms", [100, 200])
async def test_hold_waits_until_requested_release_time(duration_ms):
    controller = make_controller()
    controller._wait_hold_deadline = LeggettOkinController._wait_hold_deadline.__get__(controller)
    times = []

    async def record_write(*args, **kwargs):
        times.append(asyncio.get_running_loop().time())

    controller.write_command = AsyncMock(side_effect=record_write)
    started = asyncio.get_running_loop().time()
    await controller.hold_control("snore", duration_ms)
    assert times[-1] - started >= duration_ms / 1000 - 0.01
    assert len(times) == 2


async def test_hold_deadline_is_cancellable():
    controller = make_controller()
    controller._wait_hold_deadline = LeggettOkinController._wait_hold_deadline.__get__(controller)
    controller._coordinator.cancel_command.set()
    async with asyncio.timeout(0.2):
        await controller.hold_control("snore", 60000)
    assert not controller.write_command.await_args_list[-1].kwargs["cancel_event"].is_set()


async def test_cancelled_settings_initialization_is_retried_after_cancellation_clears():
    controller = make_controller()
    client = controller.client
    client.services[0].characteristics += [
        SimpleNamespace(uuid=uuid)
        for uuid in (OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID, OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID)
    ]
    controller._write_gatt_with_retry = AsyncMock()
    controller._coordinator.cancel_command.set()
    await controller.start_notify()
    assert not controller.protocol_diagnostics["settings_initialized"]
    controller._write_gatt_with_retry.assert_not_awaited()
    controller._coordinator.cancel_command.clear()
    await controller.start_notify()
    assert controller.protocol_diagnostics["settings_initialized"]
    assert controller._write_gatt_with_retry.await_count == 1


async def test_reconnect_rechecks_revision_selector_and_unknown_target_never_defaults_r1():
    controller = make_controller(revision=1)
    assert controller._build_command(1).hex() == "040200000001"
    await controller.stop_notify()
    controller.client.services[0].characteristics = [SimpleNamespace(uuid=LEGGETT_OKIN_CHAR_UUID)]
    await controller.start_notify()
    assert controller._build_command(1).hex() == "e5fe160000000105"
    await controller.stop_notify()
    controller.client.services = []
    with pytest.raises(ConnectionError, match="not resolved"):
        controller._build_command(1)


@pytest.mark.parametrize("revision", [0, 1])
async def test_connect_refreshes_light_after_subscribing_and_again_after_disconnect(revision):
    controller = make_controller(revision=revision)
    expected = bytes.fromhex("e5fe160000000006" if revision == 0 else "040200000000")

    async def reply_to_idle(packet, **kwargs):
        assert packet == expected
        assert LEGGETT_OKIN_NOTIFY_CHAR_UUID in controller._notify_started
        assert kwargs == {"repeat_count": 4, "repeat_delay_ms": 100}
        report_cu170(controller, 0x20000)

    controller.write_command.side_effect = reply_to_idle
    await controller.start_notify()
    assert controller._light_is_on is True
    await controller.start_notify()
    assert controller.write_command.await_count == 1
    await controller.stop_notify()
    await controller.start_notify()
    assert controller.write_command.await_count == 2
    assert controller._light_is_on is True


@pytest.mark.parametrize("reason", ["other_profile", "cancelled", "subscribe_failed"])
async def test_initial_light_query_requires_ce_subscription_and_active_startup(reason):
    controller = make_controller("prodigy2" if reason == "other_profile" else "prodigy4")
    if reason == "cancelled":
        controller._coordinator.cancel_command.set()
    elif reason == "subscribe_failed":
        controller.client.start_notify.side_effect = BleakError("subscribe failed")
    await controller.start_notify()
    controller.write_command.assert_not_awaited()


@pytest.mark.parametrize("revision", [0, 1])
async def test_ce_stop_interrupts_latched_operation_even_after_cancellation(revision):
    controller = make_controller(revision=revision)
    controller._coordinator.cancel_command.set()
    await controller.stop_all()
    interrupt, release = controller.write_command.await_args_list
    assert interrupt.args == (
        bytes.fromhex("e5fe160004000002" if revision == 0 else "040200040000"),
    )
    assert not interrupt.kwargs["cancel_event"].is_set()
    assert release.args == (
        bytes.fromhex("e5fe160000000006" if revision == 0 else "040200000000"),
    )
    assert release.kwargs["repeat_count"] == 4
    assert not release.kwargs["cancel_event"].is_set()


@pytest.mark.parametrize("profile", ["prodigy2l", "prodigy2", "useries"])
async def test_other_profiles_stop_with_release_only_while_no_position_runs(profile):
    controller = make_controller(profile)
    await controller.stop_all()
    assert controller.write_command.await_count == 1
    assert controller.write_command.await_args.args == (bytes.fromhex("040200000000"),)


async def test_failed_ce_stop_still_releases_and_preserves_interrupt_error():
    controller = make_controller()
    controller.write_command.side_effect = [BleakError("interrupt failed"), BleakError("release failed")]
    with pytest.raises(BleakError, match="interrupt failed"):
        await controller.stop_all()
    assert controller.write_command.await_count == 2


@pytest.mark.parametrize("profile", ["prodigy4", "useries"])
def test_indicator_mask_obeys_useries_display_filter_without_losing_raw_bits(profile):
    controller = make_controller(profile)
    controller._handle_notification(
        LEGGETT_OKIN_NOTIFY_CHAR_UUID, bytearray.fromhex("06000000c001000000")
    )
    updates = published(*controller._coordinator.handle_controller_state_updates.call_args.args)
    assert updates["leggett_led_mask"] == 0xC001
    assert updates["leggett_alarm_indicator"] is (profile == "prodigy4")
    assert updates["leggett_sleep_timer_indicator"] is (profile == "prodigy4")
    assert controller.protocol_diagnostics["alarm_armed"] is (profile == "prodigy4")
    controller._handle_notification(
        LEGGETT_OKIN_NOTIFY_CHAR_UUID, bytearray.fromhex("06000000c000000000")
    )
    updates = published(*controller._coordinator.handle_controller_state_updates.call_args.args)
    assert updates["leggett_alarm_indicator"] is True
    assert updates["leggett_sleep_timer_indicator"] is True


async def test_slow_transport_does_not_extend_held_refresh_past_deadline():
    controller = make_controller()
    controller.write_command = LeggettOkinController.write_command.__get__(controller)
    controller._wait_hold_deadline = LeggettOkinController._wait_hold_deadline.__get__(controller)
    timestamps = []

    async def delayed_write(uuid, packet, **kwargs):
        if packet == bytes.fromhex("040200004000"):
            timestamps.append(asyncio.get_running_loop().time())
            await asyncio.sleep(0.2)

    controller._write_gatt_with_retry = AsyncMock(side_effect=delayed_write)
    started = asyncio.get_running_loop().time()
    await controller.hold_control("snore", 300)
    assert len(timestamps) == 2
    assert all(instant < started + 0.3 for instant in timestamps)
    release = controller._write_gatt_with_retry.await_args_list[-1]
    assert release.args[1] == bytes.fromhex("040200000000")
    assert release.kwargs["repeat_count"] == 4


async def test_control_mode_zero_waits_for_the_next_tick_after_55_attempts():
    controller = make_controller("prodigy2")
    started = asyncio.get_running_loop().time()
    await controller.set_control_mode_press_and_hold()
    deadline = controller._wait_hold_deadline.await_args.args[0]
    assert 5.49 <= deadline - started <= 5.51
    mode, release = controller.write_command.await_args_list
    assert mode.kwargs == {"repeat_count": 55, "repeat_delay_ms": 100}
    assert release.kwargs["repeat_count"] == 1
    assert not release.kwargs["cancel_event"].is_set()


@pytest.mark.parametrize("error", [BleakError("movement failed"), asyncio.CancelledError()])
async def test_disconnect_cleanup_preserves_movement_error(error):
    controller = make_controller()

    async def disconnect(*args, **kwargs):
        controller.client.is_connected = False
        controller.client.services = None
        await controller.stop_notify()
        raise error

    controller.write_command.side_effect = disconnect
    with pytest.raises(type(error)) as raised:
        await controller.move_head_up()
    assert raised.value is error


async def test_explicit_release_reports_unresolved_revision():
    controller = make_controller()
    controller.client.is_connected = False
    controller.client.services = None
    await controller.stop_notify()
    with pytest.raises(ConnectionError):
        await controller._send_release_frames("stop", raise_on_error=True)


async def test_device_information_timeout_continues_to_next_field():
    controller = make_controller()
    manufacturer = "00002a29-0000-1000-8000-00805f9b34fb"
    model = "00002a24-0000-1000-8000-00805f9b34fb"

    async def read(uuid):
        if uuid == manufacturer:
            await asyncio.Event().wait()
        return b"model"

    controller.client.read_gatt_char.side_effect = read
    with patch(
        "custom_components.adjustable_bed.beds.leggett.okin.DEVICE_INFO_READ_TIMEOUT",
        0.01,
    ):
        await controller._read_device_information(frozenset({manufacturer, model}))
    assert controller.protocol_diagnostics["device_information"] == {"model": "model"}
    assert manufacturer not in controller._device_information_read
    assert model in controller._device_information_read


async def test_useries_one_shot_presets_require_explicit_hold():
    controller = make_controller("useries")
    with pytest.raises(NotImplementedError, match="hold_control"):
        await controller.preset_memory(1)
    with pytest.raises(NotImplementedError, match="hold_control"):
        await controller.preset_anti_snore()
    controller.write_command.assert_not_awaited()


def cu170_status(mask: int) -> bytearray:
    """Synthetic vector for the 20-byte hardware layout reported in #368."""
    field = mask.to_bytes(4, "big")
    return bytearray(b"\x09\x0b" + field + field + b"\xff" + bytes(9))


def report_cu170(controller, mask):
    controller._handle_notification(LEGGETT_OKIN_NOTIFY_CHAR_UUID, cu170_status(mask))


def test_cu170_receipt_then_spontaneous_status_uses_latest_state():
    controller = make_controller()
    updates = controller._coordinator.handle_controller_state_updates
    report_cu170(controller, 0)
    report_cu170(controller, 0)  # Receipt precedes the effect of the toggle.
    report_cu170(controller, 0xC20000)
    assert published(*updates.call_args.args) == {
        "leggett_led_mask": 0xC20000,
        "leggett_status": None,
        "leggett_alarm_indicator": True,
        "leggett_sleep_timer_indicator": True,
        "under_bed_lights_on": True,
    }
    assert controller.protocol_diagnostics["alarm_armed"] is True
    assert controller.protocol_diagnostics["sleep_timer_armed"] is True
    report_cu170(controller, 0x800000)
    assert controller.protocol_diagnostics["under_bed_lights_on"] is False
    assert controller.protocol_diagnostics["alarm_armed"] is False
    assert controller.protocol_diagnostics["sleep_timer_armed"] is True


@pytest.mark.parametrize("mutation", ["short", "duplicate"])
def test_malformed_cu170_status_cannot_change_known_state(mutation):
    controller = make_controller()
    report_cu170(controller, 0x20000)
    payload = cu170_status(0)
    if mutation == "short":
        payload.pop()
    else:
        payload[6] = 1
    controller._handle_notification(LEGGETT_OKIN_NOTIFY_CHAR_UUID, payload)
    assert controller.protocol_diagnostics["under_bed_lights_on"] is True


def test_cu170_status_from_massage_wave_mode_log_updates_state():
    """Hardware frames logged with massage wave mode on, then off (2026-10-01)."""
    controller = make_controller()
    updates = controller._coordinator.handle_controller_state_updates
    for frame in [
        "090b800200008002000001000020002000000000",
        "090b000200000002000001000020002000000000",
        "090b800200008002000001ff010000000000fd00",
        "090b000200000002000001ff010000000000fd00",
        "090b000000000000000001200000000000000000",
        "090b0002000000020000016e0006014000000000",
        "090b0000000000000000016e0006014000000000",
        "090b0002000000020000016e0006014000000000",
        "090b000000000000000001000100000000000000",
        "090b8000000080000000ff400000000000000000",
        "090b0000000000000000ff000002002100000000",
    ]:
        payload = bytearray.fromhex(frame)
        mask = int.from_bytes(payload[2:6], "big")
        controller._handle_notification(LEGGETT_OKIN_NOTIFY_CHAR_UUID, payload)
        assert controller.protocol_diagnostics["under_bed_lights_on"] is bool(mask & 0x20000)
        assert published(*updates.call_args.args)["leggett_led_mask"] == mask


@pytest.mark.parametrize("profile", ["prodigy2", "prodigy2l", "useries"])
def test_cu170_hardware_mapping_does_not_leak_to_other_profiles(profile):
    controller = make_controller(profile)
    report_cu170(controller, 0x20000)
    assert not controller.supports_light_state_feedback
    assert "under_bed_lights_on" not in (
        published(*controller._coordinator.handle_controller_state_updates.call_args.args)
    )


def test_css_channel_cannot_override_cu170_light_state():
    controller = make_controller()
    controller._handle_notification(OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID, cu170_status(0))
    assert controller.protocol_diagnostics["under_bed_lights_on"] is None
    report_cu170(controller, 0x20000)
    controller._handle_notification(OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID, cu170_status(0))
    assert controller.protocol_diagnostics["under_bed_lights_on"] is True


async def test_light_on_off_waits_for_spontaneous_state_and_is_idempotent():
    controller = make_controller()
    report_cu170(controller, 0)
    controller._tap_keycode = AsyncMock()
    task = asyncio.create_task(controller.lights_on())
    await asyncio.sleep(0)
    report_cu170(controller, 0)  # Old-state receipt is not confirmation.
    await asyncio.sleep(0)
    assert not task.done()
    report_cu170(controller, 0x20000)
    await task
    await controller.lights_on()
    controller._tap_keycode.assert_awaited_once()
    task = asyncio.create_task(controller.lights_off())
    await asyncio.sleep(0)
    report_cu170(controller, 0)
    await task
    await controller.lights_off()
    assert controller._tap_keycode.await_count == 2


async def test_unknown_or_unconfirmed_light_state_never_causes_a_retry_toggle():
    from homeassistant.exceptions import HomeAssistantError

    controller = make_controller()
    controller._notify_started.add(STATUS_UUID)
    no_wait = patch("custom_components.adjustable_bed.beds.base.LIGHT_REPORT_WAIT_SECONDS", 0)
    with no_wait, raises_key("light_state_unknown", HomeAssistantError):
        await controller.lights_on()
    # Only the idle status request went out, never the light key.
    assert [call.args[0] for call in controller.write_command.await_args_list] == [
        bytes.fromhex("040200000000")
    ]
    report_cu170(controller, 0)
    controller._tap_keycode = AsyncMock()
    with (
        patch("custom_components.adjustable_bed.beds.leggett.okin.LIGHT_STATE_TIMEOUT_S", 0),
        pytest.raises(HomeAssistantError, match="did not confirm"),
    ):
        await controller.lights_on()
    controller._tap_keycode.assert_awaited_once()
    with no_wait, raises_key("light_state_unknown", HomeAssistantError):
        await controller.lights_on()
    controller._tap_keycode.assert_awaited_once()


async def test_first_light_press_after_reconnect_waits_for_the_status_reply():
    controller = make_controller()
    controller._notify_started.add(STATUS_UUID)
    controller._tap_keycode = AsyncMock()
    pressed = asyncio.create_task(controller.lights_on())
    async with asyncio.timeout(1):
        while not controller.write_command.await_count:
            await asyncio.sleep(0)
    idle = controller.write_command.await_args
    assert idle.args[0] == bytes.fromhex("040200000000")
    assert idle.kwargs["repeat_count"] == controller.profile.hold.releases
    assert not pressed.done()
    report_cu170(controller, 0)
    async with asyncio.timeout(1):
        while not controller._tap_keycode.await_count:
            await asyncio.sleep(0)
    controller._tap_keycode.assert_awaited_once_with(
        controller.profile.keys["light"], "lights_toggle"
    )
    report_cu170(controller, 0x20000)
    async with asyncio.timeout(1):
        await pressed


async def test_disconnect_invalidates_cu170_light_state():
    controller = make_controller()
    report_cu170(controller, 0x20000)
    await controller.stop_notify()
    assert controller.protocol_diagnostics["under_bed_lights_on"] is None
    controller._coordinator.handle_controller_state_update.assert_called_with(
        "under_bed_lights_on", None
    )


async def test_tap_waits_one_scheduler_interval_before_release_and_cleans_up_on_cancel():
    controller = make_controller()
    waiting = asyncio.Event()
    release_wait = asyncio.Event()
    deadlines = []

    async def wait(deadline):
        deadlines.append(deadline)
        waiting.set()
        await release_wait.wait()

    controller._wait_hold_deadline = wait
    started = asyncio.get_running_loop().time()
    task = asyncio.create_task(controller.lights_toggle())
    await waiting.wait()
    assert deadlines[0] >= started + 0.1
    assert controller.write_command.await_count == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release = controller.write_command.await_args_list[-1]
    assert release.args[0] == bytes.fromhex("040200000000")
    assert release.kwargs["repeat_count"] == 4
    assert not release.kwargs["cancel_event"].is_set()


async def test_cu170_reset_chord_is_not_exposed_and_cannot_be_sent():
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, _should_add_button

    controller = make_controller()
    descriptions = {item.key: item for item in BUTTON_DESCRIPTIONS}
    assert not _should_add_button(descriptions["control_mode_press_and_hold"], controller, True)
    assert _should_add_button(descriptions["control_mode_press_and_release"], controller, True)
    with raises_key("prodigy_hold_mode_blocked", HomeAssistantError):
        await controller.set_control_mode_press_and_hold()
    controller.write_command.assert_not_awaited()
    await controller.set_control_mode_press_and_release()
    assert controller.write_command.await_args_list[0].args[0] == bytes.fromhex("040201800000")


@pytest.mark.parametrize("error", [None, BleakError("unsubscribe failed"), asyncio.CancelledError()])
async def test_notifications_during_or_after_shutdown_cannot_restore_state(error):
    controller = make_controller()
    controller._notify_started.add(LEGGETT_OKIN_NOTIFY_CHAR_UUID)
    report_cu170(controller, 0x20000)

    async def unsubscribe(uuid):
        report_cu170(controller, 0x20000)
        if error is not None:
            raise error

    controller.client.stop_notify.side_effect = unsubscribe
    if isinstance(error, asyncio.CancelledError):
        with pytest.raises(asyncio.CancelledError):
            await controller.stop_notify()
    else:
        await controller.stop_notify()
    report_cu170(controller, 0x20000)
    assert controller._light_is_on is None
    assert controller.protocol_diagnostics["notification_led_mask"] is None
