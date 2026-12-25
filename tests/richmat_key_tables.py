"""What the shipped tables of the Richmat apps call each key, by remote and box.

Every reader follows the format of a table, so a new remote or app table in one of them
is read by itself.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

from custom_components.adjustable_bed.beds.galaxy.catalog import CATALOG as GALAXY
from custom_components.adjustable_bed.beds.gmmotor.catalog import PROFILES as GMMOTOR
from custom_components.adjustable_bed.beds.gmmotor.profiles import load_profile
from custom_components.adjustable_bed.beds.goodvibe.controller import GOODVIBE_CATALOG
from custom_components.adjustable_bed.beds.leggett.lp_legacy_catalog import PROFILES as LP_LEGACY
from custom_components.adjustable_bed.beds.rmcontrol.profiles import (
    RICHMAT_PRODUCT_CODES,
    get_product_profile,
)
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import mlily, okimiki, richmat_remote_catalog
from custom_components.adjustable_bed.profiles.mlily_classic_data import BINDINGS

ROOT = Path(__file__).parents[1] / "custom_components/adjustable_bed"


class Key(NamedTuple):
    app: str
    remote: str
    one_byte: bool
    """Whether this is its code on the older box, which takes one bare byte."""
    code: int
    name: str
    """The app's own word for what the code does."""
    hold: bool = False
    """A long press. Most apps then name the key only by its short press."""


def _read(path: Path) -> Any:
    return json.loads(gzip.decompress(path.read_bytes()))


def _both(app: str, remote: str, name: str, short: int, older: int | None, hold: int) -> Iterator[Key]:
    yield Key(app, remote, False, short, name)
    yield Key(app, remote, True, short if older is None else older, name)
    for one_byte in (False, True):
        yield Key(app, remote, one_byte, hold, name, hold=True)


def keys() -> Iterator[Key]:
    # The Java apps name each press by the string it is drawn from.
    for path in sorted((ROOT / "beds/richmat_classic/data").glob("*.json.gz")):
        data = _read(path)
        for remote, model in data["models"].items():
            for row in model["controls"]:
                control = dict(zip(data["fields"], row, strict=True))
                names = control["resource_keys"] or {}
                for slot, boxes in (("short", (0, 1)), ("short_old", (1,)), ("long", (0, 1))):
                    if slot == "short" and control["short_old"]:
                        boxes = (0,)
                    for one_byte in boxes if control[slot] else ():
                        name = names.get(f"press_{slot}")
                        if name and not name.endswith("press"):
                            yield Key(
                                path.stem, remote, bool(one_byte), int(control[slot], 16), name
                            )
    # The Flutter apps share one library and its function names.
    for remote in RICHMAT_PRODUCT_CODES:
        for a in get_product_profile(remote).actions:
            yield from _both(
                "rmcontrol", remote, a.action, a.short_opcode, a.nordic_short_opcode, a.long_opcode
            )
    for catalog in (GOODVIBE_CATALOG, mlily.catalog(), GALAXY, okimiki.CATALOG):
        for key, product in catalog.products.items():
            actions = {**catalog.actions, **catalog.product_actions.get(key, {})}
            for a in map(actions.__getitem__, product.actions):
                yield from _both(
                    catalog.key, product.label, a.label, a.short, a.legacy_short, a.long
                )
    for key in GMMOTOR.keys() - {"QRRM"}:  # No screen: it opens another remote's.
        for control in load_profile(key).controls:
            m = control.material
            yield from _both(
                "gmmotor", key, m.name, m.code(single=False), m.code(single=True),
                m.code(single=False, long=True),
            )
    for row in richmat_remote_catalog.REMOTES:
        for index in row.controls:
            c = richmat_remote_catalog.CONTROLS[index] if isinstance(index, int) else index
            for remote in row.codes.split():
                yield from _both("sleepmor", remote, c.item, c.code, c.nordic, c.save)
    for remote, actions in BINDINGS:
        for name, (framed, one_byte, _hold) in actions.items():
            yield from _both("mlily_classic", remote, name, framed, one_byte, 0)
    # The first L&P app has no function names, only what is printed on the remote.
    for remote, controls in LP_LEGACY.items():
        for _key, label, _confidence, _basis, _source, token, *_release in controls:
            if token:
                yield Key("lp_legacy", remote, True, ord(token[0]), label)
            if len(token) == 5:
                yield Key("lp_legacy", remote, False, int(token[3:], 16), label)


def all_off(release: str) -> str:
    """The ``47`` that Stop sends before ``release``, for its side and box."""
    frame = bytes.fromhex(release)
    return "47" if len(frame) == 1 else codec.command(0x47, frame[2]).hex()
