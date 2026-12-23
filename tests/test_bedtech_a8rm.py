"""Offline admission and wire behavior for the fixed Bedtech and Easy Rest A8RM panels."""

import asyncio
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from threading import get_ident
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
import voluptuous as vol
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import catalog_json, const
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat.smart_base import SmartBaseController
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.config_flow import _confident_auto_detect
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import smart_base as app
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_atlas_lift import client_on, frames, packet_info, session_for
from tests.test_config_flow import _advance_progress, _patch_gate
from tests.test_richmat_family_flow import ADDRESS, setup_flow
from tests.test_smart_base import SPEAKER_OPERANDS, SPEAKER_PANELS, report, service

BED_TYPE = const.BED_TYPE_BEDTECH_BED_CONTROL
UNPROVEN_NAMES = ("bluez_rssi_only", "shortened_name")


@pytest.fixture(params=[app.BEDTECH, app.EASY_REST], ids=lambda profile: profile.key)
def verified_app(request):
    return request.param


def entry_profile(verified_app):
    return {const.CONF_BED_TYPE: verified_app.key, const.CONF_PRODUCT_TYPE: verified_app.product}


def retry_step(verified_app):
    return "retry_bedtech_receiver" if verified_app is app.BEDTECH else "retry_richmat_easy_rest_receiver"


def advertisement(*, local_name=None, address=ADDRESS, age=0, raw=True, verified_app=app.BEDTECH):
    if local_name is None:
        local_name = verified_app.receiver_name
    info = packet_info(verified_app.receiver_name, local_name, (app.SERVICE,))
    info.address = address
    info.time = advertisement_time_marker() - age
    if raw:
        info.raw = bytes((len(local_name) + 1, 9)) + local_name.encode()
    else:
        info.advertisement.platform_data = ()
    return info


def unproven_name(kind, verified_app=app.BEDTECH):
    info = advertisement(verified_app=verified_app)
    if kind == "bluez_rssi_only":
        # Bleak's callback includes cached Device1 properties on RSSI updates.
        info.raw = None
        info.advertisement.platform_data = (
            "/org/bluez/hci0/dev_" + ADDRESS.replace(":", "_"),
            {"Address": ADDRESS, "Name": verified_app.receiver_name, "RSSI": -53},
        )
    else:
        assert kind == "shortened_name"
        name = verified_app.receiver_name.encode()
        info.raw = bytes((len(name) + 1, 8)) + name
    return info


def make_client(*services, address=ADDRESS):
    client = client_on(*(services or (service(),)))
    client.address = address

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def make_controller(hass, client, verified_app, product=None):
    coordinator = MagicMock(
        hass=hass, client=client, cancel_command=asyncio.Event(), position_started_at=None, motor_pulse_count=3
    )
    coordinator.entry.data = entry_profile(verified_app)
    if product is not None:
        coordinator.entry.data[const.CONF_PRODUCT_TYPE] = product
    controller = SmartBaseController(coordinator, app=verified_app)
    session = session_for(controller, client)
    session.address, session.hass = ADDRESS, hass
    return controller, session


def receiver_service(key):
    route = codec.TRANSPORTS[key]
    gatt = service()
    gatt.uuid = route.service_uuid
    gatt.characteristics[0].uuid = route.write_uuid
    gatt.characteristics[1].uuid = route.notify_uuid
    return gatt


@pytest.mark.parametrize("transport", ["w2", "n1", "w4"])
async def test_alternate_app_transport_and_original_link_release(hass, verified_app, transport):
    selected = receiver_service(transport)
    # The service returned earliest by Bleak does not necessarily win.
    services = (receiver_service("w4"), selected) if transport != "w4" else (selected,)
    client = make_client(*services)
    controller, session = make_controller(hass, client, verified_app)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(verified_app=verified_app)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        await controller.preset_flat()
    expected = ("31", "6e") if transport == "n1" else ("6e02010071", "6e010031a0", "6e01006edd")
    assert frames(client) == [bytes.fromhex(value) for value in expected]
    assert client.start_notify.await_args.args[0] is selected.characteristics[1]
    assert all(call.args[0] is selected.characteristics[0] for call in client.write_gatt_char.await_args_list)


async def test_third_service_fallback_uses_last_characteristic_roles(hass, verified_app):
    first, second, fallback, unrelated = (service() for _ in range(4))
    for index, gatt in enumerate((first, second, fallback, unrelated), 1):
        gatt.uuid = f"0000180{index}-0000-1000-8000-00805f9b34fb"
    fallback.characteristics.extend(service().characteristics)
    client = make_client(first, second, fallback, unrelated)
    controller, session = make_controller(hass, client, verified_app)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info",
              return_value=advertisement(verified_app=verified_app)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        await controller.preset_flat()
    assert client.start_notify.await_args.args[0] is fallback.characteristics[3]
    assert [packet.hex() for packet in frames(client)] == ["31", "6e"]
    assert all(call.args[0] is fallback.characteristics[2] for call in client.write_gatt_char.await_args_list)


@pytest.mark.parametrize(
    ("product", "name", "slots", "motor_packet"),
    [("A0RM", "400I0001", 3, "3f"), ("A1RM", "800I0001", 2, "41")],
)
async def test_named_layout_motor_and_save(hass, verified_app, product, name, slots, motor_packet):
    client = make_client(receiver_service("n1"))
    controller, session = make_controller(hass, client, verified_app, product)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(local_name=name, verified_app=verified_app)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        assert controller.memory_slot_count == slots
        assert controller.supports_preset_anti_snore is (product == "A0RM")
        await controller.motor_control_specs[-1].open_fn(controller)
        await controller.preset_memory(slots)
        await controller.program_memory(slots)
    assert [packet.hex() for packet in frames(client)] == [
        motor_packet, motor_packet, motor_packet, "6e", f"{0x2D + slots:02x}", "6e",
        f"{0x2A + slots:02x}", "6e",
    ]


async def test_bedtech_reset_requires_confirmation_and_aroma_requires_report(hass):
    client = make_client(receiver_service("w2"))
    controller, session = make_controller(hass, client, app.BEDTECH, "MLRM")
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(local_name="MLRM1234")),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        reset = next(spec for spec in controller.controller_button_specs if spec.key == "smart_base_reset")
        assert reset.requires_confirmation and reset.enforce_confirmation and reset.hold is None
        await reset.press_fn(controller)
        with raises_key("smart_base_settings"):
            await controller.set_aroma((1, 60, 12))
        report(controller, client, "6e1a000189")
        await controller.set_aroma((1, 60, 12))
    assert [packet.hex() for packet in frames(client)] == [
        "6e02010071", "6e010062d1", "6e01006edd", "6e1a000088", "6e1b00018a", "6e1c003cc6", "6e1d000c97",
    ]


@pytest.mark.parametrize("product", ["APRM", "AQRM", "C2RM", "C9RM"])
async def test_bedtech_press_style_sends_both_catalog_operands(hass, product):
    client = make_client()
    controller, session = make_controller(hass, client, app.BEDTECH, product)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(local_name=product)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        (spec,) = controller.controller_select_specs
        assert spec.options == ("release", "hold")
        await spec.select_fn(controller, "hold")
        await spec.select_fn(controller, "release")
    assert [packet.hex() for packet in frames(client)] == [
        "6e02010071", "6e01002291", "6e01006edd", "6e01002190", "6e01006edd",
    ]


@pytest.mark.parametrize(
    ("reference", "dispatch", "hour"),
    [
        (datetime(2026, 12, 5, 6, 59, 59), datetime(2026, 12, 5, 7, 0, 1), 7),
        (datetime(2026, 3, 29, 1, 59, 59), datetime(2026, 3, 29, 1, 59, 59), 3),
    ],
)
async def test_bedtech_alarm_keeps_the_requested_occurrence(hass, reference, dispatch, hour):
    oslo = ZoneInfo("Europe/Oslo")
    alarm = AlarmRequest(
        enabled=True, hour=hour, wake_action="tv", reference_time=reference.replace(tzinfo=oslo),
    )
    client = make_client()
    controller, session = make_controller(hass, client, app.BEDTECH, "P1RM")
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(local_name="P1RM")),
        patch("homeassistant.util.dt.now", return_value=dispatch.replace(tzinfo=oslo)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        report(controller, client, "6e09010078")
        await controller.configure_alarm(alarm)
    assert [packet.hex() for packet in frames(client)] == [
        "6e02010071", "6e05010074", "6e060058cc",
    ]


def test_easy_rest_offers_every_layout_with_bed_controls():
    from custom_components.adjustable_bed.profiles.smart_base_layouts import (
        EASY_REST_SETTINGS_LAYOUTS,
    )

    # All 558 app layouts but A0RM, A1RM and A8RM (Bedtech's catalog), the two
    # desks, the factory screens and the five panels that only pick another panel.
    assert len(EASY_REST_SETTINGS_LAYOUTS) == 545
    assert not {"FWRM", "WFRM", "RMCS", "TEST", "QRRM", "ZRS0"} & EASY_REST_SETTINGS_LAYOUTS.keys()
    assert len([row for row in EASY_REST_SETTINGS_LAYOUTS.values() if row.alarm_actions]) == 134
    assert set(app.layout_choices(app.EASY_REST)) == {*EASY_REST_SETTINGS_LAYOUTS, "A0RM", "A1RM", "a8rm"}


async def press_layout_control(hass, verified_app, product, route, key, *, select=None, timed=False):
    client = make_client(receiver_service(route))
    controller, session = make_controller(hass, client, verified_app, product)
    written_at = []
    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: written_at.append(
        asyncio.get_running_loop().time()
    )
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(local_name=product, verified_app=verified_app)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        if select is not None:
            (choice,) = controller.controller_select_specs
            await choice.select_fn(controller, select)
        started = asyncio.get_running_loop().time()
        first_write = len(written_at)
        if re.fullmatch(r"motor_\d_(up|down)", key):
            index, direction = key.removeprefix("motor_").rsplit("_", 1)
            (spec,) = (spec for spec in controller.motor_control_specs if spec.key == f"motor_{index}")
            await (spec.open_fn if direction == "up" else spec.close_fn)(controller)
        elif key.startswith("massage_timer_"):
            await controller.set_massage_timer(int(key.removeprefix("massage_timer_")))
        elif key == "flat":
            await controller.preset_flat()
        elif key.startswith("memory_"):
            await controller.preset_memory(int(key.removeprefix("memory_")))
        else:
            (spec,) = (spec for spec in controller.controller_button_specs if spec.key == f"smart_base_{key}")
            await spec.press_fn(controller)
    written = [packet.hex() for packet in frames(client)]
    # Virtual seconds from the press to the first frame it wrote.
    return (written, written_at[first_write] - started) if timed else written


# Bedtech 2.2.11 report/control-matrix.tsv rows the first catalog left out.
@pytest.mark.parametrize(("product", "key", "framed", "raw"), [
    ("AURM", "movement_timer_15", "6e010076e5", "76"),
    ("AURM", "movement_timer_30", "6e010090ff", "90"),
    ("E5RM", "movement_timer_15", "6e010076e5", "76"),
    ("ILRM", "movement_timer_30", "6e010090ff", "90"),
    ("B1RM", "massage_intensity_1", "6e010067d6", "67"),
    ("B1RM", "massage_intensity_3", "6e010068d7", "68"),
    ("R2RM", "massage_intensity_1", "6e010067d6", "4c"),
    ("R2RM", "massage_intensity_3", "6e010068d7", "4e"),
    ("B8RM", "massage_wave", "6e01004bba", "4b"),
    ("OURM", "massage_off", "6e010047b6", "47"),
    ("OWRM", "massage_off", "6e010047b6", "47"),
    ("UYRM", "aroma_mode", "6e01003baa", "3b"),
    ("VYRM", "aroma_mode", "6e01003baa", "3b"),
    # Buttons sharing a framed key keep their own raw key.
    ("A3RM", "massage_on", "6e01005fce", "4c"),
    ("A3RM", "massage_timer_10", "6e01005fce", "5f"),
    ("BERM", "massage_off", "6e01005fce", "47"),
    ("BERM", "massage_timer_10", "6e01005fce", "5f"),
    ("MMRM", "massage_off", "6e01005fce", "49"),
    ("MMRM", "massage_timer_10", "6e01005fce", "5f"),
    ("ONRM", "position_1", "6e010031a0", "31"),
    ("ONRM", "flat", "6e010031a0", "38"),
    ("R2RM", "massage_intensity_2", "6e01004dbc", "4d"),
])
async def test_bedtech_layout_controls_reach_both_transports(hass, product, key, framed, raw):
    assert await press_layout_control(hass, app.BEDTECH, product, "w1", key) == [
        "6e02010071", framed, "6e01006edd",
    ]
    assert await press_layout_control(hass, app.BEDTECH, product, "n1", key) == [raw, "6e"]


# The bed speaker's keys: Bedtech control-matrix.tsv and Easy Rest layout-catalog.json
# rows (once on touch; the music-lock tap is the D9 short of the lock key).
def app_layouts(verified_app):
    from custom_components.adjustable_bed.profiles.smart_base_layouts import (
        EASY_REST_SETTINGS_LAYOUTS,
        LAYOUTS,
    )

    return LAYOUTS if verified_app is app.BEDTECH else EASY_REST_SETTINGS_LAYOUTS


@pytest.mark.parametrize("product", sorted(SPEAKER_PANELS))
def test_each_panel_offers_exactly_its_speaker_keys(verified_app, product):
    catalog = app_layouts(verified_app)[product].bindings
    assert {key for key in catalog if key.startswith("audio_")} == SPEAKER_PANELS[product]


@pytest.mark.parametrize(
    ("product", "key"),
    # The music lock key's tap is not offered.
    [(product, key) for product, keys in SPEAKER_PANELS.items() for key in sorted(keys - {"audio_lock"})],
)
async def test_speaker_keys_reach_both_transports(hass, verified_app, product, key):
    operand = SPEAKER_OPERANDS[key]
    framed = bytes((0x6E, 0x01, 0x00, operand, (0x6F + operand) & 0xFF)).hex()
    assert await press_layout_control(hass, verified_app, product, "w1", key) == [
        "6e02010071", framed, "6e01006edd",
    ]
    assert await press_layout_control(hass, verified_app, product, "n1", key) == [f"{operand:02x}", "6e"]


# Easy Rest 1.1.1 report/layout-catalog.json writes, across the panel shapes.
@pytest.mark.parametrize(("product", "key", "framed", "raw"), [
    ("AERM", "raise_head_and_foot", "6e01002392", "23"),
    ("YQRM", "raise_head_and_foot", "6e01002392", "23"),
    ("FDRM", "raise_head", "6e01003dac", "3d"),
    ("YPRM", "raise_head", "6e01003dac", "3d"),
    ("D7RM", "massage_wave", "6e010039a8", "39"),
    ("ZIRM", "massage_wave", "6e010039a8", "39"),
    ("6BRM", "motor_1_2_up", "6e01002998", "38"),
    ("A3RM", "massage_on", "6e01005fce", "4c"),
    ("B1RM", "massage_intensity_3", "6e010068d7", "68"),
    ("GVRM", "massage_head_off", "6e010035a4", "35"),
    ("ONRM", "position_1", "6e010031a0", "31"),
    ("U3RM", "motor_5_up", "6e010071e0", "71"),
    ("UYRM", "aroma_mode", "6e01003baa", "3b"),
])
async def test_easy_rest_layout_controls_reach_both_transports(hass, product, key, framed, raw):
    written = await press_layout_control(hass, app.EASY_REST, product, "w1", key)
    assert written[0] == "6e02010071" and framed in written
    assert raw in await press_layout_control(hass, app.EASY_REST, product, "n1", key)


@pytest.mark.parametrize(("product", "key", "framed"), [
    ("O0RM", "massage_off", "6e010047b6"),  # The wave key's long press.
    ("CZRM", "light_off", "6e010075e4"),  # The light key's long press, with no LED report.
])
async def test_easy_rest_long_presses_wait_for_the_app_threshold(hass, product, key, framed):
    written, elapsed = await press_layout_control(hass, app.EASY_REST, product, "w1", key, timed=True)
    assert written == ["6e02010071", framed, "6e01006edd"]
    assert elapsed >= 3


@pytest.mark.parametrize("verified_app", [app.BEDTECH, app.EASY_REST], ids=lambda profile: profile.key)
async def test_gvrm_foot_choice_silences_only_its_zoned_keys(hass, verified_app):
    assert await press_layout_control(hass, verified_app, "GVRM", "n1", "flat", select="foot") == [
        "45", "45", "45", "6e",
    ]
    assert await press_layout_control(hass, verified_app, "GVRM", "n1", "motor_1_up", select="foot") == []


@pytest.mark.parametrize("verified_app", [app.BEDTECH, app.EASY_REST], ids=lambda profile: profile.key)
@pytest.mark.parametrize(("route", "presets"), [("w1", False), ("n1", True)])
async def test_gvrm_presets_exist_only_on_the_raw_transport(hass, verified_app, route, presets):
    client = make_client(receiver_service(route))
    controller, session = make_controller(hass, client, verified_app, "GVRM")
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(local_name="GVRM", verified_app=verified_app)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
    assert controller.supports_preset_flat is controller.supports_preset_tv is presets
    assert controller.memory_slot_count == 0


@pytest.mark.parametrize("verified_app", [app.BEDTECH, app.EASY_REST], ids=lambda profile: profile.key)
@pytest.mark.parametrize(("name", "product", "admitted"), [
    ("ZRS1", "D7RM", True), ("ZRS3", "APRM", True), ("ZRS3", "AQRM", True), ("ZRS1", "APRM", False),
])
def test_panel_picker_receivers_admit_their_child_panels(verified_app, name, product, admitted):
    assert app.receiver_matches(f"{name}0001".encode(), verified_app, product) is admitted


async def test_easy_rest_alarm_shortcut_writes_both_frames_without_probe_or_release(hass):
    now = datetime(2026, 12, 5, 7, tzinfo=ZoneInfo("Europe/Oslo"))
    alarm = AlarmRequest(enabled=True, wake_action="zero_g", reference_time=now, time_provided=False)
    client = make_client()
    controller, session = make_controller(hass, client, app.EASY_REST, "BCRM")
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info",
              return_value=advertisement(local_name="BCRM", verified_app=app.EASY_REST)),
        patch("homeassistant.util.dt.now", return_value=now),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        await controller.check_alarm(alarm)
        await controller.configure_alarm(alarm)
        report(controller, client, "6e07010177")
        assert controller.protocol_diagnostics["alarm_acknowledgement"] == "set"
        await controller._cancel_alarm()
        report(controller, client, "6e07010278")
        assert controller.protocol_diagnostics["alarm_acknowledgement"] == "cancelled"
    assert [packet.hex() for packet in frames(client)] == [
        "6e02010071", "6e05a00013", "6e060545be", "6e05000073", "6e06000074",
    ]


@pytest.mark.parametrize("minute", (0, 59), ids=("exactly-24-hours", "over-24-hours"))
async def test_easy_rest_alarm_uses_elapsed_hours_when_clocks_turn_back(hass, minute):
    now = datetime(2026, 10, 25, tzinfo=ZoneInfo("Europe/Oslo"))
    alarm = AlarmRequest(
        enabled=True, hour=23, minute=minute, wake_action="zero_g", reference_time=now,
    )
    client = make_client()
    controller, session = make_controller(hass, client, app.EASY_REST, "BCRM")
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info",
              return_value=advertisement(local_name="BCRM", verified_app=app.EASY_REST)),
        patch("homeassistant.util.dt.now", return_value=now),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        if minute == 59:
            assert alarm.minutes_until() == 1499
            with raises_key("richmat_easy_rest_alarm_countdown"):
                await controller.check_alarm(alarm)
            with raises_key("richmat_easy_rest_alarm_countdown"):
                await controller.configure_alarm(alarm)
            assert [packet.hex() for packet in frames(client)] == ["6e02010071"]
        else:
            await controller.check_alarm(alarm)
            await controller.configure_alarm(alarm)
            assert [packet.hex() for packet in frames(client)] == [
                "6e02010071", "6e05a00013", "6e060545be",
            ]


async def test_easy_rest_settings_alarm_requires_valid_reply_and_a_layout_choice(hass):
    now = datetime(2026, 12, 5, 7, tzinfo=ZoneInfo("Europe/Oslo"))
    alarm = AlarmRequest(
        enabled=True, wake_action="zero_g", massage=True, massage_zone="head",
        hour=8, reference_time=now,
    )
    client = make_client()
    controller, session = make_controller(hass, client, app.EASY_REST, "A9RM")
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info",
              return_value=advertisement(local_name="A9RM", verified_app=app.EASY_REST)),
        patch("homeassistant.util.dt.now", return_value=now),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        assert not controller.controller_button_available("smart_base_cancel_alarm")
        assert controller.alarm_capability is not None
        assert controller.alarm_capability.requires_wake_action
        report(controller, client, "6e09010079")
        with raises_key("smart_base_settings"):
            await controller.check_alarm(alarm)

        async def respond(_characteristic, data, **_kwargs):
            if data == bytes.fromhex("6e08010178"):
                report(controller, client, "6e0901")
                report(controller, client, "0078")

        client.write_gatt_char.side_effect = respond
        await controller.check_alarm(alarm)
        await controller.configure_alarm(alarm)
        with raises_key("smart_base_settings"):
            controller.validate_alarm(AlarmRequest(enabled=True, wake_action="wake_mode_1", reference_time=now))
        with raises_key("smart_base_settings"):
            controller.validate_alarm(AlarmRequest(enabled=True, sound="alarm", reference_time=now))

    assert [packet.hex() for packet in frames(client)] == [
        "6e02010071", "6e08010178", "6e08010178", "6e053c00af", "6e06007cf0",
    ]


@pytest.mark.parametrize(("layout", "off"), [("D1RM", "6e01005ecd"), ("D9RM", "6e01008bfa")])
async def test_easy_rest_slider_writes_only_its_four_framed_values(hass, layout, off):
    client = make_client(receiver_service("n1"))
    controller, session = make_controller(hass, client, app.EASY_REST, layout)
    controller.restore_persisted_app_state({"fan_hours": 3})
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info",
              return_value=advertisement(local_name=layout, verified_app=app.EASY_REST)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        assert frames(client) == []
        assert controller.alarm_capability is None
        (timer,) = controller.controller_select_specs
        assert timer.options == ("0", "2", "3", "5")
        with raises_key("option_unavailable"):
            await timer.select_fn(controller, "4")
        for option in timer.options:
            await timer.select_fn(controller, option)
    assert [packet.hex() for packet in frames(client)] == [
        off, "6e01005fce", "6e010063d2", "6e010061d0",
    ]
    assert controller.persisted_app_state["fan_hours"] == 5


@pytest.mark.parametrize(
    ("product", "wake_action", "massage"),
    [("P1RM", "tv", False), ("OTRM", "none", True)],
)
async def test_bedtech_buzzer_rejects_other_wake_effects_before_writing(hass, product, wake_action, massage):
    client = make_client()
    controller, session = make_controller(hass, client, app.BEDTECH, product)
    now = datetime(2026, 12, 5, 6, 59, tzinfo=ZoneInfo("Europe/Oslo"))
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(local_name=product)),
        patch("homeassistant.util.dt.now", return_value=now),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        report(controller, client, "6e09010078")
        with raises_key("smart_base_buzzer_combination"):
            controller.validate_alarm(AlarmRequest(
                enabled=True, hour=7, wake_action=wake_action, massage=massage,
                sound="alarm", reference_time=now,
            ))
        assert [packet.hex() for packet in frames(client)] == ["6e02010071"]
        buzzer = AlarmRequest(enabled=True, hour=7, sound="alarm", reference_time=now)
        controller.validate_alarm(buzzer)
        await controller.configure_alarm(buzzer)
    assert [packet.hex() for packet in frames(client)] == [
        "6e02010071", "6e05010074", "6e060080f4",
    ]


async def test_bedtech_picker_loads_a_cold_catalog_off_the_event_loop(hass):
    module_name = "custom_components.adjustable_bed.profiles.smart_base_layouts"
    previous_module = sys.modules.pop(module_name, None)
    loader = catalog_json.load
    loop_thread = get_ident()
    loader_threads = []

    def record_thread(directory, name):
        if name == "smart_base_bedtech":
            loader_threads.append(get_ident())
        return loader(directory, name)

    try:
        with patch.object(catalog_json, "load", side_effect=record_thread):
            form = await setup_flow(hass).async_step_richmat_family({"choice": app.BEDTECH.key})
        assert form["step_id"] == "profile_questions"
        assert len(loader_threads) == 1
        assert loader_threads[0] != loop_thread
    finally:
        if previous_module is not None:
            sys.modules[module_name] = previous_module
        else:
            sys.modules.pop(module_name, None)


async def test_easy_rest_a0rm_setup_keeps_selected_layout_and_numeric_axes(hass):
    flow = setup_flow(hass)
    flow._verification_possible = lambda: False
    client = make_client(receiver_service("n1"))
    gate = _patch_gate("hci0", -55)
    gate._result[1].address = ADDRESS
    info = advertisement(local_name="400I1234", verified_app=app.EASY_REST)
    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
    ):
        form = await flow.async_step_richmat_family({"choice": app.EASY_REST.key})
        assert form["step_id"] == "profile_questions"
        progress = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: "A0RM"})
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        await flow.async_step_verify_connection()
        result = await flow.async_step_verify_connection({"action": "finish"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][const.CONF_PRODUCT_TYPE] == "A0RM"
    assert result["data"][const.CONF_MOTOR_COUNT] == 3
    assert result["data"][const.CONF_HAS_MASSAGE] is True


@pytest.mark.parametrize("name", ["200IV2", "200iv2", "FC200", "200IV2-extra", "Other"])
def test_discovery_offers_only_the_exact_packet_as_an_alternative(name):
    info = advertisement(local_name=name)
    result = detect_bed_type_detailed(info)
    assert result.bed_type != BED_TYPE
    assert (BED_TYPE in (result.ambiguous_types or ())) == (name == "200IV2")
    assert _confident_auto_detect(result) != BED_TYPE
    if name == "200IV2":
        assert recommend_profile({const.CONF_BED_TYPE: const.BED_TYPE_SMART_BASE}, info, {}) is None
    result = detect_bed_type_detailed(advertisement(raw=False))
    assert BED_TYPE not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize("kind", [*UNPROVEN_NAMES, "stale_complete_name"])
def test_discovery_preserves_smart_base_fallback_without_offering_bedtech(kind):
    info = advertisement(age=120) if kind == "stale_complete_name" else unproven_name(kind)
    result = detect_bed_type_detailed(info)
    choices = {result.bed_type, *(result.ambiguous_types or ())}
    assert const.BED_TYPE_SMART_BASE in choices
    assert BED_TYPE not in choices


@pytest.mark.parametrize("name", ["A8RM", "a8rm", "A8RM-extra", "200IV2", "200I", "FC200", "208A14", ""])
def test_easy_rest_discovery_offers_only_the_complete_exact_name(name):
    info = advertisement(local_name=name, verified_app=app.EASY_REST)
    result = detect_bed_type_detailed(info)
    options = {result.bed_type, *(result.ambiguous_types or ())}
    assert (app.EASY_REST.key in options) == (name == "A8RM")
    assert _confident_auto_detect(result) != app.EASY_REST.key
    recommendation = recommend_profile({const.CONF_BED_TYPE: const.BED_TYPE_SMART_BASE}, info, {})
    if recommendation is not None:
        assert app.EASY_REST.key not in recommendation.choices
        assert recommendation.suggested != app.EASY_REST.key


@pytest.mark.parametrize("kind", [*UNPROVEN_NAMES, "stale_complete_name", "cached_name"])
def test_easy_rest_discovery_rejects_unproven_packet_names(kind):
    if kind in UNPROVEN_NAMES:
        info = unproven_name(kind, app.EASY_REST)
    else:
        info = advertisement(verified_app=app.EASY_REST, age=120 if kind == "stale_complete_name" else 0,
                             raw=kind != "cached_name")
    result = detect_bed_type_detailed(info)
    assert app.EASY_REST.key not in {result.bed_type, *(result.ambiguous_types or ())}


@pytest.mark.parametrize("defect", [
    "wrong_name", "other_app_name", "cached_name", "old", "wrong_address", "newer_conflict", *UNPROVEN_NAMES,
])
async def test_runtime_requires_current_packet_local_identity(hass, defect, verified_app):
    client = make_client()
    controller, session = make_controller(hass, client, verified_app)
    kwargs = {
        "wrong_name": {"local_name": verified_app.receiver_name + "x"},
        "other_app_name": {
            "local_name": app.EASY_REST.receiver_name
            if verified_app is app.BEDTECH else app.BEDTECH.receiver_name
        },
        "cached_name": {"raw": False},
        "old": {"age": 100},
        "wrong_address": {"address": "AA:BB:CC:DD:EE:FF"},
        "newer_conflict": {"age": 1},
    }.get(defect, {})
    info = unproven_name(defect, verified_app) if defect in UNPROVEN_NAMES else advertisement(verified_app=verified_app, **kwargs)
    secondary = advertisement(local_name="Other", verified_app=verified_app) if defect == "newer_conflict" else None
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", side_effect=[info, secondary]),
        raises_key(verified_app.receiver_error),
    ):
        await controller.async_on_connect(session)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "defect", ["wrong_service", "two_w1", "wrong_client", "duplicate_tx", "duplicate_rx", "write", "notify"],
)
async def test_runtime_fails_before_subscribing_to_ambiguous_roles(hass, defect, verified_app):
    gatt = service()
    tx, rx = gatt.characteristics
    if defect == "wrong_service":
        gatt.uuid = const.NORDIC_UART_SERVICE_UUID
    elif defect == "duplicate_tx":
        gatt.characteristics.append(MagicMock(uuid=tx.uuid, properties=["read"]))
    elif defect == "duplicate_rx":
        gatt.characteristics.append(MagicMock(uuid=rx.uuid, properties=["indicate"]))
    elif defect == "write":
        tx.properties = ["write-without-response"]
    elif defect == "notify":
        rx.properties = ["indicate"]
    client = make_client(gatt, *([service()] if defect == "two_w1" else []))
    if defect == "wrong_client":
        client.address = "AA:BB:CC:DD:EE:FF"
    controller, session = make_controller(hass, client, verified_app)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(verified_app=verified_app)),
        raises_key(verified_app.receiver_error if defect == "wrong_client" else verified_app.gatt_error),
    ):
        await controller.async_on_connect(session)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_panel_timings_and_qualified_settings(hass, verified_app):
    client = make_client()
    controller, session = make_controller(hass, client, verified_app)
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(verified_app=verified_app)),
        virtual_clock() as clock,
    ):
        writes = []

        async def write(char, packet, *, response):
            assert char is client.services[0].characteristics[0] and response is True
            writes.append((round(clock.elapsed * 1000), packet.hex()))

        client.write_gatt_char.side_effect = write
        await controller.async_on_connect(session)
        assert client.start_notify.await_args.args[0] is client.services[0].characteristics[1]
        assert writes == [(300, "6e02010071")]
        clock.begin_phase()
        writes.clear()
        await controller.motor_control_specs[0].open_fn(controller)
        await controller.preset_flat()
        await controller.preset_zero_g()
        await controller.lights_toggle()
        save = next(spec for spec in controller.controller_button_specs if spec.requires_confirmation)
        await save.press_fn(controller)
        assert writes == [
            (150, "6e01002493"), (300, "6e01002493"), (450, "6e01002493"),
            (500, "6e01006edd"), (500, "6e010031a0"), (650, "6e01006edd"),
            (650, "6e010045b4"), (800, "6e01006edd"), (800, "6e01003cab"), (950, "6e01006edd"),
            (3950, "6e010066d5"), (4100, "6e01006edd"),
        ]
        clock.begin_phase()
        writes.clear()
        await controller._query()
        assert writes == [(0, "6e0a000179"), (500, "6e1a000088")]
        report(controller, client, "6e09010078")
        assert "alarm" not in controller.protocol_diagnostics["settings_flags"]
        assert not controller.controller_button_available("smart_base_cancel_alarm")
        assert all(spec.key != "smart_base_cancel_alarm" for spec in controller.controller_button_specs)
        assert controller.memory_slot_count == 0
        assert controller.alarm_capability is None
        assert not controller.controller_number_specs
        # A coalesced or invalid LED reply never admits controls.
        for invalid_report in ("6e0e00017d6e07010177", "6e0e00037e", "6e0e", "00037f"):
            report(controller, client, invalid_report)
        assert not controller.supports_light_color_control
        with raises_key("smart_base_settings"):
            await controller._cancel_alarm()
        for packet, on in (("6e0e00017d", False), ("6e0e00037f", True)):
            report(controller, client, packet)
            assert any(
                UNDER_BED_LIGHTS_ON(on) in call.args
                for call in controller._coordinator.handle_controller_state_updates.call_args_list
            )
        writes.clear()
        await controller.set_light_color((1, 2, 3))
        (timeout,) = controller.controller_number_specs
        assert timeout.key == "smart_base_lamp_seconds"
        translations = json.loads(
            (Path(__file__).parents[1] / "custom_components/adjustable_bed/translations/en.json").read_text()
        )
        assert translations["entity"]["number"][timeout.translation_key]["name"] == (
            "Light timeout" if verified_app is app.EASY_REST else "Under-bed light timeout"
        )
        await timeout.set_fn(controller, 0)
        await timeout.set_fn(controller, 300)
        assert [wire for _, wire in writes] == ["6e0cff017a6e0d020380", "6e0b000079", "6e0b012ca6"]


@pytest.mark.parametrize("action", ["move", "flat", "save"])
async def test_cancelled_action_settles_and_releases_only_if_attempted(hass, action, verified_app):
    client = make_client()
    controller, session = make_controller(hass, client, verified_app)
    entered = asyncio.Event()
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(verified_app=verified_app)),
        virtual_clock() as clock,
    ):
        await controller.async_on_connect(session)
        clock.begin_phase()
        wire = []

        async def write(_char, packet, **_kwargs):
            wire.append((round(clock.elapsed * 1000), packet.hex()))
            if not entered.is_set():
                entered.set()
                await asyncio.sleep(0.04)

        client.write_gatt_char.side_effect = write
        operation = {
            "move": lambda: controller.motor_control_specs[0].open_fn(controller),
            "flat": controller.preset_flat,
            "save": controller._save_zero_g,
        }[action]
        task = asyncio.create_task(operation())
        if action == "save":
            await asyncio.sleep(2.9)
        else:
            await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert wire == {
        "move": [(150, "6e01002493"), (240, "6e01006edd")],
        "flat": [(0, "6e010031a0"), (190, "6e01006edd")],
        "save": [],
    }[action]


@pytest.mark.parametrize("action", ["move", "save"])
async def test_old_action_and_notification_cannot_reach_replacement_link(hass, action, verified_app):
    client = make_client()
    replacement = make_client()
    controller, session = make_controller(hass, client, verified_app)
    new_session = session_for(controller, replacement)
    new_session.address, new_session.hass = ADDRESS, hass
    with (
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(verified_app=verified_app)),
        virtual_clock(),
    ):
        await controller.async_on_connect(session)
        old_sender, old_receive = client.start_notify.await_args.args
        client.write_gatt_char.reset_mock()
        task = asyncio.create_task(
            controller.motor_control_specs[0].open_fn(controller)
            if action == "move" else controller._save_zero_g()
        )
        await asyncio.sleep(0.2)
        controller._coordinator.client = replacement
        await controller.async_on_connect(new_session)
        old_receive(old_sender, bytearray.fromhex("6e0e00037f"))
        assert not controller.supports_light_color_control
        with pytest.raises(ConnectionError):
            await task
    assert [frame.hex() for frame in frames(replacement)] == ["6e02010071"]
    assert [frame.hex() for frame in frames(client)] == (["6e01002493"] if action == "move" else [])


@pytest.mark.parametrize("live", ["valid", "wrong_gatt", "stale_name", *UNPROVEN_NAMES])
async def test_new_setup_requires_explicit_product_and_successful_verification(hass, live, verified_app):
    flow = setup_flow(hass)
    flow._verification_possible = lambda: False
    gatt = service()
    if live == "wrong_gatt":
        gatt.characteristics.pop()
    client = make_client(gatt)
    gate = _patch_gate("hci0", -55)
    gate._result[1].address = ADDRESS
    info = (
        unproven_name(live, verified_app) if live in UNPROVEN_NAMES
        else advertisement(verified_app=verified_app, age=120 if live == "stale_name" else 0)
    )
    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
    ):
        form = await flow.async_step_richmat_family({"choice": verified_app.key})
        assert form["step_id"] == "profile_questions"
        assert form["data_schema"] is not None
        with pytest.raises(vol.Invalid):
            form["data_schema"]({})
        invalid = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: "FC200"})
        assert invalid["errors"] == {const.CONF_PRODUCT_TYPE: verified_app.product_error}
        progress = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: verified_app.product})
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        form = await flow.async_step_verify_connection()
        result = await flow.async_step_verify_connection({"action": "finish"})
    if live == "valid":
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"] | entry_profile(verified_app) == result["data"]
        assert result["data"][const.CONF_MOTOR_COUNT] == 2
    else:
        assert result["type"] is FlowResultType.FORM
        assert form["step_id"] == retry_step(verified_app)
        capabilities = form["description_placeholders"]["capabilities"]
        assert ("command channel" if live == "wrong_gatt" else verified_app.receiver_name) in capabilities
    if live in ("stale_name", *UNPROVEN_NAMES):
        connect.assert_not_awaited()
    else:
        assert connect.await_args.kwargs["use_services_cache"] is False
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("kind", ["valid", "wrong_gatt", *UNPROVEN_NAMES])
async def test_reconfigure_requires_verified_receiver(hass, enable_custom_integrations, kind, verified_app):
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Bed", unique_id=ADDRESS, version=5,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_SMART_BASE,
              const.CONF_PRODUCT_TYPE: app.PRODUCT},
    )
    entry.add_to_hass(hass)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: verified_app.key})
    assert result["step_id"] == "profile_questions"
    schema = result["data_schema"]
    assert schema is not None
    with pytest.raises(vol.Invalid):
        schema({})
    gatt = service()
    if kind == "wrong_gatt":
        gatt.characteristics[1].properties = ["indicate"]
    client = make_client(gatt)
    gate = _patch_gate("hci0", -55)
    gate._result[1].address = ADDRESS
    info = unproven_name(kind, verified_app) if kind in UNPROVEN_NAMES else advertisement(verified_app=verified_app)
    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
    ):
        result = await manager.async_configure(flow_id, {const.CONF_PRODUCT_TYPE: verified_app.product})
        result = await _advance_progress(hass, result)
    assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_SMART_BASE
    assert result["step_id"] == ("migration_confirm" if kind == "valid" else "migration_check_failed")
    if kind == "valid":
        await manager.async_configure(flow_id, {"action": "apply"})
        assert entry.data | entry_profile(verified_app) == entry.data
        assert entry.data[const.CONF_PROFILE_ID] == verified_app.key
    if kind in UNPROVEN_NAMES:
        connect.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_setup_rejects_complete_cached_gatt_when_proxy_cannot_clear_it(hass, verified_app):
    flow = setup_flow(hass)
    gate = _patch_gate("proxy", -55)
    gate._result[1].address = ADDRESS
    cached = make_client()
    module = "custom_components.adjustable_bed.config_flow"
    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info",
              return_value=advertisement(verified_app=verified_app)),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=cached)) as connect,
        patch(module + ".client_source", return_value="proxy"),
        patch(module + ".client_uses_esphome_proxy", return_value=True),
        patch(module + ".async_clear_proxy_gatt_cache", AsyncMock(return_value=False)) as clear,
    ):
        progress = await flow._finish_with_verify({CONF_ADDRESS: ADDRESS, **entry_profile(verified_app)}, "Bed")
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        form = await flow.async_step_verify_connection()
        assert form["step_id"] == retry_step(verified_app)
        assert "GATT services" in form["description_placeholders"]["capabilities"]
    connect.assert_awaited_once()
    clear.assert_awaited_once()
    assert clear.await_args.args[0] is cached and clear.await_args.kwargs["require_device_clear"]
    assert not cached.is_connected
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()


async def test_new_setup_keeps_failed_probe_link_owned_until_retry_closes_it(hass, verified_app):
    flow = setup_flow(hass)
    gate = _patch_gate("hci0", -55)
    gate._result[1].address = ADDRESS
    lock = async_get_connect_lock(hass, ADDRESS)
    old_client = make_client()
    new_client = make_client()
    retry_allowed = False

    async def disconnect_old():
        if retry_allowed:
            old_client.is_connected = False

    old_client.disconnect.side_effect = disconnect_old

    async def connect(*_args, **_kwargs):
        if not retry_allowed:
            return old_client
        assert not old_client.is_connected
        assert lock.retained_setup_client is None
        return new_client

    with (
        gate,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(verified_app=verified_app)),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=connect)) as establish,
    ):
        progress = await flow._finish_with_verify({CONF_ADDRESS: ADDRESS, **entry_profile(verified_app)}, "Bed")
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        assert not flow.operation.result.succeeded
        assert old_client.is_connected
        assert lock.retained_setup_client is old_client
        with pytest.raises(ConnectionError, match="still owns this address"):
            await lock.acquire()
        assert (await flow.async_step_verify_connection())["step_id"] == retry_step(verified_app)

        retry_allowed = True
        retry = await getattr(flow, f"async_step_{retry_step(verified_app)}")({"action": "retry"})
        retry_task = retry["progress_task"]
        assert retry_task is not None
        await retry_task
        await flow.async_step_setup_progress()
        assert flow.operation.result.succeeded
        assert lock.retained_setup_client is None
        assert not new_client.is_connected
        establish.assert_awaited()
        assert establish.await_count == 2


@pytest.mark.parametrize("fresh_gatt", ["valid", "incomplete", "cache_not_cleared"])
async def test_proxy_runtime_uses_only_rediscovered_handles(
    hass, mock_establish_connection, fresh_gatt, verified_app,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", **entry_profile(verified_app)})
    entry.add_to_hass(hass)
    cached = make_client()
    new_gatt = service()
    if fresh_gatt == "incomplete":
        new_gatt.characteristics.pop()
    fresh = make_client(new_gatt)
    cache_cleared = fresh_gatt != "cache_not_cleared"
    mock_establish_connection.side_effect = [cached, fresh] if cache_cleared else [cached]
    adapter = MagicMock(source="proxy", connectable=True, available_sources=["proxy"], rssi=-53)
    adapter.device.address = ADDRESS
    adapter.device.name = verified_app.receiver_name
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    module = "custom_components.adjustable_bed.coordinator_connection"
    with (
        patch(module + ".select_adapter", AsyncMock(return_value=adapter)),
        patch(module + ".client_source", return_value="proxy"),
        patch(module + ".client_uses_esphome_proxy", return_value=True),
        patch(module + ".async_clear_proxy_gatt_cache", AsyncMock(return_value=cache_cleared)) as clear,
        patch("homeassistant.components.bluetooth.async_last_service_info", return_value=advertisement(verified_app=verified_app)),
    ):
        try:
            assert await coordinator.async_connect() is (fresh_gatt == "valid")
        finally:
            await coordinator.async_shutdown()
    clear.assert_awaited_once()
    assert clear.await_args.args[0] is cached and clear.await_args.kwargs["require_device_clear"]
    assert [call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list] == (
        [False, False] if cache_cleared else [False]
    )
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    if fresh_gatt == "valid":
        assert fresh.write_gatt_char.await_args.args[0] is new_gatt.characteristics[0]
    else:
        fresh.start_notify.assert_not_awaited()
        fresh.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("action", ["move", "flat"])
async def test_preempting_stop_consumes_same_link_cleanup(
    hass, mock_coordinator_connected, mock_bleak_client, action, verified_app,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", **entry_profile(verified_app)},
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = mock_bleak_client
    client.address = ADDRESS
    client.services = [service()]
    client.start_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    submitted, complete = asyncio.Event(), asyncio.Event()
    command = "6e01002493" if action == "move" else "6e010031a0"

    async def write(_char, packet, **_kwargs):
        if packet.hex() == command:
            submitted.set()
            await complete.wait()

    try:
        with (
            patch("homeassistant.components.bluetooth.async_last_service_info",
                  return_value=advertisement(verified_app=verified_app)),
            virtual_clock(),
        ):
            assert await coordinator.async_connect()
            client.write_gatt_char.reset_mock()
            client.write_gatt_char.side_effect = write
            movement = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.motor_control_specs[0].open_fn(ctrl)
                if action == "move" else ctrl.preset_flat(),
            ))
            await asyncio.wait_for(submitted.wait(), 2)
            stop = asyncio.create_task(coordinator.async_stop_command())
            await asyncio.sleep(0)
            assert not stop.done()
            complete.set()
            await asyncio.gather(movement, stop)
        assert [frame.hex() for frame in frames(client)] == [
            command, "6e01006edd", "6e010047b6", "6e01006edd"
        ]
    finally:
        await coordinator.async_shutdown()
