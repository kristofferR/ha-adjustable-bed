"""Regenerate the pinned FurniMove production tables from a raw catalog capture.

Usage (from the repository root):

    uv run --no-sync python tools/okin_remotes/gen_furnimove_profiles.py <capture-dir>

``<capture-dir>`` holds the untouched production responses, one pair per
handset ID: ``object/<id>.body`` (``GET /mobile-data/object/<id>``) and
``button/<id>.body`` (``GET /mobile-data/button/<id>``), each next to a
``.request.json`` carrying its ``http_status``. The capture stays outside the
repository; this script rewrites only the generated block of
``custom_components/adjustable_bed/beds/furnimove/profiles.py``.

An ID is included when the app could load it: both requests answered 200 with
a non-empty JSON array (FurniMove 2.2.0 rejects an empty array as an invalid
ID and stops when the button request fails). Rows follow
``JSONHandler.parseHandset``: response order, ``duration``/``frequency`` only
when ``duration`` is present, and a massage-function ``intensity`` that the
parser carries into every following row.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

PROFILES = (
    Path(__file__).resolve().parents[2]
    / "custom_components/adjustable_bed/beds/furnimove/profiles.py"
)
START = "_PRODUCTION_TABLES: Final = ("
END = "}\n# fmt: on\n"


def _status(capture: Path, kind: str, code: str) -> int:
    meta = json.loads((capture / kind / f"{code}.request.json").read_text())
    return int(meta["http_status"])


def _literal(text: str) -> str:
    """Quote like the committed file: double quotes unless the text has them."""
    escaped = (
        text.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    )
    if '"' in text and "'" not in text:
        return f"'{escaped}'"
    return '"' + escaped.replace('"', '\\"') + '"'


def _rows(buttons: list[dict]) -> tuple[tuple, ...]:
    rows = []
    intensity = None
    for row in buttons:
        if row["type"] == "massage-function":
            intensity = int(row["intensity"])
        timed = "duration" in row
        rows.append(
            (
                row["action"],
                row["type"],
                row["keycode"],
                int(row["duration"]) if timed else 0,
                int(row["frequency"]) if timed else 0,
                intensity,
            )
        )
    return tuple(rows)


def _action(row: tuple) -> str:
    action, kind, keycode, duration, frequency, intensity = row
    args = [_literal(action), _literal(kind), _literal(keycode)]
    if duration or frequency or intensity is not None:
        args += [str(duration), str(frequency), str(intensity)]
    return f"        FurniMoveAction({', '.join(args)}),"


def generate(capture: Path) -> str:
    profiles = []
    for body in sorted((capture / "object").glob("*.body"), key=lambda p: int(p.stem)):
        code = body.stem
        button = capture / "button" / f"{code}.body"
        if not button.exists():
            continue
        if _status(capture, "object", code) != 200 or _status(capture, "button", code) != 200:
            continue
        object_raw, button_raw = body.read_bytes(), button.read_bytes()
        handset, buttons = json.loads(object_raw), json.loads(button_raw)
        if not handset or not buttons:
            continue
        first = handset[0]
        profiles.append(
            (
                code,
                first.get("description"),
                int(first["PK"]),
                first.get("type", "bed"),
                _rows(buttons),
                hashlib.sha256(object_raw).hexdigest(),
                hashlib.sha256(button_raw).hexdigest(),
            )
        )
    if not profiles:
        raise SystemExit(f"No loadable handset in {capture}; profiles.py left unchanged")
    tables: dict[tuple, int] = {}
    for profile in profiles:
        tables.setdefault(profile[4], len(tables))
    lines = [START]
    for table in tables:
        lines.append("    (")
        lines.extend(_action(row) for row in table)
        lines.append("    ),")
    lines += [")", "", "# fmt: off", "_PRODUCTION_PROFILES: Final = {"]
    for code, description, brand, kind, rows, object_sha, button_sha in profiles:
        desc = "None" if description is None else _literal(description)
        lines.append(
            f'    "{code}": FurniMoveProfile("{code}", {desc}, {brand}, "{kind}", '
            f'_PRODUCTION_TABLES[{tables[rows]}], "{object_sha}", "{button_sha}"),'
        )
    return "\n".join(lines) + "\n" + END


def main() -> None:
    capture = Path(sys.argv[1])
    source = PROFILES.read_text()
    head, rest = source.split(START, 1)
    tail = rest.split(END, 1)[1]
    PROFILES.write_text(head + generate(capture) + tail)


if __name__ == "__main__":
    main()
