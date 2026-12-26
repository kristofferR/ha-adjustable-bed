"""Current product byte paths, bounded notifications, gates and session cleanup."""

import asyncio
import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.thrivesleep import controller as bed
from custom_components.adjustable_bed.beds.thrivesleep.receive import Receiver, decode
from custom_components.adjustable_bed.beds.thrivesleep.services import Request, execute, validate
from custom_components.adjustable_bed.card import CARD_AUDIO
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles.thrivesleep import (
    ACTIONS,
    MUSIC_PAGE,
    PROFILES,
    ROUTES,
    THERAPY,
)
from tests.error_helpers import raises_key
from tests.test_casper_base import char, frames
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_thrivesleep_vectors import FIXTURES, VECTORS


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]
    real = asyncio.sleep

    async def pause(seconds, *args, **kwargs):
        now[0] += seconds
        await real(0)

    monkeypatch.setattr(bed, "monotonic", lambda: now[0])
    monkeypatch.setattr(bed.asyncio, "sleep", pause)
    return now


def make(product="level5", route="w1", properties=("write", "write-without-response")):
    c = _FactoryCoordinator()
    c.entry.data[bed.CONF_PROTOCOL_VARIANT] = product
    c.handle_controller_state_updates = MagicMock()
    c.record_command_trace = MagicMock()
    c.client = MagicMock(is_connected=True)
    c.client.start_notify = AsyncMock()
    c.client.stop_notify = AsyncMock()
    c.client.write_gatt_char = AsyncMock()
    gatt = json.loads((FIXTURES / "gatt.json").read_text())[ROUTES.index(route)]
    c.client.services = [
        SimpleNamespace(
            uuid=gatt["service"].upper(),
            characteristics=[
                char(gatt["write"].upper(), *properties),
                char("first-notify", "notify"),
                char(gatt["declared_notify"], "notify"),
            ],
        )
    ]
    ctrl = bed.ThriveSleepController(c, product=product)
    c.controller = ctrl
    return ctrl, c


def notify(c, packet):
    call = c.client.start_notify.call_args
    call.args[1](call.args[0], bytearray.fromhex(packet))


def capabilities(c):
    notify(c, "6e09010078")
    notify(c, "6e0e00037f")


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("product", PROFILES)
async def test_current_profiles_every_generic_literal_and_release(clock, route, product):
    ctrl, c = make(product, route)
    await ctrl.start_notify()
    assert c.client.start_notify.call_args.args[0].uuid == "first-notify"
    raw = route == "n1"
    assert frames(c)[:3] == (
        ["00", "01", "01"] if raw else ["6e02010071", "6e08010178", "6e0a000179"]
    )
    assert len(frames(c)) == (6 if product == "level5" else 5)
    assert frames(c)[3] == ("01" if raw else "6e15010185")
    capabilities(c)
    for key in ctrl.profile.actions:
        if key.startswith("music"):
            continue
        for alternate, code in ((False, ACTIONS[key].code), (True, ACTIONS[key].alternate)):
            if code is None:
                continue
            c.client.write_gatt_char.reset_mock()
            expected = (
                bytes((code,)).hex()
                if raw
                else next(
                    v["expected_bytes"]
                    for v in VECTORS
                    if v["inputs"].get("builder") == "generic"
                    and v["inputs"]["opcode"] == code
                    and v["inputs"].get("nordic", False) == raw
                    and v["inputs"].get("side", 0) == 0
                )
            )
            if key in ctrl.held_control_options:
                await ctrl.hold_control(key, 250)
                assert frames(c) == [expected] * 2 + ["6e" if raw else "6e01006edd"]
            else:
                await ctrl.action(key, alternate=alternate)
                # The app lets go of the head and foot massage keys, and of no other.
                released = key.endswith("instensity_strengthen") and key.startswith("massage")
                release = ["6e" if raw else "6e01006edd"] if released else []
                assert frames(c) == [expected, *release]
    c.client.write_gatt_char.reset_mock()
    [light_off] = [s for s in ctrl.controller_button_specs if s.key == "thrivesleep_light_off"]
    await light_off.press_fn(ctrl)
    assert frames(c) == ["75" if raw else "6e010075e4"]
    # A press can open the link itself: the bed's light reply comes a moment later.
    ctrl.features.discard("light")
    c.client.write_gatt_char.reset_mock()
    pressed = asyncio.create_task(light_off.press_fn(ctrl))
    await asyncio.sleep(0)
    assert not frames(c)
    capabilities(c)
    await pressed
    assert frames(c) == ["75" if raw else "6e010075e4"]
    ctrl.features.discard("light")
    c.client.write_gatt_char.reset_mock()
    with pytest.raises(ValueError, match="light capability"):
        await light_off.press_fn(ctrl)
    assert not frames(c)
    assert all(call.kwargs["response"] is False for call in c.client.write_gatt_char.call_args_list)
    ctrl.on_disconnect()


def published(c, key):
    """The last value the controller published under ``key``."""
    calls = c.handle_controller_state_updates.call_args_list
    values = [update.value for call in calls for update in call.args if update.key is key]
    return values[-1] if values else "unpublished"


def music_switch(ctrl):
    return next(s for s in ctrl.controller_switch_specs if s.key == "thrivesleep_music_bluetooth")


@pytest.mark.parametrize("route", ["w1", "n1"])
async def test_level5_bluetooth_music_switch_sends_the_toggle_only_to_change_it(clock, route):
    ctrl, c = make("level5", route)
    await ctrl.start_notify()
    switch = music_switch(ctrl)
    assert switch.state_key is bed.MUSIC_BLUETOOTH and switch.card is CARD_AUDIO
    assert not switch.cancel_running and not switch.entity_registry_enabled_default
    keys = {spec.key for spec in ctrl.controller_button_specs}
    assert "thrivesleep_music_blue_tooth_switch" not in keys
    # The key toggles, so nothing is sent before the bed reports the state.
    assert switch.available_fn is not None and not switch.available_fn(ctrl)
    c.client.write_gatt_char.reset_mock()
    with raises_key("thrivesleep_music_bluetooth_unknown"):
        await switch.set_fn(ctrl, True)
    notify(c, "6e90b000ae")  # Off.
    assert switch.available_fn(ctrl)
    await switch.set_fn(ctrl, False)
    assert frames(c) == []
    toggle = codec.function(0xD8, single=route == "n1").hex()
    await switch.set_fn(ctrl, True)
    assert frames(c) == [toggle]
    assert published(c, bed.MUSIC_BLUETOOTH) is True
    c.client.write_gatt_char.reset_mock()
    await switch.set_fn(ctrl, False)
    assert frames(c) == [toggle]
    assert published(c, bed.MUSIC_BLUETOOTH) is False
    ctrl.on_disconnect()
    assert not switch.available_fn(ctrl)


@pytest.mark.parametrize(
    ("report", "sent"),
    [("6e90b120cf", []), ("6e90b000ae", ["6e0100d847"])],
    ids=("now-on", "still-off"),
)
async def test_a_report_while_the_switch_waits_decides_the_toggle(clock, report, sent):
    ctrl, c = make()
    await ctrl.start_notify()
    notify(c, "6e90b000ae")
    c.client.write_gatt_char.reset_mock()
    async with ctrl._ble_lock:
        task = asyncio.create_task(ctrl.set_music_bluetooth(True))
        await asyncio.sleep(0)
        notify(c, report)
    await task
    assert frames(c) == sent
    assert published(c, bed.MUSIC_BLUETOOTH) is True
    ctrl.on_disconnect()


@pytest.mark.parametrize("route", ["w1", "n1"])
async def test_level5_music_page_sends_each_control(clock, route):
    ctrl, c = make("level5", route)
    await ctrl.start_notify()
    raw = route == "n1"
    for key in MUSIC_PAGE:
        if key == bed.BLUETOOTH_TOGGLE:
            continue  # The switch sends it.
        c.client.write_gatt_char.reset_mock()
        await ctrl.action(key)
        assert frames(c) == [codec.function(ACTIONS[key].code, single=raw).hex()]
    expected = {
        "music_previous_song": "6e0100d241",
        "music_pause_play": "6e0100d746",
        "music_next_song": "6e0100d342",
        "music_volumu_up": "6e0100d443",
        "music_volumu_down": "6e0100d544",
        "music_shake_mode": "6e0100d645",
        "music_blue_tooth_switch": "6e0100d847",
    }
    assert {key: codec.function(ACTIONS[key].code).hex() for key in MUSIC_PAGE} == expected
    ctrl.on_disconnect()


@pytest.mark.parametrize(
    ("packet", "on"),
    [
        ("6e90b120cf", True),
        ("6e90b000ae", False),
        ("6e20090903020001a6", True),
        ("6e20090903020000a5", False),
    ],
)
async def test_level5_shows_the_reported_bluetooth_music_state(clock, packet, on):
    ctrl, c = make()
    await ctrl.start_notify()
    notify(c, packet)
    assert published(c, bed.MUSIC_BLUETOOTH) is on
    ctrl.on_disconnect()
    assert published(c, bed.MUSIC_BLUETOOTH) is None


def test_a_category_9_reply_needs_a_value_byte_before_its_checksum():
    assert decode(bytes.fromhex("6e200809030200a4")) == {}
    assert decode(bytes.fromhex("6e20090904020001a7")) == {"musicUsb": True}


async def test_a_bed_report_during_the_bluetooth_toggle_wins(clock):
    ctrl, c = make()
    await ctrl.start_notify()
    notify(c, "6e90b000ae")

    async def report_while_writing(*args, **kwargs):
        notify(c, "6e90b000ae")  # Still off, against the toggle's on.

    c.client.write_gatt_char.side_effect = report_while_writing
    await ctrl.set_music_bluetooth(True)
    assert published(c, bed.MUSIC_BLUETOOTH) is False
    c.client.write_gatt_char.side_effect = None
    c.client.write_gatt_char.reset_mock()
    await ctrl.set_music_bluetooth(True)
    assert frames(c) == ["6e0100d847"]
    assert published(c, bed.MUSIC_BLUETOOTH) is True
    ctrl.on_disconnect()


async def test_eco_sound_therapy_and_volume_wait_for_the_light_reply(clock):
    ctrl, c = make("eco_comfort")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with raises_key("thrivesleep_light_therapy"):
        await ctrl.sound_therapy("white")
    with raises_key("thrivesleep_light_therapy"):
        await ctrl.action("music_volumu_up")
    # The motor list's Bluetooth key needs no reply. The bed does not report
    # it here, so it stays a button.
    assert "thrivesleep_music_blue_tooth_switch" in {s.key for s in ctrl.controller_button_specs}
    assert not ctrl.controller_switch_specs
    await ctrl.action("music_blue_tooth_switch")
    assert frames(c) == ["6e0100d847"]
    capabilities(c)
    c.client.write_gatt_char.reset_mock()
    for option in ("off", "white", "pink", "brown"):
        await ctrl.sound_therapy(option)
    await ctrl.action("music_volumu_up")
    await ctrl.action("music_volumu_down")
    assert frames(c) == [
        "6e20090904010000a5",
        "6e200a090401000201a9",
        "6e200a090401000202aa",
        "6e200a090401000203ab",
        "6e0100d443",
        "6e0100d544",
    ]
    assert not ctrl.controller_state_binary_sensor_specs
    ctrl.on_disconnect()


async def test_eco_white_noise_sound_select_shows_what_was_sent(clock):
    ctrl, c = make("eco_comfort")
    await ctrl.start_notify()
    capabilities(c)
    (select,) = ctrl.controller_select_specs
    assert select.key == "thrivesleep_noise_sound" and select.state_key is bed.NOISE_SOUND
    assert select.options == ("off", "white", "pink", "brown")
    assert select.card is CARD_AUDIO and not select.cancel_running
    assert not select.entity_registry_enabled_default
    assert not any(s.key.startswith("thrivesleep_sound_") for s in ctrl.controller_button_specs)
    c.client.write_gatt_char.reset_mock()
    await select.select_fn(ctrl, "pink")
    assert frames(c) == ["6e200a090401000202aa"]
    assert published(c, bed.NOISE_SOUND) == "pink"
    await select.select_fn(ctrl, "off")
    assert frames(c)[-1] == "6e20090904010000a5"
    assert published(c, bed.NOISE_SOUND) == "off"
    ctrl.on_disconnect()
    assert published(c, bed.NOISE_SOUND) is None


@pytest.mark.parametrize("product", ["level5", "cool_flow"])
async def test_only_eco_comfort_offers_sound_therapy(clock, product):
    ctrl, c = make(product)
    await ctrl.start_notify()
    capabilities(c)
    with raises_key("option_unavailable"):
        await ctrl.sound_therapy("white")
    assert not ctrl.controller_select_specs
    keys = {spec.key for spec in ctrl.controller_button_specs}
    assert any(key.startswith("thrivesleep_music_") for key in keys) is (product == "level5")
    ctrl.on_disconnect()


@pytest.mark.parametrize("first,last", [("w1", "n1"), ("n1", "w1"), ("w1", "w4")])
async def test_mixed_services_fail_before_any_subscription_or_write(clock, first, last):
    ctrl, c = make(route=first)
    other, other_c = make(route=last)
    c.client.services += other_c.client.services
    with pytest.raises(ValueError, match="exactly one"):
        await ctrl.start_notify()
    c.client.start_notify.assert_not_awaited()
    assert frames(c) == []


async def test_gatt_property_response_and_actual_notification_handle(clock):
    ctrl, c = make(properties=("write-without-response",))
    with pytest.raises(ValueError, match="write property"):
        await ctrl.start_notify()
    assert frames(c) == []
    ctrl, c = make(properties=("write",))
    await ctrl.start_notify()
    assert all(call.kwargs["response"] for call in c.client.write_gatt_char.call_args_list)
    ctrl.on_disconnect()


@pytest.mark.parametrize(
    "row", json.loads((FIXTURES / "notification-vectors.json").read_text()), ids=lambda r: r["id"]
)
def test_frozen_current_notifications_and_checksum_rejection(row):
    value = bytes.fromhex(row["frame"])
    assert decode(value) == row["expected"]
    assert decode(value[:-1] + bytes((value[-1] ^ 1,))) == {}


async def test_fragments_coalescing_residual_and_stale_callback(clock):
    ctrl, c = make()
    await ctrl.start_notify()
    cb = c.client.start_notify.call_args.args[1]
    notify(c, "6e200d0603")
    assert not ctrl.sleep_name
    notify(c, "02004245442d31cf6e09010078")
    assert ctrl.sleep_name == "BED-1" and "clock" in ctrl.features
    await ctrl.read_positions()
    assert frames(c)[-1] == "6e2008060100009d"
    count = len(frames(c))
    await ctrl.read_positions()
    assert len(frames(c)) == count
    ctrl.on_disconnect()
    cb(char("first-notify", "notify"), bytearray.fromhex("6e0e00037f"))
    assert ctrl.features == set() and not ctrl.sleep_name
    receiver = Receiver()
    receiver.feed(bytes.fromhex("6e200d"))
    receiver.expiry._run()
    assert receiver.pending == b""
    receiver.close()


@pytest.mark.parametrize(
    ("chunks", "accepted"),
    [
        (("6e09", "010078"), ("6e09010078",)),
        (("6e0901", "0078", "6e0e00037f"), ("6e0e00037f",)),
        (("aabb6e09010078006e0e00037f",), ("6e0e00037f",)),
        (
            ("6e20090601020001a06e20090601020001a16e09010078",),
            ("6e20090601020001a1", "6e09010078"),
        ),
    ],
    ids=("short-legacy-prefix", "legacy-boundary", "trailing-noise", "bad-extended-sum"),
)
async def test_frozen_receive_boundaries(chunks, accepted):
    receiver = Receiver()
    try:
        assert tuple(
            frame.hex()
            for chunk in chunks
            for frame in receiver.feed(bytes.fromhex(chunk))
            if decode(frame)
        ) == accepted
        assert receiver.expiry is None
    finally:
        receiver.close()


@pytest.mark.parametrize(
    ("header", "preserves_reply"),
    [("6e2000", False), ("6e2001", True), ("6e2002", True), ("6e2003", True)],
)
async def test_short_extended_length_resynchronizes_after_progress(header, preserves_reply):
    receiver = Receiver()
    clock_reply = bytes.fromhex("6e09010078")
    try:
        assert receiver.feed(bytes.fromhex(header) + clock_reply) == (
            [clock_reply] if preserves_reply else []
        )
        assert not receiver.pending
    finally:
        receiver.close()


@pytest.mark.parametrize(
    "chunks",
    [
        ("6e210b006e09010078008a",),
        ("6e4000", "0b6e09010078538c"),
    ],
    ids=("desk", "firmware"),
)
async def test_non_bed_payload_does_not_open_capability_gate(clock, chunks):
    ctrl, c = make()
    await ctrl.start_notify()
    try:
        for chunk in chunks[:-1]:
            notify(c, chunk)
        notify(c, chunks[-1] + "6e0e00037f")
        assert ctrl.features == {"light"}
    finally:
        ctrl.on_disconnect()


@pytest.mark.parametrize(
    ("packet", "expected"),
    [("6e200a060302004e00f1", "N\x00"), ("6e200a06030200800023", "\x80\x00")],
)
def test_returned_sleep_name_preserves_byte_codepoints(packet, expected):
    assert decode(bytes.fromhex(packet)) == {"sleepAdvName": expected}


async def test_reply_gates_rgb_timers_therapy_and_snore(clock):
    ctrl, c = make("eco_comfort", "n1")
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    for request in (
        Request("light_rgb", (1, 2, 3)),
        Request("query_alarms"),
        Request("query_snore"),
    ):
        with pytest.raises(ValueError):
            validate(ctrl, request)
    assert frames(c) == []
    capabilities(c)
    await ctrl.light_rgb((1, 2, 3))
    await ctrl.light_timer(0)
    await ctrl.light_timer(300)
    await ctrl.light_timer(900)
    await ctrl.therapy("close")
    for option in THERAPY:
        await ctrl.therapy(option)
    assert frames(c)[:3] == ["6e0cff017a6e0d020380", "6e0bffff77", "6e0b012ca6"]
    for number in (-1, 901, True):
        with pytest.raises(ValueError):
            await ctrl.light_timer(number)
    for rgb in ((1, 2, 256), (1.5, 2, 3), (True, 2, 3)):
        with pytest.raises(ValueError):
            await ctrl.light_rgb(rgb)
    with pytest.raises(ValueError):
        await ctrl.snore(True)
    ctrl.on_disconnect()
    ctrl, c = make()
    await ctrl.start_notify()
    with pytest.raises(ValueError):
        await ctrl.snore(True)
    notify(c, "6e200d060302004245442d31cf")
    await ctrl.snore(True)
    assert frames(c)[-1] == "6e20090601010001a0"
    notify(c, "6e20090601020001a1")
    ctrl.on_disconnect()


def alarm(**kwargs):
    return AlarmRequest(
        enabled=True,
        hour=7,
        minute=30,
        slot=1,
        wake_action="zero_g",
        weekdays=(0, 1, 2, 3, 4),
        reference_time=datetime.now(),
    ).__replace__(**kwargs)


async def test_native_repeat_alarm_modes_fields_list_and_update(clock):
    ctrl, c = make()
    await ctrl.start_notify()
    with pytest.raises(ValueError):
        await ctrl.configure_alarm(alarm())
    capabilities(c)
    c.client.write_gatt_char.reset_mock()
    await ctrl.configure_alarm(alarm())
    assert frames(c) == ["6e200d0501010100071e45f906"]
    await ctrl.configure_alarm(
        alarm(slot=7, hour=0, minute=0, wake_action="anti_snore", weekdays=())
    )
    assert frames(c)[-1] == "6e200d050101070000004601f0"
    await ctrl.query_alarms()
    notify(c, "6e200d0501020100071e45f907")
    notify(c, "6e200d0501020100071e45f907")
    assert len(ctrl.alarms) == 1
    updated = codec.record_20_len(5, 1, 3, (1, 0, 8, 15, 69, 1)).hex()
    notify(c, updated)
    assert ctrl.alarms[0]["hour"] == 8
    notify(c, codec.record_20_len(5, 1, 3, (7, 0, 8, 15, 69, 1)).hex())
    assert len(ctrl.alarms) == 1
    await execute(ctrl, Request("delete_alarm", alarm_id=1))
    assert ctrl.alarms == [] and frames(c)[-1] == "6e2008050201019f"
    for request in (
        alarm(slot=0),
        alarm(slot=True),
        alarm(wake_action="none"),
        alarm(weekdays=(7,)),
    ):
        with pytest.raises(ValueError):
            ctrl.validate_alarm(request)
    ctrl.on_disconnect()


async def test_cancellation_stops_only_the_captured_session(clock):
    ctrl, c = make()
    await ctrl.start_notify()
    original = c.client.write_gatt_char

    async def cancel_on_motion(*args, **kwargs):
        await original(*args, **kwargs)
        if args[1] == bytes.fromhex("6e01002493"):
            c.cancel_command.set()

    c.client.write_gatt_char = AsyncMock(side_effect=cancel_on_motion)
    with pytest.raises(asyncio.CancelledError):
        await ctrl.hold_control("head_up", 1000)
    assert frames(c)[-1] == "6e01006edd"
    old = ctrl._link
    c.client = MagicMock(is_connected=True)
    with pytest.raises(ConnectionError):
        await ctrl._send(old, b"test", asyncio.Event())
    c.client.write_gatt_char.assert_not_called()
    ctrl.on_disconnect()


async def test_logical_side_rejection_and_product_mutation(clock):
    ctrl, c = make()
    await ctrl.start_notify()
    c.client.write_gatt_char.reset_mock()
    with ctrl.side_scope("right"), pytest.raises(ConnectionError):
        await ctrl.preset_memory(1)
    c.entry.data[bed.CONF_PROTOCOL_VARIANT] = "cool_flow"
    with pytest.raises(ConnectionError):
        await ctrl.program_memory(1)
    assert frames(c) == []
    ctrl.on_disconnect()


@pytest.mark.parametrize("name", ("QRRM123", "xCOOL123", "MPE_123", "x209A123", "BED-1"))
def test_current_scan_keywords_are_shared_case_sensitive_advertisement_hints(name):
    from custom_components.adjustable_bed.discovery_hints import first_pass
    from tests.test_bluetooth_matchers import _info

    info = _info(name, ())
    encoded = name.encode()
    info.raw = bytes((len(encoded) + 1, 9)) + encoded
    assert first_pass(info).name("thrivesleep")
    if name.lower() != name:
        assert not first_pass(_info(name.lower(), ())).name("thrivesleep")
    assert not first_pass(_info("HZRN", ())).name("thrivesleep")
    assert not first_pass(_info("Q3RN", ())).name("thrivesleep")


def test_current_fan_observation_is_not_claimed_as_ui_state():
    assert decode(bytes.fromhex("6e20090e01020003ab")) == {"fanGear": 3}


def test_first_travel_field_stays_diagnostic_without_an_axis_or_unit():
    frame = codec.record_20_len(1, 2, 2, (0, 1, 2))
    assert decode(frame) == {"firstTravel": 25.8}
    assert decode(codec.record_20_len(1, 2, 2, (0,))) == {}


async def test_subscription_replacement_drops_prior_stream_and_buffer(clock):
    ctrl, c = make()
    await ctrl.start_notify()
    old = c.client.start_notify.call_args.args[1]
    notify(c, "6e200d")
    await ctrl.start_notify()
    c.client.stop_notify.assert_awaited_once()
    assert ctrl._receiver.pending == b""
    old(char("first-notify", "notify"), bytearray.fromhex("6e09010078"))
    assert ctrl.features == set()
    ctrl.on_disconnect()
