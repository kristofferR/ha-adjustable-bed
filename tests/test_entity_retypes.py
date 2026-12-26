"""A retyped entity keeps its object ID and the user's settings."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.const import (
    BED_TYPE_KAIDI,
    BED_TYPE_OCTO,
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    DOMAIN,
)
from custom_components.adjustable_bed.entity_retypes import (
    ISSUE_PREFIX,
    async_carry_over_retyped_entities,
    async_retyped_entities_built,
)
from custom_components.adjustable_bed.entity_sweep import EntityLedger
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.state_keys import massage_intensity

ADDRESS = "AA:BB:CC:DD:EE:01"
# What the platforms build: the light and the shared massage timer.
BUILT = frozenset(
    {("light", f"{ADDRESS}_under_bed_lights"), ("select", f"{ADDRESS}_massage_timer")}
)
NIGHT_LIGHT = {
    "automation": {
        "alias": "Night light",
        "trigger": {"platform": "event", "event_type": "test"},
        "action": {
            "action": "switch.turn_on",
            "target": {"entity_id": "switch.bed_under_bed_lights"},
        },
    }
}


def _runtime(bed_type: str = "keeson", suffix: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        bed_type=bed_type,
        capability_controller=None,
        entity_unique_id=lambda key: f"{ADDRESS}_{key}{suffix}",
    )


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Bed", data={"address": ADDRESS})
    entry.add_to_hass(hass)
    return entry


def _row(
    registry: er.EntityRegistry, entry: MockConfigEntry, domain: str, key: str, object_id: str
) -> er.RegistryEntry:
    return registry.async_get_or_create(
        domain, DOMAIN, f"{ADDRESS}_{key}", config_entry=entry, suggested_object_id=object_id
    )


async def test_light_takes_over_the_switch_with_the_users_settings(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    area = ar.async_get(hass).async_create("Bedroom")
    label = lr.async_get(hass).async_create("Night")
    registry.async_update_entity(
        old.entity_id,
        name="Glow",
        icon="mdi:lamp",
        area_id=area.id,
        labels={label.label_id},
        aliases=["bed glow"],
        disabled_by=er.RegistryEntryDisabler.USER,
        hidden_by=er.RegistryEntryHider.USER,
    )
    registry.async_update_entity_options(old.entity_id, "conversation", {"should_expose": False})
    registry.async_update_entity(old.entity_id, categories={"automation": "lighting"})

    async_carry_over_retyped_entities(hass, entry, _runtime())

    assert registry.async_get("switch.bed_under_bed_lights") is None
    new = registry.async_get("light.bed_under_bed_lights")
    assert new is not None
    assert new.unique_id == f"{ADDRESS}_under_bed_lights"
    assert (new.name, new.icon, new.area_id) == ("Glow", "mdi:lamp", area.id)
    assert new.labels == {label.label_id}
    assert list(new.aliases) == ["bed glow"]
    assert new.disabled_by is er.RegistryEntryDisabler.USER
    assert new.hidden_by is er.RegistryEntryHider.USER
    assert new.options["conversation"] == {"should_expose": False}
    assert new.categories == {"automation": "lighting"}

    # A second run, or a fresh install, changes nothing.
    async_carry_over_retyped_entities(hass, entry, _runtime())
    assert [e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)] == [
        "light.bed_under_bed_lights"
    ]


@pytest.mark.parametrize(
    ("product", "old", "new"),
    [
        ("GVRM", "button.preset_memory_1", "button.preset_tv"),
        ("GVRM", "button.preset_memory_2", "button.preset_zero_g"),
        ("BERM", "button.smart_base_motor_4_down", "cover.motor_4"),
        ("R2RM", "button.preset_memory_1", "button.preset_memory_1"),
    ],
)
async def test_smart_base_buttons_follow_what_the_app_draws(
    hass: HomeAssistant, product: str, old: str, new: str
) -> None:
    from tests.test_smart_base import controller

    registry = er.async_get(hass)
    entry = _entry(hass)
    domain, key = old.split(".")
    _row(registry, entry, domain, key, "bed_old")
    runtime = _runtime("smart_base")
    runtime.capability_controller, _ = controller(product=product)
    async_carry_over_retyped_entities(hass, entry, runtime)
    (row,) = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert f"{row.domain}.{row.unique_id.removeprefix(f'{ADDRESS}_')}" == new
    assert row.entity_id.endswith(".bed_old")


@pytest.mark.parametrize("layout", ["ONRM", "THRM"])
@pytest.mark.parametrize("color", [False, True])
async def test_maxprime_light_button_becomes_the_light_control_the_bed_gets(
    hass: HomeAssistant, layout: str, color: bool
) -> None:
    from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, _should_add_button
    from custom_components.adjustable_bed.light import _light_entities_for
    from tests.test_maxprime import controller

    ctrl, coordinator = controller(layout, wire="RAW")
    ctrl.restore_persisted_app_state({"wire": "RAW", "known_light": color})
    coordinator.capability_controller = ctrl
    coordinator.entity_unique_id = lambda key: f"{ADDRESS}_{key}"
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = f"maxprime_{layout.lower()}_11_raw"
    _row(registry, entry, "button", old, "bed_underbed_light_on_off")
    runtime = _runtime(BED_TYPE_RICHMAT_CLASSIC_APPS)
    runtime.capability_controller = ctrl
    async_carry_over_retyped_entities(hass, entry, runtime)

    (row,) = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert row.entity_id.split(".")[1] == "bed_underbed_light_on_off"
    if color:
        ctrl._receive.menu.add("light")  # The first report of the new connection.
        built = {light.unique_id for light in _light_entities_for(hass, coordinator)}
    else:
        built = {
            f"{ADDRESS}_{description.key}" for description in BUTTON_DESCRIPTIONS
            if _should_add_button(description, ctrl, False)
        }
    assert (row.domain, row.unique_id in built) == ("light" if color else "button", True)


async def test_octo_keeps_its_switch(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    async_carry_over_retyped_entities(hass, entry, _runtime(BED_TYPE_OCTO))
    assert registry.async_get("switch.bed_under_bed_lights") is not None
    assert registry.async_get("light.bed_under_bed_lights") is None


async def test_scott_buttons_keep_existing_targets_and_settings(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    mappings = {
        "zero_g": "preset_zero_g", "tv": "preset_tv",
        "anti_snore": "preset_anti_snore", "light": "toggle_light",
    }
    for key, old_key in mappings.items():
        row = _row(registry, entry, "button", old_key, f"bed_{key}")
        registry.async_update_entity(
            row.entity_id, name=f"My {key}", disabled_by=er.RegistryEntryDisabler.USER
        )
    assert await async_setup_component(
        hass,
        "automation",
        {"automation": {
            "alias": "Bed controls",
            "trigger": {"platform": "event", "event_type": "test"},
            "action": {
                "action": "button.press",
                "target": {"entity_id": [f"button.bed_{key}" for key in mappings]},
            },
        }},
    )
    async_carry_over_retyped_entities(hass, entry, _runtime("keeson"))
    assert registry.async_get("button.bed_tv").unique_id == f"{ADDRESS}_preset_tv"

    for _ in range(2):
        async_carry_over_retyped_entities(hass, entry, _runtime("scott_living"))
        for key in mappings:
            row = registry.async_get(f"button.bed_{key}")
            assert row is not None and row.unique_id == f"{ADDRESS}_{key}"
            assert row.name == f"My {key}"
            assert row.disabled_by is er.RegistryEntryDisabler.USER
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_PREFIX + entry.entry_id) is None


async def test_ergobq_timer_selects_keep_number_users_settings(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    for zone in ("light", "head", "legs"):
        old = _row(
            registry, entry, "number", f"controller_number_ergobq_{zone}_minutes",
            f"bed_{zone}_timer",
        )
        registry.async_update_entity(
            old.entity_id, name=f"My {zone} timer", disabled_by=er.RegistryEntryDisabler.USER,
        )
    # These replacements belong to ErgoBQ, even when another bed has an old row.
    async_carry_over_retyped_entities(hass, entry, _runtime("keeson"))
    assert all(
        registry.async_get(f"number.bed_{zone}_timer") is not None
        for zone in ("light", "head", "legs")
    )
    async_carry_over_retyped_entities(hass, entry, _runtime("ergobq"))
    for zone, new_key in (
        ("light", "light_timer"),
        ("head", "controller_select_ergobq_head_timer"),
        ("legs", "controller_select_ergobq_legs_timer"),
    ):
        assert registry.async_get(f"number.bed_{zone}_timer") is None
        new = registry.async_get(f"select.bed_{zone}_timer")
        assert new is not None and new.unique_id == f"{ADDRESS}_{new_key}"
        assert new.name == f"My {zone} timer"
        assert new.disabled_by is er.RegistryEntryDisabler.USER


@pytest.mark.parametrize(
    "disabled_by",
    [er.RegistryEntryDisabler.INTEGRATION, er.RegistryEntryDisabler.USER, None],
)
async def test_a_switch_disabled_by_default_keeps_its_buttons_disabled_default(
    hass: HomeAssistant, disabled_by: er.RegistryEntryDisabler | None
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = _row(
        registry, entry, "button", "casper_music_page_musicbluetoothswitch", "bed_bluetooth_music"
    )
    registry.async_update_entity(old.entity_id, disabled_by=disabled_by)
    async_carry_over_retyped_entities(hass, entry, _runtime("casper_base"))
    new = registry.async_get("switch.bed_bluetooth_music")
    assert new is not None
    assert new.unique_id == f"{ADDRESS}_controller_switch_casper_music_bluetooth"
    # A button the user never enabled stays off; an enabled one stays on.
    assert new.disabled_by is disabled_by


async def test_a_pairs_combined_bluetooth_button_becomes_its_combined_switch(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = _row(
        registry, entry, "button", "casper_music_page_musicbluetoothswitch_both",
        "bed_bluetooth_music",
    )
    registry.async_update_entity(old.entity_id, name="Bedroom speaker")
    pair = MagicMock(spec=PairedBedCoordinator)
    pair.entity_unique_id.side_effect = lambda key: f"{ADDRESS}_{key}"
    sides = (_runtime("casper_base", "_left"), _runtime("casper_base", "_right"))
    with patch(
        "custom_components.adjustable_bed.entity_retypes.entity_runtimes", return_value=sides
    ):
        async_carry_over_retyped_entities(hass, entry, pair)
    new = registry.async_get("switch.bed_bluetooth_music")
    assert new is not None and new.name == "Bedroom speaker"
    assert new.unique_id == f"{ADDRESS}_controller_switch_casper_music_bluetooth_both"
    assert registry.async_get(old.entity_id) is None


@pytest.mark.parametrize(
    ("bed_type", "domain", "old", "new"),
    [
        (BED_TYPE_KAIDI, "number", "back_position", "massage_head_intensity"),
        ("linak", "number", "back_position", "back_position"),
        ("ortho_falcon", "button", "massage_wave_previous", "massage_wave"),
        ("keeson", "button", "massage_wave_previous", "massage_wave_previous"),
    ],
)
async def test_a_pairs_shared_entity_moves_only_on_its_own_bed_type(
    hass: HomeAssistant, bed_type: str, domain: str, old: str, new: str
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, domain, f"{old}_both", "bed_shared")
    pair = MagicMock(spec=PairedBedCoordinator)
    pair.entity_unique_id.side_effect = lambda key: f"{ADDRESS}_{key}"
    sides = (_runtime(bed_type, "_left"), _runtime(bed_type, "_right"))
    with patch(
        "custom_components.adjustable_bed.entity_retypes.entity_runtimes", return_value=sides
    ):
        async_carry_over_retyped_entities(hass, entry, pair)
    row = registry.async_get(f"{domain}.bed_shared")
    assert row is not None
    assert row.unique_id == f"{ADDRESS}_{new}_both"


@pytest.mark.parametrize(("bed_type", "key"), [("rondure", "preset_anti_snore"), ("keeson", "preset_tv")])
async def test_only_rondures_tv_button_becomes_anti_snore(
    hass: HomeAssistant, bed_type: str, key: str
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    rows = {
        suffix: _row(registry, entry, "button", f"preset_tv{suffix}", f"bed_tv{suffix}")
        for suffix in ("_left", "_right", "_both")
    }
    pair = MagicMock(spec=PairedBedCoordinator)
    pair.entity_unique_id.side_effect = lambda name: f"{ADDRESS}_{name}"
    sides = (_runtime(bed_type, "_left"), _runtime(bed_type, "_right"))
    with patch(
        "custom_components.adjustable_bed.entity_retypes.entity_runtimes", return_value=sides
    ):
        async_carry_over_retyped_entities(hass, entry, pair)
    for suffix, old in rows.items():
        row = registry.async_get(old.entity_id)
        assert row is not None
        assert (row.id, row.unique_id) == (old.id, f"{ADDRESS}_{key}{suffix}")


async def test_text_sleep_sensor_becomes_a_binary_sensor(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = _row(registry, entry, "sensor", "goodvibe_L_occupancy", "bed_left_occupancy")
    registry.async_update_entity(
        old.entity_id, name="Kris in bed", disabled_by=er.RegistryEntryDisabler.INTEGRATION
    )
    async_carry_over_retyped_entities(hass, entry, _runtime())
    new = registry.async_get("binary_sensor.bed_left_occupancy")
    assert new is not None and new.name == "Kris in bed"
    # Only a user's disable carries over; v5 enables the reading by default.
    assert new.disabled_by is None
    assert registry.async_get(old.entity_id) is None


async def test_presence_disabled_by_the_integration_is_enabled_once(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    row = _row(registry, entry, "binary_sensor", "bed_presence_left", "bed_left_presence")
    registry.async_update_entity(row.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    assert registry.async_get(row.entity_id).disabled_by is None

    registry.async_update_entity(row.entity_id, disabled_by=er.RegistryEntryDisabler.USER)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    assert registry.async_get(row.entity_id).disabled_by is er.RegistryEntryDisabler.USER


async def test_each_side_of_a_paired_bed_is_carried_over(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    for side in ("left", "right"):
        _row(registry, entry, "switch", f"under_bed_lights_{side}", f"bed_{side}_lights")
    sides = (_runtime(suffix="_left"), _runtime(suffix="_right"))
    with patch(
        "custom_components.adjustable_bed.entity_retypes.entity_runtimes", return_value=sides
    ):
        async_carry_over_retyped_entities(hass, entry, SimpleNamespace())
    for side in ("left", "right"):
        assert registry.async_get(f"switch.bed_{side}_lights") is None
        assert registry.async_get(f"light.bed_{side}_lights").unique_id == (
            f"{ADDRESS}_under_bed_lights_{side}"
        )


async def test_repair_names_only_automations_that_use_the_old_entity(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    _row(registry, entry, "sensor", "goodvibe_L_snore", "bed_left_snoring")
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "Night light",
                "trigger": {"platform": "event", "event_type": "test"},
                "action": {
                    "action": "switch.turn_on",
                    "target": {"entity_id": "switch.bed_under_bed_lights"},
                },
            }
        },
    )
    async_carry_over_retyped_entities(hass, entry, _runtime())
    async_retyped_entities_built(hass, entry, BUILT, frozenset())
    await hass.async_block_till_done()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_PREFIX + entry.entry_id)
    assert issue is not None
    entities = issue.translation_placeholders["entities"]
    assert "switch.bed_under_bed_lights → light.bed_under_bed_lights" in entities
    assert "automation.night_light" in entities
    assert "bed_left_snoring" not in entities

    await hass.config_entries.async_remove(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_PREFIX + entry.entry_id) is None


async def test_no_repair_without_references(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(hass, "automation", {"automation": []})
    async_carry_over_retyped_entities(hass, entry, _runtime())
    async_retyped_entities_built(hass, entry, BUILT, frozenset())
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_PREFIX + entry.entry_id) is None


async def test_area_carries_over_for_an_entity_with_its_default_name(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, ADDRESS)}
    )
    old = registry.async_get_or_create(
        "switch",
        DOMAIN,
        f"{ADDRESS}_under_bed_lights",
        config_entry=entry,
        device_id=device.id,
        suggested_object_id="bed_under_bed_lights",
        has_entity_name=True,
        original_name="Under-bed lights",
        translation_key="under_bed_lights",
    )
    area = ar.async_get(hass).async_create("Bedroom")
    registry.async_update_entity(old.entity_id, area_id=area.id)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    new = registry.async_get("light.bed_under_bed_lights")
    assert new is not None and new.name is None and new.area_id == area.id
    assert registry.async_get(old.entity_id) is None


async def test_a_new_unique_id_on_the_same_platform_keeps_the_row(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = _row(
        registry, entry, "select", "controller_select_ore_comfort_massage_timer", "bed_timer"
    )
    registry.async_update_entity(old.entity_id, name="Timer")
    async_carry_over_retyped_entities(hass, entry, _runtime())
    row = registry.async_get("select.bed_timer")
    assert row is not None
    assert (row.id, row.name, row.unique_id) == (old.id, "Timer", f"{ADDRESS}_massage_timer")


async def test_kaidi_position_sliders_become_the_massage_strengths_they_set(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = _row(registry, entry, "number", "legs_position", "bed_legs_position")
    async_carry_over_retyped_entities(hass, entry, _runtime("kaidi"))
    row = registry.async_get("number.bed_legs_position")
    assert row is not None
    assert (row.id, row.unique_id) == (old.id, f"{ADDRESS}_massage_foot_intensity")


@pytest.mark.parametrize("bed_type", ["ortho_falcon", "ortho_falcon_102"])
async def test_the_wave_button_that_worked_becomes_the_only_one(
    hass: HomeAssistant, bed_type: str
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    old = _row(registry, entry, "button", "massage_wave_previous", "bed_previous_wave")
    async_carry_over_retyped_entities(hass, entry, _runtime(bed_type))
    row = registry.async_get("button.bed_previous_wave")
    assert row is not None
    assert (row.id, row.unique_id) == (old.id, f"{ADDRESS}_massage_wave")


@pytest.mark.parametrize("has_massage", [False, True])
async def test_kaidi_offers_the_same_sliders_as_before(
    hass: HomeAssistant, has_massage: bool
) -> None:
    from custom_components.adjustable_bed.beds.kaidi.controller import KaidiController
    from custom_components.adjustable_bed.const import KAIDI_VARIANT_SEAT_1
    from custom_components.adjustable_bed.number import (
        _combined_massage_entities_for,
        _number_entities_for,
    )

    def side(name: str) -> MagicMock:
        runtime = MagicMock(disable_angle_sensing=False, entity_side=name, controller_side=None)
        runtime.bed_type, runtime.controller_state = BED_TYPE_KAIDI, {}
        runtime.entry.data = {"has_massage": has_massage}
        runtime.entity_unique_id = lambda key: f"{name}_{key}"
        runtime.capability_controller = KaidiController(runtime, variant=KAIDI_VARIANT_SEAT_1)
        return runtime

    left, right = side("left"), side("right")
    keys = ["massage_head_intensity", "massage_foot_intensity"]
    assert [n.unique_id for n in _number_entities_for(hass, left)] == [f"left_{key}" for key in keys]
    pair = MagicMock(spec=PairedBedCoordinator, device_info={}, name="Pair")
    pair.entity_unique_id = lambda key: f"pair_{key}"
    pair.children = {"left": left, "right": right}
    pair.async_execute_controller_command = AsyncMock()
    combined = _combined_massage_entities_for(pair)
    assert [n.unique_id for n in combined] == [f"pair_{key}_both" for key in keys]
    left.controller_state[massage_intensity("head")] = 20
    right.controller_state[massage_intensity("head")] = 40
    assert combined[0].native_value == 30
    await combined[0].async_set_native_value(50)
    call = pair.async_execute_controller_command.await_args
    controller = MagicMock(set_massage_intensity=AsyncMock())
    await call.args[0](controller)
    controller.set_massage_intensity.assert_awaited_once_with("head", 50)
    assert call.kwargs == {"side": "both"}
    # Without position reading there were no sliders either.
    left.disable_angle_sensing = True
    assert _combined_massage_entities_for(pair) == []
    assert bool(_number_entities_for(hass, left)) is has_massage


async def test_repair_finds_automations_by_registry_id_and_changed_options(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    light = _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    timer = _row(
        registry, entry, "select", "controller_select_ore_comfort_massage_timer", "bed_timer"
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                {
                    "alias": "By ID",
                    "trigger": {"platform": "event", "event_type": "test"},
                    "action": {"action": "switch.turn_on", "target": {"entity_id": light.id}},
                },
                {
                    "alias": "Timer",
                    "trigger": {"platform": "event", "event_type": "test"},
                    "action": {
                        "action": "select.select_option",
                        "target": {"entity_id": timer.entity_id},
                        "data": {"option": "20"},
                    },
                },
            ]
        },
    )
    async_carry_over_retyped_entities(hass, entry, _runtime())
    async_retyped_entities_built(hass, entry, BUILT, frozenset())
    await hass.async_block_till_done()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_PREFIX + entry.entry_id)
    assert issue is not None
    entities = issue.translation_placeholders["entities"]
    assert "switch.bed_under_bed_lights → light.bed_under_bed_lights: automation.by_id" in entities
    assert "select.bed_timer (its options changed): automation.timer" in entities


async def test_repair_keeps_earlier_lines_and_withdraws_unbuilt_ones(hass: HomeAssistant) -> None:
    """Replacements carried over at different times share one repair, stored with it."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": [
                NIGHT_LIGHT["automation"],
                {
                    "alias": "Timer",
                    "trigger": {"platform": "event", "event_type": "test"},
                    "action": {
                        "action": "select.select_option",
                        "target": {"entity_id": "select.bed_timer"},
                        "data": {"option": "20"},
                    },
                },
            ]
        },
    )
    async_carry_over_retyped_entities(hass, entry, _runtime())
    _row(registry, entry, "select", "controller_select_ore_comfort_massage_timer", "bed_timer")
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    issue_id = ISSUE_PREFIX + entry.entry_id
    entities = issues.async_get_issue(DOMAIN, issue_id).translation_placeholders["entities"]
    assert "light.bed_under_bed_lights" in entities and "select.bed_timer" in entities

    # The bed builds the timer but not the light: only the timer's line remains.
    async_retyped_entities_built(
        hass, entry, frozenset({("select", f"{ADDRESS}_massage_timer")}), frozenset()
    )
    entities = issues.async_get_issue(DOMAIN, issue_id).translation_placeholders["entities"]
    assert "light.bed_under_bed_lights" not in entities and "select.bed_timer" in entities


async def test_no_repair_for_a_replacement_the_bed_does_not_provide(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(hass, "automation", NIGHT_LIGHT)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    async_retyped_entities_built(hass, entry, frozenset(), frozenset())
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_PREFIX + entry.entry_id) is None


async def test_a_replacement_the_controller_still_expects_keeps_its_line(
    hass: HomeAssistant,
) -> None:
    """A light not built yet but still expected is kept; one neither built nor expected goes."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(hass, "automation", NIGHT_LIGHT)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    light = ("light", f"{ADDRESS}_under_bed_lights")
    ledger = EntityLedger(hass, entry, SimpleNamespace())
    ledger.platforms_forwarded(["light"])
    ledger.platform_finished("light")
    issues = ir.async_get(hass)
    issue_id = ISSUE_PREFIX + entry.entry_id
    with patch(
        "custom_components.adjustable_bed.entity_sweep._retained_identities",
        return_value=frozenset({light}),
    ):
        ledger.async_sweep()
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    with patch(
        "custom_components.adjustable_bed.entity_sweep._retained_identities",
        return_value=frozenset(),
    ):
        ledger.async_sweep()
    assert issues.async_get_issue(DOMAIN, issue_id) is None


async def test_a_startup_cut_short_still_raises_the_repair_next_time(hass: HomeAssistant) -> None:
    """The new row keeps the old entity ID, so a later startup reports what the first missed."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(hass, "automation", NIGHT_LIGHT)
    with patch("custom_components.adjustable_bed.entity_retypes.async_at_started"):
        # Home Assistant stops after the rows moved, before the repair is raised.
        async_carry_over_retyped_entities(hass, entry, _runtime())
    issues = ir.async_get(hass)
    issue_id = ISSUE_PREFIX + entry.entry_id
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    light = registry.async_get("light.bed_under_bed_lights")
    assert light is not None and light.options[DOMAIN]["retyped_from"] == "switch.bed_under_bed_lights"

    # The next startup moves nothing and still raises it.
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    issue = issues.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert "automation.night_light" in issue.translation_placeholders["entities"]


async def test_the_repair_goes_once_nothing_names_the_old_entity(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(hass, "automation", NIGHT_LIGHT)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    issue_id = ISSUE_PREFIX + entry.entry_id
    assert issues.async_get_issue(DOMAIN, issue_id) is not None

    # The user points the automation at the light; the next startup clears both.
    with patch(
        "custom_components.adjustable_bed.entity_retypes.entity_users", return_value=set()
    ):
        async_carry_over_retyped_entities(hass, entry, _runtime())
        await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is None
    light = registry.async_get("light.bed_under_bed_lights")
    assert light is not None and "retyped_from" not in light.options.get(DOMAIN, {})


async def test_an_options_change_is_reported_once_and_kept(hass: HomeAssistant) -> None:
    """The timer keeps its entity ID: a fixed automation still names it, so it is not rechecked."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    timer = _row(
        registry, entry, "select", "controller_select_ore_comfort_massage_timer", "bed_timer"
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "Timer",
                "trigger": {"platform": "event", "event_type": "test"},
                "action": {
                    "action": "select.select_option",
                    "target": {"entity_id": timer.entity_id},
                    "data": {"option": "20 min"},
                },
            }
        },
    )
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    issue_id = ISSUE_PREFIX + entry.entry_id
    line = "select.bed_timer (its options changed): automation.timer"
    assert line in issues.async_get_issue(DOMAIN, issue_id).translation_placeholders["entities"]
    row = registry.async_get("select.bed_timer")
    assert row is not None and "retyped_from" not in row.options.get(DOMAIN, {})

    # A later startup neither drops the line nor raises it again.
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    entities = issues.async_get_issue(DOMAIN, issue_id).translation_placeholders["entities"]
    assert entities.count(line) == 1


async def test_a_repair_raised_before_the_rows_kept_a_record_stays(hass: HomeAssistant) -> None:
    """Lines an earlier version raised, with no record on the row, are not dropped."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(hass, "automation", NIGHT_LIGHT)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    issue_id = ISSUE_PREFIX + entry.entry_id
    before = issues.async_get_issue(DOMAIN, issue_id).translation_placeholders["entities"]
    # As the earlier version left it: the repair (lines without a tracked marker),
    # but no record on the light's row.
    issue = issues.async_get_issue(DOMAIN, issue_id)
    legacy = [
        {key: value for key, value in move.items() if key != "tracked"}
        for move in json.loads(issue.data["moves"])
    ]
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=issue.severity,
        translation_key=issue.translation_key,
        translation_placeholders=issue.translation_placeholders,
        data={"moves": json.dumps(legacy)},
    )
    light = registry.async_get("light.bed_under_bed_lights")
    assert light is not None
    registry.async_update_entity_options(light.entity_id, DOMAIN, {})
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id).translation_placeholders["entities"] == before


async def test_a_resolved_line_goes_even_if_the_issue_was_not_saved(hass: HomeAssistant) -> None:
    """The cleared record reached disk but the issue update did not: the line still goes."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "switch", "under_bed_lights", "bed_under_bed_lights")
    assert await async_setup_component(hass, "automation", NIGHT_LIGHT)
    async_carry_over_retyped_entities(hass, entry, _runtime())
    await hass.async_block_till_done()
    issues = ir.async_get(hass)
    issue_id = ISSUE_PREFIX + entry.entry_id
    assert issues.async_get_issue(DOMAIN, issue_id) is not None
    light = registry.async_get("light.bed_under_bed_lights")
    assert light is not None
    registry.async_update_entity_options(light.entity_id, DOMAIN, {})
    with patch(
        "custom_components.adjustable_bed.entity_retypes.entity_users", return_value=set()
    ):
        async_carry_over_retyped_entities(hass, entry, _runtime())
        await hass.async_block_till_done()
    assert issues.async_get_issue(DOMAIN, issue_id) is None



async def test_only_the_reverie_wave_slider_becomes_the_pattern_select(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "number", "massage_wave_intensity", "bed_massage_wave_intensity")

    async_carry_over_retyped_entities(hass, entry, _runtime("keeson"))
    assert registry.async_get("number.bed_massage_wave_intensity") is not None

    async_carry_over_retyped_entities(hass, entry, _runtime("reverie_nightstand"))
    assert registry.async_get("number.bed_massage_wave_intensity") is None
    new = registry.async_get("select.bed_massage_wave_intensity")
    assert new is not None
    assert new.unique_id == f"{ADDRESS}_controller_select_reverie_massage_wave"


async def test_only_a_dreamsense_bed_with_the_light_timer_gets_it_for_its_number(
    hass: HomeAssistant,
) -> None:
    """Blue has the app's durations; the other products keep their seconds number."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "number", "controller_number_dreamsense_light_seconds", "bed_light")

    def runtime(light_timer: bool) -> SimpleNamespace:
        return SimpleNamespace(
            bed_type="dreamsense",
            entity_unique_id=lambda key: f"{ADDRESS}_{key}",
            capability_controller=SimpleNamespace(
                supports_light_timer=light_timer, newly_enabled_entities=frozenset()
            ),
        )

    async_carry_over_retyped_entities(hass, entry, runtime(False))
    assert registry.async_get("number.bed_light") is not None

    async_carry_over_retyped_entities(hass, entry, runtime(True))
    assert registry.async_get("number.bed_light") is None
    new = registry.async_get("select.bed_light")
    assert new is not None and new.unique_id == f"{ADDRESS}_light_timer"


async def test_malouf_okin_assumed_light_upgrades_to_feedback_light(
    hass: HomeAssistant,
) -> None:
    """Malouf OKIN entries migrate assumed light only when feedback is available."""
    registry = er.async_get(hass)
    entry = _entry(hass)
    _row(registry, entry, "light", "under_bed_lights_assumed", "bed_under_bed_lights")

    def runtime(bed_type: str, feedback: bool) -> SimpleNamespace:
        return SimpleNamespace(
            bed_type=bed_type,
            entity_unique_id=lambda key: f"{ADDRESS}_{key}",
            capability_controller=SimpleNamespace(
                supports_light_state_feedback=feedback, newly_enabled_entities=frozenset()
            ),
        )

    # Non-Malouf and FFE5/FFE9-only Malouf receivers keep the assumed light.
    async_carry_over_retyped_entities(hass, entry, runtime("keeson", True))
    async_carry_over_retyped_entities(hass, entry, runtime("malouf_legacy_okin", False))
    async_carry_over_retyped_entities(hass, entry, runtime("malouf_new_okin", False))
    untouched = registry.async_get("light.bed_under_bed_lights")
    assert untouched is not None
    assert untouched.unique_id == f"{ADDRESS}_under_bed_lights_assumed"

    # Once feedback is available, the assumed light upgrades in place.
    async_carry_over_retyped_entities(hass, entry, runtime("malouf_legacy_okin", True))
    upgraded = registry.async_get("light.bed_under_bed_lights")
    assert upgraded is not None
    assert upgraded.unique_id == f"{ADDRESS}_under_bed_lights"


async def test_a_newly_enabled_button_is_enabled_on_both_sides_and_the_pair(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    entry = _entry(hass)
    controller = SimpleNamespace(newly_enabled_entities=frozenset({("button", "music")}))
    sides = tuple(
        SimpleNamespace(
            bed_type="keeson",
            capability_controller=controller,
            entity_unique_id=lambda key, side=side: f"{ADDRESS}_{key}_{side}",
        )
        for side in ("left", "right")
    )
    pair = MagicMock(spec=PairedBedCoordinator)
    pair.entity_unique_id.side_effect = lambda key: f"{ADDRESS}_{key}"
    rows = {
        key: registry.async_get_or_create(
            "button", DOMAIN, f"{ADDRESS}_{key}", config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
        )
        for key in ("music_left", "music_right", "music_both")
    }
    registry.async_update_entity(
        rows["music_right"].entity_id, disabled_by=er.RegistryEntryDisabler.USER
    )
    with patch(
        "custom_components.adjustable_bed.entity_retypes.entity_runtimes", return_value=sides
    ):
        async_carry_over_retyped_entities(hass, entry, pair)
    state = {key: registry.async_get(row.entity_id).disabled_by for key, row in rows.items()}
    assert state == {
        "music_left": None,
        "music_right": er.RegistryEntryDisabler.USER,  # The user's choice stays.
        "music_both": None,
    }
