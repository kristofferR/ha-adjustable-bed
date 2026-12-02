"""Movita command and layout tables from the shipped profile."""

from datetime import datetime

from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.profiles import movita as app
from custom_components.adjustable_bed.profiles.keeson import KeesonCommands as K
from custom_components.adjustable_bed.profiles.keeson import encode
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    actions = {
        **app.PRESETS,
        "Memory 1 (4 motors)": app.MEMORY,
        "Reset presets": app.RESET,
        "Toggle light": app.LIGHT,
        "Toggle massage": app.MASSAGE_TOGGLE,
        **{f"Massage intensity {level}": word for level, word in app.MASSAGE_INTENSITIES.items()},
        "STOP": codec.RELEASE,
    }
    return _block(
        _table(
            ("Control", "Raise", "Lower"),
            (
                (axis, _hex(encode(app.PROFILE, up)), _hex(encode(app.PROFILE, down)))
                for axis, (up, down) in app.MOTORS.items()
            ),
        ),
        _table(
            ("Action", "Frame"),
            [
                (action.replace("_", " ").capitalize(), _hex(encode(app.PROFILE, word)))
                for action, word in actions.items()
            ]
            + [
                (
                    f"Massage timer {minutes} min",
                    _hex(app.massage_option(K.MASSAGE_TIMER_STEP, byte)),
                )
                for minutes, byte in app.MASSAGE_TIMERS.items()
            ]
            + [
                (f"Massage mode {mode}", _hex(app.massage_option(K.MASSAGE_WAVE_STEP, byte)))
                for mode, byte in app.MASSAGE_MODES.items()
            ]
            + [
                ("Query massage status", _hex(app.MASSAGE_QUERY)),
                ("Query alarm", _hex(codec.MOVITA_ALARM_QUERY)),
                (
                    "Set alarm (06:30 weekdays, Zero G)",
                    _hex(
                        codec.MovitaAlarm(
                            6,
                            30,
                            app.alarm_days(datetime(2026, 12, 1, 7), 6, 30, (0, 1, 2, 3, 4)),
                            app.WAKE_ACTIONS["zero_g"],
                        ).encode()
                    ),
                ),
                (
                    "Disable alarm (22:05, anti-snore)",
                    _hex(codec.MovitaAlarm(22, 5, 0, app.WAKE_ACTIONS["anti_snore"]).encode()),
                ),
                (
                    "Sync clock (2026-12-01 07:08:09)",
                    _hex(codec.clock(datetime(2026, 12, 1, 7, 8, 9))),
                ),
            ],
        ),
    )


BLOCKS = [("docs/beds/keeson.md", "keeson-movita", render)]
