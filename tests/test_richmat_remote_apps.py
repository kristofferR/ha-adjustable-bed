"""SleepMor and 朗乐福 (Longlife): every frozen button, and what the bed answers."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import WAKE_ACTIONS, AlarmRequest
from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.catalog_buttons import classify
from custom_components.adjustable_bed.beds.rmcontrol import apps as bed
from custom_components.adjustable_bed.beds.rmcontrol.discovery import (
    scan_matches,
    suggested_product,
)
from custom_components.adjustable_bed.beds.rmcontrol.protocol import (
    RepeatAlarm,
    build_repeat_alarm,
)
from custom_components.adjustable_bed.card import CARD_UTILITY
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import richmat_remote_apps as app
from tests.error_helpers import raises_key
from tests.form_helpers import suggested
from tests.hold_lease_wire import virtual_clock
from tests.richmat_remote_apps_vectors import FROZEN, frozen_keys
from tests.state_helpers import state_writer
from tests.test_atlas_lift import client_on, frames
from tests.test_detection import _make_service_info
from tests.test_richmat_family_flow import answer, setup_flow

APPS = tuple(FROZEN["products"])
CLOCK, LIGHT = bytes.fromhex("6e09010078"), bytes.fromhex("6e0e00037f")


def our_keys(remote: app.Remote) -> set[tuple[str, int, int]]:
    keys = set()
    for control in app.controls(remote).values():
        keys.add((control.gesture, control.code, control.code if control.nordic is None else control.nordic))
        if control.save:
            save = control.save if control.nordic_save is None else control.nordic_save
            keys.add((control.save_gesture, control.save, save))
    return keys


@pytest.mark.parametrize("app_key", APPS)
def test_every_product_sends_exactly_its_frozen_keys(app_key):
    products = app.products(app_key)
    assert products.keys() == FROZEN["products"][app_key].keys()
    for code, product in FROZEN["products"][app_key].items():
        ours = our_keys(products[code])
        if code in ("D1RM", "D9RM"):
            # Their massage timer is a slider below the buttons.
            slider = {("once", key, key) for key in (0x5F, 0x61, 0x63, *((0x8B,) if code == "D9RM" else ()))}
            assert slider <= ours
            ours -= slider
        assert ours == frozen_keys(code, product), code


@pytest.mark.parametrize("app_key", APPS)
def test_every_product_keeps_its_frozen_alarms_sides_and_light_page(app_key):
    for code, product in FROZEN["products"][app_key].items():
        remote = app.products(app_key)[code]
        codes = app.alarm_codes(code, remote)
        assert sorted(codes.values()) == sorted({key for _item, key in product["alarms"]}), code
        assert set(codes) <= set(WAKE_ACTIONS)
        assert remote.sides == product["sides"]
        assert remote.repeat_alarm == product["repeat"]
        assert remote.sleep_sensor == product["sleep"]
        if code == "V9RM/split":
            continue  # One report names its page: eight colors.
        pages = {None: ("",), "CirclePanchromaticGamut": ("wheel", "timer"), "CircleEightColorValue": ("eight", "long")}
        assert remote.light in pages[product["light"]], code


def service(route: str, *, notify: bool = True) -> SimpleNamespace:
    transport = codec.TRANSPORTS[route]
    chars = [SimpleNamespace(uuid=transport.write_uuid, properties=["write", "write-without-response"], handle=1)]
    if notify:
        chars.append(SimpleNamespace(uuid=transport.notify_uuid, properties=["notify"], handle=2))
    return SimpleNamespace(uuid=transport.service_uuid, characteristics=chars)


def controller(product: str, app_key: str = "longlife", *, route: str = "w1", **kwargs):
    client = client_on(service(route, **kwargs))
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), position_started_at=None, controller_state={}, address="AA:BB:CC:DD:EE:01"
    )
    coordinator.handle_controller_state_updates.side_effect = state_writer(coordinator.controller_state)
    return bed.RemoteAppController(coordinator, app_key, product), client


async def connected(product: str, app_key: str = "longlife", *, replies=(CLOCK, LIGHT), **kwargs):
    ctrl, client = controller(product, app_key, **kwargs)

    async def subscribe(_char, receive):
        client.receive = receive

    async def write(_char, data, **_kwargs):
        # The menu replies follow the last startup query.
        if data in (bytes.fromhex("6e0a000179"), b"\x01"):
            for reply in replies:
                client.receive(SimpleNamespace(uuid="rx"), bytearray(reply))

    client.start_notify.side_effect = subscribe
    client.write_gatt_char.side_effect = write if kwargs.get("notify", True) else None
    await ctrl.start_notify()
    client.startup = frames(client)
    client.write_gatt_char.reset_mock(side_effect=True)
    return ctrl, client


def hexes(client) -> list[str]:
    return [frame.hex() for frame in frames(client)]


async def test_a_hold_repeats_every_100_ms_and_releases_on_its_own_side():
    with virtual_clock():
        ctrl, client = await connected("KBRN")
        ctrl._select_side("right")
        started = asyncio.get_running_loop().time()
        times = []
        client.write_gatt_char.side_effect = lambda *_a, **_k: times.append(asyncio.get_running_loop().time() - started)
        await ctrl.hold_control("richmat_remote_head_up", 350)
    assert hexes(client) == ["6e01012494"] * 3 + ["6e01016ede"]
    assert times == pytest.approx([0.1, 0.2, 0.3, 0.4], abs=1e-3)


async def test_a_press_cancelled_before_its_first_frame_sends_nothing():
    with virtual_clock():
        ctrl, client = await connected("A6RN")
        ctrl._coordinator.cancel_command.set()
        with pytest.raises(asyncio.CancelledError):
            await ctrl.press("HeadUp")
    assert frames(client) == []


async def test_a_tap_is_followed_by_stop_and_a_preset_is_not():
    with virtual_clock():
        ctrl, client = await connected("A6RN")
        await ctrl.lights_toggle()
        await ctrl.preset_zero_g()
        await ctrl.press("ZeroGravity", save=True)
    assert hexes(client) == ["6e01003cab", "6e01006edd", "6e010045b4", "6e010066d5"]


async def test_a_motor_with_a_single_frame_runs_until_released():
    with virtual_clock():
        ctrl, client = await connected("FTRN")
        started = asyncio.get_running_loop().time()
        await ctrl.press("HeadUp", duration_ms=700)
        assert asyncio.get_running_loop().time() - started >= 0.7
    assert hexes(client) == ["6e01002493", "6e01006edd"]


async def test_nordic_sends_the_products_own_bare_keys():
    with virtual_clock():
        ctrl, client = await connected("MMRM", route="n1")
        await ctrl.press("HeadUp", duration_ms=100)
        await ctrl.preset_memory(1)
        await ctrl.program_memory(1)
        await ctrl.set_light_color((255, 0, 0))
    # Long frames stay framed on the bare service.
    assert hexes(client) == ["35", "6e", "42", "6e", "43", "6e", "6e0cffff786e0d00007b"]
    assert client.startup[0] == b"\x00"


@pytest.mark.parametrize(
    "product,item", [("A6RM", "ZeroGravity"), ("ACRN", "ZeroGravity"), ("MMRM", "BedLight")]
)
async def test_a_button_with_a_motors_nordic_key_is_refused_there(product, item):
    with virtual_clock():
        ctrl, client = await connected(product, route="n1")
        with raises_key("richmat_remote_control"):
            await ctrl.press(item)
        assert not ctrl._has(item)
        assert frames(client) == []
        if ctrl._controls[item].save:
            await ctrl.press(item, save=True)
            assert hexes(client) == ["66"]
        else:
            assert ctrl.supports_lights  # The light page has its own frames.
        framed, _ = await connected(product)
        await framed.press(item)
        assert framed._has(item)


async def test_a_failed_subscription_is_tried_again_on_the_same_connection():
    with virtual_clock():
        ctrl, client = controller("A6RN")
        client.start_notify.side_effect = BleakError("busy")
        with pytest.raises(BleakError):
            await ctrl.start_notify()
        assert frames(client) == []
        client.start_notify.side_effect = None
        await ctrl.start_notify()
    assert client.start_notify.await_count == 2 and frames(client)


async def test_a_lost_link_never_moves_the_release_to_a_new_connection():
    with virtual_clock():
        ctrl, client = await connected("A6RN")
        replacement = client_on(service("w1"))

        async def write(*_args, **_kwargs):
            ctrl._coordinator.client = replacement

        client.write_gatt_char.side_effect = write
        with pytest.raises((BedNotConnectedError, ConnectionError)):
            await ctrl.press("HeadUp", duration_ms=500)
    assert frames(replacement) == []


@pytest.mark.parametrize(
    "product,item,name",
    [
        # One key, another body part on each product.
        ("A9RM", "RightHeadUp", "right_head"),
        ("A9RM", "FootUp", "feet"),
        ("JCRN", "RightHeadUp", "right_head"),
        ("JCRN", "BothHeadsUp", "both_heads"),
        ("CORN", "LowerLegUp", "lower_legs"),
        ("C6RM", "Head2Up", "lp_control_second_head"),
        ("E6RM", "Firmness1Up", "richmat_remote_firmness_1"),
        ("XXRM", "Motor3Up", "motor_3"),
        ("Y6RM", "HeadUp", "head"),
    ],
)
def test_motors_are_named_by_their_picture(product, item, name):
    ctrl, _client = controller(product)
    specs = {spec.translation_key: spec for spec in ctrl.motor_control_specs}
    assert name in specs and item in ctrl._controls
    assert specs[name].hold.up_control == "richmat_remote_" + bed._snake(item)


@pytest.mark.parametrize("app_key", APPS)
def test_every_product_has_distinct_names_and_a_way_to_each_control(app_key):
    for code in app.products(app_key):
        ctrl, _client = controller(code, app_key)
        motors = [spec.translation_key for spec in ctrl.motor_control_specs]
        assert len(motors) == len(set(motors)), code
        buttons = ctrl.controller_button_specs
        assert len({spec.key for spec in buttons}) == len(buttons), code
        for spec in buttons:
            confirm = spec.key.endswith("_save") or any(
                word in spec.key for word in ("factory_reset", "child_lock", "control_box_lock")
            )
            assert not confirm or spec.requires_confirmation and spec.hold is None, (code, spec.key)
        assert set(ctrl.execution.hold_controls or ()) <= set(ctrl.held_control_options)
        assert all(classify(bed.control_name(item)) is not None for item in ctrl._controls)


async def test_a_chair_whose_keys_are_sent_once_has_buttons_and_no_held_movement():
    with virtual_clock():
        ctrl, client = await connected("OVRM")
        assert ctrl.motor_control_specs == () and ctrl.held_control_options == ()
        for spec in ctrl.controller_button_specs:
            # The card would repeat a button placed with the motors.
            assert spec.card == CARD_UTILITY and spec.entity_registry_enabled_default
            await spec.press_fn(ctrl)
    assert sorted(hexes(client)) == ["6e01002493", "6e01002594"]


async def test_overwriting_a_memory_and_a_reset_cannot_skip_the_confirmation():
    with virtual_clock():
        ctrl, client = await connected("GXRM")
        saves = [s for s in ctrl.controller_button_specs if s.key.startswith("program_memory_")]
        assert saves and all(spec.enforce_confirmation for spec in saves)
        assert {int(s.key.rpartition("_")[2]) for s in saves} == ctrl.memory_slots_programmed_by_presets
        reset = "richmat_remote_factory_reset"
        assert reset not in ctrl.held_control_options and not ctrl.execution.hold_for(reset)
        with raises_key("richmat_remote_control"):
            await ctrl.hold_control(reset, 500)
    assert frames(client) == []


async def test_a_product_with_one_direction_gets_a_button_instead_of_a_cover():
    # W3RN draws its second Foot Up key as Down: only Up exists.
    with virtual_clock():
        ctrl, client = await connected("W3RN")
        assert "feet" not in {spec.translation_key for spec in ctrl.motor_control_specs}
        button = next(s for s in ctrl.controller_button_specs if s.key == "richmat_remote_foot_up")
        await button.press_fn(ctrl)
    assert set(hexes(client)) == {"6e01002695", "6e01006edd"}


async def test_startup_syncs_the_clock_and_asks_for_the_menus_in_app_order():
    now = datetime(2026, 12, 22, 21, 30, 45, tzinfo=ZoneInfo("Europe/Oslo"))
    with virtual_clock(), patch.object(bed.dt_util, "now", return_value=now):
        _ctrl, client = await connected("HNRN")
    assert [frame.hex() for frame in client.startup] == [
        "6e02010071",
        "6e200c0802016b2addf5010d", "6e200d080301380c16151e2d61",
        "6e2008060300009f",
        "6e08010178", "6e0a000179",
        "6e2008050100009c",
    ]


async def test_a_silent_bed_offers_no_light_page_or_alarm():
    with virtual_clock():
        ctrl, _client = await connected("A0RN", replies=())
        always, _ = await connected("PNRN", replies=())
        clock_button, _ = await connected("BCRM", replies=())
    assert ctrl.alarm_capability is None and not ctrl.supports_light_color_control
    assert ctrl.light_timer_options == []
    assert always.alarm_capability is not None and clock_button.alarm_capability is not None


async def test_a_bed_without_a_notifier_still_moves():
    with virtual_clock():
        ctrl, client = await connected("A6RN", notify=False)
        await ctrl.press("HeadUp", duration_ms=100)
    client.start_notify.assert_not_called()
    assert hexes(client) == ["6e01002493", "6e01006edd"]


async def test_another_service_is_refused_before_any_write():
    ctrl, client = controller("A6RN")
    client.services = (SimpleNamespace(uuid="0000180a-0000-1000-8000-00805f9b34fb", characteristics=[]),)
    with raises_key("richmat_remote_gatt"):
        await ctrl.start_notify()
    assert frames(client) == []


@pytest.mark.parametrize(
    "product,options,colors",
    [
        ("A6RN", 16, True),
        ("FNRN", 4, True),
        ("RNRN", 5, True),
        ("VARN", 16, False),
    ],
)
async def test_each_light_page_offers_its_own_controls(product, options, colors):
    with virtual_clock():
        ctrl, client = await connected(product)
        assert len(ctrl.light_timer_options) == options
        assert ctrl.supports_light_color_control is colors
        await ctrl.set_light_timer("Always On")
        if product == "RNRN":
            report = codec.record_20_len(4, 2, 2, (0, *(14400).to_bytes(2, "big")))
            client.receive(SimpleNamespace(uuid="rx"), bytearray(report))
            assert ctrl._coordinator.controller_state["light_timer_option"] == "4 hours"
        await ctrl.lights_off()
        if product in ("FNRN", "RNRN"):
            await ctrl.set_light_color((255, 165, 0))
            with pytest.raises(ValueError):
                await ctrl.set_light_color((1, 2, 3))
    sent = hexes(client)
    assert sent[0] == "6e0bffff77"
    # The page with eight fixed colors has no off key.
    assert ("6e010075e4" in sent) is (product in ("A6RN", "VARN"))


def request(**kwargs) -> AlarmRequest:
    return AlarmRequest(
        **{"enabled": True, "hour": 7, "minute": 30, "reference_time": datetime(2026, 12, 22, 2, 30, tzinfo=ZoneInfo("UTC")), **kwargs}
    )


async def test_repeat_alarms_are_written_disabled_deleted_and_read_back():
    with virtual_clock():
        ctrl, client = await connected("HNRN")
        capability = ctrl.alarm_capability
        assert capability.slots == 7 and capability.weekdays and capability.requires_slot
        await ctrl.configure_alarm(request(slot=1, wake_action="anti_snore", weekdays=(0, 1, 2, 3, 4)))
        await ctrl.configure_alarm(request(slot=1, wake_action="anti_snore", weekdays=(0,), enabled=False))
        await ctrl.configure_alarm(request(slot=3, enabled=False, time_provided=False))
        client.receive(
            SimpleNamespace(uuid="rx"),
            bytearray(codec.record_20_len(5, 1, 2, (2, 0, 6, 21, 0x45, 0x81))),
        )
    query = "6e2008050100009c"
    assert hexes(client) == [
        "6e200d05010101" + "00071e46f9" + "07", query,
        "6e200d05010101" + "00071e4680" + "8e", query,
        "6e200805020103a1", query,
    ]
    assert ctrl._coordinator.controller_state["alarms"] == [
        {"alarm": 2, "time": "06:21", "weekdays": ["monday"], "enabled": True, "wake_action": "zero_g"}
    ]


async def test_turning_off_another_remotes_alarm_keeps_its_settings():
    # The report's own record of this kind.
    stored = bytes.fromhex("0301062d008101000102")
    assert build_repeat_alarm(
        RepeatAlarm(3, 6, 45, 0, 0x81, stored[6:], kind=1), build=codec.record_20_len
    ) == bytes.fromhex("6e20110501010301062d00810100010262")
    with virtual_clock():
        ctrl, client = await connected("HNRN")
        client.receive(SimpleNamespace(uuid="rx"), bytearray(codec.record_20_len(5, 1, 2, stored)))
        off = request(slot=3, hour=6, minute=45, weekdays=(0,), wake_action="zero_g", enabled=False)
        await ctrl.configure_alarm(off)
    assert frames(client)[0][6:-1] == bytes.fromhex("0301062d008001000102")


async def test_a_single_alarm_counts_minutes_and_can_be_cancelled():
    now = datetime(2026, 12, 22, 2, 30, tzinfo=ZoneInfo("UTC"))
    with virtual_clock(), patch.object(bed.dt_util, "now", return_value=now):
        ctrl, client = await connected("A9RM")
        await ctrl.configure_alarm(request(wake_action="anti_snore"))
        client.receive(SimpleNamespace(uuid="rx"), bytearray.fromhex("6e07010177"))
        (reply,) = (s for s in ctrl.controller_state_sensor_specs if "alarm" in s.key)
        assert ctrl._coordinator.controller_state[str(reply.state_key)] == "added"
        await ctrl.configure_alarm(request(enabled=False))
    assert hexes(client) == ["6e052c009f", "6e060146bb", "6e05000073", "6e06000074"]


@pytest.mark.parametrize(
    "fields,extra",
    [
        ({"wake_action": "wake_up", "sound": "music_2"}, "01000002"),
        ({"wake_action": "none", "massage": True, "sound": "music_3"}, "00010003"),
        ({"wake_action": "none", "light": True}, "00000101"),
    ],
)
async def test_the_special_alarm_orders_position_vibration_light_sound(fields, extra):
    with virtual_clock():
        ctrl, client = await connected("QKRN")
        await ctrl.configure_alarm(request(slot=1, weekdays=(0,), **fields))
        with raises_key("richmat_remote_alarm_extras"):
            ctrl.validate_alarm(request(slot=1, wake_action="zero_g", light=True))
        written = frames(client)[0]
        client.receive(
            SimpleNamespace(uuid="rx"), bytearray(codec.record_20_len(5, 1, 2, written[6:-1]))
        )
    assert written.hex()[:26] == "6e2011050101" + "0100071eff81" + extra[:2]
    assert written[12:-1].hex() == extra and codec.is_valid(written)
    row = ctrl._alarm_rows()[0]
    assert row["wake_action"] == fields["wake_action"]
    assert (row["massage"], row["light"]) == (fields.get("massage", False), fields.get("light", False))


async def test_anti_snore_settings_need_the_sensor_name_and_keep_the_app_ranges():
    name = codec.record_20_len(6, 3, 2, (0, *b"HJ-1"))
    with virtual_clock():
        ctrl, client = await connected("HNRN", replies=(CLOCK, LIGHT, name))
        assert ctrl.supports_rmcontrol_anti_snore
        await ctrl.rmcontrol_anti_snore_switch(True)
        await ctrl.rmcontrol_anti_snore_config("count", 30)
        await ctrl.rmcontrol_anti_snore_config("time", 25)
        for mode, value in (("count", 0), ("count", 31), ("time", 12)):
            with raises_key("richmat_remote_anti_snore"):
                await ctrl.rmcontrol_anti_snore_config(mode, value)
    assert hexes(client) == [
        "6e2009060101000 1a0".replace(" ", ""), "6e200a0605010100 1ec3".replace(" ", ""),
        codec.record_20_len(6, 5, 1, (2, 0, 25)).hex(),
    ]


async def test_sides_are_kept_and_only_offered_where_the_app_has_them():
    single, _ = controller("A6RN")
    assert single.controller_select_specs == () and not single.supports_single_address_pairing
    two, _ = controller("KBRN")
    assert two.controller_select_specs[0].options == ("left", "right")
    with raises_key("richmat_remote_side"):
        two._select_side("both")
    two._select_side("right")
    again, _ = controller("KBRN")
    again.restore_persisted_app_state(two.persisted_app_state)
    assert again._side_value == 1
    with virtual_clock():
        nordic, _ = await connected("ACRN", route="n1")
        # Its keys carry no side there, so a side would only be shown.
        assert nordic.controller_select_specs == () and not nordic.supports_single_address_pairing
        with nordic.side_scope("right"), raises_key("richmat_remote_side"):
            await nordic.press("HeadUp")
    three = next(code for code, remote in app.products("longlife").items() if remote.sides == 3)
    assert bed_traits("longlife", three).single_address_native_both
    assert not bed_traits("longlife", "KBRN").single_address_native_both


# --- Setup ------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,product",
    [
        ("A6RN12345678", "A6RN"),
        ("a6rn1234", "A6RN"),
        ("200I-0001", "A8RM"),
        ("BRRM0001", "YGRM"),
        ("MPE_HJ006", "BNRM"),
        ("UaRM0001", "UARM"),
        # The app asks for these: a label code, a picture or which base it is.
        ("BED-0001", None),
        ("QRRM0001", None),
        ("MHRN0001", None),
        ("V9RM0001", None),
        (None, None),
    ],
)
def test_the_name_picks_the_product_the_app_would(name, product):
    for app_key in APPS:
        assert suggested_product(app_key, name) == product
        assert name is None or name == "a6rn1234" or scan_matches(app_key, name)
    assert suggested_product("longlife", "OTRM0001", russian=True) == "O0RM"


def test_products_only_one_brand_knows_stay_with_it():
    assert "VARN" in app.products("longlife") and "VARN" not in app.products("sleepmor")
    assert app.products("longlife")["CORN"].alarms and not app.products("sleepmor")["CORN"].alarms
    assert "FWRM" not in app.products("longlife") and "WFRM" not in app.products("longlife")
    assert app.choices("longlife")["HQRN"] == "HQRN (MHRN H158B with massage)"
    assert app.choices("longlife")["V9RM/split"] == "V9RM, split head base"


@pytest.mark.parametrize("app_key", APPS)
async def test_setup_asks_for_the_product_and_fills_in_the_name(hass, app_key):
    flow = setup_flow(hass, "A6RN0001")
    form, _ = await answer(flow, app_key)
    assert form["step_id"] == "profile_questions"
    assert suggested(form, const.CONF_PROTOCOL_VARIANT) == "A6RN"


@pytest.mark.parametrize(
    "app,product,shown",
    [
        ("longlife", "UARM", True),
        ("longlife", "MLRM", True),
        ("longlife", "A6RN", False),
        ("sleepmor", "UARM", True),
        ("sleepmor", "MLRM", False),
    ],
)
async def test_setup_explains_the_hardware_pairing(hass, app, product, shown):
    flow = setup_flow(hass)
    flow._discovery_info = None
    flow._manual_data |= {const.CONF_BED_TYPE: app, const.CONF_PROTOCOL_VARIANT: product}
    notes = await flow._new_bed_settings_notes(None)
    assert ("Pair" in notes["setup_note"]) is shown


@pytest.mark.parametrize("app_key", APPS)
async def test_the_factory_builds_each_app_offline(hass, app_key):
    coordinator = MagicMock(hass=hass, client=None, cancel_command=asyncio.Event(), position_started_at=None, controller_state={})
    coordinator.entry.data = {}
    built = await create_controller(coordinator, app_key, "A6RN", None)
    assert isinstance(built, bed.RemoteAppController) and built.supports_motor_control
    with pytest.raises(ValueError):
        await create_controller(coordinator, app_key, "FWRM", None)


def test_the_apps_stay_a_choice_and_never_question_a_configured_bed():
    advert = _make_service_info("A6RN0001", service_uuids=[codec.TRANSPORTS["w1"].service_uuid])
    found = detect_new_bed(advert)
    offered = {found.bed_type, *(found.ambiguous_types or ())}
    assert set(APPS) <= offered
    assert detect_bed_type(advert) not in APPS
    for configured, variant in (("galaxy", "A6RN"), ("richmat", "auto"), ("sleepmor", "A6RN")):
        result = recommend_profile({"bed_type": configured, "protocol_variant": variant}, advert, {})
        assert result is None or not set(APPS) & {result.suggested, *result.choices}


def test_chairs_and_the_basketball_stand_are_not_beds():
    assert bed_traits("longlife", "J2RN").kind is DeviceKind.SEAT
    assert bed_traits("sleepmor", "BSRM").kind is DeviceKind.LIFT
    assert bed_traits("sleepmor", "A6RN").kind is DeviceKind.BED


def _alarm_products() -> Iterator[str]:
    seen = set()
    for code, remote in app.products("longlife").items():
        if remote.alarms and remote.alarms not in seen:
            seen.add(remote.alarms)
            yield code


async def test_every_distinct_alarm_list_reaches_the_wire():
    with virtual_clock():
        for code in _alarm_products():
            ctrl, client = await connected(code)
            for action, key in app.alarm_codes(code, app.products("longlife")[code]).items():
                client.write_gatt_char.reset_mock()
                alarm = request(slot=1, weekdays=(0,), wake_action=action)
                ctrl.validate_alarm(alarm)
                await ctrl.configure_alarm(alarm)
                sent = frames(client)
                assert key == (sent[0][10] if ctrl._remote.repeat_alarm else sent[1][3]), (code, action)
