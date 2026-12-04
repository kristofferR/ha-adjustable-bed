"""Architecture and packaging guards for v5 conventions (Ref #1394).

Pure filesystem and AST checks: no Home Assistant imports, sub-second.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE = REPO_ROOT / "custom_components" / "adjustable_bed"
BEDS_DIR = PACKAGE / "beds"
TESTS_DIR = REPO_ROOT / "tests"

# Shared base modules in beds/ that legitimately share prefixes with bed families.
_SHARED_BED_MODULES = frozenset(
    {
        "base",
        "bluez_write",
        "builder",
        "catalog_buttons",
        "diagnostic",
        "entity_specs",
        "gatt_write",
        "lifecycle",
        "okin_common",
        "okin_gateway_apps",
        "okin_nframe",
        "okin_nframe_base",
        "okin_protocol",
        "syndata",
    }
)

# Allowed uncompressed JSON files inside custom_components/adjustable_bed/ (outside frontend/).
_ALLOWED_UNCOMPRESSED_JSON = frozenset(
    {
        "manifest.json",
        "strings.json",
        "translations/en.json",
    }
)


def test_no_sibling_flat_bed_modules() -> None:
    """Multi-module bed families belong in beds/<family>/ packages, not flat sibling files."""
    stems = sorted(p.stem for p in BEDS_DIR.glob("*.py") if p.name != "__init__.py")
    sibling_pairs = [
        (stem, kids)
        for stem in stems
        if stem not in _SHARED_BED_MODULES
        and (kids := [other for other in stems if other != stem and other.startswith(f"{stem}_")])
    ]
    assert not sibling_pairs, (
        f"Move sibling flat bed modules into beds/<family>/ packages: {sibling_pairs}"
    )


def test_bed_family_inits_stay_empty() -> None:
    """Keep beds/<family>/__init__.py empty so importing a satellite never loads the controller."""
    non_empty: list[str] = []
    for init_file in sorted(BEDS_DIR.glob("*/__init__.py")):
        tree = ast.parse(init_file.read_text(encoding="utf-8"))
        # Allow at most a module docstring.
        stmts = [
            node
            for node in tree.body
            if not (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
            )
        ]
        if stmts:
            non_empty.append(str(init_file.relative_to(REPO_ROOT)))
    assert not non_empty, f"beds/<family>/__init__.py must stay empty: {non_empty}"


def test_no_uncompressed_data_json_in_package() -> None:
    """Packaged catalog/data JSON files must be gzipped (.json.gz) and read via catalog_json."""
    unexpected = [
        rel
        for path in sorted(PACKAGE.rglob("*.json"))
        if "frontend" not in path.relative_to(PACKAGE).parts
        and (rel := path.relative_to(PACKAGE).as_posix()) not in _ALLOWED_UNCOMPRESSED_JSON
        and not rel.startswith("translations/")
    ]
    assert not unexpected, (
        f"Compress packaged data JSON files to .json.gz (loaded via catalog_json): {unexpected}"
    )


def test_const_has_no_top_level_profile_or_bed_imports() -> None:
    """const.py must stay light at import time and never import beds/ or profiles/ at top level."""
    tree = ast.parse((PACKAGE / "const.py").read_text(encoding="utf-8"))
    bad: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith(("profiles", "beds")) or ".profiles" in node.module or ".beds" in node.module:
                bad.append(f"line {node.lineno}: from {node.module} import ...")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if ".profiles" in alias.name or ".beds" in alias.name:
                    bad.append(f"line {node.lineno}: import {alias.name}")
    assert not bad, f"Remove top-level profiles/beds imports from const.py: {bad}"


def test_profiles_and_hints_have_no_top_level_bleak_imports() -> None:
    """profiles/ and discovery_hints/ must not import bleak at module top level."""
    offenders: list[str] = []
    for subdir in ("profiles", "discovery_hints"):
        for path in sorted((PACKAGE / subdir).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Import):
                    if any(a.name == "bleak" or a.name.startswith("bleak.") for a in node.names):
                        offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.module == "bleak" or node.module.startswith("bleak."):
                        offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
    assert not offenders, (
        f"Move bleak imports inside TYPE_CHECKING or functions in profiles/discovery_hints: {offenders}"
    )


def test_no_raw_string_controller_state_access() -> None:
    """Non-position state must use typed StateKey objects, never raw strings."""
    offenders: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if re.search(r"""controller_state\.get\(\s*['"]""", text):
            offenders.append(f"{path.relative_to(REPO_ROOT)}: raw controller_state.get(str)")
        if re.search(r"forward_controller_state_updates\(\s*\{", text):
            offenders.append(
                f"{path.relative_to(REPO_ROOT)}: raw dict forward_controller_state_updates({{...}})"
            )
    assert not offenders, f"Use typed StateKey instead of raw strings: {offenders}"


def test_no_review_round_test_filenames() -> None:
    """Name test files after behavior or domain, never review rounds (e.g. *_review_r3.py)."""
    bad = sorted(p.name for p in TESTS_DIR.glob("*_review_r*.py"))
    assert not bad, f"Rename review-round test files after the behavior they test: {bad}"


def test_no_committed_audit_ledgers_in_docs() -> None:
    """Discovery ledgers and audit records stay machine-local, never committed under docs/."""
    docs_dir = REPO_ROOT / "docs"
    bad = sorted(
        path.relative_to(REPO_ROOT).as_posix()
        for path in docs_dir.rglob("*")
        if path.is_file()
        and re.search(r"(?:ledger|disposition|audit)", path.stem, re.IGNORECASE)
    )
    assert not bad, f"Keep audit ledgers and dispositions machine-local, not in docs/: {bad}"


def test_v5_core_debranching_ratchet() -> None:
    """Lock bed-specific branching counts in shared core modules against new regressions.

    Future v5 de-branching refactors should lower these ceilings; new beds must
    use controller hooks, bed_traits, setup_questions, and per-bed services
    rather than adding new branches here.
    """
    cc = (PACKAGE / "coordinator_connection.py").read_text(encoding="utf-8")
    coord = (PACKAGE / "coordinator.py").read_text(encoding="utf-8")
    cf = (PACKAGE / "config_flow.py").read_text(encoding="utf-8")
    svcs = (PACKAGE / "services.py").read_text(encoding="utf-8")

    counts = {
        "coordinator_connection.py BED_TYPE_ refs": (len(re.findall(r"\bBED_TYPE_", cc)), 255),
        "coordinator.py BED_TYPE_ refs": (len(re.findall(r"\bBED_TYPE_", coord)), 130),
        "config_flow.py BED_TYPE_ refs": (len(re.findall(r"\bBED_TYPE_", cf)), 964),
        "services.py BED_TYPE_ refs": (len(re.findall(r"\bBED_TYPE_", svcs)), 65),
        "config_flow.py async_step_retry_* defs": (
            len(re.findall(r"async def async_step_retry_", cf)),
            27,
        ),
        "config_flow.py async_step_*_confirm defs": (
            len(re.findall(r"async def async_step_\w+_confirm\b", cf)),
            11,
        ),
    }
    regressions = [
        f"{label}: {actual} > ceiling {ceiling}"
        for label, (actual, ceiling) in counts.items()
        if actual > ceiling
    ]
    assert not regressions, (
        "Core module de-branching ratchet regressed; put bed-specific logic in "
        "controller hooks, bed_traits, setup_questions, or per-bed modules instead:\n"
        + "\n".join(regressions)
    )
