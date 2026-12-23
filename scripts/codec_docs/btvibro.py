"""The BTvibro massage apps: what each shows, where it writes and every line it sends."""

from datetime import datetime

from custom_components.adjustable_bed.codec import btvibro as wire
from custom_components.adjustable_bed.const import BED_TYPE_BTVIBRO
from custom_components.adjustable_bed.profiles import btvibro as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/btvibro.md"
_EXAMPLE = datetime(2026, 12, 23, 8, 5)
_COLUMNS = (
    ("Base", "movement"),
    ("Quantum energy", "quantum"),
    ("Light", "light"),
    ("8D sound", "sound"),
    ("Heating", "heat"),
)


def _line(data: bytes) -> str:
    return f"`{data.decode('ascii').removesuffix(chr(13) + chr(10))}`"


def profiles() -> str:
    return _block(
        _table(
            ("App", "Saved choice", *(title for title, _ in _COLUMNS)),
            (
                (
                    item.label,
                    f"`{BED_TYPE_BTVIBRO}` / `{key}`",
                    *("Yes" if getattr(item, field) else "–" for _, field in _COLUMNS),
                )
                for key, item in app.APPS.items()
            ),
        )
    )


def transport() -> str:
    def names(item: app.App) -> str:
        return ", ".join(f"`{name.replace(' ', '␠')}`" for name in item.names)

    fixed = f"`{wire.WRITE[4:8].upper()}` in `{wire.SERVICE[4:8].upper()}`"
    first = "First that takes writes without response"
    return _block(
        _table(
            ("App", "Write characteristic", "Names that end its scan (␠ is a space)"),
            (
                (item.label, fixed if item.fixed_writer else first, names(item))
                for item in app.APPS.values()
            ),
        )
    )


def commands() -> str:
    key, send = wire.Setting, wire.setting

    def switch(setting: wire.Setting) -> str:
        return f"{_line(send(setting, 1))} on, {_line(send(setting, 0))} off"

    def span(setting: wire.Setting, low: int, high: int) -> str:
        return f"{_line(send(setting, low))} to {_line(send(setting, high))}"

    def choices(setting: wire.Setting, names: tuple[str, ...]) -> str:
        return ", ".join(
            f"{_line(send(setting, i))} {name.replace('_', ' ')}" for i, name in enumerate(names)
        )

    minutes = app.MASSAGE_MINUTES
    heat = app.HEAT_MINUTES
    return _block(
        _table(
            ("Control", "Line"),
            (
                ("Massage", switch(key.MASSAGE)),
                ("Automatic massage", switch(key.AUTOMATIC)),
                ("Turbo massage", switch(key.TURBO)),
                ("Sleep mode", switch(key.SLEEP)),
                ("Massage intensity", span(key.INTENSITY, 1, app.LEVELS)),
                ("Massage dynamic", span(key.DYNAMIC, 1, app.LEVELS)),
                ("Massage program", span(key.PROGRAM, 1, app.PROGRAMS)),
                (
                    "Massage timer, minutes",
                    f"{span(key.MASSAGE_MINUTES, minutes[0], minutes[-1])}, in steps of 5",
                ),
                (
                    "Massage of each side, right then left",
                    f"{_line(wire.sides(left=False, right=True))} right only, "
                    f"{_line(wire.sides(left=True, right=False))} left only",
                ),
                (
                    "Vibration motors 4 to 1",
                    f"{_line(wire.motors(upper=True, lower=False))} upper body only, "
                    f"{_line(wire.motors(upper=False, lower=True))} legs only",
                ),
                ("Quantum energy", choices(key.QUANTUM, app.QUANTUM)),
                ("Light", choices(key.LIGHT, app.LIGHTS)),
                ("8D sound", switch(key.SOUND)),
                (
                    "Heating timer, minutes",
                    f"{span(key.HEAT_MINUTES, heat[0], heat[-1])}, in steps of 5, "
                    f"{_line(send(key.HEAT_MINUTES, 0))} off",
                ),
                ("Heating side", choices(key.HEAT_SIDE, app.HEAT_SIDES)),
                *(
                    (
                        f"Move {motor.replace('back_legs', 'back and legs')}",
                        ", ".join(
                            f"{_line(wire.move(**app.CONTROLS[f'{motor}_{way}']))} {way}"
                            for way in ("up", "down")
                        ),
                    )
                    for motor in app.MOVES
                ),
                ("Stop moving", _line(wire.STOP)),
                ("Clock, 08:05 on 23 December 2026", _line(wire.clock(_EXAMPLE))),
                (
                    "Alarm on, 07:30 Monday to Friday",
                    _line(wire.alarm(enabled=True, hour=7, minute=30, weekdays=range(5))),
                ),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, f"btvibro-{fn.__name__}", fn) for fn in (profiles, transport, commands)
]
