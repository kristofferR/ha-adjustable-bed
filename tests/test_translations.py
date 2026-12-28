"""Strings a user reads in setup, Configure, actions and errors."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import yaml

PACKAGE = Path(__file__).resolve().parents[1] / "custom_components" / "adjustable_bed"
STRINGS = json.loads((PACKAGE / "strings.json").read_text(encoding="utf-8"))


def test_action_selectors_are_translated() -> None:
    """A selector without its translation shows raw option values."""
    services = yaml.safe_load((PACKAGE / "services.yaml").read_text(encoding="utf-8"))
    missing = [
        f"{action}.{field} -> selector.{selector['translation_key']}"
        for action, config in services.items()
        for field, field_config in ((config or {}).get("fields") or {}).items()
        for selector in ((field_config or {}).get("selector") or {}).values()
        if isinstance(selector, dict)
        and "translation_key" in selector
        and selector["translation_key"] not in STRINGS.get("selector", {})
    ]
    assert not missing, "Add these to strings.json:\n" + "\n".join(missing)


def test_errors_show_no_raw_uuids() -> None:
    """Name the missing feature in words; a 128-bit UUID means nothing to the user."""
    uuid = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
    offenders = [key for key, entry in STRINGS.get("exceptions", {}).items() if uuid.search(entry.get("message", ""))]
    assert not offenders, f"Rephrase these errors without UUIDs: {offenders}"


def test_setup_and_pairing_notes_have_labels_and_use_link_placeholders() -> None:
    """Hassfest also checks notes the flow inserts into another description."""
    errors: list[str] = []
    for name in ("strings.json", "translations/en.json"):
        catalog = json.loads((PACKAGE / name).read_text(encoding="utf-8"))
        for flow in (catalog["config"], catalog["issues"]["pairing_required"]["fix_flow"]):
            for step_id, step in flow["step"].items():
                for key in step.get("data_description", {}):
                    if key not in step.get("data", {}):
                        errors.append(f"{name} {step_id}: missing label for {key}")
                if re.search(r"https?://", json.dumps(step)):
                    errors.append(f"{name} {step_id}: pass URLs through placeholders")
    assert not errors, "\n".join(errors)


def test_configure_explains_what_setup_explains() -> None:
    """A field asked again in Configure keeps the help text setup gave it."""
    setup = STRINGS["config"]["step"]["profile_questions"]["data_description"]
    missing = [
        f"options.step.{step_id}.data_description.{field}"
        for step_id in ("settings", "left_settings", "right_settings")
        for field in STRINGS["options"]["step"][step_id].get("data", {})
        if field in setup and field not in STRINGS["options"]["step"][step_id].get("data_description", {})
    ]
    assert not missing, "Copy the setup description to:\n" + "\n".join(missing)


def test_every_retry_step_offers_a_way_out() -> None:
    """A retry form whose only choice is "retry" traps the user in setup."""
    source = (PACKAGE / "config_flow.py").read_text(encoding="utf-8")
    steps = STRINGS["config"]["step"]
    errors: list[str] = []
    handlers: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        step_id = node.name.removeprefix("async_step_")
        handlers.add(step_id)
        if not step_id.startswith("retry_") and step_id != "verify_connection":
            continue
        if step_id.startswith("retry_") and "action" not in steps.get(step_id, {}).get("data", {}):
            errors.append(f"strings.json config.step.{step_id} needs an action field")
        if re.search(r'options\s*=\s*\[\s*"retry"\s*\]', ast.get_source_segment(source, node) or ""):
            errors.append(f"{node.name} offers only retry; add an exit action")
    referenced = set(re.findall(r'step_id\s*=\s*"(retry_\w+)"', source))
    errors += [f"config_flow.py shows {s} but defines no async_step_{s}" for s in sorted(referenced - handlers)]
    assert not errors, "\n".join(errors)
