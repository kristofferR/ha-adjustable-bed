"""Project the verified RMControl 21.4.1 details and Settings tables."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path

OUTPUT = (
    Path(__file__).resolve().parents[1]
    / "custom_components/adjustable_bed/beds/rmcontrol/products_2141.json.gz"
)
# The MLILY group constructs these ordinary details at render time.
_MLILY_CONTROLS = (
    ("ItemHeadUp", "sustainPress", 0x24),
    ("ItemFootUp", "sustainPress", 0x26),
    ("ItemHeadDown", "sustainPress", 0x25),
    ("ItemFootDown", "sustainPress", 0x27),
    ("ItemMotorReset", "shortPress", 0x31),
)


def read_rows(report: Path, table: str) -> list[dict[str, str]]:
    with (report / f"{table}.tsv").open(newline="") as source:
        return list(csv.DictReader(source, delimiter="\t"))


def selector(row: dict[str, str]) -> str:
    code = row["selector"]
    return f"{code}:split_head" if row["layout"] == "Split head" else code


def write_catalog(report: Path) -> None:
    manifest = dict(
        reversed(line.split(maxsplit=1))
        for line in (report / "REPORT.SHA256").read_text().splitlines()
    )
    for name in ("variants.tsv", "occurrences.tsv", "settings-modes.tsv", "final-paths.json"):
        if hashlib.sha256((report / name).read_bytes()).hexdigest() != manifest[name]:
            raise ValueError(f"Checksum mismatch in {name}")
    variants = {
        selector(row): row
        for row in read_rows(report, "variants")
        if row["flavor"] == "admitted" and not row["entry"].startswith("none")
    }
    details = defaultdict(list)
    for row in read_rows(report, "occurrences"):
        key = selector(row)
        if key == "Y6RM" and row["status"].startswith("expands five actions"):
            details[key].extend(
                [2000 + index, action, mode, code, 0, code]
                for index, (action, mode, code) in enumerate(_MLILY_CONTROLS)
            )
        if (
            key not in variants
            or row["getter"] != "get:detailsPageDisplayList"
            or row["status"] != "direct details control"
            or row["action"].startswith("deviceFunctionSofa")
        ):
            continue
        args = row["action"].removeprefix("deviceFunction")
        short, long, nordic = (int(row[field]) for field in ("short", "long", "nordic"))
        if row["placeholder0x43"] == "1":
            short = nordic = long
        index, mode = int(row["index"]), row["mode"]
        details[key].append([index, args, mode, short, long, nordic])
        # The phone's local Memory mode substitutes an immediate, short
        # press of the save opcode. HA gives that outcome its own control.
        if (
            key in {"E3RM", "GXRM", "JDRM", "JFRM", "JGRM"}
            and mode == "sustainPress"
            and long != 0
            and (
                args
                in {
                    "ItemMemoryPosition1",
                    "ItemMemoryPosition2",
                    "ItemMemoryPosition3",
                    "ItemMemoryPosition4",
                    "ItemAntiSnoring",
                    "ItemZeroGravity",
                }
                or args == "ItemTVPosition"
                and key != "GXRM"
            )
        ):
            details[key].append([index + 1000, args, "shortPress", long, 0, long])

    alarms = {}
    for row in read_rows(report, "settings-modes"):
        key = selector(row)
        if row["edition"] == "current-arm64" and key in variants:
            alarms[key] = (
                row["repeat"] == "True",
                [
                    (mode["action"].removeprefix("deviceFunction"), mode["opcode"])
                    for mode in json.loads(row["ordered_modes"])
                ],
            )

    settings = json.loads((report / "final-paths.json").read_text())["current-arm64"]["settings"]
    compiled = {}
    for key, row in variants.items():
        if not row["entry"].startswith("details rows"):
            continue
        repeat, modes = alarms[key]
        compiled[key] = [
            row["source_selector"],
            details[key],
            modes,
            repeat,
        ]
    assert len(variants) == 855
    assert len(compiled) == 843
    assert settings["initial"][-1] == "settingAlarm"
    OUTPUT.write_bytes(gzip.compress(json.dumps(compiled, separators=(",", ":")).encode(), mtime=0))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Verified supplemental report directory")
    write_catalog(parser.parse_args().report)
