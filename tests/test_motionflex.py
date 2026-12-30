"""MotionFlex model, native actions and exact-session safety contracts."""

import asyncio
import contextlib
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.app_profiles import per_side_profile
from custom_components.adjustable_bed.beds.motionflex.controller import (
    ALARM,
    MUSIC_BLUETOOTH,
    MUSIC_SOURCE_SHOWN,
    MotionFlexController,
    select_link,
)
from custom_components.adjustable_bed.beds.motionflex.receive import Stream, parse
from custom_components.adjustable_bed.card import CARD_AUDIO
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles.motionflex import (
    CHOICES,
    MUSIC_PAGE,
    SERIES_CHOICES,
)
from custom_components.adjustable_bed.validators import (
    get_variants_for_bed_type,
    is_valid_variant_for_bed_type,
)
from tests.alarm_helpers import call_set_alarm
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_casper_base import char, frames
from tests.test_casper_base import make as casper_make
from tests.test_richmat_family_flow import setup_flow


@pytest.fixture(autouse=True)
async def clock():
    with virtual_clock():
        yield


def make(model="sn300", route="w1", response=False):
    _, coordinator = casper_make()
    coordinator.connection_generation = 0
    wire = codec.TRANSPORTS[route]
    tx = char(wire.write_uuid, "write", *(("write-without-response",) if not response else ()))
    coordinator.client.services = [
        SimpleNamespace(
            uuid=wire.service_uuid.upper(), characteristics=[tx, char("1234", "notify")]
        )
    ]
    controller = MotionFlexController(coordinator, product=model)
    coordinator.controller = controller
    return controller, coordinator


async def ready(*args, **kwargs):
    controller, coordinator = make(*args, **kwargs)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    coordinator.client.write_gatt_char.reset_mock()
    return controller, coordinator


def notify(coordinator, data):
    callback = coordinator.client.start_notify.call_args.args[1]
    callback(char("1234", "notify"), bytearray.fromhex(data))


@pytest.mark.parametrize("route", ("n1", "w1", "w2", "w3", "w4", "w5"))
@pytest.mark.parametrize("response", (True, False))
async def test_startup_uses_selected_handles_and_independent_special_builders(route, response):
    controller, c = make(route=route, response=response)
    await controller.async_discover_capabilities()
    now = datetime(2026, 11, 27, 10, 20, 30, tzinfo=UTC)
    with patch(
        "custom_components.adjustable_bed.beds.motionflex.controller.dt_util.now", return_value=now
    ):
        await controller.start_notify()
    writes = frames(c)
    assert writes[0] == ("00" if route == "n1" else "6e02010071")
    assert writes[1:3] == [
        p.hex() for p in codec.time_sync(now, build=codec.record_20_len, first_hex=True)
    ]
    assert writes[3:] == (["01", "01"] if route == "n1" else ["6e08010178", "6e0a000179"])
    assert all(
        call.kwargs["response"] is response for call in c.client.write_gatt_char.call_args_list
    )
    assert c.client.start_notify.call_args.args[0].uuid == "1234"
    assert c.client.write_gatt_char.call_args.args[0] is c.client.services[0].characteristics[0]


def test_gatt_first_handles_but_last_service_encoding_and_exact_properties():
    controller, c = make()
    nordic = codec.TRANSPORTS["n1"]
    c.client.services.append(
        SimpleNamespace(
            uuid=nordic.service_uuid,
            characteristics=[char(nordic.write_uuid, "write"), char("later", "notify")],
        )
    )
    link = select_link(c.client, 0)
    assert link.tx is c.client.services[0].characteristics[0]
    assert link.rx.uuid == "1234" and link.compact
    c.client.services.reverse()
    link = select_link(c.client, 0)
    assert link.tx.uuid == nordic.write_uuid and not link.compact
    c.client.services = [
        SimpleNamespace(
            uuid=nordic.service_uuid,
            characteristics=[
                char(nordic.write_uuid, "write-without-response"),
                char("later", "notify"),
            ],
        )
    ]
    with pytest.raises(ValueError):
        select_link(c.client, 0)


@pytest.mark.parametrize(
    ("model", "axes", "slots", "tv"),
    [
        ("sn300", {"back", "legs", "head_feet"}, 1, True),
        ("sn500", {"back", "legs", "pillow", "lumbar"}, 0, False),
        ("hc800", {"back", "legs", "lumbar"}, 1, False),
    ],
)
async def test_actual_model_native_controls_and_separate_saves(model, axes, slots, tv):
    controller, c = await ready(model)
    assert {s.key for s in controller.motor_control_specs} == axes
    assert controller.memory_slot_count == slots
    assert controller.supports_preset_tv == tv
    for spec in controller.motor_control_specs:
        await spec.open_fn(controller)
        assert frames(c)[-1] == "6e01006edd"
    c.client.write_gatt_char.reset_mock()
    await controller.preset_zero_g()
    await controller.preset_anti_snore()
    for spec in controller.controller_button_specs:
        if not spec.key.startswith("motionflex_save_"):
            continue
        assert spec.requires_confirmation
        assert spec.card.section == "presets" and spec.card.role == "save"
        await spec.press_fn(controller)
    expected = ["6e010045b4", "6e010046b5", "6e010066d5", "6e010069d8"]
    if tv:
        expected.append("6e010064d3")
    assert frames(c) == expected
    c.client.write_gatt_char.reset_mock()
    await controller.preset_flat()
    await controller.massage_head_toggle()
    await controller.massage_foot_toggle()
    await controller.massage_mode_step()
    await controller.massage_off()
    for minute in (10, 20, 30):
        await controller.set_massage_timer(minute)
    await controller.lights_toggle()
    assert frames(c) == [
        codec.command(code).hex()
        for action in (0x31, 0x4C, 0x4E, 0x48, 0x5E, 0x5F, 0x63, 0x61, 0x3C)
        for code in (action, codec.STOP)
    ]
    assert not controller.position_number_specs
    assert not controller.supports_single_address_pairing


@pytest.mark.parametrize(
    ("model", "axes", "slots", "massage"),
    [
        ("series_1", {"back", "legs", "head_feet"}, 1, False),
        ("series_2", {"back", "legs", "head_feet"}, 2, True),
        ("series_3", {"back", "legs", "lumbar", "pillow"}, 1, True),
    ],
)
async def test_series_model_and_session_gates(model, axes, slots, massage):
    controller, c = await ready(model)
    assert {spec.key for spec in controller.motor_control_specs} == axes
    assert controller.memory_slot_count == slots
    assert controller.supports_massage is massage
    assert controller.supports_head_massage_intensity_up_control is massage
    assert controller.supports_foot_massage_intensity_up_control is massage
    assert "massage_head_up" not in controller.held_control_options
    assert not controller.supports_head_massage_toggle_control
    assert not controller.supports_foot_massage_toggle_control
    assert controller.supports_clock_sync is (model == "series_3")
    assert controller.supports_preset_tv is (model == "series_1")
    assert controller.supports_preset_lounge is (model == "series_1")
    assert not controller.supports_single_address_pairing
    assert controller.alarm_capability is None
    assert not controller.supports_light_color_control
    assert not any(s.key == "motionflex_refresh_alarms" for s in controller.controller_button_specs)
    notify(c, "6e090100786e0e00037f6e")
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    assert ("toggle_light" in buttons) is (model == "series_2")
    assert ("motionflex_refresh_alarms" in buttons) is (model == "series_3")
    assert controller.supports_light_color_control is (model == "series_3")

    await controller.preset_anti_snore()
    await buttons["motionflex_save_anti_snore"].press_fn(controller)
    assert frames(c) == ["6e010046b5", "6e010069d8"]
    if massage:
        await controller.massage_head_up()
        await controller.massage_foot_up()
        assert frames(c)[-4:] == ["6e01004cbb", "6e01006edd", "6e01004ebd", "6e01006edd"]
    if model == "series_1":
        await controller.preset_lounge()
        await buttons["motionflex_save_lounge"].press_fn(controller)
        assert frames(c)[-2:] == ["6e010059c8", "6e010065d4"]
        with pytest.raises(NotImplementedError):
            await controller.massage_mode_step()
    if model == "series_2":
        await controller.preset_memory(2)
        await controller.program_memory(2)
        assert frames(c)[-2:] == ["6e01002f9e", "6e01002c9b"]
        await buttons["toggle_light"].press_fn(controller)
        assert frames(c)[-2:] == ["6e01003cab", "6e01006edd"]
    if model == "series_3":
        await buttons["motionflex_light_off"].press_fn(controller)
        await controller.set_light_color((18, 52, 86))
        await controller.set_light_timer("5 min")
        await buttons["motionflex_refresh_alarms"].press_fn(controller)
        assert frames(c)[-4:] == [
            "6e010075e4", "6e0cff128b6e0d345605", "6e0b012ca6", "6e2008050100009c",
        ]
        await controller.stop_notify()
        with pytest.raises(ServiceValidationError):
            await buttons["motionflex_refresh_alarms"].press_fn(controller)


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("series_1", ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]),
        ("series_2", ["6e02010071", "6e08010178", "6e0a000179", "6e15010185"]),
        (
            "series_3",
            [
                "6e02010071", "6e200c0802016b10f3e005f8", "6e200d080301380c030a0f141b",
                "6e08010178", "6e0a000179", "6e15010185",
            ],
        ),
    ],
)
async def test_series_startup_clock_depends_on_model(model, expected):
    controller, c = make(model)
    await controller.async_discover_capabilities()
    now = datetime.fromisoformat("2026-12-03T10:15:20+05:30")
    with patch("custom_components.adjustable_bed.beds.motionflex.controller.dt_util.now", return_value=now):
        await controller.start_notify()
    assert frames(c) == expected


def published(coordinator, key):
    calls = coordinator.handle_controller_state_updates.call_args_list
    values = [update.value for call in calls for update in call.args if update.key is key]
    return values[-1] if values else "unpublished"


@pytest.mark.parametrize("route", ("w1", "n1"))
async def test_series_3_music_page_opens_on_the_music_reply(route):
    controller, c = await ready("series_3", route=route)
    keys = {s.key for s in controller.controller_button_specs}
    assert not any(key.startswith("motionflex_music_") for key in keys)
    with pytest.raises(ServiceValidationError) as error:
        await controller.music("next_song")
    assert error.value.translation_key == "motionflex_music_not_reported"
    notify(c, "6e16010186")
    specs = {s.key: s for s in controller.controller_button_specs}
    # The speaker covers the rest; play/pause only toggles and the bed reports
    # no playback, and the vibration mode belongs with massage.
    buttons = ("pause_play", "shake_mode")
    assert {k for k in specs if k.startswith("motionflex_music_")} == {
        "motionflex_music_" + n for n in buttons
    }
    for name in buttons:
        c.client.write_gatt_char.reset_mock()
        await specs["motionflex_music_" + name].press_fn(controller)
        assert frames(c) == [codec.function(MUSIC_PAGE[name][1], single=route == "n1").hex()]
    assert all(not specs["motionflex_music_" + n].cancel_movement for n in buttons)
    assert controller.retained_entity_keys >= {("button", "motionflex_music_" + n) for n in buttons}


@pytest.mark.parametrize("model", ("series_1", "series_2", "sn300", "hc800"))
async def test_only_series_3_has_the_music_page(model):
    controller, c = await ready(model)
    notify(c, "6e16010186")
    assert not any(s.key.startswith("motionflex_music_") for s in controller.controller_button_specs)
    assert not controller.controller_state_binary_sensor_specs
    assert not controller.controller_media_player_specs


@pytest.mark.parametrize(
    ("packet", "bluetooth", "source"),
    [("6e90b120cf", True, "USB"), ("6e90b000ae", False, "Bluetooth"), ("6e90b020ce", True, "Bluetooth")],
)
async def test_series_3_shows_the_reported_music_state(packet, bluetooth, source):
    controller, c = await ready("series_3")
    notify(c, packet)
    assert published(c, MUSIC_BLUETOOTH) is bluetooth
    assert published(c, MUSIC_SOURCE_SHOWN) == source
    notify(c, "6e20090904020001a7")  # The app has no category 9 USB record.
    assert published(c, MUSIC_SOURCE_SHOWN) == source
    notify(c, "6e20090903020001a6" if not bluetooth else "6e20090903020000a5")
    assert published(c, MUSIC_BLUETOOTH) is (not bluetooth)
    controller.on_disconnect()
    assert published(c, MUSIC_BLUETOOTH) is None
    assert published(c, MUSIC_SOURCE_SHOWN) is None


def speaker(controller):
    (spec,) = controller.controller_media_player_specs
    return spec


async def test_usb_source_turns_bluetooth_music_on_first():
    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b000ae")  # Bluetooth and USB music off.
    spec = speaker(controller)
    assert spec.available_fn is not None and spec.available_fn(controller)
    assert spec.select_source_fn is not None
    assert not spec.entity_registry_enabled_default
    start = asyncio.get_running_loop().time()
    await spec.select_source_fn(controller, "USB")
    assert frames(c) == ["6e0100d847", "6e0100c433"]
    assert asyncio.get_running_loop().time() - start >= 0.9
    assert published(c, MUSIC_BLUETOOTH) is True
    assert published(c, MUSIC_SOURCE_SHOWN) == "USB"  # The requested source, as the app shows it.
    c.client.write_gatt_char.reset_mock()
    await spec.select_source_fn(controller, "Bluetooth")  # Within 2 s: ignored.
    await spec.select_source_fn(controller, "USB")  # Already USB: nothing to change.
    assert frames(c) == []
    await asyncio.sleep(2)
    await spec.select_source_fn(controller, "Bluetooth")  # Bluetooth is on now: source only.
    assert frames(c) == ["6e0100c433"]
    assert published(c, MUSIC_SOURCE_SHOWN) == "Bluetooth"


async def test_usb_source_skips_the_bluetooth_toggle_once_the_bed_reports_it_on():
    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b000ae")
    async with controller._ble_lock:
        task = asyncio.create_task(controller.set_music_usb(True))
        await asyncio.sleep(0)
        notify(c, "6e90b020ce")  # Bluetooth on, reported while the source change waits.
    await task
    assert frames(c) == ["6e0100c433"]


async def test_usb_source_needs_the_reported_source():
    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    with pytest.raises(ServiceValidationError) as error:
        await controller.set_music_usb(True)
    assert error.value.translation_key == "motionflex_music_source_unknown"
    assert frames(c) == []


async def test_a_usb_report_that_matches_the_request_skips_the_source_change(monkeypatch):
    from custom_components.adjustable_bed.beds.motionflex import controller as module

    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b020ce")  # Bluetooth on, USB off.
    count = []
    monkeypatch.setattr(module, "note_frame_skipped", lambda: count.append(1))
    async with controller._ble_lock:
        task = asyncio.create_task(controller.set_music_usb(True))
        await asyncio.sleep(1)  # Past the 0.9 s pause: C4 waits for the lock.
        notify(c, "6e90b121d0")  # USB already on.
    await task
    assert frames(c) == [] and not count


async def test_a_matching_usb_report_before_the_bluetooth_toggle_ends_the_request(monkeypatch):
    from custom_components.adjustable_bed.beds.motionflex import controller as module

    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b000ae")  # Bluetooth and USB off.
    count = []
    monkeypatch.setattr(module, "note_frame_skipped", lambda: count.append(1))
    async with controller._ble_lock:
        task = asyncio.create_task(controller.set_music_usb(True))
        await asyncio.sleep(0)
        notify(c, "6e90b100af")  # USB on, Bluetooth off: nothing left to do.
    await task
    assert frames(c) == [] and not count


async def test_a_bluetooth_report_does_not_hold_back_the_usb_state():
    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b020ce")  # Bluetooth on, USB off.

    async def bluetooth_report_while_writing(*args, **kwargs):
        notify(c, "6e20090903020001a6")

    c.client.write_gatt_char.side_effect = bluetooth_report_while_writing
    await controller.set_music_usb(True)
    assert frames(c) == ["6e0100c433"]
    assert published(c, MUSIC_SOURCE_SHOWN) == "USB"


@pytest.mark.parametrize(("stage", "skipped", "sent"), [
    ("before_bluetooth", 2, []),
    ("before_source", 1, ["6e0100d847"]),
    ("during_source", 0, ["6e0100d847", "6e0100c433"]),
])
async def test_usb_source_counts_each_held_back_frame(monkeypatch, stage, skipped, sent):
    from custom_components.adjustable_bed.beds.motionflex import controller as module

    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b000ae")
    count = []
    monkeypatch.setattr(module, "note_frame_skipped", lambda: count.append(1))
    cancel = c.cancel_command
    if stage == "before_bluetooth":
        cancel.set()
    elif stage == "before_source":
        async def cancel_after_toggle(*args, **kwargs):
            cancel.set()

        c.client.write_gatt_char.side_effect = cancel_after_toggle
    else:
        writes = []

        async def cancel_during_source(*args, **kwargs):
            writes.append(1)
            if len(writes) == 2:
                cancel.set()  # The C4 write still completes.

        c.client.write_gatt_char.side_effect = cancel_during_source
    with pytest.raises(asyncio.CancelledError):
        await controller.set_music_usb(True)
    assert frames(c) == sent
    assert len(count) == skipped


@pytest.mark.parametrize("route", ("w1", "n1"))
async def test_speaker_power_sends_the_bluetooth_toggle_only_to_change_it(route):
    controller, c = await ready("series_3", route=route)
    spec = speaker(controller)
    assert spec.power_key is MUSIC_BLUETOOTH and spec.card is CARD_AUDIO
    assert spec.set_power_fn is not None and spec.available_fn is not None
    # Available once the bed answers the music query.
    assert not spec.available_fn(controller)
    notify(c, "6e16010186")
    assert spec.available_fn(controller)
    # D8 toggles, so nothing is sent before the bed reports the state.
    with pytest.raises(ServiceValidationError) as error:
        await spec.set_power_fn(controller, True)
    assert error.value.translation_key == "motionflex_music_bluetooth_unknown"
    notify(c, "6e20090903020000a5")  # Off, in the category 9 record.
    await spec.set_power_fn(controller, False)
    assert frames(c) == []
    toggle = codec.function(0xD8, single=route == "n1").hex()
    await spec.set_power_fn(controller, True)
    assert frames(c) == [toggle]
    assert published(c, MUSIC_BLUETOOTH) is True
    c.client.write_gatt_char.reset_mock()
    await spec.set_power_fn(controller, False)
    assert frames(c) == [toggle]
    assert published(c, MUSIC_BLUETOOTH) is False
    controller.on_disconnect()
    assert not spec.available_fn(controller)


@pytest.mark.parametrize(
    ("report", "sent"),
    [("6e90b020ce", []), ("6e90b000ae", ["6e0100d847"])],
    ids=("now-on", "still-off"),
)
async def test_a_report_while_the_bluetooth_toggle_waits_decides_the_toggle(report, sent):
    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b000ae")
    async with controller._ble_lock:
        task = asyncio.create_task(controller.set_music_bluetooth(True))
        await asyncio.sleep(0)
        notify(c, report)
    await task
    assert frames(c) == sent
    assert published(c, MUSIC_BLUETOOTH) is True


async def test_a_bed_report_during_the_bluetooth_toggle_wins():
    controller, c = await ready("series_3")
    notify(c, "6e16010186")
    notify(c, "6e90b000ae")

    async def report_off(*args, **kwargs):
        notify(c, "6e90b000ae")  # Still off, after the toggle was submitted.

    c.client.write_gatt_char.side_effect = report_off
    await controller.set_music_bluetooth(True)
    assert published(c, MUSIC_BLUETOOTH) is False


async def test_series_3_requires_exact_live_replies_for_rgb_and_alarm_query():
    controller, c = await ready("series_3", route="n1")
    notify(c, "6e090100796e0e00037f00")
    with pytest.raises(ServiceValidationError):
        await controller.refresh_alarms()
    with pytest.raises(ServiceValidationError):
        await controller.lights_off()
    assert not frames(c)
    notify(c, "6e090100786e0e00037f")
    await controller.refresh_alarms()
    await controller.lights_off()
    assert frames(c) == ["6e2008050100009c", "75"]


async def test_repeat_alarm_refresh_replaces_rows_and_updates_only_known_ids():
    controller, c = await ready("series_3")
    listed = "6e200d0501020300071e81014d"
    notify(c, listed)
    assert controller.protocol_diagnostics["repeat_alarms"] == []
    notify(c, "6e09010078")
    notify(c, "6e200d0501020611173b2a467c")

    async def query_reply(*args, **kwargs):
        # A receiver can report list rows before the query write returns.
        notify(c, listed[:12])
        notify(c, listed[12:])

    c.client.write_gatt_char.side_effect = query_reply
    await controller.refresh_alarms()
    assert frames(c) == ["6e2008050100009c"]
    row = {
        "id": 3, "auxiliary": 0, "hour": 7, "minute": 30, "enabled": True,
        "weekdays": ["monday"], "preset_code": 1,
    }
    assert controller.protocol_diagnostics["repeat_alarms"] == [row]
    notify(c, "6e200d0501030400062d412e4a" "6e200d050103030008000045f4")
    assert controller.protocol_diagnostics["repeat_alarms"] == [
        {**row, "hour": 8, "minute": 0, "enabled": False, "weekdays": [], "preset_code": 0x45}
    ]
    await controller.stop_notify()
    notify(c, listed)
    assert controller.protocol_diagnostics["repeat_alarms"] == []


@pytest.mark.parametrize("model", ("series_1", "series_2", "series_3"))
async def test_repeat_alarm_writes_require_series_3_and_a_live_clock_report(model):
    controller, c = await ready(model)
    notify(c, "6e09010079" if model == "series_3" else "6e09010078")
    assert controller.alarm_capability is None
    with pytest.raises(ServiceValidationError) as error:
        await controller.delete_repeat_alarm(1)
    assert error.value.translation_key == "alarm_not_supported"
    assert not frames(c)


@pytest.mark.parametrize("ids", ((1, 3), tuple(range(1, 8))))
async def test_repeat_alarm_allocation_reuses_a_gap_and_rejects_a_full_list(ids):
    controller, c = await ready("series_3")
    notify(c, "6e09010078")

    async def query_reply(*args, **kwargs):
        for index in ids:
            notify(c, codec.record_20_len(5, 1, 2, (index, 0, 6, 30, 1, 0x45)).hex())

    c.client.write_gatt_char.side_effect = query_reply
    alarm = AlarmRequest(
        enabled=True, hour=6, minute=30, wake_action="zero_g",
        slot_provided=False, reference_time=datetime(2026, 12, 5, tzinfo=UTC),
    )
    if len(ids) == 7:
        with pytest.raises(ServiceValidationError) as error:
            await controller.check_alarm(alarm)
        assert error.value.translation_key == "motionflex_alarm_full"
        assert frames(c) == ["6e2008050100009c"]
    else:
        await controller.check_alarm(alarm)
        assert (identity := controller.alarm_record_identity(alarm)) is not None
        assert identity[0] == 2


async def test_a_silent_bed_never_gets_a_new_alarm_over_one_it_listed():
    controller, c = await ready("series_3")
    notify(c, "6e09010078")
    listed = [1, 2]

    async def answer(_char, frame, **_kwargs):
        if frame == codec.record_20_len(5, 2, 1, (1,)):
            listed.remove(1)
        for index in listed:
            notify(c, codec.record_20_len(5, 1, 2, (index, 0, 6, 30, 1, 0x45)).hex())

    c.client.write_gatt_char.side_effect = answer
    alarm = AlarmRequest(
        enabled=True, hour=6, minute=30, wake_action="zero_g",
        slot_provided=False, reference_time=datetime(2026, 12, 5, tzinfo=UTC),
    )
    await controller.refresh_alarms()
    # Record 1 gets lost, then the bed stops answering, also when asked again.
    for answers in ([2], [], []):
        listed[:] = answers
        with raises_key("motionflex_alarm_list"):
            await controller.check_alarm(alarm)
        await controller.refresh_alarms()

    listed[:] = [2, 1]
    await controller.delete_repeat_alarm(1)
    await controller.check_alarm(alarm)
    assert (identity := controller.alarm_record_identity(alarm)) is not None
    assert identity[0] == 1


@pytest.mark.parametrize("change", ["saved", "maybe saved", "not deleted"])
async def test_a_slot_stays_taken_until_the_bed_confirms_it_is_free(change):
    controller, c = await ready("series_3")
    notify(c, "6e09010078")
    listed = [1]
    lost = codec.record_20_len(5, 2, 1, (1,))[:5] if change == "not deleted" else b"\x6e\x20\x0d\x05\x01"

    async def answer(_char, frame, **_kwargs):
        if change != "saved" and frame.startswith(lost):
            raise BleakError("lost")
        for index in listed:
            notify(c, codec.record_20_len(5, 1, 2, (index, 0, 6, 30, 1, 0x45)).hex())

    c.client.write_gatt_char.side_effect = answer
    alarm = AlarmRequest(
        enabled=True, hour=6, minute=30, wake_action="zero_g",
        slot_provided=False, reference_time=datetime(2026, 12, 5, tzinfo=UTC),
    )
    if change != "not deleted":
        await controller.check_alarm(alarm)
        with contextlib.suppress(BleakError):
            await controller.configure_alarm(alarm)  # Slot 2, which the bed then fails to list.
    else:
        with pytest.raises(BleakError):
            await controller.delete_repeat_alarm(1)
        listed.clear()
    with raises_key("motionflex_alarm_list"):
        await controller.check_alarm(alarm)


async def test_repeat_alarm_changed_before_dispatch_is_never_overwritten():
    controller, c = await ready("series_3")
    notify(c, "6e09010078")

    async def query_reply(*args, **kwargs):
        notify(c, "6e200d0501020300071e81014d")

    c.client.write_gatt_char.side_effect = query_reply
    alarm = AlarmRequest(
        enabled=False, slot=3, reference_time=datetime(2026, 12, 5, tzinfo=UTC),
    )
    await controller.check_alarm(alarm)
    alarm = replace(alarm, record_identity=controller.alarm_record_identity(alarm))
    async with controller._ble_lock:
        apply = asyncio.create_task(controller.configure_alarm(alarm))
        await asyncio.sleep(0)
        notify(c, "6e200d050103030008000045f4")
    with pytest.raises(ServiceValidationError) as error:
        await apply
    assert error.value.translation_key == "motionflex_alarm_record"
    assert frames(c) == ["6e2008050100009c"]


async def test_series_box_mode_reply_does_not_change_side_or_movement():
    controller, c = await ready("series_3")
    notify(c, "6e20090b02020002a8")
    assert controller.protocol_diagnostics["observed"] == {"box_mode": "standard"}
    notify(c, "6e20090b02030000a7")
    assert controller.protocol_diagnostics["observed"] == {"box_mode": "head_split"}
    assert not controller.supports_single_address_pairing
    assert not frames(c)
    await controller.move_head_up()
    assert frames(c) == ["6e01002493"] * c.motor_pulse_count + ["6e01006edd"]


async def test_light_capability_native_color_duration_and_close():
    controller, c = await ready(route="n1")
    with pytest.raises(ServiceValidationError) as error:
        await controller.set_light_color((18, 52, 86))
    assert error.value.translation_key == "motionflex_light_not_reported"
    notify(c, "6e0e00037f")
    await controller.set_light_color((18, 52, 86))
    await controller.set_light_timer("Always On")
    await controller.set_light_timer("15 min")
    close = next(s for s in controller.controller_button_specs if s.key.endswith("light_off"))
    assert close.card.section == "lighting"
    await close.press_fn(controller)
    assert frames(c) == ["6e0cff128b6e0d345605", "6e0bffff77", "6e0b038400", "75"]
    for invalid in ((True, 2, 3), (1.5, 2, 3), (-1, 2, 3), (256, 2, 3)):
        with pytest.raises(ServiceValidationError) as error:
            await controller.set_light_color(invalid)
        assert error.value.translation_key == "motionflex_light_color"
    with pytest.raises(ServiceValidationError) as error:
        await controller.set_light_timer("16 min")
    assert error.value.translation_key == "motionflex_light_timer"
    await controller.stop_notify()
    assert not controller.supports_light_color_control


def alarm(**kwargs):
    return AlarmRequest(
        enabled=True,
        hour=12,
        wake_action="zero_g",
        reference_time=datetime(2026, 11, 27, 10, tzinfo=UTC),
        **kwargs,
    )


async def test_alarm_native_service_and_ack_only_after_complete_write(hass):
    controller, c = await ready(route="n1")
    with patch(
        "custom_components.adjustable_bed.beds.motionflex.controller.dt_util.now",
        return_value=datetime(2026, 11, 27, 10, tzinfo=UTC),
    ):
        await call_set_alarm(
            hass,
            controller,
            {"enabled": True, "time": "12:00", "wake_action": "tv"},
            bed_type="motionflex",
        )
    assert bytes(c.client.write_gatt_char.call_args_list[-1].args[1])[3] == 0x58
    assert c.controller_state[ALARM] is None
    notify(c, "6e07010177")
    assert c.controller_state[ALARM]["wake_action"] == "tv"
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await call_set_alarm(
            hass,
            controller,
            {"enabled": True, "time": "12:00", "wake_action": "zero_g", "weekdays": ["monday"]},
            bed_type="motionflex",
        )
    assert frames(c) == []
    await call_set_alarm(hass, controller, {"enabled": False}, bed_type="motionflex")
    assert frames(c) == ["6e05000073", "6e06000074"]
    notify(c, "6e07010278")
    assert c.controller_state[ALARM]["enabled"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {"weekdays": (0,)},
        {"slot": 2},
        {"sound": "music_1"},
        {"light": True},
        {"wake_action": "flat"},
        {"hour": 24},
        {"minute": True},
        {"massage_duration": 10},
        {"mattress_side": "right"},
    ],
)
async def test_alarm_all_fields_preflight_before_write(changes):
    controller, c = await ready()
    with pytest.raises(ValueError):
        await controller.configure_alarm(replace(alarm(), **changes))
    assert frames(c) == []


async def test_stale_alarm_and_overflow_rejected_before_write():
    controller, c = await ready()
    for now in (datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC)):
        with (
            patch(
                "custom_components.adjustable_bed.beds.motionflex.controller.dt_util.now",
                return_value=now,
            ),
            pytest.raises(ValueError),
        ):
            await controller.configure_alarm(alarm())
    assert frames(c) == []


async def test_cancelled_and_failed_movement_release_original_client():
    controller, c = await ready()
    old = c.client

    async def replace_client(*args, **kwargs):
        c.client = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())

    old.write_gatt_char.side_effect = replace_client
    with pytest.raises(ConnectionError):
        await controller.move_head_up()
    assert [bytes(call.args[1]).hex() for call in old.write_gatt_char.call_args_list] == [
        "6e01002493",
        "6e01006edd",
    ]
    assert not c.client.write_gatt_char.called


async def test_task_cancellation_settles_write_then_releases():
    controller, c = await ready()
    entered, finish = asyncio.Event(), asyncio.Event()

    async def block(char, packet, **kwargs):
        if packet == codec.command(0x24):
            entered.set()
            await finish.wait()

    c.client.write_gatt_char.side_effect = block
    task = asyncio.create_task(controller.move_head_up())
    await entered.wait()
    task.cancel()
    await asyncio.sleep(0)
    assert not task.done()
    finish.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert frames(c) == ["6e01002493", "6e01006edd"]


@pytest.mark.parametrize(
    ("route", "movement", "stop"),
    [("w1", "6e01002493", "6e01006edd"), ("n1", "24", "6e")],
)
async def test_series_hold_releases_only_after_submitting_movement(route, movement, stop):
    controller, c = await ready("series_1", route=route)
    hold = asyncio.create_task(controller.hold_control("head_up", 500))
    await asyncio.sleep(0.05)
    c.cancel_command.set()
    with pytest.raises(asyncio.CancelledError):
        await hold
    c.cancel_command.clear()
    assert not frames(c)
    await controller.hold_control("head_up", 50)
    assert not frames(c)

    loop = asyncio.get_running_loop()
    started = loop.time()
    times = []
    c.client.write_gatt_char.side_effect = lambda *a, **kw: times.append(loop.time() - started)
    await controller.hold_control("head_up", 250)
    assert frames(c) == [movement, movement, stop]
    assert times == pytest.approx([0.1, 0.2, 0.3])


@pytest.mark.parametrize(
    ("duration_ms", "delivery", "expected"),
    [(50, "none", []), (250, "sent", ["6e01002493", "6e01002493", "6e01006edd"])],
)
async def test_series_hold_reports_delivery_from_submitted_movement(duration_ms, delivery, expected):
    from custom_components.adjustable_bed import command_scheduler as scheduler
    from tests.test_shown_state import _running_command

    controller, c = await ready("series_1")
    deliveries = []
    token = scheduler._CURRENT_COMMAND_CONTEXT.set(_running_command(c.cancel_command))
    try:
        with scheduler.delivered(deliveries.append):
            await controller.hold_control("head_up", duration_ms)
    finally:
        scheduler._CURRENT_COMMAND_CONTEXT.reset(token)
    assert deliveries == [scheduler.Delivery(delivery)]
    assert frames(c) == expected


async def test_cancelled_successful_timer_write_still_updates_native_sent_state():
    from custom_components.adjustable_bed import command_scheduler as scheduler
    from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES
    from tests.test_shown_state import _running_command

    controller, c = await ready()
    c.controller_state[MASSAGE_TIMER_MINUTES] = 10
    entered, finish = asyncio.Event(), asyncio.Event()

    async def block(characteristic, packet, **kwargs):
        if packet == codec.command(0x63):
            entered.set()
            await finish.wait()

    c.client.write_gatt_char.side_effect = block
    token = scheduler._CURRENT_COMMAND_CONTEXT.set(_running_command(c.cancel_command))
    try:
        task = asyncio.create_task(controller.set_massage_timer(20))
        await entered.wait()
        task.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert frames(c) == ["6e010063d2", "6e01006edd"]
        assert c.controller_state[MASSAGE_TIMER_MINUTES] == 20
    finally:
        scheduler._CURRENT_COMMAND_CONTEXT.reset(token)


@pytest.mark.parametrize("change", ("cancel", "disconnect", "controller", "generation"))
async def test_mid_command_invalidation_stops_continuation_and_fences_callbacks(change):
    controller, c = await ready()
    raw = MagicMock()
    controller.set_raw_notify_callback(raw)
    old_callback = c.client.start_notify.call_args.args[1]
    old_client = c.client

    async def invalidate(characteristic, packet, **kwargs):
        if packet != codec.command(0x24):
            return
        if change == "cancel":
            c.cancel_command.set()
        elif change == "disconnect":
            old_client.is_connected = False
            controller.on_disconnect()
        elif change == "controller":
            c.controller = MotionFlexController(c, product="hc800")
        else:
            c.connection_generation += 1

    old_client.write_gatt_char.side_effect = invalidate
    with pytest.raises(asyncio.CancelledError if change == "cancel" else ConnectionError):
        await controller.move_head_up()
    expected = ["6e01002493"] + ([] if change == "disconnect" else ["6e01006edd"])
    assert frames(c) == expected
    if change != "cancel":
        old_callback(char("1234"), bytearray.fromhex("6e0e00037f"))
        raw.assert_not_called()
        assert not controller.supports_light_color_control


async def test_alarm_ack_cannot_confirm_just_the_low_frame():
    controller, c = await ready()

    async def acknowledge_low(characteristic, packet, **kwargs):
        if packet[1] == 5:
            notify(c, "6e07010177")

    c.client.write_gatt_char.side_effect = acknowledge_low
    with patch("custom_components.adjustable_bed.beds.motionflex.controller.dt_util.now", return_value=alarm().reference_time):
        await controller.configure_alarm(alarm())
    assert c.controller_state[ALARM] is None
    notify(c, "6e07010177")
    assert c.controller_state[ALARM]["enabled"] is True


async def test_side_and_missing_model_are_rejected_without_writes():
    controller, c = await ready()
    with controller.side_scope("right"), pytest.raises(ValueError):
        await controller.lights_toggle()
    assert frames(c) == []
    with pytest.raises(ValueError):
        MotionFlexController(c, product="auto")


async def test_partial_alarm_failure_discards_pending_and_stale_callbacks():
    controller, c = await ready()
    old_callback = c.client.start_notify.call_args.args[1]
    c.client.write_gatt_char.side_effect = [None, RuntimeError("second write failed")]
    with (
        patch(
            "custom_components.adjustable_bed.beds.motionflex.controller.dt_util.now",
            return_value=alarm().reference_time,
        ),
        pytest.raises(RuntimeError),
    ):
        await controller.configure_alarm(alarm())
    notify(c, "6e07010177")
    assert c.controller_state[ALARM] is None
    await controller.stop_notify()
    old_callback(char("1234"), bytearray.fromhex("6e0e00037f"))
    assert not controller.supports_light_color_control


@pytest.mark.parametrize(
    ("model", "motors", "massage"),
    [("series_1", 2, False), ("series_2", 2, True), ("series_3", 4, True)],
)
async def test_actual_setup_flow_owns_model_and_profile(hass, model, motors, massage):
    flow = setup_flow(hass)
    flow._manual_data.update({const.CONF_MOTOR_COUNT: 4, const.CONF_HAS_MASSAGE: False})
    with patch.object(flow, "_verification_possible", return_value=False):
        first = await flow.async_step_richmat_family({"choice": "motionflex"})
        assert first["step_id"] == "profile_questions"
        from custom_components.adjustable_bed.setup_questions import setup_profile

        profile = setup_profile("motionflex")
        assert profile.questions[0].options({}) == SERIES_CHOICES
        assert profile.questions[0].options({const.CONF_PROTOCOL_VARIANT: "sn300"}) == CHOICES
        result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: model})
    assert result["type"] == "create_entry"
    data = result["data"]
    assert data[const.CONF_HAS_MASSAGE] is massage
    assert data[const.CONF_MOTOR_COUNT] == motors
    assert resolve_profile_id(data) == "motionflex:" + model
    assert per_side_profile("motionflex", model).variant_owned
    assert get_variants_for_bed_type("motionflex") == CHOICES
    assert not is_valid_variant_for_bed_type("motionflex", "auto")


def test_corrected_receive_offset_and_stream_boundaries():
    assert parse(bytes.fromhex("6e200e01020200012c022d006461")) == {
        "height": 30.0,
        "type": 2,
        "angle": 45,
        "monitorHeight": 10.0,
    }
    stream = Stream()
    assert stream.feed(bytes.fromhex("ff6e200903")) == []
    assert stream.feed(bytes.fromhex("010200019e6e0e00037f")) == [
        bytes.fromhex("6e200903010200019e"),
        bytes.fromhex("6e0e00037f"),
    ]
    assert Stream().feed(b"\x6e\x20\x00") == []


@pytest.mark.parametrize("route", ("n1", "w1"))
async def test_native_entities_use_real_coordinator_admission(
    hass, mock_coordinator_connected, mock_bleak_client, route
):

    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.button import _button_entities_for
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
    from custom_components.adjustable_bed.number import _position_number_specs

    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="MotionFlex",
        data={
            "address": "AA:BB:CC:DD:EE:15",
            "name": "MotionFlex",
            "bed_type": "motionflex",
            const.CONF_PROTOCOL_VARIANT: "hc800",
            const.CONF_MOTOR_PULSE_COUNT: 2,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    _, stub = make("hc800", route=route)
    mock_bleak_client.services = stub.client.services
    for service in mock_bleak_client.services:
        for characteristic in service.characteristics:
            characteristic.descriptors = []
    mock_bleak_client.write_gatt_char = AsyncMock()
    mock_bleak_client.start_notify = AsyncMock()
    mock_bleak_client.stop_notify = AsyncMock()
    mock_bleak_client.disconnect = AsyncMock()
    try:
        await coordinator.async_prime_offline_controller()
        assert await coordinator.async_connect()
        controller = coordinator.controller
        assert isinstance(controller, MotionFlexController)
        assert not _position_number_specs(coordinator)
        buttons = _button_entities_for(hass, coordinator)
        mock_bleak_client.write_gatt_char.reset_mock()
        recall = next(b for b in buttons if b.unique_id.endswith("preset_zero_g"))
        await recall.async_press()
        save = next(b for b in buttons if b.unique_id.endswith("motionflex_save_zero_g"))
        await save.async_press()
        spec = next(s for s in controller.motor_control_specs if s.key == "lumbar")
        cover = AdjustableBedCover(coordinator, _build_cover_description(spec))
        cover.async_write_ha_state = MagicMock()
        await cover.async_open_cover()
        await cover.async_close_cover()
        values = [bytes(call.args[1]) for call in mock_bleak_client.write_gatt_char.call_args_list]
        expected = [0x45, 0x66, 0x3F, 0x3F, codec.STOP, 0x40, 0x40, codec.STOP]
        assert values == [codec.function(code, single=route == "n1") for code in expected]
    finally:
        await coordinator.async_shutdown()


@pytest.fixture
async def native_session(hass, mock_coordinator_connected, mock_bleak_client, request):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    model = getattr(request, "param", "hc800")
    entry = MockConfigEntry(domain=const.DOMAIN, title="MotionFlex", data={
        "address": "AA:BB:CC:DD:EE:15", "name": "MotionFlex", "bed_type": "motionflex",
        const.CONF_PROTOCOL_VARIANT: model, const.CONF_MOTOR_PULSE_COUNT: 2,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    _, stub = make(model)
    mock_bleak_client.services = stub.client.services
    for service in mock_bleak_client.services:
        for characteristic in service.characteristics:
            characteristic.descriptors = []
    mock_bleak_client.write_gatt_char = AsyncMock()
    mock_bleak_client.start_notify = AsyncMock()
    mock_bleak_client.stop_notify = AsyncMock()
    mock_bleak_client.disconnect = AsyncMock()
    try:
        await coordinator.async_prime_offline_controller()
        assert await coordinator.async_connect()
        mock_bleak_client.write_gatt_char.reset_mock()
        yield coordinator, mock_bleak_client
    finally:
        mock_bleak_client.is_connected = False
        mock_bleak_client.disconnect = AsyncMock()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("native_session", ("series_3",), indirect=True)
async def test_native_speaker_follows_the_bed(hass, native_session):
    from homeassistant.components.media_player import MediaPlayerState

    from custom_components.adjustable_bed.binary_sensor import _binary_sensor_entities_for
    from custom_components.adjustable_bed.button import _button_entities_for
    from custom_components.adjustable_bed.media_player import _media_player_entities_for
    from custom_components.adjustable_bed.switch import _switch_entities_for

    coordinator, client = native_session
    callback = client.start_notify.call_args.args[1]

    def reply(data):
        callback(client.start_notify.call_args.args[0], bytearray.fromhex(data))

    def written():
        sent = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
        client.write_gatt_char.reset_mock()
        return sent

    (player,) = _media_player_entities_for(hass, coordinator)
    assert not player.available  # Until the bed answers the music query.
    reply("6e16010186")
    assert player.available and player.state is None and player.source is None
    reply("6e90b120cf")  # Bluetooth music on, USB source.
    assert (player.state, player.source) == (MediaPlayerState.ON, "USB")
    assert player.source_list == ["Bluetooth", "USB"]
    # The speaker replaces the music page's switches and keys it covers.
    music = [
        e.unique_id
        for e in (
            *_button_entities_for(hass, coordinator),
            *_switch_entities_for(hass, coordinator),
            *_binary_sensor_entities_for(hass, coordinator),
        )
        if "motionflex_music_" in e.unique_id
    ]
    assert sorted(u.rsplit("motionflex_music_", 1)[1] for u in music) == [
        "pause_play", "shake_mode"
    ]
    written()
    await player.async_media_next_track()
    await player.async_media_previous_track()
    await player.async_volume_up()
    await player.async_volume_down()
    assert written() == ["6e0100d342", "6e0100d241", "6e0100d443", "6e0100d544"]
    await player.async_turn_on()  # Already on.
    assert written() == []
    await player.async_turn_off()
    assert written() == ["6e0100d847"]
    assert player.state is MediaPlayerState.OFF
    # Bluetooth music on first, then the source change.
    await player.async_select_source("Bluetooth")
    assert written() == ["6e0100d847", "6e0100c433"]
    assert (player.state, player.source) == (MediaPlayerState.ON, "Bluetooth")
    reply("6e90b120cf")  # A later bed report wins.
    assert player.source == "USB"


@pytest.mark.parametrize("confirmation", ({}, {"confirmed": False}), ids=("missing", "false"))
async def test_delete_alarm_requires_confirmation_before_target_resolution(hass, confirmation):
    from custom_components.adjustable_bed.services import async_register_services

    await async_register_services(hass)
    with (
        patch("custom_components.adjustable_bed.services._resolve_sided_targets") as resolve,
        pytest.raises(ServiceValidationError) as error,
    ):
        await hass.services.async_call(const.DOMAIN, "motionflex_delete_alarm", {
            "device_id": "bed", "alarm_number": 1, **confirmation,
        }, blocking=True)
    assert error.value.translation_key == "confirmation_required"
    resolve.assert_not_called()


@pytest.mark.parametrize("native_session", ("series_3",), indirect=True)
async def test_native_repeat_alarm_add_edit_disable_and_delete(hass, native_session):
    from custom_components.adjustable_bed.services import async_register_services

    coordinator, client = native_session
    # Service imports run on a real executor while the virtual idle clock advances.
    coordinator.pause_disconnect_timer()
    try:
        await async_register_services(hass)
    finally:
        coordinator.resume_disconnect_timer()
    notify(coordinator, "6e09010078")
    query = "6e2008050100009c"
    adds = "6e200d0501010100061e45f905"
    edits = "6e200d0501010100072d460724"
    disables = "6e200d0501010199072d4606bc"
    deletes = "6e2008050201019f"
    rows = {
        adds: "6e200d0501020100061ef94506",
        edits: "6e200d0501020199072d0746be",
        disables: "6e200d0501020199072d0646bd",
        deletes: "",
    }
    row = ""

    async def exchange(_char, payload, **kwargs):
        nonlocal row
        wire = bytes(payload).hex()
        if wire == query:
            if row:
                notify(coordinator, row)
        else:
            row = rows[wire]

    client.write_gatt_char.side_effect = exchange
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(coordinator, const.SIDE_BOTH)], []),
    ):
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": "bed", "enabled": True, "time": "06:30", "wake_action": "zero_g",
            "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
        }, blocking=True)
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": "bed", "slot": 1, "enabled": True, "time": "07:45",
            "wake_action": "anti_snore", "weekdays": ["saturday", "sunday"],
        }, blocking=True)
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": "bed", "slot": 1, "enabled": False,
        }, blocking=True)
        await hass.services.async_call(const.DOMAIN, "motionflex_delete_alarm", {
            "device_id": "bed", "alarm_number": 1, "confirmed": True,
        }, blocking=True)
    assert frames(coordinator) == [frame for write in (adds, edits, disables, deletes) for frame in (query, write, query)]
    assert coordinator.controller.protocol_diagnostics["repeat_alarms"] == []


@pytest.mark.parametrize("failure", ("still_connected", "error", "cancelled"))
async def test_real_failed_disconnect_restores_new_session_identity_and_fences_old_callback(native_session, failure):
    from bleak.exc import BleakError

    coordinator, client = native_session
    controller = coordinator.controller
    old_link = controller._link
    old_callback = client.start_notify.call_args.args[1]
    generation = coordinator.connection_generation
    raw = MagicMock()
    controller.set_raw_notify_callback(raw)
    notify(coordinator, "6e0e00037f")
    raw.reset_mock()
    client.disconnect = AsyncMock(side_effect={
        "still_connected": None, "error": BleakError("link stayed connected"),
        "cancelled": asyncio.CancelledError(),
    }[failure])
    if failure == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await coordinator.async_disconnect("idle_timeout")
    else:
        assert await coordinator.async_disconnect("idle_timeout") is False
    assert coordinator._link_ready and client.is_connected
    assert coordinator.connection_generation == generation
    assert controller._link is not None and controller._link is not old_link
    assert client.start_notify.await_count == 2
    assert not controller.supports_light_color_control
    old_callback(char("1234"), bytearray.fromhex("6e0e00037f"))
    raw.assert_not_called()
    assert not controller.supports_light_color_control
    notify(coordinator, "6e0e00037f")
    assert controller.supports_light_color_control
    raw.assert_called_once()
    client.write_gatt_char.reset_mock()
    await coordinator.async_execute_controller_command(lambda c: c.preset_zero_g())
    assert [bytes(call.args[1]) for call in client.write_gatt_char.call_args_list] == [codec.command(0x45)]


@pytest.mark.parametrize("change", ("client", "generation", "controller", "closed"))
async def test_retired_restore_metadata_cannot_attach_to_a_replacement(change):
    controller, c = await ready()
    old_client = c.client
    await controller.stop_notify()
    if change == "client":
        c.client = MagicMock(is_connected=True)
    elif change == "generation":
        c.connection_generation += 1
    elif change == "controller":
        c.controller = MotionFlexController(c, product="hc800")
    else:
        old_client.is_connected = False
    with pytest.raises(ConnectionError):
        await controller.start_notify()
    assert old_client.start_notify.await_count == 1
    assert controller._link is None and controller._resume_link is None


@pytest.mark.parametrize("assumed_on", (False, True))
async def test_native_rgb_color_on_and_idempotent_close_with_basic_toggle_retained(hass, native_session, assumed_on):
    from custom_components.adjustable_bed.button import _button_entities_for
    from custom_components.adjustable_bed.light import AdjustableBedLight, _light_entities_for

    coordinator, client = native_session
    controller = coordinator.controller
    assert not controller.supports_discrete_light_control
    notify(coordinator, "6e0e00037f")
    assert controller.supports_discrete_light_control
    assert not controller.supports_explicit_light_on_control
    (entity,) = _light_entities_for(hass, coordinator)
    assert isinstance(entity, AdjustableBedLight)
    entity.async_write_ha_state = MagicMock()
    unsubscribe = coordinator.register_controller_state_callback(entity._handle_light_state)
    await entity.async_turn_on()
    assert frames(coordinator) == ["6e0cff00796e0dff007a"]
    await entity.async_turn_on(rgb_color=(18, 52, 86))
    await entity.async_turn_on(rgb_color=(5, 6, 7))
    await coordinator.async_execute_controller_command(lambda c: c.set_massage_timer(10))
    from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_RGB

    assert coordinator.controller_state[UNDER_BED_LIGHTS_RGB] == (5, 6, 7)
    assert entity.rgb_color == (5, 6, 7)
    client.write_gatt_char.reset_mock()
    await entity.async_turn_on()
    entity._attr_is_on = assumed_on
    await entity.async_turn_off()
    await entity.async_turn_off()
    assert [bytes(call.args[1]) for call in client.write_gatt_char.call_args_list] == [
        codec.rgb(5, 6, 7), codec.command(0x75), codec.command(0x75),
    ]
    toggle, = [b for b in _button_entities_for(hass, coordinator) if b.unique_id.endswith("_toggle_light")]
    await toggle.async_press()
    assert [bytes(call.args[1]) for call in client.write_gatt_char.call_args_list][-2:] == [codec.command(0x3C), codec.command(codec.STOP)]
    client.write_gatt_char.reset_mock()
    await controller.stop_notify()
    assert not controller.supports_discrete_light_control
    assert not controller.supports_explicit_light_on_control
    with pytest.raises(ServiceValidationError, match="controlling the light"):
        await entity.async_turn_off()
    with pytest.raises(ServiceValidationError):
        await entity.async_turn_on(rgb_color=(1, 2, 3))
    assert not client.write_gatt_char.called
    unsubscribe()


@pytest.mark.parametrize(
    ("category", "sub", "data"),
    [
        (1, 2, ()), (1, 2, (0,)), (1, 2, (0, 1)), (1, 2, (0, 1, 44)),
        (1, 2, (0, 1, 44, 2, 45, 0)),  # Incomplete optional monitoring height.
        (2, 1, ()), (2, 1, (1,)),
        *((2, sub, data) for sub in (2, 4, 5, 6) for data in ((), (0,))),
        (3, 1, ()), (3, 1, (0,)),
        *((4, 1, data) for data in ((), (0,), (0, 18), (0, 18, 52))),
        *((4, 2, data) for data in ((), (0,), (0, 1))),
        *((4, sub, data) for sub in (3, 4) for data in ((), (0,))),
    ],
)
def test_short_selected_replies_cannot_consume_the_checksum(category, sub, data):
    packet = codec.record_20_len(category, sub, 2, data)
    assert codec.is_valid(packet) and packet[2] == len(packet)
    assert parse(packet) is None


def test_selected_reply_boundaries_and_diagnostics_without_protocol_sensor():
    assert parse(bytes.fromhex("6e200a040102001234e5")) is None
    motor = codec.record_20_len(1, 2, 2, (0, 1, 44, 2))
    assert parse(motor) == {"height": 30, "type": 2, "angle": -1, "monitorHeight": 0}
    motor = codec.record_20_len(1, 2, 2, (0, 1, 44, 2, 45))
    parsed = parse(motor)
    assert isinstance(parsed, dict)
    assert parsed["angle"] == 45
    controller, _ = make()
    controller._received({"event": "light_capability"})
    assert not controller.controller_state_sensor_specs
    assert controller.protocol_diagnostics["last_event"] == "light_capability"
    assert controller.protocol_diagnostics["observed"] == {"light_capability": True}


@pytest.mark.parametrize("write_seconds", (0.007, 0.08, 0.17))
async def test_native_motion_paces_from_each_actual_write_start(native_session, write_seconds):
    coordinator, client = native_session
    starts = []

    async def slow_write(*args, **kwargs):
        starts.append(asyncio.get_running_loop().time())
        await asyncio.sleep(write_seconds)

    client.write_gatt_char.side_effect = slow_write
    await coordinator.async_execute_controller_command(lambda c: c.move_head_up())
    assert len(starts) == 3  # Two refreshes and the required STOP.
    assert [b - a for a, b in pairwise(starts)] == pytest.approx(
        [max(0.1, write_seconds)] * 2, abs=0.002
    )


@pytest.mark.parametrize("outcome", ("cancelled", "failed", "link", "client", "generation", "controller", "disconnected"))
async def test_rgb_sent_state_is_delivery_and_exact_session_bound(native_session, outcome):
    from bleak.exc import BleakError
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_RGB

    coordinator, client = native_session
    controller = coordinator.controller
    notify(coordinator, "6e0e00037f")
    await coordinator.async_execute_controller_command(lambda c: c.set_light_color((1, 2, 3)))
    entered, finish = asyncio.Event(), asyncio.Event()

    async def blocked_write(*args, **kwargs):
        entered.set()
        await finish.wait()
        if outcome == "failed":
            raise BleakError("write rejected")
        if outcome == "link":
            controller._link = replace(controller._link)
        elif outcome == "client":
            coordinator._client = MagicMock(is_connected=True)
        elif outcome == "generation":
            coordinator._position_connection_generation += 1
        elif outcome == "controller":
            coordinator._controller = MotionFlexController(coordinator, product="hc800")
        elif outcome == "disconnected":
            client.is_connected = False

    client.write_gatt_char.side_effect = blocked_write
    task = asyncio.create_task(coordinator.async_execute_controller_command(
        lambda c: c.set_light_color((18, 52, 86))
    ))
    await entered.wait()
    if outcome == "cancelled":
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finish.set()
    try:
        with pytest.raises((asyncio.CancelledError, ConnectionError, HomeAssistantError)):
            await task
        assert coordinator.controller_state[UNDER_BED_LIGHTS_RGB] == (
            (18, 52, 86) if outcome == "cancelled" else (1, 2, 3)
        )
    finally:
        coordinator._client = client
        coordinator._controller = controller


@pytest.mark.parametrize("name", ("QRRM", "MPE_", "COOL", "209A", "BED-"))
def test_shared_motionflex_hint_preserves_receiver_and_explicit_app(name):
    from custom_components.adjustable_bed.config_flow import _confident_auto_detect
    from custom_components.adjustable_bed.detection import detect_bed_type_detailed
    from custom_components.adjustable_bed.profile_recommendations import recommend_profile
    from tests.test_mlily0_hosted_corrections import advertisement

    info = advertisement("prefix-" + name + "-suffix", [const.LINAK_CONTROL_SERVICE_UUID])
    detected = detect_bed_type_detailed(info)
    assert "motionflex" in detected.ambiguous_types
    assert _confident_auto_detect(detected) == const.BED_TYPE_LINAK
    assert recommend_profile({"bed_type": const.BED_TYPE_LINAK}, info, {}) is None
    assert recommend_profile(
        {"bed_type": "motionflex", "protocol_variant": "sn300"}, info, {}
    ) is None
