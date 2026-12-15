"""INTEX Air Mattress Remote screens, transport and frames."""

from datetime import datetime

from custom_components.adjustable_bed.codec import intex as codec
from custom_components.adjustable_bed.profiles import intex as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/intex.md"


def profiles() -> str:
    return _block(
        _table(
            ("Device name contains", "Profile", "Screen byte", "Keys"),
            (
                (
                    f"`{token}`",
                    f"[{p.screen.name.title()}](#{p.screen.name.lower()})",
                    f"`{p.screen:02X}`",
                    ", ".join(p.keys),
                )
                for token, p in app.PROFILES.items()
            ),
        ),
        f"Look for `{app.MARKER}` anywhere in the last manufacturer record, including the company bytes. "
        "Match the device name in table order, with the case shown.",
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{codec.SERVICE}`"),
                ("Write", f"`{codec.WRITE}`"),
                ("Notify", f"`{codec.NOTIFY}`"),
            ),
        ),
        _table(
            ("Event", "Delay or interval"),
            (
                ("Subscribe after service discovery", f"{app.SUBSCRIBE_DELAY * 1000:g} ms"),
                ("Before a write", f"{app.WRITE_DELAY * 1000:g} ms"),
                ("Write timeout", f"{app.WRITE_TIMEOUT * 1000:g} ms"),
                ("Conditional retry", f"{app.RETRY * 1000:g} ms"),
                ("First long press and each repeat", f"{app.HOLD_MS} ms"),
                ("Apply a side step", f"{app.STEP_DELAY * 1000:g} ms"),
                ("Send a side target after the last step or a switch", f"{app.DEBOUNCE:g} s"),
                ("Between STOP sequence steps", f"{app.STOP_GAP * 1000:g} ms"),
            ),
        ),
    )


def commands() -> str:
    return _block(
        _table(
            ("Profile", "Key", "Tap", "Hold", "Active bit"),
            (
                (
                    p.screen.name.title(),
                    name,
                    _hex(p.frame(name)),
                    _hex(p.frame(name, held=True)),
                    f"`{mask:02X}`",
                )
                for p in app.PROFILES.values()
                for name, mask in p.keys.items()
            ),
        )
    )


def other() -> str:
    return _block(
        _table(
            ("Command", "Example value", "Frame"),
            (
                (
                    "Bed left pressure",
                    "35",
                    _hex(codec.pressure(codec.Screen.BED, codec.Side.LEFT, 35)),
                ),
                (
                    "Bed right pressure",
                    "60",
                    _hex(codec.pressure(codec.Screen.BED, codec.Side.RIGHT, 60)),
                ),
                (
                    "Medium target",
                    "70%",
                    _hex(codec.pressure(codec.Screen.MEDIUM, codec.Side.LEFT, 70)),
                ),
                (
                    "Medium clock",
                    "2026-12-15 23:59",
                    _hex(codec.clock(datetime(2026, 12, 15, 23, 59))),
                ),
                ("Simple or Medium replay before a key", "Empty", _hex(codec.checked(b""))),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "intex-profiles", profiles),
    (GUIDE, "intex-transport", transport),
    (GUIDE, "intex-commands", commands),
    (GUIDE, "intex-other", other),
]
