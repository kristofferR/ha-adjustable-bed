"""Nisco Base, Velocity Sleep, 普托米亚 and Position Beds against their frozen reports."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const, cover, number, sensor, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.bed_traits import bed_traits
from custom_components.adjustable_bed.beds.rmcontrol import apps, pages
from custom_components.adjustable_bed.beds.rmcontrol.discovery import (
    scan_matches,
    suggested_product,
)
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import richmat_remote_apps as app
from custom_components.adjustable_bed.state_keys import (
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from tests.error_helpers import raises_key
from tests.form_helpers import suggested
from tests.hold_lease_wire import virtual_clock
from tests.richmat_brand_apps_vectors import FROZEN, PRODUCTS, keys
from tests.state_helpers import state_writer
from tests.test_atlas_lift import client_on, frames
from tests.test_detection import _make_service_info
from tests.test_richmat_family_flow import answer, setup_flow
from tests.test_richmat_remote_apps import service

VECTORS = {
    app_key: {name: "".join(rows) for name, rows in vectors.items()}
    for app_key, vectors in FROZEN["vectors"].items()
}
NISCO = VECTORS["nisco_base"]
CLOCK, LIGHT, MUSIC = (bytes.fromhex(x) for x in ("6e09010078", "6e0e00037f", "6e16010186"))
STOP = "6e01006edd"
ALL = [(app_key, code) for app_key, products in PRODUCTS.items() for code in products]
NOW = datetime(2026, 12, 22, 8, 9, 10, tzinfo=ZoneInfo("Europe/Oslo"))


def notify(client, *replies: bytes | str) -> None:
    for reply in replies:
        data = bytes.fromhex(reply) if isinstance(reply, str) else reply
        client.receive(SimpleNamespace(uuid="rx"), bytearray(data))


async def connected(app_key: str, product: str, *, route="w1", replies=(CLOCK, LIGHT, MUSIC), on_position=None):
    client = client_on(service(route))
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), position_started_at=None, controller_state={}, motor_count=2,
        address="AA:BB:CC:DD:EE:01",
    )
    coordinator.handle_controller_state_updates.side_effect = state_writer(coordinator.controller_state)

    async def load(job, *args):
        return job(*args)

    coordinator.hass.async_add_import_executor_job = load
    ctrl = await create_controller(coordinator, app_key, product, client)
    paged = isinstance(ctrl, pages.PagedAppController)
    last = codec.function(1, action="deviceFunctionItemCheckMusic" if paged else "deviceFunctionItemCheckLight")
    started = asyncio.get_running_loop().time()

    async def subscribe(_char, receive):
        client.receive = receive

    async def write(_char, data, **_kwargs):
        # The menu replies follow the last menu question.
        asked.append(data)
        client.times.append(round(asyncio.get_running_loop().time() - started, 1))
        if data == last or asked.count(b"\x01") == (3 if paged else 2):
            notify(client, *replies)
            asked.clear()

    asked: list[bytes] = []
    client.times = []
    client.start_notify.side_effect = subscribe
    client.write_gatt_char.side_effect = write
    await ctrl.start_notify(on_position)
    client.startup = [frame.hex() for frame in frames(client)]
    client.write_gatt_char.reset_mock(side_effect=True)
    return ctrl, client


def sent(client) -> list[str]:
    written = [frame.hex() for frame in frames(client)]
    client.write_gatt_char.reset_mock()
    return written


def state(ctrl, key) -> object:
    return ctrl._coordinator.controller_state.get(key)


# --- Frozen products ---------------------------------------------------------


@pytest.mark.parametrize("app_key,code", ALL)
def test_every_product_sends_exactly_its_frozen_keys(app_key, code):
    frozen = PRODUCTS[app_key][code]
    remote = app.products(app_key)[code]
    ours = {(c.gesture, c.code, c.save) for c in app.controls(remote).values()}
    expected = keys(app_key, code)
    if code == "NHC457":
        # Its massage page repeats the speaker page's own keys.
        speaker = {key for key in expected if 0xD2 <= key[1] <= 0xD8}
        assert len(speaker) == 7
        expected -= speaker
    assert ours == expected
    assert list(app.alarm_codes(code, remote).values()) == frozen["alarms"]
    assert (remote.sides, remote.repeat_alarm) == (frozen["sides"], frozen["repeat"])


def test_each_app_offers_exactly_the_products_its_picker_shows():
    for app_key, products in PRODUCTS.items():
        assert list(app.products(app_key)) == list(products)
    # Defined in the binary, but missing from the picker.
    assert "RIPPLE4" not in app.products("nisco_base")
    assert "A6RN" not in app.products("position_beds")
    labels = app.choices("nisco_base")
    assert len(set(labels.values())) == 54
    assert labels["NSF550"] == "NSF550 (NSF)" and labels["NSF550-2601"] == "NSF550 (LAS-2601)"


@pytest.mark.parametrize("code", PRODUCTS["nisco_base"])
def test_nisco_pages_follow_the_product_flags(code):
    frozen, listed = PRODUCTS["nisco_base"][code], FROZEN["pages"]
    remote, extra = app.products("nisco_base")[code], app.pages("nisco_base", code)
    assert remote.light == ("strip" if frozen["strip"] else "steps" if frozen["light"] else "")
    always = code in listed["always"]["speaker"]
    assert extra.speaker == ("always" if always else "reply" if frozen["music"] else "")
    assert (bool(extra.speaker) and extra.usb) == frozen["usb"]
    assert extra.motor_shake == (code in listed["motor_shake"])
    assert extra.sounds == (code in listed["sounds"])
    assert extra.light_therapy == (code in listed["shades"])
    assert extra.therapy_always == (code in listed["always"]["therapy"])
    assert extra.model.hex() == frozen["model"]
    assert extra.travel == (code == "LUMBAR5")


# What the app's own title, or without one its picture, says a motor is.
TITLES = {
    "back": "back", "foot": "feet", "leg": "legs", "lumbar": "lumbar", "pillow": "pillow",
    "knee": "richmat_remote_knee", "shoulder": "richmat_remote_shoulder",
    "l lumbar": "richmat_remote_left_lumbar", "r lumbar": "richmat_remote_right_lumbar",
}
PICTURES = {
    "details_head": "back", "details_foot": "feet", "details_head_foot": "head_feet",
    "details_lumbar": "lumbar", "details_pillow": "pillow", "details_leg": "legs",
    "motor_menu_4": "bed_height", "motor_menu_5": "foot_end_tilt", "motor_menu_6": "head_end_tilt",
}


@pytest.mark.parametrize("code", PRODUCTS["nisco_base"])
async def test_nisco_motors_are_named_by_title_or_picture(code):
    with virtual_clock():
        ctrl, client = await connected("nisco_base", code)
        covers = {spec.translation_key: spec for spec in ctrl.motor_control_specs}
        assert len(covers) == len(PRODUCTS["nisco_base"][code]["motors"])
        for up, down, title, picture in PRODUCTS["nisco_base"][code]["motors"]:
            name = TITLES[title] if title else PICTURES[picture]
            if code.startswith("NSF550") and name == "lumbar" and up == "71":
                name = "richmat_mh_lumbar_2"
            await covers[name].open_fn(ctrl)
            await covers[name].close_fn(ctrl)
            assert set(sent(client)) == {
                codec.function(int(up, 16)).hex(), codec.function(int(down, 16)).hex(), STOP,
            }, (name, up)


# --- Connecting --------------------------------------------------------------


@pytest.mark.parametrize(
    "app_key,product,route,expected",
    [
        ("nisco_base", "NUP210", "w1", ["exit", "clock", "light", "music"]),
        ("nisco_base", "NUP300", "w3", ["exit", "clock", "light", "music", "calendar", "alarms"]),
        ("nisco_base", "LUMBAR3", "w1", ["exit", "clock", "light", "music", "calendar", "V17", "alarms"]),
        ("nisco_base", "LUMBAR5", "w1", ["exit", "clock", "light", "music", "V16", "6e200e0804016c756d6261723561"]),
        ("perdormire", "ICARE_BELT", "w5", ["exit", "clock", "light", "music"]),
        ("perdormire", "ICARE_MASSAGE", "w1", ["exit", "clock", "light", "music", "calendar", "alarms"]),
        ("velocity_sleep", "VIP3", "w1", ["exit", "zone", "calendar", "clock", "light", "alarms"]),
        ("position_beds", "IPRM", "w1", ["exit", "clock", "light"]),
        ("position_beds", "IQRM", "w1", ["exit", "zone", "calendar", "clock", "light"]),
    ],
)
async def test_each_app_starts_a_connection_in_its_own_order(app_key, product, route, expected):
    named = {
        "exit": NISCO["V10"], "clock": NISCO["V11"], "light": NISCO["V12"], "music": NISCO["V13"],
        "calendar": NISCO["V14"], "alarms": NISCO["V22"], "V16": NISCO["V16"], "V17": NISCO["V17"],
        "zone": codec.time_sync(NOW, build=codec.record_20_len)[0].hex(),
    }
    with virtual_clock(), patch.object(apps.dt_util, "now", return_value=NOW):
        _ctrl, client = await connected(app_key, product, route=route)
    assert client.startup == [named.get(name, name) for name in expected]
    # Nisco Base and Perdormire wait a second between the exit limit and their questions.
    assert client.times[1] - client.times[0] == pytest.approx(1.0 if "music" in expected else 0.1)


async def test_the_nordic_service_takes_bare_keys_and_whole_long_frames():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "LUMBAR3", route="n1")
        assert client.startup[:4] == ["00", "01", "01", "01"] and client.startup[-2] == NISCO["V17"]
        await ctrl.press("KneeUp", duration_ms=100)
        await ctrl.preset_flat()
        assert sent(client) == ["41", "6e", "31"]


def test_the_two_clock_frames_match_the_apps_that_send_both():
    def built(now: datetime) -> list[str]:
        return [frame.hex() for frame in codec.time_sync(now, build=codec.record_20_len)]

    velocity, position = VECTORS["velocity_sleep"], VECTORS["position_beds"]
    zone, local = position["P1-clock_sync"][:24], position["P1-clock_sync"][24:]
    for frozen, epoch, hours in (
        (velocity["V113"], 0x6949AA48, 1), (velocity["V114"], 0x6949AA48, -8),
        (zone, 0x69584F50, 1), (position["P1-clock_sync_west"], 0x69584F50, -5),
    ):
        assert built(datetime.fromtimestamp(epoch, timezone(timedelta(hours=hours))))[0] == frozen
    assert built(datetime(2025, 12, 22, 21, 30, tzinfo=UTC))[1] == velocity["V115"]
    assert built(datetime(2026, 1, 2, 22, 30, 40, tzinfo=UTC))[1] == local


# --- Gestures ----------------------------------------------------------------


async def test_gestures_differ_between_the_apps():
    with virtual_clock():
        for app_key, product, stops in (
            ("nisco_base", "NUP300", {"MassageFootInstensityStrengthen"}),
            ("perdormire", "ICARE_MASSAGE", {"MassageFootInstensityStrengthen", "MassageHeadInstensityStrengthen"}),
            ("velocity_sleep", "VIP3", {
                "MassageFootInstensityStrengthen", "MassageHeadInstensityStrengthen", "MotorReset",
                "MassageModeChange", "MassageModeAllOff",
            }),
        ):
            ctrl, client = await connected(app_key, product)
            for item in (
                "MassageHeadInstensityStrengthen", "MassageFootInstensityStrengthen",
                "MassageModeChange", "MassageModeAllOff", "MotorReset",
            ):
                await ctrl.press(item)
                assert (STOP in sent(client)) is (item in stops), (app_key, item)


async def test_a_hold_repeats_on_the_chosen_side_and_releases_there():
    with virtual_clock():
        ctrl, client = await connected("velocity_sleep", "VIP3SH")
        ctrl._select_side("right")
        await ctrl.hold_control("richmat_remote_head_up", 350)
        assert sent(client) == [VECTORS["velocity_sleep"]["V028"]] * 3 + ["6e01016ede"]
        nisco, client = await connected("nisco_base", "BNLP500SH")
        nisco._select_side("right")
        await nisco.press("BackUp", duration_ms=100)
        assert sent(client) == [NISCO["V02"], "6e01016ede"]
        # The light page never carries the side.
        await nisco.lights_toggle()
        assert sent(client) == ["6e01013cac"]
        assert (await connected("nisco_base", "BNLP500SH", route="n1"))[0].controller_select_specs == ()


async def test_the_shared_move_methods_reach_the_renamed_motors():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "LUMBAR5")
        await ctrl.move_back_up()
        await ctrl.move_legs_down()
        assert set(sent(client)) == {"6e01002493", "6e01002796", STOP}


async def test_position_beds_second_code_asks_before_it_saves():
    with virtual_clock():
        ctrl, client = await connected("position_beds", "IQRM")
        saves = {spec.key: spec for spec in ctrl.controller_button_specs if "save" in spec.key or "program" in spec.key}
        assert len(saves) == 4
        for spec in saves.values():
            assert spec.requires_confirmation and spec.enforce_confirmation
            await (spec.confirmed_press_fn or spec.press_fn)(ctrl)
        assert sorted(sent(client)) == sorted(
            VECTORS["position_beds"][f"P1-{name}_hold"] for name in ("memory1", "memory2", "lounge", "zero_g")
        )


async def test_neb300_timers_are_hours():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "NEB300")
        assert ctrl.massage_timer_options == [120, 180, 300]
        for minutes in (120, 180, 300):
            await ctrl.set_massage_timer(minutes)
        assert sent(client) == ["6e01005fce", "6e010063d2", "6e010061d0"]
        assert (await connected("nisco_base", "NUP300"))[0].massage_timer_options == [10, 20, 30]


# --- Alarms ------------------------------------------------------------------


def alarm(**fields) -> AlarmRequest:
    return AlarmRequest(**{"enabled": True, "hour": 7, "minute": 30, "reference_time": NOW, **fields})


@pytest.mark.parametrize(
    "app_key,product", [("nisco_base", "NUP300"), ("velocity_sleep", "VIP3"), ("perdormire", "ICARE_MASSAGE")]
)
async def test_weekly_alarms(app_key, product):
    with virtual_clock():
        ctrl, client = await connected(app_key, product)
        assert ctrl.alarm_capability.slots == 7
        await ctrl.configure_alarm(alarm(slot=1, weekdays=(0, 1, 2, 3, 4), wake_action="zero_g"))
        await ctrl.configure_alarm(alarm(slot=3, enabled=False, time_provided=False))
        assert sent(client) == [NISCO["V23"], NISCO["V22"], NISCO["V24"], NISCO["V22"]]
        # The alarm switch returns the stored extra byte; saving a changed alarm sends zero there.
        for mask, fields in ((0x81, {"enabled": False}), (0x80, {}), (0x81, {}), (0x80, {"minute": 31})):
            notify(client, codec.record_20_len(5, 1, 2, (2, 5, 7, 30, 0x45, mask)))
            await ctrl.configure_alarm(alarm(slot=2, weekdays=(0,), wake_action="zero_g", **fields))
        assert [frame[14:-2] for frame in sent(client)[::2]] == [
            "05071e4580", "05071e4581", "00071e4581", "00071f4581",
        ]


async def test_perdormire_shows_its_alarms_without_a_reply():
    with virtual_clock():
        for product in ("ICARE_MASSAGE", "ICARE_MASSAGE_BELT"):
            assert (await connected("perdormire", product, replies=()))[0].alarm_capability is not None
        for app_key, product in (("nisco_base", "NUP300"), ("velocity_sleep", "VIP3"), ("perdormire", "ICARE")):
            assert (await connected(app_key, product, replies=()))[0].alarm_capability is None


async def test_base_plus_and_position_beds_count_down_to_one_alarm():
    with virtual_clock(), patch.object(apps.dt_util, "now", return_value=NOW):
        for app_key, product, action in (("nisco_base", "BASEPLUS", "zero_g"), ("position_beds", "IQRM", "lounge")):
            ctrl, client = await connected(app_key, product)
            assert ctrl.alarm_capability.slots == 1
            await ctrl.configure_alarm(alarm(hour=9, minute=39, wake_action=action))
            armed = sent(client)
            await ctrl.configure_alarm(alarm(enabled=False))
            cancelled = [NISCO["V20"], NISCO["V21"]]
            if app_key == "nisco_base":
                assert armed == [NISCO["V18"], NISCO["V19"]]
            else:
                assert armed[1][6:8] == "59"
                assert "".join(cancelled) == VECTORS[app_key]["P1-clock_cancel"]
            assert sent(client) == cancelled


# --- Light -------------------------------------------------------------------


async def test_the_plain_light_page():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "NUP503B")
        assert ctrl.light_timer_options[:3] == ["5 min", "7.5 min", "10 min"]
        assert len(ctrl.light_timer_options) == 15 and ctrl.light_timer_options[-1] == "8 hours"
        await ctrl.set_light_color((255, 0, 0))
        await ctrl.set_light_timer("5 min")
        await ctrl.lights_off()
        assert sent(client) == [NISCO["V36"], NISCO["V34"], NISCO["V37"]]
        vip, client = await connected("velocity_sleep", "VIP3")
        assert vip.light_timer_options == ["Always On", *(f"{n} min" for n in range(1, 16))]
        await vip.set_light_timer("Always On")
        await vip.set_light_timer("15 min")
        await vip.set_light_color((255, 165, 0))
        frozen = VECTORS["velocity_sleep"]
        assert sent(client) == [frozen["V089"], frozen["V104"], frozen["V112"]]


async def test_the_light_strip_page():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "NXC303")
        assert ctrl.default_light_rgb_color is None
        await ctrl.lights_on()
        await ctrl.set_light_color((255, 0, 0))
        await ctrl.set_light_timer("8 hours")
        await ctrl.lights_off()
        assert sent(client) == [NISCO[name] for name in ("V26", "V25", "V28", "V27")]
        for effect in pages._EFFECTS:
            await ctrl.set_light_effect(effect)
        assert sent(client) == [
            NISCO["V29"], "6e200a040501000105a8", "6e200a040501000102a5", NISCO["V31"],
            NISCO["V30"], "6e200a040501000203a7", "6e200a040501000201a5", "6e200a040501000204a8",
        ]
        assert state(ctrl, pages.LIGHT_EFFECT) == "scroll"
        # Reported as hours and minutes, although sent as minutes.
        notify(client, codec.record_20_len(4, 2, 2, (0, 3, 30)), codec.record_20_len(4, 4, 3, (0, 1)),
               codec.record_20_len(4, 1, 2, (0, 1, 2, 3)))
        assert state(ctrl, LIGHT_TIMER_OPTION) == "210 min"
        assert state(ctrl, UNDER_BED_LIGHTS_ON) is True
        assert state(ctrl, UNDER_BED_LIGHTS_RGB) == (1, 2, 3)


async def test_a_bed_that_never_names_its_light_offers_none():
    with virtual_clock():
        for product in ("NXC303", "NUP503B"):
            ctrl, _client = await connected("nisco_base", product, replies=(CLOCK,))
            assert not ctrl.supports_light_color_control and not ctrl.light_timer_options
            assert not ctrl.supports_explicit_light_on_control
            assert not ctrl.supports_explicit_light_off_control
        with raises_key("richmat_remote_light"):
            await (await connected("nisco_base", "NXC303", replies=()))[0].lights_on()


# --- Speaker -----------------------------------------------------------------


async def test_the_speaker_key_flips_only_what_differs():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "HJ550")
        (player,) = ctrl.controller_media_player_specs
        assert player.available_fn(ctrl)
        notify(client, codec.record_20_len(9, 3, 2, (0, 1)))
        assert state(ctrl, pages.BLUETOOTH_MUSIC) is True
        await player.set_power_fn(ctrl, True)
        assert sent(client) == []
        await player.set_power_fn(ctrl, False)
        assert sent(client) == [NISCO["V39"]] and state(ctrl, pages.BLUETOOTH_MUSIC) is False
        for command in (player.next_fn, player.previous_fn, player.volume_up_fn, player.volume_down_fn):
            await command(ctrl)
        assert sent(client) == ["6e0100d342", "6e0100d241", "6e0100d443", "6e0100d544"]
        buttons = {spec.key: spec for spec in ctrl.controller_button_specs}
        for key in ("music_pause_play", "music_shake_mode", "music_motor_shake"):
            assert ctrl.controller_button_available(f"richmat_remote_{key}")
            await buttons[f"richmat_remote_{key}"].press_fn(ctrl)
        assert sent(client) == ["6e0100d746", "6e0100d645", "6e010085f4"]


async def test_usb_music_starts_the_speaker_first_and_waits():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "NUP355B")
        (usb,) = ctrl.controller_switch_specs
        times: list[float] = []
        loop = asyncio.get_running_loop()
        await asyncio.sleep(1)

        async def slow_write(*_args, **_kwargs):
            times.append(loop.time())
            await asyncio.sleep(0.05)

        client.write_gatt_char.side_effect = slow_write
        await usb.set_fn(ctrl, True)
        assert [f.hex() for f in frames(client)] == [NISCO["V39"], NISCO["V40"]]
        assert times[1] - times[0] == pytest.approx(0.95, abs=1e-3)
        # The speaker is on now, so only the key follows, 2 s after the last one.
        await usb.set_fn(ctrl, False)
        assert [f.hex() for f in frames(client)][2:] == [NISCO["V40"]]
        assert times[2] - times[1] == pytest.approx(2.0, abs=1e-3)
        notify(client, codec.record_20_len(9, 4, 3, (0, 1)))
        client.write_gatt_char.reset_mock()
        await usb.set_fn(ctrl, True)
        assert sent(client) == []


async def test_a_report_during_the_key_wins_over_the_request():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "NUP355B")

        async def answer_off(*_args, **_kwargs):
            notify(client, codec.record_20_len(9, 3, 3, (0, 0)))

        client.write_gatt_char.side_effect = answer_off
        for _ in range(2):  # Also when the bed repeats what it said before.
            await ctrl.set_bluetooth_music(True)
            assert state(ctrl, pages.BLUETOOTH_MUSIC) is False


async def test_usb_music_checks_the_state_after_its_wait():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "NUP355B")
        await ctrl.set_usb_music(True)
        sent(client)
        turning_off = asyncio.create_task(ctrl.set_usb_music(False))
        await asyncio.sleep(0.5)
        notify(client, codec.record_20_len(9, 4, 3, (0, 0)))
        await turning_off
        assert sent(client) == [] and state(ctrl, pages.USB_MUSIC) is False


async def test_a_product_shows_its_speaker_page_as_the_app_does():
    with virtual_clock():
        silent, client = await connected("nisco_base", "NUP355B", replies=(CLOCK, LIGHT))
        assert not silent.speaker_page_open
        assert not silent.controller_button_available("richmat_remote_music_pause_play")
        with raises_key("richmat_remote_speaker"):
            await silent.set_bluetooth_music(True)
        always, client = await connected("nisco_base", "NHC457", replies=())
        assert always.speaker_page_open and always.controller_switch_specs == ()
        await always.press("VoiceSwitch")
        assert sent(client) == ["6e01003ead"]
        with raises_key("richmat_remote_control"):
            await always.set_usb_music(True)
        fex, client = await connected("nisco_base", "FEX300")
        assert fex.controller_media_player_specs == ()
        await fex.press("MusicVolumuUp")
        assert sent(client) == ["6e0100d443"]


# --- Therapy -----------------------------------------------------------------


async def test_sound_and_light_therapy():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "HJ550")
        selects = {spec.key.removeprefix("richmat_remote_"): spec for spec in ctrl.controller_select_specs}
        assert set(selects) == {"sound_therapy", "light_therapy"}
        for option in selects["sound_therapy"].options:
            await selects["sound_therapy"].select_fn(ctrl, option)
        assert sent(client) == [NISCO["V32"], NISCO["V33"], "6e200a090401000202aa", "6e200a090401000203ab"]
        for option in selects["light_therapy"].options:
            await selects["light_therapy"].select_fn(ctrl, option)
        assert sent(client) == [
            NISCO["V27"], NISCO["V38"], "6e200b04010100ffdc78f2", "6e200b04010100ffffff9c",
        ]
        # Its strip is the therapy light, not the light on the light page.
        notify(client, codec.record_20_len(4, 1, 2, (0, 255, 140, 20)))
        assert state(ctrl, pages.LIGHT_THERAPY) == "warm"
        assert state(ctrl, UNDER_BED_LIGHTS_RGB) is None
        notify(client, codec.record_20_len(4, 4, 3, (0, 0)))
        assert state(ctrl, pages.LIGHT_THERAPY) == "off"
        nxcd, client = await connected("nisco_base", "NXCD450")
        await nxcd.set_light_therapy("cool")
        assert state(nxcd, UNDER_BED_LIGHTS_RGB) == (255, 255, 255)
        for item in ("SleepSoothingSwitch", "SleepSoothing", "SleepSoothingSm", "SleepMassage"):
            await nxcd.press(item)
        assert sent(client)[1:] == ["6e010087f6", "6e010086f5", "6e010089f8", "6e01009e0d"]


async def test_the_therapy_page_waits_for_the_light_reply_where_the_app_does():
    with virtual_clock():
        waiting, _ = await connected("nisco_base", "HJ550", replies=(CLOCK, MUSIC))
        assert not waiting.therapy_page_open
        with raises_key("richmat_remote_therapy"):
            await waiting.set_sound_therapy("off")
        for product in ("NHC457", "FEX300", "NXCD490"):
            ctrl, client = await connected("nisco_base", product, replies=())
            await ctrl.set_sound_therapy("white_noise")
            assert sent(client) == [NISCO["V33"]]
        with raises_key("richmat_remote_control"):
            await ctrl.set_light_therapy("warm")


# --- Motor travel ------------------------------------------------------------


async def test_lumbar5_reports_travel_as_a_share_of_the_apps_range():
    seen: dict[str, float] = {}
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "LUMBAR5", on_position=seen.__setitem__)
        notify(client, "6e200d01020301003505", "006a46")
        assert seen == {"back": 50.0, "richmat_remote_knee": 100.0}
        notify(client, codec.record_20_len(1, 2, 2, (2, 0, 0, 3, 0, 212, 4, 0, 10)))
        assert seen["legs"] == 0 and seen["lumbar"] == 100 and seen["richmat_remote_shoulder"] == 9.4
        specs = {spec.position_key: spec for spec in ctrl.position_number_specs}
        assert specs.keys() == seen.keys() == {s.translation_key for s in ctrl.motor_control_specs}
        await specs["richmat_remote_knee"].open_fn(ctrl)
        assert set(sent(client)) == {"6e010071e0", STOP}

        async def reply(*_args, **_kwargs):
            notify(client, codec.record_20_len(1, 2, 2, (1, 0, 106)))

        client.write_gatt_char.side_effect = reply
        await ctrl.read_positions()
        assert sent(client) == [NISCO["V16"]] and seen["back"] == 100
    traits = bed_traits("nisco_base", "LUMBAR5")
    assert traits.position_feedback and traits.percentage_positions and not traits.no_angle_feedback
    assert bed_traits("nisco_base", "NUP210").no_angle_feedback


async def test_an_unanswered_travel_question_does_not_hang():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "LUMBAR5")
        await ctrl.read_positions()
        assert sent(client) == [NISCO["V16"]]
        # A STOP that lands during the wait ends it without an error.
        started = asyncio.get_running_loop().time()
        asyncio.get_running_loop().call_later(0.3, ctrl._coordinator.cancel_command.set)
        await ctrl.read_positions()
        assert asyncio.get_running_loop().time() - started < 0.5
        client.write_gatt_char.reset_mock()
        other, client = await connected("nisco_base", "NUP210")
        await other.read_positions()
        assert sent(client) == [] and not isinstance(other, pages.TravelAppController)


class Lumbar5:
    """A Lumbar5 behind a real coordinator: each motor key moves its motor and the bed reports it."""

    @classmethod
    async def connect(cls, hass) -> Lumbar5:
        bed = cls()
        entry = MockConfigEntry(domain=const.DOMAIN, data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:05", CONF_NAME: "Lumbar5", const.CONF_BED_TYPE: "nisco_base",
            const.CONF_PROTOCOL_VARIANT: "LUMBAR5", const.CONF_DISABLE_ANGLE_SENSING: False,
        })
        entry.add_to_hass(hass)
        bed.entry, bed.coordinator = entry, AdjustableBedCoordinator(hass, entry)
        bed.client = bed.coordinator._client = client_on(service("w1"))
        bed.coordinator._link_ready = True
        bed.coordinator.async_ensure_connected = AsyncMock(return_value=True)
        bed.travel = dict.fromkeys(range(1, 6), 0.0)
        bed.moved = set()

        async def subscribe(_char, receive):
            bed.client.receive = receive

        bed.client.start_notify.side_effect = subscribe
        bed.client.write_gatt_char.side_effect = bed.write
        bed.controller = bed.coordinator._controller = await create_controller(
            bed.coordinator, "nisco_base", "LUMBAR5", bed.client
        )
        await bed.controller.start_notify(bed.coordinator._handle_position_update)
        return bed

    async def write(self, _char, data, **_kwargs) -> None:
        if data.hex() == NISCO["V16"]:
            self.report()
        elif len(data) == 5 and (key := self.keys().get(data[3])) is not None:
            motor, step = key
            self.moved.add(motor)
            # Ten keys a second: about 26 seconds from flat to fully raised.
            self.travel[motor] = min(106, max(0, self.travel[motor] + step * 0.4))

    def keys(self) -> dict[int, tuple[int, int]]:
        """Each motor key's motor number and direction."""
        controls = app.controls(app.products("nisco_base")["LUMBAR5"])
        return {
            controls[f"{motor}{way}"].code: (number, step)
            for number, motor in pages._TRAVEL_MOTORS.items() for way, step in (("Up", 1), ("Down", -1))
        }

    def report(self) -> None:
        body = b"".join(bytes((motor, *round(reading).to_bytes(2, "big"))) for motor, reading in self.travel.items())
        notify(self.client, codec.record_20_len(1, 2, 2, body))


LUMBAR5_KEYS = ("back", "legs", "lumbar", "richmat_remote_shoulder", "richmat_remote_knee")


async def test_every_lumbar5_entity_shows_the_reported_travel(hass):
    bed = await Lumbar5.connect(hass)
    covers = {c.entity_description.translation_key: c for c in cover._cover_entities_for(hass, bed.coordinator)}
    sliders = {
        n.entity_description.position_key: n for n in number._number_entities_for(hass, bed.coordinator)
        if isinstance(n, number.AdjustableBedPositionNumber)
    }
    assert set(covers) == set(sliders) == set(LUMBAR5_KEYS)
    # The bed reports a share of the travel, so nothing may show it as an angle.
    assert not any(
        isinstance(entity, sensor.AdjustableBedAngleSensor)
        for entity in sensor._sensor_entities_for(hass, bed.coordinator)
    )
    for readings, shown in (
        ((53, 106, 0, 10, 80), (50.0, 100.0, 0.0, 9.4, 75.5)),
        ((106, 0, 53, 80, 10), (100.0, 0.0, 50.0, 75.5, 9.4)),
    ):
        bed.travel = dict(enumerate(readings, 1))
        bed.report()
        assert tuple(sliders[key].native_value for key in LUMBAR5_KEYS) == shown
        assert tuple(covers[key].current_cover_position for key in LUMBAR5_KEYS) == tuple(map(int, shown))
        assert tuple(covers[key].is_closed for key in LUMBAR5_KEYS) == tuple(value == 0 for value in shown)
    for key in LUMBAR5_KEYS:
        assert sliders[key].native_max_value == 100 and sliders[key].native_unit_of_measurement == "%"
        # A cover and a slider of one motor replace each other's movement.
        assert covers[key]._motor_resource == f"motor:{key}"


async def test_lumbar5_seeks_in_percent(hass):
    with virtual_clock():
        bed = await Lumbar5.connect(hass)
        sliders = {n.position_key: n for n in bed.controller.position_number_specs}
        for number_, key in enumerate(LUMBAR5_KEYS, 1):
            bed.moved.clear()
            for target in (90, 20):
                await bed.coordinator.async_seek_position(
                    key, target, sliders[key].open_fn, sliders[key].close_fn, sliders[key].stop_fn
                )
                assert bed.travel[number_] * 100 / 106 == pytest.approx(target, abs=5), (key, target)
            assert bed.moved == {number_}
        # The set position action takes the same scale, for the motors it can name.
        for motor in ("back", "legs", "lumbar"):
            config = services._position_config(bed.coordinator, bed.controller, motor, 100)
            assert (config["position_key"], config["max_value"], config["unit"]) == (motor, 100, "%")
            with raises_key("invalid_position_range"):
                services._position_config(bed.coordinator, bed.controller, motor, 101)
        with raises_key("invalid_motor_for_bed_type"):
            services._position_config(bed.coordinator, bed.controller, "head", 10)


async def test_nothing_is_sent_after_the_link_is_gone():
    with virtual_clock():
        ctrl, client = await connected("nisco_base", "HJ550")
        ctrl.on_disconnect()
        for call in (ctrl.set_bluetooth_music(True), ctrl.set_sound_therapy("off"), ctrl.press("BackUp")):
            with pytest.raises(BedNotConnectedError):
                await call
        assert sent(client) == []


# --- Setup -------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,apps_listing",
    [
        ("QRRM0001", {"nisco_base", "velocity_sleep", "perdormire", "position_beds"}),
        ("BED-0001", {"nisco_base", "velocity_sleep", "perdormire", "position_beds"}),
        ("209A0001", {"nisco_base", "velocity_sleep", "perdormire"}),
        ("209A0501", {"nisco_base", "velocity_sleep", "perdormire", "position_beds"}),
        ("IQRM0001", {"position_beds"}),
        ("A6RN0001", set()),
    ],
)
def test_each_app_lists_only_the_names_it_scans_for(name, apps_listing):
    assert {app_key for app_key in PRODUCTS if scan_matches(app_key, name)} == apps_listing
    found = detect_new_bed(
        _make_service_info(name, service_uuids=[codec.TRANSPORTS["w1"].service_uuid])
    )
    offered = {found.bed_type, *(found.ambiguous_types or ())}
    assert offered & set(PRODUCTS) == apps_listing
    assert detect_bed_type(_make_service_info(name)) not in PRODUCTS


def test_only_position_beds_reads_the_product_from_the_name():
    assert suggested_product("position_beds", "iqrm0001") == "IQRM"
    assert suggested_product("position_beds", "A6RN0001") is None
    assert suggested_product("position_beds", "BED-0001") is None
    assert suggested_product("velocity_sleep", "VIP30001") is None


@pytest.mark.parametrize("app_key", PRODUCTS)
async def test_setup_asks_for_the_product(hass, app_key):
    form, _ = await answer(setup_flow(hass, "IQRM0001"), app_key)
    assert form["step_id"] == "profile_questions"
    expected = "IQRM" if app_key == "position_beds" else None
    assert suggested(form, const.CONF_PROTOCOL_VARIANT) == expected


@pytest.mark.parametrize("app_key", PRODUCTS)
async def test_the_factory_builds_each_app_offline(hass, app_key):
    coordinator = MagicMock(hass=hass, client=None, cancel_command=asyncio.Event(), position_started_at=None, controller_state={})
    coordinator.entry.data = {}
    for product in app.products(app_key):
        built = await create_controller(coordinator, app_key, product, None)
        assert isinstance(built, pages.PagedAppController) is (app_key in ("nisco_base", "perdormire"))
        assert isinstance(built, pages.TravelAppController) is (product == "LUMBAR5")
    with pytest.raises(ValueError):
        await create_controller(coordinator, app_key, "A6RN", None)
