"""HEKA receiver, base, mattress and report references."""

from datetime import datetime

from custom_components.adjustable_bed.codec import aidi
from custom_components.adjustable_bed.codec import heka as wire
from custom_components.adjustable_bed.codec import heka_report as report
from custom_components.adjustable_bed.profiles import heka as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/heka.md"


def receivers() -> str:
    return _block(
        _table(
            ("Receiver", "Saved choice", "Version selector", "Work read / write"),
            (
                (label, f"`{key}`", "–", "–")
                if key in app.BASES
                else (
                    label,
                    f"`{key}`",
                    str(profile.version_side),
                    ", ".join(
                        f"{profile.work_side(i, write=False)} / {profile.work_side(i, write=True)}"
                        for i in range(2 if profile.shared else 1)
                    )
                    if profile.ordinary
                    else "–",
                )
                for key, label in app.CHOICES.items()
                for profile in [app.Mattress(key.split("_")[0], key.endswith("_secondary"))]
            ),
        ),
        _table(
            ("GATT role", "UUID"),
            (("Service", f"`{app.SERVICE}`"), ("Write and notify", f"`{app.IO}`")),
        ),
    )


def base() -> str:
    return _block(
        _table(
            ("Base", "Position", "Motor", "Degrees", "Reply byte"),
            (
                (
                    model.upper(),
                    axis.capitalize(),
                    str(app.AXES[axis][0]),
                    f"0–{app.AXES[axis][1]}",
                    str(offset),
                )
                for model, axes in app.BASES.items()
                for axis, offset in axes.items()
            ),
        ),
        _table(
            ("Action", "Write"),
            (
                ("Stop", _hex(aidi.fixed("stop"))),
                ("Save memory", _hex(aidi.fixed("save_1"))),
                ("Read positions", _hex(aidi.query())),
                ("Set back to 15°", _hex(aidi.target(app.AXES["back"][0], app.SPEED, 15))),
                *(
                    (f"{name} +{at} ms", _hex(aidi.fixed(key)))
                    for name, (key, at) in app.FIXED.items()
                ),
            ),
        ),
        _table(
            ("Program", "Massage frequency at +400 ms on L5/L7", "Time in ms → motor and degrees"),
            (
                (
                    name,
                    str(app.PROGRAM_FREQUENCY.get(name, "–")),
                    ", ".join(f"{at} → {axis} at {angle}°" for at, axis, angle in app.steps(name)),
                )
                for name in app.PROGRAMS
            ),
        ),
        _table(
            ("Massage", "Write"),
            (
                *(
                    (f"{zone.capitalize()} {value}", _hex(aidi.massage_level(zone, value)))
                    for zone in ("back", "legs", "frequency")
                    for value in range(int(zone == "frequency"), 4)
                ),
                *(
                    (f"{minutes} min at default levels", _hex(aidi.massage(1, 1, 2, timer)))
                    for timer, minutes in enumerate(app.TIMERS)
                ),
                ("Stop massage", _hex(aidi.massage(0, 0, 0, 0))),
                ("Stop follow-up with defaults and no timer", _hex(aidi.massage(0, 0, 2, -1))),
            ),
        ),
    )


def mattress() -> str:
    rows = [
        *((f"Version {i}", wire.VERSION, (i,)) for i in range(2)),
        *(
            (f"Activation {label}", wire.ACTIVATION, (i,))
            for i, label in enumerate(("read", "open", "close", "lock"))
        ),
        *((f"Sleep mode {i}", wire.MODE, (i,)) for i in range(2)),
        *((f"Read work {i}", wire.WORK, (0, i)) for i in range(2)),
        *((f"Work {i} set to {v}", wire.WORK, (1, v, i)) for i in range(2) for v in range(2)),
        ("Read waist", wire.WAIST, (0,)),
        *((f"Waist mode {i}", wire.WAIST, (1, i)) for i in range(1, 4)),
        ("Read column", wire.COLUMN, (0,)),
        ("Set column", wire.COLUMN, (1, 1)),
        ("Status", wire.STATUS, ()),
        ("Temperature flag query", wire.TEMPERATURE, (0, 0)),
        ("Set temperature flag", wire.TEMPERATURE, (1, 1)),
        ("Display", wire.SCENE, (1, 0)),
        ("Home", wire.SCENE, (1, 1)),
        ("Adult example", wire.PROFILE, (1, 170, 65, 48)),
        ("Child example", wire.CHILD, (125, 24, 7)),
        ("Initialize", wire.INITIALIZE, ()),
        ("Check occupancy", wire.OCCUPANCY, ()),
        ("Acknowledge occupancy", wire.PRESENCE, (1,)),
        *((f"Pressure {i}", wire.PUMP, (i,)) for i in range(4)),
        *((f"Level {i}", wire.LEVEL, (i,)) for i in range(2)),
        ("Level complete", wire.LEVEL_DONE, (1,)),
        *(
            (f"Study {side} upload {v}", wire.UPLOAD, (v, side, 1))
            for side in range(2)
            for v in (1, 0)
        ),
        *(
            (f"Study {side} posture {p}", wire.POSTURE, (p, side))
            for side in range(2)
            for p in app.POSTURES
        ),
        *(
            (name, head, (1,))
            for name, head in zip(
                ("Stable", "Mismatch", "Movement", "Left bed", "Adjusting", "Adjusted"),
                wire.STUDY_EVENTS,
                strict=True,
            )
        ),
        ("Confirm adjustment", wire.CONFIRM, (0,)),
        ("Read lumbar", wire.LUMBAR, (0,)),
        ("Set lumbar example", wire.LUMBAR, (1, 5, 0, 1, 2, 3)),
        *((f"Weights {i}", wire.WEIGHTS, (i,)) for i in range(6)),
    ]
    return _block(
        _table(
            ("Operation", "Write"),
            ((name, _hex(wire.frame(head, *args))) for name, head, args in rows),
        )
    )


def reports() -> str:
    return _block(
        _table(
            ("Operation", "Write"),
            (
                ("Read clock", _hex(report.frame(report.READ_CLOCK))),
                (
                    "Set local clock to 2026-12-15 10:04:05",
                    _hex(report.clock(datetime(2026, 12, 15, 10, 4, 5))),
                ),
                ("Read bounds", _hex(report.frame(report.BOUNDS))),
                ("Read page 0x1230", _hex(report.page(0x1230))),
                ("Clear records", _hex(report.frame(report.ERASE))),
                ("Start live data", _hex(report.frame(report.STREAM, 1))),
                ("End live data", _hex(report.frame(report.STREAM, 0))),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, f"heka-{fn.__name__}", fn) for fn in (receivers, base, mattress, reports)
]
