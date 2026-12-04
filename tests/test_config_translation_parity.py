"""Parity guards for config flow and options flow translations and retry steps."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = REPO_ROOT / "custom_components" / "adjustable_bed"
STRINGS_JSON = PACKAGE / "strings.json"
CONFIG_FLOW_PY = PACKAGE / "config_flow.py"


def test_verify_connection_check_labels_stay_short() -> None:
    """verify_connection.data holds short check labels; full explanations go in data_description."""
    strings = json.loads(STRINGS_JSON.read_text(encoding="utf-8"))
    vc_data = strings["config"]["step"]["verify_connection"].get("data", {})
    too_long = [
        f"{key} ({len(label)} chars): {label!r}"
        for key, label in vc_data.items()
        if key.startswith("check_") and len(label) > 80
    ]
    assert not too_long, (
        "Move long check explanations from verify_connection.data to data_description:\n"
        + "\n".join(too_long)
    )


def test_options_descriptions_mirror_profile_questions() -> None:
    """Settings and side-settings steps must mirror profile_questions field descriptions."""
    strings = json.loads(STRINGS_JSON.read_text(encoding="utf-8"))
    pq_desc = strings["config"]["step"]["profile_questions"]["data_description"]
    missing: list[str] = []
    for step_id in ("settings", "left_settings", "right_settings"):
        step = strings["options"]["step"][step_id]
        step_desc = step.get("data_description", {})
        for field_key in step.get("data", {}):
            if field_key in pq_desc and field_key not in step_desc:
                missing.append(f"options.step.{step_id}.data_description.{field_key}")
    assert not missing, (
        "Mirror profile_questions descriptions into options steps:\n" + "\n".join(missing)
    )


def test_retry_steps_have_translations_and_never_dead_end() -> None:
    """Every async_step_retry_* must have a strings.json step with an action field and exit route."""
    source = CONFIG_FLOW_PY.read_text(encoding="utf-8")
    tree = ast.parse(source)
    strings = json.loads(STRINGS_JSON.read_text(encoding="utf-8"))
    config_steps = strings["config"]["step"]

    retry_methods = sorted(
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name.startswith("async_step_retry_")
    )
    assert retry_methods, "Expected async_step_retry_* methods in config_flow.py"

    missing_strings = [
        method
        for method in retry_methods
        if (step_id := method.removeprefix("async_step_")) not in config_steps
        or "action" not in config_steps[step_id].get("data", {})
    ]
    assert not missing_strings, (
        f"retry_* steps missing strings.json action field: {missing_strings}"
    )

    # Every literal retry_* step_id referenced in config_flow.py must have an async_step_ method.
    referenced = set(re.findall(r'step_id\s*=\s*"(retry_[a-z0-9_]+)"', source))
    defined_ids = {m.removeprefix("async_step_") for m in retry_methods}
    missing_methods = sorted(referenced - defined_ids)
    assert not missing_methods, (
        f"config_flow.py references retry step_ids without handlers: {missing_methods}"
    )

    # Ensure no retry_* handler or verify_connection step renders a single-option ["retry"] dead-end.
    for node in ast.walk(tree):
        if isinstance(node, ast.AsyncFunctionDef) and (
            node.name == "async_step_verify_connection" or node.name.startswith("async_step_retry_")
        ):
            fn_src = ast.get_source_segment(source, node) or ""
            assert not re.search(r'options\s*=\s*\[\s*"retry"\s*\]', fn_src), (
                f"{node.name} renders a single-option ['retry'] dead-end selector; "
                "every retry step must expose an exit action"
            )
