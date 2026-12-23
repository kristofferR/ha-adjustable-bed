"""Smart Base's selected native panel, setup, reports and captured link ownership."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat.smart_base import SmartBaseController
from custom_components.adjustable_bed.button import (
    _button_entities_for,
    _combined_motor_buttons_for,
)
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.codec.smart_base_reports import ReportBuffer
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import smart_base as p
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from tests.error_helpers import raises_key
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_atlas_lift import client_on, frames, packet_info, session_for
from tests.test_richmat_family_flow import setup_flow


def service():
    return SimpleNamespace(
        uuid=p.SERVICE,
        characteristics=[
            SimpleNamespace(uuid=p.TX, properties=["write"], handle=1, descriptors=[]),
            SimpleNamespace(uuid=p.RX, properties=["notify"], handle=2, descriptors=[]),
        ],
    )


def controller(client=None, *, product=p.PRODUCT, device_name=None):
    client = client or client_on(service())
    coordinator = MagicMock(client=client, cancel_command=asyncio.Event(), position_started_at=None, motor_pulse_count=3)
    coordinator.entry.data = {const.CONF_PRODUCT_TYPE: product}
    return SmartBaseController(coordinator, device_name=device_name), client


def report(c, client, value):
    sender, receive = client.start_notify.await_args.args
    receive(sender, bytearray.fromhex(value))


async def test_existing_cover_moves_replacement_controller(hass, runtime):
    coordinator, client = runtime
    old = coordinator.controller
    cover = AdjustableBedCover(coordinator, _build_cover_description(old.motor_control_specs[0]))
    cover.hass = hass
    cover.async_write_ha_state = MagicMock()
    old.on_disconnect()
    replacement = SmartBaseController(coordinator)
    coordinator._controller = replacement
    with virtual_clock():
        await replacement.async_on_connect(session_for(replacement, client))
        client.write_gatt_char.reset_mock()
        await cover.async_open_cover()
    assert bytes.fromhex("6e01002493") in frames(client)


async def test_paired_motor_callback_moves_each_supplied_controller(hass):
    from tests.test_shared_action_hardening import beds

    async with beds(hass, topology="concurrent") as made:
        with virtual_clock():
            for target in made.items:
                hass.config_entries.async_update_entry(
                    target.entry, data={**target.entry.data, "product_type": p.PRODUCT}
                )
                client = target.client
                client.services = [service()]
                client.start_notify = AsyncMock()
                client.write_gatt_char = AsyncMock()
                controller = SmartBaseController(target)
                target._controller = controller
                await controller.async_on_connect(session_for(controller, client))
                client.write_gatt_char.reset_mock()
            button = next(
                button for button in _combined_motor_buttons_for(made.pair, made.items)
                if button._motor_key == "motor_1" and button._direction == "up"
            )
            button.hass = hass
            await button.async_press()
        assert all(bytes.fromhex("6e01002493") in frames(target.client) for target in made.items)


async def test_native_rgb_completion_preserves_newer_led_off_report(hass, runtime):
    coordinator, client = runtime
    c = coordinator.controller
    report(c, client, "6e0e00037f")
    light = _light_entities_for(hass, coordinator)[0]
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    unregister = coordinator.register_controller_state_callback(light._handle_light_state)

    async def write(_char, packet, **_kwargs):
        if packet == bytes.fromhex("6e0cff017a6e0d020380"):
            report(c, client, "6e0e00017d")

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            await light.async_turn_on(rgb_color=(1, 2, 3))
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
        assert light.is_on is False
    finally:
        unregister()


@pytest.mark.parametrize("initially_on", [False, True])
async def test_native_light_turn_on_uses_reported_power_with_cached_rgb(hass, runtime, initially_on):
    coordinator, client = runtime
    controller = coordinator.controller
    report(controller, client, "6e0e00037f" if initially_on else "6e0e00017d")
    controller.forward_controller_state_update(UNDER_BED_LIGHTS_RGB, (1, 2, 3))
    light = _light_entities_for(hass, coordinator)[0]
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    unregister = coordinator.register_controller_state_callback(light._handle_light_state)
    client.write_gatt_char.reset_mock()
    try:
        with virtual_clock():
            await light.async_turn_on()
        expected = [] if initially_on else [bytes.fromhex("6e01003cab"), bytes.fromhex("6e01006edd")]
        assert frames(client) == [*expected, bytes.fromhex("6e0cff017a6e0d020380")]
        assert light.is_on is True
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    finally:
        unregister()


@pytest.mark.parametrize("during", ["toggle", "release", "disconnect"])
async def test_native_power_completion_cannot_replace_newer_report_or_session(hass, runtime, during):
    coordinator, client = runtime
    controller = coordinator.controller
    report(controller, client, "6e0e00017d")
    controller.forward_controller_state_update(UNDER_BED_LIGHTS_RGB, (1, 2, 3))
    light = _light_entities_for(hass, coordinator)[0]
    light.hass = hass
    light.async_write_ha_state = MagicMock()
    unregister = coordinator.register_controller_state_callback(light._handle_light_state)

    async def write(_char, packet, **_kwargs):
        if packet == bytes.fromhex("6e01003cab" if during == "toggle" else "6e01006edd"):
            if during == "disconnect":
                controller.on_disconnect()
            else:
                report(controller, client, "6e0e00017d")

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            if during == "disconnect":
                with pytest.raises(BedNotConnectedError):
                    await light.async_turn_on()
            else:
                await light.async_turn_on()
        expected = None if during == "disconnect" else False
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is expected
        assert light.is_on is False
    finally:
        unregister()


@pytest.mark.parametrize(
    ("value", "flag"),
    [
        ("6e09010078", "alarm"),
        ("6e0e00037f", "led_on"),
        ("6e0e00017d", "led_off"),
        ("6e1a000189", "aroma"),
        ("6e0e00037e", None),
    ],
)
async def test_exact_report_classifier_and_current_connection_only(value, flag):
    c, client = controller()
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
    assert frames(client) == [p.INITIALIZE]
    report(c, client, value)
    assert c.protocol_diagnostics["settings_flags"] == ([flag] if flag else [])
    c.on_disconnect()
    report(c, client, value)
    assert not c.protocol_diagnostics["settings_flags"]
    assert not c.supports_light_color_control


async def test_fragmented_reports_require_a_valid_checksum_on_the_current_link():
    c, client = controller()
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        old_sender, old_callback = client.start_notify.await_args.args
        report(c, client, "6e0e00037e")
        assert not c.supports_light_color_control
        await c.async_on_connect(session_for(c, client))
        old_callback(old_sender, bytearray.fromhex("6e0e00037f"))
        assert not c.supports_light_color_control
        report(c, client, "6e0e")
        assert not c.supports_light_color_control
        report(c, client, "00037f")
        assert c.supports_light_color_control
        await c.stop_notify()
        report(c, client, "6e0e00037f")
        assert not c.supports_light_color_control


@pytest.mark.parametrize("defect", ["service", "tx", "rx", "duplicate", "properties"])
async def test_gatt_failures_have_no_subscription_or_write(defect):
    gatt = service()
    if defect == "service":
        gatt.uuid = "other"
    elif defect in ("tx", "rx"):
        gatt.characteristics[defect == "rx"].uuid = "other"
    elif defect == "duplicate":
        gatt.characteristics.append(gatt.characteristics[0])
    else:
        gatt.characteristics[0].properties = ["read"]
    c, client = controller(client_on(gatt))
    with raises_key("smart_base_gatt"):
        await c.async_on_connect(session_for(c, client))
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_subscription_failure_suppresses_initialization_but_keeps_remote_controls():
    c, client = controller()
    client.start_notify.side_effect = BleakError("subscription failed")
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        client.write_gatt_char.assert_not_awaited()
        await c.preset_flat()
    assert [frame.hex() for frame in frames(client)] == ["6e010031a0", "6e01006edd"]


async def test_held_motion_and_taps_use_selected_timing_and_release():
    c, client = controller()
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        client.write_gatt_char.reset_mock()
        await c.motor_control_specs[0].open_fn(c)
        assert frames(client) == [bytes.fromhex("6e01002493")] * 3 + [bytes.fromhex("6e01006edd")]
        client.write_gatt_char.reset_mock()
        await c.preset_flat()
        await c.preset_zero_g()
        await c.lights_toggle()
        await c._save_zero_g()
    assert frames(client) == [
        bytes.fromhex(s)
        for s in (
            "6e010031a0",
            "6e01006edd",
            "6e010045b4",
            "6e01006edd",
            "6e01003cab",
            "6e01006edd",
            "6e010066d5",
            "6e01006edd",
        )
    ]
    assert all(
        call.args[0].uuid == p.TX and call.kwargs["response"] is True
        for call in client.write_gatt_char.await_args_list
    )
    assert [s.translation_key for s in c.motor_control_specs] == ["motor_1", "motor_2"]
    assert (
        not c.supports_single_address_pairing and not c.supports_massage and not c.memory_slot_count
    )


@pytest.mark.parametrize("action", ["move", "save"])
async def test_cancel_never_leaves_a_stream_or_programs_an_early_save(action):
    c, client = controller()
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        client.write_gatt_char.reset_mock()
        task = asyncio.create_task(
            c.motor_control_specs[0].open_fn(c) if action == "move" else c._save_zero_g()
        )
        await asyncio.sleep(0.2)
        c._coordinator.cancel_command.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert frames(client) == (
        [bytes.fromhex("6e01002493"), bytes.fromhex("6e01006edd")] if action == "move" else []
    )


async def test_failed_motion_still_releases_without_retry():
    c, client = controller()
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = [BleakError("failed"), None]
        with pytest.raises(BleakError):
            await c.motor_control_specs[0].open_fn(c)
    assert frames(client) == [bytes.fromhex("6e01002493"), bytes.fromhex("6e01006edd")]


async def test_commands_and_cleanup_never_borrow_replacement_link():
    c, client = controller()
    replacement = client_on(service())
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        client.write_gatt_char.reset_mock()
        task = asyncio.create_task(c.motor_control_specs[0].open_fn(c))
        await asyncio.sleep(0.2)
        c._coordinator.client = replacement
        c.on_disconnect()
        with pytest.raises(ConnectionError):
            await task
    replacement.write_gatt_char.assert_not_awaited()
    assert frames(client) == [bytes.fromhex("6e01002493")]


async def test_settings_query_optional_controls_and_preference_restore():
    c, client = controller()
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        client.write_gatt_char.reset_mock()
        await c._query()
        assert frames(client) == list(p.QUERIES)
        with raises_key("smart_base_settings"):
            await c.set_light_color((255, 255, 255))
        assert not c.controller_number_specs
        report(c, client, "6e0e00037f")
        client.write_gatt_char.reset_mock()
        await c.set_light_color((255, 255, 255))
        await c._set_seconds(0)
        await c._set_seconds(300)
        assert frames(client) == [
            bytes.fromhex(s) for s in ("6e0cffff786e0dffff79", "6e0bffff77", "6e0b012ca6")
        ]
        saved = dict(c.persisted_app_state)
        c.on_disconnect()
        c.restore_persisted_app_state(saved)
        assert not c.supports_light_color_control
        assert c.persisted_app_state == saved
        report(c, client, "6e09010078")
        assert all(s.key != "smart_base_cancel_alarm" for s in c.controller_button_specs)
        await c.async_on_connect(session_for(c, client))
        report(c, client, "6e09010078")
        client.write_gatt_char.reset_mock()
        await c._cancel_alarm()
        assert frames(client) == [bytes.fromhex("6e05000073"), bytes.fromhex("6e06000074")]
        client.write_gatt_char.side_effect = BleakError("failed")
        report(c, client, "6e0e00017d")
        with pytest.raises(BleakError):
            await c._set_seconds(12)
        assert c.persisted_app_state == saved


async def test_actual_final_setup_persists_explicit_app_and_product(hass):
    flow = setup_flow(hass)
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_richmat_family({"choice": "smart_base"})
        if result.get("step_id") == "profile_questions":
            result = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: p.PRODUCT})
        result = await finish_new_bed(flow, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == "smart_base"
    assert data[const.CONF_PRODUCT_TYPE] == p.PRODUCT
    assert data[const.CONF_MOTOR_COUNT] == 2 and not data[const.CONF_HAS_MASSAGE]
    assert resolve_profile_id(data) == "smart_base"


def test_discovery_offers_the_proven_scan_aliases_as_app_candidates():
    for name in ("200IV2", "FC200", "A8RM", "200IV2-other"):
        result = detect_bed_type_detailed(packet_info(name, name, (p.SERVICE,)))
        offered = {result.bed_type, *(result.ambiguous_types or ())}
        assert ("smart_base" in offered) == (name != "A8RM")
    result = detect_bed_type_detailed(packet_info("200IV2", "Unrelated", (p.SERVICE,)))
    assert "smart_base" not in {result.bed_type, *(result.ambiguous_types or ())}


def route_service(route):
    roles = codec.TRANSPORTS[route]
    return SimpleNamespace(
        uuid=roles.service_uuid,
        characteristics=[
            SimpleNamespace(uuid=roles.write_uuid, properties=["write"], handle=1),
            SimpleNamespace(uuid=roles.notify_uuid, properties=["notify"], handle=2),
        ],
    )


@pytest.mark.parametrize("route", ["w1", "w2", "n1", "w4"])
async def test_a8rm_keys_use_the_transport_not_the_name(route):
    client = client_on(route_service(route))
    c, _ = controller(client, device_name="FC200")
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        await c.preset_flat()
        await c._save_zero_g()
    packets = [packet.hex() for packet in frames(client)]
    if route == "n1":
        assert packets == ["31", "6e", "66", "6e"]
    else:
        assert packets == ["6e02010071", "6e010031a0", "6e01006edd", "6e010066d5", "6e01006edd"]


async def test_named_route_priority_blocks_fallback_after_partial_match():
    first = route_service("w2")
    second = route_service("n1")
    client = client_on(second, first)
    c, _ = controller(client)
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
    assert client.write_gatt_char.await_args.args[:2] == (first.characteristics[0], p.INITIALIZE)
    first.characteristics.pop()
    with raises_key("smart_base_gatt"):
        await c.async_on_connect(session_for(c, client))


async def test_third_service_uses_last_role_matches_and_raw_commands():
    early = SimpleNamespace(uuid="early-write", handle=7, properties=["write"])
    chosen = SimpleNamespace(uuid="late-write", handle=8, properties=["write-without-response"])
    notify = SimpleNamespace(uuid="early-notify", handle=9, properties=["notify"])
    read = SimpleNamespace(uuid="late-read", handle=10, properties=["read"])
    third = SimpleNamespace(uuid="third-service", characteristics=[early, notify, chosen, read])
    other = SimpleNamespace(uuid="other-service", characteristics=[])
    c, client = controller(client_on(other, other, third), product="6BRM", device_name="6BRM-old")
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        await c.motor_control_specs[0].open_fn(c)
    client.start_notify.assert_not_awaited()
    assert c.motor_pulse_settings() == (3, 170)
    assert [packet.hex() for packet in frames(client)] == ["34", "34", "34", "6e"]
    assert all(call.args[0] is chosen for call in client.write_gatt_char.await_args_list)


@pytest.mark.parametrize(
    ("name", "layout"),
    [
        ("200IV2-1", "A8RM"), ("200U&I", "A0RM"), ("MPE_HJ006-1", "BNRM"),
        ("B6RU", "B6RM"), ("ZR90", "S9RM"), ("L&P-ADJBED", "ZRS3"),
        ("209A05 test", None), ("COOL TOUCH", None),
    ],
)
def test_smart_base_layout_aliases(name, layout):
    assert p.smart_base_receiver_layout(name) == layout


@pytest.mark.parametrize(("panel", "choice", "motion", "stop"), [
    ("BTRM", "2", "6e01022495", "6e01026edf"),
    ("J7RM", "right", "6e01012494", "6e01016ede"),
])
async def test_framed_mode_values_and_labels(panel, choice, motion, stop):
    c, client = controller(product=panel)
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        (spec,) = c.controller_select_specs
        assert choice in spec.options
        await spec.select_fn(c, choice)
        await c.motor_control_specs[0].open_fn(c)
    assert [packet.hex() for packet in frames(client)] == ["6e02010071", motion, motion, motion, stop]


def test_gvrm_massage_and_light_buttons_are_named_after_what_the_app_draws():
    c, _ = controller(product="GVRM")
    names = {spec.key.removeprefix("smart_base_"): spec.name for spec in c.controller_button_specs}
    assert {key: names[key] for key in ("motor_2_up", "motor_1_2_up", "massage_head_off", "massage_pulse")} == {
        "motor_2_up": "Massage head up", "motor_1_2_up": "Massage head down",
        "massage_head_off": "Toggle head massage", "massage_pulse": "Toggle bed light",
    }


async def test_gvrm_presets_are_raw_and_foot_zone_moves_nothing():
    c, client = controller(client_on(route_service("n1")), product="GVRM")
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        (spec,) = c.controller_select_specs
        await spec.select_fn(c, "foot")
        await c.motor_control_specs[0].open_fn(c)
        assert not frames(client)
        await c.preset_flat()
    assert [packet.hex() for packet in frames(client)] == ["45", "45", "45", "6e"]


@pytest.mark.parametrize(("product", "press", "code"), [
    ("GVRM", lambda c: c.preset_flat(), "45"),
    ("GVRM", lambda c: c.preset_lounge(), "43"),
    ("GVRM", lambda c: c.preset_tv(), "42"),
    ("GVRM", lambda c: c.preset_zero_g(), "44"),
    ("GVRM", lambda c: c.motor_control_specs[0].open_fn(c), "31"),
    ("GVRM", lambda c: c.motor_control_specs[0].close_fn(c), "32"),
    ("BERM", lambda c: c.motor_control_specs[3].open_fn(c), "44"),
    ("BERM", lambda c: c.motor_control_specs[3].close_fn(c), "45"),
])
async def test_reused_codes_do_what_the_app_draws(product, press, code):
    c, client = controller(client_on(route_service("n1")), product=product)
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        await press(c)
    assert frames(client)[0].hex() == code
    assert not c.is_memory_slot_recallable(2) and not c.is_memory_slot_programmable(2)


async def test_a_repeating_layout_key_can_be_held():
    c, client = controller(client_on(route_service("n1")), product="GVRM")
    held = {spec.key for spec in c.controller_button_specs if spec.hold is not None}
    assert held == set(c.held_control_options) and "smart_base_motor_2_up" in held
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        await c.hold_control("smart_base_motor_2_up", 600)
    assert [packet.hex() for packet in frames(client)] == ["37"] * 4 + ["6e"]
    with raises_key("option_unavailable"):
        await c.hold_control("smart_base_query", 600)


@pytest.mark.parametrize("panel", ["APRM", "AQRM", "BRRM", "YFRM", "YGRM"])
@pytest.mark.parametrize(
    ("route", "hold", "release", "end"),
    [("w1", "6e01002291", "6e01002190", "6e01006edd"), ("n1", "22", "21", "6e")],
)
async def test_release_hold_selector_sends_its_own_key(panel, route, hold, release, end):
    c, client = controller(client_on(route_service(route)), product=panel)
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        (spec,) = c.controller_select_specs
        assert spec.options == ("release", "hold")
        await spec.select_fn(c, "hold")
        await spec.select_fn(c, "release")
    startup = ["6e02010071"] if route == "w1" else []
    assert [packet.hex() for packet in frames(client)] == [*startup, hold, end, release, end]


# The bed speaker's keys, shared by Smart Base, Bedtech and Easy Rest
# (the music-lock tap is the D9 short of the lock key).
SPEAKER_OPERANDS = {
    "audio_volume_cycle": 0xB7, "audio_track_cycle": 0xB8, "audio_off": 0xB9,
    "audio_previous_track": 0xD2, "audio_next_track": 0xD3, "audio_volume_up": 0xD4,
    "audio_volume_down": 0xD5, "audio_vibration": 0xD6, "audio_play_pause": 0xD7,
    "audio_toggle": 0xD8, "audio_lock": 0xD9,
}
_MUSIC_PANEL = frozenset(SPEAKER_OPERANDS) - {"audio_volume_cycle", "audio_track_cycle", "audio_off"}
SPEAKER_PANELS = {
    "CWRM": frozenset({"audio_volume_cycle", "audio_track_cycle", "audio_off"}),
    "F4RM": _MUSIC_PANEL - {"audio_volume_up", "audio_lock"},
    "FGRM": _MUSIC_PANEL,
    "FMRM": _MUSIC_PANEL,
    "FNRM": _MUSIC_PANEL,
    "G7RM": frozenset({"audio_toggle"}),
}

# Smart Base 1.3.1 followup-20261205 LAYOUT-CONTROLS.tsv: the bed speaker's keys.

_SPEAKER_BASIC = frozenset({"audio_toggle", "audio_vibration", "audio_volume_down", "audio_volume_up"})
SMART_BASE_SPEAKER_PANELS = {
    **SPEAKER_PANELS,
    "GARM": _SPEAKER_BASIC,
    "GDRM": SPEAKER_PANELS["FGRM"],
    "GKRM": _SPEAKER_BASIC,
    "HWRM": _SPEAKER_BASIC,
    "HXRM": _SPEAKER_BASIC | {"audio_play_pause"},
    "HYRM": _SPEAKER_BASIC,
}


@pytest.mark.parametrize("panel", sorted(SMART_BASE_SPEAKER_PANELS))
def test_each_panel_offers_exactly_its_speaker_keys(panel):
    from custom_components.adjustable_bed.profiles.smart_base_layouts import SMART_BASE_LAYOUTS

    bindings = SMART_BASE_LAYOUTS[panel].bindings
    assert {key for key in bindings if key.startswith("audio_")} == SMART_BASE_SPEAKER_PANELS[panel]


@pytest.mark.parametrize(
    ("panel", "key"),
    [
        (panel, key)
        for panel, keys in SMART_BASE_SPEAKER_PANELS.items()
        for key in sorted(keys - {"audio_lock"})
    ],
)
@pytest.mark.parametrize("route", ["w1", "n1"])
async def test_speaker_keys_send_their_own_key(panel, key, route):
    operand = SPEAKER_OPERANDS[key]
    c, client = controller(client_on(route_service(route)), product=panel)
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        (spec,) = (spec for spec in c.controller_button_specs if spec.key == f"smart_base_{key}")
        await spec.press_fn(c)
    framed = bytes((0x6E, 0x01, 0x00, operand, (0x6F + operand) & 0xFF)).hex()
    expected = ["6e02010071", framed, "6e01006edd"] if route == "w1" else [f"{operand:02x}", "6e"]
    assert [packet.hex() for packet in frames(client)] == expected


@pytest.mark.parametrize("panel", ["FGRM", "FMRM", "FNRM", "GDRM"])
def test_the_music_lock_key_is_not_offered(panel):
    c, _ = controller(client_on(route_service("w1")), product=panel)
    keys = {spec.key for spec in c.controller_button_specs}
    assert "smart_base_audio_lock" not in keys and "smart_base_audio_play_pause" in keys


async def test_hold_style_still_turns_flat_into_a_held_preset():
    c, client = controller(product="YFRM")
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        (spec,) = c.controller_select_specs
        await spec.select_fn(c, "hold")
        client.write_gatt_char.reset_mock()
        await c.preset_flat()
    assert [packet.hex() for packet in frames(client)] == [*["6e010031a0"] * 3, "6e01006edd"]


@pytest.mark.parametrize(("panel", "off"), [("D1RM", "6e01005ecd"), ("D9RM", "6e01008bfa")])
async def test_fan_timer_uses_direct_framed_values_on_both_transports(panel, off):
    c, client = controller(client_on(route_service("n1")), product=panel)
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        (timer,) = c.controller_number_specs
        for hours in range(6):
            await timer.set_fn(c, hours)
    assert [packet.hex() for packet in frames(client)] == [
        off, "6e01000170", "6e01005fce", "6e010063d2", "6e01000473", "6e010061d0",
    ]


async def test_y6rm_popup_timer_including_off_uses_direct_frames():
    c, client = controller(client_on(route_service("n1")), product="Y6RM")
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        for minutes in (15, 30, 45, 0):
            await c.set_massage_timer(minutes)
    assert [packet.hex() for packet in frames(client)] == [
        "6e01005fce", "6e010063d2", "6e010061d0", "6e01005ecd",
    ]


@pytest.mark.parametrize(("panel", "timers"), [
    ("AURM", {15: "6e010076e5", 30: "6e010090ff"}),
    ("E5RM", {15: "6e010076e5"}),
    ("ILRM", {30: "6e010090ff"}),
])
async def test_motor_timer_buttons_use_fixed_durations(panel, timers):
    c, client = controller(product=panel)
    buttons = {
        spec.key: spec for spec in c.controller_button_specs
        if spec.key.startswith("smart_base_movement_timer_")
    }
    assert set(buttons) == {f"smart_base_movement_timer_{minutes}" for minutes in timers}
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        for minutes in timers:
            button = buttons[f"smart_base_movement_timer_{minutes}"]
            assert button.name == f"Set motor timer to {minutes} minutes"
            assert button.hold is None
            await button.press_fn(c)
    expected = ["6e02010071"] + [
        value for command in timers.values() for value in (command, "6e01006edd")
    ]
    assert [packet.hex() for packet in frames(client)] == expected


async def test_capability_gated_alarm_and_aroma_frames():
    c, client = controller(product="P1RM")
    now = datetime(2026, 12, 5, 7, 0, tzinfo=ZoneInfo("UTC"))
    request = AlarmRequest(enabled=True, hour=7, wake_action="tv", reference_time=now)
    with virtual_clock(), patch("homeassistant.util.dt.now", return_value=now):
        await c.async_on_connect(session_for(c, client))
        with raises_key("smart_base_settings"):
            await c.configure_alarm(request)
        await c._query()
        assert [packet.hex() for packet in frames(client)] == [
            "6e02010071", "6e08010178", "6e0a000179", "6e1a000088",
        ]
        client.write_gatt_char.reset_mock()
        report(c, client, "6e09010078")
        await c.configure_alarm(request)
        report(c, client, "6e07010177")
        assert c.protocol_diagnostics["alarm_acknowledgement"] == "set"
        report(c, client, "6e1a000189")
        await c.set_aroma((1, 1, 2))
    assert [packet.hex() for packet in frames(client)] == [
        "6e05a00013", "6e060558d1", "6e1b00018a", "6e1c00018b", "6e1d00028d",
    ]


def test_reports_apply_header_priority_and_consume_an_entire_buffer():
    parser = ReportBuffer()
    assert parser.feed(bytes.fromhex("6e0e00037f6e09010078")) == bytes.fromhex("6e09010078")
    assert parser.feed(b"") is None
    assert parser.feed(bytes.fromhex("6e9000000000fe6e0e00037f")) is None
    assert parser.feed(bytes.fromhex("06e0e00037f0")) == bytes.fromhex("6e0e00037f")


@pytest.fixture
async def runtime(hass, mock_coordinator_connected, mock_bleak_client):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Smart Base",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:39",
            CONF_NAME: "Smart Base",
            const.CONF_BED_TYPE: "smart_base",
            const.CONF_PRODUCT_TYPE: p.PRODUCT,
            const.CONF_MOTOR_COUNT: 2,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    mock_bleak_client.services = [service()]
    mock_bleak_client.start_notify = AsyncMock()
    mock_bleak_client.write_gatt_char = AsyncMock()
    await coordinator.async_prime_offline_controller()
    try:
        with virtual_clock():
            assert await coordinator.async_connect()
        yield coordinator, mock_bleak_client
    finally:
        await coordinator.async_shutdown()


async def test_native_entities_are_gated_and_commands_use_real_scheduler(hass, runtime):
    coordinator, client = runtime
    c = coordinator.controller
    assert isinstance(c, SmartBaseController)
    assert not _light_entities_for(hass, coordinator)
    assert not any(
        e.entity_description.key == "controller_number_smart_base_lamp_seconds"
        for e in _number_entities_for(hass, coordinator)
    )
    report(c, client, "6e0e00037f")
    assert len(_light_entities_for(hass, coordinator)) == 1
    numbers = [
        e
        for e in _number_entities_for(hass, coordinator)
        if e.entity_description.key == "controller_number_smart_base_lamp_seconds"
    ]
    assert len(numbers) == 1
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await numbers[0].async_set_native_value(0)
    assert frames(client) == [bytes.fromhex("6e0bffff77")]
    buttons = {
        e._spec.key: e for e in _button_entities_for(hass, coordinator) if hasattr(e, "_spec")
    }
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await buttons["smart_base_light_toggle"].async_press()
    assert frames(client) == [bytes.fromhex("6e01003cab"), bytes.fromhex("6e01006edd")]


def test_explicit_app_is_not_replaced_by_shared_receiver_recommendations():
    from custom_components.adjustable_bed.profile_recommendations import recommend_profile

    info = packet_info("200IV2", "200IV2", (p.SERVICE,))
    assert (
        recommend_profile(
            {const.CONF_BED_TYPE: "smart_base", const.CONF_PRODUCT_TYPE: p.PRODUCT}, info, {}
        )
        is None
    )


async def test_inflight_write_settles_before_stop(runtime):
    coordinator, client = runtime
    c = coordinator.controller
    assert isinstance(c, SmartBaseController)
    began, finish = asyncio.Event(), asyncio.Event()
    client.write_gatt_char.reset_mock()

    async def write(_char, data, **kwargs):
        if data == bytes.fromhex("6e01002493"):
            began.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    movement = asyncio.create_task(
        coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.motor_control_specs[0].open_fn(ctrl)
        )
    )
    await asyncio.wait_for(began.wait(), 2)
    stop = asyncio.create_task(coordinator.async_stop_command())
    await asyncio.sleep(0)
    assert not stop.done()
    finish.set()
    await asyncio.gather(movement, stop)
    assert [frame.hex() for frame in frames(client)] == [
        "6e01002493", "6e01006edd", "6e010047b6", "6e01006edd"
    ]


async def test_pair_child_ownership_and_selected_side_settings(hass):
    from custom_components.adjustable_bed.pairing import build_pair_entry_data, effective_child_data
    from tests.test_shared_action_hardening import beds

    left = {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
        CONF_NAME: "Left",
        const.CONF_BED_TYPE: "smart_base",
        const.CONF_PRODUCT_TYPE: p.PRODUCT,
    }
    right = {
        CONF_ADDRESS: "AA:BB:CC:DD:EE:02",
        CONF_NAME: "Right",
        const.CONF_BED_TYPE: "comfort_bed",
        const.CONF_PRODUCT_TYPE: "86",
    }
    paired = build_pair_entry_data(left, right, name="Pair")
    assert (
        effective_child_data(paired, "left", {const.CONF_PRODUCT_TYPE: "86"})[
            const.CONF_PRODUCT_TYPE
        ]
        == p.PRODUCT
    )
    assert effective_child_data(paired, "right")[const.CONF_PRODUCT_TYPE] == "86"
    async with beds(hass, topology="concurrent") as made:
        assert made.pair is not None
        with virtual_clock():
            for bed in made.items:
                hass.config_entries.async_update_entry(
                    bed.entry, data={**bed.entry.data, const.CONF_PRODUCT_TYPE: p.PRODUCT}
                )
                client = bed.client
                client.services = [service()]
                client.start_notify = AsyncMock()
                client.write_gatt_char = AsyncMock()
                c = SmartBaseController(bed)
                bed._controller = c
                await c.async_on_connect(session_for(c, client))
                report(c, client, "6e0e00037f")
                client.write_gatt_char.reset_mock()
            await made.pair.async_execute_controller_command(
                lambda ctrl: ctrl.set_light_color((1, 2, 3)), side="right"
            )
        assert frames(made.items[0].client) == []
        assert frames(made.items[1].client) == [bytes.fromhex("6e0cff017a6e0d020380")]


async def test_profile_motion_and_release_offsets():
    c, client = controller()
    with virtual_clock() as clock:
        await c.async_on_connect(session_for(c, client))
        began = clock.now
        written = []

        async def write(_char, packet, **_kwargs):
            written.append((round((clock.now - began) * 1000), packet.hex()))

        client.write_gatt_char.side_effect = write
        await c.motor_control_specs[1].close_fn(c)
    assert written == [
        (150, "6e01002796"),
        (300, "6e01002796"),
        (450, "6e01002796"),
        (500, "6e01006edd"),
    ]


async def test_gatt_property_policy_and_cancelled_settings_do_not_change_preferences():
    c, client = controller()
    client.services[0].characteristics[0].properties.append("write-without-response")
    with virtual_clock():
        await c.async_on_connect(session_for(c, client))
        assert client.write_gatt_char.await_args.kwargs["response"] is False
        report(c, client, "6e0e00037f")
        client.write_gatt_char.reset_mock()
        c._coordinator.cancel_command.set()
        await c._set_seconds(12)
    client.write_gatt_char.assert_not_awaited()
    assert c.persisted_app_state == {"lamp_seconds": None}
