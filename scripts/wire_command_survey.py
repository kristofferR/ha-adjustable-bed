"""Count wire command shapes at the pilot foundation, before converting any family.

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
import inspect
import json
import logging
from collections import Counter, defaultdict
from dataclasses import replace
from types import FunctionType
from typing import Any

from freezegun import freeze_time

from scripts import wire_snapshot as wire

_PHASES = {"connect", "disconnect", "background"}
_ENTITIES = ("button:", "cover:", "select:", "number:", "switch:", "climate:")


def shape(command: wire.Command, signatures: dict[str, set[str]]) -> str:
    """Classify the actual callable, with the plan's explicit exceptions for entity IDs."""
    fn = command.call
    if isinstance(fn, FunctionType) and fn.__qualname__.startswith("_method.<locals>."):
        inputs = inspect.getclosurevars(fn).nonlocals
        try:
            signature = json.dumps(inputs, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            return "typed method"
        signatures[command.name].add(signature)
        return "plain method"
    if command.name.startswith(("stop:", "timed:")):
        return "STOP or timed"
    if command.name.startswith(_ENTITIES):
        # Retired BetterLiving2 controls and SUTA's enable-then-select sequence
        # reuse ordinary entity names but need special plan operations.
        if getattr(fn, "__qualname__", "").startswith("_betterliving2_historical_actions."):
            return "custom"
        if not command.name.startswith("select:suta_king_koil_massage_mode="):
            return "entity"
    return "custom"


async def plan(
    sid: str, entry: dict[str, Any], defaults: dict[str, Any], frozen: Any,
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
            await wire._connect(controller, recorder, clock, start.get("start"), start.get("scanner"))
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
                row.get("name", name) for name, row in entry["commands"].items()
                if not row.get("inputs") and not name.startswith(("lease:", "reconnect:", "fault:", "after_reconnect:"))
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
                seen[row.get("name", key)] for key, row in entry["commands"].items()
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
    asyncio.run(survey(json.loads(wire.SNAPSHOT_PATH.read_text())))
