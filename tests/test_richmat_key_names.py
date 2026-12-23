"""The corrected keys of the Richmat remotes read as the picture that the apps draw on them.

``richmat_page_apps/keys.json.gz`` holds what each key shows, read from the pictures of the
apps on Richmat's download page. The other apps that draw the same pages show the same pictures.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

from custom_components.adjustable_bed.beds.richmat.key_names import key_names
from custom_components.adjustable_bed.profiles import richmat_page_apps
from custom_components.adjustable_bed.profiles.richmat_drawn_names import CORRECTED
from tests.entity_sends import entity_sends
from tests.test_richmat_fans import APPS, _code, _name, _section

DRAWN = defaultdict(set)
for _pages in json.loads(gzip.decompress(
    (Path(__file__).parent / "fixtures/richmat_page_apps/keys.json.gz").read_bytes()
)).values():
    for _remote, _page in _pages.items():
        for _press, _framed, _raw, _long, _label in _page["keys"]:
            DRAWN[_remote, _framed or _raw].add(_label)
KEYS: dict[str, set[int]] = defaultdict(set)
for _key in CORRECTED.split():
    _remote, _node, _operand = _key.split(".")
    KEYS[_remote].add(int(_operand, 16))
# The apps that draw their pages from the same pictures.
PICTURE_APPS = [
    name for name, app in APPS.items()
    if app.field == "product_type" and name not in ("gmmotor", "dorsal", *richmat_page_apps.APPS)
    or name in ("mlily_classic", "enso2")
]


def _words(name: str) -> str:
    """A name in the words of the shared entity names, without the number of a second key."""
    name = re.sub(r" 2$", "", re.sub(r" \((?:hold|long press)\)$", "", name.lower()))
    name = re.sub(r"^massage (head|foot) up$", r"\1 massage intensity up", name)
    name = name.replace("feet ", "foot ").replace("all motors", "whole bed").replace("-", " ")
    return re.sub(r"(?<=zero) g$", " gravity", name)


@pytest.mark.parametrize("name", PICTURE_APPS)
def test_a_corrected_key_reads_as_its_picture(name: str) -> None:
    app, checked = APPS[name], 0

    def corrected(domain: str, entity: Any) -> bool:
        spec = getattr(entity, "_spec", None)
        return domain == "button" and spec is not None and spec.key_code in KEYS[remote]

    for index, remote in enumerate(sorted(KEYS.keys() & set(app.remotes))):
        drive = asyncio.run(entity_sends(app.setup(remote, index % 2), only=corrected))
        first = {}
        for send in drive.sends:
            first.setdefault(send.source, send.payload)
        for domain, entity in drive.entities:
            spec, where = entity._spec, (name, remote, f"{entity._spec.key_code:02X}")
            shown = _name(domain, entity)
            if " off" in spec.name.lower():
                continue  # SVEN & SON's off key for BERM, named so already.
            # BERM's off key sends the code of its 15 minutes, and goes by its older code.
            sent = 0x5F if spec.key_code == 0x47 and remote == "BERM" else spec.key_code
            wanted = {_words(label) for label in DRAWN[remote, f"{sent:02X}"]}
            assert any(label in _words(shown) for label in wanted), (*where, shown, wanted)
            frame = first.get(f"button:{spec.key}:press")
            if frame is not None and len(frame) > 1:
                assert _code(frame) == sent, where
            checked += 1
    assert checked


@pytest.mark.parametrize(
    ("app", "remote", "names"),
    [
        # The save of a renamed position, and a key that saves on a tap.
        ("enso2", "O6RM", {0x58: "Position 1", 0x64: "Save position 1"}),
        ("enso2", "FIRM", {0xF7: "Save recline", 0xF6: "Recline"}),
        ("homezone", "FIRM", {0xF7: "Save recline", 0xF6: "Recline"}),
        ("lp2", "AERM", {0x91: "Lumbar memory", 0x92: "Save lumbar memory"}),
        ("homezone", "ALRM", {0x91: "Lumbar memory", 0x92: "Save lumbar memory"}),
        # Two keys with one code.
        ("avocadoecobase", "BERM", {0x47: "Massage off", 0x5F: "Massage timer 15 minutes"}),
        ("enso2", "BERM", {0x47: "Massage off", 0x5F: "Massage timer 15 minutes"}),
        # Two parts in opposite directions are no motor row.
        ("milemont", "LNRM", {
            0x26: "Backrest down and footrest up", 0x27: "Backrest up and footrest down",
        }),
    ],
)
def test_keys_that_belong_together_agree(app: str, remote: str, names: dict[int, str]) -> None:
    drive = asyncio.run(entity_sends(APPS[app].setup(remote, 0), only=lambda domain, entity: (
        domain == "button" and getattr(getattr(entity, "_spec", None), "key_code", None) in names
    )))
    shown = {entity._spec.key_code: _name(domain, entity) for domain, entity in drive.entities}
    assert shown == names
    if remote == "LNRM":
        assert {_section(entity) for _domain, entity in drive.entities} == {"utility"}


@pytest.mark.parametrize(
    ("remote", "motors"),
    [
        ("DARM", {"Left head": 0x24, "Right head": 0x26, "Feet": 0x3F}),
        ("UGRM", {"Right head": 0x24, "Left head": 0x26, "Motor 3": 0x3F}),
        ("EZRM", {"Head": 0x24, "Head 2": 0x26}),
    ],
)
def test_both_heads_have_a_name_and_a_row(remote: str, motors: dict[str, int]) -> None:
    drive = asyncio.run(entity_sends(
        APPS["lp2"].setup(remote, 0), only=lambda domain, entity: _section(entity) == "motors",
    ))
    rows = {}
    for domain, entity in drive.entities:
        shown = _name(domain, entity)
        if match := re.fullmatch(r"(.+) up( 2)?", shown):
            attributes = entity.capability_attributes
            rows[match[1] + (match[2] or "")] = attributes["card_motor"], entity._spec.key_code
    assert {part: code for part, (_row, code) in rows.items()} == motors
    assert len({row for row, _code in rows.values()}) == len(motors)


def test_the_timer_choices_say_what_the_remote_prints() -> None:
    for remote, printed in (("O0RM", [15, 20, 30]), ("OYRM", [15, 30, 30]), ("D0RM", [120, 180, 300])):
        names = key_names(remote, drawn=True)
        assert names is not None
        assert [names.printed_minutes(minutes) for minutes in (10, 20, 30)] == printed


def test_other_apps_keep_their_own_words() -> None:
    assert key_names("DARM") is None
    assert key_names("A0RM", drawn=True) is None
