"""Count command shapes in the current capture plan.

Run with ``uv run --no-sync python -m scripts.wire_command_survey``. A direct
method means the plan itself supplies a method and arguments through _method.
Do not try to reverse engineer an entity callback, even if its current body is
a one-line delegation. Reconnect each controller because its specs can change
after startup. Skip schema 4's newly visible unsupported input boundaries and
the pilot's new lease and reconnect rows. Count additions declared directly
in a recipe separately. No need to execute the commands themselves.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter, defaultdict
from dataclasses import replace
from typing import Any

from freezegun import freeze_time

from scripts import wire_snapshot as wire

_PHASES = {"connect", "disconnect", "background"}


def shape(command: wire.Command, signatures: dict[str, set[str]]) -> str:
    """The operation is explicit even when two labels share a historical name."""
    action = command.call
    if "method" in action:
        if any(
            isinstance(arg, dict) and arg.keys() & {"alarm", "routine", "time"}
            for arg in [*action["args"], *action["kwargs"].values()]
        ):
            return "typed method"
        signatures[command.name].add(json.dumps(action, sort_keys=True, allow_nan=False))
        return "plain method"
    if "stop_after_ms" in action or action.get("action") == "timed_move":
        return "STOP or timed"
    if "entity" in action:
        return "entity"
    return "custom"


async def plan(
    sid: str,
    entry: dict[str, Any],
    defaults: dict[str, Any],
    frozen: Any,
) -> list[wire.Command]:
    info = entry["info"]
    start = entry["commands"].get("connect", {}).get("call", {})
    if start.get("refusal", {}).get("connect_only"):
        return []
    scenario, layout = wire._restore(sid, info)
    clock = wire.FakeClock(frozen)
    recorder = wire.Recorder(clock)
    recorder.advertisement_hex = scenario.advertisement_hex
    baseline = asyncio.all_tasks()
    try:
        with wire.deterministic_process_state(scenario.bcrypt_salt), wire.virtual_time(clock):
            client = wire.ReplayClient(recorder, layout, info["device"])
            controller = await wire._build(replace(scenario, entry_defaults=defaults), client)
            await wire._connect(
                controller, recorder, clock, start.get("start"), start.get("scanner")
            )
            return wire.plan_commands(
                controller, stop_during_timed_move=scenario.stop_during_timed_move
            )
    finally:
        await wire._cancel_strays(baseline)


async def survey(snapshot: dict[str, Any]) -> None:
    import custom_components.adjustable_bed.controller_factory  # noqa: F401 - before freezing time

    signatures: dict[str, set[str]] = defaultdict(set)
    kinds: dict[str, set[str]] = defaultdict(set)
    occurrences: Counter[str] = Counter()
    duplicates: Counter[str] = Counter()
    with freeze_time(wire.FROZEN_NOW, real_asyncio=True) as frozen:
        for sid, entry in snapshot["scenarios"].items():
            if "build_error" in entry["info"]:
                continue
            commands = await plan(sid, entry, snapshot["capture"]["entry_defaults"], frozen)
            stored = {
                row.get("name", name)
                for name, row in entry["commands"].items()
                if not row.get("inputs")
                and not name.startswith(("lease:", "reconnect:", "fault:", "after_reconnect:"))
            }
            seen: dict[str, str] = {}
            for command in commands:
                name = command.name
                if name not in stored:
                    continue
                if name in seen:
                    duplicates[sid] += 1
                kind = shape(command, signatures)
                kinds[name].add(kind)
                seen[name] = kind
            occurrences.update(
                seen[row.get("name", key)]
                for key, row in entry["commands"].items()
                if row.get("name", key) in seen and not row.get("inputs")
            )
            for name in stored - seen.keys():
                if name in _PHASES:
                    kind = "lifecycle"
                elif entry["commands"].get(name, {}).get("call"):
                    kind = "recipe data"
                else:
                    raise ValueError(f"no matching plan command for {sid}/{name}")
                kinds[name].add(kind)
                occurrences[kind] += 1

    counts = Counter(next(iter(v)) if len(v) == 1 else "mixed" for v in kinds.values())
    print(len(kinds), "names", dict(sorted(counts.items())))
    print(occurrences.total(), "stored rows", dict(sorted(occurrences.items())))
    print("Mixed shapes", sorted(k for k, v in kinds.items() if len(v) > 1))
    print("Multiple plain signatures", sorted(k for k, v in signatures.items() if len(v) > 1))
    print(duplicates.total(), "duplicate names within scenarios", dict(duplicates))


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    asyncio.run(survey(wire.wire_store.load()))
