"""GhostBed Massage Topper tables from its codec and app profile."""

from datetime import UTC, datetime

from custom_components.adjustable_bed.codec import ghostbed_topper as wire
from custom_components.adjustable_bed.codec.ghostbed_topper import Key
from custom_components.adjustable_bed.const import BED_TYPE_GHOSTBED_TOPPER
from custom_components.adjustable_bed.profiles import ghostbed_topper as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/ghostbed-topper.md"
_LABELS = {
    "sleep": "Sleep",
    "stretch": "Stretch",
    "wave": "Wave",
    "shoulder_back": "Shoulder and back",
    "thigh_lumbar": "Thigh and lumbar",
    "legs": "Legs",
    "meditate": "Meditate",
}


def _hex(frame: bytes) -> str:
    return f"`{frame.hex(' ')}`"


def profile() -> str:
    return _block(
        _table(
            ("Profile", "Bed type", "Bluetooth name contains"),
            (("GhostBed Massage Topper", f"`{BED_TYPE_GHOSTBED_TOPPER}`", f"`{app.NAME}`"),),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{wire.SERVICE}`"),
                ("Write", f"`{wire.WRITE}`"),
                ("Notify", f"`{wire.NOTIFY}`"),
            ),
        )
    )


def commands() -> str:
    mode = app.PROGRAMS["shoulder_back"][1]
    rows = [
        ("Read status", wire.STATUS, "Answered with every setting and the temperature"),
        ("Power off", wire.key(Key.OFF), "Also ends the program; sent by Stop all"),
        ("Power on", wire.key(Key.ON), ""),
        ("Pause or resume", wire.key(Key.PAUSE), "Toggles"),
        ("Vibration", wire.key(Key.VIBRATION), "Next level"),
        ("Heating", wire.key(Key.HEATING), "Toggles"),
        *(
            (f"Program: {_LABELS[name]}", wire.key(key), f"Status mode {number}")
            for name, (key, number) in app.PROGRAMS.items()
        ),
        ("Timer", wire.key(Key.TIMER), "Next duration; needs a program"),
        ("Intensity", wire.key(Key.INTENSITY), "Next level; needs a program"),
        (
            "Start program",
            wire.start(2, True, mode, 3, app.timer_value(20)),
            "Example: Shoulder and back, vibration 2, heating on, intensity 3, 20 minutes",
        ),
        (
            "Set clock",
            wire.clock(datetime(2026, 12, 23, 14, 5, 9, tzinfo=UTC)),
            "Example: 23 December 2026, 14:05:09 UTC",
        ),
    ]
    return _block(
        _table(
            ("Action", "Bytes", "Effect"),
            ((name, _hex(frame), effect) for name, frame, effect in rows),
        )
    )


def timing() -> str:
    return _block(
        _table(
            ("Step", "Seconds"),
            (
                (name, f"{value:g}")
                for name, value in (
                    ("Connection attempt", app.CONNECT_TIMEOUT),
                    ("Between two writes", app.WRITE_GAP),
                    ("Status refresh while connected", app.POLL_SECONDS),
                    ("Wait for one status reply", app.REPLY_SECONDS),
                )
            ),
        ),
        "",
        f"A reply is asked for up to {app.REPLY_ATTEMPTS} times. A change takes at most "
        f"{app.presses(len(app.VIBRATION))} presses for the vibration and "
        f"{app.presses(len(app.INTENSITY))} for the intensity or the timer.",
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "ghostbed-topper-profile", profile),
    (GUIDE, "ghostbed-topper-transport", transport),
    (GUIDE, "ghostbed-topper-commands", commands),
    (GUIDE, "ghostbed-topper-timing", timing),
)
