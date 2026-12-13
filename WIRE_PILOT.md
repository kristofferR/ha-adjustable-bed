# Wire snapshot pilot

[Remaining estimate](#discovery-memory-and-enrollment-2026-12-13-utc) · [Original estimate](#sizing-for-a-production-rollout) · [Pilot measurements](#pilot-measurements-by-checkpoint) · [Continuation measurements](#continuation-measurements-by-checkpoint) · [Evidence](#family-evidence-and-outcome-ledger) · [Command survey](#command-survey) · [Validation](#discovery-and-replay-checks)

This is a chronological log. Early limitations and timings describe the
checkpoint under test. The continuation moves all calls into the reference,
splits the inputs and outputs by family, and tests two concurrent assignments.
The current workflow is in [the receiver guide](scripts/wire_beds/README.md).

Local measurements on 2026-12-13, UTC. Time includes reading, implementation, waiting
for validation and recording the results. Each check uses both hash seeds on the shared
Omarchy host. Fixture sizes are bytes, with gzip level 6 for a storage comparison.
Diff counts include this log and the generated JSON. Use `git diff --shortstat HEAD^ HEAD`
at each checkpoint. Exclude the snapshot JSON and this log for the code and test delta.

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

## Shared family harness

- 04:53:42 phase 4 began. Split the reusable machinery into its own checkpoint so
  the cost is paid once. The first minutes here include locating the reports and
  identifying Linak's different motion paths. The baseline, foundation and
  survey diffs were +29/-0, +365,467/-142,813 and +149/-0 respectively.
- 04:56:17 verified Bed Control's frozen report checksum and read its reference
  decoder and command table. At 04:56:53 verified the other five app reports.
  iloom and Performance have no position decoder. The two Bed Control layouts
  put every characteristic under the timer service. The integration cannot see
  a position service there, even if the device answers reads.
- 04:58:29 extracted run_lease from the existing helper. The same test path can
  now run mid-session. 38 standalone lease tests passed. Use a two-second lease,
  expiry at 2,000 ms and STOP at 1,375 ms. Fail if the task has already returned.
  Run a second fresh connection with Home Assistant local time Thursday
  2026-07-16 02:19:56 Asia/Kathmandu (+05:45), UTC Wednesday 20:34:56.
- 05:01:19 a trial Tempur setup exposed a missing discover-capabilities step.
  Recording startup in order fixed the harness. All seven trial routes reproduced
  the calls with the plan builder and bed factory disabled at 05:01:41.
- 05:02:28 made the alarm time source explicit. Only three alarm writes change
  at instant 1. Neither disabled-alarm command changed.
  05:02:31 started the whole check and 05:02:45 the focused suite. The only
  committed fixture change here is the shared clock header (+58 bytes).
- 05:04:06 replay caught intentional mutations to a second-instant write, a
  controller method, the STOP offset and the selected controller variant. At
  05:04:40 added explicit ordinal steps for readers with unordered JSON maps.
  No new integration bug or family-specific device code in this checkpoint.
- 05:05:11 all seven trial replays also matched after sorting every JSON object
  alphabetically. The tracker still reports 0 Full on the committed foundation.
- 05:05:37 separate zlib level-6 compression of the 196 minified scenario groups
  totals 2,186,338 bytes vs 2,156,356 together, about 1.4% overhead. The largest
  group is 2.49 MB uncompressed, excluding the shared header and UUID map.
- 05:06:01 queried execution after startup for 2,469 controllers. 2,175 stream,
  150 latch and 144 are finite only, including 13 that still list finite
  held-control actions. 464 restrict renewable holds to named controls. The
  Octo Star2 and Sleeptracker scenarios declare no renewable motion in the
  baseline. Record this separately from testing interruption of a finite move.
- 05:07:07 shared check passed, 2,472/2,472, 275.529 s wall, 795.925 CPU s,
  32,108,516 bytes (2,187,297 gzipped). No changed command outcomes. The
  tracker and quick snapshot suite passed, 17 tests. Type and lint checks
  passed. Source and tests +514/-90, including 23 lines of model interface.
- 05:07:49 all 27 focused tests passed, including the eight full capture partitions.

## Linak

- 05:07:53 started from the shared checkpoint (+558/-91). Before, 32,108,516
  bytes and 275.529 s. Seven scenarios, 419 commands, nine errors, no declared
  gaps. The default receiver stays Standard. Give bed_control a separate real
  reference service and an Advanced mask. Correct Performance's service as well.
- 05:08:38 verified Tempur's full-closure manifest and R1 recheck. Its earlier
  summary missed conditional cleanup. An alarm-capable primary sends FE 00,
  even though the direct STOP API uses FF 00. No integration bug here.
- Sources under phase4-early, checked against REPORT.SHA256. Bed Control
  com.linak.linakbed.ble.memory 6.0.9 (20260829) supplied the GATT roles,
  selectors, slot map, little-endian references, speed scaling, error and timer
  grammar. AA Control My Bed 6.1.3 (A47), Carpe Diem Beds 5.2.5 (A67) and
  Tempur Relax Control 6.1.3 (A79, full-closure) confirmed reference handling
  and their own app differences. iloom 1.0.17 (2026-12-01) and Performance
  com.linak.leggettandplatt 1.0 (20260829) have one-byte releases and no
  decoded position reports. The reports do not measure travel, starting
  extension, speed, reporting cadence or the physical effect of wake. These
  are simulation choices. Only the four feedback layouts send changing values.
- 05:10:07 initial capture and replay 7/7. The report's 12.34 extension vector
  exceeds the range accepted for some angles. Use synthetic travel 0–5, start
  1.5, raw speed 5 and 250 ms samples independent of write cadence. Arbitrary
  starts at the high end can hide movement on a second lease. Exercise downward
  cover moves after the motor plan. Independent stand-alone helper tests keep
  their own choices. All three test harnesses use the same capture client.
- 05:10:23 saw four changed input/publication rows at instant 1 duplicating
  whole streams. Store indexed row replacements when lengths match. The second
  capture now takes 3,220 bytes including command differences, compared with
  183,323 bytes for the three full affected streams alone.
- 05:12:20 final slice captured and replayed 7/7 in 16.865 s. 454 commands,
  14 leases, 1,490 notifications, 50 reads, 14,229 state and 651 position
  publications. AA's enabled alarm and Tempur's daily and same-day alarms
  change bytes. Angle callbacks climbed 12.4, 13.4, 14.4, 15.5 degrees on
  back_up and fell during both lease endings. Before/after rows classify as
  two fixed setup limitations (slot 1 on the Advanced receiver), two intended
  Standard memory probes and five intended iloom probes. No controller defect.
- 05:12:36 local tracker 1 Full family / 7 scenarios. Started complete check.
  05:13:44 model and leased-hold tests passed (40). 05:14:03 the two model
  checks took 2.14 s on the CLI's loop settings. 05:14:41 another 1,226 Linak,
  Carpe Diem and Tempur tests passed. 05:14:49 substituting the frozen D204A500
  report at 2,225 ms failed replay at publication 218 with unchanged writes.
  Type and lint checks passed. Model module 146 lines, including classification.
  Changes excluding the generated fixture and this log +283/-68.
- 05:15:36 12,056 of 14,880 publications repeat the key's previous value.
  Keeping both adjacent JSON versions in a Git pack cost 84,809 additional
  bytes. Exact repetition matters to the current replay contract.
- 05:17:09 complete check 2,472/2,472 in 274.555 s (808.625 CPU s). Fixture
  33,028,836 bytes (2,269,075 gzipped), +920,320 bytes uncompressed.
- 05:17:54 focused snapshot and tracker suite passed, 27 tests in 307.504 s wall.

## Octo

- 05:18:01 started. Seven scenarios include four Cosyworld layouts and a
  separate Star2 protocol. The old Cosyworld replies were generated with
  the integration's own codec. Two listed gaps mask 31 error rows.
- 05:19:01 verified the manifests of Octo Smart Control 1.03.02 (2026-10-26
  repair-001, reviewed in audit-002) and Cosyworld Smart Control 1.0.09
  (2026-11-27 A99 full-contract). The two reports supply the full P1 packet
  format, exact startup sequence, notification shapes, masks, timing, PIN
  and capability gates, with no position parser. Device configuration, PIN
  choice and scheduling of responses are synthetic. Neither report describes
  Star2. Using the field-derived GATT and command table in docs/beds/octo.md
  for that write-only receiver.
- 05:22:10 decided to exercise a locked Standard receiver and four-motor
  Cosyworld receiver with the report's demo PIN. The three-motor Cosyworld
  layout only has memory holds. Star2 has no renewable lease. Interrupt its
  finite tap on the same helper and report these runs separately.
- 05:23:44 first capture and replay 7/7. All 14 Standard errors cleared, 16
  rejected Cosyworld lighting probes and the three-motor Flat probe are
  intended. One stale-PIN case needs further investigation. The template
  propagated a saved demo PIN to the pinless Standard variant.
- 05:25:04 confirmed one separate integration defect, outside the error rows.
  With an inactive PIN capability, no PIN set, requires_pin false and no
  periodic task, a fresh hold_control("back_up", 26000) sent the stored
  PIN after exactly 25,000 ms. Same setup at 24 s or 26 s without the PIN
  sent none. OctoController.hold_control selects _write_with_pin_refresh
  based on the configured PIN alone. Preserved this setup in octo:standard
  and kept its writes unchanged. The receiver ignores the unexpected PIN.
- 05:25:18 final capture and replay 7/7 in 12.115 s. 701 rows, 434 notifications,
  1,810 state publications, 12 renewable endings and two finite Star2 probes
  (90 ms expiry and 40 ms STOP). No changes at the second instant. The P1
  receiver checks framing, order and capability metadata, stores updates,
  tracks motion until STOP and models PIN replies. Star2 validates the six
  fixed movement frames and has no demonstrated response.
- 05:25:23 started complete check, from 33,028,836 bytes and 274.555 s.
  05:25:31 local tracker confirmed 2 Full families / 14 scenarios.
  05:25:51 type and lint checks passed. 05:26:09 another 543 tests passed
  across Octo, Cosyworld, model and standalone lease tests.
- 05:26:25 all seven replayed with JSON keys sorted and capture sources
  disabled. Replacing only the receiver's PIN success with a negative reply
  changed the background writes and failed replay. 05:26:32 Git pack grew
  33,076 bytes. Model module 141 lines, code and tests +238/-45.
- 05:27:22 independent JSON expansion found 15 background/foreground
  millisecond ties across 11 unconverted scenarios. Chronological merging
  mapped 11 reads to the wrong operations in five scenarios. No such ties
  in the 14 pilots. The shell running the first Octo check exited with
  SIGTERM (143), no Python failure or diff output. Verified no check
  processes remained and restarted at 05:27:31.
- 05:28:20–05:29:46 measured a shared remedy in scratch while checks ran.
  The 49 scenarios with background writes (including Octo's PIN refresh)
  can carry the 91 operation ordinals at minimal cost. All 49 replayed,
  all 106 reads in them now map unambiguously and no other content changed.
  Keeping this as a separate shared checkpoint before Sleeptracker.
- 05:30:27 grouped original scenarios by family for sizing. 19 families
  with 20 or more scenarios contain 1,583 / 2,472. The 13 large Partial
  families alone contain 1,232 scenarios and 96 distinct per-family
  controller classes, counting failed builds as a separate selection.
  Keeson has 35 classes, whereas mlily_classic has one. The latter accounts
  for 5,623 original error rows but only 41 distinct failing names. Counts
  alone cannot establish the number of separate receiver behaviors.
- 05:31:30 focused checks passed, 27 tests in 359.802 s wall.
- 05:32:44 complete Octo check passed 2,472/2,472 in 313.015 s (869.544 CPU s).
  Fixture 33,188,388 bytes (2,291,417 gzipped), +159,552 bytes.

## Shared background ordering

- 05:32:49 started after Octo (+3,220/-1,330). The experiment above ran
  during Octo validation. Applying it to the whole file and adding an
  independent reconstruction check for all reads mixed with background work.
  Before, 33,188,388 bytes and 313.015 s. No model or integration changes.
- 05:33:00 applied the 49 captures. 33,189,532 bytes (+1,144 or 464 gzipped).
  The independent merge now accounts for 696,459 operations and 3,169 actual
  read results. Checks of ordinals, read targets and publication timing passed.
  05:33:05 lint and type checks passed. Starting Sleeptracker report reading
  while this checkpoint validates, without counting the overlap twice.
- 05:37:45 complete check passed, 2,472/2,472 in 285.431 s (844.933 CPU s).
  Code and tests +32/-1. No new integration failures or fake-bed code.
- 05:38:23 focused validation passed, 28 tests in 317.730 s wall. The
  validation overlapped Sleeptracker research and scratch model drafting.

## Sleeptracker

- 05:33:21 started reading the two scoped Horizon 3.6.2 addenda while the
  shared ordering checkpoint ran. Before, 33,189,532 bytes. The original
  generic scenario had 46 rows, 29 explicit errors plus four alias errors,
  23 gaps and no successful command.
- 05:33:31 verified both REPORT.SHA256 manifests. The 2026-10-17 addendum
  covers hello, CONFIG, authentication and object nesting. The 2026-10-18
  addendum covers GATT, framing, token-bearing status/command transactions,
  continuation reads, product gates, state, fan and massage semantics with an
  ActiveBreeze large example. They are scoped addenda, without a full firmware
  trace. The bed guide supplies bcrypt settings, movement and presets, and
  bare identification lights. No real credentials, identifiers or bed data.
- 05:34:17 the baseline service layout puts the service UUID itself in place
  of the three characteristics. The initial failure precedes the handshake.
  Interrupted transactions deliberately close the link. A capture must
  re-authenticate to run independent commands after each such interruption.
- 05:35:46 using the documented ActiveBreeze large product ID 20 and example
  status to expose lumbar and premium controls. Will compare the generic route
  separately. Use synthetic timing and keep any movement probe within the
  one-second finite pulse budget, as the controller has no renewable hold.
- 05:38:30 shared checkpoint committed (+97/-50, 285.431 s). First
  Sleeptracker replay at 05:38:38 passed in 7.502 s with 103 stored calls,
  57 new. Eight fresh challenge/response pairs, eight tokens, eight link
  closures, seven reconnects. The last STOP closes the final session. A
  synthetic 100 ms movement reply delay puts an exchange in flight at
  725 ms expiry and 435 ms STOP, using the real HoldLease context. These
  are both finite probes. 160-byte inbound payloads force continuation reads.
- 05:38:49 ran a separate control with the original generic layout. All
  27 ConnectionErrors cleared and only two intended lumbar ValueErrors
  remained. The four failed aliases used to refer to failed movements.
  On ActiveBreeze all 46 original rows now write, including all alias rows.
  Seven new no-write calls update the wave parameters locally. No new
  integration defect. No commands changed at the second instant.
- 05:39:25 both frozen reproducers passed (48 parser cases and 59 control
  vectors). Reassembled actual control envelopes against the latter after
  substituting only the token placeholder. 47 requests matched 20 distinct
  vectors, including the status, massage and climate requests. The initial
  reply exactly matches the example status. Six heat level 1 requests fall
  outside the stock UI's 0/3 examples but match the app builder and the
  integration's documented 0–3 choices. The scoped vectors do not cover
  movement, presets, identification or the full local animation. 05:40:08
  verified frozen and regenerated requests, UI values and status agree.
- 05:41:26 second capture and replay passed in 6.990 s with byte-identical
  results after checking request shapes and climate timers. Model 200 lines.
  269 notifications, 152 reads and eight disconnects. 5,562 of 5,683 state
  publications repeat the prior value for their key. The synthetic bcrypt
  salt is stored per scenario. The controller still calculates the hash.
- 05:41:40 ran the tracker locally, 3 Full families / 15 scenarios.
  33,811,775 bytes, 2,325,388 gzipped (+622,243 bytes uncompressed).
  697,183 expanded operations, 3,321 read results. Started full check.
- 05:42:11 448 tests passed across model, lease and Sleeptracker suites.
  05:42:34 all 15 replayed independently with sorted JSON, no scenario
  builder, plan, capture client, model, setup defaults or GATT file. The
  other 2,457 still need plan conversion. Final --list 1.998 s, 2,472 lines.
- 05:42:50 Git packs at level 6 measured 737,952 bytes for schema 3 alone,
  2,339,711 for the pilot alone and 2,844,527 for all seven distinct blobs.
  Shards of minified scenario groups (excluding shared fields) use 2,320,468
  bytes vs 2,292,384 in a single stream, +1.23%. The 1,228 non-lease calls
  used 95,163 bytes for call/step metadata, about 10.9 MB if the same mean
  holds across the foundation. This excludes new traffic and lease rows.
- 05:43:33 rechecked the survey against the foundation, same 7,787 names and
  140,089 rows. The changed product/capability coverage adds 47 entity names.
  Code and tests in the Sleeptracker checkpoint +314/-21.
- 05:45:02 confirmed original scenario order unchanged. No integration file
  changed. 05:46:28 final check passed 2,472/2,472 in 288.447 s wall and
  846.111 CPU s. The 4.796 s wall decrease is within shared-host noise.
  CPU rose 56.1% from the two-process baseline. At 05:46:31 the separate
  pytest shell had terminated with SIGTERM after six completed test cases
  in the snapshot run, no assertion output. Verified the processes were
  gone. 05:46:43 started full branch coverage and 05:46:46 restarted pytest.
- 05:47:53 estimated full rollout using agent time. Shared work 6–12 h,
  nominal 8 h includes schema, command and startup data, collision repair,
  packaging, CI, reusable fault and replay machinery. With focused validation
  per unit and complete validation per batch, allow 12–30 min per One-way,
  30–90 per Partial and 1–3 h per Missing. At 20 min / 60 min / 2 h plus
  8 h shared that is 114 h. Bounds 63.6–171 h. One sample per class, no new
  reverse-engineering campaigns, production defect repair or review queue
  delays assumed. Report availability and sharing across layouts dominate.
- 05:49:55 second pytest shell exited on SIGTERM after four cases. No
  assertion failures. 05:50:18 the cgroup showed zero OOM events or kills.
  The signal's source is unknown. Retrying in smaller invocations with the
  original partition and seed parameters, two concurrent processes at most.
  05:50:40 all 20 non-partition tests passed. Started the first four
  partitions at 05:50:44 and 05:51:54.
- 05:52:04 branch coverage under the seed-zero capture in --check finished.
  The same 56,206 integration branches went from 21,974 to 22,277 covered
  (39.10% to 39.63%). 348 newly covered and 45 lost for a net gain of 303.
  Covered lines grew by 706. Linak grew from 384 to 442 of 932, Octo from
  213 to 290 of 670 and Sleeptracker from 65 to 230 of 386. Of the 45 lost
  branches, 42 are in these families. Keep meaningful rejection and fallback
  scenarios alongside successful sessions in a production rollout.
- 05:53:13 seed 0 parts 0 and 1 passed. 05:54:17 started its parts 2 and 3.
  05:54:19 seed 1 parts 0 and 1 passed. 05:54:23 started its parts 2 and 3.
- 05:54:42 verified the three model modules total 487 lines. The last
  family overlaps shared validation by 5 min 9 s (05:33:21–05:38:30).
  This is elapsed time on one agent. Individual checkpoint times include
  validation and the interrupted runs.
- 05:55:20 checked the final file and tracker again. 141,034 command rows,
  1,576 gaps. Full / One-way / Partial / Missing families are 3 / 137 / 55 / 1.
  Of 15 Full scenarios, 13 support streaming and two support finite moves
  only. Both endings ran through the same lease helper in all 15. Only
  three Linak command rows change on the second clock. Full here means
  recorded behavior, including the observed stale-PIN write. It does not
  certify firmware behavior or cover all fault cases proposed in the issue.
  No deployment, GitHub write, production code change or large-family phase.
- 05:56:35 seed 0 parts 2 and 3 passed. 05:56:42 seed 1 parts 2 and 3
  passed. All 28 focused checks passed across the split runs.
- 05:56:49 end of phase 4. Stopping the timed pilot here per budget.

## Second window

- 06:09:08 resumed the same local branch and environment for another 150 min
  solo. Budget ends at 08:39:08 UTC. Starting from the validated 33,811,775
  byte fixture, 288.447 s for --check and 1.998 s for --list. No new setup.
- 06:09:24 began the large-family test with MLILY 1.0.3. Its 322 scenarios
  represent 161 selectable faceplates on two different BLE transports.
- 06:09:50 verified com.richmat.mily 1.0.3 (4), 2026-12-01, and the Dec 5
  addendum by SHA-256. The 2026-10-13 directory had a search log only. The
  December audit is PARTIAL with ordinary P1/P2 accepted. At 06:10:00 the
  reproducer passed 507 vectors and 19,162 layout-to-command references.
  The reports cover two ordinary encodings, dynamic gesture overrides, the
  settings exchange, release timing, timers, mode, alarm ACKs and gates.
  Physical accessories and reply latency are synthetic. There is no motor
  readback in these routes. No app artifacts were opened.
- 06:10:28–06:10:56 replayed 322 cases to classify the original 5,623 errors.
  5,491 ServiceValidationErrors and 132 missing save slots. Existing
  aliases all succeed. The 14 declared gaps are nine P2-only controls on
  GVRM W1 and five P1-only selectors on BTRM and FNRM N1. Another GVRM
  control, preset_lounge, is also P2-only. All are intended rejections.
- 06:11:25 checked individual gesture bindings. D6RM has only Motor 3.
  DYRM has two status-2 (one-shot) opposed buttons and no held control.
  Use its first button in two interrupted finite probes. It must not be
  classified as renewable based on a family execution flag.
- 06:12:08 independently checked ordinary opcodes by faceplate and route.
  32,624 expanded non-release writes match frozen widget bindings and 20
  direct timers match the documented helper. Two P2 memory saves on A3RM
  diverge. The XML has old-long 43/45, but the report explicitly says that
  field is never loaded. Its executable binding vectors P2-layout-042/050
  use 2b/2c. The integration and its tests use 43/45. Count as one app
  parity defect affecting two commands. Preserve the observed bytes. The
  actual hardware response to either sequence has not been established.
- 06:14:12 shared lease selection handles a numbered cover. The same model
  handles both transports, including alarm pairing and accessory state.
  Added LED RGB and aroma writes on the two Y6RM routes. At 06:14:26
  nine trial cases replayed (8.412 s). One extra, nonexistent ID was
  silently ignored by --only. A filtered check must reject unknown IDs.
  06:14:38 started both-clock capture of the entire family.
- 06:15:30 964 tests passed covering the model and MLILY Classic. Type and
  lint clean (the CI pin is uvx ruff@0.15.16). Family capture 64.378 s.
  06:15:43 322/322 Full. One 134-line model. No layout-specific reply map.
  776 -> 1,552 notifications, 761 state publications, 640 stream and four
  finite lease endings. 66 alarms differ at instant 1. All original 17,792
  commands preserve their statuses and writes, including 5,623 explicit
  rejections (4,490 missing buttons, 986 missing recalls, 132 missing saves,
  10 P2-only controls on P1 and five P1 selectors on P2).
- 06:15:59 full check started, 36,190,373 bytes (2,419,694 gzip). 06:16:09
  the new traffic also fits the frozen binding inventory, with the same
  two exceptions. 40,337 matched ordinary non-release writes. Started
  snapshot tests at 06:16:13. 06:16:44 standalone CLI replay passed all
  322 in 61.338 s. Model, harness changes and tests +208/-13.

### Next family research during MLILY validation

- 06:16:28 began ORE Ultramatic, because the family includes both Leva Sleep
  and Ultramatic. All 24 collisions in the catalog belong to its six P2
  scenarios. The separately named leva module is a different family.
  06:16:38 verified com.ore.LevaSleep 1.0.2 (3) 2026-11-26 and
  com.ore.ultramatic 1.0.5 (9) 2026-11-17 SHA-256 manifests.
- 06:16:52 both frozen reproducers passed, 89 and 91 vectors. The two reports
  supply the wire layouts, gestures, alarm builders, parsed fields, signed
  bytes, notification fragments and timer differences. The Ultramatic
  parser repair notes a pending recheck. Actual peripheral reply timing,
  initial state and whether a specific receiver sends these examples remain
  unverified. There are no app position reports or authentication exchanges.
- 06:18:54 classified 54 explicit ORE rejections. P1 has on/off, a clock
  tied to its alarm and no TV or anti-snore. P2 has toggle-only lighting,
  no discrete massage off and no save. Only the Leva P2 route recalls
  memories 1 and 2. The unsupported P1 preset methods raise KeyError when
  called directly. They are absent from that route's advertised controls.
- 06:19:13 the original test helper releases both ORE layouts at 1,107 ms
  when asked for a 2,000 ms lease. The scheduler normally sets a live
  hold_deadline that the helper leaves empty. Use these routes for renewal.

### MLILY validation

- 06:19:26 a snapshot partition failed. At 06:20:01 recapturing all 15 prior
  pilot cases isolated cosyworld:1:notify. An unqualified cover fallback
  chose a finite TV-lift tap, which ended at 707 ms, over its named hold.
  06:20:17 fixed the shared selector to prefer a named hold before falling
  back to a non-back cover. The canonical fixture remains unchanged.
- 06:20:32 all 15 earlier cases plus the four special MLILY routes match
  byte for byte. First check replayed 2,472/2,472 with only the expected
  stale TV-lift capture from before the selector change. Restarted the
  full check at 06:21:11. The other 25 snapshot/ tracker checks passed.
  06:22:16 two related contract tests passed. Reran both seed partitions
  with the affected route, both passed at 06:24:44.

### ORE experiments in scratch while validation ran

- 06:23:48 first ORE experiment recovered the 24 overwritten command calls.
  Its 14 scenarios replayed, but all stayed One-way. A 20+3 byte notification
  queued at subscribe ran during a later unsupported head_up, giving the
  snapshot an extra failed probe. Store a settle_notifications step after
  subscription. Expire and STOP after a renewal, live deadline 1,250 ms,
  renew at +750 ms, new deadline 2,000 ms. STOP still interrupts at 1,375 ms.
- 06:24:50 second prototype captured all 14 as Full, 4.671 s capture,
  3.937 s replay. Alarm enable and disable added for each, plus 24 distinct
  occurrences and 28 lease endings. 54 intended rejections, zero gaps.
  06:25:28 independently compared frame construction across both clocks
  and parser output against both frozen reproducers. All 7,912 expanded
  control frames, 84 queries, 56 alarm writes, 36 clock writes and 216
  parsed state fields matched. Frame comparison checks encoding for the
  observed key, not an exhaustive test of action-to-key assignment.

### MLILY checkpoint

- 06:26:54 full check passed 2,472/2,472, 342.844 s wall, 970.427 s CPU.
  Both hash seeds, original fixture checks and both affected partitions now
  pass. MLILY research started 06:09:24 and overlapped ORE starting 06:16:28.
  Source and tests +212/-13. 06:29:05 local checkpoint. No production change.

### ORE validation

- 06:29:07 applied the isolated ORE experiment. 06:29:12–19 captured
  (4.126 s) and replayed (2.811 s), byte-identical to the scratch trial.
  Repeated the independent check. 06:29:37 lint passed and 06:29:43 whole
  project type check passed. 06:29:40 began --check. Tracker reports
  5 Full, 136 One-way, 54 Partial, 1 Missing. 36,340,158 bytes, 141,762 rows.
- 06:30:08 428 ORE, Leva, model and hold tests passed. Updated the survey
  for suffixed rows. 06:30:02 current catalog counted 7,836 labels,
  140,261 visible non-lease, non-reconnect, non-input rows. It still
  identifies all 24 duplicate names. 06:31:25 sorted-key file-only replay
  passed all 336 MLILY and ORE sessions in 65.884 s with plan, scenarios,
  GATT file, startup defaults and fake device constructors disabled.
- 06:32:34 the two-worker snapshot test launch had received SIGTERM with
  no assertion. Restarted in isolated partitions at 06:32:50.
  06:33:01 the other 20 checks passed.

### HJBed research during ORE validation

- 06:29:51 opened com.richmat.hjbed 2.1.2 (21200). Its original PARTIAL
  report has no final protocol rows. 06:30:38 followed that same package's
  independent acceptance audit sol-round003 to work/report-repair-sol-002.
  Verified the audit's exact REPORT.SHA256 digest (88ce24ae…d3f0) and all
  601 frozen files at 06:30:50. No APK or decompiler work. SleepIQ 5.4.11
  is available too, with a COMPLETE static report.
- 06:30:55 HJBed discovery requires properties.write before it may choose a
  matching write characteristic. A second bit chooses response mode.
  The WWR-only scenario does advertise notify, but no eligible writer.
  Its refusal is justified. The report supplies W1/GATT selection, frames,
  ExitLimit, the two clock writes, all three menu probes and literal
  replies, light and motor parser formats. Motion rate and initial angles
  are simulated. No assumption of actual BJRN sensor hardware.
- 06:32:50–58 3/3 replayed in scratch. Two positive sessions now Full.
  The negative had exactly one ValueError at connect and 73 subsequent
  ConnectionErrors, plus two inappropriate lease attempts. Preserve all 77
  existing calls and check the exact refusal with zero traffic. A rejected
  link has no eligible control to lease. Do not count arbitrary exceptions.

### ORE checkpoint and overlapping work

- 06:34:25 HJBed preserved every prior outcome on both clocks, no
  unexplained errors. 06:35:35 ORE global check passed 2,472/2,472,
  355.451 s wall and 965.655 s CPU, gzip 2,429,131 bytes. All 14 Full.
- 06:35:39 began Sleep Number evidence review. One family, two sessions
  with independent formats, Auth UUID plus BamKey blobs vs bound MCR UART.
- 06:36:23 HJBed now uses W1 and its actual notification characteristic
  instead of 0000ffff (the first element in a pool with every property).
  Only two subscriptions changed among 231 existing rows. Trial tracker
  3 Full. The report reproducer agrees on all 1,536 incoming notifications,
  16 clock frames and encoding of 2,052 ordinary keys over both instants.
  Only the emulation determines the chosen starting state and cadence.
- 06:38:38 first Fuzion trial in scratch. Real session began but an
  unmodelled optional config request was swallowed, preventing replay.
  06:39:16 with complete replies replay succeeded. Need to address two
  capability probes and lease expiry/STOP for a finite-only controller.
- 06:39:14 both seeds and all eight pytest capture partitions passed.
  06:39:20 ORE checkpoint, source/tests +226/-26 including 110 model lines.
  All 768 previous calls retained, 54 intended rejections. No confirmed
  integration bug. The harness dropped repeated labels, queued menu state
  during a later unrelated probe and failed to renew the live lease.

### HJBed checkpoint

- 06:39:34 applied the trial. Lint + whole-project types passed. 06:39:44–51
  capture 3.814 s and replay 3.073 s, tracker 3/3 Full. 37,292,978 bytes,
  gzip 2,467,208. New totals 141,766 commands, 1,504 gaps, 6 Full families.
  All 74 errors were intended, zero new integration defects. Two corrected
  notification UUIDs, four new lease probes, 768 notifications, 10,822
  publications. Fast-changing motor feedback is expensive in raw JSON.
- 06:40:24 379 HJBed, Richmat hold and model tests passed, 3/3 replay
  with the plan disabled. 06:39:54–06:45:04 global check 2,472/2,472,
  310.481 s wall and 918.760 s CPU. 06:45:55 confirmed 29 snapshot,
  tracker and contract checks passed. Source/tests and layout +199/-25,
  95 model lines. 06:46:00 local checkpoint.

### Sleep Number experiments during HJBed validation

- 06:40:08 the two controllers have finite moves. Test interruption with a
  delayed response. MCR needs an actual side-specific cover and enough
  time for two checks before the motor write. First attempt only interrupted
  preflight, despite a green lease helper. Move to 625 and 475 ms.
- 06:42:17 checked read-only hardware evidence in #939 for MCR response
  node, ACK bit, assigned client suffix and split bind. The frozen
  com.selectcomfort.SleepIQ 5.4.11 (1787576046) report, verified against
  REPORT.SHA256, supplied both GATT tables, Auth gate, notification/read
  transport, binding fields, blob and checksum algorithms, command tables,
  enum domains, parser fields and capability formats. Simulated values and
  delays. Zero destination for the unbound reply is a tested assumption.
- 06:43:32 both variants replay. 06:44:44 after adding clock-driven travel
  and delaying interruptions until motion, both Full in scratch. 50 new
  rows after discovery plus four finite cancellation probes. The only two
  errors are for absent standalone foot warmers on heat/cool hardware.

### Sleep Number validation

- HJBed checkpoint actual Git timestamp 06:46:10. At 06:46:40 the final
  Sleep Number scratch version released each response at its scheduled
  virtual time and split MCR at 100/120 ms, with no shared harness delay.
  06:46:55–47:00 canonical trial captured in 2.925 s and replayed in
  2.471 s. Tracker 7 Full families (356 scenarios), 136 One-way, 53 Partial,
  0 Missing. 27 individual sessions still Missing. 37,726,263 bytes and
  141,820 commands, 1,462 gaps. Two finite interruptions per route,
  four total. 97 read values, 922 notifications, 504 position publications,
  4,900 other state updates. One changed clock command, Fuzion SYTS.
- 06:47:03 began global check. Lint and type checks passed. 06:47:32
  359 focused tests passed. 06:47:53 both instants compared against
  reproduce_wire_formats.py and reproduce_parsers.py. 180 P1 command
  envelopes, 188 returned blobs, 826 paired MCR exchanges including fragment
  assembly, and 1,000 time-correlated MCR positions agree. This checks
  encodings and parsers, not every action-to-setting assignment.
  06:48:05 both sorted JSON sessions replayed with capture sources disabled.
- 79 of the previous 81 error/timeout outcomes (including aliases) now
  succeed. The other two are explicit, undeclared foot-warming probes.
  Three more rows now write instead of returning without traffic, one still
  has no writes. No confirmed production bug. Source/tests incl layout
  +471/-5, 367 lines for both receivers and their shared motion model.

### Follow-up replay inputs during Sleep Number validation

- 06:48:06 the seed alone makes the output depend on Python-specific
  generator behavior. MCR has a 64-bit synthetic identifier (larger than
  JSON consumers with double-precision integers can safely represent).
  06:50:16 prototype replayed five sessions with draw order and hex values.
  06:50:59 21/21 sessions in candidate families replayed. Seven currently
  consume inputs, MCR 64-bit ID, six random fractions for Reverie PairLink
  and an index in each of five Stareep random-position scenarios.

### Sleep Number checkpoint

- 06:52:43 replayed 25/25 entropy trials including positive, refused and
  authenticated sessions. Only seven info rows changed. 06:53:06 full
  Sleep Number --check 2,472/2,472, 363.116 s wall, 999.732 s CPU.
  gzip 2,504,032 bytes. 06:53:14 counted the remaining 27 Missing cases
  in 12 Partial families. 06:53:30 selected Alya (442/1,462 gaps) for an
  extra calibration and verified all 9 files of the COMPLETE static
  com.okin.bedding.alya 1.0.2 (3) report. 06:53:33 mutating only the
  recorded 64-bit ID failed replay at connect write 1. Deletion failed
  the build on the missing random value. 06:53:59 29 snapshot, tracker and
  contract tests passed. Local Sleep Number checkpoint.

### Portable randomness and ordering

- 06:54:09 UTC local Sleep Number commit, +7,088/−96 including the log
  and snapshot, +471/−5 source/tests. 06:54:26 started the full entropy
  check. 06:54:31 pinned Ruff and whole-project ty passed. Seven info rows
  now carry exact random draws (MCR 64-bit value, six PairLink fractions
  and the draw indices in five Stareep cases). Hex preserves all bits.
  Capture also surfaces simulation errors swallowed by optional probes.
- 06:54:59 began fault design on an isolated copy while the validation ran.
  06:56:37 both forced-drop prototypes replayed. A two-worker pytest process
  exited with SIGTERM, so 06:56:42 restarted in bounded individual partitions.
  07:00:28 entropy --check 2,472/2,472 in 362.611 s, 1,017.408 s CPU.
- 07:00:54 the new in-process mutation test caught a difference absent
  from both standard seeds. 07:01:40 seeds 2, 3 and 19 reproduced it.
  MCR._publish iterates a set. 125 batches (500 rows) could arrive left
  first instead of right first. The values, time, input ordinal, axis order
  and remaining output were identical. This is a portability finding, no
  hardware defect established. 07:02:20 added position_pairs to the MCR
  case only, fixing side order for complete simultaneous pairs and retaining
  all four callbacks. No change to production. 07:03:27 all eight original
  partitions passed. 07:03:31 24 fast tests passed, Ruff and ty clean.
  07:03:55 repeated both partitions containing MCR after the order change,
  plus a full replay under hash seed 2.

### Link faults

- 07:03:47 first three-case round trip succeeded in isolation. A synthetic
  loss 50 ms into a real read interrupts each protocol after one write.
  Fuzion reaches its 7,135 ms deadline. MCR rejects the ended session after
  907 ms. Both rebuild with handles starting at 257, repeat authentication,
  then read positions successfully. The Fuzion session changes. MCR keeps
  its previously stored synthetic 64-bit client identity on the next link.
  07:03:56 added an unbonded negative case on the positive Fuzion layout.
  Exactly three immediate read errors, no control writes. The frozen SleepIQ
  report supports the Auth requirement and protocol session semantics.
  Loss timing, handle base and Bleak error text are synthetic test inputs.
  This exercises the controller boundary, with no OS bonding or reconnect
  scheduler simulation. Count those three fault outcomes as intended.

### Random input checkpoint

- 07:05:22 retested the affected partition under both seeds. 07:05:50
  all 24 fast checks passed in 9.14 s after using the same asyncio runner
  as capture for the MCR test. Ruff and ty passed. 07:05:52 independently
  verified the new reconnect tests fail on stale handles or a removed read.
  07:06:34 began a separate scratch split/join tool. 07:07:32 all 196
  families group the same way even when read in isolation.
- 07:07:42 --check 2,472/2,472 in 317.075 s wall, 923.667 s CPU.
  37,726,780 bytes (gzip 2,504,273), +517 raw. 32 focused tests passed.
  No new model lines, failure reclassifications or production changes.

- 07:08:03 random input checkpoint +248/−21 total, +190/−14 source
  and tests. 07:08:09 inserted seven rows and the new negative scenario.
  Total 2,473 scenarios, 141,827 commands, 37,751,103 bytes (gzip
  2,507,493). 07:08:49 replay with capture inputs disabled and JSON map
  keys sorted passed 3/3. 324 family and device tests passed. 07:09:17
  extra seed 2 passed 2,472/2,472 on the previous checkpoint in 323.633 s.
- 07:10:42 the first complete fault check was externally terminated (143)
  with no output. 07:11:05 restarted. The tracker caught a distinction
  between HJBed's refused selection (14 local default publications, zero
  traffic) and unbonded authentication (three rejected reads, no published
  state). Restricted the stricter publication rule to connect-only probes.
  07:11:14 all three Sleep Number and three HJBed cases Full. 07:12:08
  25/25 non-partition tests, Ruff and whole-project ty passed. The new
  reconnect guard catches the tampered identity before a comparison of
  bind writes. A second mutation changes both copies to test that comparison.

### Family file prototype, in parallel with fault validation

- 07:08:46 split and joined 196 self-contained files plus the scenario
  index. The first focused capture was missing the unrelated AR Connect
  test vectors in the scratch copy. This exposed a remaining dependency of
  capture on global scenario construction. Added the two test data links
  to that copy. No such dependency for replay of converted scenarios.
  07:09:17 second split 1.652 s, join 1.857 s, 38,143,346 bytes total.
  Export identical byte-for-byte. The full two-seed and replay checks on
  just the Sleep Number shard and one negative case took 3.816 and 3.641 s.
- 07:09:41–07:09:46 removed the master fixture from the scratch copy.
  Concurrent ORE and Sleep Number writers took 4.734 s together. Every
  digest including the index matched. Rejoined exactly. 07:11:23 changed
  only one occurrence of the saved identity. The focused check rejected
  both stale bytes and the resulting replay mismatch. Updating only Sleep
  Number restored all digests. 07:12:16 started extracting per-family capture
  choices. 07:14:13 standalone captures of six families from the new
  module registry matched their shards byte-for-byte.
- 07:14:37 began Alya model construction from the four builder tables and
  sixteen parser examples. The routes selecting the inbound parser do not
  always select the same outbound builder.

### Fault checkpoint

- 07:14:45 both hash seeds passed all eight partitions. The workers had
  loaded the pre-correction tracker and tamper test. Those two cases
  failed as expected in that run. 07:15:12 both passed on disk, in addition
  to the 25-test rerun. 07:16:22 first Alya trial, 13/13 replayed. Of 530
  previous errors, 176 remain. 78 depend on the simulated massage state.
- 07:16:58 full --check 2,473/2,473, 352.352 s wall / 984.639 s CPU.
  All 2,472 prior cases present. 7 Full families, 357 Full scenarios.
  +207/−24 source and tests including model +23/−3, 387 model lines in
  total for Sleep Number. No new production bugs identified in the faults.

### Module and shard checkpoint

- 07:17:18 link-fault commit +573/−30 including the log and snapshot.
  07:17:22 began full validation of family modules and split/assembly CLI.
  A module exposes build(Route) returning a Recipe or declines that route.
  It can add startup, actions, finite-tap probes, lease renewal or link loss.
  Multiple claims on one route fail. 07:17:36 ty, Ruff and 15 model and
  shard tests passed. The canonical file is retained. The 196 additional
  replay files are scratch only. A fresh split is needed for a changed
  scenario list or changed capture constants.
- 07:18:06 checked Alya commands.json availability. The DACHENG two-motor
  layout does not expose the clock despite sharing P3, which does on other
  routes. CB24 five uses P4 and side zero. 07:19:35 tried one button action
  per press, ignoring refreshes until release. Use minimum level one while
  on, separate power off and no unsolicited state at subscription. Only
  the requested massage and alarm reports and documented preset ACKs are
  generated. 07:20:00 13/13 replayed, no gaps. These physical choices are
  simulations, not claims about real firmware.
- 07:20:23 independent replay audit matched all 19,098 static writes, both
  bytes and layout availability, plus 48 clock and 48 alarm frames using
  two local civil instants and the report formulae. 07:20:43 changing only
  a received P4 alarm from 06:45 to 22:18 still replayed. The controller
  updates its public diagnostic record but publishes no state key for
  that time. Extra observation needed to pin this parser.
- 07:21:18 considered Reverie to exercise a family spanning several
  independently sourced apps and transports. 07:22:00 verified checksum
  lists for Mattress1st 1.3, Reverie Remote 1.2 and both the original 002
  and amended Nightstand 3.3.3.8 union-repair-005. The union supersedes the
  historical crypto and is source-complete with review status PARTIAL.
- 07:22:35 full --check 2,473/2,473, 313.373 s wall, 924.693 s CPU.
  07:22:38 final split/join 1.525/1.419 s. Exact SHA-256
  d7189bb166b7ffee11a7040dbce0cb08ed0e4a06795ec86d5bc70c8c8038558f.
  Sleep Number shard --check 3.528 s, one refused setup 3.195 s.
  No family outcome, wire or fixture change in this shared phase.
- 07:23:12 33 focused checks passed including the full capture under both
  seeds. +417/−94 source/tests. Factory and recipe declarations moved to
  their family modules, no new receiver behavior.

### Replay acceptance and diagnostic fields

- 07:23:18 module and shard checkpoint +455/−94 total. 07:23:26 began
  support for selected fields from public protocol_diagnostics right after
  the notify callback. Diagnostic samples have their own tag in the output
  stream, explicit names in connect, and exactly the same time/input ordinals
  as callbacks. No private fields or blanket state dumps. Added --require-full
  to reject an incomplete plan before invoking any legacy callable.
- 07:24:14 357 existing Full cases met the stronger requirements on both
  plans. 07:24:45 17 strict replay, registry, shard and device tests passed.
  07:25:01 the same changed P4 alarm now fails at diagnostic sample 54.
  664 observations in 13 Alya cases. Pinned all clocks and alarm bytes
  again. 07:25:59 refactored the model and compared identical samples.
  07:26:55 three focused Alya tests passed after restoring the project
  pytest config and tracker import path in the scratch copy.
- 07:26:13 started Reverie modeling. 07:29:42 replayed five prototype routes.
  The two Mattress1st cases and Reverie Remote need the real startup hook
  to establish a link. Nightstand position, massage and RGB/LED replies
  eliminated all seven gaps but the plain movement method returned before
  either lease deadline. The advertised capability alone misses an explicit
  hold API. 07:29:46 --check 2,473/2,473 in 324.422 s wall / 951.485 s CPU.
  07:30:26 33 focused checks passed. Ruff and ty green. +106/−13, no
  additional model lines, no changes in fixture or failure counts.

### Alya checkpoint

- 07:30:45 committed the replay gate (+130/−13 total). Began the isolated
  Alya shard update, 12.165 s, assembly 1.365 s. Only Alya changed.
  07:30:59 tracker 8 Full families / 370 scenarios, 1,020 gaps, 141,877
  commands, 38,027,454 bytes (2,543,257 gzip). Prior 37,751,103 bytes /
  324.422 s. 07:31:58 426 tests passed, strict family check 14.416 s,
  replay without the plan or fake bed 13/13. Ruff and ty passed.
- Alya had 530 errors. 432 fixed by simulating the reply path. 98 intended
  (39 unavailable on the selected route, 18 recall-only memory saves,
  18 intensity zero with a minimum of one, five unavailable clocks, 18
  absolute on/off requests without light state). Of 442 prior gaps, 424
  fixed and 18 explained. No integration defect proved. Frozen builder
  and receive tables supply the commands and fields. Travel, press state
  and initial levels are simulated. 242 model lines, 73 test lines.
- 07:32:52 Reverie scratch run replayed five routes with the true session
  hook and scanner data. A response-only Mattress1st route permits presets
  but declines direct movement. 07:33:41 Pairlink answered the frozen
  challenge but needs central add success as a separate event.
- 07:36:59 full --check 2,473/2,473 in 359.934 s wall / 1,007.819 s CPU.
  07:37:29 received the add event and answered time queries in a scratch
  run. The 7 ms write delay lets the plan issue 75 operations before join.
  One zero-delay event-loop yield does not wait out that exchange.
  07:37:42 all 33 focused tests passed including both hash seeds.

### Startup actions and timed holds

- 07:30:59–07:38:09 Alya checkpoint +3,227/−1,384 total. Test and model
  changes +315/−0. 07:31:13–07:38:51 extracted session hooks and explicit
  proxy backend, scanner ID, connectability, RSSI and advertising data in
  scratch. Added a positive integer virtual wait to an ordered startup plan,
  a non-renewable timed hold probe, and a guard against skipping supported
  holds. No family exemption by name. 07:39:02 50 ms startup wait let
  Pairlink run all 75 previously premature commands. The new probe on the
  unsupported Mattress1st link returned the bounded-release error.
- 07:39:30 applied session helpers apart from the model. Included recipe
  calls in the survey and restored startup from saved hooks. 07:39:35
  started full validation without changes to the fixture. Survey 18.811 s,
  7,888 names including three new recipe names, 140,336 stored rows excluding
  probe boundaries, leases and fault rows. 07:40:17 six focused tests
  passed including a 7 ms callback within a 20 ms wait, ESPHome scan data
  and invalid waits. Fixed a type narrowing in the scanner closure. Ruff
  and whole-project ty passed.
- 07:41:07 encrypted dashboard replies gave 270 input events and 397
  publications in the first working Pairlink trial. 07:42:03 added a
  complete 14-field query and two decrements from known positive levels.
  Both failed. The simulated A7 reply used UI levels instead of the raw
  command scale. The report describes the strength formula and names the
  selector, but does not prove the physical echo behavior. Reused the raw
  wire strength in those simulated replies. 07:42:35 all six routes
  replayed. Observed published levels 0 through 10, followed by 10 and 9.
  This is why positive probes must supplement intended edge failures.
- 07:43:35 hardened the distinction between the two remotes' 16-bit
  nightlight writes and Nightstand XOR frames. Same result on all routes.
  07:44:29 three family tests passed in isolation, including replacing the
  add-success with a failure on replay. 07:45:00 the frozen union's
  proofs/native_model.py accepted and re-encoded all 175 outgoing and
  283 incoming encrypted frames and gave the exact expected login reply.
  The remotes used 283 literal vector matches and 46 more value-builder
  matches. 07:45:16 selected King Koil to exercise a bespoke closure.
  07:45:44 verified all 38 hashes in the COMPLETE King Koil 1.16.12 (28)
  report. Checked the two Stareep reports as alternatives. Both PARTIAL.
- 07:45:41 full --check 2,473/2,473, 365.511 s wall / 1,022.745 s CPU.
  Previous check 359.934 s. Same 38,027,454 bytes and outcomes, +136/−49
  in shared code and tests. No new model lines or integration bugs here.
- 07:46:16 33 focused tests passed on both hash seeds.

### Reverie checkpoint

- 07:46:22 shared commit +178/−49. Began the Reverie shard check.
  Only that family changed after assembly, 38,206,810 bytes / 2,567,924
  gzip, 141,962 commands, 1,010 gaps. Previous 38,027,454 / 365.511 s.
  Nine Full families / 376 scenarios. Six Reverie routes in five bed types.
  The two remotes use the same outbound shape without usable position
  responses. Nightstand P1 uses per-axis characteristics, P2 uses nine-byte
  status and P4 uses a central join and encrypted dashboard. 383 model lines.
- Replaced the Pairlink scenario's unspecified model by R510L. The old case
  neither picked a supported dashboard nor completed join. No live peer was
  contacted. Only the fixed, central, successful-add path is modeled. The
  variable-key, peripheral and paired STK modes are outside this six-case
  sample. Simulated rates, start state, A7 strength echo and first-change
  masks are assumptions. Fixed synthetic login, status and alarm formats
  come from the reports. No new integration bug proved.
- 35 of 38 earlier errors restored (seven light settings and 28 Pairlink).
  Three pre-existing and four new intended failures. Four Pairlink saves
  on a recall-only model, two relative decrements from zero after off, one
  explicit bounded-release rejection on a response-only Mattress1st link.
  Three renewable leases. Two non-renewable timed holds release at 10,007 ms
  despite the 2,000 ms cancellation signal, but respond to task STOP at
  1,375 ms. Pin as a probe, not evidence of advertised lease support.
  07:47:33 967 related tests passed. Whole-project ty and Ruff passed.
  07:47:38 strict shard --check 4.172 s, 6/6 replayed.
- 07:47:48 chose ordered subcalls with a shared command budget and
  completion-time diagnostics. 07:48:30 began King Koil AT device.
  07:49:13 first scratch replay 1/1. 07:49:47 measured three attempted
  calls in the inactive-mode probe. The third fails after six valid
  writes. Positive two-zone mode writes alternate 50 ms apart.
  07:50:37 independently replayed with subcall boundaries at 0, 307 and
  614 ms and foreground-operation counts 0, 3 and 6.
- 07:50:45 deliberately shuffled JSON key order by sorting and disabled
  the plan, description builder, scenario definitions, layouts, startup
  registry, capture client and models. 376/376 replays, 97.666 s.
  An unlock response mutation on Octo still fails correctly.
  07:51:33 all three King Koil tests passed in isolation. 07:52:08 matched
  389 physical writes on each clock, 362 frozen literals plus 24 dynamic
  alarm and three local-clock values per run.
- 07:52:29 full --check 2,473/2,473 in 361.142 s wall / 1,026.192 s CPU.
  Shard capture 3.034 s, assembly 1.457 s. New family code/test +462/−0.
- 07:53:06 all 33 snapshot and capability checks passed.

### King Koil checkpoint

- 07:53:13 Reverie +3,245/−629 total. Applied the ordered call sequence
  and post-command observation used by SUTA King Koil together with that
  family. Corrected a scratch-only import sorting difference. 07:53:19
  capture 7.213 s, assembly 2.283 s. 38,254,690 bytes (2,572,560 gzip),
  141,968 rows, 1,010 gaps. Previous 38,206,810 / 361.142 s. Ten Full
  families / 377 scenarios. Model 128 lines. 07:53:44 520 focused tests,
  Ruff and ty passed, strict --check 1/1 in 2.668 s.
- com.suta.king_koil 1.16.12 P1 and CONTINUATION.md supply all command
  families, CRLF/version fragments, grouped GA records, timing examples,
  entry requirements and local-day handling. Firmware persistence is a
  choice. Keep DA as the app's edit confirmation without inferring deletion.
  Three alarm operations and two one-shot/weekly calls produce distinct
  committed state on Friday versus Thursday. Four prior errors intended
  (head vs back, lights absent). Added one intended rejection after
  deactivating both massage zones. No product defect.
- 07:52:32–07:55:14 surveyed Stareep. The two December 5 addenda to
  com.dreame.yuexsleep 1.1.0 and audit-corrected FI/MI evidence for
  com.dreames.yuexsleep 1.0.6 supply frame formulas, literal vectors,
  encrypted examples, commands and several receive fields. Both PARTIAL.
  Started modeling after adding separate power and temperature calls.
  07:56:15 nine scratch captures replayed, no lost commands or published
  keys. 07:57:54 positive timer/frequency probes exposed an old cache gate.
  The harness only stored updates for v1.0.6. Identical FI21 actions
  published active state on both apps but the 1.1.0 route never saw it.
  07:58:47 all nine replayed with the cache on. An active-zone probe now
  includes ten GATT actions instead of four. 07:59:12 began a broader
  feedback experiment with position and single-key caches for all 386 cases.
- 07:58:56 full --check 2,473/2,473 in 326.451 s wall / 959.470 s CPU.
  Code and tests +266/−16 with the reusable ordered-call support.
- 07:59:28 33 snapshot, tracker and capability tests passed.
- 08:00:20 Stareep FI and MI frozen literals, corruption, release and
  feedback tests passed. 08:00:34 refreshed the family independently and
  joined it, identical to the trial. 38,396,658 bytes (2,592,470 gzip),
  141,990 rows, 11 Full families, 386 Full scenarios, 1,010 gaps.
  Prior 38,254,690 / 326.451 s. 08:01:01 165 focused tests. 08:01:48
  Ruff, ty and 9/9 strict family checks passed (4.763 s). 233 model lines.
  All 60 pre-existing rejected commands are intended capability boundaries.
  No new product bug. Eight routes exercise expiry and STOP. MI70 only
  controls temperature, so no motor lease. The app evidence supplies framing,
  examples, release rules, timing and parts of the status layouts. Firmware
  initial state, echo policy and fragment boundaries are test choices.
- 08:01:08 the initial broad cache trial found no further output changes
  on 386 scenarios. 08:03:04–08:04:55 ran a second capture with the cache
  policy in setup, no output differences after expanding UUID aliases.
  08:04:01 a first standalone standard-library reader decoded both instants
  of all 386 planned cases in 1.161 s, 202,444 operations, 15,353 device
  events and 88,739 publications. It reported 2,087 unplanned cases.
- 08:07:26 Stareep full --check 2,473/2,473 in 406.047 s wall / 1,128.251 s
  CPU. Code and tests +330/−69. 08:07:47 33 snapshot and related tests
  passed. The host was under load. The final timings include a separate run.

### Stareep checkpoint and shared feedback

- 08:07:56 Stareep +3,019/−1,920 including fixture and notes. 08:07:59
  applied the same recorded feedback policy to every modeled case. Expanded
  aliases first and checked serialized JSON equality of all data except the
  one setup-field replacement. No command, state, event, gap or time change,
  no additional model lines, no product issue. The new fixture is 38,396,667
  bytes (+9) or 2,591,604 gzip. 08:08:14 15 tests passed, including single
  and batched state readback and position readback. 08:08:16 Ruff and ty
  clean. The old cache selection remains for the unconverted scenarios.
- 08:08:47 eight mutations were accepted by replay in scratch. In each of
  Alya, Stareep, Sleep Number and Linak, a published boolean and a write
  response flag compared equal to a JSON number. A climate power argument
  changed a write but did not report the type error. 08:09:44 the standalone
  reader rechecked every planned timeline with type, timing, read response
  and disconnect checks in 1.254 s.
- 08:10:32 the first two-worker snapshot test process had exited on SIGTERM
  after two cases without an assertion failure. Restarted at 08:10:38.
  08:10:55 the revised reader and comparison rejected all eight mutations
  and reported the malformed power argument. 08:11:49 31 tests passed on
  an isolated copy including adversarial timeline cases.
- 08:11:57–08:12:01 split the complete export into 196 snapshots plus an
  index (38,789,070 bytes total) and joined them again in 1.697 + 1.580 s.
  The two SHA-256 hashes were equal. 08:12:03 --list 2,473 in 2.238 s.
  08:12:16 independent controller replay of the 386 sorted-key planned
  scenarios passed in 98.993 s. Blocked plan generation, scenario definitions,
  models, capture clients, layouts, startup defaults and lease selection.
  Flipping only the Octo unlock response removed a background stream.
  08:12:24 started timing an isolated strict check of the largest family.
- 08:13:18 Git pack experiment. Read only the fixture blob IDs, one
  thread, compression level 6, no reuse of old deltas or compressed data,
  window 28 and depth 24. Schema 3 alone 737,952 bytes, current 2,612,753,
  endpoints together 3,097,503, all 18 distinct blobs 3,310,313, for
  628,692,298 raw bytes across history. This is a local illustration of
  delta compression. Server repacks and fetches have their own settings.
- 08:13:38 checked scope. Primary clock has 23,701 converted rows with
  7,675 inputs and 44,365 publications, including 863 diagnostic samples.
  363 streaming and 11 latched scenarios have both lease endings. 14
  renew, six finite taps and two non-renewable timed holds exercise both
  cancellations. Four cases lack a usable hold (HJBed and Sleep Number
  refusals, Mattress1st response-only and Stareep MI70 climate only).
  147 command deltas span 99 scenarios. Plan and step overhead averages
  77.91 bytes on 22,937 non-lease rows. Extending that mean to the remaining
  118,289 rows costs another 9.22 MB just for those fields, before traffic,
  publications, leases and clocks.
- 08:13:43 MLILY's isolated strict check 322/322 in 78.351 s (225.348 s
  CPU) under load. The trial used the preliminary standard-library reader.
  08:14:14 feedback --check 2,473/2,473 in 374.961 s wall / 1,083.149 s CPU,
  previously 406.047 s. Code and tests +35/−3. The job cgroup reported
  zero OOM kills. Cause of earlier SIGTERM unknown.
- 08:15:17 compared all modeled families to the original schema 3 file.
  All 22,592 prior row IDs remain. 1,109 added. 6,537 old exceptions,
  timeouts and failed aliases include ten failed aliases. 595 now succeed,
  5,942 still fail as intended and eight new rejections are intentional.
  Separately identified two app/controller discrepancies on successful
  writes. Of the remaining 185 families, 44 have just one scenario and
  41 have at least ten. Median remaining family sizes by original class
  are 4 One-way and 7 Partial. Neither Missing family remains.
- 08:16:55 all 33 feedback checks passed on the repeat, including every
  snapshot test under both hash seeds. The model-level and full replay
  results stand. Beginning final validation of the separate timeline reader.

### Portable timeline reader and typed comparison

- 08:02:30 format scan (overlaps Stareep and feedback). No stored integers
  outside the exact 53-bit range. Reconnect ordinals and stored hexadecimal
  draws survive JSON loading. 08:04:00 first standalone reader. After the
  malformed-input trials, 08:17:01 applied the reader to
  the branch, +358/−27 source/tests. No receiver code or fixture changes.
  `--replay` validates both timelines for every complete plan. Comparisons
  distinguish the serialized boolean, integer and string forms. The reader
  accepts a family file by itself under `python -I -S`. Aggregates require
  an explicit `--planned-only` to pass with incomplete plans.
- 08:17:01 reran the survey in 17.179 s. With new capabilities, 7,903 labels
  (2,375 plain method, 5,220 entity, 236 STOP/timed, 30 typed, 26 custom,
  11 added recipe, 2 mixed, 3 lifecycle). The 24 collisions are distinct
  rows now. The 7,787-name survey above is the measurement on the original
  input. 08:17:06 lint and type checks, 08:17:23 40 family, replay and
  storage tests passed.
- 08:18:00 counted the remaining risks using recorded reads and subscriptions.
  84 families have a read or subscription but no incoming event, including
  61 One-way. 21 have no such operation at all. 80 already receive input.
  92 of 134 One-way still contain at least one error or timeout, including
  unadvertised probes. The remaining 26 cases with no success are spread
  across 11 Partial families. Keeson alone spans 32 bed types and 60
  variant values. A family count is a rough planning unit.
- 08:19:09 tried opaque IDs on 11 cases with capture sources blocked,
  renaming ordinary scenario and command IDs and preserving references.
  Retained reserved lifecycle and lease IDs and the named timing exceptions.
  After correcting a reference to a reserved ID in the trial, 08:19:31
  eight diverged. The action ran correctly but replay guessed compression
  from a cover's label, despite the file's explicit alias. 08:20:03 tried
  using that reference instead, only if the separately executed results
  matched. 08:20:06 11 contract tests passed, including changing open to
  close on the renamed alias without changing its target.
- 08:21:53 all 386 planned cases replayed with opaque IDs in 106.209 s
  on the revised scratch copy, zero divergences. The same test blocks
  catalog, GATT file, models and plan generation. Keep the alias correction
  as a separate checkpoint so the original and revised behavior can be tested.
- 08:22:47 full timeline-reader --check passed, 2,473/2,473 in 345.808 s
  wall / 982.372 s CPU versus 374.961 s previously. Fixture remains
  38,396,667 bytes. No change to any simulated device or outcome. The
  eight type-confusion cases were comparison defects in the harness.
- 08:23:20 all 33 snapshot, tracker and related tests passed on the reader.

### Aliases and closing measurements

- 08:23:25 reader committed (+401/−27). Applied the separate alias change
  (+34/−10 source/tests). A real call must still agree with its earlier
  target's result. No new model lines, product defects, outcome or fixture
  changes. Launched the coverage run on the revised script with the same
  configuration as the two previous runs. 08:23:31 Ruff and the whole
  project type check passed. 08:23:49 41 additional tests passed.
- 08:24:45 counted the whole primary clock, 21,912 device inputs and 239,375
  publications. UTC Friday 2026-01-02 03:04:05 becomes a separate run at
  UTC Wednesday 2026-07-15 20:34:56, which is Thursday at 02:19:56 in
  Asia/Kathmandu (UTC+05:45). Local midnight rollover is intentional.
- 08:25:18 audited the 11 family commits apart from their shared follow-ups.
  All changed the main fixture, nine touched the central script, seven
  edited the call encoder, five needed shared GATT layouts and seven edited
  the combined model-test file. After adding the module and family file
  split, Alya and Reverie changed only their own model and tests apart
  from the export and notes. King Koil and Stareep needed new call shapes.
  Give a single owner the script, encoder and new shared capabilities.
  Split scenario creation and GATT inputs too. The optional shard commands
  here already isolate existing routes, but the canonical export and the
  original roster are still shared in this prototype.
- 08:25:46 started the opaque-ID test on the integrated copy with hash
  seed 19, which previously exposed MCR side ordering. 08:27:29–08:27:33
  checked both decoder modes with no site packages. All 386 planned cases
  decoded in 0.782 s. A mixed export failed by default as required. The
  three Sleep Number cases decoded alone in 0.050 s. The final family
  export reassembled byte for byte, tracker 11 Full / 134 One-way /
  51 Partial / 0 Missing. 08:27:35 all 386 opaque cases also passed
  controller replay under seed 19 in 109.275 s.
- 08:30:15 instrumented --check passed both seeds and 2,473/2,473 replay
  in 409.518 s wall / 1,061.531 s CPU. Prior uninstrumented check 345.808 s.
  08:30:17 33 snapshot, tracker, capability and contract tests passed.
  08:30:28 coverage export complete. 08:30:32 started a separate normal
  --check with no other test or coverage process of this pilot running.
- 08:30:37 measured 23,123 of 56,206 branches (41.14%) under the same
  seed-zero coverage collection on beds, codec and profiles, up from
  21,974 (39.10%) on schema 3 and 22,277 (39.63%) at the first checkpoint.
  126,007 covered lines versus 123,465 at baseline. Net +1,149 branches,
  with 1,233 gained and 84 lost. This extension alone gained 885, lost
  39, net +846. Counts on modules with the family name only follow.
  Shared codecs outside that name count toward the global totals.

| Family | Before | After | Available | Newly hit | Lost |
|---|---:|---:|---:|---:|---:|
| alya | 111 | 177 | 242 | 67 | 1 |
| hjbed | 108 | 151 | 428 | 44 | 1 |
| linak | 384 | 442 | 932 | 61 | 3 |
| mlily_classic | 137 | 142 | 204 | 5 | 0 |
| octo | 213 | 290 | 670 | 103 | 26 |
| ore_ultramatic | 53 | 68 | 102 | 15 | 0 |
| reverie | 289 | 597 | 3286 | 333 | 25 |
| sleep_number | 130 | 470 | 1030 | 351 | 11 |
| sleeptracker | 65 | 230 | 386 | 178 | 13 |
| stareep | 294 | 306 | 458 | 13 | 1 |
| suta_king_koil | 17 | 27 | 60 | 10 | 0 |

- 08:30:46 reviewed the 84 lost branches. Examples include Octo's
  capability fallbacks and PIN-free routes, Reverie Pairlink's unsupported
  model checks, missing configuration or uninitialized sessions in Sleep
  Number, Sleeptracker's missing characteristics and generic product gates.
  Preserve meaningful negative selections alongside the improved sessions.
  A net increase alone would miss those cases. MLILY added only five
  directly named branches despite its 322 scenarios. Sleep Number and
  Reverie accounted for 684 of the extension's 885 new branches.
- 08:35:49 uninstrumented --check on the alias checkpoint passed both
  seeds and 2,473/2,473 replays. 317.926 s wall and 938.817 s CPU with
  no concurrent pytest, capture or coverage run from this pilot. Relative
  to schema 3, wall time changed by +24.683 s (+8.4%) and CPU by
  +73.1%. Relative to the end of the first window the wall difference
  was +29.479 s (+10.2%). The original and first-window runs overlapped
  focused tests. Other work on the shared machine varied. The file still
  has 2,087 hybrid scenarios. Three reproduce construction errors. The
  386 converted scenarios work with all capture sources disabled.
- All implementation and test changes are local to the pilot branch.
  The second window began at 06:09:08 with a budget through 08:39:08.
  Nothing was published. No production files were changed. The closing
  log commit changes documentation only, so this validation still applies.
- 08:36:08 the complete branch diff passed the whitespace check and every
  changed Python file passed Ruff. 08:36:20 checked ledger totals, commit
  order, byte count and both joins. Final focused passes cover 33 snapshot
  and related checks and 41 additional family and format checks. The full
  integration test suite was outside this pilot. No background runs remain.

## Pilot measurements by checkpoint

Times use UTC on December 13. A span runs from initial work or evidence
review to the local Git timestamp. The elapsed times overlap. While a
checkpoint validated, work continued on later experiments in scratch.
Alya includes a long gap between report verification at 06:53:30 and model
construction at 07:14:37. Commits are in validation order. For each row
the previous row supplies the baseline for bytes and check time.

All means `git diff --shortstat` including the log and JSON. Code and tests
include any layout edits but exclude this log and the canonical snapshot.
Model lines count receiver implementations at introduction.
The shared interface started at 23 lines. Later factory declarations moved
into the family modules. At the final checkpoint those modules contain
2,254 lines (including 158 in the Pairlink helper) plus 87 shared.
The final alias timing is the separate uninstrumented check.

| Checkpoint | Start UTC | End UTC | Span | All | Code and tests | Model lines | Bytes | Check (s) | Local commit |
|---|---|---|---:|---:|---:|---:|---:|---:|---|
| Baseline | 04:17:57 | 04:23:34 | 5:37 | +29/−0 | +0/−0 | 0 | 16,946,859 | 293.243 | `ceceafd6e` |
| Schema and replay | 04:23:35 | 04:48:44 | 25:09 | +365,467/−142,813 | +657/−299 | 0 | 32,108,458 | 285.856 | `f1be3f5e5` |
| Survey | 04:48:44 | 04:53:42 | 4:58 | +149/−0 | +116/−0 | 0 | 32,108,458 | 254.634 | `69238aaff` |
| Holds, startup, calls and clocks | 04:53:42 | 05:07:53 | 14:11 | +558/−91 | +514/−90 | 0 | 32,108,516 | 275.529 | `617875d76` |
| Linak | 05:07:53 | 05:18:01 | 10:08 | +17,131/−583 | +283/−68 | 146 | 33,028,836 | 274.555 | `098f5297a` |
| Octo | 05:18:01 | 05:32:49 | 14:48 | +3,220/−1,330 | +238/−45 | 141 | 33,188,388 | 313.015 | `4afd28822` |
| Background order | 05:32:49 | 05:38:29 | 5:40 | +97/−50 | +32/−1 | 0 | 33,189,532 | 285.431 | `c7ebd3ed3` |
| Sleeptracker | 05:33:21 | 05:56:49 | 23:28 | +6,645/−71 | +314/−21 | 200 | 33,811,775 | 288.447 | `699ade13c` |
| MLILY Classic | 06:09:24 | 06:29:07 | 19:43 | +20,931/−19,196 | +212/−13 | 134 | 36,190,373 | 342.844 | `245c12d7f` |
| ORE and Leva | 06:16:28 | 06:39:34 | 23:06 | +1,626/−908 | +226/−26 | 110 | 36,340,158 | 355.451 | `037cf063d` |
| HJBed | 06:29:51 | 06:46:10 | 16:19 | +12,050/−318 | +199/−25 | 95 | 37,292,978 | 310.481 | `6ac27ad35` |
| Sleep Number | 06:35:39 | 06:54:09 | 18:30 | +7,088/−96 | +471/−5 | 367 | 37,726,263 | 363.116 | `fe49a7975` |
| Random inputs, side order | 06:48:06 | 07:08:03 | 19:57 | +248/−21 | +190/−14 | 0 | 37,726,780 | 317.075 | `98b76ead5` |
| Sleep Number faults | 06:54:59 | 07:17:17 | 22:18 | +573/−30 | +207/−24 | +23/−3 | 37,751,103 | 352.352 | `26f623052` |
| Modules, shards, scoped checks | 07:06:34 | 07:23:18 | 16:44 | +455/−94 | +417/−94 | 0 | 37,751,103 | 313.373 | `59e9c9f21` |
| Full gate and diagnostics | 07:23:26 | 07:30:45 | 7:19 | +130/−13 | +106/−13 | 0 | 37,751,103 | 324.422 | `d3520a710` |
| Alya | 06:53:30 | 07:38:09 | 44:39 | +3,227/−1,384 | +315/−0 | 242 | 38,027,454 | 359.934 | `82f5a84d1` |
| Scan, startup wait, timed probes | 07:31:13 | 07:46:22 | 15:09 | +178/−49 | +136/−49 | 0 | 38,027,454 | 365.511 | `3d9b607ba` |
| Reverie | 07:21:18 | 07:53:13 | 31:55 | +3,245/−629 | +462/−0 | 383 | 38,206,810 | 361.142 | `ff2bad795` |
| SUTA King Koil | 07:45:16 | 07:59:44 | 14:28 | +675/−119 | +266/−16 | 128 | 38,254,690 | 326.451 | `ad42cf794` |
| Stareep | 07:52:32 | 08:07:56 | 15:24 | +3,019/−1,920 | +330/−69 | 233 | 38,396,658 | 406.047 | `0ba465ac0` |
| Feedback readback | 07:59:12 | 08:17:01 | 17:49 | +483/−389 | +35/−3 | 0 | 38,396,667 | 374.961 | `b3c78a5f7` |
| Timeline reader and type checks | 08:02:30 | 08:23:25 | 20:55 | +401/−27 | +358/−27 | 0 | 38,396,667 | 345.808 | `16ce9512c` |
| Alias replay | 08:19:09 | 08:31:02 | 11:53 | +100/−10 | +34/−10 | 0 | 38,396,667 | 317.926 | `af4759295` |

### Family evidence and outcome ledger

Counts compare effective outcomes on old row IDs, including aliased
failures. Fixed means the improved setup or simulated session gets past
the failure. Kept and added count intended failures. There are no unexplained
failed rows in these eleven families. Successful writes can still be wrong.
The dated notes above list the evidence revisions, verified vectors,
limitations and individual decisions. Physical timing and initial state
remain test inputs unless a source supplied them.

| Family | Prior rows | Fixed | Kept | Added | Independent evidence and main decision |
|---|---:|---:|---:|---:|---|
| Linak | 419 | 2 | 7 | 0 | Six app reports supply control and reference formats. Simulate travel on four feedback layouts. |
| Octo | 640 | 14 | 17 | 0 | Smart Control and Cosyworld supply P1, locks and capability data. The field guide supplies Star2. Preserve the unexpected PIN refresh. |
| Sleeptracker | 46 | 33 | 0 | 0 | Two Horizon 3.6.2 addenda supply session and status transactions. The guide fills motion and preset gaps. Exercise ActiveBreeze and reconnect after interruption. |
| MLILY Classic | 17,792 | 0 | 5,623 | 0 | Mily 1.0.3 and its addendum supply both ordinary transports and gesture bindings. On A3RM N1 the two save opcodes disagree with app vectors. |
| ORE Ultramatic | 768 | 0 | 54 | 0 | Ultramatic and Leva supply packet, fragments and alarm rules. Settle queued inputs and renew a live deadline. |
| HJBed | 231 | 0 | 74 | 0 | Accepted 2.1.2 audit repair supplies W1 selection and menu responses. Reject the layout without write permission. |
| Sleep Number | 85 | 79 | 2 | 3 | SleepIQ 5.4.11 and the hardware report supply two distinct formats. Simulate link loss, handle reassignment and refusal. |
| Alya | 1,329 | 432 | 98 | 0 | Alya 1.0.2 covers four protocols. Sample the public diagnostic alarm record where no state key is published. |
| Reverie | 456 | 35 | 3 | 4 | Mattress1st, Reverie Remote and the amended Nightstand report supply remote and encrypted exchanges. Use one successful central model and distinguish timed probes. |
| SUTA King Koil | 65 | 0 | 4 | 1 | King Koil 1.16.12 and continuation cover alarm fields and commands. Check state after deferred commit. |
| Stareep | 761 | 0 | 60 | 0 | Two partial Yuexsleep versions supply FI and MI formats. Simulate several status fields and fragmentation. MI70 has no motor control. |
| Total | 22,592 | 595 | 5,942 | 8 | All old IDs retained. 1,109 new rows. |

Two product findings remain. A pinless Octo route sends a stale saved
PIN at 25 seconds during a long hold. MLILY A3RM on P2 sends 43/45 hex for
memory saves where the effective app bindings use 2b/2c. The latter is an
app parity discrepancy. The physical response is unknown. Leave both
production paths unchanged on this branch.

### Sizing for a production rollout

The scope here starts at the schema 3 base. This is an agent-time planning
range using the same working style, usable app evidence and existing protocol
code. It includes ordinary independent review, integration and rework. New
APK research, live hardware work, production bug fixes and queue waits are
outside the estimate. It is a judgment range from a purposive sample.
MLILY accounts for 322 of the 386 converted scenarios.

| Work | Count | Central per unit | Bounds per unit | Central hours | Bounds in hours |
|---|---:|---:|---:|---:|---:|
| Shared foundation | 1 | 10 h | 8–14 h | 10 | 8–14 |
| One-way | 138 | 20 min | 12–35 min | 46 | 27.6–80.5 |
| Partial | 56 | 50 min | 25–90 min | 46.7 | 23.3–84 |
| Missing | 2 | 90 min | 45–180 min | 3 | 1.5–6 |
| Total | | | | 105.7 | 60.4–184.5 |

Shared work includes the schema and execution rules, replacing dynamic
closure inspection with typed construction, completing the remaining call
shapes, separating family-owned inputs from the shared harness, the validation
and assembly path, and negative tests for the file contract. Family work
includes checking the accepted report revision, independently exercising
its vectors, modeling observed inputs, binding each route, reviewing known
rejections, and testing an altered input. The allowance above the observed
family times covers missing receiver evidence, multiple transports and
review. An incomplete report can justify an explicit unresolved case.
Do not infer a missing protocol from a family name or copy an existing codec
into the simulated device.

Give the shared code, schema, roster, tracker and final assembly to one
owner. Each worker owns a family module, family tests and one snapshot file.
Shard the scenario definitions and GATT layouts before broad rollout. The
module owner can handle several faceplates with a shared state machine.
Separate incompatible transports within a family under one coordinating
owner. Escalate missing shared operations, ambiguous evidence or behavior
that disagrees with the app. Reassemble and run the full guard in batches.

The pilot covered four originally One-way families, five Partial and
both Missing across the two windows. Only 3 of the 31 initial no-success
scenarios belonged to the two Missing families. Prioritize remaining no-success
routes and high-gap families independently of tracker class. Goodvibe and
Bedgear combine many gaps with many routes. Model selection should be based
on accepted families per unit cost after review, preserving all previous
commands and catching changed inputs. One agent ran the first two windows.

## Shared foundation after the pilot

Continuation on December 13, UTC. The baseline is the last pilot checkpoint.
The timings overlap while preparing subsequent changes separately. This work
only touches the test harness, test data, local tracker generator and its readers.

### Family files and deterministic export

- 12:50:50 started the next phase. Rechecked the issue and branch, mapped
  37 tracked users of the old snapshot or layout paths.
- 12:54:38 the baseline list took 2.353 s. The check ran from 12:54:40 to
  12:59:57 in 316.942 s. All 2,473 replays matched, including the legacy
  cases still dependent on Python plans.
- 12:56:33 moved the authoritative golden files under
  `tests/fixtures/wire_snapshot/`. Keep the index with the harness owner.
  Existing aliases remain frozen. Each new UUID uses its full spelling.
  Index plus 196 files occupy 38,789,070 bytes. A standard-library join
  produced 38,396,667 bytes with the exact original SHA-256
  `81bd2b087295975fbbcc3701c88565c6c5e4222c8cbc928441bd470b4475bc40`.
- 12:57:06 reproduced the sparse-checkout tracker locally using isolated
  Python with no site packages. The directory and the export generated the
  same issue text. No issue or page updates were run.
- 13:01:04 a King Koil family refresh and strict check in scratch took 7.588
  and 7.518 s and left identical bytes. 13:01:46 the affected vector and
  storage tests passed (2,886). At 13:05:13 the complete two-seed snapshot
  test and related checks passed (33), in addition to 66 focused checks.
  No receiver changes, failure reclassification or integration bugs here.
- 13:07:06 the directory-based check passed all 2,473 scenarios in 419.475 s.
  It shared the host with the two-seed test and other workloads. The unchanged
  export is the comparability check. The difference in time is not an isolated
  estimate of storage overhead. Ruff, type and whitespace checks passed.

### Family-owned scenario and GATT data

- 12:57:23 audited the old builders. Six bed types select controllers in
  more than one family. Assign inputs by actual controller family. Of 584
  layouts, 31 serve multiple families and four are unused by the primary plan.
  Keep these 35 together under shared ownership. Give each family its own
  remaining layouts, setup, fixed responses and local cases.
- 13:03:01 compared 2,473 decoded setups with the old builders and all
  layouts, including service and reply order. No differences. Separate
  checks still require the supported bed types, selected variants and 1,105
  enumerated product and route IDs from the live tables.
- 13:07:24 installed the independent inputs (720,458 bytes, replacing a
  303,692-byte layout table and most of the scenario script). Family
  refreshes read only their own cases and shared layouts. They can add a
  case without changing the index. Losing a command or scenario fails.
- 13:14:02 both seeds and 2,473 replays passed in 321.308 s. Snapshot files
  and export unchanged at 38,789,070 and 38,396,667 bytes. The list took
  0.421 s, with the same set of IDs, now grouped by owner. The Linak
  family check passed all seven scenarios in 15.452 s.
- 13:15:31 snapshot, input, reader, route, hold and profile checks passed
  (2,215 tests with two workers). No change to simulated devices, errors
  or production behavior.

### Explicit command construction

- 13:00:02 began replacing callable introspection in a scratch copy.
  Both capture and replay now execute the method, typed argument, spec,
  timed action, overlap or service supplied in a command. Entity labels
  are display data. Alarm validation can supply a live record identity.
- 13:17:26 targeted tests passed, including nested tuple round trips,
  the two kinds of local time and the live alarm binding. At 13:19:34
  compared all 2,473 scenarios to the last pilot export. Exactly 18
  commands in ten scenarios gained multi-action boundaries. No other
  values changed. The 538 extra bytes bring the export to 38,397,205
  and all committed files to 38,789,608 bytes.
- 13:26:14 the revised survey took 14.742 s. Its post-pilot sample of
  140,421 stored rows has 7,903 names. Two alarm labels have mixed shapes
  and 12 plain labels have multiple signatures. Every plan entry now has
  explicit data. Persisting these for the remaining families is next.
- 13:26:27 both seeds and 2,473 replays passed in 314.601 s. At 13:26:52
  77 snapshot and related checks passed with two workers. No fake device
  changes, failures reclassified or production bugs found.

### Pairlink probe classification

- 13:40:12 the catalog-wide trial exposed three previously hidden
  unsupported probes on Reverie Pairlink. Already queued publications
  arrived while they ran. The new plan must preserve those boundaries.
  The intermediate tracker consequently dropped the family to Partial.
- 13:41:14 rechecked the checksum and P4 command ledger in the Nightstand
  3.3.3.8 union-repair-005 report. The fixed R510L dashboard has no neck
  axis, TV preset or generic massage toggle. Treat only these exact
  undeclared probes returning unsupported as intended. Keep a declared
  rejection and any timeout unexplained. No integration bug.
- 13:42:04 verified the next capture in isolation. Exactly three
  explanations changed and all six scenarios passed the strict check in
  4.147 s. The seven-line model adjustment and nine test lines can land
  before the harness begins reporting those probes. The existing fixture
  stays at 38,789,608 bytes. 13:46:00 three targeted model tests passed.
- 13:46:14 the previous harness plus this model also matched all six
  scenarios under both seeds and replay in 4.069 s.

### Complete recorded plans and two-clock capture

- 13:21:26 began moving startup choices into the family inputs. The 2,470
  controllers that build use 27 sequences, including 1,757 cases using
  discovery and subscription. Store the scanner, raw advertisement,
  initialization, transport roles and prior state where needed. The three
  rejected factory selections now run at both instants with no traffic.
- 13:25:51 started a trial capture. Of 1,010 previously listed gaps, 84
  appeared only as labels without corresponding commands. Keep those
  controls and attach the write or support expectation to the actual call.
  Record command prerequisites and a post-drain disconnect explicitly.
- 13:29:48 first sample replayed 64/66. Omitted unsupported commands had
  advanced a Langjue cooldown and triggered Sven state publications. The
  original-byte comparison also caught a bad mock of the Rize Aviada
  proxy. Five related lease tests failed. Give the simulated backend
  stable client, source and address fields. At 13:30:53 all 106 targeted
  checks passed. No change to the BLE integration.
- 13:33:17 all 66 startup and boundary samples matched their original
  traffic and replayed identically. 13:34:53 the standard-library reader
  caught secondary timestamps on invisible Resident probes. Resident had
  retained a sleep function bound to the first session. Rebind it at each
  instant and compare just the retained commands. Confirmed at 13:36:24
  that only clock sync changed on this route.
- 13:36:32 two Nordic-Ergo AFEG200 DreamSense layouts received no
  confirmation for a different July countdown. The fixed response matches
  only the January write. Two first failures and two downstream refusals
  increase the union of declared gaps from 1,010 to 1,014. All four are
  simulation limits. No new production bug proved.
- 13:39:38 full comparison after the corrections. All 141,990 prior
  commands, wire values, inputs and publications at instant zero were
  preserved. Added 528 unsupported controls, 84 declared and 444 with
  input, time or state boundaries. The 142,518 stored commands all carry
  explicit calls and order. At the other instant, 951 scenarios have
  changed commands and 2,139 rows differ.
- 13:49:25 complete check with both seeds and replay matched 2,473/2,473
  in 593.374 s, concurrent with the expanded snapshot tests and clock
  experiments. At 13:49:48 the final three Pairlink explanations also
  passed the family guard in 3.653 s and all six scenarios read Full.
  13:49:52 a further 41 tracker, store, input, contract and family tests
  passed. No other family was promoted. A model is required for Full.
- 13:50:15 verified the export and tracker locally. The 196 files and
  index total 51,290,184 bytes. The export is 50,897,781 bytes, 3,311,108
  gzip. The independent reader expanded both clocks for every case,
  1,422,744 operations, 43,823 device events and 478,735 publications,
  with no errors. 11 Full, 134 One-way, 51 Partial, no Missing families.
  26 individual scenarios still have no success. Three of these reject
  construction, leaving 2,084 cases with a fixed receiver and 386 modeled.
- 13:50:38 all 297 focused tests passed with three workers, including
  complete fresh captures with both seeds and independent replay partitions.
  Slowest partition 83.57 s, below the 300 s per-test timeout. Whole-project
  type analysis, Ruff and whitespace checks passed.

### Virtual clock performance

- 13:42:51 tested shorter settling periods during the two-clock rollout.
  At 13:47:07 one capture finished in 255.859 s, but changing 20 and
  200 turns to 6 and 40 changed 98 scenarios. Rejected that result and
  kept the previous settling limits, including ties at equal deadlines.
- 13:48:34 tested skipping repeated polls only when CPython's ready
  queue held virtual timers alone. 13:51:20 one capture took 166.493 s
  but advanced too early in Avek, Sleep Number and Solace Flexirest QMS2.
  A completed task or cancellation means a waiter can resume now.
- 13:52:13 to 13:54:48 a corrected capture took 154.601 s. The complete
  50,897,781-byte export matched byte for byte. Unrecognized loop or
  callback types and pending real timers retain the conservative path.
- 13:56:16 reproduced the race with a chain of callbacks and a pending
  wait_for result. The incorrect shortcut advanced a second too early.
  The corrected clock and original both stayed at zero. Added that case
  and a tied sleep and timeout to the clock tests. Three targeted tests
  and the type and lint checks passed.
- 13:57:41 the independent replay started at 13:49:23 with the previous
  clock completed in 498.069 s. All 2,473 sessions matched using only
  the export with model creation, input loading, plan construction and
  file access to family data and model modules forbidden.
- 13:55:44 to 13:58:27 both hash seeds and replay passed in 162.839 s
  wall, 465.829 s CPU. This compares to 593.374 s with all the same
  plans before optimization, and 293.243 s on the original schema 3.
  Concurrency on the shared host varied. No new simulation gaps,
  intended rejections or controller bugs. Zero model or fixture changes.
- 14:01:17 all 348 selected tests passed in 200.604 s wall with three
  workers, including every capture and replay partition. The slowest
  partition took 25.22 s. A separate pre-change check for the next step
  found three Konfurt comparisons still assuming the schema 3 shape.
  Those tests compare different GATT inputs and unnormalized clock
  deltas. Investigate separately from the timing change.

### Align the capture and test helpers

- 13:57:00 compared the entity, clock and lease helpers with the complete
  capture. They instantiated the same receiver but could miss startup
  hooks, variant, feedback cache and scanner data. Konfurt and Softide
  also depended on production profile constants to apply GATT property
  changes. The lease helper used a wildcard that could not override
  these explicit roles.
- 13:58:04 exercised the family workflow on a scratch copy of Alya.
  Isolated update reproduced all 13 cases byte for byte. Strict check,
  file reader and three family tests passed. The workflow is documented
  in the receiver directory.
- 14:00:06 Reverie and Ore Ultramatic passed before the change in 2.446
  and 2.732 s. The expanded 348-test baseline found three failures. At
  14:01:44 all three reproduced on the original slow clock. Konfurt's
  test assumed equal scenario setup and normalized the response flag at
  only the first instant. Check the specific advertised modes and response
  flags before comparing both complete timelines.
- 14:01:54 unified capture inputs and placed the write target on the 28
  routes with explicit GATT roles. 14:02:13 all eight focused tests passed.
  14:02:29 Reverie and Ore Ultramatic passed in 2.792 and 2.822 s.
- 14:03:49 seven cases passed with a Pacific host time zone. 14:03:56
  changing Home Assistant's default zone to Kathmandu changed 6 of 12
  sampled results, including Morpheus and both Dauphin routes. The January
  instant had inherited the caller's zone. Set each zone explicitly and
  restore the caller's default on exit. At 14:04:32 the same sample
  replayed 12/12 and restored Kathmandu. Both targeted tests passed.
  No receiver or controller changes. These were harness and test defects.
- 14:05:20 full check begun at 14:02:24 passed in 176.653 s with all
  2,473 replays, before the separate caller-zone fix. The packed
  inputs now total 791,061 bytes. The stored 51,290,184 bytes and
  50,897,781-byte export remain unchanged.
- 14:06:09 independently compared every helper's resolved configuration
  against the saved setup, including scanner, advertisement and ordered
  startup. All 2,473 matched.
- 14:06:43 all 1,605 tests passed in 254.151 s wall with three workers.
  The new zone regression was also checked separately. Whole-project
  type analysis, Ruff and whitespace checks passed. This is the common
  checkpoint for the two isolated family assignments.

### Trial checkpoint and outstanding selections

- 14:07:12 and 14:07:30 began two isolated assignments from the same
  common commit. Each owns a write-only family and a stateful family.
  Concurrent timings are wall times and include test execution. The two
  pairs are different workloads. No inference about universal throughput
  or comparative provider pricing follows from these four examples.
- 14:07:43 to 14:10:58 the common checkpoint passed the coverage run in
  195.127 s. Same version and scope as before, 23,146 of 56,206 branches
  (41.18%) and 126,127 statements, up 23 branches and 120 lines since
  the last pilot. All 2,473 replayed identically.
- 14:08:13 classified 26 no-success scenarios in 11 mixed families.
  Three fail to construct. Nine Richmat app defaults lack a model match.
  Three SUTA probes use a short or drawer name. Two remotes have no bed
  controls. Six sleep layouts fail service selection and three write
  property probes account for 116 of the 120 gaps on the 26 routes.
  These are observations, not declarations that the refusals are correct.

### Factory refusal contract

- 14:09:24 found proof of a deliberately unselected eShine product.
  Connection refusal requires an existing controller. Construction is
  earlier and needs its own recorded expectation.
- 14:10:35 added an optional exact ValueError detail and reason to the
  setup. Require empty command, input and publication streams and no
  second-instant deltas. Also fail on an unexpected successful build
  or any GATT operation before a construction error. An unexplained
  build failure remains Missing. No model or integration changes.
- 14:11:36 five focused failure and mutation checks passed. 14:14:42
  both fresh seeds and replay passed in 175.232 s, compared with
  176.653 s. Stored size remained 51,290,184 bytes.
- 14:16:43 all 85 snapshot, reader, tracker, inputs and storage tests
  passed with two workers in 295.672 s. The longest case took under 26 s.
  Whole-project type analysis, Ruff and whitespace checks passed.

### eShine OKIN, one unselected product and three real routes

- 14:08:34–14:21:51 UTC, overlapping the factory contract and the two
  isolated trials. Family check 3.366 s before, update 2.543 s and strict
  check 2.345 s after. Snapshot 43,328 to 80,005 bytes, inputs 631 to
  838. Four family files +541 / -97, including 141 model and 90 test lines.
- 14:08:56 the original com.okin.eshine-1.1.8-2026-11-03-bulk101-188-001
  report was blocked by missing Dart evidence. Found the accepted repair
  in work/report-repair-sol-002. At 14:09:24 verified its audit receipt
  (digest 73ee78edc2b83ff54ae8aebbce52fc0a4f4bfc617bb4bc9780fe0350f49f7594)
  and 17 gates. The product screen proves the three choices, no default.
  Recorded an exact pre-GATT selection refusal for the bare factory probe.
- 14:13:41 the first capture with the model matched the later generated
  bytes. The repair supplies the 25 constructors, 120 vectors and parser
  fields, including MASSAGE-TIME-600/599 and ALARM-PARSE-ON. Synthetic
  choices are reply timing, latched light toggles, persistence, cycling
  levels and the countdown. No measured positions. E5000 sends all 23
  constant vectors at each instant. A 03:00 one-shot alarm uses Saturday
  (40 hex) in January and Thursday (10 hex) in July.
- 14:17:23 all 170 old commands retained, 189 now, including six lease
  probes, eleven alarms and two wave probes with massage active. Of 18
  old failed commands, six needed live light or massage feedback. Twelve
  are intended, eight controls absent on E2000, two tilt controls absent
  on E3000/E3100 and two wave changes after Off. Active retries succeed.
  Seven declared gaps down to zero. No integration defect identified.
- 14:17:30 focused checks passed. The independent reader counted 2,156
  operations, 106 incoming events and 294 publications. The tracker
  reports Full for all four scenarios and 12 families overall. At 14:20:53
  the global guard matched 2,473/2,473 in 179.734 s (previous 175.232 s).
  Stored snapshot 51,326,861 bytes. At 14:21:31 all 151 snapshot and
  eShine tests passed in 217.312 s elapsed with three workers.

### Isolated receiver trials and product selection

All times UTC on 2026-12-13. Both worktrees started at the same shared
checkpoint. File counts exclude these notes. Input and snapshot figures are
bytes. Timings are wall seconds and include interpreter startup.

| Family | Start–end | Files | +/− | Model lines | Inputs | Snapshot | Check, update, strict |
| --- | --- | ---: | ---: | ---: | --- | --- | --- |
| iFit | 14:07:27–14:09:50 | 4 | +195/−17 | 54 | 122 to 427 | 25,203 to 27,690 | 5.167, 2.968, 3.122 |
| Morpheus | 14:09:55–14:14:07 | 4 | +409/−83 | 135 | 342 to 646 | 27,833 to 29,958 | 4.241, 2.764, 2.720 |
| OKIN Motion Bed | 14:07:46–14:09:51 | 3 | +192/−2 | 84 | unchanged | 11,824 to 12,658 | 2.693, 2.712, 2.889 |
| Dauphin trial | 14:09:54–14:16:30 | 4 | +739/−151 | 293 | 584 to 467 | 40,926 to 47,002 | 3.090, 2.813, 2.960 |

- 14:15:09–14:16:04 checked the first pair. Both have zero failures.
  com.okin.ifit-1.1-2026-11-27-queueA25-inputs01 supplies the GATT modes,
  36 frames, 220 ms cadence, silent expiry and voice STOP. No incoming
  bytes invented. 86 to 91 commands. Rejected all 477 other opcodes in
  the two control groups. com.okin.morpheus-1.0.0-2026-12-01 supplies
  command and reply layouts and timing. Simulated one receiver, stepped
  levels, alarm persistence and countdown. Accepted 25 source writes.
  61 to 65 commands. One existing write changed when disabling the alarm
  preserved its earlier settings. Raw vector 3e versus scheduled be
  remains a hardware question about the repeat flag.
- 14:17:27–14:21:09 checked the second pair. The Motion Bed
  com.okin.motionbed-1.0-2026-11-12-queue001 tables and E03–E10 supply
  all 16 controls, complement, GATT roles, 200 ms cadence and release.
  No interpretable response, all running state synthetic. Zero failures.
  43 to 45 commands. Explicit STOP releases the gesture before global
  manual and preset stops. Accepted all 16 vectors and rejected all
  65,520 other group and value pairs with a correct checksum.
- 14:22:21–14:23:02 applied three family commits without conflicts.
  No old cases or calls lost. Strict checks 2.774, 2.163 and 2.145 s,
  respectively. 169 and 74 tests passed. The independent reader found
  1,202, 662 and 374 operations, 0, 66 and 0 incoming events and
  82, 264 and 0 publications across the two instants.
- 14:23:03–14:24:26 identified a missing receiver input. The original
  Dauphin trial inferred the selected product from two scenario names.
  Added effective config-entry data to Route using the controller's
  defaults and overrides. Four files +18/−9 before notes. No receiver
  code changed. 14:24:40 the 29 focused tests passed and all 2,473
  helper setups matched their file equivalents.
- 14:27:19 the combined check matched all 2,473 cases in 158.992 s
  (previous 179.734 s). The three new family snapshots brought stored
  size to 51,332,307 bytes. Product selection added no bytes.

### Dauphin acceptance, 14:17:27–14:28:32 UTC

- com.okin.dauphin-0.0.1-2026-12-01 supplies both control protocols,
  FJORA product gates, refresh/release, connection order and reply layouts.
  Simulated MFP pages, step cycles, timer encoding and reply latency. The
  conflicting 53 hex selector has no simulated zone effect. Four intended
  P1 failures, two unsupported memory saves and two absolute lighting
  controls on a toggle-only receiver. No outstanding capture failures.
- The first update hit an invalid alarm after 2.156 s. The trial removed
  its new alarm calls and left two expected failures. A passing tracker
  at that point hid evidence missing from the plan.
- 14:20:48–14:21:17 compared the report's E09 evidence in work/blutter
  and work/recheck/blutter. The alarm page and both driver traces match
  between copies. The UI list at 0x3206cc carries hour, minute, ff, mode
  and a boolean. The dispatch sites 0x414e04 and 0x415a18 supply elements
  in registers 2,3,7,6,5. Builders 0x415278 and 0x417474 output 7,6,2,3,5
  with different fixed fields. Days and mode precede the time. The report
  table and four generated vectors missed this reorder and used a duration
  for the switch. The shipped integration already matches the app. No
  production change and no new integration defect.
- 14:27:08 a corrected trial programmed massage and both memories then
  disabled the alarm on each route. The 300 ms queries report 06:45 and
  then clear it. At 14:27:47 regenerated in 2.605 s and passed strict
  replay in 2.433 s. 127 original calls retained, 139 total. Only P2
  connect and three light writes changed. Independent totals 1,222
  operations, 102 inputs and 370 publications. Snapshot 40,926 to
  52,202 bytes. Final four family files +822/−151 including 313 model
  lines. 14:28:18 passed 184 focused tests with no expected failures.
  14:28:24 whole-project type analysis passed.

### Linak Bed Control timer follow-up, 14:28:49–14:31:22 UTC

- 14:23:37–14:23:45 built each of 2,473 controllers and sampled capabilities
  after connecting. Of 879 connected cases with an alarm, 622 had no
  alarm-setting method in their stored plan at first inspection. At
  14:25:28–14:26:17 found nine Linx routes only recall a position and
  one Leggett route sets a constant minute timer. That makes 632 cases
  without a scheduled-time example, including the two Dauphin routes
  and the already modeled Linak Bed Control. All 811 clock-capable cases
  included sync_clock. One of the fixed cases failed both times.
- 14:29:04 verified all nine com.linak.linakbed.ble.memory 6.0.9 report
  hashes. C14–16, P03–04 and the 3,600/70,000 second vectors establish
  the event, recurrence, commit, bit 16 and first reported action.
  Stage a change until commit and publish a synthetic immediate timer
  report. The three-action example uses the integration's one-shot
  recurrence. The report's UI example instead chooses 31 daily repeats.
  The past-time behavior of the app itself is also uncertain. No
  new production issue proved. The integration retains a first action
  on a disabled record with trailing action data. The app parser
  ignores that field. Hardware behavior is unknown.
- 14:29:38 added one enabled and one disabled alarm, 03:00 local time.
  Event at 211,918 ms leaves 85,943 s in January or 2,192 in July.
  Both values and the zero after disabling reached the published state.
  No existing failures changed. Strict check 5.310 s before, update
  3.347 s, strict 5.728 s after. Seven of seven matched at 14:30:54.
  14:31:04 all 169 focused cases passed. Three files +103/−12, model
  +43/−7, 186 total. Snapshot 990,031 to 992,956 bytes.

### Time controls as a condition of Full

- 14:31:39–14:32:22 UTC. The old tracker only checked calls already
  selected. Added the discovered clock and alarm controls after connect.
  Controller replay compares the list, so editing away a capability
  cannot make strict replay pass. No family code changed.
- 14:32:29–14:35:04 regenerated in 155.431 s. Stored snapshot 51,346,508
  to 51,405,853 bytes. The 196 JSON files have one line replaced for
  each of 2,470 built controllers. At 14:35:13 removing that one field
  from the new export gave the exact previous document including types.
- 14:32:50–14:33:56 require actual setting writes at both instants.
  An alarm requires an enabled scheduled time. Neither a query earlier
  in the same command nor a successful disable qualifies. The two
  explicit alarm methods and the Ultramatic service are recognized.
  Other dedicated operations will need similarly explicit evidence.
- 14:34:15 type check and Ruff passed. At 14:35:21 all 86 focused tests
  passed, including missing clock, omitted alarm and query-only mutations.
  Changes before this log were 203 files +2,601/−2,475, including six
  Python files +125/−5. No integration changes.
- 14:35:43 confirmed that 246 of 879 alarm-capable cases contain a
  successful enabled local-time write at both instants. From 632 without
  scheduled time, subtract the two Dauphin and one Linak additions.
  Add two Easy Rest cases using the default countdown and two Nordic
  Ergo AFEG200 cases failing in July. That leaves 633 in 67 families.
  Of 811 clock cases, one Dandy Home sync fails with an unsupported
  alarm-status error. These counts overlap existing gaps. No failures
  converted to intended. No new integration bug established.
- 14:35:47–14:38:32 the complete guard replayed 2,473/2,473 in 164.525 s
  (preceding combined guard 158.992 s). Listing 2,473 IDs took 0.232 s.
  The local tracker reports 16 Full, 130 One-way and 50 Partial. The
  25 no-success scenarios are in ten mixed families.
- 14:37:10 compared every ID against schema 3. Retained 2,472/2,472 cases
  and 140,089/140,089 command IDs. The extra case is an unbonded receiver.
  All 142,562 rows now have structured calls. Both clock instants apply to
  every case, including construction probes. 952 cases have 2,148 changed
  command rows. 390 cases have paired expiry and STOP probes, including
  371 streaming, 11 latched, six finite and two explicit timed probes.
  The other five Full cases cover two connection refusals, a rejected
  selection and two controllers without a supported renewable hold.
- 14:38:37 started the project suite with four workers. At 14:39:00
  the standalone checker expanded 1,423,338 operations, 43,991 device
  events and 479,257 publications. No missing plans or errors. The
  joined file is 51,013,450 bytes, 3,326,999 gzipped, SHA-256
  b48319fc3c2269658bd1d578612b7c90f04c7436c8f3e328ecbf4cad0373c077.
- 14:40:19 measured git pack-objects on just the snapshot blobs with
  one thread, no reused deltas or objects. Schema 3 occupied 737,952
  bytes packed, the current 197 files 3,459,288 and the separate
  input catalog 82,836. Adding the clock fields to the preceding
  snapshot history cost 58,568 bytes. Individual before/after packs
  grew 459 bytes for iFit, 1,098 for Morpheus, 203 for Motion Bed, 2,503
  for Dauphin and 4,246 for eShine. Repacking policies can change these
  sizes. The largest current family is MLILY Classic at 4,843,303 bytes.
- 14:41:52 all 1,624,139 JSON integer literals fit the exact binary64
  integer range. At 14:42:46 a separate scratch reader and the standard
  reader agreed on all 4,946 ordered plans, expanded operations and both
  streams. Hash of the normalized comparison rows
  658a6c6203bfbff3fe074e3e1264637d6fec650ba454604bbb058916de9495eb.
  This checks interpretation of the data. Hardware response remains
  unverified.

### Virtual time inside Home Assistant test fixtures

- 14:51:55 UTC the four-worker project run completed in 798.354 s with
  107,195 passing, one skipped and three failures. All fresh snapshot
  partitions and file-only replays passed. The three failures were in
  MLILY audio entity tests. All three reproduced alone at 14:52:02.
  No production defect and no receiver limitation.
- 14:52:30 identified nested virtual clocks. An automatic module fixture
  installed the first clock, then each failing test entered another.
  The readiness optimization asked for the task on the outer loop
  proxy and received None. Reproduced with a pair of clocks without
  Home Assistant entities at 14:52:40.
- 14:52:50 let asyncio find the current task on its native loop. Added a
  nested sleep and restoration assertion. The independent reproducer
  then left the inner clock at 250 ms and the outer at 1,500 ms.
  At 14:53:07 all 158 focused MLILY and clock tests passed. At 14:53:25
  the whole-project type check passed and at 14:54:57 Ruff passed on
  every changed Python file. Two files +9/−1 before these notes.
- 14:52:53–14:55:51 the complete check passed in 177.951 s, 504.187 s
  CPU, under concurrent load. Both capture seeds and all 2,473 replays
  matched. No snapshot, receiver, intended outcome or integration change.
  The previous check was 164.525 s. Stored size remains 51,405,853 bytes.
- 14:53:12–14:55:56 a separate replay of the single exported file with
  capture-time setup, plans, model creation and file access to receiver,
  input and snapshot directories denied passed 2,473/2,473 in 163.557 s.

### Acceptance and scheduling

- 14:44:07 UTC the first project run had three failures at 37 percent.
  Held the final assessment pending the names, traces and reproduction.
- 14:45:12 estimated 89 agent-hours remaining if the work here is reused.
  The 16 Full families were eight One-way, six Partial and both Missing
  families at baseline. There are 24,235 rows in the Full families and
  118,327 elsewhere. No new unsupported control or error is excused by
  a successful replay.
- 14:48:37 verified 190/190 and 6/6 files for two possible assignments,
  com.ore.okincomfortbed 1.1.6 (2026-11-10) and com.okin.jalon.okimatandroid
  1.1.1 (2026-11-26). Both reports are complete. The two families have
  eight and two scenarios, no read or subscription and no failed probes.
  This was a source check only. Neither receiver has been implemented here.
- 14:50:17 grouped each family once, with no-success cases first, followed
  by declared gaps, missing time examples, reads and subscriptions. Totals
  use the family status, so a Partial family includes its successful routes.

| Work remaining | Families | Scenarios | Rows | Declared gaps | Missing alarm examples |
| --- | ---: | ---: | ---: | ---: | ---: |
| At least one route without success | 10 | 221 | 10,904 | 264 | 71 |
| Other Partial families | 40 | 930 | 54,451 | 743 | 249 |
| One-way with incomplete time examples | 43 | 475 | 27,844 | 0 | 313 |
| Other One-way with reads or subscriptions | 70 | 401 | 22,781 | 0 | 0 |
| Other One-way without reads or subscriptions | 17 | 51 | 2,347 | 0 | 0 |
| Total | 180 | 2,078 | 118,327 | 1,007 | 633 |

Even the last group has 48 failed probes awaiting classification. The
One-way label describes the absence of declared gaps. There can still
be undeclared failures, and fixed scripts can return data in both
directions. Gaps and alarm counts overlap. The single missing clock
sync is in the second row.

Keep the original per-family allowances for planning. Both trial pairs
came from small One-way families with accessible evidence. The time to implement
a simple receiver is a poor predictor for a missing session. The main variables
are the number of independent transports, the evidence for replies, the
number of distinct gates behind the errors and the cost of resolving
contradictions. MLILY needed one receiver across 322 layouts. A much
smaller family needed a second reading of the app traces.

| Reuse the pilot branch | Units | Central | Planning interval |
| --- | ---: | ---: | ---: |
| Review shared changes, CI and final assembly | 1 | 4 h | 2–6 h |
| One-way at 20 min, range 12–35 | 130 | 43.3 h | 26–75.8 h |
| Partial at 50 min, range 25–90 | 50 | 41.7 h | 20.8–75 h |
| Missing at 90 min, range 45–180 | 0 | 0 h | 0 h |
| Total | | 89 h | 48.8–156.8 h |

Give each worker the four files listed in the [receiver guide](scripts/wire_beds/README.md). Start
with two workers and an acceptance owner. Validate each assignment
against source bytes and a changed input. Review the 25 unsuccessful
routes in parallel with simple conversions, starting with the property
probes and the ten Richmat routes. Keep the largest clusters of
declared failures under one owner per related transport. Bedgear,
Goodvibe and Solace account for 327 gaps. Coordinate shared changes
centrally and run both hash seeds and replay after each combined batch.
Scale to three or four workers only after repeatable acceptance without
dropped controls or weakened checks.

### Continuation measurements by checkpoint

In commit order. These spans overlap while other checks run. Family
assignments use the original authoring spans and the final accepted diffs.
Dauphin also had a separate 6:36 trial before acceptance. Counts include
notes and fixtures. Python figures exclude both. Bytes are the sum of
the 196 snapshots and index on the combined branch after each commit.
Checks marked * are focused on one family. The catalog-wide check before
the split took 316.942 seconds for 38,396,667 bytes. The per-family
measurements above give the smaller file sizes and before/after checks.

| Checkpoint | UTC | Span | All | Python | Receiver lines changed | Stored bytes | Check (s) | Local commit |
|---|---|---:|---:|---:|---:|---:|---:|---|
| Split references and join | 12:50:50–13:07:06 | 16:16 | +425,762/−421,413 | +249/−198 | 0 | 38,789,070 | 419.475 | `781cf4116` |
| Family inputs and GATT | 12:57:23–13:15:31 | 18:08 | +4,657/−12,286 | +459/−3,246 | 0 | 38,789,070 | 321.308 | `cc84f624e` |
| Explicit command construction | 13:00:02–13:26:52 | 26:50 | +504/−285 | +466/−267 | 0 | 38,789,608 | 314.601 | `8e302909f` |
| Pairlink probes | 13:40:12–13:46:14 | 6:02 | +35/−0 | +16/−0 | +7/−0 | 38,789,608 | 4.069&#42; | `d0e905af3` |
| All plans at both instants | 13:21:26–13:50:38 | 29:12 | +134,995/−134,739 | +636/−960 | 0 | 51,290,184 | 593.374 | `a871dc236` |
| Virtual timer performance | 13:42:51–14:01:17 | 18:26 | +91/−1 | +57/−1 | 0 | 51,290,184 | 162.839 | `467c441e2` |
| Shared setup and zones | 13:57:00–14:06:43 | 9:43 | +281/−92 | +127/−64 | 0 | 51,290,184 | 176.653 | `732ce61ad` |
| Factory rejection | 14:09:24–14:16:43 | 7:19 | +125/−1 | +86/−1 | 0 | 51,290,184 | 175.232 | `a0aa59e3a` |
| eShine OKIN | 14:08:34–14:21:51 | 13:17 | +573/−97 | +231/−0 | +141/−0 | 51,326,861 | 179.734 | `364fb15dc` |
| iFit | 14:07:27–14:09:50 | 2:23 | +195/−17 | +143/−0 | +54/−0 | 51,329,348 | 3.122&#42; | `ab2446127` |
| Morpheus | 14:09:55–14:14:07 | 4:12 | +409/−83 | +283/−0 | +135/−0 | 51,331,473 | 2.720&#42; | `13d567055` |
| OKIN Motion Bed | 14:07:46–14:09:51 | 2:05 | +192/−2 | +188/−0 | +84/−0 | 51,332,307 | 2.889&#42; | `273b624d3` |
| Product selection | 14:23:03–14:27:19 | 4:16 | +63/−9 | +15/−8 | +6/−3 | 51,332,307 | 158.992 | `dbac39569` |
| Dauphin acceptance | 14:17:27–14:28:32 | 11:05 | +852/−151 | +557/−0 | +313/−0 | 51,343,583 | 2.433&#42; | `2b35caaeb` |
| Linak alarm follow-up | 14:28:49–14:31:22 | 2:33 | +131/−12 | +77/−8 | +43/−7 | 51,346,508 | 5.728&#42; | `27c96f5a2` |
| Clock and alarm evidence | 14:31:39–14:38:32 | 6:53 | +2,661/−2,475 | +125/−5 | 0 | 51,405,853 | 164.525 | `2594a1dfd` |
| Nested virtual clocks | 14:51:55–14:55:56 | 4:01 | +35/−1 | +9/−1 | 0 | 51,405,853 | 177.951 | `bb36eb11d` |

### Closing validation and storage

- 14:54:35–14:54:48 UTC packed the distinct fixture and input blobs from
  this branch's local history, with the same settings as at 14:40. These
  figures describe Git's ability to compress the test data. They exclude
  source, commits, trees, index and unrelated files. Sizes will vary by
  revision order and Git settings.

| Versions included | Unique blobs | Raw bytes | Packed bytes |
| --- | ---: | ---: | ---: |
| Current snapshots and inputs | 394 | 52,197,613 | 3,562,073 |
| Starting with the split | 891 | 148,376,184 | 4,366,068 |
| Entire pilot including prototype rewrites | 909 | 777,068,482 | 7,649,648 |

The raw file is about three times the size of schema 3. The packed
size and typical per-family changes are modest enough to keep in Git.
Commit one canonical representation. Generate the single-file export
on demand. The index and repeated headers add 392,403 bytes. Reporting
many changing positions or retained diagnostics can be expensive. For
example, Linak has seven cases in 993,110 bytes and MLILY Classic has
322 in 4,843,303 bytes. Watch family size as feedback is added.

- 14:56:10 compared the 2,473 resolved capture configurations with the
  file, including scanner, advertising and startup. Zero mismatches in
  3.013 s. Listing the 2,473 scenario IDs took 0.176 s.
- 14:56:41 reassembled and byte-compared the export after the clock
  correction. The tracker generated identical Markdown from the directory
  and the single file with no site packages, preserving every family
  note. No remote change. The standalone reader verified both timelines
  for all 2,473 cases with zero omitted plans.
- 14:55:55–14:59:25 measured branch coverage under the complete check
  in 210.044 s, using the original coverage configuration for beds,
  codec and profiles. All 2,473 replays matched. 23,271 of 56,206
  branches (41.40%) and 126,475 executable lines are covered, versus
  21,974 (39.10%) and 123,465 originally. Of 1,384 new and 87 lost
  branches the net gain is 1,297. Compared with the end of the second
  window there are 151 new, three lost, net 148. All three lost paths
  handle absent eShine OKIN reports for the light and massage controls.
  Keep missing-reply tests alongside successful session examples.

| Directly named modules | Before assignments | Final | Total branches |
| --- | ---: | ---: | ---: |
| iFit | 55 | 56 | 88 |
| Morpheus | 44 | 45 | 74 |
| Motion Bed | 23 | 23 | 38 |
| Dauphin | 70 | 92 | 140 |
| eShine OKIN | 59 | 75 | 112 |
| Linak | 442 | 451 | 932 |

A new negative test or a receiver rejecting malformed frames can add
value even when the controller followed exactly the same branches.
The global measurement also includes shared modules and discovery of
alarm capability on all connected controllers.

- 14:57:28–15:00:28 renamed all 2,473 cases and 139,250 command IDs in
  a copy, rewrote references and sorted every JSON object. Kept reserved
  lifecycle keys, the two lease names and the two named timing exceptions.
  Replay with capture dependencies blocked took 179.452 seconds and had
  zero mismatches. The copied IDs were deliberately out of execution order.
- 14:59:16–15:00:17 ran each of the 16 completed families through
  `--family` with `--check --require-full` and the standalone reader.
  All 395 cases passed with both instants and hash seeds in 60.752 s
  total. Individual checks ranged from 2.165 s for one Motion Bed to
  15.864 s for all 322 MLILY Classic cases.
- 15:00:31–15:03:44 started another project run after the nested-clock
  fix. The shell received SIGTERM at 22 percent. No test failure, cause
  of termination or completed result was reported. Checked for surviving
  workers before restarting at 15:04:06 with four workers under heavy.
- 15:03:34–15:04:40 reviewed the remaining failure distribution. Of 25
  scenarios without success, two reject construction, 21 fail to connect
  and two remote selections have no successful operation. In addition,
  seven succeed only on connect and five report success after a failed
  connect. The latter include Limoss and FSM startup timeouts and a
  Casper Base service selection error. These are distinct test inputs
  to investigate. Do not classify them as hardware or controller defects
  from the old fixture alone.
- Of 8,824 distinct unmarked failed command rows across both instants,
  only 1,007 are declared gaps. A repeated reason need not be a separate
  task for each row. Three write-property probes account for 116 gaps
  in eShine, Hush Base and Comfort Enhancements. Keeson has 32 bed
  types, 60 variant values including default, and 25 distinct saved
  GATT definitions. Count protocol routes as well as scenarios when
  estimating work for a large family.
- 15:18:29 the four-worker project run passed. 107,198 passed, one
  skipped and 44 warnings, 853.27 seconds in pytest and 862.605 s
  including startup and shutdown. All capture and replay partitions
  passed. The slowest snapshot partition took 31.07 seconds.
- 15:18:32–15:18:40 tested one changed observation in a scratch copy for
  every Full family, keeping the reference data unchanged. Replaced a
  device reply or capability in 14 families and substituted motion for
  an expected STOP in the two write-only families. All 16 changed replay
  results. The first divergence was a publication in 11, a write in three,
  and a changed set of failed controls in two. All passed structural
  validation before replay. As a control, substituting an alarm-enable
  acknowledgement for the cancel acknowledgement in MLILY Classic
  produced identical writes and publications. The current plan does not
  observe the stored acknowledgement. Replay checks the visible effects
  of an input. It cannot establish whether firmware would have sent it.
- 15:18:49 confirmed fixture and input sizes, the 196-family worklist and
  mutation counts. The harness is now 3,452 lines. Receiver implementations
  including the shared Pairlink logic total 3,024 lines plus 90 for the
  interface and registry. No production file has changed. All changes
  remain local. The final log update is documentation only.

## Six parallel assignments, 2026-12-13 UTC

Started at 15:32:43 from `4039c26a7`. Each assignment owned its receiver,
input, generated snapshot and test. The integration owner handled shared
code, review, validation and publication to the pilot branch. There were
no file conflicts. The previous checkpoint was pushed at 15:36:08, the
shared changes and first three receivers at 15:46:01, and all six at
15:56:14. No production change, tracker edit or update to main.

### Elapsed time and size

Times run from dispatch to delivery, including setup. The acceptance
column is the time of the separate commit on the pilot branch. Review,
implementation and test runs overlap. Waiting for acceptance includes
queue time and work on other families.

| Family | Work window | Elapsed | Accepted | Cases | Command rows | Receiver lines | Accepted diff | Commit |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| ORE Comfort Bed | 15:34:47–15:40:25 | 5:39 | 15:45:44 | 8 | 400 → 424 | 119 | +368/−37 | `6ebcad74d` |
| OkimattMotion | 15:34:53–15:39:00 | 4:07 | 15:45:39 | 2 | 94 → 98 | 107 | +244/−5 | `8971e97c9` |
| Smart Comfort | 15:34:59–15:42:08 | 7:09 | 15:47:21 | 2 | 124 → 134 | 174 | +1,093/−14 | `dbcca724d` |
| Shuda | 15:35:08–15:38:49 | 3:41 | 15:45:34 | 1 | 46 → 48 | 90 | +218/−13 | `9335075c1` |
| Dandy Home | 15:35:15–15:43:14 | 7:59 | 15:53:02 | 1 | 43 → 49 | 122 | +343/−49 | `3881241d6` |
| Motion Bed FF | 15:35:22–15:41:27 | 6:06 | 15:51:57 | 1 | 77 → 87 | 187 | +3,205/−363 | `f289aab1b` |

The six assignments took 34:41 in aggregate, 8:28 elapsed and 5:52
median. The last acceptance came 18:15 after first dispatch, 9:47 after
the last delivery. The shared work from 15:38:32 to 15:42:49 added 87
lines and removed six in seven files (`c1886a042`). Each family changed
four files. Together they changed 31 files +5,558/−487 before this log,
including 18 Python files +1,726/−6 and 799 receiver lines.

| Family | Snapshot bytes | Input bytes | Family check before / submitted / accepted (s) | Protocol branches before → after / total |
| --- | ---: | ---: | ---: | ---: |
| ORE Comfort Bed | 93,418 → 108,376 | 1,954 → 1,760 | 5.160 / 2.380 / 2.336 | 19 → 19 / 30 |
| OkimattMotion | 31,330 → 32,983 | 419 → 487 | 5.100 / 2.510 / 2.375 | 26 → 27 / 48 |
| Smart Comfort | 29,929 → 72,696 | 987 → 889 | 5.785 / 2.297 / 2.190 | 46 → 58 / 88 |
| Shuda | 15,372 → 16,196 | 549 → 460 | 4.865 / 2.435 / 4.918 | 54 → 55 / 110 |
| Dandy Home | 13,287 → 22,258 | 427 → 876 | 4.821 / 2.162 / 2.233 | 41 → 100 / 198 |
| Motion Bed FF | 48,217 → 188,203 | 250 → 345 | 4.570 / 2.480 / 2.241 | 172 → 259 / 720 |

Before means ordinary check in the assignment checkout. Submitted means
strict check except for Motion Bed, which failed strict and passed ordinary.
Accepted means a fresh strict check in the combined tree at that commit.
Setup, file caches and different machine load confound timing comparisons.
Branch counts group directly named modules under beds, codec and profiles.

### Evidence and acceptance decisions

Verified 339 entries in 12 frozen report manifests and 23 in the Dandy
Home candidate and follow-ups. Five submissions reached Full, covering
14 of 15 scenarios. Three went in unchanged. All 784 prior commands
kept their IDs. The 56 additional rows include 15 pairs of expiry and
explicit STOP. Fourteen use renewable streams. Motion Bed uses a finite
press interrupted at 325 ms or released at 650 ms. Its app sends one
movement frame. A second STOP after cleanup in this direct call path
does not establish what a scheduler or the physical bed will do.

- ORE Comfort Bed, OkimattMotion and Shuda had no unexplained or intended
  failures. The ORE P1 tables for OKIN Comfort Bed 1.1.6, AMERICANSTAR
  1.0, Avanti Bases 1.0.5, Bedsense Bases 1.1, Dynasty Bases 1.0.2 and
  MaxCoil Una 1.1.0 agree on all 34 literals. The eight cases emit 30.
  OkimattMotion 1.1.1 covers products 20 and 30, including the combined
  movement gate, alarm time and cancel. Both protocols are write-only.
  State tracks commands, with synthetic ATT properties. Shuda 1.0.6
  supplies ISO weekday and slot layouts. A numbered query reads back
  07:30 enabled in slot 1 and 22:05 retained after disabling slot 2.
  Reply latency and retention of opaque fields are synthetic. Slot 3
  has no hardware confirmation.
- Smart Comfort passed strict replay before review. At 15:46:19 a new
  test showed that changing one seat's light changed another seat's
  readback. SYNARGY 1.1.0 and Synergy 2.2.0 both address accessories and
  queries by seat. Separated the state, checked RGB addressing and
  captured an untouched second seat on each app. Travel, starting state
  and notification timing are synthetic. No failed command or identified
  controller defect. Submission was +1,056/−14 with 162 receiver lines.
- DANDY HOME 1.0.50 supplied the OK6 VERSION_6 frames. Its corrected
  schedule vectors and recheck establish Sunday bit zero. At the two
  instants the one-shot masks are 20 and 10 hex, with AA for the repeat.
  Initial empty slot and readback time are synthetic. One clock failure
  came from a movement-only simulated link. Recorded the scanner sighting
  for later address lookup, RX and dual TX properties. Startup and sync
  now exchange status and clock frames. The other 25 changed commands
  only acknowledge the last STOP of each release burst on native BlueZ.
  The original write-without-response layout remains a focused test.
  It advertises both time controls at the controller level but cannot
  write either. Adding it as a second case would leave genuine missing
  time coverage. Kept the strict rule. Three unsupported separate Feet
  probes have precise expected errors. The 300 ms cover tap had ended
  too soon. An opt-in timed move uses the real 30 s motor ceiling.
  Submission was +320/−49. Added the movement-only test in review.
- Motion Bed FF, com.sn.blackdianqi 1.24, QMS-IQ K1/W1. Kept the two
  pre-status OFF rejections and matched the exact actions and error.
  With an unknown toggle state, an OFF request could send ON. Verified
  successful OFF writes for both switches after status and read back
  their effect. Replaced a constant sample with raw position updates on
  the virtual clock. Initial silence, one count per 250 ms and initial
  values are simulated. Physical units are unknown. Submission was
  +3,150/−361 with 169 receiver lines.
- Two possible integration problems remain in Motion Bed sleep adjustment.
  Checked the report's semantics table and its linked activity and layout.
  The Head actions in `beds/motion_bed/actions.py` select Back (03/04,
  field C) and Back selects Head (01/02, field A). Ordinary W1 moves
  are separate. The app also hides Head and Lumbar for the QMS-IQ sleep
  adjustment page while the integration exposes all four. These calls
  succeed on the wire. Full describes replay coverage and cannot prove
  the label or product gate is correct. No production fixes here.

### Combined checks and remaining effort

- 15:40:00–15:42:39 the complete guard passed in 159.302 s with the
  scanner change and the previous family files. The preceding checkpoint
  took 177.951 s. At 15:42:35 the shared tests passed (38), followed by
  a project type check. Each family commit passed its scoped strict
  check, standard-library reader, Ruff and focused tests. The combined
  project suite ran once after integration.
- 15:53:02–15:55:57 the project type check passed, listing 2,473 IDs
  took 0.228 s and the combined guard replayed 2,473/2,473 in 173.224 s.
  The 13.922 s difference from the earlier run is within the spread
  across recent checks on this shared machine. The schema 3 baseline was
  293.243 s. The tracker moved from 16 to 22 Full families (395 to 410
  scenarios). All 140,089 original scenario and command pairs remain. The
  schema 4 total is 142,618. Declared gaps fell from 1,007 to 1,004.
  Five new explanations bring the intended count to 5,974. One clock
  failure now succeeds. No open gaps remain in these six families.
- 15:53:35–15:53:42 replayed all 15 cases under two hash seeds with
  capture factories, plans, models and data files blocked. At 15:54:00
  tested 21 structurally valid changes. All produced a divergence.
  These included motion instead of STOP, incorrect clock and weekday,
  stale seat and alarm status, wrong counters and a different receiver
  advertisement. The last one surfaced as a missing required diagnostic
  key. At 15:55:13 replay also passed after renaming all 15 cases and
  795 non-reserved command IDs and sorting the JSON keys.
- 15:56:03–15:59:04 repeated the complete guard with branch coverage.
  It gained 163 branches and lost three, from 23,271 to 23,431 of 56,206
  (41.40% to 41.69%) and 126,475 to 126,831 lines. All three losses
  were the movement-only Dandy Home paths in the snapshot. The separate
  test exercises them. At 16:00:13 also replayed the old file alone.
- 16:00:13 enumerated 65,536 group/value pairs with valid checksums per
  layout. ORE motor counts 2, 3 and 4 admitted 32, 32 and 34 frames.
  OkimattMotion products 20 and 30 admitted 29 and 31. Every accepted
  frame occurs in the corresponding frozen table. All 10,112 single-bit
  changes to those frames were rejected.
- 16:01:35–16:01:40 independent JavaScript and Python readers produced
  the same digest for the ordered calls, operations, device events and
  publications over 4,946 runs. Both expanded 1,424,532 operations,
  44,395 device events and 485,383 publications. At 16:04:03 compared
  the joined files. Only the 15 assigned cases changed. The other 2,458
  and all shared fields remained identical.
- 16:04:25 measured the 197 snapshot files at 51,405,853 → 51,615,012
  bytes and 197 input files at 791,760 → 791,991 bytes. Motion Bed
  accounted for 139,986 of 209,159 new snapshot bytes. Its 42 events
  produce 5,906 publications across both instants. The joined export
  is 51,222,557 bytes, 3,351,024 with gzip. Packing inputs and snapshots
  together with one thread and no object or delta reuse took 3,562,073
  bytes before and 3,584,384 after. Both revisions together took
  3,585,158 bytes, an increment of 23,085 over the earlier one alone.
- 16:05:48–16:05:52 exported just these six families (433,514 bytes).
  The reader expanded 7,672 operations, 420 device events and 7,444
  publications. All 15 cases replayed in isolation with Full required.
  The complete joined file and directory generated identical tracker
  reports. At 16:07:03–16:07:09 recaptured the 15 cases with a third
  hash seed and process zones Pacific/Kiritimati and America/St_Johns.
  Both outputs matched the smaller export byte for byte.
- 15:59:04–16:12:49 ran the full suite under `heavy` with four workers.
  107,241 passed, one skipped and 44 warnings. Pytest took 816.85 s,
  824.876 s including startup and shutdown. All snapshot capture and
  replay partitions passed. The slowest took 25.78 s. The interval
  from first dispatch through the combined checks was 38:03.

The remaining 174 families contain 2,063 scenarios. Forty-seven families
have more than eight cases each and account for 1,633 of the remaining
scenarios and 664 declared gaps. Ten families still contain 25 scenarios
with no successful command. All 811 clock controls have examples, while
631 of 879 alarm-capable cases still need enabled time examples. There
are 8,818 unmarked failed rows across the two instants, including probes
outside advertised controls. Many share a cause.

Keep the previous per-family planning ranges. With the current branch,
126 One-way families at 20 minutes take 42 hours, 48 Partial at 50
minutes take 40 hours and final integration takes about four hours.
That is 86 hours of effort, roughly 47–152 hours at the earlier bounds.
The sample covers small, well-documented routes. It cannot establish a
sixfold reduction in calendar time. Start with four assignments per
reviewer, up to six when most have simple command tables. Keep shared
edits and combined checks with the reviewer. Split large assignments by
independent protocol route, with a single writer for each family file.

## Two-hour receiver run, 2026-12-13 UTC

**Budget about 64 hours of remaining effort, with a 36–113 hour range.**
That includes implementation, review and assembly. It excludes production
repairs, device trials and new reverse engineering where evidence is absent.

| Remaining work | Units | Minutes per unit | Central hours | Range in hours |
|---|---:|---:|---:|---:|
| One-way | 103 | 20 (12–35) | 34.3 | 20.6–60.1 |
| Partial | 31 | 50 (25–90) | 25.8 | 12.9–46.5 |
| Missing | 0 | 90 (45–180) | 0 | 0 |
| Combined review, export, checks | 1 | 240 (120–360) | 4 | 2–6 |
| **Total** | | | **64.2** | **35.5–112.6** |

The 19 previously Partial families in this sample had 98 scenarios.
The remaining 31 have 1,066. Eleven with 28 or more scenarios account for 889 scenarios,
439 gaps and 265 outstanding alarm cases. The biggest cost uncertainty
is the number of independently evidenced dialects behind a family name.
The 103 remaining One-way families have 578 cases. Of those families,
33 need alarm examples. Of the other 70, 58 have reads or subscriptions
and 12 have neither. The two new Partial families need decisions on
integration behavior before full acceptance.

| Coverage | 16:25:02 at `cba1d3923` | Assembled | Change |
|---|---:|---:|---:|
| Full families | 22 | 62 | +40 |
| One-way families | 126 | 103 | −23 |
| Partial families | 48 | 31 | −17 |
| Missing families | 0 | 0 | 0 |
| Full scenarios | 410 | 846 | +436 |
| Scenarios | 2,473 | 2,479 | +6 |
| Command rows | 142,618 | 145,173 | +2,555 |
| Open gaps across both instants | 1,004 | 755 | −249 |
| Lease pairs | 405 | 835 | +430 |
| Alarm-capable cases with enabled examples at both instants | 248/879 | 482/890 | +234 |

Started at 16:25:02. From 16:26:17 to 17:52:01 up to four concurrent slots processed
42 assignments. Acceptance of the last family ended at 17:53:20.
Assembly checks and challenges continued through the end of the run.
All 19 Partial families and 21 of 23 One-way families reached Full.
The other two moved to Partial when extra probes exposed seven gaps.
Of the original 256 gaps in the 42 families, 117 now reach success with
the modeled device and 139 have specific rejection expectations.
All 25,023 original rows were retained. Six routes and additional probes
brought this set to 440 scenarios and 27,578 commands after review.

Full measures snapshot coverage. A reproducible discrepancy can still have
a complete trace. For example, QMS Trimix meets the tracker criteria but
its zone mapping needs correction or contrary evidence. At scenario level
23 cases in eight mixed families still have no successful command.
There are 751 open gaps at the first instant and another four unique to
the second. Of 835 lease pairs, 832 pass both endings. Both instants
cover all 813 advertised clock actions. 408 alarm-capable cases still
lack a qualifying example.

### Work allocation and review

| Starting class | Assignments | Cumulative work | Mean | Median | Range |
|---|---:|---:|---:|---:|---:|
| One-way | 23 | 2 h 55 m 33 s | 7:38 | 7:09 | 4:25–13:15 |
| Partial | 19 | 2 h 22 m 39 s | 7:30 | 6:55 | 4:39–12:12 |
| Both | 42 | 5 h 18 m 12 s | 7:35 | 7:02 | 4:25–13:15 |

All four slots were active for 67 minutes, 78% of the dispatch window.
The median delay between handoff and acceptance was 2 m 15 s, the longest
12 m 15 s. Up to seven assignments were waiting for review. Sixteen
needed changes to executable material, including follow-ups and stronger
checks. Ten changed the model and fourteen changed tests, with overlap.
This comparison ignores formatting, comments and docstrings. Such changes
include additional coverage and do not all represent erroneous submissions.

Use four independent families per reviewer. Keep one writer per family's
model, inputs, output and focused tests. Centralize the shared clock,
call resolution, contract, index and final regeneration. Pause dispatch
when the review queue grows. One MLILY 0 receiver covered 164 cases in
13 m 15 s, including 27 variants and six GATT layouts. All 8,845 original
rows survived. The same approach handled EasyCtrl (38), CheersSleep (37)
and M Line (18). A cross-app family such as Keeson (32 bed types across
140 cases) should first be divided by app and proven protocol, with one
owner combining each family. Do not allocate one worker per layout.

Start the next pass with Bedgear (148 gaps), Goodvibe (104), Solace (75)
and Furnimove (52). These account for 379 of the 755 gaps. Check Bedgear's
sync availability by layout, Goodvibe's light settings and session gates,
Solace's saved positions and light state, and Furnimove's handset selection.
These are starting points for investigation. The error counts alone cannot
establish intent. Resolve the two new Partial families separately. Keep
documented write-only families available while shared changes are pending.

### Assignment measurements

UTC start and end measure dispatch through handoff, including setup.
Work is minutes and seconds. Acceptance is the local family commit.
Line counts use the reviewed model and the four-file commit's shortstat.
The later positive light probes, SmartBed setup and shared changes are listed
separately below.

| Family | Start–finish | Work | Accepted | Cases | Commands | Receiver lines | +/− | Commit |
|---|---|---:|---|---:|---:|---:|---:|---|
| `comfort_bed` | 16:26:17–16:30:42 | 4:25 | 16:35:05 | 2 | 124 → 138 | 122 | +297/−22 | `fc236a65f` |
| `luniosmart` | 16:26:24–16:32:08 | 5:44 | 16:38:30 | 6 | 198 → 210 | 143 | +879/−56 | `dd6478135` |
| `banville` | 16:26:32–16:32:45 | 6:13 | 16:38:53 | 6 | 365 → 393 | 232 | +829/−282 | `a1f630454` |
| `woosa` | 16:26:39–16:32:44 | 6:05 | 16:40:28 | 1 | 97 → 102 | 252 | +733/−180 | `4d4b5d55a` |
| `softide_eebb` | 16:30:56–16:36:56 | 6:00 | 16:41:14 | 7 | 498 → 512 | 118 | +553/−183 | `157cc2b8e` |
| `sonicsleep` | 16:32:22–16:41:49 | 9:27 | 16:45:10 | 6 | 294 → 366 | 238 | +4,210/−253 | `1ea71691d` |
| `vindo` | 16:33:30–16:40:08 | 6:38 | 16:41:35 | 1 | 63 → 67 | 168 | +2,010/−52 | `bc80b6000` |
| `minamoto` | 16:33:39–16:42:09 | 8:31 | 16:46:09 | 2 | 92 → 110 | 164 | +484/−14 | `206db4c59` |
| `eshine` | 16:37:29–16:42:08 | 4:39 | 16:46:32 | 3 | 183 → 187 | 138 | +359/−72 | `ac20cc8e5` |
| `active_sleep` | 16:40:34–16:47:53 | 7:19 | 16:48:35 | 1 | 134 → 140 | 229 | +5,237/−7,654 | `eb58fe293` |
| `rize_contempo_iii` | 16:41:58–16:48:05 | 6:08 | 16:49:58 | 4 | 256 → 264 | 136 | +294/−12 | `166f29a97` |
| `mattresspoint` | 16:42:22–16:48:35 | 6:13 | 16:50:22 | 3 | 227 → 242 | 190 | +916/−402 | `856820302` |
| `comfort_enhancements` | 16:42:31–16:49:25 | 6:55 | 16:51:48 | 7 | 376 → 410 | 245 | +575/−107 | `b490361ad` |
| `ambient` | 16:48:05–16:54:40 | 6:35 | 16:55:18 | 2 | 87 → 93 | 198 | +1,673/−1,045 | `3010c84db` |
| `emons` | 16:48:18–16:53:52 | 5:34 | 16:54:26 | 3 | 178 → 191 | 177 | +355/−18 | `10b4f3c42` |
| `relax_motion` | 16:48:48–16:55:58 | 7:10 | 17:05:05 | 8 | 430 → 446 | 273 | +733/−222 | `e9357cc48` |
| `symphony` | 16:49:39–17:01:51 | 12:12 | 17:05:29 | 7 | 604 → 661 | 434 | +2,451/−206 | `0f033243c` |
| `intellibed` | 16:54:02–17:00:54 | 6:52 | 17:05:14 | 2 | 84 → 96 | 241 | +535/−22 | `1f7ae149d` |
| `paramount` | 16:54:54–17:02:38 | 7:44 | 17:14:53 | 1 | 31 → 96 | 204 | +4,010/−105 | `ce72c4884` |
| `svane` | 16:56:19–17:06:13 | 9:54 | 17:15:12 | 4 | 212 → 244 | 189 | +1,065/−332 | `25ed7ea27` |
| `meisemobell` | 17:01:04–17:07:09 | 6:04 | 17:15:17 | 2 | 98 → 112 | 169 | +495/−47 | `52f18ffa3` |
| `meise_motion` | 17:02:00–17:10:16 | 8:16 | 17:15:23 | 2 | 144 → 156 | 291 | +658/−22 | `588520d64` |
| `ergomotion4` | 17:02:49–17:11:06 | 8:17 | 17:15:31 | 8 | 351 → 404 | 378 | +1,141/−216 | `0eed0535a` |
| `sinca_comfort` | 17:06:24–17:14:12 | 7:48 | 17:15:36 | 5 | 302 → 332 | 284 | +1,495/−46 | `14217501e` |
| `secret_motionbed` | 17:07:19–17:12:42 | 5:23 | 17:17:47 | 3 | 68 → 111 | 131 | +398/−30 | `7c8d8ab61` |
| `n32_motion_bed` | 17:10:26–17:16:07 | 5:40 | 17:17:52 | 1 | 66 → 75 | 149 | +457/−18 | `882ded43e` |
| `rize_aviada` | 17:11:23–17:18:31 | 7:09 | 17:19:11 | 1 | 63 → 71 | 171 | +381/−6 | `19b8476a6` |
| `simmons` | 17:12:54–17:21:27 | 8:34 | 17:22:46 | 8 | 267 → 428 | 254 | +3,160/−48 | `5bee3c6d9` |
| `m_firm_900` | 17:14:33–17:19:39 | 5:07 | 17:20:18 | 1 | 69 → 71 | 110 | +260/−3 | `d132e66b9` |
| `shus` | 17:16:19–17:23:46 | 7:27 | 17:24:20 | 6 | 401 → 417 | 201 | +2,746/−3,965 | `fe60e9cab` |
| `smartbed` | 17:18:46–17:30:53 | 12:07 | 17:33:02 | 13 | 1,129 → 1,182 | 540 | +4,804/−1,203 | `819042519` |
| `bedsense` | 17:19:52–17:26:13 | 6:21 | 17:26:54 | 12 | 783 → 855 | 218 | +2,062/−107 | `81627e4b2` |
| `easy_rest` | 17:22:27–17:29:58 | 7:31 | 17:30:51 | 9 | 531 → 568 | 347 | +1,707/−162 | `0fb4868bb` |
| `fsm_relax` | 17:23:57–17:30:29 | 6:32 | 17:31:14 | 5 | 119 → 189 | 180 | +599/−76 | `6340ae277` |
| `restonic` | 17:26:29–17:32:13 | 5:43 | 17:33:13 | 9 | 768 → 786 | 217 | +632/−164 | `998463f34` |
| `mlily0` | 17:30:13–17:43:28 | 13:15 | 17:46:52 | 164 | 8,845 → 9,491 | 372 | +3,185/−853 | `0aed526de` |
| `easyctrl` | 17:30:44–17:42:06 | 11:21 | 17:46:04 | 38 | 2,502 → 2,907 | 451 | +1,761/−391 | `28cec9b39` |
| `cheerssleep` | 17:31:05–17:42:28 | 11:23 | 17:46:11 | 37 | 1,853 → 1,954 | 410 | +2,895/−1,017 | `cf08b994c` |
| `mline` | 17:32:25–17:39:01 | 6:36 | 17:39:37 | 18 | 1,073 → 1,193 | 310 | +1,466/−131 | `cc6e1b351` |
| `qplus_app` | 17:39:13–17:48:27 | 9:14 | 17:49:16 | 8 | 255 → 446 | 265 | +3,000/−29 | `273b0610c` |
| `luna` | 17:42:18–17:52:01 | 9:43 | 17:53:20 | 7 | 363 → 385 | 613 | +1,264/−242 | `771794801` |
| `qms_trimix` | 17:42:38–17:51:03 | 8:24 | 17:51:44 | 7 | 440 → 475 | 253 | +8,376/−5,729 | `c408ea6de` |

### Family checks and failure classification

The reviewer compared the starting fixture and the accepted family
commit with the family-scoped check. Median wall time was 2.472 s before
and 2.715 s after. The latter uses `--require-full` except for Luna
and Q-Plus. Their ordinary checks passed, and strict checks took 2.417 s
and 2.626 s and flagged exactly the known routes. Times overlap other
work on the shared machine. Sizes exclude later assembly changes.

A success replaces a former declared failure after modeling device
behavior or selecting the supported route. A refusal explains a former
gap with a targeted negative test. The final column counts all intended
negative probes, including those outside the declared controls. Open
rows have no such exemption. Counts use command IDs, not two copies of
the same failure for two clock instants.

| Family | Snapshot bytes | Input bytes | Check before / after (s) | Gaps to success | Gaps to refusal | Open | All intended |
|---|---:|---:|---:|---:|---:|---:|---:|
| `comfort_bed` | 27,896 → 32,368 | 988 → 1,060 | 3.113 / 2.306 | 0 | 0 | 0 | 0 |
| `luniosmart` | 50,922 → 111,962 | 2,305 → 2,279 | 2.584 / 2.741 | 0 | 0 | 0 | 0 |
| `banville` | 106,276 → 127,731 | 2,806 → 1,516 | 2.557 / 2.969 | 0 | 0 | 0 | 0 |
| `woosa` | 29,952 → 39,281 | 234 → 301 | 2.297 / 2.823 | 0 | 1 | 0 | 1 |
| `softide_eebb` | 249,600 → 271,024 | 1,581 → 1,625 | 2.408 / 2.543 | 0 | 0 | 0 | 0 |
| `sonicsleep` | 70,220 → 381,892 | 1,518 → 2,815 | 2.911 / 2.823 | 0 | 0 | 0 | 6 |
| `vindo` | 17,306 → 109,210 | 483 → 529 | 2.665 / 3.237 | 16 | 1 | 0 | 1 |
| `minamoto` | 24,498 → 47,282 | 234 → 624 | 2.227 / 3.285 | 0 | 4 | 0 | 4 |
| `eshine` | 42,841 → 48,503 | 504 → 765 | 2.51 / 2.645 | 0 | 42 | 0 | 61 |
| `active_sleep` | 499,410 → 351,192 | 1,378 → 489 | 2.743 / 2.986 | 25 | 1 | 0 | 2 |
| `rize_contempo_iii` | 55,650 → 59,014 | 1,503 → 1,768 | 2.621 / 2.664 | 0 | 0 | 0 | 0 |
| `mattresspoint` | 81,864 → 108,710 | 1,182 → 885 | 2.35 / 2.509 | 0 | 0 | 0 | 33 |
| `comfort_enhancements` | 93,621 → 120,447 | 1,779 → 1,528 | 2.291 / 2.497 | 0 | 40 | 0 | 83 |
| `ambient` | 82,399 → 103,522 | 986 → 685 | 2.302 / 3.354 | 12 | 0 | 0 | 3 |
| `emons` | 51,010 → 58,269 | 1,384 → 1,468 | 2.202 / 2.25 | 0 | 1 | 0 | 9 |
| `relax_motion` | 124,985 → 136,322 | 2,534 → 3,559 | 2.44 / 2.562 | 24 | 0 | 0 | 39 |
| `symphony` | 154,721 → 271,647 | 1,959 → 2,966 | 2.645 / 2.689 | 23 | 0 | 0 | 49 |
| `intellibed` | 22,421 → 29,948 | 595 → 823 | 2.379 / 2.218 | 0 | 8 | 0 | 12 |
| `paramount` | 11,717 → 194,649 | 324 → 569 | 2.227 / 3.18 | 7 | 0 | 0 | 9 |
| `svane` | 106,284 → 181,679 | 2,724 → 1,738 | 2.26 / 3.582 | 2 | 3 | 0 | 3 |
| `meisemobell` | 31,776 → 46,218 | 1,122 → 1,063 | 2.33 / 2.765 | 0 | 0 | 0 | 4 |
| `meise_motion` | 39,816 → 54,420 | 561 → 616 | 2.286 / 2.838 | 0 | 0 | 0 | 5 |
| `ergomotion4` | 87,517 → 130,123 | 1,662 → 1,472 | 2.591 / 2.793 | 2 | 0 | 0 | 98 |
| `sinca_comfort` | 78,297 → 138,137 | 1,253 → 818 | 2.228 / 2.665 | 0 | 0 | 0 | 19 |
| `secret_motionbed` | 20,431 → 38,930 | 901 → 965 | 2.323 / 2.602 | 0 | 0 | 0 | 7 |
| `n32_motion_bed` | 16,991 → 27,219 | 169 → 245 | 2.148 / 2.145 | 0 | 0 | 0 | 13 |
| `rize_aviada` | 15,484 → 18,530 | 403 → 703 | 2.437 / 2.42 | 0 | 0 | 0 | 4 |
| `simmons` | 73,310 → 361,766 | 4,025 → 2,684 | 2.346 / 2.591 | 0 | 0 | 0 | 28 |
| `m_firm_900` | 15,741 → 16,557 | 378 → 677 | 2.53 / 2.293 | 0 | 0 | 0 | 0 |
| `shus` | 319,678 → 260,152 | 1,752 → 1,278 | 2.354 / 2.375 | 0 | 0 | 0 | 222 |
| `smartbed` | 278,765 → 458,486 | 3,312 → 1,917 | 2.852 / 3.164 | 2 | 15 | 0 | 84 |
| `bedsense` | 642,383 → 738,940 | 2,390 → 1,490 | 2.516 / 2.795 | 0 | 12 | 0 | 64 |
| `easy_rest` | 134,776 → 229,817 | 4,393 → 3,691 | 2.504 / 2.639 | 0 | 8 | 0 | 68 |
| `fsm_relax` | 93,598 → 175,593 | 1,507 → 1,765 | 2.614 / 2.687 | 4 | 0 | 0 | 2 |
| `restonic` | 187,774 → 206,443 | 2,317 → 2,477 | 2.701 / 3.262 | 0 | 3 | 0 | 129 |
| `mlily0` | 2,087,748 → 2,578,863 | 18,298 → 18,356 | 16.364 / 17.377 | 0 | 0 | 0 | 304 |
| `easyctrl` | 800,266 → 1,107,087 | 7,118 → 7,181 | 4.104 / 4.497 | 0 | 0 | 0 | 282 |
| `cheerssleep` | 493,395 → 591,240 | 7,214 → 7,280 | 3.683 / 4.096 | 0 | 0 | 0 | 1 |
| `mline` | 286,704 → 381,051 | 4,591 → 4,682 | 2.981 / 3.586 | 0 | 0 | 0 | 42 |
| `qplus_app` | 59,818 → 232,861 | 1,546 → 2,245 | 2.29 / 2.761 | 0 | 0 | 1 | 24 |
| `luna` | 137,501 → 162,305 | 3,325 → 3,128 | 2.674 / 2.374 | 0 | 0 | 6 | 39 |
| `qms_trimix` | 367,969 → 477,796 | 2,428 → 2,764 | 2.393 / 2.572 | 0 | 0 | 0 | 42 |

### Shared changes and follow-ups

UTC commit times overlap the assignment windows. Each entry uses its
parent as the shortstat baseline. The timing and completion entries
include regeneration of the affected files.

| UTC | Change | Files | +/− | Commit |
|---|---|---:|---:|---|
| 16:33:18 | Bind the initial hold deadline before the first movement | 4 | +51/−22 | `21b951e83` |
| 16:34:50 | Resolve SonicSleep alarm requests from recorded arguments | 2 | +21/−0 | `ab41e9207` |
| 16:40:59 | Retain distinct cover errors for receiver classification | 1 | +5/−1 | `eb8cba1b6` |
| 16:45:03 | Freeze wall time for standalone scenario captures | 2 | +11/−3 | `90224a81c` |
| 16:52:43 | Check typed SonicSleep and Symphony schedules for alarm coverage | 4 | +25/−7 | `7827fe05f` |
| 17:00:20 | Record cover STOP for motors without a global stop | 5 | +61/−5 | `57d1bb853` |
| 17:03:59 | Distinguish repeated characteristics by service in capture and replay | 5 | +103/−4 | `b802e6e1b` |
| 17:04:46 | Select a named renewable control when a cover only taps | 4 | +20/−8 | `4d671edad` |
| 17:14:23 | Distinguish interrupted submissions and identify response timeouts | 13 | +97/−68 | `be749f7fc` |
| 17:17:31 | Select receiver conditions independently of scenario labels | 11 | +48/−17 | `8ad2285f1` |
| 17:24:46 | Retire the superseded SHUS reply injector | 1 | +2/−42 | `a09454670` |
| 17:29:05 | Reject cancellations after the simulated write latency | 3 | +17/−4 | `4c15a63d6` |
| 17:31:34 | Drop the Caresse response hook from the legacy fake | 1 | +0/−24 | `ae69cc91c` |
| 17:40:13 | Exercise Easy Rest light-on in both reported power states | 3 | +29/−15 | `b52dcacea` |
| 17:40:52 | Exercise custom Ergomotion light-on after a confirmed power-off | 3 | +23/−3 | `33f87e4dd` |
| 17:56:29 | Describe clock precision and protect six new scenario IDs | 200 | +257/−202 | `36f2d950d` |
| 18:13:44 | Detect silent waits after the last command | 200 | +2,524/−2,478 | `141fe47ab` |
| 18:19:31 | Retain SmartBed capability restore alongside live discovery | 3 | +8/−2 | `46b0bda6d` |

### Independent evidence and limits

Checked 82 manifests covering 1,584 entries in 59 frozen report
directories. The model docstrings identify the sources and corrections.
The following table separates what the app establishes from choices made
to exercise the integration. Even an exact command match establishes no
physical result. Synthetic travel, timing and initial state are test inputs.

| Family | Frozen app and usable evidence | Limits or decision |
|---|---|---|
| comfort_bed | Comfort Bed 1.0.2, enum86 TX and capability RX | Held motion and capability delivery simulated |
| luniosmart | Lunio Smart+ 1.0.4, GATT roles, fragmentation, clocks | Modeled delivery of parser examples |
| banville | Banville Smart Control 0.0.1 and corrected P2 alarm vectors | No position report or physical interpretation of ambiguous massage codes |
| woosa | Woosa Sleep 1.1.9, fixed writes, slot and alarm reports | 23 inherited writes beyond this app's evidence have no simulated effect |
| softide_eebb | Corrected Luxury 2.0 Remote 1.0 and Softide BLE H 1.4 and M 1.3 | Timer samples and silent watchdog simulated |
| vindo | Vindö 1.0.18, suggested presets and measured-position parser | Travel, sample interval and watchdog simulated |
| sonicsleep | SonicSleep 1.0.4 and R179-A001, RX selection, alarms and raw angles | Simulated storage, motion and report cadence |
| minamoto | Minamoto Bed 1.1.4 and alarm follow-up, P1 checksums and P2 slot marker | Slot retention and replies simulated |
| eshine | Eshine E6000 1.0.1, T0 and required WRITE property | Reject WWR-only selection, no synthetic replies |
| active_sleep | Paramount Active Sleep 1.3.5, auth, settings, firmness and button echo | App suppresses the terminate callback. Hardware echo unverified |
| rize_contempo_iii | Contempo III, Jerome C3, Power Bob Ultra and Clarity II, 129 iFlex literals | No replies, runtime ATT mode unverified |
| mattresspoint | MattressPoint 1.0.3, two box routes and local alarm layout | Massage countdown simulated, integration serializes writes |
| comfort_enhancements | Comfort Enhancements 1.0.3, GATT refusal, alarm and clock writes | No usable alarm readback. Release timing differs |
| emons | Emons 1.0.4, 90 vectors, M0–M2 controls | App writes clock and alarm at discovery. Integration connects silently and limits alarm programming to M0 |
| ambient | Revised Ambient 1.1.11, confirmed heat and one-shot motion | No renewable hold or STOP. Split coupling unverified |
| relax_motion | Relax Motion 1.5.0, P1 status and P2 release | Legacy model 500 manually selected. No angle parser |
| intellibed | Sleep Genius 2.1.67 and Identify follow-up, silent motor STOP | Diagnostic replies simulated. Two anti-snore candidates unresolved |
| symphony | Symphony Sleep Sense 2.8.0 and repairs, split settings, alarms and SoundWave | Synthetic HILO GATT. Inherited compatibility calls have no inferred effects |
| paramount | Bed Operation 3.0.4, session, neutral, settings and position replies | No registration reply inferred on an existing link. Explicit interruption tested |
| svane | Svane Remote 1.8 rev 003 and audits, repeated UUIDs, masks and memory | Exact services matter. Physical movement and ATT mode unverified |
| meisemobell | MeiseMobell 1.2.8 and addendum, two clock and alarm layouts | Initial slots and ignored reply bytes simulated |
| meise_motion | meise.motion 1.0.3 and corrections, checked and raw frames | Sources disagree on the save flag offset. No verified save effect |
| ergomotion4 | Ergomotion 4.0, HUMP 3.7 rev 006, RGB, reconnect and C378–381 | Dismissal repeat discrepancy remains |
| sinca_comfort | The Comfort Bed App 1.0.2, alarm read and disable | App alarm setup fails before sending. Anti-snore refresh follows completion |
| secret_motionbed | Secret Motion Bed 1.0.2, INIT retry and link routing | Synthetic link loss. M1 and scheduling live on phone |
| n32_motion_bed | N32 Motion Bed 1.1.14 and corrections, slot, delete and preset hold | Storage and reply times simulated |
| rize_aviada | Rize Aviada 2.5 RIZE_LEG, 31 Nordic UART vectors | Different protocol from Aviada - O. Short-tap behavior differs |
| m_firm_900 | M-Firm 900 2.2, iFLEX frames and cadence | No status or clock. Synthetic GATT properties |
| simmons | SIMMONS 1.12.9 rev 004, independent TX/RX choice and two alarm slots | Startup queries serialized in the integration |
| shus | SHUS 1.0.1, split lifts, pressure controls, clock and alarms | Travel, pressure settling and heartbeat cadence simulated |
| bedsense | BedSense 1.8 round 002, memory probes and write echo | No complete hardware reply. Empty read simulated |
| easy_rest | Easy Rest 1.1.1, recheck and addendum, clock, light and alarm | Ordinary slot simulated. CB24 startup and CB254202 long-report differences remain |
| fsm_relax | FSM Relax 1.9 and Caresse 1.3, capability discovery and calibration | Caresse callback simulated. App and integration clear guards differently |
| smartbed | SmartBed 2.4.2, P1–P5 gates and alarm layouts | Audit recheck pending. Possible five-motor preset mismatch |
| restonic | Restonic 1.0.1, arm64 literals and memory availability | Parser inputs simulated |
| mline | M Line 1.2.2 and Audit001, five selectors, A5 alarms, truncated notification | Okin ED readback unconfirmed |
| easyctrl | EasyCtrl 1.3 and A95-F1, model/opcode matrix and incremental STOP | Model 324 LED state simulated. Timing boundaries retained |
| cheerssleep | CheersSleep 2.7.0, 23 literals and B0/D0 parser | No position or clock codec. Synthetic status samples |
| mlily0 | MLILY 0 3.1.1 and Dec 5 addendum, restored vs new alarms | Modeled travel and ACK delivery. Countdown rounding differs |
| qplus_app | Q-Plus 1.8 and MX repair 002, E10, V06, V11 and V17 | No alarm readback or inferred Memory 1 effect. MX control missing |
| qms_trimix | Adjustable bed 8.0 A136, 64 of 65 signed TX literals and seven callbacks | Callbacks injected. Android-only D8 14 unresolved, zone mismatch retained |
| luna | Luna 1.0.12 and A133 audits, seven transports, clock, alarms and matching ACKs | Xiaomeng MAC query silent. Meimeng unread-bank refusal retained |

### What review found

* **Luna** has three routes whose service advertises a 30,000 ms stream
  ceiling but whose validator permits at most 10,000 ms. All three
  preflights fail before the first write. The six canonical expiry and
  STOP rows stay open. Separate 10,000 ms motor calls under a renewable
  lease reach both endings. Meimeng deliberately refuses to overwrite an
  unread three-slot alarm bank.
* **Q-Plus** MX lacks the Zero Gravity control proven by E10
  (`040200001000`). This is the seventh new gap. The P1 adapter also
  accepts some positions outside the app's length, side and suppression
  gates. Check these independently of the MX control.
* **QMS Trimix** publishes `02 21` to the head bar. A136 maps it to the
  foot bar at 20%. The discrepancy is pinned, despite a green coverage
  result. A semantic mismatch cannot be expressed by counting failed calls.
* **Paramount** accepts STOP but can refuse a subsequent poll if a refresh
  is interrupted in flight. With no matching indication the integration
  deliberately blocks new requests until disconnect. Tests distinguish
  this guard from a lost device reply and from STOP between writes.
* **Ergomotion 4** sends one alarm dismissal where C381 shows four
  spaced 200 ms apart. **MLILY 0** computes one more minute than the
  app at both instants. With a synthetic **SmartBed** five-motor alarm
  echo, Zero Gravity decodes as Lounge. Verify the latter against actual
  receiver behavior before treating it as a defect.
* **EasyCtrl** has 14 extra presses at 1,000 ms and two Flat presses at
  100 ms in the virtual capture. Sixteen streams submit at 2,000 ms
  before the first STOP at 2,007 ms. Changing the monotonic clock to
  loop-relative time altered 5,820 command/instant comparisons in 367
  cases across 16 families, losing ten Suta controls. The file describes
  the actual binary64 clocks and rounding. These are timing sensitivities,
  not evidence of hardware behavior.

No production code was changed. Device requests can be diagnosed from the
file, but reproducing a reported value cannot prove that it is correct.
Keep the source assertions beside the models. In particular, a direct
STOP following gesture cleanup can duplicate frames the production scheduler
would suppress using preemption context.

### Combined validation and storage

| UTC | Measurement | Result |
|---|---|---|
| 16:26:47–16:29:33 | Baseline list and check | 0.202 s, 166.254 s. 2,473 cases |
| 17:53:31–17:56:16 | First assembly check | 165.037 s. 2,479 cases |
| 17:56:29–18:09:53 | Full project suite, four workers, before adding the finish timestamp | 107,625 passed, one skipped, 44 warnings, 804.502 s wall |
| 17:57:03–17:59:31 | Replay of controls and altered recordings | Two misses from the same stale ACK |
| 18:01:49–18:04:41 | Independent capture and field-level comparison | Only 2,476 plan finish times and two second-instant overrides added |
| 18:05:36–18:08:05 | Repeat the same perturbations | 440 controls pass and all 1,695 damaged examples detected |
| 18:08:05–18:10:43 | Opaque labels, sorted keys, separate host zone, access to capture inputs and models blocked | 2,479 scenarios and 140,961 renamed command IDs, no replay differences |
| 18:10:07–18:10:19 | Whole-project type check and targeted contract, Luna and replay tests | Passed, 58 tests. Lint passed |
| 18:10:23–18:13:16 | Regeneration under two hash seeds plus replay | 2,479/2,479 in 172.755 s, 495.234 s CPU. List at 18:10:48 took 0.174 s |
| 18:10:27–18:10:48 | Split/join, tracker, command survey and independent expansion | Same file bytes, tracker values and expanded digest |
| 18:11:15–18:11:19 | Compare all old command rows with final assembly | All 142,618 present. Identical change list before and after the new field |
| 18:11:53–18:11:58 | Drop or alter first and second finish times | Both Nordic Ergo cases reject both mutations |
| 18:13:36–18:13:38 | Reconstruct setup in two runtimes | Matching handles, properties, descriptors, config overlay, pulse values and manufacturer data |
| 18:13:44–18:13:50 | Pack all 59 implementation commits against the starting revision | 617,290 additional bytes for inputs and fixtures |
| 18:13:16–18:16:24 | Instrumented capture and replay | 24,582 branches. Investigated the 42 lost branches |
| 18:16:24–18:19:10 | All wire tests with four workers | 591 passed, 25 warnings, 165.974 s wall |
| 18:17:41–18:17:44 | Restore SmartBed P5 capabilities in isolation | Only saved entry data changed, all 13 routes replayed |
| 18:19:16–18:19:26 | Restore the prior SmartBed sonic setup alongside a cold P5 route | Update 2.419 s, strict 2.843 s, ten tests, independent contract, lint and type check passed |
| 18:19:38–18:20:11 | Export, independent readers, tracker, pack and traffic comparison after restore | Both digests agree across runtimes. Unchanged traffic delta. Final list 0.182 s |

The original schema 3 check took 293.243 s for 2,472 scenarios. Work
overlapped in both the original and later measurements, so small timing
differences are inconclusive. The uninstrumented two-seed check was 6.501 s (3.9%)
above this run's starting point. The worktree diff through `46b0bda6d`
covers 342 files, +73,915/−28,122 including snapshots. The 42 new
receiver modules together contain 10,409 lines after follow-ups.

**Terminal wait.** In Luna's last Sino frame action, replacing the
acknowledgment of 42 with the previous value 34 left all writes and
publications unchanged. The controller waited another 15 seconds. Two
independent perturbation selectors picked that exchange. Recording
`info.plan_end_ms` before drain and disconnect detected 56,125 ms
instead of 41,125 ms. In 3,152 of 4,952 built sessions, the last command
returned after the last observable activity. Three expected construction refusals
never run a plan. Only the two Nordic Ergo AFEG200 Dreamsense cases
need a second-instant override, from 22,947 to 25,747 ms.

The repeat challenge rejected 430 damaged lease endings, 383 altered
publications, 265 swapped replies, 253 changed report fields, 324 stale
clock payloads, two altered refusal reasons, eight other writes, 20
removed interruptions and ten changed service targets. These challenges
overlap by scenario. A successful response to an injected callback
establishes how the controller handled it. A physical bed may produce
different feedback.

**Traffic review.** Of 285,236 original command/instant comparisons,
5,942 changed in at least one reviewed field, including explanations.
In 932 the traffic itself changed while remaining nonempty. Another
192 reached the wire and 72 became silent. All 72 have matching
invocations and payloads elsewhere in the same scenario. These were 48
inactive massage operations, 16 RGB operations with power off, four
minimum-level decrements and four idempotent light requests. Added
positive on-after-off probes for Easy Rest and Ergomotion 4.

**Portability.** The joined export contains 8,159 distinct names,
including 2,467 plain method names, 5,285 entity names and ten with
mixed call shapes. Twenty-four repeated names within scenarios make
name-only dispatch ambiguous. Execute the ordered calls from the file.
Across 4,958 sessions the independent Python and JavaScript readers
agreed on 290,346 rows, 1,459,848 expanded operations, 55,881 device
events and 522,189 publications. Those include 5,046 service-qualified
operations and 628 interrupted submissions. The two readers agreed on
the completion-aware digest. A separate setup reconstruction matched
3,812 services, 10,133 characteristics, 23 descriptors and 35 cases
with manufacturer data. Those readers test the format. Only the real
controller replay exercises integration logic.

**Storage.** The split snapshots grew from 51,615,012 to 54,741,495
bytes. Inputs shrank from 791,991 to 790,175. One joined file grew
from 51,222,557 to 54,320,342 bytes, or 3,351,024 to 3,717,317 with
gzip level 6. The final export SHA-256 is
`057345d42310a4d6eefd7d8ea1b2d77aa24bd6520bec11a55a0842bd5bee936c`.
The 394 input and snapshot blobs packed from scratch with one thread
and no object or delta reuse occupied 3,584,375 bytes before and
3,968,930 after. Packing both endpoints used 4,169,144 and including
intermediate revisions used 4,201,666. These are controlled pack sizes,
not a prediction of transfer cost. Keep the split files in Git and
produce the joined export on demand. The main review cost is reading
fixture diffs. Use a per-command comparison and reserve changes touching
all family files for shared schema work.

### Coverage after restoring saved capabilities

The first instrumented pass found that SmartBed's live discovery had
displaced its saved startup state. Restoring that entry preserved the
cold-start case and recovered seven branches with no changes in writes,
times or publications. The counts below include that correction. They
measure only `beds`, `codec` and `profiles` under `--check`.

| Revision | Branches out of 56,206 | Percent | Executed lines |
|---|---:|---:|---:|
| Original schema 3 | 21,974 | 39.10% | 123,465 |
| Start of this run | 23,431 | 41.69% | 126,831 |
| Final assembly | 24,589 | 43.75% | 129,215 |

Against the start of this run the check gained 1,193 branches and lost
35, a net gain of 1,158. Against schema 3 the net gain is 2,615 branches.
From 18:19:32–18:21:30, 8,272 focused tests for the affected families
passed and separately exercised 24 of the 35 losses. These tests do
not contribute to the snapshot coverage figures.

Eleven formerly observed branches were absent in both measurements.
They include Active Sleep settings failing confirmation, CheersSleep
running out of MAC queries, FSM Relax missing capabilities or retrying,
Paramount seeing no supported axes, Symphony losing its current sound
state and Vindö lacking a fresh position. Keep these as candidates for
explicit fault cases alongside the successful sessions. No claim is
made about coverage from tests outside the measured set.

The final instrumented pass from 18:19:24 to 18:22:40 took 196.509 s
and replayed all 2,479 cases. After the SmartBed change, replay with
renamed IDs passed again from 18:19:50 to 18:22:34. The challenge from
18:20:10 to 18:22:42 reproduced all 440 controls and 1,695 expected
mismatches.
The full repository suite ran before the completion timestamp and
SmartBed follow-ups. The later checks targeted the affected behavior.

## Four families with 379 gaps, 2026-12-13 UTC

**Budget another 62.5 hours of effort, with a 35–110 hour range.**
Allow 20 minutes (12–35) for each of 103 One-way families, 50 minutes
(25–90) for each of 29 Partial families and four hours (2–6) for combined
review and checks. No family is Missing. Hardware verification, recovering
new evidence and production repairs are outside this estimate.

All 243 scenarios replayed identically at both instants. Solace and
GoodVibe reached Full. Bedgear and FurniMove still need app evidence for
eleven cases, leaving 232/243 Full. No hardware was tested and no
production code changed.

| Catalog | Start at `c822b1b37` | End at `da51f6a5e` |
|---|---:|---:|
| Full / Partial / One-way / Missing families | 62 / 31 / 103 / 0 | 64 / 29 / 103 / 0 |
| Full scenarios / total | 846 / 2,479 | 1,078 / 2,495 |
| Command rows | 145,173 | 147,068 |
| Open gaps across both instants | 755 | 396 |
| Lease pairs | 835 | 1,071 |
| Enabled alarms / advertised alarm cases at both instants | 482 / 890 | 525 / 928 |

### Time and changes

Started at 18:27:11. Four concurrent assignments used 49 min 8 s of
implementation time over 17 min 21 s. Initial acceptance ended at 18:50:47,
23 min 36 s after the start. Review overlapped implementation.
The receiver commits were verified on the pilot remote at 19:16:01.
Final test accounting finished at 19:39:02, 71 min 51 s after the start.
That includes the interrupted runs and extra checks below.
Each assignment owned its receiver, test, input and generated snapshot.
The reviewer handled the shared call formats, lease setup and index.
The table gives final receiver sizes and the diff of each family commit.

| Family | Implementation | First review | Scenarios Full / total | Commands before → after | Receiver lines | Git + / − |
|---|---|---|---:|---:|---:|---:|
| Solace | 18:29:02–18:38:13 | 18:39:03–18:40:32 | 22 / 22 | 1,253 → 1,753 | 399 | 2,804 / 969 |
| FurniMove | 18:29:41–18:40:47 | 18:41:05–18:44:30 | 12 / 18 | 695 → 1,034 | 408 | 2,387 / 476 |
| GoodVibe | 18:29:32–18:41:02 | 18:44:30–18:48:19 | 52 / 52 | 2,655 → 2,954 | 282 | 104,645 / 40,677 |
| Bedgear | 18:28:55–18:46:16 | 18:48:19–18:50:47 | 146 / 151 | 9,612 → 10,369 | 510 | 20,997 / 7,048 |

| Family | Input bytes | Snapshot bytes | Ordinary check, seconds | Strict check, seconds | Focused tests passed |
|---|---:|---:|---:|---:|---:|
| Solace | 6,827 → 6,410 | 310,739 → 469,839 | 2.563 → 2.751 | 2.751 | 499 |
| FurniMove | 2,715 → 7,391 | 235,892 → 382,896 | 2.852 → 2.887 | 2.880 | 404 |
| GoodVibe | 11,367 → 12,084 | 2,843,606 → 6,913,334 | 8.376 → 10.157 | 10.157 | 417 |
| Bedgear | 20,083 → 20,630 | 2,542,420 → 3,820,541 | 13.959 → 18.008 | 17.872 | 6,068 |

For green families the strict timing also serves as the ordinary check.
Focused counts are individual first-review runs.

- 18:34:29–18:36:45, `1584bd9f1`, +75/−1. Resolve a GoodVibe request
  using the capture's local time and an L2 Motion mode request using the
  supplied confirmation. Require an enabled local schedule for alarm credit.
  47 tests passed.
- 18:36:45–18:39:03, `35fdbb70d`, +10/−1. Record a public action before
  both leases when a previous control left the wrong side selected or a
  lock engaged. 43 tests passed.
- Family commits in order were `a33c654bc`, `1a4544421`, `0ce55fea9`
  and `08fe19c1f`. The GoodVibe diff includes its alarm menu check.
  Index promotion at 18:50:55 and 19:06:53–19:07:20 protected sixteen
  new IDs in `da51f6a5e` (+18/−2). All 196 family snapshots were unchanged
  by promotion. Final formatting in `d0660b3b6` changed three files, +130/−36,
  bringing the four receivers to 1,599 lines.
  Before this report the batch changed 24 files, +131,030/−49,174.
  Its Python diff was +2,690/−4.

### What happened to the failures

| Family | Previous gaps | Now write | Intended rejection | Open gaps | Other unexplained failures |
|---|---:|---:|---:|---:|---:|
| Solace | 75 | 57 | 18 | 0 | 0 |
| FurniMove | 52 | 0 | 52 | 0 | 12 |
| GoodVibe | 104 | 102 | 2 | 0 | 0 |
| Bedgear | 148 | 38 | 90 | 20 | 0 |
| Total | 379 | 197 | 162 | 20 | 12 |

The 197 newly successful probes had needed receiver behavior or corrected
setup. No original declared gap was attributed to a confirmed integration
bug. The 162 intended rejections are a subset of the 1,360 marked rows,
which include old undeclared actions and new negative controls. The
tracker's gap count omits undeclared actions. FurniMove therefore has
a blank gaps cell and still correctly reads Partial.

Compared all 14,215 original commands at both instants. Of 28,430 rows,
410 gained traffic, 248 changed traffic and 12 stopped writing. All 12
were Solace recalls that now correctly reject a slot without a saved
value. Separate successful recalls remain. The only old call description
change was the explicit MLILY session refusal at both instants.
All 192 other snapshot families stayed byte-identical.

The batch now has 243 scenarios and 16,110 rows, including 235 renewable
hold pairs and one finite probe on the unnamed Solace fallback. Two
factory refusals, one refused connection and four legacy peripherals
without a hold have no lease. All 61 advertised clocks and 89 alarm
cases have examples at both instants. The legacy peripheral cases
exercise existing operations only.

### Evidence and discrepancies

Verified 22 report manifests and three later VivaSleep manifests
(2,041 checksum entries). GATT layouts, initial state, response timing
and physical effects are simulated.

**Solace.** HomeKobo 1.4, Sweet Night 1.0.6, SealyMotionFlex 1.0.3,
Sophie 1.0.6 with A124-001, Sleep Sophie 4.0 and FlexiRest 1.0.4 supplied
command literals, callback fields and gates. Setting the advertised name
as well as the entry name corrected Sophie routing. Five new automatic
routes check discovery. MotionFlex sets its clock on connect.
Thirteen brightness probes lack the advertised feature and five memory
probes lack a saved slot.

HomeKobo's Q1 `03 12 00 AA/AB` markers arrive at 307 and 814 ms.
Home Assistant publishes the two memory flags only on programming echoes
at 74,294 and 74,322 ms. Q2's `03 06 00 0A/0B` markers work immediately.
HomeKobo's N-MASS callback also reads massage levels the controller ignores.

**FurniMove.** The December FurniMove 2.0.1 recheck and Dunlopillo 2.2
supplied discovery, offline keys and status fields, with 23 and 67
reproduced vectors. For the distinct 2.2.0 app, only archived row 157
dispositions and the frozen handset catalog were available. Some reset
and mode keys have only frame-level checks. The 52 declared failures
were massage controls absent on the chosen handset. Six DOT layouts
still fail light on and off. D034 identifies length and byte 13 but
lacks a complete reply.

On 83126, combined motion still writes while child lock is reported.
The 2.0.1 UI blocks motion. The evidence leaves that behavior unsettled
for 2.2.0. The lease setup explicitly unlocks. Dunlopillo CU170 blocks
and resumes motion on lock and unlock. A separate case tests an ignored
nine-byte read followed by a full ten-byte light report. Reversing the
RF and CSS discovery order changes both motor framing and rename target.

**GoodVibe.** Good Vibe Sleep 2.0.1, Power Bob Base 1.0.9, Galaxy Bed
Control 3.3.0 and MLILY Control 5.0.2 supplied menu gates, motion fields
and alarm formats. The first audit remains partial. For all 46 renewable
routes a telemetry field moves on virtual time. Motor speed, starting
angle, stored companion name and alarm records are synthetic.

The empty product selection and dual-role MLILY RM still reject. Two
old probes require that refused connection. A new split-role case tests
existing RM writes without synthetic peripheral replies. Across both
instants the 102 MLILY light probes gained traffic, 88 subscriptions
changed characteristic and twelve clock frames advanced with the added
work. Bob SH restores a valid side before both holds.

**Bedgear.** Bedgear 2.0.1, L2 Motion 2.0.2 with A1/A2, MoodBase 1.0.5,
ErgoBed 1.0.3, Adjustable Lift Bed 1.0.4 and VivaSleep 1.0.4 with its later
audits supplied handset, bind, mode, alarm and status formats. The model
enabled 38 L2 Motion quick toggles. Eighty-six VivaSleep requests need
confirmation. The four L2 Motion mixer sliders require Custom mode.
Every wrapped route writes all four values after selecting Custom. Only
L2 Motion has independent evidence for rejecting the other mode. Leave
the 20 Bedgear, MoodBase and VivaSleep probes open.

MoodBase disables at the reported 08:15. Suppressing the long settings
report until the first alarm write restores the 06:45 fallback. A direct
clock probe on a non-E ErgoBed still writes despite the app's E-only
startup gate. The `bedgear:13` stream submits a final refresh at its
2,000 ms deadline and begins release at 2,007 ms.

### Cross-family verification

| UTC | Check or follow-up | Outcome |
|---|---|---|
| 18:29:37–18:37:36 | Baseline list, family timings and global check | List 0.157 s. Global check 170.824 s |
| 18:49:05–18:52:14 | First combined check | 2,488/2,490 in 188.980 s. Okimiki inherited the GoodVibe menu check despite having a separate alarm action |
| 18:52:45–18:56:35 | Limit alarm recognition to the exact controller, rerun | Okimiki 5/5, GoodVibe 52/52. Global 2,490/2,490 in 186.827 s without changing Okimiki |
| 18:56:40–19:00:14 | First coverage comparison | Gained 203 branches, lost three |
| 19:02:38–19:04:00 | Restore MoodBase fallback alongside alarm readback | 151/151 identical, five mixer cases Partial |
| 19:03:35–19:06:41 | Exercise both RF/CSS orders, short-read recovery and restore the RF default | 18/18 identical, six DOT cases One-way |
| 19:07:30–19:10:38 | Final list and two-seed check with replay | List 0.172 s. Global 2,495/2,495 in 186.961 s |
| 19:07:45–19:08:14 | Export, independent readers and ID comparison | All 2,472 schema 3 scenarios and 140,089 command IDs remain |
| 19:08:49–19:10:27 | File-only challenges on the four families | 243/243 originals reproduced. Corruption results below |
| 19:10:42–19:14:09 | Final instrumented check | 206.353 s, 204 branches gained and none lost against batch start |
| 19:12:30–19:15:18 | File-only replay after renaming every scenario and 142,369 commands | 2,495/2,495 identical in 167.632 s with capture helpers and input files blocked |
| 19:15:13–19:15:33 | Formatting and checks in `d0660b3b6` | Unchanged syntax trees, 27 tests, Ruff and whole-project ty passed |

The first full-suite run from 18:50:55 to 19:05:13 found two
FurniMove lease failures. The old mixed layout selected RF, while the
first split assigned the original ID to ordinary framing. Restoring RF
on that ID and adding an ordinary case preserved both paths with no
change to the standalone tests. An unrelated Simmons Blue cancellation
test recorded only STOP with a 1 ms motion window and left a task at teardown.
It passed in isolation and in the 83-test rerun with the affected
families and standalone leases. The next full run from 19:07:25 to
19:14:41 ended at 65% with SIGTERM. Another run from 19:15:33 to
19:18:00 ended the same way at 16%. Neither gave a pytest failure
or an out-of-memory event.

The final run used four disjoint groups to limit the cost of a restart.
The recorded path lists covered all 1,010 tracked test files exactly
once. The three large groups each used four workers under `heavy`.

| UTC | Files | Passed | Skipped | Wall seconds |
|---|---:|---:|---:|---:|
| 19:18:24–19:28:11, snapshot guard and affected tests, serial | 12 | 231 | 0 | 586.697 |
| 19:28:16–19:31:52, remaining A–G | 287 | 26,163 | 0 | 216.123 |
| 19:31:56–19:34:34, remaining H–P | 322 | 29,596 | 0 | 158.531 |
| 19:34:39–19:38:41, remaining Q–Z | 389 | 51,696 | 1 | 242.533 |
| **Total** | **1,010** | **107,686** | **1** | **1,203.884** |

The one skip is the existing fractional heart-rate example for the
integer-only MM record. A separate check with skip reasons confirmed it
at 19:39:02. No retry is counted twice.

The final uninstrumented check cost 16.137 s more (+9.4%). These are single
observations on a shared host. Branch counts use the same
56,206 branches in `beds`, `codec` and `profiles` throughout. Coverage
rose from 24,589 (43.75%) to 24,793 (44.11%). Executed lines rose from
129,215 to 129,540. Solace added 59 branches, Bedgear and FurniMove
49 each, GoodVibe 43 and the shared FF frame module four.

Replay detected all 236 changed final lease writes, 241 changed
publications, 63 stale clock-dependent payloads, three altered refusal
details and four other changed writes. It caught 59/59 swaps selected
for a changed report field. Of 64 more general reply swaps, 60 changed
an observable output. The other four were HomeKobo massage samples.
Substituting a different saved-memory slot on those same four routes
changed a later write in every case. A matching replay cannot show
that all app-recognized fields are consumed.

### Storage and next assignments

The 196 snapshot files and index grew from 54,741,495 to 60,395,993 bytes.
The input files grew from 790,175 to 795,698 bytes. The joined export
grew from 54,320,342 to 59,974,031 bytes, or 3,717,317 to 4,097,381
with gzip level 6. The final SHA-256 is
`96dd18627e5f987d842b91280b98297ca5695dbf256d3cd19fdae49c70cf3cda`.
Packing the 394 input and snapshot blobs from scratch on one thread
used 3,968,930 bytes before and 4,368,690 after. Including their history
over the batch used 4,484,580 bytes, an increase of 515,650 bytes.

GoodVibe accounts for 72% of the raw increase. On that family, 202,346
of 209,854 publications repeated the previous value for the same key
in the session. Keep the order and timestamps. Git stores the repetition
efficiently and the command comparison is much easier to review than
raw lines. Across 4,990 sessions independent Python and JavaScript
readers matched on 294,136 rows, 1,485,832 operations, 64,117 device
events and 668,065 publications. Setup reconstruction also agreed
on 3,854 services, 10,168 characteristics, 23 descriptors and 35 cases
with manufacturer data.

Keep one reviewer for four parallel families. Time alone understated
the review cost. All four needed additional tests or changes before
acceptance. For the next four, consider Hush Base, Jensen, MotionFlex
and Kaidi. Their 61 cases contain 118 of the remaining 396 gaps and
exercise connection failure, saved-memory state, light discovery and
product capabilities. Keep Richmat and Keeson separate until the
13 and 32 bed types in those families are matched to their source reports.

## Discovery, memory and enrollment, 2026-12-13 UTC

**Allow another 60 hours of effort, with a 33–105 hour range.** This
uses the [original rates](#sizing-for-a-production-rollout) for 103 One-way
families at 20 minutes each (12–35), 26 Partial at 50 minutes each (25–90)
and four hours (2–6) for final review and checks. No family is Missing.
The tracker still rates 20 individual scenarios Missing in six mixed
families. The number of gaps alone gives a poor estimate of remaining
work. A single discovery refusal accounted for 38 of the old gaps, while
one successful enrollment needed a new way to carry state across a disconnect.
The estimate assumes usable app evidence. It excludes new app research,
hardware testing, production repairs and time spent waiting for a free worker.

All 71 cases in this batch replayed at both instants. Jensen, MotionFlex
and Kaidi reached Full. Hush Base has two Full and two Partial routes.
The eight remaining failures point to two likely controller defects.
No production files changed.

| Catalog | Start at `9822a945b` | End at `db252ddae` |
|---|---:|---:|
| Full / Partial / One-way / Missing families | 64 / 29 / 103 / 0 | 67 / 26 / 103 / 0 |
| Full scenarios / total | 1,078 / 2,495 | 1,147 / 2,505 |
| Command rows | 147,068 | 148,448 |
| Gaps across both instants | 396 | 286 |
| Lease pairs, including finite probes | 1,071 | 1,141 |
| Enabled alarms / advertised alarm cases at both instants | 525 / 928 | 547 / 931 |

### Four assignments and acceptance

Started at 22:28:54. The four assignments took 35 min 3 s combined
over 9 min 55 s of parallel work. Each owned a receiver, focused test,
input and generated snapshot. Shared changes and first review overlapped
that work. First acceptance ended at 22:50:09. Receiver changes were
complete by 22:56:56, 28 min 2 s from the start. The table counts final
receiver lines and the net diff of the four owned files, including review.
Final verification ended at 23:32:32, 63 min 38 s from the start,
including the JMC vector follow-up and a second whole-suite run.

| Family | Implementation | First review | Cases before → after | Full | Commands before → after | Receiver lines | Git + / − |
|---|---|---|---:|---:|---:|---:|---:|
| Hush Base | 22:31:58–22:40:11 | 22:43:25–22:47:07 | 3 → 4 | 2 | 153 → 213 | 307 | 811 / 78 |
| Jensen | 22:32:05–22:39:50 | 22:40:09–22:43:25 | 4 → 6 | 6 | 327 → 537 | 317 | 5,365 / 983 |
| MotionFlex | 22:32:10–22:41:53 | 22:47:07–22:48:10 | 37 → 40 | 40 | 2,643 → 2,971 | 453 | 2,060 / 355 |
| Kaidi | 22:32:18–22:41:40 | 22:48:11–22:50:09 | 17 → 21 | 21 | 1,009 → 1,791 | 444 | 9,073 / 1,809 |

| Family | Input bytes | Snapshot bytes | Check before → after, seconds | Strict check, seconds | Focused tests passed |
|---|---:|---:|---:|---:|---:|
| Hush Base | 997 → 1,427 | 37,908 → 63,906 | 2.814 → 2.280 | 2.358 | 1,416 |
| Jensen | 1,672 → 2,198 | 98,822 → 337,710 | 2.309 → 2.486 | 2.486 | 403 |
| MotionFlex | 10,909 → 7,910 | 681,950 → 852,406 | 3.671 → 4.560 | 4.560 | 361 |
| Kaidi | 8,418 → 6,472 | 428,218 → 943,277 | 2.483 → 2.784 | 2.784 | 2,334 |

For the three Full families, the final strict run also supplies the check
time. Hush Base replayed 4/4 with the ordinary check. Its strict check
failed exactly the two L400 routes. Focused counts are separate runs.

| UTC completed | Commit | Scope | Files | Git + / − |
|---|---|---|---:|---:|
| 22:36:44 | `f2a715b55` | Hush request fields and time controls | 5 | 58 / 6 |
| 22:37:59 | `cebe3c602` | Monitored movement and isolated app memory | 3 | 41 / 3 |
| 22:39:55 | `bd6bc0db9` | Recorded advertisements, enrollment order and app state on reconnect | 4 | 57 / 8 |
| 22:43:25 | `76657e484` | Jensen and LinOn, including hardware memory and reconnect | 4 | 4,544 / 983 |
| 22:47:07 | `2cad029fa` | Hush Base, including restored NXZ200 | 4 | 811 / 78 |
| 22:48:10 | `2b4107f2e` | MotionFlex and the power-on capability check | 5 | 1,899 / 413 |
| 22:50:09 | `a57fcef80` | Kaidi, Rize enrollment and existing ComfyDS session test | 5 | 9,075 / 1,812 |
| 22:50:40 | `3b460e484` | Protect nine more scenario IDs in the index | 1 | 11 / 2 |
| 22:55:33 | `bbae6e4e2` | Retain speaker status and observe MotionFlex menu replies | 3 | 559 / 336 |
| 22:56:56 | `db252ddae` | Add and index Jensen's configuration timeout | 5 | 783 / 1 |
| 23:19:13 | `90a8d0762` | Freeze the additional JMC vectors and check their live inputs | 2 | 48 / 3 |

Before documentation the net diff was 28 files, +17,492/−3,251. Python
accounted for 19 files, +2,905/−24, including 1,521 receiver lines.
The four assignments needed no edits to one another's files. The old
ComfyDS test directly created a fixed-reply client. Switching that test
to the shared capture factory made it exercise the same receiver again.

### Failure accounting and evidence

| Family | Old gaps | Now succeed with receiver or setup changes | Intended rejections | New gaps | Full / total |
|---|---:|---:|---:|---:|---:|
| Hush Base | 38 | 0 | 38 | 8 | 2 / 4 |
| Jensen | 30 | 27 | 3 | 0 | 6 / 6 |
| MotionFlex | 25 | 0 | 25 | 0 | 40 / 40 |
| Kaidi | 25 | 0 | 25 | 0 | 21 / 21 |
| Total | 118 | 27 | 91 | 8 | 69 / 71 |

All 4,132 original commands remain. No successful command began failing
and no command lost all its traffic. The 91 expected rejections are a
subset of 176 explicitly marked rows, including undeclared actions and
new negatives. Three previously undeclared Jensen position reads now
succeed too. At each instant nine old commands gained traffic and 14
changed existing operations. The other 192 families stayed byte-identical.

Both instants cover expiry and STOP on 46 streaming and 19 latched
routes. The five routes with finite movement use bounded interruption
probes, three Hush and two Kaidi. The refused connection cannot move.
All 27 advertised clocks and 28 advertised alarm cases in this batch
have positive examples. L400's missing calendar surfaced by comparing
to the app, outside the advertised clock set.

Verified 953 file checks across 15 frozen manifests at 22:35:23,
plus 25 MotionFlex follow-up checksum entries at 22:54:24. The reports
provide the protocol evidence. Device state, travel and delivery timing
are simulated unless the source specifies them. No hardware was tested.

**Hush Base.** Hush Base 1.0.5 attempts 001 and 002 and the corrected
003 transport, control, auxiliary and product reports establish the
write-property requirement. The write-without-response-only layout
keeps 51 failed rows with zero GATT activity. The other two original
layouts subscribe to RX and retain all 856 writes over both instants.
The restored NXZ200 profile at index 22 exercises a W1 calendar and
weekday 07:30 alarm, query, readback and deletion. The L400 countdown
to 03:00 and cancellation both get acknowledgments.

Two issues remain visible on each L400 layout. The product-specific
report queues a calendar when alarm modes are available. The inherited
controller gates startup and explicit clock sync on repeating alarms
instead, so it sends no calendar. The controller also compares the RGB
operation prefix to light availability at product index 6. Index 7
is the RGB flag. It rejects ordinary color, timer and off. The auxiliary
narrative calls the light RGB, but its own product matrix and the
product 046 callbacks support the ordinary commands. These four failed
probes per layout stay open for production review.

**Jensen.** Adjustable Sleep 2.0.37 and 2.0.29 supply JMC400 command,
session and notification evidence. The position query, axes and limits
also use the [JMC400 hardware notes](docs/beds/jmc.md). Version 2.0.29
stalls before LinOn writes. Version 2.0.37 supplies the working route,
and Svane Remote 1.8 corroborates the UUIDs only. Home Assistant sends
one LinOn STOP pair per release where the app repeats it.

The three JMC400 layouts each changed seven old command streams, covering
startup, Flat polling, recalls 2–4 and two position targets. Each early
recall of an empty first slot has a successful counterpart after a save.
App memory is isolated by storage key and capture instant. A forced loss
at 175 ms makes the next refresh fail at 307 ms. The controller then
authenticates on a new connection and recalls saved state. A box type 4 case
exercises its single hardware slot. The last case withholds warm-up and
configuration replies. After two five-second waits, the slider queries
the other axis and preserves it in the new target.

**MotionFlex.** Richmat MotionFlex 1.0.2 and the December corrections
establish the selectable Series 1–3 profiles, the retained AW profiles,
service ordering and repeat-alarm add, list and delete. The RGB light
has color selection and close, with no separate power-on verb. The
planner now checks explicit on support and retains the 25 rejected
calls. Both mixed discovery orders and malformed capability reports
are covered. All 24,914 original operations across both instants match.
The shipped picker cannot reach the AW profiles. Home Assistant skips
their third menu query. Raw angles are diagnostic only. The old
synthetic speaker sample stays separate from the documented menu
reply, with no claim about its physical audio effect.

**Kaidi.** Rize 1.4.2, ComfyDS 1.0.0, KomfyD 1.0.9 and the accepted
Isleep 1.6.3 and Floyd 1.0.7 corrections supply the mesh layouts.
The original Floyd report lacked a seal. Isleep's own controller has a
separate snapshot. The 25 old gaps comprised 24 unsupported global
massage actions and one enrollment without a mode 09 sighting.
All original writes retain their bytes, modes and relative timing.

The positive enrollment starts with a fresh room and a recorded
manufacturer advertisement. Product 140 receives the room assignment,
reports `020300`, disconnects, rejoins and acknowledges enrollment
exactly once before movement. Other probes exercise lock ownership,
unlock, delayed recall and battery-dependent movement. Floyd and
Seat 1+2 expose finite movement only. Phone alarms send ordinary
presets. The legacy Seat controller sends `1c/1d` for global STOP,
bytes identified as Flat in later Isleep and Rize reports. It also
refreshes controls those apps send once. The later reports cannot
establish what older hardware does with those writes.

### Discovery and replay checks

| UTC | Check | Result |
|---|---|---|
| 22:31:08–22:34:13 | Baseline list, family checks and global check | List 0.231 s. Replayed 2,495/2,495 in 172.672 s |
| 22:50:31–22:53:40 | First combined coverage run | Replayed 2,504/2,504 in 189.342 s. Gained 231 branches and lost ten |
| 22:53:43–22:56:56 | Restore missed branch paths | Seven MotionFlex speaker branches and three Jensen timeout branches recovered |
| 22:56:56–22:59:54 | Final two-seed global check | Replayed 2,505/2,505 in 178.329 s. List 0.172 s |
| 22:57:04–22:57:22 | Joined export, standalone reader and independent decoding | All 5,010 sessions agreed |
| 22:57:22–22:57:42 | Family replay and altered inputs | All 71 original cases matched and every selected mutation was detected |
| 22:58:06–23:00:52 | Sorted export with renamed IDs and capture helpers disabled | 2,505/2,505 in 165.321 s |
| 23:00:03–23:03:15 | Final instrumented run | 2,505/2,505 in 192.428 s. Gained 231 branches and lost zero |
| 23:03:16–23:16:43 | Whole suite, four workers | 107,728 passed, one skipped, one failed in 807.584 s |
| 23:16:44–23:19:13 | JMC vector review, added checks and strict replay | 403 focused tests passed, 6/6 Jensen cases replayed |
| 23:19:13–23:32:32 | Final whole suite, four workers | 107,742 passed, one skipped, 44 warnings in 799.007 s |

The first full run caught an incomplete JMC vector inventory outside
the Jensen test files. It required every write to match a known literal.
Across both instants, 1,948 writes matched fixed vectors. The 22 PIN
writes matched the configured digits, all 34 recalls used a saved
position, and 40 slider targets preserved the latest measurement of the
other axis. Added the ten distinct synthetic targets and one alternate
PIN to the inventory. The original subset check stays intact. A new
test rejected a valid target from another slot and a slider write with
an outdated foot value at both instants. The test-only change left the
reference and the integration untouched. Whole-project type checking,
Ruff and formatting of the new files passed. The only skip was the
existing fractional rate example for the integer-only MM record.

On the same 56,206 branches in the controllers, codecs and profiles,
coverage rose from 24,793 (44.11%) to 25,024 (44.52%). Executed lines
rose from 129,540 to 130,027. Kaidi gained 72 branches, Hush Base
and Jensen 49 each, Casper Base 30, MotionFlex 28, shared GATT writes
two and JMC one. The ordinary check took 5.657 s longer (+3.3%).
These are single observations on a shared host.

Replay used only the joined reference for protocol inputs. Changing all
scenario IDs, 143,599 command IDs and JSON key order preserved every
result. Reserved lifecycle, lease and command-limit keys stayed intact.
Capture builders, family inputs and receiver files were blocked.
Independent Python and JavaScript readers agreed on 296,896 command
executions, 1,494,924 operations, 66,555 device events and 685,199
publications. They also reconstructed 3,851 services, 10,173
characteristics, 23 descriptors and 35 factory manufacturer maps.

The first negative check exposed 14 MotionFlex cases where replacing
a menu reply changed no recorded output. Sampling the parsed state
after each notification made those changes visible. Ten Kaidi swaps
had exchanged two equivalent reports of local lock ownership. Both
an unlock and a different owner were detected on all ten cases.
The final challenges also detected 70 altered lease writes, 70 changed
publications, 38 changed report fields, 57 swapped replies, 29 stale
clock-dependent payloads, one service change and one changed refusal.
The challenge groups overlap.

The 196 snapshot files and index grew from 60,395,993 to 61,346,711
bytes. Inputs shrank from 795,698 to 791,709 bytes. The joined file
grew from 59,974,031 to 60,924,238 bytes, or 4,097,381 to 4,218,665
with gzip level 6. Final SHA-256 was
`5ab0218dc506216f98347bbd72895d0b916b4b3531ea930544a42406acec8775`.
Packing just the input and snapshot blobs used 4,368,690 bytes before
and 4,485,376 after. Including their batch history used 4,501,832
bytes, an increase of 133,142. Keep the split files in Git and generate
the joined export on demand.

### Planning the next four families

Count each command once per scenario, taking the union over both
instants and following aliases. The catalog has 5,531 failed outcomes
without an explanation. Only 284 of them count as declared gaps. The two
other declared gaps are BedTech movement probes that returned normally
without the expected write. This leaves 5,247 unmarked failures outside
the gap count. Some concern optional actions that a particular layout
never offers. Check those gates against the app before marking them.
The 103 One-way families alone account for 1,919 unmarked outcomes.

Keep one owner for shared support and acceptance with four parallel
family assignments. Review added 251 receiver lines and three scenarios
to the first submissions, including the end-to-end enrollment case.
Compare covered production branches and challenge the recorded replies
as part of acceptance. The first successful replay missed both the
speaker and timeout paths. Run the combined suite once per batch.

Next consider SUTA (57 cases, 20 gaps), MotoMotion (3, 19), Limoss
(5, 17) and Majestic Home (31, 12). Together they have 96 cases, 4,873
commands, 68 gaps and 700 unmarked failures. Check the three unsuccessful
SUTA names against the app's product selection. Two Limoss startup
timeouts account for 14 of its gaps. Keep the legacy route distinct from
Limoss Remote when matching evidence.
