"""The wire snapshot tracker block in #936 follows the snapshot and keeps its hand-written notes."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from scripts import wire_store

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS = _ROOT / ".github" / "scripts"
sys.path.insert(0, str(_SCRIPTS))
_SPEC = importlib.util.spec_from_file_location(
    "wire_snapshot_tracker", _SCRIPTS / "wire_snapshot_tracker.py"
)
assert _SPEC and _SPEC.loader
tracker = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = tracker
_SPEC.loader.exec_module(tracker)


def _scenario(module: str | None, bed_type: str, gaps: int, *statuses: str) -> dict:
    return {
        "info": {"bed_type": bed_type, "module": module, "gaps": [f"gap{n}" for n in range(gaps)]},
        "commands": {f"command{n}": {"status": status} for n, status in enumerate(statuses)},
    }


SNAPSHOT = {
    "schema": 3,
    "scenarios": {
        "clean": _scenario("clean.controller", "clean", 0, "ok", "no_writes"),
        "mixed": _scenario("mixed.controller", "mixed", 0, "ok"),
        "mixed:gapped": _scenario("mixed.app", "mixed", 2, "ok", "error", "timeout"),
        # A bed type whose bare scenario fails to build still belongs to its family.
        "mixed_bare": _scenario(None, "mixed", 0),
        "silent": _scenario("silent", "silent", 3, "error", "timeout"),
    },
}


def test_a_family_takes_the_status_its_scenarios_share() -> None:
    block = tracker.block(SNAPSHOT, {})
    assert "| `clean` | ONE-WAY | 1 |  |  |" in block
    assert (
        "| `mixed` | PARTIAL | 3 | 2 gaps in `mixed:gapped`; none succeeds in `mixed_bare` |  |"
    ) in block
    assert "| `silent` | MISSING | 1 | No command succeeds |  |" in block
    assert "| One-way | 1 | 2 |" in block and "| Missing | 1 | 2 |" in block
    # Schema 3 cannot record the bed's side, so nothing is Full yet.
    assert "| Full | 0 | 0 |" in block


def test_regenerating_keeps_notes_and_everything_outside_the_block() -> None:
    first = tracker.rewrite("## Problem\n\nProse.\n", SNAPSHOT, "abc12345")
    assert first.startswith("## Problem\n\nProse.\n\n" + tracker.START)
    # A pipe in a note is escaped, as in any markdown table cell.
    note = "[PR #7 \\| draft](https://github.com/kristofferR/ha-adjustable-bed/pull/7)"
    row = "| `silent` | MISSING | 1 | No command succeeds |  |"
    noted = (
        first.replace(row, f"| `silent` | MISSING | 1 | stale | {note} |") + "\nTrailing prose.\n"
    )
    again = tracker.rewrite(noted, SNAPSHOT, "abc12345")
    assert f"| No command succeeds | {note} |" in again
    assert "stale" not in again and again.endswith("\nTrailing prose.\n")
    assert tracker.rewrite(again, SNAPSHOT, "abc12345") == again


def test_page_bakes_every_family_and_reads_the_issue_live() -> None:
    page = tracker.render(tracker.rewrite("", SNAPSHOT))
    assert '<span class="chip missing">MISSING</span>' in page
    assert "<b>3</b>Families" in page and "<b>1</b>Partial" in page
    assert f"/issues/{tracker.ISSUE}'" in page


def test_the_shipped_snapshot_places_every_scenario_in_one_family() -> None:
    snapshot = wire_store.load()
    rows = tracker.tracker_rows(tracker.rewrite("", snapshot))
    assert sum(int(cells[2]) for cells in rows) == len(snapshot["scenarios"])
    assert {cells[1] for cells in rows} <= set(tracker.LEVELS)


def test_full_needs_both_lease_endings_and_no_unexplained_errors_at_either_time() -> None:
    commands = {
        "connect": {"call": {"start": ["start_notify"]}, "status": "no_writes"},
        "probe": {"call": {"method": "move_head_up"}, "status": "error", "intended": "No head motor"},
    }
    for end in ("stop", "expire"):
        commands[f"lease:{end}"] = {
            "call": {"lease": end, "end_after_ms": 900}, "status": "ok", "before_release": 1,
            "ended_ms": 900, "writes": [[0, "abc", True, "01", 1, 0]],
        }
    info = {"device": [], "published": [], "setup": {}, "time_controls": []}
    scenario = {"info": info, "commands": commands}
    assert tracker.level(scenario) == "ONE-WAY"
    info["second"] = {"instant": 1, "commands": {}}
    info["receiver"] = "fixed"
    assert tracker.level(scenario) == "ONE-WAY"
    info["receiver"] = "model"
    assert tracker.level(scenario) == "FULL"
    info["second"]["commands"]["probe"] = {"call": commands["probe"]["call"], "status": "timeout"}
    assert tracker.level(scenario) != "FULL"
    info["second"]["commands"].clear()
    commands["lease:stop"]["ended_ms"] = 300
    assert tracker.level(scenario) != "FULL"
    commands["lease:stop"]["ended_ms"] = 900
    del commands["probe"]["intended"]
    assert tracker.level(scenario) != "FULL"


def test_rejected_product_requires_an_exact_reason_and_two_silent_runs() -> None:
    info = {
        "setup": {}, "build_error": "ValueError: choose a product",
        "device": [], "published": [], "second": {"instant": 1, "commands": {}},
    }
    case = {"info": info, "commands": {}}
    assert tracker.level(case) == "MISSING"
    refusal = {"detail": "choose a product", "reason": "No default in the app"}
    info["setup"]["rejected_selection"] = refusal
    assert tracker.level(case) == "FULL"
    for key in ("detail", "reason"):
        saved, refusal[key] = refusal[key], ""
        assert tracker.level(case) == "MISSING"
        refusal[key] = saved
    info["second"]["published"] = [[0, 0, "state", "light", False]]
    assert tracker.level(case) == "MISSING"
    del info["second"]["published"]
    info["build_error"] = "ValueError: missing characteristic"
    assert tracker.level(case) == "MISSING"


def test_refused_link_requires_the_expected_error_and_no_successful_traffic() -> None:
    refusal = {"error": "ValueError", "detail": "wrong write mode"}
    connect = {"call": {"refusal": refusal}, "status": "error", "intended": "No writer", **refusal}
    probe = {"call": {"method": "head_up"}, "status": "error", "intended": "No link"}
    second = {}
    info = {
        "device": [], "published": [], "setup": {}, "receiver": "model", "no_lease": True,
        "connect_error": refusal["error"], "second": {"instant": 1, "commands": second},
    }
    case = {"info": info, "commands": {"connect": connect, "head_up": probe}}
    assert tracker.level(case) == "FULL"
    second["head_up"] = {**probe, "writes": [[0, "x", False, "01", 1, 0]]}
    assert tracker.level(case) != "FULL"
    second.clear()
    connect["detail"] = "Different error"
    assert tracker.level(case) != "FULL"


def test_auth_refusal_requires_all_reads_and_only_the_expected_read_errors() -> None:
    refusal = {
        "error": "PermissionError", "detail": "not bonded", "connect_only": True,
        "attempts": 2, "read": "aabbccdd-1234",
    }
    connect = {
        "call": {"refusal": refusal}, "status": "error", "error": refusal["error"],
        "detail": refusal["detail"], "intended": "Bond required",
        "writes": [[0, "aabbccdd", "read", "", 2, 0]],
    }
    events = [[0, i, "read_error", refusal["read"], "", refusal["detail"]] for i in (1, 2)]
    info = {
        "setup": {}, "receiver": "model", "no_lease": True, "device": events, "published": [],
        "connect_error": refusal["error"], "second": {"instant": 1, "commands": {}},
    }
    case = {"info": info, "commands": {"connect": connect}}
    assert tracker.level(case) == "FULL"
    last = events.pop()
    assert tracker.level(case) != "FULL"
    events.append(last)
    last[3] = "other-uuid"
    assert tracker.level(case) != "FULL"
    last[3] = events[0][3]
    connect["writes"][0][2] = True
    assert tracker.level(case) != "FULL"


def test_gaps_include_both_instants_without_double_counting() -> None:
    case = _scenario("timed", "timed", 0, "ok")
    case["info"]["second"] = {"instant": 1, "commands": {}, "gaps": ["morning", "evening"]}
    assert tracker.level(case) == "PARTIAL"
    case["info"]["gaps"] = ["evening"]
    block = tracker.block({"schema": 4, "scenarios": {"timed": case}}, {})
    assert "| `timed` | PARTIAL | 1 | 2 gaps in `timed` |" in block
