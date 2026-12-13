# Wire snapshot pilot

Local measurements on 2026-12-13, UTC. Time includes reading, implementation, waiting
for validation and recording the results. Each check uses both hash seeds on the shared
Omarchy host. Fixture sizes are bytes, with gzip level 6 for a storage comparison.
Diff counts include this log and the generated JSON. Use `git diff --shortstat HEAD^ HEAD`
at each checkpoint and exclude `tests/fixtures/wire_snapshot.json` for the code delta.

## Baseline

- 04:17:57 started. Read issue 936 with its generated tracker and the capture contract.
- 04:18:16 confirmed the existing task worktree and new branch at the remote main tip.
- 04:18:24 installed the dev extra and Home Assistant Bluetooth pins with uv, Python 3.14.10.
- 04:18:28 started the unmodified check. Schema 3 occupies 16,946,859 bytes
  (704,354 gzipped). 2,472 scenarios, 140,089 rows, 7,787 distinct names.
- 04:18:46 counted 13,915 errors, 95 timeouts, four not-implemented results with writes
  and 1,601 declared gaps. Three scenarios fail to build. These are baseline observations,
  not independently classified failures. No changes to fake devices or integration code.
- 04:20:42 started focused pytest with two workers. 04:21:29 grouped by *family*
  status. One-way / Partial / Missing cover 963 / 1,506 / 3 scenarios respectively.
  The tracker's scenario columns instead count individual scenarios. 96 One-way
  families still contain 2,594 errors. Seven scenarios only succeed on connect.
- 04:23:22 unmodified `--check` passed in 293.243 s (two processes, 542.203 CPU s).
  The focused tests overlapped the latter part of this run.
- 04:23:24 `--list` passed in 2.218 s with 2,472 lines. No fixture delta.
- 04:23:25 started a separate branch-coverage run against an unchanged copy of the
  baseline script and fixtures. Coverage excludes the harness and includes the
  integration's beds, codec and profiles trees. It is outside the runtime benchmarks.
- 04:23:35 baseline complete. Local-only pilot, solo review. No external reviewer.

## Foundation

- 04:23:35 began schema 4. The same timestamp can contain several writes and callback
  deliveries. Use the triggering GATT operation or command boundary as well as time.
  Keep the existing Python command plan for unsurveyed routes during this pilot.
- 04:25:55 baseline pytest finished, both snapshot modules passed (22 tests).
- 04:27:20 started first complete capture. The initial replay probe failed on all 11
  selected scenarios because importing Home Assistant under freezegun broke datetime
  decoder generation. Pre-importing the controller factory fixed all 11 at 04:28:41.
- 04:28:29 baseline coverage 21,974 of 56,206 branches (39.10%). Measured separately
  with coverage.py 7.18 on the seed-zero process of `--check`.
- 04:31:56 all 2,472 setups round-tripped, including 29 binary manufacturer
  data maps and the original GATT service order. An Ultramatic test outside the
  snapshot suite also pinned schema 3 and a whole command object.
- 04:32:02 first whole capture completed. Feeding publications back into every
  route changed 84 previous results on 22 scenarios, including eight new rejections.
  Preserve schema 3's cache gates explicitly. Two Bedtech aliases pointed at omitted
  unsupported commands, so record those outcomes directly.
- 04:33:16 the affected 24 replayed and matched the previous writes and outcomes.
  04:33:22 started full regeneration with these changes.
- 04:34:46 confirmed 1,049 pre-command reports had no matching visible action, because
  schema 3 omits unsupported probes. Kept those 786 command boundaries on 42 routes.
  All 42 replayed at 04:36:17. The declared-capability gaps remain a separate metric.
- 04:36:33 route rebuild and trace checks passed (12 tests). At 04:36:49 replay
  rejected a changed SHUS publication despite identical GATT writes.
- 04:37:37 regenerated with no changed schema 3 writes, outcomes or gaps after
  expanding aliases. 04:37:45 final canonical fixture 32,108,083 bytes (2,187,100
  gzipped), 140,875 rows and the same 7,787 names. 12,141 notifications and 3,161
  read values, no natural link drops. 196,499 state and 1,658 position publications.
  164,473 publications repeat a key's prior value. Device input appears in 1,127
  scenarios. Only six scenarios publish positions. The drop path has a synthetic test.
- 04:38:42 list unchanged (2.932 s). The largest ten families own 1,286 scenarios.
- 04:39:22 changing one byte of a saved Askona notification changed a later
  position write. 04:39:44 packing the old and new fixture blobs together with
  Git at compression level 6 took 2,686,114 bytes. Storage and reviewability
  have different costs. The schema migration alone changes 507,264 JSON lines.
- 04:42:16 first full replay matched 2,466 / 2,472. All six mismatches came from the
  partial regeneration after changing probe visibility. Queued subscription reports
  arrived *during* the unsupported head_up probe, rather than before it. The names
  were missing, with no differences in device events or publications. Both failing
  test partitions showed this delta. Interrupted that stale pytest run.
- 04:42:29 recaptured the six, 6 / 6 identical. 04:42:45 restarted the whole check.
  The final schema has 792 more visible unsupported probes than schema 3.
  04:43:15 cut failing test diffs to the first divergent scenario (the previous failure
  expanded nearly a million lines) and restarted focused pytest from scratch.
- 04:47:33 both hash seeds and all 2,472 replays passed (2,469 controllers plus
  three matching setup rejections). 285.856 s wall, 803.856 CPU s. 32,108,458
  bytes (2,187,247 gzipped), 140,881 rows. No remaining replay mismatches.
  The six initial mismatches all concerned staging the fixture, unrelated to
  production code. No per-family fake added. All original gaps still present.
- 04:48:38 focused validation passed (26 tests, 322.136 s wall). Type and lint
  checks passed. The source and tests changed by +657 / -299. On the other
  families, command semantics and some startup actions remain in Python.

## Command survey

- 04:48:44 started. Rebuild from schema 4, run connect with recorded inputs, inspect
  the actual plan and join by scenario and name to the original captured rows.
  Time another full check to measure run-to-run noise without changing the harness.
- 04:49:32 first survey complete. Controller names alone are ambiguous. Twelve
  direct names have two signatures each. In six Leva and ORE configurations, four
  names each refer both to hold_control and hold_preset. Both execute and the last
  result wins. Use an ordered call list with independent occurrence IDs in production.
- 04:51:08 grouped all names. "Plain" means the plan creates a direct method
  through _method and JSON can encode its arguments. A spec callback remains an
  entity even where its current body is a one-line delegation. JSON arrays may
  need restoring to tuples in Python. See `uv run --no-sync python -m scripts.wire_command_survey`.

| Shape | Distinct names | Conversion |
|---|---:|---|
| Plain method | 2,370 | Store the method, positional and keyword arguments for each occurrence |
| Entity | 5,128 | Look up the spec by platform and key, then apply the recorded action or value |
| STOP or timed movement | 228 | Store the operation, duration, scheduler mode and interrupt offset |
| Typed method only | 30 | Encode AlarmRequest and Routine, including timestamp semantics |
| Custom | 26 | Encode ordered steps or an explicit operation for preconditions, overlap and expected rejection |
| Mixed | 2 | set_alarm true and false use simple requests or a preflight depending on the route |
| Lifecycle | 3 | Connect, disconnect and background are outside plan_commands |

- 04:51:48 second hash seed reproduced the partition. 85,205 direct calls,
  40,666 entity calls, 11,098 movement wrappers, 482 typed calls, 115 custom
  calls and 2,523 lifecycle rows sum to the original 140,089. No conversion,
  fake-device change or new integration bug here. The 24 collisions are in the
  harness. Type and lint checks passed. No changes to the capture, tests or fixture.
- 04:53:37 unchanged fixture passed all 2,472 again in 254.634 s (753.487 CPU s),
  down from 285.856 s with the same code. No concurrent snapshot pytest this time.
  The other 12 snapshot tests passed separately.
