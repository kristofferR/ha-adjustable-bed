"""Guards for entity names, translation sync, confirm/hold rules, and card placement safety."""

from __future__ import annotations

import json
import re
from pathlib import Path

from custom_components.adjustable_bed.beds.entity_specs import ControllerButtonSpec
from custom_components.adjustable_bed.button import ControllerActionButton

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = REPO_ROOT / "custom_components" / "adjustable_bed"
STRINGS_PATH = PACKAGE / "strings.json"
EN_PATH = PACKAGE / "translations" / "en.json"
CARD_PLACEMENTS_PATH = REPO_ROOT / "tests" / "fixtures" / "card_placements.json"

_FORBIDDEN_ENTITY_NAME = re.compile(
    r"\(app\)|\bRaw\s|\b0x[0-9a-fA-F]+\b|\baxis\s+\d|\bPart\s+\d|\bcode\b|\bfield\b"
)
_DESTRUCTIVE_BUTTON_KEY = re.compile(r"(?:^|_)(?:save|program|reset|delete|clear|unlink)(?:_|$)")


def test_strings_and_english_translation_are_identical() -> None:
    """strings.json and translations/en.json must stay byte-identical."""
    assert STRINGS_PATH.read_bytes() == EN_PATH.read_bytes(), (
        "strings.json and translations/en.json differ; keep them byte-identical"
    )


def test_entity_names_follow_conventions() -> None:
    """Entity names must be user-facing sentence case without protocol jargon or ALL-CAPS labels."""
    strings = json.loads(STRINGS_PATH.read_text(encoding="utf-8"))
    offenders: list[str] = []
    for domain, entries in strings.get("entity", {}).items():
        for key, value in entries.items():
            name = value.get("name", "")
            if not name:
                continue
            if name != name.strip() or "  " in name:
                offenders.append(f"{domain}:{key} has stray whitespace: {name!r}")
            if _FORBIDDEN_ENTITY_NAME.search(name):
                offenders.append(f"{domain}:{key} contains protocol/app jargon: {name!r}")
            long_words = [w for w in re.findall(r"[A-Za-z]+", name) if len(w) >= 4]
            if len(long_words) >= 2 and all(w.isupper() for w in long_words):
                offenders.append(f"{domain}:{key} is ALL-CAPS: {name!r}")
    assert not offenders, "Entity naming violations:\n" + "\n".join(offenders)


async def test_no_declared_button_combines_confirmation_with_hold() -> None:
    """No production controller button may combine requires_confirmation with a held gesture."""
    from tests.card_placements import factory_controllers, runtime_variants

    offenders: list[str] = []
    for controller in runtime_variants(await factory_controllers()):
        for spec in controller.controller_button_specs:
            if isinstance(spec, ControllerButtonSpec) and spec.requires_confirmation and spec.hold is not None:
                offenders.append(f"{type(controller).__name__}:{spec.key} (hold={spec.hold.control})")
    assert not offenders, (
        "Buttons asking for confirmation must never declare a held gesture:\n"
        + "\n".join(sorted(set(offenders)))
    )


def test_button_action_suppresses_hold_when_confirmation_required() -> None:
    """Even if constructed directly, ControllerActionButton suppresses held_control on confirmed specs."""
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.adjustable_bed.beds.entity_specs import ControllerHoldSpec

    runtime = MagicMock()
    runtime.entity_side = None
    runtime.capability_controller = None
    spec = ControllerButtonSpec(
        key="bad_save",
        name="Save preset",
        press_fn=AsyncMock(),
        requires_confirmation=True,
        hold=ControllerHoldSpec("save"),
    )
    attrs = ControllerActionButton(runtime, spec).extra_state_attributes
    assert attrs["requires_confirmation"] is True
    assert "held_control" not in attrs


def test_destructive_buttons_never_placed_as_plain_presets() -> None:
    """Save/program/reset/delete buttons must use CARD_PRESET_SAVE or utility/hidden, never plain presets."""
    placements = json.loads(CARD_PLACEMENTS_PATH.read_text(encoding="utf-8"))
    offenders = [
        f"{key} -> {attrs}"
        for key, attrs in placements.items()
        if key.startswith("button:")
        and attrs.get("card_section") == "presets"
        and attrs.get("card_role") != "save"
        and _DESTRUCTIVE_BUTTON_KEY.search(key.removeprefix("button:"))
    ]
    assert not offenders, (
        "Destructive save/program/reset/delete buttons must not use plain CARD_PRESETS "
        "(use CARD_PRESET_SAVE, CARD_UTILITY, or CARD_HIDDEN):\n" + "\n".join(offenders)
    )
