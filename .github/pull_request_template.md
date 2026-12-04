## Summary

Describe the problem and the change.

## PR quality checklist

- [ ] **Safety and privacy:** Destructive actions and buttons enforce confirmation (`confirmed: true` / `enforce_confirmation=True`); destructive commands stay out of held controls and confirmed buttons never publish held gestures; timed/held releases stay on the starting link; PINs, typed names, and raw health/physiological readings stay redacted from diagnostics, logs, and raw-address captures.
- [ ] **Architecture and packaging:** Multi-module bed families use `beds/<family>/` with empty `__init__.py`; packaged data JSON files are `.json.gz` via `catalog_json`; no top-level `bleak` imports in `profiles/` or `discovery_hints/` and no top-level `profiles/`/`beds/` imports in `const.py`; non-position state uses typed `StateKey`; no new bed-specific branches in shared core modules (`coordinator.py`, `coordinator_connection.py`, `config_flow.py`, `services.py`).
- [ ] **Discovery, setup, and translations:** Regenerated `manifest.json` via `scripts/generate_bluetooth_matchers.py` (no standard SIG services or overly broad matchers); `strings.json` and `translations/en.json` stay byte-identical; options steps mirror `profile_questions` descriptions; retry steps expose an exit route.
- [ ] **Entities, actions, and card:** Sentence-case user-facing entity names with every `translation_key` in `strings.json`; diagnostic buttons hidden from card; `services.yaml` matches registered schemas without top-level `response:` blocks (Hassfest rejects them); regenerated `tests/fixtures/card_placements.json` when entities change; `tests/test_wire_snapshot.py` stays green.
- [ ] **Documentation:** Regenerated codec docs (`scripts/generate_codec_docs.py --check`) and clean docs hygiene (`scripts/check_docs_hygiene.py`); no emojis or hardware-testing notes in `README.md`; no tracker IDs, artifact hashes, or local disassembly paths in `docs/beds/`.

## AI models used

<!-- Required for contributors other than the repository owner. Write None if
no AI helped create or edit the contribution. Otherwise list every model used
to create or edit code, tests, or PR text, with its most specific available
name and version. Routine review bots need not be listed. Do not guess. -->
AI models used: [replace with model names and versions, or None]

## Reasoning levels (if available)

<!-- If AI was used, list each model's reasoning level or effort setting when
the tool exposes it, for example `Reasoning levels: GPT-6 Astra: high`. If the
tool does not expose it, write `Reasoning levels: Unavailable (not exposed by
tool)`. Do not guess. This information is optional and never blocks the PR. -->
