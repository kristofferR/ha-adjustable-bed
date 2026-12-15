"""Sleeptone's two S5000 transports, control frames and schedules."""

from datetime import datetime

from custom_components.adjustable_bed.profiles import sleeptone as app
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    rows = [
        (f"`{key}`", _hex(app.control("box15", key)), _hex(app.control("box24", key)))
        for key in app.KEYS
    ]
    example = datetime(2026, 12, 15, 6, 45, 30)
    rows.extend(
        (
            ("Read alarm", _hex(app.ALARM_QUERIES["box15"]), _hex(app.ALARM_QUERIES["box24"])),
            ("Read massage", "Unavailable", _hex(app.MASSAGE_QUERY)),
            (
                "Clock at 2026-12-15 06:45:30",
                _hex(app.clock("box15", example)),
                _hex(app.clock("box24", example)),
            ),
        )
    )
    for wake in (*app.WAKE, "off"):
        enable = wake != "off"
        rows.append(
            (
                f"Alarm at 06:45, `{wake}`" if enable else "Disable alarm",
                _hex(app.alarm("box15", enable, 6, 45, wake)),
                _hex(app.alarm("box24", enable, 6, 45, wake)),
            )
        )
    tick = app.TICK_MS
    return _block(
        _table(
            (
                "Route",
                "Write service",
                "Write with response",
                "Status service",
                "Notify or indicate",
            ),
            (
                (
                    name.upper(),
                    f"`{pair.write_service}`",
                    f"`{pair.write}`",
                    f"`{pair.notify_service}`",
                    f"`{pair.notify}`",
                )
                for name, pair in app.TRANSPORTS.items()
            ),
        ),
        _table(("Control", "BOX15", "BOX24"), rows),
        _table(
            ("Action", "Schedule"),
            (
                ("Motor or massage", f"First at {tick} ms, then every {tick} ms"),
                ("Preset or light", f"Immediate, then every {tick} ms"),
                ("Preset, light or massage tap", f"Hold for {app.SHORT_HOLD_MS} ms"),
                ("Release or cancellation", f"One STOP after {tick} ms"),
                ("BOX24 massage release", f"Query after STOP and again {tick} ms later"),
                ("Set local clock or alarm", f"One write after {tick} ms"),
                (
                    "BOX24 alarm change",
                    f"Query at {app.ALARM_REFRESH_MS} and {app.ALARM_REFRESH_MS + tick} ms from the change",
                ),
                ("Refresh button", f"Immediate query, then two queued copies at {tick} ms"),
            ),
        ),
    )
