"""SleepMor and Longlife: the shared remote table, rendered from the profile data."""

from datetime import datetime, timedelta, timezone

from custom_components.adjustable_bed.beds.rmcontrol import protocol as p
from custom_components.adjustable_bed.beds.rmcontrol.apps import control_name
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.const import BED_TYPE_LONGLIFE, BED_TYPE_SLEEPMOR
from custom_components.adjustable_bed.profiles import richmat_remote_apps as app
from custom_components.adjustable_bed.profiles.richmat_remote_catalog import (
    CONTROLS,
    HOLD,
    ONCE,
    TAP,
)
from scripts.codec_docs._common import _block, _hex, _table

GUIDE = "docs/beds/richmat.md"
_GESTURES = {HOLD: "held", TAP: "tap", ONCE: "sent once"}
_LIGHTS = {
    "": "no light page",
    "wheel": "any color, on for up to 15 minutes or always, off",
    "timer": "on for up to 15 minutes or always, off; no color",
    "eight": "eight colors, on for 5, 10 or 15 minutes or always",
    "long": "eight colors, on for 30 minutes, 1, 4 or 8 hours or always",
}
_ALL = app.products(BED_TYPE_LONGLIFE)


def _codes(codes: object) -> str:
    return ", ".join(f"`{code}`" for code in codes) or "none"  # ty: ignore[not-iterable]


def capabilities() -> str:
    def having(test) -> str:
        return _codes(code for code, remote in _ALL.items() if test(remote))

    sleepmor = app.APPS[BED_TYPE_SLEEPMOR]
    return _block(
        _table(
            ("What", "Products"),
            (
                ("Offered by Longlife", str(len(_ALL))),
                ("Offered by SleepMor", str(len(app.products(BED_TYPE_SLEEPMOR)))),
                ("Longlife only", _codes(sorted(sleepmor.without))),
                ("Alarms in Longlife, none in SleepMor", _codes(sorted(sleepmor.without_alarms))),
                ("Left and right", having(lambda remote: remote.sides == 2)),
                ("Left, right and both", having(lambda remote: remote.sides == 3)),
                ("Up to seven weekly alarms", having(lambda remote: remote.repeat_alarm)),
                (
                    "One countdown alarm",
                    having(lambda remote: remote.alarms and not remote.repeat_alarm),
                ),
                ("Alarms without the bed's reply", _codes(sorted(app.ALARM_WITHOUT_REPLY & _ALL.keys()))),
                ("Sleep sensor name query", having(lambda remote: remote.sleep_sensor)),
                *(
                    (f"Light page: {text}", having(lambda remote, kind=kind: remote.light == kind))
                    for kind, text in _LIGHTS.items() if kind != "wheel"
                ),
                (f"Light page: {_LIGHTS['wheel']}", "all others"),
                ("C8 pairing in Longlife", _codes(sorted(app.APPS[BED_TYPE_LONGLIFE].hardware_pairing))),
                ("C8 pairing in SleepMor", _codes(sorted(sleepmor.hardware_pairing))),
                ("Chair or recliner", _codes(sorted(app.SEATS))),
                ("Basketball stand", _codes(sorted(app.STANDS))),
            ),
        )
    )


def controls() -> str:
    users: dict[int, list[str]] = {}
    for code, remote in _ALL.items():
        for index in remote.controls:
            if isinstance(index, int):
                users.setdefault(index, []).append(code)

    def used_by(index: int) -> str:
        codes = users[index]
        return _codes(codes) if len(codes) <= 6 else f"{len(codes)} products"

    def frames(code: int, nordic: int | None) -> tuple[str, str]:
        bare = code if nordic is None else nordic
        return _hex(codec.function(code)), _hex(codec.function(bare, single=True))

    def rows():
        for index, control in enumerate(CONTROLS):
            if index not in users:
                continue
            name = control_name(control.item)
            yield (name, _GESTURES[control.gesture], *frames(control.code, control.nordic), used_by(index))
            if control.save:
                yield (
                    f"Save {name}", _GESTURES[control.save_gesture],
                    *frames(control.save, control.nordic_save), used_by(index),
                )

    return _block(
        _table(("Button", "Gesture", "Framed (left)", "Nordic", "Products"), sorted(set(rows())))
    )


def settings() -> str:
    build = codec.record_20_len
    when = datetime(2026, 12, 22, 21, 30, 45, tzinfo=timezone(timedelta(hours=1)))
    zone, calendar = p.build_alarm_time_sync(when, build=build)
    minutes, key = p.build_single_alarm(300, 0x46)
    special = p.RepeatAlarm(1, 7, 30, app.SPECIAL_ALARM_CODE, 0x81, bytes((1, 0, 0, 2)))
    rows = {
        "Greeting": codec.function(0, action="deviceFunctionItemExitLimit"),
        "Time zone, 2026-12-22 21:30:45 at UTC+1": zone,
        "Calendar, the same moment": calendar,
        "Sleep sensor name": p.query_sleep_advertisement(build=build),
        "Clock support": codec.function(1, action="deviceFunctionItemCheckClock"),
        "Light support": codec.function(1, action="deviceFunctionItemCheckLight"),
        "Read the weekly alarms": p.query_repeat_alarms(build=build),
        "Weekly alarm 1, 07:30, anti-snore, Monday to Friday": p.build_repeat_alarm(
            p.RepeatAlarm(1, 7, 30, 0x46, 0xF9), build=build
        ),
        "The same alarm turned off": p.build_repeat_alarm(
            p.RepeatAlarm(1, 7, 30, 0x46, 0xF8), build=build
        ),
        "QKRN special alarm: position on, vibration off, light off, sound 2": p.build_repeat_alarm(
            special, build=build
        ),
        "Delete weekly alarm 3": p.delete_repeat_alarm(3, build=build),
        "Countdown alarm in 300 minutes, first frame": minutes,
        "Countdown alarm, second frame with its key": key,
        "Light color red": p.build_light_color((255, 0, 0)),
        "Light on for 5 minutes": p.build_light_timer(300),
        "Light always on": p.build_light_timer(0),
        "Light off": codec.function(0x75),
        "Read anti-snore switch": p.query_anti_snore_switch(build=build),
        "Read anti-snore settings": p.query_anti_snore_config(build=build),
        "Anti-snore on": p.build_anti_snore_switch(True, build=build),
        "Anti-snore, 10 interventions": p.build_anti_snore_config("count", 10, build=build),
        "Anti-snore, 15 minutes until flat": p.build_anti_snore_config("time", 15, build=build),
    }
    return _block(_table(("Setting", "Write"), ((name, _hex(frame)) for name, frame in rows.items())))


BLOCKS = [
    (GUIDE, "richmat-remote-apps-capabilities", capabilities),
    (GUIDE, "richmat-remote-apps-settings", settings),
    (GUIDE, "richmat-remote-apps-controls", controls),
]
