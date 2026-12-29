"""DOCK 86 1.0.3 is the Richmat app's remote with 733 of its products.

``fixtures/richmat_app/dock86.json.gz`` holds the products of the accepted
report: their buttons, flags and the body part each motor picture shows.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.richmat_app.catalog import (
    ACTIONS,
    PRODUCTS,
    PROFILE_CHOICES,
    descriptors,
    scan_matches,
)
from custom_components.adjustable_bed.button import PairedBedCombinedMotorButton
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.detection import get_bed_type_options
from tests.test_controller_custom_entities import runtime_for
from tests.test_richmat_app import clocked as clocked
from tests.test_richmat_app import controller, written
from tests.test_richmat_app import coordinator as coordinator

FROZEN = json.loads(
    gzip.decompress((Path(__file__).parent / "fixtures/richmat_app/dock86.json.gz").read_bytes())
)
ITEMS, DOCK = FROZEN["items"], FROZEN["products"]
LISTS = {
    "motorList": "0x115f3",
    "memoryList": "0x1230d",
    "massageList": "0xeea5",
    "richmatAlarmList": "0xe18b",
    "versionOneMotorList": "0xd8cf",
    "versionOneMemoryList": "0xdd2d",
    "versionOneMassageList": "0xf761",
    "versionOneAlarmList": "0x108d9",
    "snoreList": "0xe5e9",
}
# The part each picture shows, and the cover it names.
PARTS = {
    "head": {"head"},
    "foot": {"feet"},
    "head and foot together": {"head_feet"},
    "pillow": {"pillow"},
    # A second lumbar motor with the same picture is numbered.
    "lumbar": {"lumbar", "richmat_app_lumbar2"},
    "lumbar 1": {"lumbar"},
    "lumbar 2": {"richmat_app_lumbar2"},
    "left head": {"left_head"},
    "right head": {"right_head"},
    "left and right head together": {"both_heads"},
    "second head (mirrored head drawing)": {"lp_control_second_head"},
    "whole bed level (flat figure on a flat bed)": {"bed_height"},
    "whole bed level (flat figure on a sectioned bed)": {"bed_height"},
    "whole bed tilt, head end high": {"head_end_tilt"},
    "whole bed tilt, head end high (sectioned bed)": {"head_end_tilt"},
    "whole bed tilt, foot end high": {"foot_end_tilt"},
    "whole bed tilt, foot end high (sectioned bed)": {"foot_end_tilt"},
    "tilt": {"tilt"},
    "all motors (three up arrows)": {"richmat_app_all_motor"},
    "unclear: raised back with an up arrow over the legs": {
        "richmat_app_all_motor", "richmat_app_tilt2",
    },
}
LOCK = "richmat_app_caf751"
UP_ONLY = {
    "6CRM", "6DRM", "AERM", "AFRM", "AGRM", "ELRN", "GRRM", "M6RM", "U8RM", "V5RM", "V6RM", "VARM",
}


def test_every_product_has_the_same_buttons_as_in_the_richmat_app():
    assert len(DOCK) == 733 and DOCK.keys() <= set(PROFILE_CHOICES)
    for code, product in DOCK.items():
        for name, selector in LISTS.items():
            ours = [ACTIONS[detail] for detail in descriptors(PRODUCTS[code], selector)]
            assert [
                [
                    action["enum"].removeprefix("deviceFunction").removeprefix("Item"),
                    action["short"], action["long"],
                ]
                for action in ours
            ] == [ITEMS[index] for index in product.get(name, ())], (code, name)


def test_every_product_offers_each_key_its_page_draws(coordinator):
    for code, product in DOCK.items():
        ctrl = controller(coordinator, code)
        ctrl.features = {"strip", "groove", "cold_warm", "therapy"}
        offered = set()
        for detail in ctrl._allowed():
            offered.add(ACTIONS[detail]["short"])
            if ctrl._saves(detail):
                offered.add(ACTIONS[detail]["long"])
        # The music lock tap is refused for every Richmat speaker.
        assert set(product["keys"]) - {0xD9} <= offered, code


def test_every_motor_is_named_after_its_picture(coordinator):
    for code, product in DOCK.items():
        parts = {
            (ITEMS[int(index)][0], ITEMS[int(index)][1]): part
            for index, part in product["parts"].items()
        }
        ctrl = controller(coordinator, code)
        for spec, (_menu, up, down, *_) in zip(
            ctrl.motor_control_specs, ctrl.route["motors"], strict=True
        ):
            action = ACTIONS[str(up)]
            part = parts[(action["enum"].removeprefix("deviceFunctionItem"), action["short"])]
            assert spec.translation_key in PARTS[part], (code, part)
            assert spec.translation_key != "richmat_app_lumbar2" or "lumbar" in {
                other.translation_key for other in ctrl.motor_control_specs
            } or part == "lumbar 2", code
            assert spec.opens_only is (ACTIONS[str(down)]["enum"] == "deviceFunctionItemNone")


def test_every_motor_without_a_down_button_only_opens(hass, coordinator):
    # Key 00 is the app's blank cell, so nothing may offer or send it.
    for code in UP_ONLY:
        ctrl = controller(coordinator, code)
        runtime = runtime_for(hass, ctrl)
        blank = {
            f"richmat_app_{detail}"
            for row in ctrl.route["motors"] for detail in row[1:3]
            if ACTIONS[str(detail)]["short"] == 0
        }
        covers = [
            AdjustableBedCover(runtime, _build_cover_description(spec))
            for spec in ctrl.motor_control_specs if spec.opens_only
        ]
        assert blank and covers
        for cover in covers:
            assert cover.supported_features == CoverEntityFeature.OPEN | CoverEntityFeature.STOP
        assert not blank & set(ctrl.held_control_options)
        assert not blank & {spec.key for spec in ctrl.controller_button_specs}


async def test_a_blank_key_is_refused_and_up_still_moves(coordinator, clocked):
    ctrl = controller(coordinator, "AERM")
    spec = next(spec for spec in ctrl.motor_control_specs if spec.opens_only)
    with pytest.raises(ValueError):
        await spec.close_fn(ctrl)
    assert written(ctrl) == []
    await spec.open_fn(ctrl)
    sent = written(ctrl)
    assert set(sent[:-1]) == {sent[0]} and sent[-1] == "6e01006edd"
    assert sent[0] != "6e0100006f"


@pytest.mark.parametrize(("left", "right"), [("AERM", "AERM"), ("AERM", "BGRM"), ("BGRM", "AERM")])
async def test_a_pairs_down_button_stays_but_is_unavailable(coordinator, left, right):
    controllers = {side: controller(coordinator, product) for side, product in (("left", left), ("right", right))}
    pair = MagicMock(children={
        side: MagicMock(controller_side=None, capability_controller=ctrl)
        for side, ctrl in controllers.items()
    })
    one_way = {spec.key for ctrl in controllers.values() for spec in ctrl.motor_control_specs if spec.opens_only}
    assert one_way
    for key in one_way:
        spec = next(spec for spec in controllers["left"].motor_control_specs if spec.key == key)
        up, down = (PairedBedCombinedMotorButton(pair, spec, way) for way in ("up", "down"))
        assert up.available and not down.available
        with pytest.raises(ServiceValidationError):
            await down.async_press()
    pair.async_execute_controller_command.assert_not_called()
    coordinator.client.write_gatt_char.assert_not_awaited()


def test_the_lock_button_asks_first(coordinator):
    lockable = {
        code for code, product in DOCK.items()
        if any(ITEMS[index][0] == "ControlBoxLock" for index in product.get("motorList", ()))
    }
    assert lockable >= {"DDRN", "FBRN", "FMRM", "FNRM", "GWRN", "H2RN", "MGRN", "N3RN"}
    for code in lockable:
        (lock,) = (
            spec for spec in controller(coordinator, code).controller_button_specs
            if spec.key == LOCK
        )
        assert lock.requires_confirmation and lock.enforce_confirmation and lock.hold is None, code


async def test_the_smart_lock_is_a_confirmed_button_and_the_reported_state(coordinator, clocked):
    smart = {code for code, product in DOCK.items() if "smart_lock" in product["flags"]}
    assert smart == {"A5RN", "AFRN", "CFRM"}
    assert controller(coordinator, "7IRM").controller_state_binary_sensor_specs == ()
    for code in sorted(smart):
        coordinator.client.write_gatt_char.reset_mock()
        ctrl = controller(coordinator, code)
        (state,) = ctrl.controller_state_binary_sensor_specs
        (lock,) = (spec for spec in ctrl.controller_button_specs if spec.key == LOCK)
        assert lock.requires_confirmation and lock.enforce_confirmation
        await lock.press_fn(ctrl)
        assert written(ctrl) == ["6e010084f3"]
        for frame, locked in (("6e23018416", True), ("6e23008415", False)):
            ctrl._notification(ctrl._current_link(), None, bytearray.fromhex(frame))
            assert coordinator.controller_state[str(state.state_key)] is locked


def test_the_light_therapy_timer_is_hidden_on_two_products():
    therapy = {code for code, product in DOCK.items() if "light_therapy" in product["flags"]}
    assert therapy == {"HKRN", "HYRN", "KFRN", "LGRN", "LQRN", "LURN"}
    assert {
        code for code in therapy if PRODUCTS[code]["therapy"]["timer_widget_product_gate"]
    } == therapy - {"LQRN", "LURN"}


def test_setup_finds_the_app_by_its_name_and_its_scan_words():
    labels = {option["value"]: option["label"] for option in get_bed_type_options()}
    assert "DOCK 86" in labels["richmat_app"]
    for word in (
        "QRRM", "COOL", "MPE_", "209A05", "208A14", "200U", "FC200", "200I", "400I", "800I",
        "L&P-", "L&P ", "Luffabenz",
    ):
        assert scan_matches(f"x{word}1")
