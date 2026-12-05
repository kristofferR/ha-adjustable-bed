"""AVEK reference tables from its codec and fixed app profile."""

from custom_components.adjustable_bed.codec import avek as codec
from custom_components.adjustable_bed.codec.aminach import ADDRESS_REQUEST, adapter_response
from custom_components.adjustable_bed.profiles import moteck_tba3
from custom_components.adjustable_bed.profiles.avek import AVEK
from custom_components.adjustable_bed.profiles.moteck_tba5 import (
    CCCD,
    LAYOUT_CHOICES,
    SCAN_PREFIXES,
    TBA5,
    WORDS,
)
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/avek.md"


def transports() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{codec.SERVICE_UUID}`"),
                ("Write", f"`{codec.WRITE_UUID}`"),
                ("Notify", f"`{codec.NOTIFY_UUID}`"),
            ),
        )
    )


def profiles() -> str:
    return _block(
        _table(
            (
                "Profile / bed type",
                "Name prefixes (case-sensitive)",
                "Refresh",
                "App Initial waiter",
                "HA Initial limit",
                "HA identity wait",
                "Initial endpoint (raw count)",
            ),
            (
                (
                    f"`{AVEK.key}`",
                    ", ".join(f"`{p}*`" for p in AVEK.name_prefixes),
                    f"{AVEK.refresh_ms} ms",
                    f"{AVEK.initial_checks} × {AVEK.initial_check_ms} ms, conditional cancellation",
                    f"{AVEK.initial_limit_ms} ms",
                    f"{AVEK.identity_timeout_s:g} s",
                    str(AVEK.initial_endpoint),
                ),
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Control", "Word", "Bytes"),
            ((a.label, f"`{a.word:04X}`", _hex(a.frame)) for a in AVEK.actions),
        ),
        _table(
            ("Identity", "Bytes"),
            (
                ("Exact device challenge", _hex(codec.IDENTITY_REQUEST)),
                (
                    "Example reply, app ID 001122334455",
                    _hex(codec.identity(bytes.fromhex("001122334455"))),
                ),
            ),
        ),
    )


def tba5() -> str:
    return _block(
        _table(
            ("Name prefixes (case-sensitive)", "Layouts", "Default", "Refresh", "TX descriptor"),
            ((
                ", ".join(f"`{prefix}*`" for prefix in SCAN_PREFIXES),
                ", ".join(LAYOUT_CHOICES.values()),
                LAYOUT_CHOICES[TBA5.default_motor_count],
                f"{TBA5.refresh_ms} ms",
                f"`{CCCD}`",
            ),),
        ),
        _table(
            ("Single-motor control", "Two-motor control", "Word", "Bytes"),
            (
                (single, dual, f"`{WORDS[action]:04X}`", _hex(TBA5.frame(action)))
                for action, single, dual in (
                    ("back_up", "Motor up", "Back up"),
                    ("back_down", "Motor down", "Back down"),
                    ("legs_up", "", "Foot up"),
                    ("legs_down", "", "Foot down"),
                )
            ),
        ),
        _table(
            ("Address exchange", "Bytes"),
            (
                ("Exact request", _hex(ADDRESS_REQUEST)),
                ("Example reply, adapter 01:23:45:67:89:AB", _hex(adapter_response("01:23:45:67:89:AB"))),
            ),
        ),
    )


def tba3() -> str:
    return _block(
        _table(
            ("Bed type", "Layout", "Axes", "Refresh", "Memory keys"),
            (
                (
                    f"`{bed_type}`", layout.label,
                    ", ".join("foot" if axis == "legs" else axis for axis in layout.axes),
                    f"{profile.refresh_ms(layout)} ms", "1, 2 and Save" if layout.memory else "None",
                )
                for bed_type, profile in moteck_tba3.PROFILES.items()
                for layout in moteck_tba3.LAYOUTS.values()
            ),
        ),
        _table(
            ("Layout", "Control", "Word", "Bytes"),
            (
                (
                    layout.label, action.replace("legs_", "foot_").replace("_", " ").capitalize(),
                    f"`{layout.word(action, {}):04X}`", _hex(layout.frame(action, {})),
                )
                for layout in moteck_tba3.LAYOUTS.values()
                for action in layout.controls
            ),
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, "avek-transports", transports),
    (GUIDE, "avek-profiles", profiles),
    (GUIDE, "avek-commands", commands),
    (GUIDE, "moteck-tba5", tba5),
    (GUIDE, "moteck-tba3", tba3),
]
