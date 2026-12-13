"""Split a canonical snapshot into independent family files and assemble an export.

    uv run --no-sync python -m scripts.wire_store split tests/fixtures/wire_snapshot.json /tmp/wire
    uv run --no-sync python scripts/wire_snapshot.py --shards /tmp/wire --family linak --check
    uv run --no-sync python scripts/wire_snapshot.py --shards /tmp/wire --family linak --update-family
    uv run --no-sync python -m scripts.wire_store join /tmp/wire /tmp/export.json

Every shard is a replayable snapshot. The index freezes ownership, common settings
and previously assigned UUID aliases across independent updates. New UUIDs use
their full spelling so two new prefixes cannot collide when the files are joined.
A changed scenario roster or new capture settings require a fresh split.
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

type Snapshot = dict[str, Any]


@cache
def _tracker() -> ModuleType:
    paths = sys.path.copy()
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github/scripts"))
        return importlib.import_module("wire_snapshot_tracker")
    finally:
        sys.path[:] = paths


def families(snapshot: Snapshot) -> dict[str, dict[str, dict]]:
    """The issue tracker owns grouping, including the fallback for build errors."""
    return _tracker().families(snapshot)


def require_full(entry: Snapshot) -> None:
    """Fail before replay could fall back to a Python plan or lose an action."""
    commands = entry["commands"]
    if "call" not in commands.get("connect", {}):
        raise ValueError("no recorded plan")
    level = _tracker().level(entry)
    if level != "FULL":
        raise ValueError(f"tracker level {level}")
    later = entry["info"]["second"]["commands"]
    if later.keys() - commands.keys():
        raise ValueError("second instant adds commands")
    for run in (commands, {**commands, **later}):
        if run["connect"].get("step") != 0 or sorted(row.get("step", -1) for row in run.values()) != list(range(len(run))):
            raise ValueError("missing or duplicate command step")
        for name, row in run.items():
            if row["step"] != commands[name]["step"] or row["call"] != commands[name]["call"]:
                raise ValueError(f"changed plan at second instant: {name}")
            if row["status"] == "same" and (row.get("as") not in run or run[row["as"]]["status"] == "same"):
                raise ValueError(f"invalid alias: {name}")


def expand(stored: Snapshot, ids: list[str] | None = None) -> Snapshot:
    """Invert wire_snapshot.render without modifying stored rows or invoking a controller."""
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


def split(snapshot: Snapshot, root: Path) -> None:
    from scripts.wire_snapshot import render

    catalog = index(snapshot)
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise ValueError(f"split target must be empty: {root}")
    for family, ids in catalog["families"].items():
        text = render(expand(snapshot, ids), previous=catalog["chars"])
        write_file(family_path(root, family), text)
    write_file(root / "index.json", json.dumps(catalog, indent=2, sort_keys=True) + "\n")


def validate(part: Snapshot, catalog: Snapshot, family: str) -> None:
    if any(part[k] != catalog[k] for k in ("schema", "capture")):
        raise ValueError(f"mismatched capture settings in {family}")
    if sorted(part["scenarios"]) != catalog["families"][family]:
        raise ValueError(f"mismatched scenario list in {family}")
    if set(families(part)) != {family}:
        raise ValueError(f"wrong controller family in {family}")
    if any(catalog["chars"].get(k, k) != uuid for k, uuid in part["chars"].items()):
        raise ValueError(f"conflicting UUID alias in {family}")
    used = {w[1] for case in part["scenarios"].values()
            for row in case["commands"].values() for w in row.get("writes", [])}
    if used != part["chars"].keys():
        raise ValueError(f"wrong characteristic table in {family}")


def join(root: Path) -> str:
    from scripts.wire_snapshot import render

    catalog = json.loads((root / "index.json").read_text())
    expected = {family_path(root, key) for key in catalog["families"]}
    if set(root.glob("*.json")) != expected | {root / "index.json"}:
        raise ValueError("missing or unexpected family file")
    scenarios: dict[str, Any] = {}
    aliases = dict(catalog["chars"])
    for path in sorted(expected):
        part = json.loads(path.read_text())
        validate(part, catalog, path.stem)
        if not scenarios.keys().isdisjoint(part["scenarios"]):
            raise ValueError(f"duplicate scenario in {path.stem}")
        scenarios.update(expand(part)["scenarios"])
        aliases.update(part["chars"])
    return render({**catalog, "scenarios": scenarios}, previous=aliases)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("operation", choices=("split", "join"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.operation == "split":
        split(json.loads(args.source.read_text()), args.destination)
    else:
        write_file(args.destination, join(args.source))


if __name__ == "__main__":
    main()
