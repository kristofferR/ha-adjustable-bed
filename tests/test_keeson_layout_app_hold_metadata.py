"""Approved flat hold metadata; admission races remain a separate root dependency."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.adjustable_bed.bed_traits import bed_traits
from custom_components.adjustable_bed.beds.entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
)
from custom_components.adjustable_bed.beds.keeson.layout_app import AppController
from custom_components.adjustable_bed.beds.serta_mp_remote import SertaMPRemoteController
from custom_components.adjustable_bed.button import (
    ControllerActionButton,
    _combined_motor_buttons_for,
)
from custom_components.adjustable_bed.const import BED_TYPE_SERTA_MP_REMOTE
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.profiles.keeson import APP_LAYOUTS, app_profile

from .test_keeson_layout_app import coordinator

# A concurrent two-address pair; only its size matters for hold routing.
PAIR_CHILDREN = {side: SimpleNamespace(bed_type="tempur_curve") for side in ("left", "right")}


def entity_runtime():
    return SimpleNamespace(
        controller_side=None, capability_controller=None,
        entity_side="left",
        device_info={},
        name="App left",
        entity_unique_id=lambda key: "left_" + key,
        async_execute_controller_command=AsyncMock(),
    )


@pytest.mark.parametrize(
    "app,layout", [(app, layout) for app, layouts in APP_LAYOUTS.items() for layout in layouts]
)
def test_source_owned_specs_project_flat_metadata_and_keep_side(app, layout):
    ctrl = AppController(coordinator(), app_profile(app, layout))
    runtime = entity_runtime()
    # The card adds no release delay; MX release queries are controller-owned.
    delay = 0
    source_actions = {action.key: action for action in ctrl.profile.actions}
    for spec in ctrl.controller_button_specs:
        button = ControllerActionButton(runtime, spec)
        attrs = button.extra_state_attributes
        assert attrs["bed_side"] == "left"
        if app == "qplus_app" and spec.key == "reset":
            assert spec.hold is None
            assert spec.enforce_confirmation and spec.confirmed_press_fn is not None
            assert attrs == {"bed_side": "left", "requires_confirmation": True}
        elif spec.key in source_actions and source_actions[spec.key].mode in ("held", "held_zeros"):
            assert spec.hold == ControllerHoldSpec(spec.key, 0, delay)
            assert attrs == {
                "bed_side": "left",
                "held_control": spec.key,
                "hold_start_delay_ms": 0,
                "hold_release_delay_ms": delay,
                # A motor row's app action is pressed, never a timed motor move.
                **({"timed_move": False} if spec.card.role is not None else {}),
            }
            assert attrs["held_control"] in ctrl.held_control_options
        else:
            assert spec.hold is None
            assert attrs == {"bed_side": "left"}
    for spec in ctrl.motor_control_specs:
        cover = AdjustableBedCover(runtime, _build_cover_description(spec))
        up, down = ("head_up", "head_down") if spec.key == "back" else ("foot_up", "foot_down")
        assert cover.entity_description.hold == ControllerMotorHoldSpec(
            up, down, 0, delay, stop_scope="side"
        )
        assert cover.extra_state_attributes == {
            "bed_side": "left",
            "held_control_up": up,
            "held_control_down": down,
            "hold_start_delay_ms": 0,
            "hold_release_delay_ms": delay,
            "held_stop_scope": "side",
        }


def test_serta_local_angle_hold_metadata_is_distinct_from_remote_motor_keys():
    ctrl = SertaMPRemoteController(coordinator())
    ctrl.static_traits = bed_traits(BED_TYPE_SERTA_MP_REMOTE)
    for axis in ("head", "foot"):
        for direction in ("up", "down"):
            key = f"{axis}_target_{direction}"
            spec = next(s for s in ctrl.controller_button_specs if s.key == key)
            assert spec.hold == ControllerHoldSpec(key, 0, 0)
            assert key in ctrl.held_control_options
    assert next(s for s in ctrl.motor_control_specs if s.key == "back").hold.up_control == "head_up"


async def test_mixed_layout_parent_shares_hold_metadata_and_keeps_finite_press(monkeypatch):
    left = AppController(coordinator(), app_profile("qplus_app", "M2"))
    right = AppController(coordinator(), app_profile("qplus_app", "MX"))
    parent = MagicMock(
        pair_id="pair", device_info={}, children=PAIR_CHILDREN, connection_mode="concurrent"
    )
    parent.async_execute_controller_command = AsyncMock()
    runtimes = [
        SimpleNamespace(controller_side=None, capability_controller=ctrl, bed_type="qplus_app") for ctrl in (left, right)
    ]
    parent.children = dict(zip(("left", "right"), runtimes, strict=True))
    timed_move = AsyncMock()
    monkeypatch.setattr("custom_components.adjustable_bed.services._async_timed_move", timed_move)
    buttons = _combined_motor_buttons_for(parent, runtimes)
    assert len(buttons) == 4
    for button in buttons:
        # Equal card metadata; each side's controller owns its own P1 zero or
        # MX query release, so the combined hold stays protocol-correct.
        assert button.extra_state_attributes["hold_release_delay_ms"] == 0
        await button.async_press()
        timed_move.assert_awaited_with(
            [(parent, "both")], button._motor_key, button._direction, 1000
        )
    assert (
        _combined_motor_buttons_for(
            parent, [runtimes[0], SimpleNamespace(controller_side=None, capability_controller=None)]
        )
        == []
    )


def test_parent_hold_intersection_is_direction_specific_and_requires_all_sides():
    ctrl = AppController(coordinator(), app_profile("tempur_curve"))
    left = ctrl.motor_control_specs[0]
    right = replace(left, hold=replace(left.hold, up_control="different_up"))
    parent = MagicMock(
        pair_id="pair", device_info={}, children=PAIR_CHILDREN, connection_mode="concurrent"
    )

    def sides(specs):
        return [
            SimpleNamespace(
                controller_side=None, capability_controller=SimpleNamespace(
                    supports_motor_control=True,
                    has_discrete_motor_control=False,
                    motor_control_specs=(spec,),
                    shown_motor_control_specs=(spec,),
                ),
                bed_type="tempur_curve",
            )
            for spec in specs
        ]

    runtimes = sides((left, right))
    parent.children = dict(zip(("left", "right"), runtimes, strict=True))
    buttons = _combined_motor_buttons_for(parent, runtimes)
    up = next(b for b in buttons if b._direction == "up")
    down = next(b for b in buttons if b._direction == "down")
    assert "held_control" not in up.extra_state_attributes
    assert down.extra_state_attributes["held_control"] == "head_down"
    assert down.extra_state_attributes["hold_release_delay_ms"] == 0
    runtimes = sides((left, replace(left, hold=None)))
    parent.children = dict(zip(("left", "right"), runtimes, strict=True))
    buttons = _combined_motor_buttons_for(parent, runtimes)
    assert len(buttons) == 2
    assert all("held_control" not in b.extra_state_attributes for b in buttons)


def test_legacy_entities_without_optional_hold_keep_base_attributes():
    runtime = entity_runtime()
    # Use the real defaulted spec for action projection and a duck description
    # for the older cover-description shape that predates the optional field.
    button = ControllerActionButton(runtime, ControllerButtonSpec("legacy", "Legacy", AsyncMock()))
    assert button.extra_state_attributes == {"bed_side": "left"}
    ctrl = AppController(coordinator(), app_profile("tempur_curve"))
    cover = AdjustableBedCover(
        runtime, replace(_build_cover_description(ctrl.motor_control_specs[0]), hold=None)
    )
    assert cover.extra_state_attributes == {"bed_side": "left"}


async def test_sequential_parent_with_identical_capabilities_keeps_only_finite_fallback():
    ctrl = AppController(coordinator(), app_profile("tempur_curve"))
    parent = MagicMock(pair_id="pair", device_info={}, children={}, connection_mode="sequential")
    parent.async_execute_controller_command = AsyncMock()
    runtimes = [
        SimpleNamespace(controller_side=None, capability_controller=ctrl, bed_type="qplus_app")
    ] * 2
    parent.children = dict(zip(("left", "right"), runtimes, strict=True))
    buttons = _combined_motor_buttons_for(parent, runtimes)
    assert len(buttons) == 4
    assert all("held_control" not in button.extra_state_attributes for button in buttons)
    with patch(
        "custom_components.adjustable_bed.services._async_timed_move", new=AsyncMock()
    ) as timed_move:
        await buttons[0].async_press()
    timed_move.assert_awaited_once_with(
        [(parent, "both")], buttons[0]._motor_key, buttons[0]._direction, 1000
    )


def test_legacy_entity_without_base_attribute_dictionary_does_not_break_projection():
    runtime = entity_runtime()
    runtime.entity_side = None
    button = ControllerActionButton(runtime, ControllerButtonSpec("legacy", "Legacy", AsyncMock()))
    assert button.extra_state_attributes == {}
    ctrl = AppController(coordinator(), app_profile("tempur_curve"))
    cover = AdjustableBedCover(
        runtime, replace(_build_cover_description(ctrl.motor_control_specs[0]), hold=None)
    )
    assert not cover.extra_state_attributes
