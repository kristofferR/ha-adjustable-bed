"""ZLEEP AI, SLEEPONE AI and SE SLEEP products, messages and properties."""

import json
from collections.abc import Callable, Iterable
from pathlib import Path

from custom_components.adjustable_bed.beds.zleep import state
from custom_components.adjustable_bed.codec import zleep as wire
from custom_components.adjustable_bed.codec import zleep_sleep as sleep_wire
from custom_components.adjustable_bed.profiles import zleep as app
from scripts.codec_docs._common import Block, _block, _table

GUIDE = "docs/beds/zleep.md"
STRINGS = Path("custom_components/adjustable_bed/strings.json")
type _Row = tuple[str, str, str]


def _path(target: wire.Property) -> str:
    return f"{target.siid}/{target.piid}"


def _message(data: bytes) -> str:
    return f"`{data.decode().rstrip()}`"


def _properties(rows: Iterable[_Row]) -> list[str]:
    return _table(("Property", "siid/piid", "Values"), rows)


def _clock(clock: app.Clock) -> list[_Row]:
    return [
        ("Clock offset", _path(clock.offset), "Whole hours times 10"),
        ("Clock time", _path(clock.time), "Unix seconds"),
    ]


def _alarms(profile: app.Profile) -> list[_Row]:
    rows = []
    for side in profile.sides or (None,):
        paths = [target for (s, _), target in profile.alarms.items() if s == side]
        name = "Alarms 1 to 5" if side is None else f"{side.capitalize()} alarms 1 to 5"
        rows.append((name, f"{_path(paths[0])} to {_path(paths[-1])}", "Five bytes in hex"))
    return rows


def profiles() -> str:
    return _block(
        _table(
            ("Product", "Saved choice", "Program number", "Layout"),
            (
                (
                    profile.label,
                    f"`{profile.key}`",
                    ", ".join(f"`{number}`" for number in profile.programs),
                    {
                        app.Family.BED: "Motor bed",
                        app.Family.PILLOW: "Pillow, three air bags",
                    }.get(
                        profile.family,
                        f"Mattress, {' and '.join(profile.sides)} side, {len(profile.zones)} zones",
                    ),
                )
                for profile in app.PROFILES.values()
            ),
        )
    )


def transports() -> str:
    return _block(
        _table(
            ("Service", "Write and notify"),
            ((f"`{service}`", f"`{char}`") for service, char in wire.ROLES.items()),
        ),
        _table(
            ("Timing", "Value"),
            (
                ("Before the handshake", f"{app.NOTIFY_SETTLE_S:g} s after subscribing"),
                ("Between messages", f"{app.WRITE_GAP_S:g} s"),
                ("Between clock messages", f"{app.CLOCK_GAP_S:g} s"),
                ("Wait for a reply", f"{app.REPLY_TIMEOUT_S:g} s"),
            ),
        ),
    )


def apps() -> str:
    def presets(source: app.App, later: bool) -> str:
        found = sorted(
            (value, name) for name, value in source.presets.items()
            if (name in source.later_presets) is later
        )
        return ", ".join(f"{value} {name}" for value, name in found) or "–"

    def row(name: str, fn: Callable[[app.App], str]) -> tuple[str, ...]:
        return (name, *(fn(source) for source in app.APPS.values()))

    return _block(
        _table(
            ("", *(source.name for source in app.APPS.values())),
            (
                row("Handshake", lambda a: "Opened by the app" if a.handshake else "Only answered"),
                row("Bed presets", lambda a: presets(a, False)),
                row(
                    f"Bed presets from firmware revision {app.LATER_PRESETS_REVISION}",
                    lambda a: presets(a, True),
                ),
                row(
                    "Night light",
                    lambda a: "On, off and duration" if a.switches_light else "Duration",
                ),
                row("Pillow alarm action", lambda a: ", or ".join(map(str, a.pillow_wakes))),
                row(
                    "Stop",
                    lambda a: "At once" if a.stops_at_once
                    else f"{app.WRITE_GAP_S:g} s after the last message",
                ),
                row(
                    "Reads",
                    lambda a: "One at a time, each answered first" if a.one_at_a_time
                    else f"{app.WRITE_GAP_S:g} s apart",
                ),
                row(
                    "Time",
                    lambda a: f"Offset and time twice, in {a.clock_passes} passes {a.poll_s:g} s apart"
                    if a.clock_passes else f"Read back, up to {a.clock_tries} tries",
                ),
                row(
                    "Live readings",
                    lambda a: f"Every {a.poll_s:g} s" if a.stale_s is None
                    else f"Reported; every {a.poll_s:g} s levels older than {a.stale_s:g} s and a "
                    "sleep monitor that is not working",
                ),
            ),
        )
    )


def messages() -> str:
    return _block(
        _table(
            ("Message", "Bytes before `0D 0A`"),
            (
                ("Write a property", _message(wire.control(app.MOVE["back"], app.UP))),
                ("Read properties", _message(wire.query(app.PROFILES["a6"].gates))),
                ("Run an action", _message(wire.action(app.MATTRESS_SAVE_SERVICE, 1))),
            ),
        )
    )


def bed() -> str:
    profile = app.PROFILES["k1"]
    moves = f"{app.UP} up, {app.DOWN} down, {app.STOP} stop"
    return _block(
        _properties([
            *((f"Move {axis}", _path(target), moves) for axis, target in app.MOVE.items()),
            *(
                (f"Position {axis}", _path(field.target), f"0 to {field.high}")
                for axis, field in app.POSITION.items()
            ),
            ("Preset", _path(app.PRESET.target), "[By app](#differences-between-the-apps)"),
            *(
                (f"Save memory {slot}", _path(target), "1")
                for slot, target in enumerate(app.MEMORY_SAVE, 1)
            ),
            *(
                row
                for zone, massage in app.MASSAGE.items()
                for row in (
                    (f"Massage {zone}", _path(massage.on.target), "true, false"),
                    (f"Massage {zone} minutes", _path(massage.minutes.target), "1 to 30"),
                    (f"Massage {zone} frequency", _path(massage.frequency.target), "0 to 3"),
                    (f"Massage {zone} intensity", _path(massage.intensity.target), "30 to 85"),
                )
            ),
            ("Night light (not ZLEEP AI)", _path(app.LIGHT_ON.target), "true, false"),
            ("Night light minutes", _path(app.LIGHT_MINUTES.target), f"0 to {app.LIGHT_MINUTES.high}"),
            ("Has a lumbar motor", _path(app.LUMBAR_FITTED.target), "Read only"),
            ("Has massage", _path(app.MASSAGE_FITTED.target), "Read only"),
            *_alarms(profile),
            *_clock(profile.clock),
        ])
    )


def mattress() -> str:
    rows: list[_Row] = []
    for side, parts in app.MATTRESS.items():
        name = side.capitalize()
        low, high = app.FIRMNESS
        rows += [
            (f"{name} {zone} firmness", _path(field.target), f"{low} to {high}")
            for zone, field in zip(app.ZONES, parts.target, strict=True)
        ]
        rows += [
            (f"{name} mode", _path(parts.mode.target), "0 manual, 1 AI, 2 yoga, 3 traction"),
            (f"{name} yoga", _path(parts.yoga.target),
             ", ".join(f"{i} {n}" for i, n in enumerate(app.YOGA_MODES))),
            (f"{name} traction", _path(parts.traction.target),
             ", ".join(f"{i} {n}" for i, n in enumerate(app.ZONES))),
            (f"{name} snore intervention", _path(parts.snore.target), "true, false"),
            (f"{name} leg temperature", _path(parts.temperature.target), "°C, read only"),
            (f"{name} leg heating", _path(parts.heat.target), "0 off, 1 to 50 °C"),
            (f"{name} save levels", f"{app.MATTRESS_SAVE_SERVICE}, action {parts.save_action}", "–"),
        ]
    profile = app.PROFILES["a12"]
    assert profile.large_adjustments is not None
    return _block(
        _properties([
            *rows,
            ("Large adjustments", _path(profile.large_adjustments.target), "true, false"),
            *(
                (f"Automatic adjustment {name.replace('_', ' ')} (not ZLEEP AI)", _path(field.target), "0 to 100")
                for name, field in profile.tuning.items()
            ),
            *_alarms(profile),
            *_clock(profile.clock),
        ])
    )


def pillow() -> str:
    profile = app.PROFILES["p1"]
    assert profile.large_adjustments is not None
    low, high = app.BAG_RANGE
    return _block(
        _properties([
            *(
                (f"{bag.capitalize()} bag height", _path(field.target), f"{low} to {high}")
                for bag, field in app.BAG_TARGET.items()
            ),
            ("Mode", _path(app.PILLOW_MODE.target),
             ", ".join(f"{i} {n}" for i, n in enumerate(app.PILLOW_MODES))),
            ("Snore intervention", _path(app.PILLOW_SNORE.target), "true, false"),
            ("LED brightness", _path(app.LED.target), "0 to 100"),
            ("Save heights", f"{app.PILLOW_SAVE_SERVICE}, action 1", "–"),
            ("Large adjustments", _path(profile.large_adjustments.target), "true, false"),
            *(
                (f"Automatic adjustment {name.replace('_', ' ')} (not ZLEEP AI)", _path(field.target), "0 to 100")
                for name, field in profile.tuning.items()
            ),
            *_alarms(profile),
            *_clock(profile.clock),
        ])
    )


def sleep() -> str:
    names = ("Sleep monitor", "In bed", "Heart rate", "Breathing rate", "Time in bed",
             "Body movements", "Snore count")
    values = ("1 working", "true, false", "Per minute", "Per minute", "Seconds", "Count", "Count")
    columns = [
        app.PROFILES["a12"].sleep["left"], app.PROFILES["a12"].sleep["right"],
        app.PROFILES["p1"].sleep[None],
    ]
    return _block(
        _table(
            ("Reading", "Mattress left", "Mattress right", "Pillow", "Values"),
            (
                (name, *(_path(column.refreshed[i]) for column in columns), values[i])
                for i, name in enumerate(names)
            ),
        )
    )


def nights() -> str:
    names = json.loads(STRINGS.read_text())["entity"]["sensor"]
    percents = {"percent": "%", "per_hour": "per hour", "pnn50": "PNN50, %"}

    def name(figure: state.Figure) -> str:
        return names["sleep_score" if figure.kind == "score" else figure.kind]["name"]

    return _block(
        _table(
            ("Sensor", "Report key", "Attributes", "Enabled"),
            (
                (
                    name(figure), f"`{figure.source}`",
                    ", ".join(
                        f"{percents.get(label, label)} (`{source}`)"
                        for label, source in figure.beside.items()
                    ) or "–",
                    "Yes" if figure.enabled else "No",
                )
                for figure in state.NIGHT
            ),
        )
    )


def report_requests() -> str:
    def text(*args: int, **kwargs: int) -> str:
        return f"`{sleep_wire.Request(ask, *args, **kwargs).encode()}`"

    rows = []
    for ask, what in (
        (sleep_wire.Ask.COUNT, "How many reports a side has"),
        (sleep_wire.Ask.SIZE, "How long report 2 is"),
    ):
        rows.append((what, text(0) if ask is sleep_wire.Ask.COUNT else text(0, 2)))
    ask = sleep_wire.Ask.DATA
    rows += [
        ("Its first part", text(0, 2, 0)),
        ("Its first part, SLEEPONE AI and SE SLEEP", text(0, 2, 0, size=5200)),
        ("The part after 400 characters", text(0, 2, 400)),
    ]
    return _block(_table(("Request", "Value"), rows))


BLOCKS: list[Block] = [
    (GUIDE, f"zleep-{fn.__name__}", fn)
    for fn in (profiles, apps, transports, messages, bed, mattress, pillow, sleep, nights, report_requests)
]
