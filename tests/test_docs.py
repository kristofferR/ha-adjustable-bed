"""Documentation checks: links resolve, lookup tables stay findable, nothing private leaks.

Each failure names the file and line to fix. Generated codec tables are
refreshed with ``uv run --no-sync python scripts/generate_codec_docs.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts import generate_codec_docs

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"

# Tracker rows, local analysis paths and artifact hashes belong to the
# machine-local APK audit, never to published docs. Bed guides also leave out
# the audit itself: they describe the bed, not how it was analyzed.
_LEAK = re.compile(
    r"\brow\s*\d{3}\b|\bqueue\s+A\d+\b|\bRow A\d+\b|\bunitA\d+\b|disassembly/|"
    r"--phase4-dir|PHASE4_DIR|acquisition receipt|corpus on 20\d\d|\b[0-9a-f]{64}\b"
)
_AUDIT_WORDING = re.compile(r"APK Protocol Audit|phase4")
_HARDWARE_STATUS = re.compile(
    r"hardware unverified|untested|not yet tested|needs hardware|hardware testing pending",
    re.IGNORECASE,
)


def _section(text: str, start: str, end: str) -> str:
    return text.split(start, 1)[1].split(end, 1)[0]


def _first_cells(table: str) -> list[str]:
    return [
        line[2:].split(" | ", 1)[0].strip()
        for line in table.splitlines()
        if line.startswith("| ") and not line.startswith("|---")
    ]


def _order_errors(where: str, titles: list[str]) -> list[str]:
    errors = [
        f"{where}: {a!r} sorts after {b!r}"
        for a, b in zip(titles, titles[1:], strict=False)
        if a.casefold() > b.casefold()
    ]
    folded = [title.casefold() for title in titles]
    errors += [f"{where}: duplicate row {t!r}" for t in sorted({t for t in folded if folded.count(t) > 1})]
    return errors


def _markdown_files() -> list[Path]:
    return [ROOT / "README.md", ROOT / "AGENTS.md", *sorted(DOCS.rglob("*.md"))]


def _slug(heading: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text).strip().lower()
    return "".join("-" if ch == " " else ch for ch in text if ch.isalnum() or ch in " -_")


def _anchors(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8")
    anchors = set(re.findall(r"""<a\s+id=['"]([^'"]+)['"]""", text))
    seen: dict[str, int] = {}
    in_code = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        elif not in_code and (match := re.match(r"^#{1,6}\s+(.*)$", line)):
            base = _slug(match.group(1))
            seen[base] = seen.get(base, -1) + 1
            anchors.add(f"{base}-{seen[base]}" if seen[base] else base)
    return anchors


def test_internal_links_resolve() -> None:
    anchors = {path.resolve(): _anchors(path) for path in _markdown_files()}
    errors: list[str] = []
    for path in anchors:
        in_code = False
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.strip().startswith("```"):
                in_code = not in_code
            if in_code:
                continue
            prose = re.sub(r"`[^`]*`", "", line)
            for target, fragment in re.findall(r"\]\(([^)#\s]*)(#[^)\s]*)?\)", prose):
                if re.match(r"[a-z]+:", target) or "<" in target + fragment:
                    continue
                resolved = (path.parent / target).resolve() if target else path
                where = f"{path.relative_to(ROOT)}:{lineno}"
                if not resolved.exists():
                    errors.append(f"{where}: no such file {target}")
                elif fragment and resolved in anchors and fragment[1:] not in anchors[resolved]:
                    errors.append(f"{where}: no heading for {target}{fragment}")
    assert not errors, "\n".join(errors)


def test_docs_publish_no_audit_records() -> None:
    errors = [
        f"{path.relative_to(ROOT)}:{lineno}: {line.strip()[:100]}"
        for path in [ROOT / "README.md", *sorted(DOCS.rglob("*.md"))]
        if "apk-analysis" not in path.parts
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if _LEAK.search(line) or (path.parent.name == "beds" and _AUDIT_WORDING.search(line))
    ]
    errors += [
        f"{path.relative_to(ROOT)}: discovery ledgers and dispositions stay machine-local"
        for path in sorted(DOCS.rglob("*"))
        if path.is_file() and re.search(r"ledger|disposition|audit", path.stem, re.IGNORECASE)
    ]
    assert not errors, "Remove tracker IDs, hashes, audit wording and local paths:\n" + "\n".join(errors)


def test_readme_supported_beds_table() -> None:
    table = _section((ROOT / "README.md").read_text(encoding="utf-8"), "## Supported Beds", "When setup asks")
    rows = [line for line in table.splitlines() if line.startswith("| ") and not line.startswith("| Family")]
    errors: list[str] = []
    titles: list[str] = []
    for row in rows:
        if "🧪" in row or "❓" in row or _HARDWARE_STATUS.search(row):
            errors.append(f"README.md: testing status belongs in the bed guide: {row[:80]}")
        if match := re.match(r"\| \[([^\]]+)\]\(", row):
            titles.append(match.group(1))
        else:
            errors.append(f"README.md: the Family cell links its guide: {row[:80]}")
    errors += _order_errors("README.md Supported Beds", titles)
    assert not errors, "\n".join(errors)


def test_docs_index_lists_every_bed_guide_in_order() -> None:
    table = _section((DOCS / "README.md").read_text(encoding="utf-8"), "## Bed Guides", "## Design Notes")
    titles = re.findall(r"^\| \[([^\]]+)\]", table, re.MULTILINE)
    linked = set(re.findall(r"beds/([\w.-]+\.md)", table))
    errors = _order_errors("docs/README.md Bed Guides", titles)
    errors += [
        f"docs/README.md: add beds/{name} to Bed Guides"
        for name in sorted({p.name for p in (DOCS / "beds").glob("*.md")} - linked)
    ]
    assert not errors, "\n".join(errors)


def test_services_doc_covers_every_action() -> None:
    actions = set(yaml.safe_load((ROOT / "custom_components/adjustable_bed/services.yaml").read_text()))
    text = (DOCS / "SERVICES.md").read_text(encoding="utf-8")
    index = re.findall(r"\[`([a-z0-9_]+)`\]", _section(text, "## Action index", "# General actions"))
    body = text.split("# General actions", 1)[1]
    errors = [f"docs/SERVICES.md: add `{a}` to the Action index" for a in sorted(actions - set(index))]
    errors += [f"docs/SERVICES.md: `{a}` is not an action" for a in sorted(set(index) - actions)]
    errors += [f"docs/SERVICES.md: `{a}` is listed twice in the index" for a in sorted({a for a in index if index.count(a) > 1})]
    errors += [
        f"docs/SERVICES.md: document `{a}`"
        for a in sorted(actions)
        if not a.startswith("estimate_") and a not in body
    ]
    in_code = False
    bed_sections: list[str] = []
    for line in body.split("# Bed-specific actions", 1)[1].splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        elif not in_code and line.startswith("## "):
            bed_sections.append(line[3:].strip())
    errors += _order_errors("docs/SERVICES.md Bed-specific actions", bed_sections)
    assert not errors, "\n".join(errors)


def test_configuration_and_actuator_tables_stay_sorted() -> None:
    config = (DOCS / "CONFIGURATION.md").read_text(encoding="utf-8")
    actuators = (DOCS / "SUPPORTED_ACTUATORS.md").read_text(encoding="utf-8")
    brands = _section(actuators, "| Brand | Bed family |", "DewertOkin controllers")
    errors = _order_errors(
        "docs/CONFIGURATION.md App and product profiles",
        _first_cells(_section(config, "| Bed or brand | Model and remote settings |", "### Octo PIN")),
    )
    errors += _order_errors("docs/SUPPORTED_ACTUATORS.md", _first_cells(brands))
    errors += [
        f"docs/SUPPORTED_ACTUATORS.md: testing status belongs in the bed guide: {line[:80]}"
        for line in brands.splitlines()
        if _HARDWARE_STATUS.search(line)
    ]
    assert not errors, "\n".join(errors)


def test_generated_codec_tables_are_current() -> None:
    assert not generate_codec_docs.stale_guides(), (
        "Run `uv run --no-sync python scripts/generate_codec_docs.py` and commit"
    )
