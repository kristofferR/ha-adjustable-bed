"""Typed product controls keep state, capabilities and physical side ownership."""

import asyncio
from dataclasses import FrozenInstanceError, replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.diagnostic import DiagnosticBedController
from custom_components.adjustable_bed.beds.entity_specs import (
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    build_position_number_spec,
)
from custom_components.adjustable_bed.const import BED_TYPE_DIAGNOSTIC, CONF_BED_TYPE, DOMAIN
from custom_components.adjustable_bed.entity_sweep import async_sweep_after_setup
from custom_components.adjustable_bed.number import (
    AdjustableBedControllerNumber,
    AdjustableBedLevelNumber,
    _number_entities_for,
)
from custom_components.adjustable_bed.number import (
    async_setup_entry as setup_numbers,
)
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideProxy,
)
from custom_components.adjustable_bed.select import (
    AdjustableBedControllerSelect,
    _select_entities_for,
)
from custom_components.adjustable_bed.select import (
    async_setup_entry as setup_selects,
)
from custom_components.adjustable_bed.switch import (
    AdjustableBedControllerSwitch,
    _switch_entities_for,
)


class ProductController(DiagnosticBedController):
    """Record commands and side context without simulating hardware feedback."""

    def __init__(self):
        super().__init__(MagicMock(address="test"))
        self.selects = True
        self.numbers = True
        self.complete = True
        self.calls = []
        self.fail = False

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            (
                ControllerSelectSpec(
                    "mood",
                    "mood_palette",
                    "mood_intent",
                    ("red", "blue"),
                    lambda ctrl, option: ctrl.set_mood_palette(option),
                ),
            )
            if self.selects
            else ()
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            (
                ControllerNumberSpec(
                    "speed",
                    "mood_speed",
                    "speed_intent",
                    0,
                    8,
                    1,
                    lambda ctrl, value: ctrl.set_mood_speed(value),
                ),
            )
            if self.numbers
            else ()
        )

    @property
    def has_dynamic_controller_entities(self):
        return True

    @property
    def controller_entity_discovery_complete(self):
        return self.complete

    async def set_mood_palette(self, option):
        await asyncio.sleep(0)
        if self.fail:
            raise OSError("write failed")
        self.calls.append(("palette", option, self.command_side))

    async def set_mood_speed(self, value):
        await asyncio.sleep(0)
        if self.fail:
            raise OSError("write failed")
        self.calls.append(("speed", value, self.command_side))


def runtime_for(hass, controller, side=None, entry=None):
    entry = entry or MockConfigEntry(domain=DOMAIN, data={CONF_BED_TYPE: BED_TYPE_DIAGNOSTIC})
    if hass.config_entries.async_get_entry(entry.entry_id) is None:
        entry.add_to_hass(hass)
    runtime = MagicMock()
    runtime.entry = entry
    runtime.entity_side = side
    runtime.controller_side = None
    runtime.device_info = {}
    runtime.has_massage = False
    runtime.disable_angle_sensing = True
    runtime.controller = controller
    runtime.capability_controller = controller
    runtime.controller_state = {}
    runtime.entity_unique_id.side_effect = lambda key: f"bed_{key}" + (f"_{side}" if side else "")
    lock = asyncio.Lock()

    async def execute(command, **kwargs):
        async with lock:
            live = runtime.controller
            with live.side_scope(side):
                await command(live)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    return runtime


def custom_entities(hass, runtime):
    return (
        next(
            entity
            for entity in _select_entities_for(hass, runtime)
            if isinstance(entity, AdjustableBedControllerSelect)
        ),
        next(
            entity
            for entity in _number_entities_for(hass, runtime)
            if isinstance(entity, AdjustableBedControllerNumber)
        ),
    )


async def test_metadata_and_unknown_state_do_not_infer_hardware(hass):
    controller = ProductController()
    runtime = runtime_for(hass, controller)
    select, number = custom_entities(hass, runtime)
    assert select.unique_id == "bed_controller_select_mood"
    assert select.options == ["red", "blue"]
    assert number.unique_id == "bed_controller_number_speed"
    assert (number.native_min_value, number.native_max_value, number.native_step) == (0, 8, 1)
    assert select.current_option is None
    assert number.native_value is None
    await select.async_select_option("blue")
    await number.async_set_native_value(3)
    assert select.current_option is None
    assert number.native_value is None
    assert controller.calls == [("palette", "blue", None), ("speed", 3, None)]
    runtime.controller_state.update(mood_intent="blue", speed_intent=3)
    assert (select.current_option, number.native_value) == ("blue", 3)
    with pytest.raises(FrozenInstanceError):
        controller.controller_select_specs[0].key = "changed"


@pytest.mark.parametrize("value", [True, -1, 9, 1.5, float("nan"), float("inf")])
async def test_invalid_numbers_reject_before_command(hass, value):
    runtime = runtime_for(hass, ProductController())
    _, number = custom_entities(hass, runtime)
    with pytest.raises(ServiceValidationError):
        await number.async_set_native_value(value)
    runtime.async_execute_controller_command.assert_not_awaited()
    runtime.controller_state["speed_intent"] = value
    assert number.native_value is None


async def test_invalid_select_rejects_before_command(hass):
    runtime = runtime_for(hass, ProductController())
    select, _ = custom_entities(hass, runtime)
    with pytest.raises(ServiceValidationError):
        await select.async_select_option("green")
    runtime.async_execute_controller_command.assert_not_awaited()
    runtime.controller_state["mood_intent"] = "green"
    assert select.current_option is None


@pytest.mark.parametrize("side", [None, "left", "right"])
async def test_reconnect_uses_live_spec_and_real_side_bound_methods(hass, side):
    offline = ProductController()
    runtime = runtime_for(hass, offline, side)
    select, number = custom_entities(hass, runtime)
    live = ProductController()
    runtime.controller = live
    await asyncio.gather(select.async_select_option("red"), number.async_set_native_value(2))
    assert offline.calls == []
    assert live.calls == [("palette", "red", side), ("speed", 2, side)]
    assert live.command_side is None
    assert runtime.controller_state == {}


@pytest.mark.parametrize("domain", ["select", "number"])
async def test_missing_live_capability_rejects_obsolete_entity(hass, domain):
    runtime = runtime_for(hass, ProductController())
    select, number = custom_entities(hass, runtime)
    live = ProductController()
    live.selects = live.numbers = False
    runtime.controller = live
    with pytest.raises(ServiceValidationError):
        if domain == "select":
            await select.async_select_option("red")
        else:
            await number.async_set_native_value(2)
    assert live.calls == []


@pytest.mark.parametrize("domain", ["select", "number"])
async def test_write_failure_does_not_create_optimistic_state(hass, domain):
    controller = ProductController()
    controller.fail = True
    runtime = runtime_for(hass, controller)
    select, number = custom_entities(hass, runtime)
    with pytest.raises(OSError, match="write failed"):
        if domain == "select":
            await select.async_select_option("red")
        else:
            await number.async_set_native_value(2)
    assert select.current_option is None
    assert number.native_value is None


@pytest.mark.parametrize("domain,key", [("select", "mood_intent"), ("number", "speed_intent")])
async def test_state_callbacks_watch_declared_key_and_unsubscribe(hass, domain, key):
    runtime = runtime_for(hass, ProductController())
    entities = custom_entities(hass, runtime)
    entity = entities[0 if domain == "select" else 1]
    entity.hass = hass
    unsubscribe = MagicMock()
    runtime.register_controller_state_callback.return_value = unsubscribe
    await entity.async_added_to_hass()
    state_callback = runtime.register_controller_state_callback.call_args.args[0]
    with patch.object(entity, "async_write_ha_state") as write:
        state_callback({"other": 2})
        write.assert_not_called()
        state_callback({key: 2})
        write.assert_called_once()
    await entity.async_will_remove_from_hass()
    unsubscribe.assert_called_once()


@pytest.mark.parametrize("domain", ["select", "number"])
async def test_late_capabilities_add_once_and_do_not_delete_pending_registry(hass, domain):
    controller = ProductController()
    controller.complete = False
    controller.selects = controller.numbers = False
    runtime = runtime_for(hass, controller)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        domain, DOMAIN, f"bed_controller_{domain}_old", config_entry=runtime.entry
    )
    hass.data[DOMAIN] = {runtime.entry.entry_id: runtime}
    add = MagicMock()
    module = f"custom_components.adjustable_bed.{domain}"
    with patch(f"{module}.entity_runtimes", return_value=[runtime]):
        await (setup_selects if domain == "select" else setup_numbers)(hass, runtime.entry, add)
    async_sweep_after_setup(hass, runtime.entry, (domain,))
    discover = runtime.register_controller_state_callback.call_args.args[0]
    assert registry.async_get(old.entity_id) is not None
    controller.selects = controller.numbers = True
    controller.complete = True
    discover({})
    discover({})
    await hass.async_block_till_done()
    # Nothing was built at setup; the late capability is added exactly once.
    assert add.call_count == 1
    assert len(add.call_args.args[0]) == 1
    assert registry.async_get(old.entity_id) is None


async def test_default_controller_removes_custom_controls_and_adds_none(hass):
    controller = DiagnosticBedController(MagicMock(address="test"))
    assert controller.controller_select_specs == ()
    assert controller.controller_number_specs == ()
    assert controller.light_level_min == 0
    runtime = runtime_for(hass, controller)
    assert _select_entities_for(hass, runtime) == []
    assert _number_entities_for(hass, runtime) == []


async def test_fractional_grid_preserves_original_valid_value(hass):
    controller = ProductController()
    spec = replace(controller.controller_number_specs[0], native_max_value=1, native_step=0.1)
    runtime = runtime_for(hass, controller)
    number = AdjustableBedControllerNumber(runtime, spec)
    with patch.object(
        ProductController, "controller_number_specs", new=property(lambda _: (spec,))
    ):
        await number.async_set_native_value(0.1 + 0.2)
    assert controller.calls == [("speed", 0.1 + 0.2, None)]


async def test_dynamic_child_numbers_preserve_paired_parent_position_sliders(hass):
    left = runtime_for(hass, ProductController(), "left")
    right = runtime_for(hass, ProductController(), "right", left.entry)
    coordinator = MagicMock(spec=PairedBedCoordinator)
    coordinator.children = {"left": left, "right": right}
    coordinator.device_info = {}
    coordinator.entity_unique_id.side_effect = lambda key: f"pair_{key}"
    coordinator.entry = left.entry
    hass.data[DOMAIN] = {left.entry.entry_id: coordinator}
    position = build_position_number_spec("back", max_value=68, unit="°")
    for runtime in (left, right):
        runtime.disable_angle_sensing = False
    add = MagicMock()
    with (
        patch(
            "custom_components.adjustable_bed.number.entity_runtimes", return_value=[left, right]
        ),
        patch(
            "custom_components.adjustable_bed.number._position_number_specs",
            return_value=(position,),
        ),
    ):
        await setup_numbers(hass, left.entry, add)
        left.register_controller_state_callback.call_args.args[0]({})
        right.register_controller_state_callback.call_args.args[0]({})
    all_ids = [entity.unique_id for call in add.call_args_list for entity in call.args[0]]
    assert all_ids.count("pair_back_position_both") == 1
    assert all_ids.count("bed_controller_number_speed_left") == 1
    assert all_ids.count("bed_controller_number_speed_right") == 1


@pytest.mark.parametrize("domain", ["select", "number"])
async def test_changed_live_domain_rejects_old_valid_value(hass, domain):
    runtime = runtime_for(hass, ProductController())
    select, number = custom_entities(hass, runtime)
    if domain == "select":
        live_spec = replace(runtime.controller.controller_select_specs[0], options=("blue",))
        attribute, replacement = "controller_select_specs", (live_spec,)
    else:
        live_spec = replace(runtime.controller.controller_number_specs[0], native_min_value=4)
        attribute, replacement = "controller_number_specs", (live_spec,)
    with (
        patch.object(ProductController, attribute, new=property(lambda _: replacement)),
        pytest.raises(ServiceValidationError),
    ):
        if domain == "select":
            await select.async_select_option("red")
        else:
            await number.async_set_native_value(2)
    assert runtime.controller.calls == []


@pytest.mark.parametrize("maximum", [6, 8])
async def test_floor_slider_has_positive_domain_and_separate_off(hass, maximum):
    class FloorController(ProductController):
        @property
        def supports_light_level_control(self):
            return True

        @property
        def light_level_min(self):
            return 1

        @property
        def light_level_max(self):
            return maximum

        async def set_light_level(self, level):
            if not 1 <= level <= maximum:
                raise ValueError("Invalid floor slider value")
            self.calls.append(("floor", level, self.command_side))

        async def lights_off(self):
            self.calls.append(("floor_off", 0, self.command_side))

    controller = FloorController()
    runtime = runtime_for(hass, controller)
    number = next(
        entity
        for entity in _number_entities_for(hass, runtime)
        if isinstance(entity, AdjustableBedLevelNumber)
    )
    assert (number.native_min_value, number.native_max_value) == (1, maximum)
    await number.async_set_native_value(1)
    await number.async_set_native_value(maximum)
    for invalid in (0, maximum + 1, 1.4, True, float("nan"), float("inf")):
        with pytest.raises(ServiceValidationError):
            await number.async_set_native_value(invalid)
    await runtime.async_execute_controller_command(lambda ctrl: ctrl.lights_off())
    assert controller.calls == [
        ("floor", 1, None),
        ("floor", maximum, None),
        ("floor_off", 0, None),
    ]


async def test_two_address_proxy_routes_only_selected_physical_child(hass):
    controllers = {side: ProductController() for side in ("left", "right")}
    children = {side: runtime_for(hass, controller) for side, controller in controllers.items()}
    parent = MagicMock(spec=PairedBedCoordinator)

    async def execute(command, *, side, **kwargs):
        await children[side].async_execute_controller_command(command, **kwargs)

    parent.async_execute_controller_command = AsyncMock(side_effect=execute)
    left = PairedSideProxy(parent, children["left"], "left")
    right = PairedSideProxy(parent, children["right"], "right")
    with patch(
        "custom_components.adjustable_bed.paired_coordinator.child_device_info", return_value={}
    ):
        select = AdjustableBedControllerSelect(left, controllers["left"].controller_select_specs[0])
        number = AdjustableBedControllerNumber(
            right, controllers["right"].controller_number_specs[0]
        )
    await select.async_select_option("blue")
    await number.async_set_native_value(4)
    assert [
        call.kwargs["side"] for call in parent.async_execute_controller_command.await_args_list
    ] == [
        "left",
        "right",
    ]
    assert controllers["left"].calls == [("palette", "blue", None)]
    assert controllers["right"].calls == [("speed", 4, None)]
    children["left"].controller_state["mood_intent"] = "blue"
    assert select.current_option == "blue"
    assert number.native_value is None


class SwitchController(DiagnosticBedController):
    """Declare one read-back switch and one assumed switch."""

    def __init__(self):
        super().__init__(MagicMock(address="test"))
        self.calls = []

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "lock",
                "child_lock",
                lambda ctrl, on: ctrl.set_lock(on),
                "lock_state",
                on_value="on",
            ),
            ControllerSwitchSpec("sensor", "motion_sensor", lambda ctrl, on: ctrl.set_sensor(on)),
        )

    async def set_lock(self, enabled):
        self.calls.append(("lock", enabled, self.command_side))

    async def set_sensor(self, enabled):
        self.calls.append(("sensor", enabled, self.command_side))


async def test_controller_switch_reads_state_or_assumes_last_command(hass):
    runtime = runtime_for(hass, SwitchController())
    readback, assumed = (
        entity
        for entity in _switch_entities_for(hass, runtime)
        if isinstance(entity, AdjustableBedControllerSwitch)
    )
    assert readback.unique_id == "bed_controller_switch_lock"
    assert readback.is_on is None and not readback.assumed_state
    runtime.controller_state = {"lock_state": "on"}
    assert readback.is_on is True
    runtime.controller_state = {"lock_state": "off"}
    assert readback.is_on is False
    await readback.async_turn_on()
    # A read-back switch waits for the bed instead of assuming the command took.
    assert readback.is_on is False

    assert assumed.is_on is None and assumed.assumed_state
    with patch.object(assumed, "async_write_ha_state"):
        await assumed.async_turn_off()
    assert assumed.is_on is False
    assert runtime.controller.calls == [("lock", True, None), ("sensor", False, None)]


async def test_controller_switch_rejects_withdrawn_setting(hass):
    runtime = runtime_for(hass, SwitchController())
    switch = next(
        entity
        for entity in _switch_entities_for(hass, runtime)
        if isinstance(entity, AdjustableBedControllerSwitch)
    )
    runtime.controller = DiagnosticBedController(MagicMock(address="test"))
    with pytest.raises(ServiceValidationError):
        await switch.async_turn_on()


async def test_diagnostic_controller_button_is_hidden_maintenance(hass):
    from homeassistant.const import EntityCategory

    from custom_components.adjustable_bed.beds.entity_specs import ControllerButtonSpec
    from custom_components.adjustable_bed.button import ControllerActionButton

    runtime = runtime_for(hass, SwitchController())
    spec = ControllerButtonSpec("refresh", "Refresh", AsyncMock(), translation_key="refresh")
    plain = ControllerActionButton(runtime, spec)
    hidden = ControllerActionButton(runtime, replace(spec, diagnostic=True))
    assert plain.entity_category is None and plain.entity_registry_enabled_default
    assert hidden.entity_category is EntityCategory.DIAGNOSTIC
    assert not hidden.entity_registry_enabled_default


async def test_local_controller_switch_applies_without_the_bed_link(hass):
    controller = SwitchController()
    applied = []
    spec = ControllerSwitchSpec(
        "child", "child_mode", AsyncMock(), "child_state", local_set_fn=applied.append
    )
    runtime = runtime_for(hass, controller)
    with patch.object(SwitchController, "controller_switch_specs", (spec,)):
        switch = AdjustableBedControllerSwitch(runtime, spec)
        await switch.async_turn_on()
    assert applied == [True]
    runtime.async_execute_controller_command.assert_not_called()


async def test_controller_switch_records_only_a_command_that_was_sent(hass):
    runtime = runtime_for(hass, SwitchController())
    _readback, assumed = (
        entity
        for entity in _switch_entities_for(hass, runtime)
        if isinstance(entity, AdjustableBedControllerSwitch)
    )
    # A STOP or replacing command settles the call without running it.
    runtime.async_execute_controller_command = AsyncMock(return_value=None)
    await assumed.async_turn_on()
    assert assumed.is_on is None
    runtime.async_execute_controller_command = AsyncMock(side_effect=asyncio.CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await assumed.async_turn_on()
    assert assumed.is_on is None


async def test_controller_switch_ignores_a_command_stop_cancelled_before_writing(hass):
    runtime = runtime_for(hass, SwitchController())
    _readback, assumed = (
        entity
        for entity in _switch_entities_for(hass, runtime)
        if isinstance(entity, AdjustableBedControllerSwitch)
    )
    cancelled = MagicMock()
    cancelled.cancel_event.is_set.return_value = True
    cancelled.frames_written = cancelled.frames_skipped = 0
    with patch(
        "custom_components.adjustable_bed.command_scheduler.current_command_context",
        return_value=cancelled,
    ):
        await assumed.async_turn_on()
    assert assumed.is_on is None


async def test_controller_switch_forgets_assumed_state_when_the_link_drops(hass):
    runtime = runtime_for(hass, SwitchController())
    _readback, assumed = (
        entity
        for entity in _switch_entities_for(hass, runtime)
        if isinstance(entity, AdjustableBedControllerSwitch)
    )
    assumed.hass = hass
    with patch.object(assumed, "async_write_ha_state"):
        await assumed.async_added_to_hass()
        (on_connection,) = (
            call.args[0] for call in runtime.register_connection_state_callback.call_args_list
        )
        await assumed.async_turn_on()
        on_connection(True)
        assert assumed.is_on is True
        runtime.last_disconnect_reason = "unexpected"
        on_connection(False)
    assert assumed.is_on is None


async def test_controller_switch_reads_a_cleared_or_mistyped_report_as_unknown(hass):
    runtime = runtime_for(hass, SwitchController())
    readback, _assumed = (
        entity
        for entity in _switch_entities_for(hass, runtime)
        if isinstance(entity, AdjustableBedControllerSwitch)
    )
    runtime.controller_state = {"lock_state": "on"}
    assert readback.is_on is True
    # A controller clears a connection-scoped setting on disconnect.
    runtime.controller_state = {"lock_state": None}
    assert readback.is_on is None
    runtime.controller_state = {"lock_state": False}
    assert readback.is_on is None


async def test_controller_switch_fills_its_name_template(hass):
    spec = ControllerSwitchSpec(
        "sync", "side_sync", AsyncMock(), translation_placeholders={"side": "Left"}
    )
    switch = AdjustableBedControllerSwitch(runtime_for(hass, SwitchController()), spec)
    assert switch.translation_placeholders == {"side": "Left"}


class ActionController(DiagnosticBedController):
    """Declare an app label, a memory save and an app preset."""

    def __init__(self):
        super().__init__(MagicMock(address="test"))

    @property
    def controller_button_specs(self):
        from custom_components.adjustable_bed.beds.catalog_buttons import (
            Kind,
            catalog_button,
            unique_buttons,
        )
        from custom_components.adjustable_bed.beds.entity_specs import ControllerButtonSpec
        from custom_components.adjustable_bed.card import memory_card

        return unique_buttons((
            ControllerButtonSpec("flat", "FLAT POSITION", AsyncMock()),
            ControllerButtonSpec(
                "program_memory_1",
                "Save M1",
                AsyncMock(),
                translation_key="program_memory_1",
                card=memory_card(1, save=True),
            ),
            catalog_button("relax", "RELAX MODE", AsyncMock(), kind=Kind.PRESET),
        ))


async def test_two_address_parent_offers_shared_app_actions_named_like_each_side(hass):
    """#1262: an app's actions reach the Dual Bed parent without a per-bed opt-in."""
    from custom_components.adjustable_bed.button import (
        ControllerActionButton,
        _combined_button_entities_for,
    )

    children = {side: runtime_for(hass, ActionController(), side) for side in ("left", "right")}
    parent = MagicMock(spec=PairedBedCoordinator)
    parent.children = children
    parent.entity_unique_id.side_effect = lambda key: f"pair_{key}"
    combined = {
        entity.unique_id: entity
        for entity in _combined_button_entities_for(parent, list(children.values()))
    }
    side = children["left"]
    for spec in side.capability_controller.controller_button_specs:
        both, own = combined[f"pair_{spec.key}_both"], ControllerActionButton(side, spec)
        assert (
            getattr(both, "_attr_name", None),
            both.translation_key,
            both.translation_placeholders,
            both.entity_category,
        ) == (
            getattr(own, "_attr_name", None),
            own.translation_key,
            own.translation_placeholders,
            own.entity_category,
        )


async def test_two_address_parent_keeps_one_button_per_key(hass):
    """An OCTO memory is both a shared description and an app action: one entity."""
    from collections import Counter

    from custom_components.adjustable_bed.beds.octo.controller import OctoController
    from custom_components.adjustable_bed.button import _combined_button_entities_for

    def octo():
        controller = OctoController(MagicMock(entry=MagicMock(data={})))
        controller._discovered_motor_count = 2
        controller._memory_count = 1
        controller._features_complete.set()
        return controller

    children = {side: runtime_for(hass, octo(), side) for side in ("left", "right")}
    parent = MagicMock(spec=PairedBedCoordinator)
    parent.children = children
    parent.entity_unique_id.side_effect = lambda key: f"pair_{key}"
    combined = _combined_button_entities_for(parent, list(children.values()))
    ids = Counter(entity.unique_id for entity in combined)
    assert {"pair_preset_memory_1_both", "pair_program_memory_1_both"} <= set(ids)
    assert max(ids.values()) == 1
    # The shared recall validates both sides' slots before either moves.
    recall = next(e for e in combined if e.unique_id == "pair_preset_memory_1_both")
    assert recall._spec is None
