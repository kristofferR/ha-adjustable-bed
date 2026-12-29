"""Generate command and timing tables for the Medeli and Lace guide."""

from datetime import datetime, time

from custom_components.adjustable_bed.codec import medeli_lace as codec
from custom_components.adjustable_bed.profiles import medeli_lace as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/medeli-lace.md"


def profiles() -> str:
    return _block(
        _table(
            ("App", "Bed type", "Normalized name fragments", "Motors"),
            [
                (
                    profile.label,
                    f"`{bed_type}`",
                    ", ".join(f"`{name}`" for name in profile.aliases),
                    "2 or 3",
                )
                for bed_type, profile in app.PROFILES.items()
            ],
        )
    )


def motion() -> str:
    return _block(
        _table(
            ("Motor", "Up", "Down"),
            [
                (
                    "Head" if axis == "back" else axis.title(),
                    *(_hex(codec.key(key)) for key in keys),
                )
                for axis, keys in app.MOTORS.items()
            ],
        )
    )


def keys() -> str:
    entries = (
        [(preset.label, "Both", _hex(codec.key(preset.key))) for preset in app.MEDELI.presets]
        + [
            (preset.label, "Lace Smart Bed", _hex(codec.key(preset.key)))
            for preset in app.LACE.cue_presets
        ]
        + [
            (f"{zone} massage {level or 'off'}", scope, _hex(codec.key(key)))
            for zone, mapping, scope in (
                ("Leg", app.LEG_LEVELS, "Both"),
                ("Back", app.BACK_LEVELS, "Lace Smart Bed"),
            )
            for level, key in enumerate(mapping)
        ]
        + [
            (f"Light {'on' if on else 'off'}", "Both", _hex(codec.key(key)))
            for on, key in app.LIGHT.items()
        ]
    )
    return _block(_table(("Control", "App", "Frame"), entries))


def schedules() -> str:
    return _block(
        _table(
            ("Operation", "Example frame"),
            [
                ("Wake at 07:30", _hex(codec.schedule(codec.Group.WAKE, True, time(7, 30)))),
                (
                    "Timed sleep at 22:30",
                    _hex(codec.schedule(codec.Group.SLEEP, True, time(22, 30))),
                ),
                (
                    "Automatic anti-snore, 23:00 to 05:00, high sensitivity",
                    _hex(
                        codec.anti_snore(True, time(23), time(5), app.SENSITIVITY["high"]),
                    ),
                ),
                (
                    "Sync clock, 29 December 2026 at 07:30:45",
                    _hex(codec.clock(datetime(2026, 12, 29, 7, 30, 45))),
                ),
            ],
        )
    )


def queries() -> str:
    return _block(
        _table(
            ("Query", "Frame", "Requires write without response"),
            [
                (
                    group.name.replace("_", " ").title(),
                    _hex(codec.query(group)),
                    ", ".join(
                        profile.label.split(" (", 1)[0]
                        for profile in app.PROFILES.values()
                        if group in profile.forced_queries
                    ),
                )
                for group in (
                    codec.Group.STATUS,
                    codec.Group.MOTORS,
                    codec.Group.VERSION,
                    codec.Group.SNORE_HISTORY,
                )
            ],
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Operation", "Timing"),
            [
                ("Movement refresh", f"{app.REFRESH * 1000:g} ms"),
                ("Status polling", f"{app.HEARTBEAT:g} s"),
                ("Status resume after motion", f"{app.MOVEMENT_RESUME:g} s"),
                ("Status resume after a key or setting", f"{app.ACTION_RESUME:g} s"),
                ("Wait for an echo", f"{app.ECHO_TIMEOUT * 1000:g} ms"),
                ("Medeli attempts per normal key", f"Up to {app.MEDELI.key_attempts}"),
                ("Wait for a motor count or schedule reply", f"{app.QUERY_TIMEOUT:g} s"),
                ("Maximum status pause for a missing history reply", f"{app.QUERY_TIMEOUT:g} s"),
                (
                    "Snore history",
                    f"First after {app.REPORT_START:g} s, then every {app.REPORT_INTERVAL:g} s",
                ),
            ],
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, f"medeli-lace-{render.__name__}", render)
    for render in (profiles, motion, keys, schedules, queries, timing)
]
