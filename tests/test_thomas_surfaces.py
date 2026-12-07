"""Frozen stock surface bindings and their controller dispatch."""

import gzip
import json
from pathlib import Path

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.richmat_mh import protocol, thomas
from custom_components.adjustable_bed.profiles.richmat_thomas import LAYOUTS, WAIST_ONLY
from tests.hold_lease_wire import virtual_clock
from tests.test_richmat_thomas import RELEASE, build, connect, frames, receiver, replies

with gzip.open(
    Path(__file__).parent / "fixtures" / "richmat_thomas_surface_frames.json.gz", "rt"
) as fixture:
    _FRAMES = json.load(fixture)


def test_all_stock_selectors_have_layouts():
    assert len(_FRAMES) == 540
    assert set(LAYOUTS) == set(_FRAMES) | {WAIST_ONLY}
    assert thomas.load_model("qrrm") is None
    model = thomas.load_model("2i")
    assert model is not None and all(control.route != "C" for control in model.controls)


@pytest.mark.parametrize(
    "selector,route,expected",
    [
        pytest.param(selector, route, expected, id=f"{selector}-{route}")
        for selector, surfaces in _FRAMES.items()
        for route, expected in surfaces.items()
    ],
)
def test_surface_bindings_match_frozen_frames(selector, route, expected):
    model = thomas.load_model(selector)
    assert model is not None
    motor, memory, massage = set(), set(), set()
    for control in model.controls:
        if control.route != route:
            continue
        literal = protocol.control_frame(control.code).hex()
        if control.area in ("motor", "motor_btn"):
            assert control.keep_ms == (100 if control.area == "motor" else 0)
            motor.add(literal)
        elif control.area == "memory":
            memory.add(literal)
        else:
            assert control.area == "massage"
            massage.add(literal)
    surface = LAYOUTS[selector].surface(route)
    for key in ("lock_direct", "lock_tap", "sync", "light_off"):
        if (code := surface.button(key)) is not None:
            motor.add(protocol.control_frame(code).hex())
    if surface.combined_up is not None:
        motor.add(protocol.control_frame(surface.combined_up).hex())
    if surface.factory_reset is not None:
        memory.add(protocol.control_frame(surface.factory_reset).hex())
    assert (motor, memory, massage) == tuple(set(literals) for literals in expected)


@pytest.mark.parametrize(
    "selector,led,under_bed",
    [("a5rn", True, True), ("bfrn", True, False), ("hxrm", False, True)],
)
async def test_motor_view_lights_follow_the_selector(selector, led, under_bed):
    client = receiver()
    _, controller = await build(client, model=selector)
    await connect(controller)
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    assert ("richmat_mh_50" in buttons) is led
    assert controller.supports_light_toggle_control is under_bed
    client.write_gatt_char.reset_mock()
    expected = []
    with virtual_clock():
        if led:
            await buttons["richmat_mh_50"].press_fn(controller)
            expected += ["6e010050bf", RELEASE]
        if under_bed:
            await controller.lights_toggle()
            expected += ["6e01003cab", RELEASE]
        if selector == "hxrm":
            # The motor tab hides the off widget even though its function byte is present.
            with pytest.raises(ServiceValidationError):
                await controller.lights_off()
    assert frames(client) == expected


async def test_standard_motor_selector_changes_later_gestures_without_a_write():
    client = receiver()
    _, controller = await build(client, model="burn")
    await connect(controller)
    assert controller.motor_mode_options == ("left", "right")
    client.write_gatt_char.reset_mock()
    await controller.set_motor_mode("right")
    assert frames(client) == []
    with virtual_clock():
        await controller.move_axis("head", "up")
    assert frames(client) == ["6e01012494"] * 3 + ["6e01016ede"]


@pytest.mark.parametrize(
    "selector,method,literal",
    [
        ("j7rm", "lights_off", "6e010075e4"),
        ("ddrn", "toggle_child_lock", "6e010084f3"),
    ],
)
async def test_motor_tab_buttons_send_tap_then_end(selector, method, literal):
    client = receiver()
    _, controller = await build(client, model=selector)
    await connect(controller)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await getattr(controller, method)()
    assert frames(client) == [literal, RELEASE]


async def test_earm_movie_and_yoga_have_distinct_save_buttons():
    client = receiver()
    _, controller = await build(client, model="earm")
    await connect(controller)
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    movie, yoga = buttons["richmat_mh_64"], buttons["richmat_mh_f1"]
    assert (movie.name, yoga.name) == ("Save Movie", "Save Yoga")
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await movie.press_fn(controller)
        await yoga.press_fn(controller)
    assert frames(client) == ["6e010064d3", RELEASE, "6e0100f160", RELEASE]


async def test_massage_off_can_share_the_ten_minute_timer_frame():
    client = receiver()
    _, controller = await build(client, model="a7rn")
    await connect(controller)
    assert controller.massage_timer_options == [10, 20, 30]
    off = next(spec for spec in controller.controller_button_specs if spec.key == "richmat_mh_5f")
    assert off.name == "Massage off"
    assert off.entity_registry_enabled_default
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.set_massage_timer(10)
        await off.press_fn(controller)
    assert frames(client) == ["6e01005fce", RELEASE] * 2


async def test_other_ver2_selectors_keep_the_first_typed_map():
    client = receiver()
    replies(client, version="6e900002ff")
    _, controller = await build(client, model="7irm")
    await connect(controller)
    assert controller.route == "C"
    assert controller.motor_mode_options == ("mode1", "mode2", "mode3")
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.set_motor_mode("mode3")
        await controller.move_axis("lumbar", "up")
        await controller.program_memory(5)
    assert frames(client) == [
        "6e881c0012", "6e01003fae", "6e01003fae", "6e01003fae", RELEASE,
        "6e0100f564", RELEASE,
    ]


async def test_fgrm_music_massage_key_is_a_disabled_massage_control():
    client = receiver()
    _, controller = await build(client, model="fgrm")
    await connect(controller)
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    key = buttons["richmat_mh_d6"]
    # The speaker key takes its shared name and the massage section, and starts disabled.
    assert (key.name, key.card.section) == ("Music massage mode", "massage")
    assert not key.entity_registry_enabled_default
