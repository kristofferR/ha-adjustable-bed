"""Generate the DAUPHIN guide from its profiles and wire encoders."""

from datetime import datetime, timedelta, timezone

from custom_components.adjustable_bed.codec import dauphin as codec
from custom_components.adjustable_bed.profiles import dauphin as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/dauphin.md"


def layouts() -> str:
    return _block(_table(
        ("Model", "Motor controls", "Memory recall", "Light and massage", "Alarm"),
        (
            (label, ", ".join(axis.label for axis in app.LAYOUTS[key]),
             "2 slots" if key != "fjora" else "None",
             "Yes" if key in app.ACCESSORY_MODELS else "None", "Daily")
            for key, label in app.MODELS.items()
        ),
    ))


def motion() -> str:
    return _block(_table(
        ("Model", "Motion", "P1 up / down", "P2 up / down"),
        (
            (app.MODELS[model], axis.label,
             " / ".join(_hex(axis.frame("p1", direction)) for direction in (True, False)),
             " / ".join(_hex(axis.frame("p2", direction)) for direction in (True, False)))
            for model in ("signature", "duo")
            for axis in app.LAYOUTS[model]
        ),
    ), "FJORA and CONFORT use the matching subset of SIGNATURE commands.")


def presets() -> str:
    labels = {
        "preset_flat": "Flat", "preset_zero_g": "Zero gravity", "preset_tv": "TV",
        "preset_anti_snore": "Anti-snore", "preset_memory_1": "Memory 1", "preset_memory_2": "Memory 2",
    }
    return _block(_table(
        ("Preset", "P1 recall", "P2 recall", "P2 save"),
        (
            (labels[key], _hex(app.recall("p1", key)), _hex(app.recall("p2", key)),
             "Unavailable" if key == "preset_flat" else _hex(app.save(key)))
            for key in app.PRESETS
        ),
    ))


def accessories() -> str:
    return _block(
        _table(("Control", "P1", "P2 (from idle)"), (
            (label, _hex(codec.massage_step("p1", control)), _hex(codec.massage_step("p2", control)))
            for control, label in (
                ("timer", "Cycle massage timer"), ("mode", "Cycle massage mode"),
                ("head", "Cycle head intensity"), ("foot", "Cycle foot intensity"),
            )
        )),
        _table(("Light action", "Frame"), (
            ("P1 toggle", _hex(codec.light("p1", True))),
            ("P2 power on with normal mode and sample channels",
             _hex(codec.light("p2", True, 0, bytes.fromhex("28 10 20 ff")))),
            ("P2 power off with RGB mode and sample channels",
             _hex(codec.light("p2", False, 2, bytes.fromhex("3c 50 80 c4")))),
        )),
    )


def settings() -> str:
    now = datetime(2026, 12, 1, 19, 23, 42, tzinfo=timezone(timedelta(hours=1)))
    alarm = {"hour": 6, "minute": 45, "days": 0xFF, "mode": app.WAKE_MODES["memory_1"], "soft": 1}
    return _block(
        _table(("Command", "P1", "P2"), (
            ("Clock synchronization (example)", _hex(codec.clock("p1", now)), _hex(codec.clock("p2", now))),
            ("Set daily wake-up to memory 1 at 06:45",
             _hex(codec.alarm("p1", enabled=True, **alarm)), _hex(codec.alarm("p2", enabled=True, **alarm))),
            ("Disable alarm", _hex(codec.alarm("p1", enabled=False, **alarm)),
             _hex(codec.alarm("p2", enabled=False, **alarm))),
            *((f"Query {key}", _hex(codec.QUERIES["p1"][key]) if key in codec.QUERIES["p1"] else "Unavailable",
               _hex(frame)) for key, frame in codec.QUERIES["p2"].items()),
            ("Startup capability page 1", "Unavailable", _hex(codec.mfp_query(1))),
        )),
        _table(("Wake action", "Code"), ((action.replace("_", " "), f"`{code:02x}`")
                                         for action, code in app.WAKE_MODES.items())),
    )


def timing() -> str:
    return _block(_table(
        ("Event", "Timing in ms", "P1 STOP", "P2 STOP"),
        (
            ("Held motion refresh", f"0, then every {app.REFRESH_MS}", "", ""),
            ("Motor release or STOP", f"0 and +{app.STOP_REPEAT_MS}", _hex(app.stop("p1")), _hex(app.stop("p2"))),
            ("Clock synchronization on connection", f"+{app.CLOCK_DELAY_MS}", "", ""),
            ("Massage readback", f"+{app.MASSAGE_QUERY_DELAY_MS}", "", ""),
            ("Alarm readback after setting or disabling", f"+{app.ALARM_QUERY_DELAY_MS}", "", ""),
        ),
    ))


BLOCKS: list[Block] = [
    (GUIDE, f"dauphin-{name}", fn)
    for name, fn in (("layouts", layouts), ("motion", motion), ("presets", presets),
                     ("accessories", accessories), ("settings", settings), ("timing", timing))
]
