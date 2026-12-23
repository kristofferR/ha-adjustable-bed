"""Fangchuibo tables from its codec and profile."""

from custom_components.adjustable_bed.codec import fangchuibo as wire
from custom_components.adjustable_bed.const import BED_TYPE_FANGCHUIBO
from custom_components.adjustable_bed.profiles import fangchuibo as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/fangchuibo.md"


def _hex(frame: bytes) -> str:
    return f"`{frame.hex(' ').upper()}`"


def transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{wire.SERVICE}`"),
                ("Write, without response", f"`{wire.WRITE}`"),
                ("Notify", f"`{wire.NOTIFY}`"),
            ),
        ),
        "",
        f"Bed type: `{BED_TYPE_FANGCHUIBO}`. Bluetooth name: starts with "
        + " or ".join(f"`{name}`" for name in app.NAMES)
        + f". `{app.MODULE_NAME}` only suggests the app for a device you pick yourself.",
    )


def commands() -> str:
    start = 3800
    sides: tuple[tuple[str, wire.Side], ...] = (
        ("left", "left"),
        ("right", "right"),
        ("one sleeper", "both"),
    )
    buttons = (
        ("Softest", app.SOFTEST),
        ("Medium", app.MIDDLE),
        ("Firmest", app.FIRMEST),
        (f"Firmer from {start}", app.firmer(start)),
        (f"Softer from {start}", app.softer(start)),
    )
    online = wire.Mode.ONLINE
    return _block(
        _table(
            ("Action", "Bytes"),
            (
                ("Read state", _hex(wire.READ_STATE)),
                *(
                    (f"{name}, {label}", _hex(wire.set_points(side, value, value)))
                    for name, value in buttons
                    for label, side in sides
                ),
                ("Sleep mode", _hex(wire.mode(online, wire.Mode.SLEEP))),
                ("Wake up mode", _hex(wire.mode(online, wire.Mode.WAKE))),
                ("One sleeper", _hex(wire.layout(online, single=True))),
                ("Two sleepers", _hex(wire.layout(online, single=False))),
            ),
        ),
        "",
        f"The mode and layout rows start from a reported mode of `{online:04X}`.",
    )


def levels() -> str:
    return _block(
        _table(
            ("Level", "Set-point"),
            (
                (str(level), str(app.set_point(level)))
                for level in range(app.LEVEL_MIN, app.LEVEL_MAX + 1)
            ),
        )
    )


def mode() -> str:
    names = {
        wire.Mode.SLEEP: "Sleep mode",
        wire.Mode.WAKE: "Wake up mode",
        wire.Mode.ONLINE: "Connected to a network, not used here",
        wire.Mode.POINT_KEY: "Registers 5 to 8 hold a key, not used here",
        wire.Mode.FIXED_SINGLE: "The layout for one sleeper is fixed",
        wire.Mode.SINGLE: "Layout for one sleeper",
    }
    return _block(
        _table(("Bit", "Meaning"), ((f"`{bit:04X}`", names[bit]) for bit in wire.Mode)),
    )


def timing() -> str:
    return _block(
        _table(
            ("Step", "Seconds"),
            (
                (name, f"{value:g}")
                for name, value in (
                    ("Connection attempt", app.CONNECT_TIMEOUT),
                    ("Wait for the acknowledgement of a write", app.ACK_SECONDS),
                    ("From the acknowledgement to the next read", app.READ_DELAY),
                    ("Wait for the state", app.REPLY_SECONDS),
                )
            ),
        )
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "fangchuibo-transport", transport),
    (GUIDE, "fangchuibo-commands", commands),
    (GUIDE, "fangchuibo-levels", levels),
    (GUIDE, "fangchuibo-mode", mode),
    (GUIDE, "fangchuibo-timing", timing),
)
