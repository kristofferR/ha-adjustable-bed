#!/usr/bin/env python3
"""Check documentation hygiene, alphabetical tables, action parity, and internal anchors."""

from __future__ import annotations

import glob
import os
import re
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


def _gh_slug(heading: str) -> str:
    text = re.sub(r"`([^`]*)`", r"\1", heading)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.strip().lower()
    out: list[str] = []
    for ch in text:
        if ch.isalnum() or ch in (" ", "-", "_"):
            out.append("-" if ch == " " else ch)
    return "".join(out)


def _check_anchors(errors: list[str]) -> None:
    files = ["README.md", "AGENTS.md"] + sorted(
        os.path.relpath(p, REPO_ROOT)
        for p in glob.glob(str(REPO_ROOT / "docs" / "**" / "*.md"), recursive=True)
    )
    headings: dict[str, set[str]] = {}
    for rel_path in files:
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        anchors = set(re.findall(r"""<a\s+id=['"]([^'"]+)['"]""", text))
        seen: dict[str, int] = {}
        in_code = False
        for line in text.splitlines():
            if line.strip().startswith("```"):
                in_code = not in_code
            if not in_code:
                m = re.match(r"^#{1,6}\s+(.*)$", line)
                if m:
                    base = _gh_slug(m.group(1))
                    if base in seen:
                        seen[base] += 1
                        anchors.add(f"{base}-{seen[base]}")
                    else:
                        seen[base] = 0
                        anchors.add(base)
        headings[os.path.normpath(rel_path)] = anchors

    for rel_path in files:
        for lineno, line in enumerate((REPO_ROOT / rel_path).read_text(encoding="utf-8").splitlines(), 1):
            for target_rel, frag in re.findall(r"\]\(([^)#\s]+)?(#[^)\s]+)\)", line):
                if target_rel.startswith(("http://", "https://", "mailto:")):
                    continue
                if rel_path == "docs/BED_GUIDE_FORMAT.md" and "<family>" in frag:
                    continue
                target_file = (
                    os.path.normpath(os.path.join(os.path.dirname(rel_path), target_rel))
                    if target_rel
                    else os.path.normpath(rel_path)
                )
                anchor = frag[1:]
                if target_file not in headings:
                    errors.append(f"{rel_path}:{lineno}: broken link target {target_rel}{frag}")
                elif anchor not in headings[target_file]:
                    errors.append(f"{rel_path}:{lineno}: broken anchor {target_rel}{frag}")


def _check_readme(errors: list[str]) -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    table = readme.split("## Supported Beds", 1)[1].split("When setup asks", 1)[0]
    rows = [
        line
        for line in table.splitlines()
        if line.startswith("| ") and not line.startswith("| Family")
    ]
    titles: list[str] = []
    for row in rows:
        if "🧪" in row or "❓" in row:
            errors.append(f"README.md: status emoji not allowed in Supported Beds table: {row[:80]}")
        if re.search(
            r"hardware unverified|untested|not yet tested|needs hardware|hardware testing pending",
            row,
            re.IGNORECASE,
        ):
            errors.append(
                f"README.md: hardware testing status belongs in the bed guide, not Supported Beds: {row[:80]}"
            )
        m = re.match(r"\| \[([^\]]+)\]\(([^)]+)\)", row)
        if not m:
            errors.append(f"README.md: Family cell must be a Markdown link: {row[:80]}")
            continue
        titles.append(m.group(1))
    for a, b in zip(titles, titles[1:], strict=False):
        if a.casefold() > b.casefold():
            errors.append(f"README.md Supported Beds out of order: {a!r} > {b!r}")
    seen_readme: set[str] = set()
    for title in titles:
        key = title.casefold()
        if key in seen_readme:
            errors.append(f"README.md Supported Beds duplicate row: {title!r}")
        seen_readme.add(key)


def _check_docs_readme(errors: list[str]) -> None:
    text = (REPO_ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    table = text.split("## Bed Guides", 1)[1].split("## Design Notes", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("| [")]
    titles: list[str] = []
    for row in rows:
        if row.count("|") != 4:
            errors.append(f"docs/README.md: Bed Guides row must have 3 columns: {row[:80]}")
        m = re.match(r"\| \[([^\]]+)\]", row)
        if m:
            titles.append(m.group(1))
    for a, b in zip(titles, titles[1:], strict=False):
        if a.casefold() > b.casefold():
            errors.append(f"docs/README.md Bed Guides out of order: {a!r} > {b!r}")
    guides = sorted(p.name for p in (REPO_ROOT / "docs" / "beds").glob("*.md"))
    linked = re.findall(r"beds/([a-zA-Z0-9_.-]+\.md)", table)
    for missing in sorted(set(guides) - set(linked)):
        errors.append(f"docs/README.md: missing bed guide beds/{missing}")
    for dup in sorted({g for g in linked if linked.count(g) > 1}):
        errors.append(f"docs/README.md: duplicate guide link beds/{dup}")


def _check_services_md(errors: list[str]) -> None:
    services = yaml.safe_load(
        (REPO_ROOT / "custom_components" / "adjustable_bed" / "services.yaml").read_text(
            encoding="utf-8"
        )
    )
    svc_names = set(services.keys())
    sdoc = (REPO_ROOT / "docs" / "SERVICES.md").read_text(encoding="utf-8")
    idx_section = sdoc.split("## Action index", 1)[1].split("# General actions", 1)[0]
    idx_list = re.findall(r"\[\`([a-z0-9_]+)\`\]", idx_section)
    idx_names = set(idx_list)
    for dup in sorted({n for n in idx_list if idx_list.count(n) > 1}):
        errors.append(f"docs/SERVICES.md: duplicate Action Index entry `{dup}`")
    for missing in sorted(svc_names - idx_names):
        errors.append(f"docs/SERVICES.md: action `{missing}` missing from Action Index")
    for extra in sorted(idx_names - svc_names):
        errors.append(f"docs/SERVICES.md: unknown action `{extra}` in Action Index")

    body = sdoc.split("# General actions", 1)[1]
    for missing in sorted(svc_names):
        if not missing.startswith("estimate_") and missing not in body:
            errors.append(f"docs/SERVICES.md: action `{missing}` missing from document body")

    bed_section = sdoc.split("# Bed-specific actions", 1)[1]
    bed_h2: list[str] = []
    in_code = False
    for line in bed_section.splitlines():
        if line.strip().startswith("```"):
            in_code = not in_code
        if not in_code and line.startswith("## "):
            bed_h2.append(line[3:].strip())
    for a, b in zip(bed_h2, bed_h2[1:], strict=False):
        if a.casefold() > b.casefold():
            errors.append(f"docs/SERVICES.md Bed-specific actions out of order: {a!r} > {b!r}")
    seen_h2: set[str] = set()
    for heading in bed_h2:
        key = heading.casefold()
        if key in seen_h2:
            errors.append(f"docs/SERVICES.md duplicate Bed-specific heading: {heading!r}")
        seen_h2.add(key)


def _check_configuration_md(errors: list[str]) -> None:
    cfg = (REPO_ROOT / "docs" / "CONFIGURATION.md").read_text(encoding="utf-8")
    if "## Next Steps" not in cfg:
        errors.append("docs/CONFIGURATION.md: missing `## Next Steps` section")
        return
    after_ns = cfg.split("## Next Steps", 1)[1]
    if "\n## " in after_ns or "\n### " in after_ns:
        errors.append("docs/CONFIGURATION.md: `## Next Steps` must be the final section")
    tbl = cfg.split("| Bed or brand | Model and remote settings |", 1)[1].split("### Octo PIN", 1)[0]
    rows = [
        line
        for line in tbl.splitlines()
        if line.startswith("| ") and not line.startswith("|---")
    ]
    titles = [row[2:].split(" | ", 1)[0].strip() for row in rows]
    for a, b in zip(titles, titles[1:], strict=False):
        if a.casefold() > b.casefold():
            errors.append(f"docs/CONFIGURATION.md App and Product Profiles out of order: {a!r} > {b!r}")
    seen_cfg: set[str] = set()
    for title in titles:
        key = title.casefold()
        if key in seen_cfg:
            errors.append(f"docs/CONFIGURATION.md duplicate App and Product Profiles row: {title!r}")
        seen_cfg.add(key)


def _check_supported_actuators(errors: list[str]) -> None:
    sa = (REPO_ROOT / "docs" / "SUPPORTED_ACTUATORS.md").read_text(encoding="utf-8")
    if "\n---\n\n---\n" in sa:
        errors.append("docs/SUPPORTED_ACTUATORS.md: duplicate horizontal rule `---`")
    tbl = sa.split("| Brand | Bed family |", 1)[1].split("DewertOkin controllers", 1)[0]
    rows = [
        line
        for line in tbl.splitlines()
        if line.startswith("| ") and not line.startswith("|---")
    ]
    titles = [row[2:].split(" | ", 1)[0].strip() for row in rows]
    for a, b in zip(titles, titles[1:], strict=False):
        if a.casefold() > b.casefold():
            errors.append(f"docs/SUPPORTED_ACTUATORS.md out of order: {a!r} > {b!r}")
    seen_sa: set[str] = set()
    for title in titles:
        key = title.casefold()
        if key in seen_sa:
            errors.append(f"docs/SUPPORTED_ACTUATORS.md duplicate brand row: {title!r}")
        seen_sa.add(key)
    for row in rows:
        if re.search(r"hardware unverified|untested|not yet tested", row, re.IGNORECASE):
            errors.append(f"docs/SUPPORTED_ACTUATORS.md: status text not allowed in brand table: {row[:80]}")


def _check_bed_guides(errors: list[str]) -> None:
    audit_pat = re.compile(
        r"APK Protocol Audit|\brow\s*0?\d{2,3}\b|\bqueue\s+A\d+\b|Row A\d+|\bunitA\d+|"
        r"disassembly/output|--phase4-dir|ADJUSTABLE_BED_PHASE4_DIR|\bPARTIAL\b|"
        r"SHA-256|acquisition receipt|corpus on 202\d",
    )
    for path in sorted((REPO_ROOT / "docs" / "beds").glob("*.md")):
        rel = path.relative_to(REPO_ROOT).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("**Status:**"):
                if (
                    not re.match(r"^\*\*Status:\*\* (Tested|Partly tested|Not yet tested)", line)
                    or any(c in line for c in "❓🧪✅")
                    or "APK" in line
                    or "verified offline" in line
                ):
                    errors.append(f"{rel}:{lineno}: non-standard Status line: {line}")
            if audit_pat.search(line):
                errors.append(f"{rel}:{lineno}: audit/tracker/hash/disassembly leak: {line[:100]}")

    tracker_pat = re.compile(
        r"\brow\s*0?\d{2,3}\b|\bqueue\s+A\d+\b|Row A\d+|\bunitA\d+|"
        r"disassembly/output|--phase4-dir|ADJUSTABLE_BED_PHASE4_DIR"
    )
    other_docs = [REPO_ROOT / "README.md"] + sorted(
        p
        for p in (REPO_ROOT / "docs").rglob("*.md")
        if "apk-analysis" not in p.parts
        and p.parent.name != "beds"
        and p.name != "BED_GUIDE_FORMAT.md"
    )
    for path in other_docs:
        rel = path.relative_to(REPO_ROOT).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if tracker_pat.search(line):
                errors.append(f"{rel}:{lineno}: tracker/disassembly leak: {line[:100]}")


def main() -> int:
    errors: list[str] = []
    _check_anchors(errors)
    _check_readme(errors)
    _check_docs_readme(errors)
    _check_services_md(errors)
    _check_configuration_md(errors)
    _check_supported_actuators(errors)
    _check_bed_guides(errors)
    if errors:
        print(f"Documentation hygiene check failed ({len(errors)} issues):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print("Documentation hygiene check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
