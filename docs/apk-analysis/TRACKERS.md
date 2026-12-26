# APK Protocol Audit tracker issues

Four GitHub issues hold the audit's durable public state. They are reference
pages, not logs. A reader should learn the current state of any work unit from
one table row, without scrolling past run history.

| Issue | Owns |
|---|---|
| [#1670](https://github.com/kristofferR/ha-adjustable-bed/issues/1670) | The current queue, one row per work unit, and its counts |
| [#436](https://github.com/kristofferR/ha-adjustable-bed/issues/436) | The first queue, closed as finished on 2026-12-13 and kept as its record |
| [#443](https://github.com/kristofferR/ha-adjustable-bed/issues/443) | The audit method and gates, plus accepted evidence for scheduled queue rows |
| [#447](https://github.com/kristofferR/ha-adjustable-bed/issues/447) | Early and post-cutoff analyses: intake, accepted exclusions and their records |

#436 finished with 321 of its 396 units merged. Its 11 `PARTIAL` and 5
`FOLLOW-UP` rows count as done: what they leave open is too niche to keep a
queue for. Its 31 `BLOCKED` rows, mostly apps that can no longer be downloaded,
continue in #1670 under the same order IDs. #436 takes no new rows.

A new app, or a new version of one, gets a `QUEUED` row at the end of #1670
before work on it starts. Its order ID is the next free `A` number counted
across both queues; #436 ends at A197. A weekly check finds new versions of audited
apps and adds the ones that matter as "Update of" their finished row, which stays as it
is. See [Updates to audited apps](APP_UPDATES.md).

## The final step: record the PR

The most important step of every work unit is its last one. When the unit's
implementation PR opens, and again when it merges, record the PR in the same
task:

1. Put `[PR #N](link)` in the #1670 queue row's Details and set its Status to
   `IN REVIEW` when the PR opens. When it merges, the row becomes `MERGED` only
   if the unit's ledger accounts for the whole accepted report, every in-scope
   item has shipped and the unit's scenarios are `FULL` in the
   [wire snapshot tracker](#wire-snapshot-tracker). A PR that fixes one aspect, such as pairing or one
   receiver kind, leaves the rest of the row open. A PR that leaves
   useful APK-backed controls, layouts or routes unimplemented lands as
   `FOLLOW-UP`, and Details names what is missing. A PR that merges all
   practical BLE controls while static audit residue or server-only catalogs
   remain open lands as `PARTIAL`.
2. Put the same PR link in the unit's evidence row, in the Implementation column
   of #443 (scheduled rows) or #447 (early and post-cutoff work).
3. Regenerate and publish the [queue view](https://plans.kristofferr.com/d/ch8geif5zzyg)
   and the [live status page](https://plans.kristofferr.com/d/1aydd9y2s65x) from #1670.

A unit is not finished, and its task is not complete, until #1670, its evidence
row and the queue view all show the PR link. The guard rejects a `MERGED`,
`FOLLOW-UP`, `PARTIAL` or `IN REVIEW` row without one, and any `PR #N` written
without its link.

```sh
gh issue view 1670 --json body --jq .body > 1670.md
curl -s https://plans.kristofferr.com/d/1aydd9y2s65x/raw > status-current.html
python3 .github/scripts/apk_queue_view.py queue 1670.md > queue.html
python3 .github/scripts/apk_queue_view.py status 1670.md status-current.html > status.html
# then publish both with the html-communication skill's scripts/publish.sh
```

Both pages read #1670 live in the browser, and the status page also reads the
GitHub pull request list, so a #1670 edit shows on the next page load. Publishing
refreshes the snapshot that `/raw` readers see. The queue view is built from
#1670 alone. The status page keeps its run note, the `<section id="run">`
paragraph, which is the only part edited by hand.

## Queue rows

Each #1670 row is `| Order | Status | App | iPhone | Version | Details |`.
#436 keeps its record's layout, without the iPhone column:

- **Order** is the row's stable ID. Its position in the table is its place in
  the queue.
- **Status** is one of `MERGED`, `FOLLOW-UP`, `PARTIAL`, `IN REVIEW`,
  `IN PROGRESS`, `QUEUED`, `BLOCKED` or `OUT OF SCOPE`, as the queue's Status
  section defines them.
- **App** is the app name and its package, for example
  ``MotoSleep · `com.HHC.MotoSleep` ``. A formal cluster lists its member
  packages instead, for example
  `` `cluster-010` · `com.okin.bedding.glory`, `com.okin.bedding.tranquil` ``.
  An app that only exists for iPhone has its name alone, followed by its bundle ID
  once the app is acquired. In #1670 the name
  links the app's Android store page: Google Play while the app is there,
  otherwise the store or APK mirror that still has it, for example
  ``[MotoSleep](https://play.google.com/store/apps/details?id=com.HHC.MotoSleep) · `com.HHC.MotoSleep` ``.
  A name stays plain when no store has the app any more.
- **iPhone** is the App Store version of the same app, often under another
  name, as a link to its listing, for example
  `[MotoSleep](https://apps.apple.com/app/id1147552446)`. Add `(delisted)` when
  it is gone from the App Store and `(probable)` when the match is a guess.
  Write `—` when no iPhone version was found.
- **Version** is the analyzed or acquired build as name (code), for example
  `1.2.3 (45)`, with one entry per cluster package. It is empty until an app
  is acquired. An iPhone build number may have dots, as in `1.2.3 (1.2.3)`.
- **Details** holds the PR links and a few plain words: what is deferred, why a
  row is blocked or out of scope. No audit IDs or process terms.

The guard workflow recomputes the Status counts after every edit, so never
edit them by hand.

### iPhone apps

An iPhone-only app keeps its row when it is audited, like any other app. When it turns out
to be a [full duplicate](IPHONE_APPS.md#check-for-a-duplicate-first) of an Android app:

- Remove its row from #1670. Its order ID is not used again.
- Android app in #1670: add the listing to that row's iPhone cell. A cell with a listing
  already gets the new one after a comma.
- Android app in #436: that table has no iPhone column, so add
  `iPhone: [name](App Store link)` at the end of the row's Details. This is the one kind of
  edit #436 still takes.

Edit the Android row first, so the listing is never missing from both.

## Where run status goes

Run progress has its own homes. Worker launches, review rounds, CI results,
retries, authorizations, receipts and handoffs go in the machine-local run
handoff and the [live status page](https://plans.kristofferr.com/d/1aydd9y2s65x).
They never go in a tracker body or a tracker comment.

## Editing a tracker

Change only what moved, in place:

- Work on a unit starts, resumes or stops: set its Status to `IN PROGRESS`, or
  back to `QUEUED` or `BLOCKED` with the reason, as soon as it happens. The live
  pages read #1670, so this edit is what keeps them current.
- A unit changes stage: edit its queue row in #1670. The counts follow.
- A report or cluster is accepted: add one row to the matching evidence table
  (#443 for scheduled rows, #447 for early or post-cutoff work). Give the
  package, exact version, seals and a short note in plain words.
- An implementation PR opens or merges: follow the final step above. The PR
  body holds the ledger totals and exclusions; the ledger itself stays
  machine-local with the audit report.

Never:

- Add text above the first section, or add, rename or reorder `##` sections.
- Prepend or append a dated "current run" journal or status paragraph anywhere.
- Copy the same paragraph into several trackers. Link to the owning tracker.
- Put hashes, review state or CI state in a queue. Queue cells are short status
  lines, at most 160 visible characters, with every PR written as a link.
- Name a formal cluster by its ID alone. Its App cell lists its member
  package IDs.
- Abbreviate or strip spaces to fit a size budget. If a record does not fit,
  it belongs in the implementation PR body or the handoff.
- Post status comments on a tracker issue.

## Guard

`.github/scripts/apk_tracker_guard.py` encodes these rules: the fixed first-line
marker, the exact section list, section and body size budgets, the queue table
format with linked PRs and versions, and readable prose. Check a draft before
publishing it:

```sh
python3 .github/scripts/apk_tracker_guard.py check 1670 draft.md
gh issue view 1670 --json body --jq .body | python3 .github/scripts/apk_tracker_guard.py check 1670 -
```

The `APK tracker guard` workflow runs the same check on every edit to the four
issues. When an edit breaks a rule and the previous body passed, it restores the
previous body and fails the run, so the failure shows in Actions and nothing
needs to be cleaned up by hand. After a clean queue edit it recomputes the
Status counts.

To change the structure itself, for example to add a section, change the
`TRACKERS` table in the guard script in a reviewed PR first, then edit the issue.

## Wire snapshot tracker

[#936](https://github.com/kristofferR/ha-adjustable-bed/issues/936) tracks how much of each bed family the wire snapshot
pins. Its tracker block has one row per family, with the status `FULL`,
`ONE-WAY`, `PARTIAL` or `MISSING` as the block defines them. The block is
generated from `tests/fixtures/wire_snapshot/`, so it is never edited by
hand:

```sh
gh issue view 936 --json body --jq .body > 936.md
python3 .github/scripts/wire_snapshot_tracker.py issue 936.md tests/fixtures/wire_snapshot/ "$(git rev-parse --short=8 HEAD)" > 936-new.md
gh issue edit 936 --body-file 936-new.md
python3 .github/scripts/wire_snapshot_tracker.py page 936-new.md > tracker.html
# then publish tracker.html with the html-communication skill's scripts/publish.sh
```

The `Wire snapshot tracker` workflow runs the first three steps whenever the
snapshot changes on `main`. The one hand-written part is the Notes column, which
the generator keeps: put the open PR's link there, or who has the family. The
[published view](https://plans.kristofferr.com/d/0w26gdrvsp7l) reads #936 live,
and publishing refreshes the snapshot that `/raw` readers see.
