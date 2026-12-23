"""GM Bed Control 3.0.0 frozen input tokens and separate worker writes, grouped by screen."""

import json
from pathlib import Path

_VECTORS = json.loads((Path(__file__).parent / "fixtures/gmcontrol_vectors.json").read_text())
EVENTS: dict[str, tuple[int, str, str]] = _VECTORS["events"]
SCREENS: dict[str, dict[str, list[str]]] = _VECTORS["screens"]

# The app stores these under another key's slot; the integration sends each its own code.
OWN_SAVES: dict[tuple[str, str], tuple[str, str]] = {
    ("A2RM", "memory_2"): ("2d", "2c"),
    ("A2RM", "memory_3"): ("2c", "2d"),
    ("U1RM", "zero_gravity"): ("2d", "66"),
    ("Y2RM", "zero_gravity"): ("2d", "66"),
}


def sid(code: str) -> str:
    return "gmcontrol" if code == "6BRM" else f"gmcontrol:{code}"
