"""Generated block of the LACLOUD Pharaoh profile in the Keeson guide."""

from datetime import datetime

from custom_components.adjustable_bed.profiles import lacloud_pharaoh as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/keeson.md"


def _key(word: int) -> str:
    return _hex(app.key(word))


def commands() -> str:
    return _block(
        _table(
            ("Control", "Frame"),
            (
                *(
                    (f"{motor.capitalize()} up / down", " / ".join(map(_key, words)))
                    for motor, words in app.MOTORS.items()
                ),
                ("Release / STOP", _hex(app.STOP)),
                ("Flat", _key(app.FLAT)),
                ("Zero G", _key(app.ZERO_G)),
                *((label, _key(word)) for label, word, _ in app.COMFORT.values()),
                *(
                    (f"Memory {name}", _key(app.MEMORY[slot]))
                    for slot, name in ((1, "A"), (2, "B"))
                ),
                ("Clock, 23 December 2026 13:41:30", _hex(app.clock(datetime(2026, 12, 23, 13, 41, 30)))),
                ("Read the alarm", _hex(app.ALARM_QUERY)),
                ("Alarm 07:30, memory A", _hex(app.alarm(7, 30, "memory_1"))),
                ("Alarm 22:05, memory B", _hex(app.alarm(22, 5, "memory_2"))),
                ("Alarm off", _hex(app.ALARM_OFF)),
                ("Answer to a clock or alarm report", _hex(app.END_REPORT)),
            ),
        ),
        _table(
            ("Timing", "Value"),
            (
                ("Refresh of a held motor", f"{app.REFRESH_MS} ms"),
                ("Release after a motor", "1 write"),
                *(
                    (f"{label} key", f"{writes} writes, {app.COMFORT_REPEAT_MS} ms apart")
                    for label, _, writes in app.COMFORT.values() if writes > 1
                ),
                ("Any other position key", "1 write, no release"),
            ),
        ),
    )


BLOCKS: tuple[Block, ...] = ((GUIDE, "keeson-lacloud-pharaoh", commands),)
