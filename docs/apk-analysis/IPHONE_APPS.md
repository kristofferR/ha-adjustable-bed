# iPhone apps

Some bed apps exist only for iPhone. They go through the same audit as an Android
app: clean-room analysis, one audit and one recheck, implementation, wire snapshot
and trackers, as [the coordinator workflow](phase4-coordinator-workflow.md) describes.
This page covers what differs.

## Files

Decrypted IPAs live in the main checkout, which is not the task worktree. They stay
machine-local:

- `disassembly/ipa/not-analyzed/` holds apps that wait for a verdict or an audit.
- `disassembly/ipa/analyzed/` holds the finished ones.

A file is named `<bundle ID>-<App Store version>.ipa`. Move it to `analyzed/` when its
report is accepted or it is recorded as a duplicate. An app whose analysis is blocked
stays in `not-analyzed/`.

## Check for a duplicate first

Many iPhone apps are the iPhone version of an Android app the queue already covers,
often under another name. Search both queues, #1670 and #436, by maker, screenshots and
listing text. Then compare the iPhone app itself with that Android app's build and
frozen report: its texts, model and remote tables, layouts, commands, scan rules and
services. Matching screenshots or a shared maker prove nothing on their own.

- **Full duplicate:** every bed, remote, layout, command, scan rule and feature in the
  iPhone app is also in the Android app. It needs no audit. Remove its row from #1670
  and add its listing to the Android app's row, as
  [the tracker rules](TRACKERS.md#iphone-apps) describe. When the iPhone app has a name
  of its own, its users search for that name, so make sure setup and the bed guide
  name it.
- **Anything else:** it gets a full audit of its own. An unread or unclear part counts as
  a difference.

The comparison is triage, not evidence. Whoever does it sees the integration and the
other app's report, so they may never be the analyst for that app, and nothing from the
comparison goes into an analyst's input.

## Audit

Stage the run as for an Android app, with the IPA as the only file in the delivery set.
The [analyst prompt](phase4-analyst-prompt.md) and [tooling guide](TOOLING.md#6-iphone-apps)
have a section for iPhone apps. Fill the prompt's identity from the app's `Info.plist`,
and the signer from the certificate in its main program. State under known acquisition
limitations that the store encryption was removed, so page hashes in the code signature
no longer match.

The Android sandbox does not contain the iPhone tools. Before the inputs are sealed, copy
the `ipsw` binary to `input/tooling/host-bin/`, and add a read-only bind of `/opt/ghidra`
to `namespace.sh`. Both work offline.

The report and its `analysis.json` keep the same schema. The bundle ID is the package ID.

## Implement

Nothing differs from an Android app. Apps that arrive together share one PR when they
share a codec or a family, and otherwise get one each.
