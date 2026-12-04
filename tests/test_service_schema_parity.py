"""Parity guards for services.yaml, service schemas, selectors, and translated exceptions."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = REPO_ROOT / "custom_components" / "adjustable_bed"
SERVICES_YAML = PACKAGE / "services.yaml"
STRINGS_JSON = PACKAGE / "strings.json"

_UUID_128 = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)

# Hassfest derives service response metadata from supports_response at registration
# and rejects top-level ``response:`` blocks in services.yaml.


def test_services_yaml_has_no_response_blocks() -> None:
    """services.yaml must not declare top-level response blocks (Hassfest rejects them)."""
    services = yaml.safe_load(SERVICES_YAML.read_text(encoding="utf-8"))
    offenders = sorted(
        name
        for name, cfg in services.items()
        if isinstance(cfg, dict) and "response" in cfg
    )
    assert not offenders, (
        "Remove top-level response blocks from services.yaml (Home Assistant derives "
        f"response metadata from supports_response and Hassfest rejects them): {offenders}"
    )


def test_service_selector_translation_keys_exist() -> None:
    """Every selector translation_key in services.yaml must exist in strings.json."""
    services = yaml.safe_load(SERVICES_YAML.read_text(encoding="utf-8"))
    selectors = json.loads(STRINGS_JSON.read_text(encoding="utf-8")).get("selector", {})
    missing: list[str] = []
    for svc_name, svc_cfg in services.items():
        if not isinstance(svc_cfg, dict):
            continue
        for field_name, field_cfg in (svc_cfg.get("fields") or {}).items():
            if not isinstance(field_cfg, dict):
                continue
            for sel_cfg in (field_cfg.get("selector") or {}).values():
                if isinstance(sel_cfg, dict) and "translation_key" in sel_cfg:
                    tk = sel_cfg["translation_key"]
                    if tk not in selectors:
                        missing.append(f"{svc_name}.{field_name} -> selector.{tk}")
    assert not missing, "Missing selector translations in strings.json:\n" + "\n".join(missing)


def test_exception_strings_are_punctuated_and_uuid_free() -> None:
    """User-visible exception messages must end cleanly and never expose raw 128-bit GATT UUIDs."""
    exceptions = json.loads(STRINGS_JSON.read_text(encoding="utf-8")).get("exceptions", {})
    bad_punct: list[str] = []
    bad_uuid: list[str] = []
    for key, entry in exceptions.items():
        if key.endswith("_title"):
            continue
        msg = entry.get("message", "")
        if not msg:
            continue
        if msg[-1] not in ".!?}" and not msg.endswith(":**"):
            bad_punct.append(f"{key}: {msg!r}")
        if _UUID_128.search(msg):
            bad_uuid.append(f"{key}: {msg!r}")
    assert not bad_punct, "Exception messages missing terminal punctuation:\n" + "\n".join(bad_punct)
    assert not bad_uuid, "Exception messages expose raw 128-bit GATT UUIDs:\n" + "\n".join(bad_uuid)


def test_service_schema_raw_bool_int_ratchet() -> None:
    """Do not add new raw bool, raw int, or vol.Coerce(int) validators in service schemas.

    Use cv.boolean and whole-number validators (rejecting booleans and floats)
    instead. Legacy count ceiling should only decrease over time.
    """
    raw_count = 0
    schema_files = [PACKAGE / "services.py", *sorted(PACKAGE.glob("beds/*/services.py"))]
    for path in schema_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            for key_node, val_node in zip(node.keys, node.values, strict=False):
                if (
                    isinstance(key_node, ast.Call)
                    and isinstance(key_node.func, ast.Attribute)
                    and key_node.func.attr in ("Required", "Optional")
                ):
                    val_src = ast.unparse(val_node)
                    if val_src in ("bool", "int") or "vol.Coerce(int)" in val_src:
                        raw_count += 1
    assert raw_count <= 65, (
        f"Service schema raw bool/int/vol.Coerce(int) count regressed ({raw_count} > 65); "
        "use cv.boolean and whole-number validators instead"
    )
