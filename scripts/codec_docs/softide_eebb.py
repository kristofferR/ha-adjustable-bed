"""Render Softide's timestamped control profiles and command examples."""

from datetime import datetime

from custom_components.adjustable_bed.codec import softide_eebb as codec
from custom_components.adjustable_bed.profiles import softide_eebb as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/softide-eebb.md"
EXAMPLE_CLOCK = datetime(2026, 12, 2, 21, 34, 56)


def profiles() -> str:
    return _block(
        _table(
            ("Bed type", "App", "Side bytes", "Movement refresh"),
            (
                (
                    f"`{bed_type}`",
                    f"{profile.label} {profile.version}",
                    ", ".join(
                        f"{app.SIDE_LABELS[side]} `{profile.side({app.CONF_SOFTIDE_BED_SIDE: side}):02X}`"
                        for side in app.SIDES
                    )
                    if profile.side_selectable
                    else f"Fixed `{profile.side({}):02X}`",
                    f"{profile.refresh_ms} ms",
                )
                for bed_type, profile in app.PROFILES.items()
            ),
        )
    )


def transports() -> str:
    return _block(
        _table(
            ("Role", "Characteristic", "Use"),
            (
                ("Readiness marker", codec.INFO, "Presence check"),
                ("Timer status", codec.NOTIFY, "Notification subscription"),
                ("Control and Bluetooth name", codec.WRITE, "Write without response if offered"),
            ),
        )
    )


def commands() -> str:
    rows = [
        (action.replace("_", " ").capitalize(), key)
        for action, key in (app.MOVEMENT | app.EXTRA_MOVEMENT | app.PRESETS).items()
    ]
    rows += [
        (f"{zone.capitalize()} massage {level or 'off'}", key)
        for zone, keys in app.MASSAGE.items()
        for level, key in enumerate(keys)
    ]
    rows += [
        (f"Massage timer {f'{minutes} min' if minutes else 'off'}", key)
        for minutes, key in app.TIMER.items()
    ]
    rows += [("Light on" if enabled else "Light off", key) for enabled, key in app.LIGHT.items()]
    rows.append(("Massage step at a range boundary", 0))
    return _block(
        _table(
            ("Control", "Key", "Example frame"),
            (
                (label, f"`{key:02X}`", _hex(codec.control(1, key, EXAMPLE_CLOCK)))
                for label, key in rows
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "softide-eebb-profiles", profiles),
    (GUIDE, "softide-eebb-transports", transports),
    (GUIDE, "softide-eebb-commands", commands),
]
