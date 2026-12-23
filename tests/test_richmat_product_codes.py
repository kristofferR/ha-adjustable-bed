"""The vendor's product library reaches several apps; each table must keep every code of it."""

from __future__ import annotations

import pytest

from custom_components.adjustable_bed.beds.galaxy.catalog import CATALOG as GALAXY
from custom_components.adjustable_bed.beds.goodvibe.catalog import PRODUCTS
from custom_components.adjustable_bed.beds.goodvibe.controller import (
    GOODVIBE_CATALOG,
    GoodVibeController,
)
from custom_components.adjustable_bed.beds.rmcontrol.profiles import (
    RICHMAT_PRODUCT_CODES,
    get_product_profile,
)
from custom_components.adjustable_bed.profiles import mlily
from custom_components.adjustable_bed.profiles.dorsal import products as dorsal_products
from tests.test_goodvibe import coordinator as coordinator


@pytest.mark.parametrize(
    ("layout", "codes"),
    [
        # CLRM's pillow keys drive what other products call the lumbar motor, and back.
        ("CLRM", {"LumberUp": 0x41, "LumberDown": 0x42, "PillowUp": 0x3F, "PillowDown": 0x40}),
        ("BWRN", {"AllMotorUp": 0x43, "AllMotorDown": 0x44}),
        ("CORN", {"HeadAndFootUp": 0x56, "HeadAndFootDown": 0x57}),
    ],
)
def test_good_vibe_products_send_their_own_codes(coordinator, layout, codes):
    product = next(key for key, product in PRODUCTS.items() if product.label == layout)
    controller = GoodVibeController(coordinator, profile=product)
    sent = {
        controller.actions[key].label.removeprefix("deviceFunctionItem"): controller.actions[key].short
        for key in controller.control_actions
    }
    assert codes.items() <= sent.items()


def _codes(app: str) -> dict[str, list[tuple[str, tuple[int, ...]]]]:
    """Each product's main-page controls: framed tap, single-byte tap and long press."""
    if app == "dorsal":
        return {
            code: [(c.action, (key[1], key[0])) for c in product.controls if (key := c.short or c.sustain)]
            for code, product in dorsal_products().items()
        }
    if app != "rmcontrol":
        catalog = {"goodvibe": GOODVIBE_CATALOG, "galaxy": GALAXY}.get(app) or mlily.catalog()
        return {
            product.label: [
                (action.label, (action.short, action.legacy_short, action.long))
                for detail in product.actions
                for action in [catalog.product_actions.get(key, {}).get(detail) or catalog.actions[detail]]
            ]
            for key, product in catalog.products.items()
        }
    return {
        code: [
            (
                action.action,
                (action.short_opcode, action.nordic_short_opcode, action.long_opcode),
            )
            for action in profile.actions
            if action.getter == "get _ detailsPageDisplayList"
        ]
        for code in RICHMAT_PRODUCT_CODES
        if (profile := get_product_profile(code)) is not None
    }


@pytest.mark.parametrize("app", ["goodvibe", "galaxy", "mlily", "dorsal"])
def test_apps_agree_on_every_shared_product(app):
    """The apps ship the vendor's one product library, so a dropped code shows up here."""
    reference = _codes("rmcontrol")
    compared = 0
    for code, controls in _codes(app).items():
        if (app, code) == ("galaxy", "RURN"):
            continue  # Galaxy's record has no key of its own for lumbar and pillow.
        known: dict[str, set[tuple[int, ...]]] = {}
        for label, codes in reference.get(code, ()):
            known.setdefault(label, set()).add(codes)
        for label, codes in controls:
            if label in known:
                compared += 1
                assert codes in {row[: len(codes)] for row in known[label]}, (code, label)
    assert compared > 10000
