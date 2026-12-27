"""The corrected keys of the Richmat remotes read as the picture that the apps draw on them.

``richmat_page_apps/keys.json.gz`` holds what each key shows, read from the pictures of the
apps on Richmat's download page. The other apps that draw the same pages show the same pictures.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.adjustable_bed.beds.richmat.key_names import key_names
from custom_components.adjustable_bed.button import (
    BUTTON_DESCRIPTIONS,
    _combined_motor_buttons_for,
    _shown_description,
)
from custom_components.adjustable_bed.position_estimate import shown_motor
from custom_components.adjustable_bed.position_estimate_entities import (
    EstimatedPositionNumber,
    SetReferenceButton,
)
from custom_components.adjustable_bed.profiles import richmat_page_apps
from custom_components.adjustable_bed.profiles.richmat_drawn_names import (
    CORRECTED,
    MOTORS,
    corrected_names,
    motor_names,
)
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES
from tests.entity_sends import entity_sends
from tests.test_paired_coordinator import _pair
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


# The apps that list the same remotes in words of their own. SleepMor and Longlife are left out:
# they lay each remote out by itself, so their words stay.
WORD_APPS = [
    name for name in APPS
    if name not in (*PICTURE_APPS, *richmat_page_apps.APPS, "sleepmor", "longlife")
    and any(corrected_names(remote, words=True) for remote in APPS[name].remotes)
]
# What some of them call the thing on the picture.
SAME_THING = {
    "press and release": "release mode", "press and hold": "hold mode",
    "relieving stress": "soothing", "stress relief": "soothing",
    "massage 30 minute timer": "massage timer 30 minutes",
    "head lumbar position": "head and lumbar", "synchronize bed movement": "synced bed operation",
    "select release mode": "release mode", "select hold mode": "hold mode",
}
# The picture apps with covers or shared preset buttons.
SHARED_APPS = [
    "baseremote", "bedtech_bed_control", "enso2", "mlily_classic", "richmat_easy_rest",
    "smart_base", "svenson",
]
PARTS = ("head", "left head", "right head", "foot", "left foot", "right foot", "motor 3", "whole bed")
# One remote of each kind in the table of motors.
MOTOR_REMOTES = {remotes.split()[-1] for remotes in MOTORS.values()}


def _words(name: str) -> str:
    """A name in the words of the shared entity names, without the number of a second key."""
    name = re.sub(r" 2$", "", re.sub(r" \((?:hold|long press)\)$", "", name.lower()))
    name = re.sub(r"^massage (head|foot) up$", r"\1 massage intensity up", name)
    name = name.replace("feet ", "foot ").replace("all motors", "whole bed").replace("-", " ")
    name = name.replace("second head", "head").replace("second pillow", "pillow")
    name = re.sub(r"(head|foot) end tilt", r"tilt \1 end", name.replace("lower legs", "lower leg"))
    name = name.replace("legs ", "foot ")
    return SAME_THING.get(name, re.sub(r"(?<=zero) g$", " gravity", name))


def _wanted(remote: str, code: int) -> set[str]:
    """What a key may be called. The apps with words call forward and back up and down."""
    labels = {_words(label) for label in DRAWN[remote, f"{code:02X}"]}
    turned = {re.sub(r" (forward|back)$", "", label) for label in labels}
    turned = {f"{part} {way}" for part in turned - labels for way in ("up", "down")}
    # What tilts or moves there is the pillow, as some apps say.
    pillow = {re.sub(r"^(tilt|neck) (up|down)$", r"pillow \2", label) for label in labels | turned}
    return labels | turned | pillow


def test_the_table_of_motors_agrees_with_the_pictures() -> None:
    remotes = " ".join(MOTORS.values()).split()
    assert len(remotes) == len(set(remotes))
    unread = set()
    for remote in remotes:
        for code, name in motor_names(remote).items():
            # BERM's own key for its second motor goes by another code there.
            if (remote, code) == ("BERM", 0x44):
                continue
            if not DRAWN[remote, f"{code:02X}"]:
                unread.add(remote)
            else:
                assert _words(name) in _wanted(remote, code), (remote, f"{code:02X}", name)
    assert unread == {"BBRN", "MCRM", "PLRN"}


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


@pytest.mark.parametrize("name", [*SHARED_APPS, *WORD_APPS])
def test_no_cover_or_button_contradicts_the_picture(name: str) -> None:
    """Whatever sends a corrected key, a cover and a shared button too, shows its picture."""
    app, checked = APPS[name], 0
    for remote in sorted((KEYS.keys() | MOTOR_REMOTES) & set(app.remotes)):
        codes = set(corrected_names(remote, words=name in WORD_APPS))
        if not codes:
            continue
        drive = asyncio.run(entity_sends(
            app.setup(remote, 0), only=lambda domain, _entity: domain in ("button", "cover"),
        ))
        first = {}
        for send in drive.sends:
            first.setdefault(send.source, _code(send.payload))
        rows = []
        for domain, entity in drive.entities:
            shown = _name(domain, entity)
            key = getattr(entity, "entity_description", None) or entity._spec
            rows.append((domain, key.key, shown))
            if key.key == "stop":
                continue  # It presses the key that ends a position.
            if domain == "button":
                pressed = {"": first.get(f"button:{key.key}:press")}
            else:
                pressed = {
                    f" {way}": first.get(f"cover:{key.key}:{op}")
                    for way, op in (("up", "open"), ("down", "close"))
                }
                if not set(pressed.values()) <= codes:
                    continue  # Only one of its two keys is corrected.
            for way, code in pressed.items():
                wanted = _wanted(remote, code or 0)
                if code not in codes or (
                    domain == "cover" and code not in motor_names(remote)
                    and wanted.isdisjoint(f"{part}{way}" for part in PARTS)
                ):
                    continue
                if " off" in shown.lower() and remote == "BERM":
                    continue  # Its off key sends the code of its 15 minutes.
                label = _words(re.sub(r" 2$", "", shown) + way)
                # The app has "Head down" and "Foot down" for the keys that do that in one touch.
                assert any(
                    text in label or text == f"{label}, one touch" for text in wanted
                ), (name, remote, domain, shown, way, f"{code:02X}", wanted)
                checked += 1
        # One control, one name. A drive lists each side of a split bed again.
        names = Counter((domain, shown) for domain, _key, shown in dict.fromkeys(rows))
        if (name, remote) == ("dorsal", "ONRM"):
            names["button", "Flat"] -= 1  # Its position 1 sends the flat code, and is Flat too.
        assert max(names.values()) == 1, (name, remote, names.most_common(3))
    assert checked


@pytest.mark.parametrize(
    ("app", "remote", "names"),
    [
        # The save of a renamed position, and a key that saves on a tap.
        ("enso2", "O6RM", {0x58: "Position 1", 0x64: "Save position 1"}),
        ("goodvibe", "WQRM", {0x45: "Flat", 0x66: "Save flat"}),
        ("goodvibe", "FIRM", {0xF7: "Save recline", 0xF6: "Recline"}),
        ("enso2", "FIRM", {0xF7: "Save recline", 0xF6: "Recline"}),
        ("homezone", "FIRM", {0xF7: "Save recline", 0xF6: "Recline"}),
        # The name that the pictures give a key replaces a like one only in an app of pictures.
        ("enso2", "APRM", {0x21: "Release mode", 0x22: "Hold mode"}),
        ("lp2", "AERM", {0x91: "Lumbar memory", 0x92: "Save lumbar memory"}),
        ("homezone", "ALRM", {0x91: "Lumbar memory", 0x92: "Save lumbar memory"}),
        # The code of the 10 minute timer is the only massage key without a level or a mode.
        ("homezone", "DARM", {0x5F: "Massage off"}),
        ("richmat_nisco", "ONRM", {0x5F: "Massage off"}),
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
    for remote, printed in (("O0RM", [15, 20, 30]), ("D0RM", [120, 180, 300])):
        names = key_names(remote, drawn=True)
        assert names is not None
        assert [*names.printed_minutes((10, 20, 30)).values()] == printed


@pytest.mark.parametrize(
    ("app", "remote", "buttons"),
    [
        ("svenson", "WPRM", {
            "preset_zero_g": "Flat", "svenson_save_zero_g": "Save flat",
            "preset_memory_1": "Memory", "program_memory_1": "Save memory",
        }),
        ("smart_base", "O6RM", {"preset_tv": "Position 1", "smart_base_save_tv": "Save position 1"}),
        ("richmat", "BNRM", {
            "preset_flat": "Flat", "preset_memory_2": "Flat 2", "program_memory_2": "Save flat 2",
        }),
        # GVRM's Flat key has another code: its 31 raises the head. Smart Base has it on Nordic only.
        ("smart_base", "GVRM", {"preset_flat": "Flat"}),
        ("mlily_classic", "GVRM", {"preset_flat": "Flat"}),
        ("mlily_classic", "CERM", {"preset_memory_1": "Listening", "program_memory_1": "Save listening"}),
        # A pair has "Legs up" as the button of its legs motor.
        ("svenson", "ACRM", {"preset_lounge": "Legs up position"}),
        # RMControl has the SET key of these two as its first memory.
        ("rmcontrol", "ONRM", {"preset_memory_1": "Program", "preset_tv": "Position 3"}),
        # What SleepMor and Longlife call otherwise stays.
        ("rmcontrol", "CERM", {"preset_flat": "Flat", "preset_memory_1": "Memory 1"}),
        ("richmat", "O6RM", {"preset_tv": "Position 1", "preset_lounge": "Lounge"}),
    ],
)
def test_a_shared_button_and_its_save_read_alike(
    app: str, remote: str, buttons: dict[str, str]
) -> None:
    def key(entity: Any) -> str:
        return (getattr(entity, "entity_description", None) or entity._spec).key

    link = int((app, remote) == ("smart_base", "GVRM"))
    drive = asyncio.run(entity_sends(APPS[app].setup(remote, link), only=lambda domain, entity: (
        domain == "button" and key(entity) in buttons
    )))
    assert {key(entity): _name(domain, entity) for domain, entity in drive.entities} == buttons


@pytest.mark.parametrize(
    ("app", "remote", "covers"),
    [
        ("svenson", "DARM", {
            "back": ("Left head", "mdi:head"), "legs": ("Right head", "mdi:head"),
            "motor_3": ("Feet", "mdi:foot-print"),
        }),
        ("baseremote", "UGRM", {
            "head": ("Right head", "mdi:head"), "feet": ("Left head", "mdi:head"),
        }),
        ("mlily_classic", "EZRM", {
            "back": ("Head", "mdi:head"), "legs": ("Second head", "mdi:head"),
        }),
        # The app lists the feet of this remote twice.
        ("rmcontrol", "WXRM", {
            "head": ("Left head", "mdi:head"), "feet": ("Right head", "mdi:head"),
            "pillow": ("Feet", "mdi:foot-print"), "lumbar": ("Feet 2", "mdi:foot-print"),
        }),
        ("richmat_nisco", "O7RM", {
            "head": ("Left head", "mdi:head"), "feet": ("Right head", "mdi:head"),
            "pillow": ("Motor 3", "mdi:bed-outline"),
        }),
    ],
)
def test_a_cover_and_what_hangs_on_it_name_the_part_that_moves(
    app: str, remote: str, covers: dict[str, tuple[str, str]]
) -> None:
    drive = asyncio.run(entity_sends(
        APPS[app].setup(remote, 0), only=lambda domain, _entity: domain == "cover",
    ))
    shown = {entity.entity_description.key: entity for _domain, entity in drive.entities}
    assert {key: (_name("cover", entity), entity.icon) for key, entity in shown.items()} == covers
    rows = [entity.capability_attributes["card_motor"] for entity in shown.values()]
    assert rows == [entity.translation_key for entity in shown.values()]

    # A pair's buttons for both sides.
    pair, left, right = _pair([])
    left.capability_controller = right.capability_controller = drive.controller
    both = {
        button.unique_id: _name("button", button)
        for button in _combined_motor_buttons_for(pair, [left, right])
    }
    assert both == {
        f"pair_abc123_{key}_{way}_both": f"{name} {way}"
        for key, (name, _icon) in covers.items() for way in ("up", "down")
    }


def test_two_different_remotes_share_a_name_only_when_they_agree() -> None:
    def names_of(*remotes: str) -> list[str | None]:
        names = [key_names(remote, words=True) for remote in remotes]
        return [
            _shown_description(next(d for d in BUTTON_DESCRIPTIONS if d.key == key), names).translation_key
            for key in ("preset_tv", "preset_lounge")
        ]

    # The TV key recalls position 1 on O6RM and OMRM and position 3 on ONRM.
    assert names_of("O6RM", "ONRM") == ["preset_tv", "preset_lounge"]
    assert names_of("OMRM", "ONRM") == ["preset_tv", "catalog_preset"]
    assert names_of("ONRM", "THRM") == ["catalog_preset", "catalog_preset"]


def test_a_slot_name_from_the_catalog_does_not_hide_the_key() -> None:
    drive = asyncio.run(entity_sends(
        APPS["bedtech_classic"].setup("WPRM", 0), only=lambda domain, _entity: domain == "button",
    ))
    memory = [
        entity for _domain, entity in drive.entities
        if getattr(getattr(entity, "entity_description", None), "memory_slot", None) == 2
    ]
    assert len(memory) == 2
    assert [getattr(entity, "_attr_name", None) for entity in memory] == [None, None]


def test_the_estimated_position_of_a_right_head_is_not_the_feet() -> None:
    drive = asyncio.run(entity_sends(APPS["richmat"].setup("DARM", 0), only=lambda *_: False))
    bed = drive.controller
    assert [shown_motor(bed, motor) for motor in ("head", "feet")] == ["left_head", "right_head"]
    runtime = MagicMock(capability_controller=bed, entity_unique_id=lambda key: f"bed_{key}")
    number: Any = EstimatedPositionNumber(runtime, MagicMock(), MagicMock(), "feet")
    button: Any = SetReferenceButton(runtime, MagicMock(), MagicMock(), "feet")
    assert _name("number", number) == "Right head position (estimated)"
    assert _name("button", button) == "Set right head reference"
    assert (number.unique_id, button.unique_id) == ("bed_feet_position_estimated", "bed_set_feet_reference")
    assert number.icon == "mdi:head"
    assert "max_angle" not in number.extra_state_attributes


def test_a_remote_with_timer_keys_keeps_its_10_minutes() -> None:
    # These draw both "10 min" and "All off" on a key that sends 5F.
    for remote in ("BZRM", "M3RM", "MRRM", "R5RM", "U1RM", "U2RM", "W2RM"):
        assert "Massage off" in DRAWN[remote, "5F"] and "Massage timer 20 minutes" in DRAWN[remote, "63"]
        assert key_names(remote, drawn=True) is None


# What the maker's code declares as the only timer key of these remotes, where an app offers one.
ONLY_OFF = ("A9RM", "D2RM", "D4RM", "IARM", "IORM", "ONRM", "R2RM", "T5RM", "ULRM", "VORM", "Y3RM")


@pytest.mark.parametrize(
    ("app", "more", "options"),
    [
        *(
            (app, ("DARM", "VERM"), ["Off"])
            for app in (
                "smart_base", "bedtech_bed_control", "lp2", "bedsmart", "svenson", "tss_remote",
            )
        ),
        # These draw the 20 and 30 minute keys on every remote. The other apps of this family
        # rename VERM's key, which is a button there.
        *(
            (app, ("VERM",), ["Off", "20 min", "30 min"])
            for app in ("richmat_best_mattress", "richmat_harmony", "richmat_idealbed", "richmat_revive")
        ),
        *(
            (app, (), ["Off", "20 min", "30 min"])
            for app in (
                "bailey_bed_control", "bedtech_classic", "doctor_sleep", "richmat_americanstar",
                "richmat_blvd_home", "richmat_thomas", "richmat_tx", "rm_smart_bed", "rmbed",
                "wsilver_products",
            )
        ),
    ],
)
def test_the_timer_choice_of_an_off_key_is_off(
    app: str, more: tuple[str, ...], options: list[str]
) -> None:
    found = set()
    for remote in {*ONLY_OFF, "DARM", "LFRM", "VERM"} & set(APPS[app].remotes):
        drive = asyncio.run(entity_sends(APPS[app].setup(remote, 0), only=lambda domain, entity: (
            domain == "select" and entity.translation_key == "massage_timer"
        )))
        for _domain, entity in drive.entities:
            found.add(remote)
            assert entity.options == options, remote
            sent = [send for send in drive.sends if send.source == "select:massage_timer=Off"]
            assert _code(sent[0].payload) == 0x5F, remote
            # The choice stays on Off, whatever the app calls the key.
            state = {MASSAGE_TIMER_MINUTES: 10}
            entity._coordinator.controller_state = state
            assert entity.current_option == "Off", remote
    # TSS Remote has a button for the off key of these two.
    buttons = {"ONRM", "R2RM"} if app == "tss_remote" else set()
    assert found == {*ONLY_OFF, *more} - buttons


def test_two_timer_choices_never_read_the_same() -> None:
    names = key_names("OYRM", words=True)
    assert names is not None
    assert names.printed_minutes((10, 20)) == {10: 15, 20: 30}
    # An app that also offers the usual 30 minute key keeps its own time for the other one.
    assert names.printed_minutes((10, 20, 30)) == {10: 15, 20: 20, 30: 30}


def test_other_apps_keep_their_own_words() -> None:
    assert key_names("DARM") is None
    assert key_names("A0RM", drawn=True) is None
