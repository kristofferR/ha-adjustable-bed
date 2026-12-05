"""Generate the MattressPoint profile reference from production data."""

from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.profiles import mattresspoint as app
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    return _block(
        _table(
            ("Box", "Motor controls", "Presets"),
            ((box, ", ".join(p.axes), ", ".join(app.PRESETS_BY_BOX[box])) for box, p in app.PROFILES.items()),
        ),
        _table(
            ("Action", "Frame"),
            (
                *(
                    (f"{axis} {direction}", _hex(codec.frame40(word)))
                    for axis, words in app.MOTORS.items()
                    for direction, word in zip(("up", "down"), words, strict=True)
                ),
                ("STOP", _hex(app.STOP)),
                ("Light toggle", _hex(app.LIGHT)),
                *((name, _hex(codec.frame40(word))) for name, word in app.PRESETS.items()),
                ("Reset saved positions", _hex(app.RESET)),
                *(
                    (f"Massage {name}", _hex(codec.frame40(word)))
                    for name, word in app.MASSAGE.items()
                ),
                ("Massage query", _hex(app.MASSAGE_QUERY)),
                ("Alarm query", _hex(app.ALARM_QUERY)),
                ("Disable alarm", _hex(app.ALARM_DISABLE)),
            ),
        ),
        _table(("Alarm wake action", "Action byte"), (
            (name, _hex(bytes((code,)))) for name, code in app.ALARM_ACTIONS.items()
        )),
        _table(
            ("Operation", "Timing"),
            (
                ("Held movement", f"Immediate, then every {app.REFRESH_MS} ms until release"),
                ("Release", f"STOP after {app.RELEASE_MS} ms"),
                (
                    "Clock sync",
                    "On connect after 200 ms; manual sync also available; writes at "
                    + str(app.CLOCK_OFFSETS)
                    + " ms",
                ),
                ("Set or disable alarm", "Writes at " + str(app.ALARM_OFFSETS) + " ms, then refresh"),
                ("Alarm query", "Writes at " + str(app.QUERY_OFFSETS) + " ms"),
                ("Save or reset presets", f"Hold for {app.SAVE_MS // 1000} s, then release"),
                ("Light toggle", f"One write, STOP after {app.LIGHT_RELEASE_DELAY_MS + app.RELEASE_MS} ms"),
                ("Massage power and timer", f"One write, repeat every {app.REFRESH_MS} ms while held, then refresh"),
                ("Massage level and mode steps", f"One write, refresh after {app.MASSAGE_REFRESH_MS} ms"),
            ),
        ),
    )
