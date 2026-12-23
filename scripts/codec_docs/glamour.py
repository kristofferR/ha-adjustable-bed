"""Smart Bed, MLS Sleep and 瑞梦思Sleep receiver and command references."""

from datetime import datetime

from custom_components.adjustable_bed.codec import glamour as wire
from custom_components.adjustable_bed.profiles import glamour as app
from custom_components.adjustable_bed.profiles import heka
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/glamour.md"
_EXAMPLE = datetime(2026, 12, 22, 20, 30, 15)


def receivers() -> str:
    return _block(
        _table(
            ("App", "Bluetooth receiver", "Saved choice", "Modes it sets", "Sets the clock"),
            (
                (
                    item.label,
                    receiver.label,
                    f"`{bed_type}` / `{key}`",
                    " and ".join(app.SIDES[side] for side in receiver.modes) or "–",
                    "Yes" if receiver.first else "No",
                )
                for bed_type, item in app.APPS.items()
                for key, receiver in item.receivers.items()
            ),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("GATT role", "UUID"),
            (("Service", f"`{heka.SERVICE}`"), ("Write and notify", f"`{heka.IO}`")),
        )
    )


def commands() -> str:
    control, short = wire.control, wire.short
    every, two = "All", "MLS Sleep, 瑞梦思Sleep"
    smart, ruimengsi = "Smart Bed", "瑞梦思Sleep"
    rows = [
        *(
            (f"Smart mode {word}, {side}", control(wire.MODE, number, on), every)
            for number, side in enumerate(app.SIDES)
            for word, on in (("on", 1), ("off", 0))
        ),
        *(
            (f"Read mode, {side}", control(wire.MODE_READ, number), every)
            for number, side in enumerate(app.SIDES)
        ),
        *(
            (f"Read firmware, side {side}", short(wire.SIDED_VERSION, side), smart)
            for side in (0, 1)
        ),
        *((f"Read firmware, side {side}", short(wire.VERSION, side), two) for side in (0, 1)),
        ("Set clock (example)", wire.clock(wire.CLOCK, _EXAMPLE), every),
        ("Answer a clock request (example)", wire.clock(wire.CLOCK_REQUEST, _EXAMPLE), every),
        ("Read adjustment range", control(wire.RANGE), every),
        ("Read adjustment speed", control(wire.SPEED), every),
        *(
            (f"Range {name.replace('_', ' ')}", control(wire.RANGE_SET, 0xF1 + i), smart)
            for i, name in enumerate(app.RANGES)
        ),
        *(
            (f"Speed {name.replace('_', ' ')}", control(wire.SPEED_SET, 1 + i), smart)
            for i, name in enumerate(app.SPEEDS)
        ),
        ("Read activation", control(wire.ACTIVATION), two),
        ("Activate", control(wire.ACTIVATION, 1), two),
        ("Withdraw a failed activation", control(wire.ACTIVATION, 2), ruimengsi),
        *(
            (f"Feel {name}", control(wire.FEEL, i), two) for i, name in enumerate(app.FEELS)
        ),
        *(
            (f"Answer push `{head[2]:02X}`", control(head, 1), every)
            for head in sorted(wire.ANSWERED | wire.CHECK_RESULTS)
        ),
    ]
    return _block(_table(("Action", "Write", "App"), ((a, _hex(b), c) for a, b, c in rows)))


def check() -> str:
    control = wire.control
    every, full = "All", "MLS Sleep, 瑞梦思Sleep"
    start = f"First part, {app.CHECK_START} s in all"
    airflow, noise, pumps = (f"Up to {seconds} s" for seconds in app.CHECK_LIMITS)
    rows = (
        ("Start", control(wire.CHECK, 1), every, start),
        ("Is the bed empty", control(wire.OCCUPANCY), every, start),
        ("Calibrate sensors, until it succeeds", wire.short(wire.SENSORS), every, start),
        ("Temperature", control(wire.TEMPERATURE), every, start),
        ("Mode of the checked side (left shown)", control(wire.MODE_READ, 0), every, start),
        ("Connection between the sides", control(wire.SIDE_LINK), every, start),
        ("Blockage and sensor history", control(wire.SENSOR_HISTORY), full, start),
        ("Inflate and deflate history", control(wire.AIRFLOW_HISTORY), full, start),
        ("Lock history", control(wire.LOCK_HISTORY), full, start),
        ("Inflate and deflate speed", control(wire.AIRFLOW), every, airflow),
        ("Sensor noise and leaks", control(wire.NOISE), every, noise),
        ("Each air pump", control(wire.PUMPS), every, pumps),
        ("Leave before the end", control(wire.CHECK, 0), full, "On interruption"),
    )
    return _block(
        _table(("Step", "Write", "App", "Time"), ((a, _hex(b), c, d) for a, b, c, d in rows))
    )


BLOCKS: list[Block] = [
    (GUIDE, f"glamour-{fn.__name__}", fn) for fn in (receivers, transport, commands, check)
]
