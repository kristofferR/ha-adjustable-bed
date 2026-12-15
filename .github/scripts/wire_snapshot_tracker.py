#!/usr/bin/env python3
"""Keep the wire snapshot tracker in #936 and its published page current.

    wire_snapshot_tracker.py issue <936-body.md|-> <wire_snapshot/|export.json> [revision] > body.md
    wire_snapshot_tracker.py page  <936-body.md|->                                 > page.html

`issue` rewrites the tracker block from the snapshot and keeps every family's
Notes cell, the only part written by hand. `page` builds the published view,
which reads #936 live in the browser; the baked copy is what /raw readers and
scripts without JavaScript see. Publish it with the html-communication skill's
publish script. Standard library only, so the workflow needs no setup.
"""

from __future__ import annotations

import html
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from apk_queue_view import LIVE_STATUS as APK_STATUS  # noqa: E402
from apk_queue_view import QUEUE_ISSUE, REPO, STYLE, inline  # noqa: E402

from scripts.wire_contract import (  # noqa: E402
    has_working_writer,
    missing_time_controls,
    verified_selection_refusal,
    verified_writer_refusal,
)
from scripts.wire_store import families, load  # noqa: E402

ISSUE = 936
TRACKER_VIEW = "https://plans.kristofferr.com/d/0w26gdrvsp7l"
# The page title also selects which published draft an upload replaces, so keep it.
TITLE = "Wire Snapshot Tracker"

# A row's closing delimiter, which an escaped pipe at the end of a note is not.
_CLOSING_PIPE = re.compile(r"(?<!\\)\|$")
START = "<!-- wire-snapshot-tracker:start -->"
END = "<!-- wire-snapshot-tracker:end -->"
HEADER = "| Family | Status | Scenarios | Open | Notes |"
# Every status and its label, best first.
LEVELS: dict[str, str] = {
    "FULL": "Full",
    "ONE-WAY": "One-way",
    "PARTIAL": "Partial",
    "MISSING": "Missing",
}
LEGEND = """\
- **Full**: a receiver model drives capture. Both directions, publications and calls are recorded. No command fails unmarked. Both lease endings (when supported) and a second clock capture are present. Advertised clock sync and alarm programming must issue writes at both instants. A deliberately invalid product selection must fail exactly as expected without traffic at both instants. On an incompatible writer, only subscriptions may succeed. Every control, including both lease attempts, must encounter the exact write-property refusal and deliver a write on the compatible layout at both clocks.
- **One-way**: no declared gaps remain, but the scenario still lacks part of the Full contract.
- **Partial**: some declared commands fail. Open counts distinct gaps across both clocks.
- **Missing**: no command succeeds and the setup is not a verified refusal.

A family is the package or module under `beds/` that builds the scenario's controller. It takes the status all its scenarios share, and is Partial otherwise."""


def _complete(commands: dict, no_lease: bool) -> bool:
    for row in commands.values():
        if not row.get("call"):
            return False
        status = row.get("ok", row["status"])
        if status not in {"ok", "no_writes", "background"} and not row.get("intended"):
            return False
    if no_lease and not any(key.startswith("lease:") for key in commands):
        return True
    for end in ("expire", "stop"):
        row = commands.get(f"lease:{end}", {})
        call = row.get("call", {})
        if (
            row.get("status") != "ok" or not row.get("writes")
            or not row.get("before_release") or call.get("lease") != end
            or not row.get("ended_ms") or row["ended_ms"] != call.get("end_after_ms")
        ):
            return False
    return True


def _refused(commands: dict, expected: dict, device: list) -> bool:
    """Keep negative setup probes honest. No successful traffic on a refused session."""
    connect = commands["connect"]
    if expected.get("connect_only"):
        attempts = expected.get("attempts", 0)
        reads = connect.get("writes", [])
        if not (
            set(commands) == {"connect"} and attempts > 0
            and len(reads) == 1 and len(reads[0]) == 6
            and reads[0][2:] == ["read", "", attempts, 0]
            and reads[0][1] and expected.get("read", "").startswith(reads[0][1])
            and device == [
                [reads[0][0], i + 1, "read_error", expected["read"], "", expected["detail"]]
                for i in range(attempts)
            ]
        ):
            return False
    elif device or any(row.get("writes") for row in commands.values()):
        return False
    return (
        bool(expected.get("error") and expected.get("detail"))
        and connect.get("call", {}).get("refusal") == expected
        and connect.get("error") == expected["error"] and connect.get("detail") == expected["detail"]
        and connect["status"] == "error"
        and all(
            not key.startswith(("lease:", "reconnect:"))
            and (row["status"] == "no_writes" or row["status"] == "error" and row.get("intended"))
            for key, row in commands.items()
        )
    )


def _gaps(info: dict) -> set[str]:
    """Count a failed declaration once, even when it fails at both instants."""
    return set(info.get("gaps", [])) | set(info.get("second", {}).get("gaps", []))


def level(scenario: dict, snapshot: dict | None = None) -> str:
    """Require evidence in both passes. Old snapshots retain their previous levels."""
    info, commands = scenario["info"], scenario["commands"]
    second = info.get("second", {})
    if "build_error" in info or "rejected_selection" in info.get("setup", {}):
        return "FULL" if verified_selection_refusal(scenario) else "MISSING"
    if "rejected_writer" in info.get("setup", {}):
        if snapshot is None or not verified_writer_refusal(scenario, snapshot["chars"]):
            return "MISSING"
        return "FULL" if has_working_writer(scenario, snapshot) else "ONE-WAY"
    refusal = commands.get("connect", {}).get("call", {}).get("refusal")
    if refusal:
        if (
            info.get("receiver") == "model"
            and info.get("connect_error") == refusal.get("error") and info.get("no_lease")
            and {"setup", "device", "published"} <= info.keys() and not _gaps(info)
            and not (refusal.get("connect_only") and info["published"])
            and not {"device", "device_changes", "published", "published_changes"} & second.keys()
            and second.get("instant") == 1 and isinstance(second.get("commands"), dict)
            and all(
                _refused(run, refusal, info["device"]) and _complete(run, True)
                for run in (commands, {**commands, **second["commands"]})
            )
        ):
            return "FULL"
        return "MISSING"
    if not any(command.get("status") == "ok" for command in commands.values()):
        return "MISSING"
    if _gaps(info):
        return "PARTIAL"
    if info.get("receiver") != "model":
        return "ONE-WAY"
    exempt = bool(info.get("no_lease"))
    if (
        {"setup", "device", "published", "time_controls"} <= info.keys()
        and "connect" in commands and not info.get("connect_error")
        and second.get("instant") == 1 and isinstance(second.get("commands"), dict)
        and _complete(commands, exempt)
        and _complete({**commands, **second["commands"]}, exempt)
        and not missing_time_controls(scenario)
    ):
        return "FULL"
    return "ONE-WAY"


def family_level(levels: list[str]) -> str:
    return levels[0] if len(set(levels)) == 1 else "PARTIAL"


def _named(keys: list[str]) -> str:
    shown = ", ".join(f"`{key}`" for key in keys[:3])
    return shown + (f" and {len(keys) - 3} more" if len(keys) > 3 else "")


def _open(scenarios: dict[str, dict], levels: dict[str, str]) -> str:
    """What keeps a family from One-way, in a few words."""
    missing = [key for key in scenarios if levels[key] == "MISSING"]
    gapped = [key for key in scenarios if levels[key] == "PARTIAL"]
    gaps = sum(len(_gaps(scenarios[key]["info"])) for key in gapped)
    parts: list[str] = []
    if gapped:
        where = _named(gapped) if len(gapped) <= 3 else f"{len(gapped)} scenarios"
        parts.append(f"{gaps} {'gap' if gaps == 1 else 'gaps'} in {where}")
    if missing:
        whole = len(missing) == len(scenarios)
        parts.append("No command succeeds" if whole else f"none succeeds in {_named(missing)}")
    return "; ".join(parts)


def _cells(row: str) -> list[str]:
    """A family row's five cells. Only Notes is hand-written, so only it may hold a pipe."""
    row = _CLOSING_PIPE.sub("", row.strip().removeprefix("|"))
    return [cell.strip() for cell in row.split("|", 4)]


def tracker_rows(body: str) -> list[list[str]]:
    """Cells of every family row in the body's tracker block."""
    if START not in body or END not in body:
        return []
    block = body.replace("\r\n", "\n").split(START, 1)[1].split(END, 1)[0]
    rows = [_cells(line) for line in block.split("\n") if line.startswith("| `")]
    return [cells for cells in rows if len(cells) == 5]


def block(snapshot: dict, notes: dict[str, str], revision: str = "") -> str:
    """The generated tracker block: the counts, what each status means and one row per family."""
    grouped = families(snapshot)
    commands = Counter(
        command.get("status")
        for scenario in snapshot["scenarios"].values()
        for command in scenario["commands"].values()
    )
    gaps = sum(len(_gaps(s["info"])) for s in snapshot["scenarios"].values())
    levels = {sid: level(s, snapshot) for sid, s in snapshot["scenarios"].items()}
    scenario_counts = Counter(levels.values())
    family_counts: Counter[str] = Counter()
    rows: list[str] = []
    for family, scenarios in grouped.items():
        status = family_level([levels[key] for key in scenarios])
        family_counts[status] += 1
        cells = [
            f"`{family}`",
            status,
            str(len(scenarios)),
            _open(scenarios, levels),
            notes.get(family, ""),
        ]
        rows.append("| " + " | ".join(cells) + " |")
    at = f"At `{revision}`, snapshot" if revision else "Snapshot"
    lines = [
        START,
        "## Status",
        "",
        f"[Tracker view]({TRACKER_VIEW})",
        "",
        f"{at} schema {snapshot['schema']}: {len(snapshot['scenarios']):,} scenarios in "
        f"{len(grouped)} families and {sum(commands.values()):,} commands, of which "
        f"{commands['error']:,} end in `error` and {commands['timeout']:,} in `timeout`, "
        f"with {gaps:,} gaps.",
        "",
        "| Status | Families | Scenarios |",
        "|---|---:|---:|",
        *(
            f"| {label} | {family_counts[status]} | {scenario_counts[status]:,} |"
            for status, label in LEVELS.items()
        ),
        "",
        LEGEND,
        "",
        "This block is generated from `tests/fixtures/wire_snapshot/` by "
        "`.github/scripts/wire_snapshot_tracker.py` whenever the snapshot changes on `main`. "
        "Only the Notes column is written by hand: a PR link, or who has the family.",
        "",
        "## Families",
        "",
        HEADER,
        "|---|---|---:|---|---|",
        *rows,
        END,
    ]
    return "\n".join(lines)


def rewrite(body: str, snapshot: dict, revision: str = "") -> str:
    """The body with its tracker block regenerated, or appended when it has none."""
    body = body.replace("\r\n", "\n")
    notes = {cells[0].strip("`"): cells[4] for cells in tracker_rows(body)}
    generated = block(snapshot, notes, revision)
    markers = (body.count(START), body.count(END))
    if markers == (0, 0):
        body = (body.rstrip("\n") + "\n\n" if body.strip() else "") + generated
    elif markers == (1, 1) and body.index(START) < body.index(END):
        body = body.split(START, 1)[0] + generated + body.split(END, 1)[1]
    else:
        raise SystemExit("the tracker block needs one start marker followed by one end marker")
    return body.rstrip("\n") + "\n"


def status_class(status: str) -> str:
    return status.lower().replace(" ", "-")


def _row(cells: list[str]) -> str:
    family, status, scenarios, open_, notes = cells
    columns = [
        f'<td class="app">{inline(family)}</td>',
        f'<td><span class="chip {status_class(status)}">{html.escape(status)}</span></td>',
        f'<td class="order">{html.escape(scenarios)}</td>',
        f'<td class="details">{inline(open_)}</td>',
        f'<td class="details">{inline(notes)}</td>',
    ]
    return f'<tr data-status="{status_class(status)}">{"".join(columns)}</tr>'


def _tiles(rows: list[list[str]]) -> str:
    counts = Counter(cells[1] for cells in rows)
    tiles = [("all", "Families", len(rows))] + [
        (status_class(status), label, counts[status]) for status, label in LEVELS.items()
    ]
    return "".join(
        f'<button class="tile {key}" data-filter="{key}" aria-pressed="{str(key == "all").lower()}">'
        f"<b>{count}</b>{label}</button>"
        for key, label, count in tiles
    )


PAGE_STYLE = """
.full{color:var(--merged)}.one-way{color:var(--review)}.missing{color:var(--blocked)}
.tile.full b{color:var(--merged)}.tile.one-way b{color:var(--review)}.tile.missing b{color:var(--blocked)}
table.families{table-layout:fixed}.families col.family{width:24%}.families col.status{width:112px}
.families col.count{width:92px}.families col.notes{width:22%}.families .order{text-align:right}
.families th:nth-child(3){text-align:right}
@media (max-width:760px){.families thead,.families colgroup{display:none}table.families{table-layout:auto}
.families tr{display:grid;grid-template-columns:1fr auto auto;gap:2px 10px;padding:8px 0;border-top:1px solid var(--line)}
.families td{border:0;padding:0}.families .details{grid-column:1/-1}}
"""

PAGE_JS = """
const REPO='kristofferR/ha-adjustable-bed',GH='https://github.com/'+REPO,API='https://api.github.com/repos/'+REPO;
const LABELS=__LABELS__,START='__START__',END='__END__';
const cls=s=>s.toLowerCase().replace(/ /g,'-');
const esc=s=>s.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#x27;'}[c]));
const plain=t=>esc(t).replace(/(^|[^\\w\\/#])#(\\d+)\\b/g,(x,p,n)=>`${p}<a href="${GH}/issues/${n}" target="_blank">#${n}</a>`)
.replace(/`([^`]+)`/g,'<code>$1</code>');
function inline(t){const re=/\\[([^\\]]+)\\]\\((https:\\/\\/[^)\\s]+)\\)/g;let out='',last=0,m;
while((m=re.exec(t))){out+=plain(t.slice(last,m.index))+`<a href="${esc(m[2])}" target="_blank">${esc(m[1])}</a>`;last=re.lastIndex;}
return out+plain(t.slice(last));}
const rowHtml=([f,s,n,o,note])=>`<tr data-status="${cls(s)}"><td class="app">${inline(f)}</td>`+
`<td><span class="chip ${cls(s)}">${esc(s)}</span></td><td class="order">${esc(n)}</td>`+
`<td class="details">${inline(o)}</td><td class="details">${inline(note)}</td></tr>`;
const search=document.querySelector('#search');let only='all';
function filter(){const q=search.value.trim().toLowerCase();
document.querySelectorAll('#units tr').forEach(e=>e.classList.toggle('hidden',
(only!=='all'&&e.dataset.status!==only)||(q&&!e.textContent.toLowerCase().includes(q))));}
function bindTiles(){const tiles=[...document.querySelectorAll('.tile')];
tiles.forEach(t=>t.addEventListener('click',()=>{only=only===t.dataset.filter?'all':t.dataset.filter;
tiles.forEach(x=>x.setAttribute('aria-pressed',String(x.dataset.filter===only)));filter();}));}
search.addEventListener('input',filter);bindTiles();
(async()=>{const note=document.querySelector('#freshness');note.textContent='Reading live data…';
try{const r=await fetch(API+'/issues/__ISSUE__',{headers:{Accept:'application/vnd.github+json'},cache:'no-store'});
if(!r.ok)throw new Error('HTTP '+r.status);
const body=(await r.json()).body.replace(/\\r\\n/g,'\\n'),a=body.indexOf(START),b=body.indexOf(END);
if(a<0||b<0)throw new Error('no tracker block');
const lines=body.slice(a,b).split('\\n');
const cells=l=>{let rest=l.trim().replace(/^\\||(?<!\\\\)\\|$/g,'');const c=[];
for(let i=0;i<4;i++){const k=rest.indexOf('|');c.push(rest.slice(0,k).trim());rest=rest.slice(k+1);}
return [...c,rest.trim()];};
const rows=lines.filter(l=>l.startsWith('| `')).map(cells);
document.querySelector('#units').innerHTML=rows.map(rowHtml).join('');
const n={};rows.forEach(r=>n[r[1]]=(n[r[1]]||0)+1);
const t=[['all','Families',rows.length],...Object.entries(LABELS).map(([s,l])=>[cls(s),l,n[s]||0])];
document.querySelector('#counts').innerHTML=t.map(([k,l,c])=>`<button class="tile ${k}" data-filter="${k}" aria-pressed="${k===only}"><b>${c}</b>${l}</button>`).join('');
const at=lines.find(l=>/ schema \\d+: /.test(l));if(at)document.querySelector('#summary').innerHTML=inline(at);
bindTiles();filter();const now=new Date().toISOString().slice(0,16).replace('T',' ');
note.textContent='Live from #__ISSUE__, read '+now+' UTC.';}
catch(err){note.textContent='Showing the published snapshot; reading #__ISSUE__ live failed ('+err.message+').';}})();
"""


def render(body: str) -> str:
    """The published page for the tracker block in a #936 body."""
    body = body.replace("\r\n", "\n")
    rows = tracker_rows(body)
    lines = body.split(START, 1)[1].split(END, 1)[0].split("\n")
    summary = next((line for line in lines if " schema " in line), "")
    legend = "".join(
        f"<li>{inline(line[2:]).replace('**', '')}</li>"
        for line in lines
        if line.startswith("- **")
    )
    links = " · ".join(
        f'<a href="{url}" target="_blank">{label}</a>'
        for url, label in (
            (f"{REPO}/issues/{ISSUE}", f"Issue #{ISSUE}"),
            (f"{REPO}/issues/{QUEUE_ISSUE}", f"APK queue #{QUEUE_ISSUE}"),
            (APK_STATUS, "APK queue live status"),
        )
    )
    labels = "{" + ",".join(f"'{s}':'{label}'" for s, label in LEVELS.items()) + "}"
    script = (
        PAGE_JS.replace("__LABELS__", labels)
        .replace("__START__", START)
        .replace("__END__", END)
        .replace("__ISSUE__", str(ISSUE))
    )
    units = "\n".join(_row(cells) for cells in rows)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{TITLE}</title><style>{STYLE}{PAGE_STYLE}</style></head>
<body><main>
<h1>Wire snapshot tracker</h1>
<p>{links}</p>
<p id="freshness">Published snapshot. Opening the page in a browser reads the live data.</p>
<p id="summary">{inline(summary)}</p>
<div class="tiles" id="counts">{_tiles(rows)}</div>
<ul>{legend}</ul>
<input id="search" type="search" placeholder="Filter by family, status, scenario or note" aria-label="Filter the families">
<div class="panel"><table class="families"><colgroup><col class="family"><col class="status"><col class="count"><col><col class="notes"></colgroup><thead><tr><th>Family</th><th>Status</th><th>Scenarios</th><th>Open</th><th>Notes</th></tr></thead>
<tbody id="units">
{units}
</tbody></table></div>
</main><script>{script}</script></body></html>
"""


def _read(path: str) -> str:
    return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")


def main(argv: list[str]) -> int:
    if not (
        argv[:1] == ["issue"] and len(argv) in (3, 4) or argv[:1] == ["page"] and len(argv) == 2
    ):
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    body = _read(argv[1])
    if argv[0] == "page":
        sys.stdout.write(render(body))
        return 0
    snapshot = load(Path(argv[2]))
    sys.stdout.write(rewrite(body, snapshot, argv[3] if len(argv) == 4 else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
