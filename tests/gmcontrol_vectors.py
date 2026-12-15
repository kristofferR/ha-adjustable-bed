"""GM Bed Control 3.0.0 frozen input tokens and separate worker writes, grouped by screen."""

import json
from pathlib import Path

_VECTORS = json.loads((Path(__file__).parent / "fixtures/gmcontrol_vectors.json").read_text())
EVENTS: dict[str, tuple[int, str, str]] = _VECTORS["events"]
SCREENS: dict[str, dict[str, list[str]]] = _VECTORS["screens"]


def sid(code: str) -> str:
    return "gmcontrol" if code == "6BRM" else f"gmcontrol:{code}"
