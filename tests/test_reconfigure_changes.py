"""Reconfigure offers fitting apps, switches back, and changes a combined bed in place."""

from contextlib import ExitStack, asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.button import _paired_entity_unique_id
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.detection import bed_type_choice
from custom_components.adjustable_bed.fitting_apps import (
    connected_service_uuids,
    fitting_app_choices,
)
from custom_components.adjustable_bed.paired_registry import async_unpair_entry
from custom_components.adjustable_bed.pairing import (
    KEY_ORIGIN_DATA,
    build_pair_entry_data,
    build_single_address_pair_entry_data,
    get_child,
    rebuild_pair_entry_data,
    side_setup,
    standalone_config_after_split,
)
from custom_components.adjustable_bed.previous_setup import async_previous_setup
from custom_components.adjustable_bed.profile_migration import MigrationSnapshot
from custom_components.adjustable_bed.profiles.langjue import HEAD_FOOT, REST_ASSIST_VARIANT
from tests.test_app_family_flow import CUSTOMATIC
from tests.test_limoss_family_flow import limoss_client
from tests.test_sleepys_family_flow import gatt_client
from tests.test_vibradorm_family_flow import bluetooth_patches

LEFT = "AA:BB:CC:DD:EE:01"
RIGHT = "AA:BB:CC:DD:EE:02"
LINAK_SERVICE = "99fa0001-338a-1024-8a49-009c0215f78a"
CLARITY = const.BED_TYPE_CUSTOMATIC_CLARITY
REMEDY = const.BED_TYPE_CUSTOMATIC_REMEDY
ADVERTISED = "custom_components.adjustable_bed.fitting_apps.bluetooth.async_last_service_info"


def advertisement(name: str) -> BluetoothServiceInfoBleak:
    return BluetoothServiceInfoBleak(
        name=name,
        address=LEFT,
        rssi=-60,
        manufacturer_data={},
        service_data={},
        service_uuids=[],
        source="local",
        device=None,
        advertisement=None,
        connectable=True,
        time=0,
        tx_power=None,
    )


def bed(hass, bed_type: str, **settings) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Bed",
        unique_id=LEFT,
        version=5,
        data={CONF_ADDRESS: LEFT, CONF_NAME: "Bed", const.CONF_BED_TYPE: bed_type, **settings},
    )
    entry.add_to_hass(hass)
    return entry


def combined_bed(hass, bed_type: str, options=None, left=None, right=None) -> MockConfigEntry:
    """Two receivers of one bed type, combined as the pairing step combines them."""
    sides = [
        {
            CONF_ADDRESS: address,
            CONF_NAME: name,
            const.CONF_BED_TYPE: bed_type,
            const.CONF_MOTOR_COUNT: 2,
            **(own or {}),
        }
        for address, name, own in ((LEFT, "Left bed", left), (RIGHT, "Right bed", right))
    ]
    data = build_pair_entry_data(
        *sides,
        name="Our bed",
        left_origin=("left-entry", LEFT),
        right_origin=("right-entry", RIGHT),
        left_origin_data=sides[0],
        right_origin_data=sides[1],
        left_origin_options={},
        right_origin_options={},
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Our bed",
        unique_id=data[const.CONF_PAIR_ID],
        version=5,
        data=data,
        options=options or {},
    )
    entry.add_to_hass(hass)
    return entry


def one_receiver_with_sides(hass) -> MockConfigEntry:
    """One receiver with Left and Right controls turned on."""
    single = {
        CONF_ADDRESS: LEFT,
        CONF_NAME: "Bed",
        const.CONF_BED_TYPE: "komfyd",
        const.CONF_PRODUCT_TYPE: "130",
    }
    data = build_single_address_pair_entry_data(
        single,
        name="Bed",
        origin_entry_id="entry",
        origin_unique_id=LEFT,
        origin_title="Bed",
        origin_source="user",
        origin_options={},
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Bed", unique_id=LEFT, version=5, data=data
    )
    entry.add_to_hass(hass)
    return entry


async def reconfigure(hass, entry, *answers):
    """Open Reconfigure and give each answer, waiting out the checks between them."""
    manager = hass.config_entries.flow
    result = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    for answer in (*answers, None):
        while result["type"] == FlowResultType.SHOW_PROGRESS:
            await hass.async_block_till_done()
            result = await manager.async_configure(result["flow_id"])
        if answer is not None:
            result = await manager.async_configure(result["flow_id"], answer)
    return result


def rows(result) -> list[str]:
    return [option["value"] for option in result["data_schema"].schema["choice"].config["options"]]


async def test_reconfigure_first_offers_the_apps_made_for_beds_like_this_one(
    hass, enable_custom_integrations
):
    entry = bed(hass, "bedgear")
    with patch(ADVERTISED, return_value=advertisement("HHC1234")):
        result = await reconfigure(hass, entry)
        assert result["step_id"] == "reconfigure_fit"
        # Apps that share the advertised name, then every app, then Keep.
        assert {"ergobed", "l2motion", "motosleep"} <= set(rows(result))
        assert "bedgear" not in rows(result)
        assert rows(result)[-2:] == ["another", "keep"]

        chosen = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"choice": "motosleep"}
        )
        assert chosen["step_id"] == "migration_confirm"
        assert entry.data[const.CONF_BED_TYPE] == "bedgear"
        hass.config_entries.flow.async_abort(chosen["flow_id"])

        result = await reconfigure(hass, entry, {"choice": "another"})
        assert result["step_id"] == "reconfigure_bed_type"
        hass.config_entries.flow.async_abort(result["flow_id"])

        result = await reconfigure(hass, entry, {"choice": "keep"})
    assert result["reason"] == "migration_kept"
    assert entry.data[const.CONF_BED_TYPE] == "bedgear"


async def test_a_bed_no_other_app_is_made_for_goes_straight_to_the_full_list(
    hass, enable_custom_integrations
):
    result = await reconfigure(hass, bed(hass, "bedgear"))
    assert result["step_id"] == "reconfigure_bed_type"


def test_a_connected_beds_services_name_the_apps_that_use_them(hass):
    client = SimpleNamespace(is_connected=True, services=[SimpleNamespace(uuid=LINAK_SERVICE)])
    services = connected_service_uuids(SimpleNamespace(client=client))
    assert services == (LINAK_SERVICE,)
    data = {CONF_ADDRESS: LEFT, const.CONF_BED_TYPE: const.BED_TYPE_LINAK}
    assert "vindo" in fitting_app_choices(hass, data, services)
    assert const.BED_TYPE_LINAK not in fitting_app_choices(hass, data, services)
    # Without a connection or an advertisement nothing is known.
    assert connected_service_uuids(SimpleNamespace(client=None)) == ()
    assert fitting_app_choices(hass, data) == []


async def test_reconfigure_switches_back_to_the_previous_setup_with_its_answers(
    hass, enable_custom_integrations
):
    entry = bed(hass, "bedgear", **{const.CONF_BLE_DEVICE_NAME: "HHC1234"})
    before = dict(entry.data)
    result = await reconfigure(hass, entry, {const.CONF_BED_TYPE: "motosleep"}, {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert entry.data[const.CONF_BED_TYPE] == "motosleep"
    previous = await async_previous_setup(hass, entry)
    assert previous is not None and previous["data"] == before

    result = await reconfigure(hass, entry)
    assert result["type"] == FlowResultType.MENU
    assert result["menu_options"] == ["reconfigure_switch_back", "reconfigure_choose"]
    assert result["description_placeholders"]["previous"] == "Bedgear"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "reconfigure_switch_back"}
    )
    # Switching back is reviewed like any other change.
    assert result["step_id"] == "migration_confirm"
    assert entry.data[const.CONF_BED_TYPE] == "motosleep"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert {key: entry.data[key] for key in before} == before
    # The setup it left is the one to switch back to next.
    previous = await async_previous_setup(hass, entry)
    assert previous is not None and previous["data"][const.CONF_BED_TYPE] == "motosleep"

    result = await reconfigure(hass, entry, {"next_step_id": "reconfigure_choose"})
    assert result["step_id"] == "reconfigure_bed_type"
    hass.config_entries.flow.async_abort(result["flow_id"])
    await hass.config_entries.async_remove(entry.entry_id)
    assert await async_previous_setup(hass, entry) is None


async def test_a_remembered_folded_bed_type_switches_back_to_its_route(
    hass, enable_custom_integrations
):
    """A setup remembered before schema 5.14 is offered as the route it ran."""
    from custom_components.adjustable_bed.previous_setup import async_remember_previous_setup

    entry = bed(hass, "motosleep")
    await async_remember_previous_setup(
        hass, entry.entry_id, {**entry.data, const.CONF_BED_TYPE: "ergomotion"}, {}
    )
    previous = await async_previous_setup(hass, entry)
    assert previous is not None
    assert (previous["data"][const.CONF_BED_TYPE], previous["data"][const.CONF_PROTOCOL_VARIANT]) == (
        const.BED_TYPE_KEESON,
        const.KEESON_VARIANT_ERGOMOTION,
    )


async def test_switching_back_restores_what_ran_whatever_was_saved_since(
    hass, enable_custom_integrations
):
    entry = bed(hass, "motosleep")
    # A legacy entry keeps settings as options, which win over its data.
    hass.config_entries.async_update_entry(
        entry, options={const.CONF_HAS_MASSAGE: True, const.CONF_IDLE_DISCONNECT_SECONDS: 40}
    )
    await reconfigure(hass, entry, {const.CONF_BED_TYPE: "shuda"}, {"action": "apply"})
    assert entry.data[const.CONF_BED_TYPE] == "shuda"
    # Saved since: the massage setting, and how long the bed stays connected.
    hass.config_entries.async_update_entry(
        entry, options={const.CONF_HAS_MASSAGE: False, const.CONF_IDLE_DISCONNECT_SECONDS: 90}
    )
    result = await reconfigure(
        hass, entry, {"next_step_id": "reconfigure_switch_back"}, {"action": "apply"}
    )
    assert result["reason"] == "migration_applied"
    running = {**entry.data, **entry.options}
    assert running[const.CONF_BED_TYPE] == "motosleep"
    assert running[const.CONF_HAS_MASSAGE] is True
    # The connection setting is the receiver's, so it stays as it is now.
    assert running[const.CONF_IDLE_DISCONNECT_SECONDS] == 90


async def test_a_combined_bed_changes_both_sides_and_checks_each_receiver(
    hass, enable_custom_integrations
):
    entry = combined_bed(hass, CLARITY, {const.CONF_MOTOR_PULSE_COUNT: 7})
    before = (dict(entry.data), dict(entry.options))
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, gatt_client(CUSTOMATIC))
        connect.side_effect = lambda *_args, **_kwargs: gatt_client(CUSTOMATIC)
        result = await reconfigure(hass, entry, {"choice": "remedy"})
        assert result["step_id"] == "migration_confirm"
        # Each receiver was checked.
        assert connect.await_count == 2
        assert "Both sides change together" in result["description_placeholders"]["summary"]
        assert (dict(entry.data), dict(entry.options)) == before
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"action": "apply"}
        )
        assert result["reason"] == "migration_applied"
        assert entry.data[const.CONF_BED_TYPE] == REMEDY
        for side, address, name in (("left", LEFT, "Left bed"), ("right", RIGHT, "Right bed")):
            setup = side_setup(entry.data, side, entry.options)
            assert setup[const.CONF_BED_TYPE] == REMEDY
            # Each receiver keeps what is its own.
            assert (setup[CONF_ADDRESS], setup[CONF_NAME]) == (address, name)
            assert setup[const.CONF_PROFILE_ID] == REMEDY
            # A later split keeps the setup that was applied.
            standalone, _options = standalone_config_after_split(entry.data, entry.options, side)
            assert standalone[const.CONF_BED_TYPE] == REMEDY
        # The shared option now lives on each side, where nothing shadows it.
        assert const.CONF_MOTOR_PULSE_COUNT not in entry.options

        # Switching back restores both sides, with the shared option they had.
        result = await reconfigure(
            hass, entry, {"next_step_id": "reconfigure_switch_back"}, {"action": "apply"}
        )
    assert result["reason"] == "migration_applied"
    for side in ("left", "right"):
        setup = side_setup(entry.data, side, entry.options)
        assert setup[const.CONF_BED_TYPE] == CLARITY
        assert setup[const.CONF_MOTOR_PULSE_COUNT] == 7


@pytest.mark.parametrize(("right_name", "reason"), [
    ("Smartbed5517000031", "different motors"),
    (None, "confirm each Bluetooth receiver"),
])
@pytest.mark.parametrize("left_layout", ["5515", HEAD_FOOT])
async def test_rest_assist_pair_never_copies_the_left_catalog_layout(
    hass, enable_custom_integrations, left_layout, right_name, reason,
):
    right = {const.CONF_BLE_DEVICE_NAME: right_name} if right_name else {}
    entry = combined_bed(hass, "bedgear", right=right)
    before = dict(entry.data)
    result = await reconfigure(
        hass, entry,
        {const.CONF_BED_TYPE: bed_type_choice(const.BED_TYPE_LANGJUE, REST_ASSIST_VARIANT)},
        {const.CONF_PRODUCT_TYPE: left_layout},
    )
    assert result["step_id"] == "migration_split"
    assert reason in result["description_placeholders"]["reason"]
    assert entry.data == before


def test_langjue_pair_reconfigure_preserves_the_right_catalog_features():
    saved = {const.CONF_BED_TYPE: const.BED_TYPE_LANGJUE, const.CONF_PRODUCT_TYPE: "0104"}
    saved_right = {**saved, const.CONF_PRODUCT_TYPE: "0112", CONF_ADDRESS: RIGHT}
    flow = AdjustableBedConfigFlow()
    flow._pair_saved = {"left": saved, "right": saved_right}
    staged = flow._staged_right_side({**saved, const.CONF_PROTOCOL_VARIANT: REST_ASSIST_VARIANT})
    assert staged[const.CONF_PROTOCOL_VARIANT] == REST_ASSIST_VARIANT
    assert staged[const.CONF_PRODUCT_TYPE] == "0112"
    assert staged[const.CONF_HAS_LIGHT] is True
    assert staged[const.CONF_HAS_MASSAGE] is True


def test_langjue_pair_reconfigure_keeps_the_right_fallback_for_the_same_app():
    left = {
        const.CONF_BED_TYPE: const.BED_TYPE_LANGJUE,
        const.CONF_PRODUCT_TYPE: HEAD_FOOT,
        const.CONF_HAS_LIGHT: True,
    }
    right = {**left, CONF_ADDRESS: RIGHT, const.CONF_HAS_LIGHT: False}
    flow = AdjustableBedConfigFlow()
    flow._pair_saved = {"left": left, "right": right}
    staged = flow._staged_right_side({**left, const.CONF_HAS_MASSAGE: True})
    assert staged == right


async def test_the_review_names_automations_that_use_a_control_for_both_sides(
    hass, enable_custom_integrations
):
    entry = combined_bed(hass, "bedgear")
    registry = er.async_get(hass)
    # The left side has a preset the new app lacks, and so has the bed as a whole.
    registry.async_get_or_create(
        "button", const.DOMAIN, f"{LEFT}_preset_zero_g", config_entry=entry
    )
    both = registry.async_get_or_create(
        "button",
        const.DOMAIN,
        _paired_entity_unique_id(
            SimpleNamespace(pair_id=entry.data[const.CONF_PAIR_ID]), "preset_zero_g_both"
        ),
        config_entry=entry,
    )
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "Both sides zero gravity",
                "triggers": {"trigger": "event", "event_type": "evening"},
                "actions": {"action": "button.press", "target": {"entity_id": both.entity_id}},
            }
        },
    )
    await hass.async_block_till_done()
    result = await reconfigure(hass, entry, {const.CONF_BED_TYPE: "motosleep"})
    assert result["step_id"] == "migration_confirm"
    assert "- Both sides zero gravity" in result["description_placeholders"]["summary"]
    hass.config_entries.flow.async_abort(result["flow_id"])


async def test_a_combined_bed_keeps_its_setup_when_one_receiver_fails_the_check(
    hass, enable_custom_integrations
):
    entry = combined_bed(hass, CLARITY)
    before = dict(entry.data)
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, gatt_client(CUSTOMATIC))
        # The right receiver lacks the app's command endpoint.
        connect.side_effect = [gatt_client(CUSTOMATIC), gatt_client()]
        result = await reconfigure(hass, entry, {"choice": "remedy"})
        assert result["step_id"] == "migration_check_failed"
        assert result["description_placeholders"]["name"] == "Right bed"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"action": "keep"}
        )
    assert result["reason"] == "migration_kept"
    # Keep records only its own answer.
    assert {key: entry.data[key] for key in before} == before


async def test_a_new_app_gives_the_right_side_the_setup_that_was_reviewed(
    hass, enable_custom_integrations
):
    count, delay = const.get_motor_pulse_defaults(REMEDY, "auto")
    # The left side already has the new app's timing; the right side has its own.
    entry = combined_bed(
        hass,
        CLARITY,
        left={const.CONF_MOTOR_PULSE_COUNT: count, const.CONF_MOTOR_PULSE_DELAY_MS: delay},
        right={
            const.CONF_MOTOR_PULSE_COUNT: count + 3,
            const.CONF_PREFERRED_ADAPTER: "hci1",
            const.CONF_CONNECTION_MODE: "always",
            const.CONF_IDLE_DISCONNECT_SECONDS: 90,
        },
    )
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, gatt_client(CUSTOMATIC))
        connect.side_effect = lambda *_args, **_kwargs: gatt_client(CUSTOMATIC)
        result = await reconfigure(hass, entry, {"choice": "remedy"}, {"action": "apply"})
    assert result["reason"] == "migration_applied"
    left, right = (side_setup(entry.data, side, entry.options) for side in const.PAIR_SIDES)
    assert right[const.CONF_MOTOR_PULSE_COUNT] == left[const.CONF_MOTOR_PULSE_COUNT] == count
    # How the right receiver is reached is still its own.
    assert right[const.CONF_PREFERRED_ADAPTER] == "hci1"
    assert right[const.CONF_CONNECTION_MODE] == "always"
    assert right[const.CONF_IDLE_DISCONNECT_SECONDS] == 90
    assert not {const.CONF_PREFERRED_ADAPTER, const.CONF_CONNECTION_MODE} & left.keys()


async def test_a_combined_bed_never_changes_to_an_app_that_reads_its_motors_when_connected(
    hass, enable_custom_integrations
):
    # Limoss Remote learns each receiver's motors from the receiver itself.
    entry = combined_bed(hass, const.BED_TYPE_LIMOSS)
    before = dict(entry.data)
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, limoss_client("write", "notify"))
        result = await reconfigure(
            hass, entry, {"choice": "limoss_remote"}, {const.CONF_PRODUCT_TYPE: "bed"}
        )
    assert result["step_id"] == "migration_split"
    assert "once it is connected on its own" in result["description_placeholders"]["reason"]
    # Told before either receiver is touched.
    connect.assert_not_awaited()
    assert entry.data == before


async def test_a_combined_bed_never_assumes_a_motor_layout_it_cannot_know(
    hass, enable_custom_integrations
):
    entry = combined_bed(hass, "bedgear")
    before = dict(entry.data)

    @asynccontextmanager
    async def needs_a_connection(*_args):
        yield None

    with patch(
        "custom_components.adjustable_bed.config_flow.async_staged_runtime", needs_a_connection
    ):
        result = await reconfigure(hass, entry, {const.CONF_BED_TYPE: "motosleep"})
    assert result["step_id"] == "migration_split"
    assert "once it is connected on its own" in result["description_placeholders"]["reason"]
    assert entry.data == before


def test_the_left_side_decides_whether_a_pair_changes_at_all(hass):
    saved = {CONF_ADDRESS: LEFT, CONF_NAME: "Left bed", const.CONF_BED_TYPE: "bedgear"}
    saved_right = {**saved, CONF_ADDRESS: RIGHT, CONF_NAME: "Right bed"}
    entry = combined_bed(hass, "bedgear")
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pair_saved = {"left": saved, "right": saved_right}
    flow._migration = MigrationSnapshot.of_receiver(entry, saved, side="left")
    assert flow._resolves_to_saved_setup(dict(saved))
    assert not flow._resolves_to_saved_setup({**saved, const.CONF_BED_TYPE: "motosleep"})
    # The right side already matching its staged setup never ends the change.
    flow._migration = flow._migration.for_receiver(saved_right, "right")
    assert not flow._resolves_to_saved_setup(dict(saved_right))


async def test_a_combined_bed_is_told_why_an_app_needs_it_separated(
    hass, enable_custom_integrations
):
    entry = combined_bed(hass, "bedgear")
    before = dict(entry.data)
    result = await reconfigure(hass, entry, {const.CONF_BED_TYPE: "vibra_sonic"})
    assert result["step_id"] == "migration_split"
    assert result["description_placeholders"]["reason"] == (
        "Vibra Sonic only controls a bed that is set up on its own."
    )
    assert entry.data == before


async def test_one_receiver_keeps_its_left_and_right_controls_where_the_new_app_has_them(
    hass, enable_custom_integrations
):
    entry = one_receiver_with_sides(hass)
    result = await reconfigure(
        hass, entry, {const.CONF_BED_TYPE: "rondure"}, {const.CONF_PROTOCOL_VARIANT: "auto"}
    )
    assert result["step_id"] == "migration_confirm"
    assert "Left, Right and Both controls stay" in result["description_placeholders"]["summary"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert entry.data[const.CONF_PAIR_MODE] == const.PAIR_MODE_SINGLE_ADDRESS
    assert entry.data[const.CONF_BED_TYPE] == "rondure"
    # Each side is the new app's own side of the one receiver.
    variants = {
        side: get_child(entry.data, side)[const.CONF_PROTOCOL_VARIANT] for side in const.PAIR_SIDES
    }
    assert variants == {
        "left": const.RONDURE_VARIANT_SIDE_A,
        "right": const.RONDURE_VARIANT_SIDE_B,
    }
    # Turning the sides off again keeps the new app.
    standalone, _options = standalone_config_after_split(entry.data, entry.options, "left")
    assert standalone[const.CONF_BED_TYPE] == "rondure"


async def test_one_receiver_is_told_when_the_new_app_has_no_left_and_right_controls(
    hass, enable_custom_integrations
):
    entry = one_receiver_with_sides(hass)
    before = dict(entry.data)
    result = await reconfigure(hass, entry, {const.CONF_BED_TYPE: "motosleep"})
    assert result["step_id"] == "migration_split"
    assert "has no Left and Right controls" in result["description_placeholders"]["reason"]
    assert entry.data == before


def test_a_rebuilt_pair_lets_nothing_shadow_a_sides_new_setup():
    left = {CONF_ADDRESS: LEFT, CONF_NAME: "Left bed", const.CONF_BED_TYPE: "bedgear"}
    right = {CONF_ADDRESS: RIGHT, CONF_NAME: "Right bed", const.CONF_BED_TYPE: "bedgear"}
    entry_data = {
        **build_pair_entry_data(left, right, name="Our bed", left_origin=("left-entry", LEFT)),
        # Shared settings saved on the parent while the beds were combined.
        const.CONF_MOTOR_COUNT: 3,
        const.CONF_HAS_MASSAGE: True,
    }
    options = {const.CONF_MOTOR_PULSE_COUNT: 7, const.CONF_PROFILE_REVIEW_KEPT: ["bedgear"]}
    setups = {
        "left": {**left, const.CONF_BED_TYPE: "motosleep", const.CONF_MOTOR_COUNT: 2},
        "right": {**right, const.CONF_BED_TYPE: "motosleep", const.CONF_MOTOR_COUNT: 2},
    }
    data, new_options = rebuild_pair_entry_data(entry_data, options, setups, {})

    for side, setup in setups.items():
        assert side_setup(data, side, new_options) == setup
        assert get_child(data, side)[KEY_ORIGIN_DATA] == setup
    # A setting both sides agree on stays shared; one they dropped is gone.
    assert data[const.CONF_MOTOR_COUNT] == 2
    assert const.CONF_HAS_MASSAGE not in data
    assert get_child(data, "left")["absorbed_entry_id"] == "left-entry"
    # Only options no side reads stay options.
    assert new_options == {const.CONF_PROFILE_REVIEW_KEPT: ["bedgear"]}


async def test_turning_sides_off_keeps_the_controls_the_bed_itself_has_per_side(hass):
    entry = one_receiver_with_sides(hass)
    registry = er.async_get(hass)
    # The app the bed changed to since has a control of its own for one side.
    own = registry.async_get_or_create(
        "number", const.DOMAIN, f"{LEFT}_firmness_left", config_entry=entry
    )
    copy = registry.async_get_or_create(
        "button", const.DOMAIN, f"{LEFT}_preset_flat_left", config_entry=entry
    )
    with (
        patch.object(hass.config_entries, "async_unload", return_value=True),
        patch.object(hass.config_entries, "async_setup", return_value=True),
        patch(
            "custom_components.adjustable_bed.entity_sweep.built_unique_ids",
            return_value=frozenset({own.unique_id}),
        ),
    ):
        await async_unpair_entry(hass, entry)
    assert registry.async_get(own.entity_id) is not None
    assert registry.async_get(copy.entity_id) is None
