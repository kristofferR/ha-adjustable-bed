"""Import and packaging rules that keep integration startup light."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "adjustable_bed"


def _imports(path: Path) -> list[tuple[int, str]]:
    """Return the modules a file imports at its top level."""
    found: list[tuple[int, str]] = []
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.ImportFrom) and node.module:
            found.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            found += [(node.lineno, alias.name) for alias in node.names]
    return found


def test_bed_family_inits_stay_empty() -> None:
    """Importing a satellite such as ``protocol.py`` must not load the controller."""
    offenders = [
        init.relative_to(ROOT).as_posix()
        for init in sorted((PACKAGE / "beds").glob("*/__init__.py"))
        if any(
            not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))
            for node in ast.parse(init.read_text(encoding="utf-8")).body
        )
    ]
    assert not offenders, f"Leave these empty (a docstring is fine): {offenders}"


def test_packaged_data_is_gzipped() -> None:
    """Catalogs ship as ``.json.gz`` and load through ``catalog_json``."""
    offenders = [
        rel
        for path in sorted(PACKAGE.rglob("*.json"))
        if (rel := path.relative_to(PACKAGE).as_posix()) not in {"manifest.json", "strings.json"}
        and not rel.startswith(("translations/", "frontend/"))
    ]
    assert not offenders, f"Gzip these and load them with catalog_json: {offenders}"


def test_const_imports_no_bed_or_profile_module() -> None:
    """Every platform imports ``const``, so it must not pull in a bed."""
    offenders = [
        f"const.py:{line}: {module}"
        for line, module in _imports(PACKAGE / "const.py")
        if re.match(r"\.*(profiles|beds)\b", module) or ".profiles" in module or ".beds" in module
    ]
    assert not offenders, f"Import these inside the function that needs them: {offenders}"


def test_profiles_and_hints_import_no_bluetooth_client() -> None:
    """Discovery and the manifest generator load these modules without a Bluetooth stack."""
    offenders = [
        f"{path.relative_to(ROOT)}:{line}"
        for folder in ("profiles", "discovery_hints")
        for path in sorted((PACKAGE / folder).rglob("*.py"))
        for line, module in _imports(path)
        if module == "bleak" or module.startswith("bleak.")
    ]
    assert not offenders, f"Import bleak under TYPE_CHECKING or inside a function: {offenders}"


def test_controller_state_uses_state_keys() -> None:
    """Typed ``StateKey`` values catch a misspelt key at type-check time; raw strings do not."""
    offenders = [
        path.relative_to(ROOT).as_posix()
        for path in sorted(PACKAGE.rglob("*.py"))
        if re.search(
            r"""controller_state\.get\(\s*['"]|forward_controller_state_updates\(\s*\{""",
            path.read_text(encoding="utf-8"),
        )
    ]
    assert not offenders, f"Read and publish state through StateKey: {offenders}"
