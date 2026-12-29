"""Frozen BedTech vectors from the 7.1.3 and 8.1.0 app catalogs.

Accepted BedTech app report manifest d196849c2c9463ac6bbd929eea3070d0e8f234aa511362284508a9c9cdc945fd.
Static artifact evidence only; no claim of hardware validation.
"""

import json
from pathlib import Path

_FIXTURES = Path(__file__).parent / "fixtures"
VECTORS = json.loads((_FIXTURES / "bedtech_vectors.json").read_text())
ROUTES = json.loads((_FIXTURES / "bedtech_routing.json").read_text())
_BY_COMMAND = {row["command"]: row["hex"].lower() for row in VECTORS}
FROZEN_FRAMES = {
    f"bedtech_{model.lower()}": frozenset(
        _BY_COMMAND[command]
        for row in ROUTES
        if row["model"] == model
        for command in row["commands"]
        if command
    )
    for model in sorted({row["model"] for row in ROUTES})
}
ALL_FRAMES = frozenset(row["hex"].lower() for row in VECTORS if row["hex"] != "NO_WRITE")

APP = json.loads((_FIXTURES / "bedtech_app_vectors.json").read_text())
APP_FRAMES = {
    model.lower(): {
        row["action"]: bytes.fromhex(row["bytes"])
        for row in APP["commands"]
        if model in (row.get("models") or ()) and len(row["bytes"].split()[0]) == 2
        and set(row["bytes"].replace(" ", "")) <= set("0123456789abcdef")
    }
    for model in {model for row in APP["commands"] for model in row.get("models") or ()}
}
for model, frames in APP_FRAMES.items():
    profile = f"bedtech_{model}"
    if profile in FROZEN_FRAMES:
        FROZEN_FRAMES[profile] |= frozenset(frame.hex() for frame in frames.values())
