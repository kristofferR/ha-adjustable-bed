"""Read, validate and export the committed wire snapshots using the standard library.

    uv run --no-sync python -m scripts.wire_store join tests/fixtures/wire_snapshot /tmp/export.json
    uv run --no-sync python -m scripts.wire_store split /tmp/export.json /tmp/wire
    uv run --no-sync python scripts/wire_snapshot.py --family linak --update-family
    uv run --no-sync python scripts/wire_snapshot.py --family linak --check

The family files are authoritative. Each is a standalone snapshot. The index
freezes ownership, capture settings and existing UUID aliases. New UUIDs use
their full spelling so independent changes never fight over a short prefix.
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from functools import cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import ModuleType
from typing import Any

from scripts import wire_contract

Snapshot = dict[str, Any]
SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "tests/fixtures/wire_snapshot"


@cache
def _tracker() -> ModuleType:
    paths = sys.path.copy()
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github/scripts"))
        return importlib.import_module("wire_snapshot_tracker")
    finally:
        sys.path[:] = paths


def _family(module: str | None) -> str | None:
    return module.split(".")[0] if module else None


def families(snapshot: dict) -> dict[str, dict[str, dict]]:
    """Scenarios by family. One that failed to build joins the family of its bed type."""
    scenarios: dict[str, dict] = snapshot["scenarios"]
    by_bed_type = {
        scenario["info"]["bed_type"]: family
        for scenario in scenarios.values()
        if (family := _family(scenario["info"].get("module")))
    }
    grouped: dict[str, dict[str, dict]] = {}
    for key, scenario in scenarios.items():
        info = scenario["info"]
        family = _family(info.get("module")) or by_bed_type.get(info["bed_type"], info["bed_type"])
        grouped.setdefault(family, {})[key] = scenario
    return dict(sorted(grouped.items()))


def require_full(entry: Snapshot, snapshot: Snapshot | None = None) -> None:
    """Reject incomplete receiver coverage, including a changed second plan."""
    commands = entry["commands"]
    if wire_contract.verified_selection_refusal(entry):
        return
    if "call" not in commands.get("connect", {}):
        raise ValueError("no recorded plan")
    level = _tracker().level(entry, snapshot)
    if level != "FULL":
        if "time_controls" in entry["info"] and "second" in entry["info"]:
            if missing := wire_contract.missing_time_controls(entry):
                raise ValueError(f"tracker level {level}, missing time control writes: {sorted(missing)}")
        raise ValueError(f"tracker level {level}")
    for delta in ({}, entry["info"]["second"]["commands"]):
        wire_contract.ordered(commands, delta)


def visible(result: dict[str, Any]) -> bool:
    return result["status"] != "unsupported" or bool(
        result.get("declared") or result.get("inputs") or result.get("intended")
    )


def render(
    snapshot: dict[str, Any], *, previous: dict[str, str] | None = None, isolated: bool = False,
) -> str:
    """Stable text form: one line per command so diffs stay reviewable.

    Characteristic UUIDs are replaced by their first eight hex digits (the full
    UUID where two share them) and listed once under ``chars``.
    """
    uuids = sorted(
        {
            write[1]
            for entry in snapshot["scenarios"].values()
            for cmd in entry.get("commands", {}).values()
            for write in cmd.get("writes", [])
        }
    )
    prefixes = [u[:8] for u in uuids]
    # Appending another UUID with a shared prefix must not rename the existing
    # scenarios' characteristic references. New collisions use their full UUID.
    if previous is None:
        previous = read_index()["chars"]
    aliases = {uuid: name for name, uuid in previous.items()}
    short = {
        u: aliases.get(u, u if isolated or u[:8] in previous or prefixes.count(u[:8]) > 1 else u[:8])
        for u in uuids
    }
    lines = ["{", f'"schema": {snapshot["schema"]},']
    lines.append('"capture": ' + json.dumps(snapshot["capture"], sort_keys=True) + ",")
    lines.append('"chars": ' + json.dumps({short[u]: u for u in uuids}, sort_keys=True) + ",")
    lines.append('"scenarios": {')
    blocks: list[str] = []
    for sid, entry in sorted(snapshot["scenarios"].items()):
        head = {k: v for k, v in entry.items() if k != "commands"}
        device = head.pop("device")
        published = head.pop("published")
        meta = json.dumps(head, sort_keys=True, separators=(",", ":"), allow_nan=False)
        block = [f"{json.dumps(sid)}: {{", f'"info": {meta[:-1]},']
        for key, stream in (("device", device), ("published", published)):
            records = ",\n".join(
                json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False)
                for row in stream
            )
            block.append(f'"{key}": [' + ("\n" + records + "\n" if records else "") + "]")
            block[-1] += "," if key == "device" else "},"

        rows = []
        for name, cmd in entry.get("commands", {}).items():
            if not visible(cmd):
                continue
            if "writes" in cmd:
                cmd = {**cmd, "writes": [[w[0], short[w[1]], *w[2:]] for w in cmd["writes"]]}
            rows.append(
                f"{json.dumps(name)}: {json.dumps(cmd, sort_keys=True, separators=(',', ':'))}"
            )
        block.append('"commands": {' + (("\n" + ",\n".join(rows) + "\n") if rows else "") + "}}")
        blocks.append("\n".join(block))
    lines.append(",\n".join(blocks))
    lines.append("}}")
    return "\n".join(lines) + "\n"


def expand(stored: Snapshot, ids: list[str] | None = None) -> Snapshot:
    """Invert render without modifying stored rows or invoking a controller."""
    scenarios = {}
    for sid in ids if ids is not None else stored["scenarios"]:
        entry = stored["scenarios"][sid]
        commands = {}
        for name, row in entry["commands"].items():
            if "writes" in row:
                writes = [[w[0], stored["chars"][w[1]], *w[2:]] for w in row["writes"]]
                row = {**row, "writes": writes}
            commands[name] = row
        scenarios[sid] = {**entry["info"], "commands": commands}
    return {"schema": stored["schema"], "capture": stored["capture"], "scenarios": scenarios}


def index(snapshot: Snapshot) -> Snapshot:
    return {
        "schema": snapshot["schema"], "capture": snapshot["capture"], "chars": snapshot["chars"],
        "families": {key: sorted(rows) for key, rows in families(snapshot).items()},
    }


def family_path(root: Path, family: str) -> Path:
    if not family.isidentifier() or family == "index":
        raise ValueError(f"invalid family: {family}")
    return root / f"{family}.json"


def write_file(path: Path, text: str) -> None:
    """Never expose a partial update to a concurrent reader."""
    with NamedTemporaryFile(dir=path.parent, mode="w", delete=False, encoding="utf-8") as file:
        file.write(text)
    Path(file.name).replace(path)


def read_index(root: Path = SNAPSHOT_DIR) -> Snapshot:
    return wire_contract.read_json(root / "index.json")


def split(snapshot: Snapshot, root: Path, *, update: bool = False) -> None:
    """Validate every change before replacing any files, preserving stable aliases."""
    catalog = index(snapshot)
    root.mkdir(parents=True, exist_ok=True)
    if update:
        old = read_index(root)
        removed = old["families"].keys() - catalog["families"].keys()
        if removed:
            raise ValueError(f"refusing to drop families: {sorted(removed)}")
        # New characteristics retain their full name. Preserve old alias assignments
        # even if the corresponding hardware stops being exercised for a while.
        catalog["chars"] = old["chars"]
    elif any(root.iterdir()):
        raise ValueError(f"split target must be empty: {root}")
    changed = {}
    for family, ids in catalog["families"].items():
        path = family_path(root, family)
        text = render(expand(snapshot, ids), previous=catalog["chars"], isolated=True)
        part = json.loads(text)
        validate(part, catalog, family)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            if update and path.exists():
                preserve_rows(load(path), part)
            changed[path] = text
    text = json.dumps(catalog, indent=2, sort_keys=True) + "\n"
    path = root / "index.json"
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        changed[path] = text
    for path, text in changed.items():
        write_file(path, text)


def validate(part: Snapshot, catalog: Snapshot, family: str) -> None:
    if any(not wire_contract.same_json(part[k], catalog[k]) for k in ("schema", "capture")):
        raise ValueError(f"mismatched capture settings in {family}")
    # A worker may add cases without touching the central roster. A complete
    # refresh promotes the additions to protected IDs for subsequent exports.
    if not part["scenarios"] or set(catalog["families"][family]) - part["scenarios"].keys():
        raise ValueError(f"mismatched scenario list in {family}")
    additions = part["scenarios"].keys() - set(catalog["families"][family])
    if additions and any(not additions.isdisjoint(ids) for ids in catalog["families"].values()):
        raise ValueError(f"duplicate scenario in {family}")
    if set(families(part)) != {family}:
        raise ValueError(f"wrong controller family in {family}")
    aliases = {uuid: key for key, uuid in catalog["chars"].items()}
    if any(catalog["chars"].get(k, k) != uuid or aliases.get(uuid, uuid) != k
           for k, uuid in part["chars"].items()):
        raise ValueError(f"conflicting UUID alias in {family}")
    used = {w[1] for case in part["scenarios"].values()
            for row in case["commands"].values() for w in row.get("writes", [])}
    if used != part["chars"].keys():
        raise ValueError(f"wrong characteristic table in {family}")


def preserve_rows(before: Snapshot, after: Snapshot) -> None:
    """A scoped refresh may extend a plan, but cannot quietly lose existing probes."""
    for sid, case in before["scenarios"].items():
        if sid not in after["scenarios"]:
            raise ValueError(f"lost scenario: {sid}")
        missing = case["commands"].keys() - after["scenarios"][sid]["commands"].keys()
        if missing:
            raise ValueError(f"lost commands in {sid}: {sorted(missing)}")


def update_family(path: Path, catalog: Snapshot, text: str) -> None:
    """Check the rendered replacement against the roster and neighbouring shards."""
    part = json.loads(text)
    validate(part, catalog, path.stem)
    previous = load(path)
    preserve_rows(previous, part)
    # A neighbouring file may already contain an addition awaiting promotion.
    additions = part["scenarios"].keys() - previous["scenarios"].keys()
    if additions:
        for other in path.parent.glob("*.json"):
            if other != path and other.name != "index.json":
                if duplicate := additions & load(other)["scenarios"].keys():
                    raise ValueError(f"duplicate scenario in {other.stem}: {sorted(duplicate)}")
    write_file(path, text)


def load(path: Path = SNAPSHOT_DIR, *, family: str | None = None) -> Snapshot:
    """Return stored rows, without importing the capture harness or running a controller."""
    if not path.is_dir():
        if family is not None:
            raise ValueError("select a family in a snapshot directory")
        return wire_contract.read_json(path)
    catalog = read_index(path)
    if family is not None:
        part = load(family_path(path, family))
        validate(part, catalog, family)
        return part
    expected = {family_path(path, key) for key in catalog["families"]}
    if set(path.glob("*.json")) != expected | {path / "index.json"}:
        raise ValueError("missing or unexpected family file")
    scenarios: dict[str, Any] = {}
    aliases: dict[str, str] = {}
    for shard in sorted(expected):
        part = load(shard)
        validate(part, catalog, shard.stem)
        if not scenarios.keys().isdisjoint(part["scenarios"]):
            raise ValueError(f"duplicate scenario in {shard.stem}")
        scenarios.update(part["scenarios"])
        aliases.update(part["chars"])
    return {
        "schema": catalog["schema"], "capture": catalog["capture"],
        "chars": dict(sorted(aliases.items())), "scenarios": dict(sorted(scenarios.items())),
    }


def join(root: Path = SNAPSHOT_DIR) -> str:
    snapshot = load(root)
    return render(expand(snapshot), previous=snapshot["chars"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("operation", choices=("split", "join"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.operation == "split":
        split(wire_contract.read_json(args.source), args.destination)
    else:
        write_file(args.destination, join(args.source))


if __name__ == "__main__":
    main()
