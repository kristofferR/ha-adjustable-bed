"""Capture data stays independent of the controller catalog while covering its routes."""

from __future__ import annotations

import json

import pytest

from custom_components.adjustable_bed import const
from scripts import wire_inputs, wire_store


def test_each_scenario_has_one_owner_and_each_bed_has_its_default() -> None:
    inputs = wire_inputs.load_inputs()
    assert set(const.SUPPORTED_BED_TYPES) == {s.bed_type for s in inputs.scenarios.values()}
    for bed in const.SUPPORTED_BED_TYPES:
        assert inputs.scenarios[bed].bed_type == bed
    snapshot = wire_store.load()
    assert inputs.families == {
        name: sorted(rows) for name, rows in wire_store.families(snapshot).items()
    }


@pytest.mark.parametrize(
    ("sid", "family", "default_writes"),
    [
        ("konfurt:2:no_response", "keeson", ["write"]),
        ("softide:1:care:no_response", "sleep_assistant", ["write"]),
        ("hjbed:props_wwr", "hjbed", ["write", "write-without-response"]),
    ],
)
def test_helper_characteristic_roles_match_capture(
    sid: str, family: str, default_writes: list[str]
) -> None:
    scenario, layout = wire_inputs.case(sid)
    assert scenario.properties and scenario.property_target
    case = wire_store.load(family=family)["scenarios"][sid]
    props = layout["properties"]
    assert props == case["info"]["setup"]["gatt"]["properties"]
    assert ["notify"] in props.values()
    assert props[scenario.property_target] == ["write-without-response"]
    _, default = wire_inputs.case(scenario.bed_type)
    assert default["properties"][scenario.property_target] == default_writes


def test_layouts_are_local_or_explicitly_shared(tmp_path) -> None:
    (tmp_path / "_shared.json").write_text('{"layouts": {}}')
    (tmp_path / "a.json").write_text(
        json.dumps(
            {
                "layouts": {"a": {"pool": ["sensor"]}},
                "scenarios": {"a": {"bed_type": "a"}},
            }
        )
    )
    path = tmp_path / "b.json"
    path.write_text(json.dumps({"scenarios": {"b": {"bed_type": "b", "layout_id": "a"}}}))
    with pytest.raises(ValueError, match="no local or shared layout"):
        wire_inputs.load_inputs(root=tmp_path)
    assert set(wire_inputs.load_inputs("a", root=tmp_path).scenarios) == {"a"}
    path.write_text('{"scenarios": {"b": {}, "b": {}}}')
    with pytest.raises(ValueError, match="duplicate JSON key"):
        wire_inputs.load_inputs(root=tmp_path)


def test_variant_tables_keep_their_explicit_selections() -> None:
    scenarios = wire_inputs.load_inputs().scenarios
    for bed, table in VARIANT_ROUTES.items():
        if bed not in const.SUPPORTED_BED_TYPES:
            continue
        variants = [key for key in getattr(const, table) if key != const.VARIANT_AUTO]
        if bed == "adjustamattress":
            variants = [*variants[:3], variants[-1]]
        for key in variants:
            if bed == "solace" and key in ("flexirest", "homekobo", "motion_flex", "sleep_sophie"):
                # These profiles have named or configured routes.
                assert any(
                    s.bed_type == bed and s.protocol_variant == key for s in scenarios.values()
                )
                continue
            assert scenarios[f"{bed}:{key}"].protocol_variant == key


def test_profile_catalogs_retain_all_routes_and_sampling() -> None:
    """Adding a product to a previously enumerated table must still require new inputs."""
    from custom_components.adjustable_bed.beds.richmat_mh.controller import selectable_models
    from custom_components.adjustable_bed.beds.rmcontrol.products_2141 import PRODUCTS_2141
    from custom_components.adjustable_bed.profiles import (
        avocado_2,
        bobpowerbase,
        cheerssleep,
        comfort_enhancement3,
        comfortbase,
        comfortbase_ore,
        dreamsense,
        easyctrl,
        flexx_link,
        flexx_motion,
        jerome_adjustable_base,
        l2motion,
        leva,
        lp_comfort,
        luna,
        mlily0,
        mlily_classic,
        mlily_remote,
        moodbase,
        motionflex,
        nordic_ergo,
        okin_gateway_apps,
        ormatek_smartbed,
        personal_comfort,
        qms_trimix,
        richmat,
        richmat_mh_apps,
        richmat_thomas,
        saatva,
        simmons_blue,
        smart_sleep,
        softide,
        suta,
        symphony_sleep,
        vivasleep,
        xpbase,
    )

    scenarios = wire_inputs.load_inputs().scenarios
    expected = set()
    for code in PRODUCTS_2141:
        sid = f"rmcontrol:2141:{code}"
        assert scenarios[sid].entry_data[const.CONF_RMCONTROL_PRODUCT] == f"21.4.1:{code}"
        expected.add(sid)
    for bed, products in (
        ("comfort_enhancement3", comfort_enhancement3.PROFILES),
        ("ormatek_smartbed", ormatek_smartbed.PROFILES),
        ("bedtech", richmat.BEDTECH_APP_PROFILES),
        ("comfortbase", comfortbase.PRODUCTS),
        ("alya", const.ALYA_LAYOUTS),
        ("eshine_okin", const.ESHINE_OKIN_PROFILES),
        ("easyctrl", easyctrl.MODELS),
        ("cheerssleep", cheerssleep.MODELS),
        ("dreamsense", dreamsense.PROFILES),
        ("suta", suta.ROUTES),
    ):
        expected.update(f"{bed}:{product}" for product in products)
    for bed, products, default in (
        ("lp_comfort", lp_comfort.CATALOG, 10000),
        ("saatva", saatva.LAYOUTS, "bt2000_standard"),
        ("personal_comfort", personal_comfort.PROFILES, "malouf"),
        ("comfortbase_ore", comfortbase_ore.MODELS, "0"),
        ("qms_trimix", qms_trimix.MODEL_CHOICES, scenarios["qms_trimix"].protocol_variant),
        ("simmons_blue", simmons_blue.LAYOUTS, simmons_blue.DEFAULT_LAYOUT),
        ("l2motion", l2motion.LAYOUT_EXAMPLES, "01"),
        ("vivasleep", vivasleep.LAYOUT_EXAMPLES, "00"),
        ("moodbase", moodbase.LAYOUT_EXAMPLES, "01"),
    ):
        expected.update(f"{bed}:{product}" for product in products if product != default)
    expected.update(f"smart_sleep:p1_{model}" for model in smart_sleep.MODELS if model)
    expected.update(
        f"{const.BED_TYPE_LUNA}:{route.value}" for route in luna.Route if route != luna.Route.OKIN
    )
    expected.update(f"leva:{model}:nordic" for model in leva.MODELS if model != "ascent")
    for bed, app in okin_gateway_apps.PROFILES.items():
        if bed != const.BED_TYPE_BICOFLEX:
            expected.update(f"{bed}:{layout}" for layout in tuple(app.layouts)[1:])
    for bed in const.RICHMAT_MH_BED_TYPES:
        if bed in const.RICHMAT_MH_APP_CATALOGS:
            models = richmat_mh_apps.models(const.RICHMAT_MH_APP_CATALOGS[bed])
        else:
            models = selectable_models(const.RICHMAT_MH_APPS[bed])
        if bed == const.BED_TYPE_RICHMAT_THOMAS:
            selected = richmat_thomas.EXAMPLE_LAYOUTS
        elif bed == const.BED_TYPE_POSH_LAVISH:
            selected = models
        else:
            selected = [models[0], models[len(models) // 2]]
        expected.update(f"{bed}:model_{m}" for m in selected)
    for variant in const.ORE_GATT_ROUTED_VARIANTS:
        expected.update(f"{variant}:{p}:{n}" for p in ("P1", "P2") for n in (2, 3, 4))
    expected.update(
        f"{bed}:class:{key}" for bed in const.MOTECK_TBA3_BED_TYPES for key in ("2", "4", "5")
    )
    for bed, products, routes in (
        ("bobpowerbase", bobpowerbase.PROFILE_CHOICES, bobpowerbase.WIRE.transports),
        ("symphony_sleep", symphony_sleep.MODELS, symphony_sleep.PROFILES),
        ("mlily_classic", mlily_classic.LEGACY_FACEPLATES, ("w1", "n1")),
        ("xpbase", xpbase.PROFILES, ("dreamsense", "dreamsense:gatt:1")),
        ("nordic_ergo", nordic_ergo.PROFILES, ("dreamsense", "dreamsense:gatt:1")),
        ("flexx_motion", flexx_motion.PROFILES, ("gatt:0", "gatt:1")),
    ):
        expected.update(f"{bed}:{product}:{route}" for product in products for route in routes)
    for bed, products in (
        ("mlily0", mlily0.PROFILES),
        ("mlily_remote", mlily_remote.PROFILES),
        ("motionflex", motionflex.PRODUCTS),
    ):
        expected.update(
            f"{bed}:{product}:{route}"
            for product in products
            for route in ("n1", "w1", "w2", "w3", "w4", "w5")
        )
    expected.update(
        f"avocado_2:{model}:{route}"
        for model in avocado_2.PROFILES for route in ("n1", "w1")
        if (model, route) != (scenarios["avocado_2"].protocol_variant, "n1")
    )
    jerome = [s for s in scenarios.values() if s.bed_type == const.BED_TYPE_JEROME_ADJUSTABLE_BASE]
    assert {s.protocol_variant for s in jerome} == set(jerome_adjustable_base.ALL_PRODUCTS)
    assert {s.layout_id for s in jerome} >= {
        "dorsal", "dorsal:n1", *(f"topcare:w{i}" for i in range(1, 6))
    }
    for product, profile in flexx_link.PROFILES.items():
        expected.update(
            f"flexx_link:{product}:gatt:{route}" for route in ((1,) if profile.side else (0, 1))
        )
    for model in softide.MODELS:
        for route in softide.ROUTES:
            expected.update(f"softide:{model}:{route}{suffix}" for suffix in ("", ":no_response"))
    # The corresponding bare scenarios exercise these default combinations.
    expected -= {
        "softide:3:primary",
        "flexx_link:RFRN:gatt:1",
        "symphony_sleep:400E:box1",
        f"mlily_classic:{scenarios['mlily_classic'].protocol_variant}:w1",
    }
    assert not expected - scenarios.keys()


VARIANT_ROUTES: dict[str, str] = {
    "keeson": "KEESON_VARIANTS",
    "richmat": "RICHMAT_VARIANTS",
    "linak": "LINAK_VARIANTS",
    "octo": "OCTO_VARIANTS",
    "smartbed": "SMARTBED_VARIANTS",
    "okin_cst": "OKIN_CST_VARIANTS",
    "okin_64bit": "OKIN_64BIT_VARIANTS",
    "simmons": "SIMMONS_VARIANTS",
    "qplus_app": "QPLUS_VARIANTS",
    "rondure": "RONDURE_VARIANTS",
    "remacro": "REMACRO_VARIANTS",
    "sleepys_box25": "SLEEPYS_BOX25_VARIANTS",
    "adjustable_lumbar": "ADJUSTABLE_LUMBAR_VARIANTS",
    "adjustable_bed": "ADJUSTABLE_BED_VARIANTS",
    "bedsense": "BEDSENSE_VARIANTS",
    "comfort_enhancements": "COMFORT_ENHANCEMENTS_VARIANTS",
    "jobs": "JOBS_VARIANTS",
    "zseries": "ZSERIES_VARIANTS",
    "solace": "SOLACE_VARIANTS",
    "svane": "SVANE_VARIANTS",
    "star_elevate": "STAR_ELEVATE_VARIANTS",
    "doublesleep": "DOUBLESLEEP_VARIANTS",
    "kaidi": "KAIDI_VARIANTS",
    "adjustamattress": "ADJUSTAMATTRESS_VARIANTS",
}


def test_family_refresh_can_extend_its_plan_but_must_retain_old_commands(tmp_path) -> None:
    from copy import deepcopy

    original = wire_store.load(family="linak")
    wire_store.split(original, tmp_path)
    family = "linak"
    catalog = wire_store.read_index(tmp_path)
    extended = deepcopy(original)
    extra = deepcopy(extended["scenarios"][family])
    extended["scenarios"]["additional-fault"] = extra
    wire_store.validate(extended, catalog, family)
    wire_store.preserve_rows(original, extended)
    del extended["scenarios"][family]["commands"]["lease:stop"]
    with pytest.raises(ValueError, match="lost commands.+lease:stop"):
        wire_store.preserve_rows(original, extended)
    with pytest.raises(ValueError, match="lost scenario"):
        wire_store.preserve_rows(extended, original)
