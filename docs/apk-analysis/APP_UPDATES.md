# Updates to audited apps

An audit covers one exact build. This page describes how a newer build of an
audited app is found, judged and, when it matters, sent to the queue. It runs by
itself: nobody has to look for updates.

An update matters when a user of the integration would notice it: a new bed,
remote or layout, a new or changed command, a changed handshake, timing or
release, new names or services in discovery, or a new feature on a bed we
support. Rebuilt SDKs, ads, shops, sleep sounds, translations and redesigns do
not.

## What happens every week

`scripts/apk_updates.py run` starts from a systemd timer on Omarchy, on Sunday
night. No model runs until there is something to judge.

1. It reads the version of every audited app from Google Play and compares it
   with the newest build we analyzed or judged. The queue's Version column alone
   is not enough, because an audit sometimes used a newer build than its row says.
   Units that are still open are left out, since they pick up the latest build
   anyway.
2. It downloads each newer build and compares its texts, constants, shipped tables
   and methods with the last build on disk. This covers native, Flutter and React
   Native apps.
3. It writes one digest per update. Texts that several unrelated vendors share are
   dropped as library noise. Codes, UUIDs, model names and clear bed words are
   always kept, because sibling apps share those too.
4. If any update waits for a verdict, it starts one T3 thread to judge them all.
   Updates that never got a verdict come back the next week. A build is only compared
   with one that was analyzed or judged, so nothing is lost when an even newer build
   arrives first.

Packed code or an unreadable file is reported as **could not compare**. It never
counts as a skip. A build that Play and the mirror both refuse is tried again every
week, and is reported the same way after four weeks.

Everything is machine-local, in `disassembly/output/app-updates/` in the main
checkout: `state.json` holds the last judged build of each app with its verdict and
reason, `builds/` the downloaded builds and `digests/` the comparisons.

## Judge the updates

```sh
/usr/bin/python3 -I scripts/apk_updates.py show
/usr/bin/python3 -I scripts/apk_updates.py verdict <package> <code> skip "<reason>"
/usr/bin/python3 -I scripts/apk_updates.py verdict <package> <code> queue "<what is new>"
```

Give every waiting update one verdict. The code is the new build's version code, in
brackets in the first line of its digest.

- **Queue** when a bed, remote, layout, command, name or feature is new, also when
  our code already knows it from a sibling app. The digest names the file that
  contains it, but this app's users may still not get it. A rewritten app, or one that
  could not be compared, is queued too.
- **Skip** when nothing a user would notice is new. Give the reason in a few words.
  How the phone scans, asks for permission or reconnects does not matter, unless the
  names or services it looks for changed.
- **Look at the code first** when a native app lists classes of its own for
  Bluetooth, the protocol, the remote or a control page, and no text explains why. A
  changed delay, repeat or release leaves no new text, and an update that changes
  only that still has to be queued:

  ```sh
  /usr/bin/python3 -I scripts/apk_updates.py code <package> <class> [<class> ...]
  ```

  It decompiles those classes from both builds, prints the values and calls that
  differ, and leaves the files to read. A newer compiler moves values around, so read
  the code before calling a difference real. If it is still unclear, queue it.

Native libraries are only checked for changes, and so are tables that could not be read.
Queue the update when a changed one could belong to the bed's own code. Player, camera and app-framework libraries change with
every SDK update and do not matter.

A code or model name counts when it plausibly belongs to a bed or its controller.
Phone models and constants of image, video and encryption libraries turn up in the same
lists. The full text list is sorted, so search it for related names, not for neighbours.

A Flutter or React Native digest lists texts only, so a change in timing alone does
not show there.

Do not trust the release notes to rule anything out. Some name a new bed, but many
updates that say "target SDK" or "bug fixes" add commands.

`queue` adds a `QUEUED` row at the end of #1670 and checks it with the tracker
guard. The app's finished row stays as it is. Write what is new in plain words, at
most 100 characters, for example "recliner and a new control box". Then publish the
queue view as [the tracker rules](TRACKERS.md#the-final-step-record-the-pr)
describe. Skipped updates never touch a tracker.

Finish with one short message: what was queued and why, what was skipped and what
could not be compared. Do not start an audit.

## Audit an update

A queued update is a changed input to an accepted report, so it gets
[a scoped repair and a scoped recheck](phase4-coordinator-workflow.md#audit-once-recheck-once),
never a fresh full run. The analyst gets the new build, the old build and the frozen
report of the same app, and covers what differs. This is the one case where a run may
start from an earlier report.

Judging an update is triage, not evidence. The judge sees the integration's code, so
the judge may never be the analyst for that app, and a digest never goes into an
analyst's input.

## When the check fails

The timer retries a failed run twice, and shows a desktop notification when that does
not help. After two weeks without a finished run it starts a thread to repair the check.
Look at the log first:

```sh
journalctl --user -u apk-updates.service -n 100
```

The usual causes are an expired Play login, a changed Play response, a tracker table
that no longer parses, or retired models in the script's `JUDGES`. If only Kristoffer can renew the login, say exactly what
is needed.

## Setup

The timer runs the script from `origin/main`, so a merged change takes effect without
an update to any checkout. It needs:

- `~/.local/share/apk-play/` with `apkeep`, `gpdetails/gpdetails` and the Play
  credentials in `.cred/`. Never print or copy the credentials.
- `gh`, `t3`, `aapt` and `git` on the path.
- `apk-updates.timer`, `apk-updates.service` and `apk-updates-failed.service` in
  `~/.config/systemd/user/`.

`apk_updates.py check` lists newer builds without downloading anything.
