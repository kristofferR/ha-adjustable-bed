"""Count command shapes from a snapshot without constructing a controller.

Run ``uv run --no-sync python -m scripts.wire_command_survey [FILE_OR_DIRECTORY]``.
Count every stored step once, including aliases, rejected probes and lease endings.
A label can denote different calls on different controllers.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts import wire_store


def shape(call: dict) -> str:
    """Classify by the action, independent of its displayed label."""
    if "method" in call:
        if any(
            isinstance(arg, dict) and arg.keys() & {"alarm", "routine", "time", "tuple"}
            for arg in [*call["args"], *call["kwargs"].values()]
        ):
            return "typed method"
        return "plain method"
    if "stop_after_ms" in call or call.get("action") == "timed_move":
        return "STOP or timed"
    if call.keys() & {"start", "reconnect", "prepare_disconnect", "background"}:
        return "lifecycle"
    for field in ("lease", "entity", "steps", "overlap", "service"):
        if field in call:
            return field
    raise ValueError(f"unknown command {call!r}")


def survey(snapshot: dict) -> None:
    signatures: dict[str, set[str]] = defaultdict(set)
    kinds: dict[str, set[str]] = defaultdict(set)
    occurrences: Counter[str] = Counter()
    duplicates: Counter[str] = Counter()
    for sid, case in snapshot["scenarios"].items():
        seen: set[str] = set()
        for key, row in case["commands"].items():
            name = row.get("name", key)
            call = row["call"]
            kind = shape(call)
            kinds[name].add(kind)
            occurrences[kind] += 1
            if name in seen:
                duplicates[sid] += 1
            seen.add(name)
            if kind == "plain method":
                signature = [call[k] for k in ("method", "args", "kwargs")]
                signatures[name].add(json.dumps(signature, sort_keys=True, allow_nan=False))

    counts = Counter(next(iter(v)) if len(v) == 1 else "mixed" for v in kinds.values())
    print(len(kinds), "names", dict(sorted(counts.items())))
    print(occurrences.total(), "stored rows", dict(sorted(occurrences.items())))
    print("Mixed shapes", sorted(k for k, v in kinds.items() if len(v) > 1))
    print("Multiple plain signatures", sorted(k for k, v in signatures.items() if len(v) > 1))
    print(duplicates.total(), "duplicate names within scenarios", dict(duplicates))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", nargs="?", type=Path, default=wire_store.SNAPSHOT_DIR)
    survey(wire_store.load(parser.parse_args().snapshot))
