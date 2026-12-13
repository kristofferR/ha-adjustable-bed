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
