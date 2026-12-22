# APK Protocol Audit coordinator workflow

How coordinators run the APK queue, #1670. The first queue, #436, finished on
2026-12-13. The pinned [analyst prompt](phase4-analyst-prompt.md),
[schema](analysis.schema.json), completion gates and clean-room boundary stay as
they are. Everything around them exists to get merged implementation PRs out
quickly. Where older wording in #436, #443, #447 or a run handoff is stricter
about rounds, seals or ordering, this page wins.

## Ship, do not prove

The product is a merged PR that makes beds work. A report is evidence for that
PR, not a deliverable of its own. Lean units have gone from analyst start to an
open PR in about an hour. Units that turned their evidence into a project
stalled for days without one.

- **Budget.** Aim for an open PR within 8 hours of the analyst starting, or 16
  hours for a cluster or a sharded catalog. A unit is stalled when it passes its
  budget or its report would need a third audit round. Apply the stall rule at
  once instead of starting another round.
- **Stall rule.** Implement everything the app's code proves. Give `DEFERRED`
  only to a claim whose code path the artifact leaves unresolved, name that path
  (class and method, or Dart function and offset) and its next static step, list
  them in the PR body, and open the PR. If nothing is proven, set the unit to
  `PARTIAL` with a one-line next step and move on. Tell the maintainer in one
  sentence either way.
- **Proven means the app proves it.** Missing hardware, a receiver trace, a BLE
  capture or "receiver evidence" is never a reason to hold back a control whose
  bytes, route and gate the app determines: ship it with hardware unverified.
  When the app picks a layout or route from a receiver reply, model id or name,
  offer the candidates as a setup choice or detect them from the same signal.
  Dead, unreachable, out-of-scope and app-bug code is `EXCLUDED`, not `DEFERRED`.
  Audio controls the app sends to the bed over BLE are in scope, including the
  command that puts the bed's own speaker into Bluetooth pairing mode. Audio the
  phone plays or streams itself stays outside the
  [product boundary](../../AGENTS.md#project-overview).
- **No blocking queue.** A stuck, blocked or stopped unit never holds back the
  units after it. Run independent units in parallel up to the available slots.
  When both are ready, finish an accepted unit's PR before starting new analysis.
- **No proof infrastructure.** Do not build reader libraries, CLIs, lease or pin
  managers, provenance or relation graphs, seals of seals, protected-input
  rescans or preservation sweeps. Hash the input set (`INPUTS.SHA256`) and the
  final report (`REPORT.SHA256`); nothing else needs a seal. When a unit's state
  outside decompiler output grows past a few hundred megabytes, it has become a
  project: stop and apply the stall rule.
- **Effort.** Run implementation workers at xhigh. Run analysts at their
  default or high reasoning effort, and xhigh only for a named hard slice, such
  as one obfuscated packet builder.
- **Short messages.** Status to the maintainer or a parent thread is one or two
  plain sentences about a stage change. Leave out hashes, seal IDs, receipt
  paths and "no credit" disclaimers.

## Select work

- `FOLLOW-UP` and `PARTIAL` rows with open implementation or static analysis
  come before new analysis. A deferral never ends a unit's work: it stays in
  the queue until it ships or is excluded.
- Take units from the single ordered queue in #1670. #443 holds the method and
  accepted evidence for scheduled rows; #447 is the early-work registry, not
  another queue.
- Target integration changes at `main`. Verify linked PR states before treating
  old implementation debt as current.
- A formal cluster ships one PR covering its accepted members. A member that is
  `BLOCKED`, `PARTIAL` or stopped does not hold its siblings: the PR names it,
  and it stays open in the unit's row as a follow-up.
- Untouched bulk ranges start only when the maintainer starts them.
- Give each stage one owner, and state file ownership before parallel work. One
  coordinator owns tracker publication.

## Permanent evidence library

On Omarchy, use the main checkout's Git directory to locate the library from
any linked worktree. Run this in the integration repository before staging a run.

```sh
common=$(git rev-parse --path-format=absolute --git-common-dir) || exit 1
library="$(dirname "$common")/disassembly/output"
test -d "$library/phase4-early" || exit 1
```

If the library is missing, locate the maintainer checkout before continuing.
Only its ignored `disassembly/output/` tree is excluded from workstation sync.
Store new acquisition sets in `$library/intake/`. Keep analyses, handoffs,
ledgers, reconciliation and wire evidence under `$library`.
Keep code and tests in the task checkout. Never upload
raw evidence or link the whole library into an analyst's workspace.

Coordinators check the handoff and `phase4-early/` for the exact artifact set
before scheduling work. Historical copies under `evidence-recovery/` retain
source paths and conflicting versions. Check actual input and report hashes
before reuse. A recovered copy does not confer acceptance. Give a fresh attempt
its own directory and keep accepted reports unchanged. Record paths relative
to the library in handoffs so removing a worktree cannot break them.

## Keep the handoff small

Keep one short handoff per unit: work-unit ID, owner, stage, workspace, input and
report hashes, open findings and the next action. Point to files; never paste
reports or decompiler output into messages. A resumed worker reads the handoff
and continues from it instead of redoing finished work.

Before acceptance, the analyst or coordinator fixes report errors in place and
refreshes `REPORT.SHA256`. Only an accepted report is frozen. Keep earlier
attempts read-only where they are; do not copy them into new round directories.

Fresh analysts receive only their artifact-local inputs and the unchanged pinned
prompt and schema, never coordinator history or comparison findings. A fresh
context alone is not a filesystem boundary, so keep the wrapper isolation below
and do not claim isolation that was not provided.

## Launch workers as visible threads

The maintainer must be able to watch and steer every analyst, auditor, repair
and reconciliation worker.

- Start each worker as a visible T3 thread with `delegate_task` (for example
  Codex `gpt-6.1-sol`). Share the child thread link when it starts, and wait
  for its result instead of polling logs.
- Never launch a worker as a hidden process: no direct `codex exec`, `setsid`,
  `nohup` or detached jobs, and no older launcher scripts that do this
  (`run-isolated.sh`, `launch-detached.sh`).
- Isolation comes from the run workspace's namespace. Stage `sandbox.sh`,
  `heavy-tool.sh`, `namespace.sh` and `execution-driver.py` in the run root,
  re-rooted from the latest staged workspace under
  `disassembly/output/phase4-early/`. Seal `input/` in `INPUTS.SHA256` and run
  `verify-inputs.py` through `sandbox.sh` before launch. Give the worker only
  `input/ANALYST-BRIEF.txt`, which requires every operation to go through those
  wrappers.
- Workers may run a shell inside the wrapper (`sandbox.sh bash -c '...'`), with
  pipes and heredocs. The namespace is the boundary, so do not add bans on
  command shape. Reserve `heavy-tool.sh` slots for decompilers and compilers,
  not for reading reports or running checks.

## Acquire runtime catalogs without asking

Some apps download the product, model, layout, capability or remote-code
catalog that selects their BLE profile from a vendor backend at runtime. Vendor
servers disappear, so the coordinator downloads the whole catalog without
asking the maintainer, whether or not a report is waiting on it. This standing
authorization covers:

- Replaying the requests the artifact builds, as identified in the report and
  its cited source: the same endpoints, methods and headers, and signing or
  tokens derived from keys embedded in the app.
- Full read-only enumeration: on those endpoints, drop the per-bed filter, page
  through every result and vary only the parameters the app itself varies, to
  fetch every model, layout, remote-code or capability record they can return.
- Politeness: one request at a time, at most about one per second, and no
  retry loops.

It never covers user accounts or personal credentials, login, registration,
pairing or device-bound requests, or anything that writes or changes state on
the backend. If the catalog is only reachable that way, record the blocker and
ask instead. Only BLE bed-control data is wanted: skip firmware, Wi-Fi and
cloud features, sleep data and marketing assets.

Then:

1. Archive every response body untouched under the maintainer checkout's
   ignored `disassembly/output/runtime-catalogs/<package>/<date>/`, with a README and,
   per request, the URL, method, header names, body, timestamp, HTTP status,
   body SHA-256 and the app source that builds it. Never write a token or key
   value to disk or logs: redact one that appears in a URL, body or response
   and say so in the README. Never commit a raw response.
   For catalogs stored here, pass `"$library/runtime-catalogs"` as the
   `CATALOGS` argument to `tools/generate_sleep_assistant_series.py`.
   Its default lookup only searches the historical location.
2. When a report is waiting on the catalog, add the response under
   `input/runtime-catalog/` and give the analyst a scoped repair: check its
   provenance against the artifact and reconcile every catalog row without
   network access.
3. In the post-freeze implementation, ship the BLE-relevant rows as profile
   data, selected from the same signal the app uses or offered as a setup
   choice. Record the acquisition in the run handoff, and in the unit's
   evidence row at its next milestone.

## Analyze

- Reuse working decompilers, toolchain builds and caches instead of rebuilding
  them. A candidate index helps navigation but never proves completeness.
- Within one package, analyze a shared implementation once while tracing each
  variant's callers, selectors and dynamic fields.
- FULL promotion completes missing coverage; keep valid work instead of
  restarting the analysis.
- Before the audit, check that `analysis.json` validates and the reproducers
  run. That is the whole pre-audit check.

## Audit once, recheck once

1. One independent audit per report checks the claims that change integration
   behavior against the cited source: discovery rules and UUIDs, command bytes
   and framing, checksums, parsers, timing, STOP/release, authentication, and
   variant and capability selection. It also searches for reachable BLE paths
   the report missed.
2. Only defects in those claims are material. Findings about the report's own
   tooling, file layout, hashes, seals, labels, wording or bookkeeping never
   block acceptance or start another round; fix trivial ones in place.
3. The analyst fixes material findings in place. One scoped recheck covers only
   the fixed claims and what depends on them. Anything still unresolved after
   that recheck becomes `DEFERRED`; accept the rest.
4. An accepted report reopens only for a concrete protocol defect or a changed
   input, with a scoped repair and a scoped recheck, never a fresh full run. A
   newer build of the app is a changed input: see
   [Updates to audited apps](APP_UPDATES.md#audit-an-update).

## Reconcile clusters by command table

Reconciliation compares accepted member reports behavior by behavior. For each
command, discovery rule and capability, it records whether members are SAME or
DIFFERENT, citing each member's source. It is one table in one document. It does
not re-verify member reports, which their audits already accepted, and it never
builds relation inventories or class-by-class semantic proofs. It gets one
review under the audit rules above.

## Implement

After acceptance, one implementer per unit builds the discovery ledger, gives
each item one disposition (`IMPLEMENTED`, `ALREADY_IMPLEMENTED`, `EXCLUDED`, or
`DEFERRED` under the stall rule), implements, tests, writes the bed guide and
opens a real PR. The PR body lists the ledger totals, every exclusion and every
deferral. Run the repository's configured review loop. The convergence rules are
in [AGENTS.md](../../AGENTS.md#mandatory-post-freeze-implementation-convergence).

An item is `IMPLEMENTED` or `ALREADY_IMPLEMENTED` only when a user reaches it on
every model, product, selector or layout the app offers it for: a control
through an entity or an action, a parsed value through a user-visible entity or
the behavior it drives, discovery and pairing through setup. A codec route or a
vector-tested frame that no entity or action sends is not implemented. The proof
is a test for each of those models, products, selectors and layouts that sets
the controller up as setup would, goes through that path and asserts the
outcome: the frame an entity or action sends, the entity value or behavior a
response drives, or the setup result.

The ledger also records, for every `IMPLEMENTED` or `ALREADY_IMPLEMENTED`
item, which wire codec carries it: an existing codec only when its vector
harness reproduces the item's frozen literals byte for byte, otherwise a new
codec with its own vectors. New app support then lands as a profile over that
codec ([design](../design/protocol-codecs.md)). The analyst prompt, schema and
clean-room analysis do not change; the comparison stays in the post-freeze pass.

### Implementer briefs

Point every implementer at [Adding a New Bed Type](../../AGENTS.md#adding-a-new-bed-type)
and the [pull request checklist](../../AGENTS.md#pull-request-checklist) instead
of restating them, and never put them in clean-room analyst inputs
(`input/ANALYST-BRIEF.txt`, `phase4-analyst-prompt.md`, `analysis.schema.json`).

CI is the gate. Before handing back, an implementer runs ruff, ty and the tests
for what it changed; the coordinator merges only when CI passes on the PR's
latest head. A handoff or PR body names only the checks that actually ran.

### Rebasing parallel PRs

Parallel PRs collide on shared tables and generated files. Never hand-merge a
generated file or keep both sides of a conflict: rerun its generator
(`scripts/generate_bluetooth_matchers.py`, `scripts/generate_codec_docs.py`,
`python -m tests.card_placements`, `scripts/wire_snapshot.py`) and copy
`strings.json` to `translations/en.json`. Then diff `tests/fixtures/wire_snapshot/`
against `origin/main`: every changed frame must be one the PR meant to change.

## Publish milestones

After acceptance, reopening or implementation changes, update the trackers and
the published queue in the same task, following [the tracker rules](TRACKERS.md):
change the affected #1670 queue row in place and add one evidence row
to #443 or #447. Publish transitions only, never progress. Make one edit per
transition and check it with `.github/scripts/apk_tracker_guard.py`; no readback
receipts, delta files or verification scripts.

The last step of every unit, and the one that matters most, is recording its
implementation PR: link it in the #1670 row and the evidence row when it opens
and again when it merges, regenerate the queue view with
`.github/scripts/apk_queue_view.py`, and update the live status page. The unit
is not finished until they all show the PR.

## Workflow experiments

Issue #542 owns workflow improvements and #550 the accepted-artifact pilot,
whose own body holds its selection, telemetry and pass gates. Neither is a
prerequisite for queue work, and neither is a competing queue. Add automation
only for repetition the next unit actually needs.
