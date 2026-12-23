"""Render the Ativitá family's layouts, command menus and scheduled writes."""

from datetime import datetime

from custom_components.adjustable_bed.codec import ativita as wire
from custom_components.adjustable_bed.profiles import ativita as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/ativita.md"
LITE = app.PROFILES["ativita_lite"]
SECTIONS = {
    "M": "Movement",
    "V": "Audiovibe",
    "O": "Light",
    "U": "Heating",
    "L": "Quântica",
}
POINTS = {"numbered": "Numbered", "named": "Named", "drawn": "By layout"}


def bed_types() -> dict[str, tuple[str, ...]]:
    return {key: (profile.name,) for key, profile in app.PROFILES.items()}


def profiles() -> str:
    return _block(
        _table(
            (
                "Bed type",
                "App",
                "Layout",
                "Points",
                "Lighting",
                "Switched off in the app",
                "Apply current settings",
                "Hold",
                "Delay per call",
                "Configuration after subscription",
                "Write timeout",
                "Name limit",
            ),
            (
                (
                    key,
                    f"{p.name} {p.version}",
                    "Primary only" if p.combined else "Primary, plus left on ME",
                    POINTS[p.points],
                    "Manual only"
                    if p.status_wait
                    else "Manual and routines"
                    if p.manual_light and "O" not in p.sections_off
                    else "Routines only",
                    ", ".join(name for key, name in SECTIONS.items() if key in p.sections_off)
                    or "None",
                    "Yes" if p.apply_current else "No",
                    str(p.execution.hold),
                    f"{p.write_delay_ms} ms",
                    f"{p.config_delay_ms} + {p.write_delay_ms} ms"
                    if p.status_wait is None
                    else f"First. The clock follows the status or {p.status_wait:g} s",
                    f"{p.write_timeout:g} s",
                    f"{p.name_limit} UTF-16 units" if p.status_wait is None else "No rename",
                )
                for key, p in app.PROFILES.items()
            ),
        )
    )


def transports() -> str:
    return _block(
        _table(
            ("Service", "Characteristic", "Operations"),
            [(wire.SERVICE, wire.CHARACTERISTIC, "Subscribe, write without response")],
        )
    )


def movement() -> str:
    return _block(
        _table(
            ("Bank", "Head up", "Head down", "Legs up", "Legs down", "Stop"),
            (
                (
                    bank,
                    *(
                        wire.motion(bank, code).decode()
                        for codes in app.AXES.values()
                        for code in codes
                    ),
                    wire.motion(bank).decode(),
                )
                for bank in app.BANKS
            ),
        )
    )


def settings() -> str:
    def span(key: str, limit: int) -> str:
        return f"{wire.setting(key, 1).decode()} to {wire.setting(key, limit).decode()}"

    return _block(
        _table(
            ("Feature", "Off", "On"),
            (
                (name, wire.setting(key, 0).decode(), wire.setting(key, 1).decode())
                for key, name in (
                    ("WB", "Massage"),
                    ("WV", "Audiovibe"),
                    ("WU", "Heating"),
                    ("WO", "Light"),
                    ("WL", "Quântica"),
                    ("N", "Automatic massage"),
                )
            ),
        ),
        _table(
            ("Control", "Values"),
            [
                *(
                    (f"Massage program ({marker or 'plain'})", span("B", limit))
                    for marker, limit in app.MODES.items()
                ),
                *(
                    (label, span(key, app.LEVELS[key]))
                    for key, label in (
                        ("D", "Massage intensity"),
                        ("I", "Audiovibe channel"),
                        ("H", "Audiovibe intensity or sensitivity"),
                        ("T", "Audiovibe power"),
                    )
                ),
                *(
                    (
                        label,
                        ", ".join(
                            f"{wire.setting(key, n).decode()} {item}"
                            for n, item in enumerate(options, 1)
                        ),
                    )
                    for key, label, options in (
                        ("F", "Massage or Audiovibe side", app.SIDES),
                        ("@U", "Heating side", app.SIDES),
                        ("O", "Light", app.COLORS),
                    )
                ),
            ],
        ),
        _table(
            ("Timer", "Values"),
            [
                *(
                    (
                        name + " (minutes)",
                        ", ".join(wire.setting(key, n).decode() for n in app.TIMERS[key]),
                    )
                    for key, name in (
                        ("C", "Massage"),
                        ("J", "Audiovibe"),
                        ("U", "Heating"),
                        ("P", "Light"),
                    )
                ),
                *(
                    (f"Quântica ({unit})", ", ".join(wire.setting("L", n).decode() for n in values))
                    for unit, values in app.QUANTICA.items()
                ),
            ],
        ),
        _table(
            ("Point layout", "Available points", "By layout", "All selected"),
            (
                (
                    layout,
                    ", ".join(str(i + 1) for i in indexes),
                    ", ".join(app.DRAWN_ZONES[layout][i] for i in indexes).capitalize(),
                    wire.points(layout, set(indexes)).decode(),
                )
                for layout, indexes in wire.POINTS.items()
            ),
        ),
    )


def routines() -> str:
    return _block(
        _table(
            ("Routine", "Writes with all controls available"),
            (
                (app.ROUTINE_NAMES[key], " ".join(frame.decode() for frame in frames))
                for key, frames in [
                    *((key, app.routine_frames(card, set())) for key, card in app.ROUTINES.items()),
                    ("free", app.STOP_ROUTINE),
                ]
            ),
        )
    )


def setup() -> str:
    return _block(
        _table(
            ("Operation", "Write or example"),
            [
                (
                    "Local clock, Sunday 07:05:09",
                    wire.clock(datetime(2026, 1, 4, 7, 5, 9)).decode(),
                ),
                ("Read configuration", wire.CONFIG.decode()),
                ("Edit alarm, 06:05", wire.alarm("0605", enable=False).decode()),
                ("Enable at 06:05", wire.alarm("0605", enable=True).decode()),
                ("Disable alarm", wire.setting("WG", 0).decode()),
                *(
                    (
                        f"Repeat {'on' if flag else 'off'}, Monday through Sunday",
                        ", ".join(wire.setting("R" + day, flag).decode() for day in wire.DAYS),
                    )
                    for flag in (1, 0)
                ),
                (
                    "Repeat on in Sleep AZ, Monday through Sunday",
                    ", ".join(wire.setting("R" + day, 1).decode() for day in wire.ENGLISH_DAYS),
                ),
                (
                    "No days / some days",
                    " / ".join(wire.setting("RRE", n).decode() for n in (0, 1)),
                ),
                ("Rename to Bed (hex)", _hex(wire.rename("Bed"))),
            ],
        )
    )


def lite() -> str:
    def timer(key: str) -> str:
        values = LITE.timers[key]
        return (
            f"{wire.setting(key, values[0]).decode()} to {wire.setting(key, values[-1]).decode()}"
        )

    labels = {
        "head_legs_up": "Head and legs up",
        "head_legs_down": "Head and legs down",
        "head_up_legs_down": "Head up, legs down",
        "head_down_legs_up": "Head down, legs up",
    }
    return _block(
        _table(
            ("Operation", "Writes"),
            [
                *(
                    (labels[key], wire.motion("M", *codes).decode())
                    for key, codes in LITE.combined.items()
                ),
                (
                    "Head up on a board without legs",
                    wire.motion("M", "CC", absent=("PC", "PB")).decode(),
                ),
                (
                    "Enable the alarm at 06:05",
                    f"{wire.alarm('0605', enable=False).decode()}, "
                    f"{wire.setting('WG', 1).decode()}",
                ),
                (
                    "Repeat alarm off / on",
                    " / ".join(wire.setting("RRE", n).decode() for n in (0, 1)),
                ),
                ("Audiovibe timer", timer("J")),
                ("Heating timer", timer("U")),
            ],
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, f"ativita-{renderer.__name__}", renderer)
    for renderer in (profiles, transports, movement, settings, routines, setup, lite)
]
