#!/usr/bin/env python3
"""Keep the APK Protocol Audit tracker issues readable.

The rules are described in docs/apk-analysis/TRACKERS.md.

    apk_tracker_guard.py check <issue> <file|->   lint a draft body
    apk_tracker_guard.py guard <event.json>       workflow mode for issues.edited

Guard mode restores the previous body when an edit breaks the rules and the
previous body passed them, and recomputes a queue's Status counts after a clean
edit. Standard library only, so the workflow needs no setup.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from collections import Counter
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class Tracker:
    # Exact ordered "## " sections, with optional byte budgets.
    sections: tuple[tuple[str, int | None], ...]
    max_bytes: int | None
    intro_max_bytes: int = 1200
    has_queue: bool = False
    allow_hashes: bool = True
    queue_header: str = ""


# Record tables grow with every accepted unit. A body limit stays under GitHub's
# 262,144-character cap on an issue body.
_QUEUE = Tracker(
    sections=(
        ("Status", 2500),
        ("Goal", 2000),
        ("Hardware validation policy", 3000),
        ("Queue", None),
        ("Definition of done", 1500),
        ("History", 800),
    ),
    max_bytes=None,
    has_queue=True,
    allow_hashes=False,
    queue_header="| Order | Status | App | Version | Details |",
)

TRACKERS: dict[int, Tracker] = {
    # The first queue, closed as finished on 2026-12-13, and the queue that continues it.
    # #1670 also names each app's iPhone version, so a row can be found by either store's name.
    436: _QUEUE,
    1670: replace(_QUEUE, queue_header="| Order | Status | App | iPhone | Version | Details |"),
    443: Tracker(
        sections=(
            ("Operational audit method", 34000),
            ("Mandatory implementation convergence", 4500),
            ("Early analyses and tracker updates", 2000),
            ("Accepted evidence records", 180000),
            ("Accepted batch ledger", 60000),
            ("History", 800),
        ),
        max_bytes=250000,
    ),
    447: Tracker(
        sections=(
            ("Purpose", 1000),
            ("Acceptance and exclusion rules", 4000),
            ("Early-analysis intake", 40000),
            ("Accepted exclusions", 60000),
            ("Accepted evidence records", 150000),
            ("Routing", 2000),
            ("Exit gate", 800),
            ("History", 800),
        ),
        max_bytes=250000,
    ),
}

QUEUE_START = "<!-- phase4-queue:start -->"
QUEUE_END = "<!-- phase4-queue:end -->"
QUEUE_HEADER = _QUEUE.queue_header
IPHONE_QUEUE_HEADER = TRACKERS[1670].queue_header
# Rows from either layout come out of queue_rows with these six cells.
QUEUE_COLUMNS = ("Order", "Status", "App", "iPhone", "Version", "Details")
# Every queue status and its label in the Status count table, in lifecycle order.
STATUSES: dict[str, str] = {
    "MERGED": "Merged",
    "FOLLOW-UP": "Follow-up",
    "PARTIAL": "Partial",
    "IN REVIEW": "In review",
    "IN PROGRESS": "In progress",
    "QUEUED": "Queued",
    "BLOCKED": "Blocked",
    "OUT OF SCOPE": "Out of scope",
}
# These statuses always link their implementation PR in the Details cell.
PR_STATUSES = frozenset({"MERGED", "FOLLOW-UP", "PARTIAL", "IN REVIEW"})
COUNTS_HEADER = "| Status | Count |"
MAX_QUEUE_CELL = 160
# A formal cluster's app cell also lists its member packages, so it may run longer.
MAX_APP_CELL = 400
_CLUSTER_APP = re.compile(r"`cluster-\d{3}` · `[\w.]+`(?:, `[\w.]+`)*")
# One "name (code)" per package, for example "1.2.3 (45)" or "1.0 (1), 2.1 (19)".
# An iPhone build number may have dots: "1.2.3 (1.2.3)".
_VERSION = r"\S+ \(\d+(?:\.\d+)*\)"
_VERSIONS = re.compile(rf"{_VERSION}(?:, {_VERSION})*")

PR_URL = "https://github.com/kristofferR/ha-adjustable-bed/pull/"

_HASH = re.compile(r"\b[0-9a-f]{40,}\b")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_PR_MENTION = re.compile(r"PR #\d+")
_PR_LINK = re.compile(r"\[PR #(\d+)\]\(" + re.escape(PR_URL) + r"(\d+)\)")
_NOISE = re.compile(r"https?://\S+|`[^`]*`|\b[0-9a-f]{12,}\b|\]\([^)]*\)")


def marker(number: int) -> str:
    return f"<!-- apk-tracker:{number} -->"


def _split(lines: list[str]) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Split a body into its intro and its "## " sections, ignoring code fences."""
    intro: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    fenced = False
    for line in lines:
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if not fenced and line.startswith("## "):
            sections.append((line[3:].strip(), [line]))
        elif sections:
            sections[-1][1].append(line)
        else:
            intro.append(line)
    return intro, sections


def _size(lines: list[str]) -> int:
    return len("\n".join(lines).encode())


def _compacted(line: str) -> bool:
    """Prose with its spaces squeezed out, the signature of budget compaction."""
    text = _NOISE.sub("", line)
    return len(text) >= 100 and text.count(" ") / len(text) < 0.08


def _queue_table(lines: list[str]) -> tuple[str, list[list[str]]]:
    """The queue table's header and the raw cells of its rows; raises ValueError when malformed."""
    try:
        start, end = lines.index(QUEUE_START), lines.index(QUEUE_END)
    except ValueError:
        raise ValueError(f"queue table must sit between {QUEUE_START} and {QUEUE_END}") from None
    rows = [line for line in lines[start + 1 : end] if line.strip()]
    if len(rows) < 2 or rows[0] not in (QUEUE_HEADER, IPHONE_QUEUE_HEADER):
        raise ValueError(
            f"queue table must start with the header {QUEUE_HEADER} or {IPHONE_QUEUE_HEADER}"
        )
    return rows[0], [
        [cell.strip() for cell in row.strip().strip("|").split("|")] for row in rows[2:]
    ]


def _columns(header: str) -> list[str]:
    return [cell.strip() for cell in header.strip("|").split("|")]


def queue_rows(lines: list[str]) -> list[list[str]]:
    """Every queue row as the six QUEUE_COLUMNS cells; a table without iPhone gets it empty."""
    header, rows = _queue_table(lines)
    columns = _columns(header)
    return [
        [dict(zip(columns, cells, strict=False)).get(name, "") for name in QUEUE_COLUMNS]
        for cells in rows
    ]


def _visible(cell: str) -> str:
    """Cell text as rendered: link labels without their targets."""
    return _LINK.sub(r"\1", cell)


def _lint_queue(lines: list[str], header: str) -> list[str]:
    try:
        found, rows = _queue_table(lines)
    except ValueError as error:
        return [str(error)]
    if found != header:
        return [f"queue table must start with the header {header}"]
    columns = _columns(header)
    problems: list[str] = []
    seen: set[str] = set()
    for cells in rows:
        if len(cells) != len(columns) or not cells[0]:
            problems.append(
                f"queue row needs {len(columns)} cells and an order ID: {'|'.join(cells)[:80]}"
            )
            continue
        named = dict(zip(columns, cells, strict=True))
        order, status, app = named["Order"], named["Status"], named["App"]
        version, details = named["Version"], named["Details"]
        if order in seen:
            problems.append(f"queue row {order} appears twice")
        seen.add(order)
        if status not in STATUSES:
            problems.append(f"queue row {order}: status must be one of {list(STATUSES)}")
        # The PR link is the row's most important fact: every PR mention must be a link.
        linked = _PR_LINK.findall(details)
        if len(linked) != len(_PR_MENTION.findall(details)) or any(a != b for a, b in linked):
            problems.append(f"queue row {order}: write each PR as [PR #N]({PR_URL}N)")
        if status in PR_STATUSES and not linked:
            problems.append(f"queue row {order}: a {status} row links its PR")
        if status == "FOLLOW-UP" and not _PR_LINK.sub("", details).strip(" ·-,:;"):
            problems.append(f"queue row {order}: a FOLLOW-UP row says what is deferred in Details")
        if status in ("BLOCKED", "OUT OF SCOPE") and not details:
            problems.append(f"queue row {order}: a {status} row says why in Details")
        if version and not _VERSIONS.fullmatch(version):
            problems.append(f"queue row {order}: write the version as name (code), e.g. 1.2.3 (45)")
        if app.startswith("`cluster-") and not _CLUSTER_APP.fullmatch(app):
            problems.append(
                f"queue row {order}: write a cluster as `cluster-NNN` · `package`, `package`"
            )
        for column, cell in named.items():
            limit = MAX_APP_CELL if column == "App" else MAX_QUEUE_CELL
            if len(_visible(cell)) > limit:
                problems.append(f"queue row {order}: cell over {limit} characters")
    return problems


def count_table(rows: list[list[str]]) -> list[str]:
    """The Status section's count table for these queue rows."""
    counts = Counter(cells[1] for cells in rows)
    table = [COUNTS_HEADER, "|---|---:|", f"| Total | {len(rows)} |"]
    return table + [f"| {label} | {counts[status]} |" for status, label in STATUSES.items()]


def with_counts(body: str) -> str:
    """A queue body with its count table recomputed from the queue."""
    lines = body.replace("\r\n", "\n").split("\n")
    start = lines.index(COUNTS_HEADER)
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    return "\n".join(lines[:start] + count_table(queue_rows(lines)) + lines[end:])


def lint(number: int, body: str) -> list[str]:
    """Return every rule the body breaks; an empty list means it passes."""
    tracker = TRACKERS[number]
    body = body.replace("\r\n", "\n")
    lines = body.split("\n")
    problems: list[str] = []

    if lines[0].strip() != marker(number):
        problems.append(f"the first line must be {marker(number)}; nothing goes above it")
    if tracker.max_bytes is not None and len(body.encode()) > tracker.max_bytes:
        problems.append(f"body is {len(body.encode())} bytes, over its {tracker.max_bytes} budget")
    if "<!-- run-" in body:
        problems.append("run journal blocks (<!-- run-...) do not belong in tracker bodies")
    if not tracker.allow_hashes and _HASH.search(body):
        problems.append(f"#{number} holds no hashes; seals belong in the evidence trackers")

    intro, sections = _split(lines)
    if _size(intro) > tracker.intro_max_bytes:
        problems.append(f"intro is over {tracker.intro_max_bytes} bytes; status goes in sections")
    titles = [title for title, _ in sections]
    expected = [title for title, _ in tracker.sections]
    if titles != expected:
        problems.append(f"sections must be exactly {expected}, found {titles}")
    budgets = dict(tracker.sections)
    for title, section in sections:
        budget = budgets.get(title)
        if budget is not None and _size(section) > budget:
            problems.append(f"section {title!r} is over its {budget} byte budget")
        if tracker.has_queue and title == "Queue":
            problems.extend(_lint_queue(section, tracker.queue_header))
        if tracker.has_queue and title == "Status" and COUNTS_HEADER not in section:
            problems.append(f"the Status section holds the count table {COUNTS_HEADER}")

    for index, line in enumerate(lines, 1):
        if _compacted(line):
            problems.append(f"line {index} reads as compacted text: {line[:80]}")
    return problems


def _api(method: str, path: str, payload: dict[str, str] | None = None) -> dict:
    request = urllib.request.Request(
        f"https://api.github.com/{path}",
        method=method,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def guard(event: dict) -> int:
    """Check one issues.edited event; restore the previous body if the edit broke the rules.

    A clean queue edit whose Status counts no longer match its queue gets them recomputed.
    """
    number = event["issue"]["number"]
    previous = event.get("changes", {}).get("body", {}).get("from")
    if number not in TRACKERS or previous is None:
        return 0
    edited = event["issue"]["body"] or ""
    problems = lint(number, edited)
    path = f"repos/{os.environ['GITHUB_REPOSITORY']}/issues/{number}"
    if not problems:
        print(f"#{number}: edit follows the tracker rules")
        if not TRACKERS[number].has_queue:
            return 0
        counted = with_counts(edited)
        if counted != edited.replace("\r\n", "\n") and (_api("GET", path)["body"] or "") == edited:
            _api("PATCH", path, {"body": counted})
            print(f"#{number}: updated the Status counts")
        return 0
    for problem in problems:
        print(f"::error title=#{number} tracker rule::{problem}")
    if lint(number, previous):
        print(f"#{number}: the previous body also breaks the rules, so it is not restored")
        return 1
    if (_api("GET", path)["body"] or "") != edited:
        print(f"#{number}: the issue changed again after this edit, so it is not restored")
        return 1
    _api("PATCH", path, {"body": previous})
    print(f"#{number}: restored the previous body; see docs/apk-analysis/TRACKERS.md")
    return 1


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="lint a draft body")
    check.add_argument("issue", type=int, choices=sorted(TRACKERS))
    check.add_argument("body", help="body file, or - for stdin")
    guard_parser = commands.add_parser("guard", help="workflow mode for issues.edited")
    guard_parser.add_argument("event", help="path to the GitHub event payload")
    args = parser.parse_args(argv)

    if args.command == "guard":
        with open(args.event, encoding="utf-8") as handle:
            return guard(json.load(handle))
    if args.body == "-":
        body = sys.stdin.read()
    else:
        with open(args.body, encoding="utf-8") as handle:
            body = handle.read()
    problems = lint(args.issue, body)
    for problem in problems:
        print(problem)
    if not problems:
        print(f"#{args.issue}: body follows the tracker rules")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
