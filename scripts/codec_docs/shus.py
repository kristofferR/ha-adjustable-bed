"""Reference tables for the SHUS codec and comfort profile."""

from datetime import datetime

from custom_components.adjustable_bed.codec import shus as codec
from custom_components.adjustable_bed.profiles import shus as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/shus.md"


def transports() -> str:
    return _block(
        _table(
            ("Role", "Characteristic UUID"),
            (
                ("Commands", f"`{codec.WRITE_UUID}`"),
                ("Notifications", f"`{codec.NOTIFY_UUID}`"),
            ),
        )
    )


def profiles() -> str:
    return _block(
        _table(
            ("Setup choice", "Layout key"),
            ((label, f"`{layout}`") for layout, label in app.LAYOUTS.items()),
        ),
        _table(
            ("Lift layout", "Layout key"),
            ((label, f"`{layout}`") for layout, label in app.LIFT_LAYOUTS.items()),
        ),
        _table(
            ("Setting", "Range"),
            (
                ("Heat level", f"{app.HEAT_LEVELS[0]}–{app.HEAT_LEVELS[-1]}"),
                (
                    "Body firmness",
                    f"{app.BODY_LEVELS[0]}–{app.BODY_LEVELS[-1]}, step {app.BODY_LEVELS.step}",
                ),
                (
                    "Waist firmness",
                    f"{app.WAIST_LEVELS[0]}–{app.WAIST_LEVELS[-1]}, step {app.WAIST_LEVELS.step}",
                ),
                ("Traction start", str(app.TRACTION_START)),
                ("Traction end", " then ".join(map(str, app.TRACTION_END))),
                (
                    "Gauge target",
                    f"{app.GAUGE_TARGETS[0]}–{app.GAUGE_TARGETS[-1]}, step {app.GAUGE_TARGETS.step}",
                ),
            ),
        ),
        _table(
            ("Timing", "Interval"),
            (
                (
                    "Automatic guest clock",
                    f"After {app.CLOCK_DELAY:g} s, when the command lane is idle",
                ),
                (
                    "Heartbeat",
                    f"{app.HEARTBEAT_START:g} s initially, then every {app.HEARTBEAT_INTERVAL:g} s",
                ),
                ("Feedback wait", f"Up to {app.FEEDBACK_WAIT:g} s"),
                ("Maximum age of retained feedback", f"{app.FEEDBACK_MAX_AGE:g} s"),
                ("Held lift step", f"{app.LIFT_STEP_MS} ms"),
                ("Gauge", f"{app.GAUGE_TICKS} ticks at {app.GAUGE_INTERVAL:g} s intervals"),
            ),
        ),
        _table(
            ("Gauge signed current", "Next selected-side level"),
            (
                ("Start", str(app.GAUGE_START)),
                *(
                    (f"{low}–{high}", str(level) if level is not None else "Selected target")
                    for low, high, level in app.GAUGE_STAGES
                ),
                ("Equals selected target after the final write", "Finish"),
            ),
        ),
    )


def commands() -> str:
    return _block(
        _table(
            ("Command", "Example frame"),
            (
                (
                    "Guest clock, 2026-12-02 08:09:10",
                    _hex(codec.clock(datetime(2026, 12, 2, 8, 9, 10))),
                ),
                ("Heartbeat", _hex(codec.heartbeat())),
                ("Heat off", _hex(codec.heat(app.HEAT_LEVELS[0]))),
                ("Heat at highest level", _hex(codec.heat(app.HEAT_LEVELS[-1]))),
                ("Left and right firmness, 40 / 60", _hex(codec.firmness(40, 60))),
                ("Body 40 / 60 and waist 20 / 15", _hex(codec.sections(40, 60, 20, 15))),
                ("Right traction start", _hex(codec.sections(40, 60, 20, app.TRACTION_START))),
                *(
                    (name.replace("_", "-").capitalize(), _hex(codec.mode(mode)))
                    for name, mode in app.MODES.items()
                ),
                (
                    "Automatic inflation, Monday 08:15",
                    _hex(codec.schedule(codec.ScheduleKind.INFLATION, 8, 15, 1)),
                ),
                (
                    "Automatic awakening, weekdays 06:30",
                    _hex(codec.schedule(codec.ScheduleKind.AWAKENING, 6, 30, 31)),
                ),
                (
                    "Turn off automatic awakening",
                    _hex(codec.schedule(codec.ScheduleKind.AWAKENING, 6, 30, 0)),
                ),
                *(
                    (
                        f"Whole {name.title()} target",
                        _hex(codec.motor_vector(head // 5, foot // 5, head // 5, foot // 5)),
                    )
                    for name, (head, foot) in app.LIFT_PRESETS.items()
                ),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "shus-transports", transports),
    (GUIDE, "shus-profiles", profiles),
    (GUIDE, "shus-commands", commands),
]
