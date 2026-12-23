"""The key Richmat apps draw as "Factory Reset" is sent only after a confirmation."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.entity_specs import ControllerButtonSpec
from custom_components.adjustable_bed.beds.richmat_classic.profiles import APP_NAMES, load_catalog
from custom_components.adjustable_bed.button import (
    ControllerActionButton,
    _combined_controller_buttons_for,
)
from custom_components.adjustable_bed.const import DOMAIN, SIDE_BOTH
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles.richmat_early import APPS as EARLY_APPS
from custom_components.adjustable_bed.services import _require_held_control, async_register_services
from tests.test_paired_coordinator import _pair
from tests.test_richmat_classic import controller, packets
from tests.test_richmat_classic import instant as instant
from tests.test_richmat_nisco_supreme import make
from tests.test_richmat_page_apps import make as page_app

# These build from their own profiles and name the key "Reset bed settings".
CLASSIC_APPS = sorted(set(APP_NAMES) - set(EARLY_APPS) - {"svenson"})
RESET = "Factory reset"


def _coordinator(**data: str) -> MagicMock:
    async def run(function: Any, *args: Any) -> Any:
        return function(*args)

    coordinator = MagicMock()
    coordinator.address = "AA:BB:CC:DD:EE:66"
    coordinator.cancel_command = asyncio.Event()
    coordinator.entry.data = data
    coordinator.hass.async_add_executor_job = run
    coordinator.hass.async_add_import_executor_job = run
    return coordinator


def _resets(bed: Any) -> list[ControllerButtonSpec]:
    return [s for s in bed.controller_button_specs if RESET.lower() in s.name.lower()]


def _safe(spec: ControllerButtonSpec) -> bool:
    return (
        spec.requires_confirmation
        and spec.enforce_confirmation
        and spec.hold is None
        and not spec.entity_registry_enabled_default
    )


@pytest.mark.parametrize("app", CLASSIC_APPS)
async def test_every_classic_remote_asks_before_its_reset(app: str) -> None:
    # EQRM and GXRM send another code from the key with the same picture.
    resets = {
        layout: codes
        for layout, model in load_catalog(app).models.items()
        if (codes := [
            c for c in model.controls
            if c.short == "62" or (layout, c.short) in (("EQRM", "CB"), ("GXRM", "BE"))
        ])
    }
    assert resets
    for layout, keys in resets.items():
        coordinator = _coordinator(protocol_variant=app, product_type=layout)
        bed: Any = await create_controller(coordinator, "richmat_classic_apps", app, None)
        for wire in ("FRAMED", "RAW"):
            bed._wire = wire
            specs = _resets(bed)
            assert len(specs) >= len(keys), (layout, wire)
            assert all(_safe(spec) for spec in specs), (layout, wire)


@pytest.mark.parametrize(
    ("bed_type", "variant", "data"),
    [
        ("galaxy", "ABRM", {}),
        ("sleepmor", "T4RN", {}),  # sends 22
        ("goodvibe", "selector-0023", {}),
        ("mlily", "abrm", {}),
        ("gmmotor", None, {"product_type": "ABRM"}),
        ("richmat_app", "6HRM", {}),
        ("sleepmor", "UZRM", {}),
        ("longlife", "UZRM", {}),
        ("richmat_idealbed", "model_3i", {}),
        ("richmat_nisco", "model_6hrm", {}),
        ("bedtech_classic", "model_3i", {}),
        ("richmat_thomas", "model_3i", {}),
    ],
)
async def test_the_other_app_families_ask_too(
    bed_type: str, variant: str | None, data: dict[str, str]
) -> None:
    bed = await create_controller(_coordinator(**data), bed_type, variant, None)
    (spec,) = _resets(bed)
    assert _safe(spec)


def _classic(app: str, layout: str) -> tuple[Any, Any]:
    return (controller if app == "avocadoecobase" else page_app)(app, layout)


# One released app, and page apps with both reset codes.
CLASSIC_RESETS = pytest.mark.parametrize(
    ("app", "layout", "frame"),
    [
        ("avocadoecobase", "ABRM", "6e010062d1"),
        ("mika", "UZRM", "6e010062d1"),
        ("ohkawa", "EQRM", "6e0100cb3a"),
    ],
)


@CLASSIC_RESETS
async def test_only_a_confirmed_press_sends_the_reset(
    instant: AsyncMock, app: str, layout: str, frame: str
) -> None:
    bed, coordinator = _classic(app, layout)
    (spec,) = _resets(bed)
    coordinator.capability_controller = coordinator.controller = bed

    async def run(command: Any, **_kwargs: Any) -> None:
        await command(bed)

    coordinator.async_execute_controller_command = run
    button = ControllerActionButton(coordinator, spec)

    with pytest.raises(ServiceValidationError):
        await button.async_press()
    with pytest.raises(ServiceValidationError):
        await button.async_press_confirmed(False)
    assert packets(coordinator) == []

    await button.async_press_confirmed(True)
    assert packets(coordinator)[0] == frame


async def test_a_hold_cannot_send_the_reset() -> None:
    # Good Vibe lists every tap as a control that can be held.
    coordinator = _coordinator()
    bed = await create_controller(coordinator, "goodvibe", "selector-0023", None)
    (spec,) = _resets(bed)
    assert spec.key in bed.held_control_options
    with pytest.raises(ServiceValidationError) as error:
        _require_held_control(coordinator, bed, spec.key)
    assert error.value.translation_key == "button_confirmation_required"


async def test_the_jerome_action_needs_the_confirmation() -> None:
    coordinator = _coordinator(protocol_variant="jerome2", product_type="ABRM")
    bed: Any = await create_controller(coordinator, "richmat_classic_apps", "jerome2", None)
    with pytest.raises(ServiceValidationError) as error:
        bed.validate_action("reset")
    assert error.value.translation_key == "confirmation_required"
    assert bed.validate_action("reset", confirm=True).name == RESET


@CLASSIC_RESETS
async def test_a_pairs_reset_for_both_sides_stays_and_asks(
    instant: AsyncMock, app: str, layout: str, frame: str
) -> None:
    pair, left, right = _pair([])
    beds = [_classic(app, layout) for _ in range(2)]
    left.capability_controller, right.capability_controller = beds[0][0], beds[1][0]
    (spec,) = _resets(beds[0][0])
    (button,) = [
        entity for entity in _combined_controller_buttons_for(pair, [left, right])
        if entity.unique_id == pair.entity_unique_id(f"{spec.key}_both")
    ]
    assert button.extra_state_attributes["requires_confirmation"] is True

    async def both(command: Any, **_kwargs: Any) -> None:
        for bed, _ in beds:
            await command(bed)

    with patch.object(pair, "async_execute_controller_command", side_effect=both):
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        assert [packets(coordinator) for _, coordinator in beds] == [[], []]
        await button.async_press_confirmed(True)
    assert [packets(coordinator)[0] for _, coordinator in beds] == [frame] * 2


async def test_the_app_control_action_needs_the_confirmation(hass) -> None:
    bed = make("nisco", "6hrm")
    coordinator: Any = bed._coordinator
    coordinator.capability_controller = bed
    coordinator.async_execute_controller_command = AsyncMock()
    coordinator.stop_epoch = 0
    await async_register_services(hass)
    data = {"device_id": ["bed"], "action": "press", "control": RESET}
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
