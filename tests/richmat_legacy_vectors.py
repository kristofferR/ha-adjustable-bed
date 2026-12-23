"""Accepted Richmat NU503/Silver app data, adapted to production codec and action phases."""

import gzip
import json
import re
from pathlib import Path

ACCEPTED = json.loads(
    gzip.decompress(
        (Path(__file__).parent / "fixtures/richmat_legacy/accepted.json.gz").read_bytes()
    )
)


def literal_frames(member):
    rows = ACCEPTED[member]["literal"]
    return {
        row["inputs"].get("text", row["inputs"].get("literal")): row["expected_bytes"]
        for row in rows
        if member == "silver" or row["inputs"]["mode"] == "literal"
    }


# Frame sets come from frozen expectations and accepted phase DATA, never the
# current production catalog. A changed catalog cannot bless its own new byte.
FROZEN_FRAMES: dict[str, frozenset[str]] = {}
for app, member in (("sleep_evolution", "nu503"), ("wsilver_legacy", "silver")):
    literal = literal_frames(member)
    gathered: dict[str, set[str]] = {}
    for row in ACCEPTED[member]["commands"]:
        code = "BE" if row["profile"] == "BE_massage" else row["profile"]
        values = re.findall(r'sendMessage\("(.)"\)', row["down"] + row["release"])
        for branch in row["branches"].values():
            values.extend(branch.get("strings", branch.get("sends", [])))
        gathered.setdefault(f"{app}:{code}", set()).update(literal[v] for v in values)
    FROZEN_FRAMES.update((key, frozenset(values)) for key, values in gathered.items())


# ZERO G 1.1, com.remfit.kk. Expected attempts are copied from the corrected
# clean-room report and retain one element for every Android writer call.
ZERO_G = json.loads(
    gzip.decompress(
        (Path(__file__).parent / "fixtures/richmat_legacy/zero_g.json.gz").read_bytes()
    )
)

# MLILY 3.3.5 (com.richmat.mlily), RMControl 5 (com.richmat.rmcontrol) and
# W.Silver Products 3.5.6 (com.richmat.wsilver): every reachable control's
# press, repeat, tap and release text, copied from the three frozen reports.
ASCII_APPS = json.loads(
    gzip.decompress(
        (Path(__file__).parent / "fixtures/richmat_legacy/ascii_apps.json.gz").read_bytes()
    )
)


def ascii_app_gesture(row, ticks):
    """The hex writes one frozen control makes when held for that many ticks."""
    text = row["press"] + row["repeat"] * max(0, ticks - row["after"])
    text += row["tap"] if ticks < row["tap_below"] else ""
    return [ord(char).to_bytes().hex() for char in text + row["release"]]
