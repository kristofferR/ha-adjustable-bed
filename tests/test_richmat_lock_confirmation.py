"""The key that locks a Richmat control box is sent only after a confirmation."""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.catalog_buttons import catalog_button
from custom_components.adjustable_bed.beds.entity_specs import ControllerButtonSpec
from custom_components.adjustable_bed.beds.richmat_classic.profiles import load_catalog
from custom_components.adjustable_bed.beds.rmcontrol.controller import RmcontrolController
from custom_components.adjustable_bed.button import (
    ControllerActionButton,
    _button_entities_for,
    _combined_controller_buttons_for,
)
from custom_components.adjustable_bed.const import DOMAIN, SIDE_BOTH
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles.richmat_remote_apps import controls, products
from custom_components.adjustable_bed.services import _require_held_control, async_register_services
from custom_components.adjustable_bed.setup_questions import setup_profile
from tests.test_paired_coordinator import _pair
from tests.test_richmat_classic import controller, packets
from tests.test_richmat_classic import instant as instant
from tests.test_richmat_factory_reset import CLASSIC_APPS, _coordinator
from tests.test_richmat_nisco_supreme import make

FRAME = "6e010084f3"
# The remotes with a lock key, as their code appears in a setup choice.
LOCKED = {
    *(code for code, remote in products("longlife").items() if "ControlBoxLock" in controls(remote)),
    *("A5RN", "AFRN", "BBRN", "CFRM", "DDRN", "FBRN", "FCRN", "GARM", "HLRM", "ZQRM"),
}
FAMILIES = (
    "goodvibe", "galaxy", "mlily", "gmmotor", "richmat_app", "sleepmor", "longlife",
    "smart_base", "richmat_easy_rest", "bedtech_bed_control", "mlily_classic", "enso2", "xpbase",
    "richmat_revive", "richmat_blvd_home", "richmat_idealbed", "richmat_nisco",
    "richmat_mlily_supreme", "bedtech_classic", "doctor_sleep", "rmbed", "rm_smart_bed",
    "richmat_thomas", "richmat_tx", "richmat_americanstar", "bailey_bed_control",
    "wsilver_products",
)


def _locks(bed: Any) -> list[ControllerButtonSpec]:
    """The buttons that lock the box, not the speaker's or the light's lock."""
    return [
        spec for spec in bed.controller_button_specs
        if re.search(r"\block\b", spec.name, re.IGNORECASE)
        and not re.search(r"\b(?:music|light) lock\b", spec.name, re.IGNORECASE)
    ]


def _asks(spec: ControllerButtonSpec) -> bool:
    return spec.requires_confirmation and spec.enforce_confirmation and spec.hold is None


@pytest.mark.parametrize("app", CLASSIC_APPS)
async def test_every_classic_remote_asks_before_it_locks(app: str) -> None:
    for layout, model in load_catalog(app).models.items():
        keys = [
            c for c in model.controls
            if c.visibility == "visible"
            and not {"gone", "invisible", "8", "4"} & set(c.ancestor_visibility)
            and (
                c.resource_keys.get("press_short") == "@string/k_lock" and not c.excluded_short
                or c.resource_keys.get("press_long") == "@string/k_lock"
                and c.status == 3 and not c.excluded_long
            )
        ]
        if not keys:
            continue
        coordinator = _coordinator(protocol_variant=app, product_type=layout)
        bed: Any = await create_controller(coordinator, "richmat_classic_apps", app, None)
        for wire in ("FRAMED", "RAW"):
            bed._wire = wire
            specs = _locks(bed)
            # Jerome's remotes leave out the speaker keys, and this lock with them.
            assert specs or app == "jerome2" and keys[0].short == "D9", (layout, wire)
            assert all(_asks(spec) for spec in specs), (layout, wire)


@pytest.mark.parametrize("bed_type", FAMILIES)
async def test_every_other_app_asks_before_it_locks(bed_type: str) -> None:
    profile = setup_profile(bed_type)
    assert profile is not None
    question = profile.questions[0]
    found = 0
    for value, label in question.options({}).items():
        if not any(code in f"{value} {label}".upper() for code in LOCKED):
            continue
        coordinator = _coordinator(protocol_variant=value, ble_device_name="QRRM1")
        coordinator.entry.data[question.key] = value
        bed: Any = await create_controller(coordinator, bed_type, value, None)
        specs = _locks(bed)
        if bed_type == "enso2":
            bed._raw = True
            specs += _locks(bed)
        found += len(specs)
        assert all(_asks(spec) for spec in specs), value
        if bed.supports_child_lock:
            assert "child_lock_toggle" in bed.replaced_standard_button_keys, value
            assert "child_lock_toggle" in {spec.key for spec in specs}, value
    assert found


async def test_rmcontrol_dorsal_and_svenson_ask_before_they_lock() -> None:
    from custom_components.adjustable_bed.beds.dorsal.controller import DorsalController

    beds: dict[str, Any] = {
        **{
            f"rmcontrol {code}": RmcontrolController(_coordinator(), code, is_wilinke=True)
            for code in ("AORM", "DSRM", "FGRM", "FRRM")
        },
        **{f"dorsal {code}": DorsalController(_coordinator(), "cprn", code) for code in ("AORM", "FGRM")},
    }
    for layout in ("AORM", "DSRM", "FGRM"):
        coordinator = _coordinator(protocol_variant="svenson", product_type=layout)
        beds[f"svenson {layout}"] = await create_controller(
            coordinator, "richmat_classic_apps", "svenson", None
        )
    for name, bed in beds.items():
        specs = _locks(bed)
        assert specs and all(_asks(spec) for spec in specs), name


def test_other_makers_locks_do_not_ask() -> None:
    # Okin beds build these through the same function.
    for name in ("Child lock", "Toggle control lock"):
        spec = catalog_button("okin", name, AsyncMock())
        assert spec is not None and not spec.requires_confirmation


@pytest.mark.parametrize(("layout", "name"), [("DSRM", "Lock"), ("K2RM", "Lock")])
async def test_only_a_confirmed_press_locks(instant: AsyncMock, layout: str, name: str) -> None:
    bed, coordinator = controller(layout=layout)
    spec = next(s for s in bed.controller_button_specs if s.name == name)
    if layout == "K2RM":  # A long press of Flat, released enabled as "Save Flat".
        assert spec.key == "richmat_classic_8_long" and spec.entity_registry_enabled_default
    coordinator.capability_controller = coordinator.controller = bed

    async def run(command: Any, **_kwargs: Any) -> None:
        await command(bed)

    coordinator.async_execute_controller_command = run
    button = ControllerActionButton(coordinator, spec)
    with pytest.raises(ServiceValidationError):
        await button.async_press()
    assert packets(coordinator) == []
    await button.async_press_confirmed(True)
    assert packets(coordinator)[0] == FRAME


@pytest.mark.parametrize("bed_type", ["smart_base", "mlily_classic"])
async def test_the_standard_child_lock_button_keeps_its_identity(bed_type: str) -> None:
    coordinator = _coordinator(protocol_variant="AORM", product_type="AORM")
    bed = await create_controller(coordinator, bed_type, "AORM", None)
    coordinator.capability_controller = coordinator.controller = bed
    coordinator.entity_unique_id = lambda key: f"bed_{key}"
    with patch("custom_components.adjustable_bed.button._massage_entities_enabled", return_value=True):
        (button,) = [
            entity for entity in _button_entities_for(MagicMock(), coordinator)
            if entity.unique_id == "bed_child_lock_toggle"
        ]
    assert isinstance(button, ControllerActionButton)
    assert button.translation_key == "child_lock_toggle"
    assert button.icon == "mdi:lock"
    assert button.entity_registry_enabled_default
    with pytest.raises(ServiceValidationError):
        await button.async_press()


@pytest.mark.parametrize(
    ("bed_type", "variant", "data", "enum"),
    [
        ("goodvibe", "selector-0234", {}, None),
        ("gmmotor", None, {"product_type": "FGRM"}, "gm_0"),
    ],
)
async def test_a_hold_cannot_lock(
    bed_type: str, variant: str | None, data: dict[str, str], enum: str | None
) -> None:
    # A three-second hold of these keys sends the long press, which locks.
    coordinator = _coordinator(**data)
    bed = await create_controller(coordinator, bed_type, variant, None)
    key = enum or _locks(bed)[0].key.removesuffix("_long")
    with pytest.raises(ServiceValidationError):
        _require_held_control(coordinator, bed, key)


async def test_a_pairs_lock_for_both_sides_stays_and_asks(instant: AsyncMock) -> None:
    pair, left, right = _pair([])
    beds = [controller(layout="DSRM") for _ in range(2)]
    left.capability_controller, right.capability_controller = beds[0][0], beds[1][0]
    (spec,) = _locks(beds[0][0])
    (button,) = [
        entity for entity in _combined_controller_buttons_for(pair, [left, right])
        if entity.unique_id == pair.entity_unique_id(f"{spec.key}_both")
    ]

    async def both(command: Any, **_kwargs: Any) -> None:
        for bed, _ in beds:
            await command(bed)

    with patch.object(pair, "async_execute_controller_command", side_effect=both):
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        assert [packets(coordinator) for _, coordinator in beds] == [[], []]
        await button.async_press_confirmed(True)
    assert [packets(coordinator)[0] for _, coordinator in beds] == [FRAME] * 2


async def test_the_jerome_action_needs_the_confirmation() -> None:
    coordinator = _coordinator(protocol_variant="jerome2", product_type="DSRM")
    bed: Any = await create_controller(coordinator, "richmat_classic_apps", "jerome2", None)
    with pytest.raises(ServiceValidationError) as error:
        bed.validate_action("lock")
    assert error.value.translation_key == "confirmation_required"
    assert bed.validate_action("lock", confirm=True).name == "Lock"


async def test_the_app_control_action_needs_the_confirmation(hass) -> None:
    bed = make("nisco", "cfrm")
    coordinator: Any = bed._coordinator
    coordinator.capability_controller = bed
    coordinator.async_execute_controller_command = AsyncMock()
    coordinator.stop_epoch = 0
    await async_register_services(hass)
    data = {"device_id": ["bed"], "action": "press", "control": "Smart set lock on/off"}
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(coordinator, SIDE_BOTH)], []),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await hass.services.async_call(DOMAIN, "richmat_mh_control", data, blocking=True)
        assert error.value.translation_key == "confirmation_required"
        coordinator.async_execute_controller_command.assert_not_awaited()
        await hass.services.async_call(
            DOMAIN, "richmat_mh_control", {**data, "confirmed": True}, blocking=True
        )
    coordinator.async_execute_controller_command.assert_awaited_once()


@pytest.mark.parametrize(("family", "suffix"), [("goodvibe", ""), ("galaxy", ""), ("mlily", ""), ("dorsal", " on/off")])
async def test_the_speaker_s_lock_key_is_not_called_the_bed_s(family: str, suffix: str) -> None:
    """One key with a lock on it: its tap sends the speaker's D9, three seconds lock the bed."""
    if family == "dorsal":
        from custom_components.adjustable_bed.beds.dorsal.controller import DorsalController

        bed: Any = DorsalController(_coordinator(), "cprn", "FGRM")
    else:
        profile = setup_profile(family)
        assert profile is not None
        question = profile.questions[0]
        value = next(v for v, label in question.options({}).items() if "FGRM" in f"{v} {label}".upper())
        coordinator = _coordinator(protocol_variant=value, ble_device_name="QRRM1")
        coordinator.entry.data[question.key] = value
        bed = await create_controller(coordinator, family, value, None)
    names = {spec.key: spec for spec in _locks(bed)}
    tap = next(spec for key, spec in names.items() if key + "_long" in names)
    assert tap.name == "Speaker lock" and _asks(tap)
    assert names[tap.key + "_long"].name == ("Controller lock" if suffix else "Control box lock") + suffix
