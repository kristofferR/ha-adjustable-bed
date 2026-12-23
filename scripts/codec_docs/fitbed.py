"""FitBed command, check, profile and record references."""

from datetime import datetime

from custom_components.adjustable_bed.codec import fitbed as wire
from custom_components.adjustable_bed.profiles import fitbed as app
from custom_components.adjustable_bed.profiles import heka
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/fitbed.md"


def _name(key: str) -> str:
    return key.replace("_", " ")


def types() -> str:
    return _block(
        _table(
            ("Mattress", "Saved choice", "Bluetooth name"),
            (
                (
                    label.split(" (")[0],
                    f"`{key}`",
                    " or ".join(f"`{prefix}…`" for prefix, kind in app.PREFIXES.items() if kind == key),
                )
                for key, label in app.TYPES.items()
            ),
        ),
        _table(
            ("GATT role", "UUID"),
            (("Service", f"`{heka.SERVICE}`"), ("Write and notify", f"`{heka.IO}`")),
        ),
    )


def controls() -> str:
    frames = {
        "adaptive": (wire.ADAPTIVE,),
        "custom": (wire.CUSTOM, *app.CUSTOM_SELECT),
        "manual": (wire.MANUAL, *app.MANUAL_SELECT),
        "flat": (wire.FLAT,),
    }
    return _block(
        "Frames below are for the left half or a single mattress. The seventh byte is "
        "00 for left, 01 for right and 02 for both, and the sum changes with it.",
        _table(
            ("Action", "Write"),
            [
                *(
                    (f"Mode {mode}", _hex(wire.sided(frames[mode][0], 0, *frames[mode][1:])))
                    for mode in app.MODES
                ),
                ("Turn on", _hex(wire.sided(wire.POWER, 0, 1))),
                ("Turn off", _hex(wire.sided(wire.POWER, 0))),
                *(
                    (f"Speed {speed}", _hex(wire.sided(wire.SPEED_SET, 0, i)))
                    for i, speed in enumerate(app.SPEEDS)
                ),
                ("Read speed, before each change", _hex(wire.sided(wire.SPEED, 0))),
                ("Deep personalization on", _hex(wire.bare(wire.DEEP, 1))),
                ("Deep personalization off", _hex(wire.bare(wire.DEEP, 0))),
                ("Read mode", _hex(wire.sealed(wire.MODE_STATE))),
                ("Read firmware version", _hex(wire.VERSION_REQUEST)),
                ("Calibrate sensors", _hex(wire.sealed(wire.SENSORS))),
                ("Set clock (example)", _hex(wire.clock(datetime(2026, 12, 22, 21, 5, 59)))),
            ],
        ),
        "Firmness steps send the step byte, then a target: the bed itself in manual mode, "
        "or the chosen sleep position in custom mode.",
        _table(
            ("Step", "Manual", *(_name(posture).capitalize() for posture in app.POSTURES)),
            [
                *(
                    (
                        name,
                        *(
                            _hex(wire.sided(wire.MANUAL, 0, value, code))
                            for code in (app.MANUAL_STEP, 0x03, 0x13, 0x23)
                        ),
                    )
                    for _, name, value, *_ in app.STEPS
                ),
                (
                    "Recommended firmness",
                    *(
                        _hex(wire.sided(wire.MANUAL, 0, app.RECOMMENDED, code))
                        for code in (0x30, 0x00, 0x10, 0x20)
                    ),
                ),
                (
                    "Save sleep position",
                    "–",
                    *(_hex(wire.sided(wire.CUSTOM, 0, 1, i)) for i in range(3)),
                ),
            ],
        ),
    )


def checks() -> str:
    return _block(
        _table(
            ("Check", "Write", "Reply"),
            (
                ("Temperature", _hex(wire.bare(wire.TEMPERATURE)), "`1E 10 13`"),
                ("Sensors", _hex(wire.bare(wire.SENSOR_CHECK)), "`1E 10 10`"),
                (
                    "Empty bed",
                    _hex(wire.bare(wire.EMPTY_CHECK)),
                    f"`1E 10 14`, then `1E 10 15` within {app.EMPTY_CHECK_WAIT} s",
                ),
                (
                    "Load",
                    _hex(wire.bare(wire.LOAD_CHECK)),
                    f"`1E 10 16`, `1E 10 21`, then `1E 10 17` within {app.LOAD_CHECK_WAIT} s",
                ),
                ("Go on after a load warning", _hex(wire.bare(wire.LOAD_CHECK, 1)), "as above"),
                ("Acknowledge the empty bed result", _hex(wire.bare(wire.EMPTY_RESULT, 1)), "–"),
                ("Acknowledge the load result", _hex(wire.bare(wire.LOAD_RESULT, 1)), "–"),
                ("Acknowledge a movement report", _hex(wire.bare(wire.MOVEMENT, 1)), "–"),
            ),
        )
    )


def private() -> str:
    rows = list(wire.pressure_rows(0, range(100, 130)))
    neutral = wire.bedding(
        app.pillow("medium", "medium"), 1, 0, app.preference("medium", "medium", "medium")
    )
    return _block(
        _table(
            ("Operation", "Write"),
            (
                ("Male, 170 cm, 60 kg, 25 years", _hex(wire.sealed(wire.BODY, 1, 170, 60, 25))),
                ("Medium bedding, no conditions", _hex(neutral)),
                (
                    "The same with cervical spondylosis",
                    _hex(wire.bedding(4, 1, app.condition_bits(["cervical_spondylosis"]), 26)),
                ),
                ("Shirt L, trousers 30", _hex(wire.sealed(wire.CLOTHING, 4, 30))),
                ("Level for measuring", _hex(wire.bare(wire.PRESSURE, 8))),
                *(
                    (f"Measure, {_name(posture)}", _hex(wire.sealed(wire.PRESSURE, i)))
                    for i, posture in enumerate(app.POSTURES)
                ),
                ("Store pressure, back, first row", _hex(rows[0])),
                ("Store pressure, back, last row", _hex(rows[-1])),
                ("Store high 10 and low 20, back", _hex(wire.level_pair(0, 0x10, 0x20))),
                ("Read both halves' addresses", _hex(wire.bare(wire.ADDRESSES))),
                ("Read the mattress clock", _hex(wire.bare(wire.CLOCK_READ))),
                ("Read record counts", _hex(wire.bare(wire.COUNTS))),
                ("In and out of bed records from 3", _hex(wire.record_request(wire.OCCUPANCY_RECORDS, 3))),
                ("Movement records from 0", _hex(wire.record_request(wire.MOVEMENT_RECORDS, 0))),
                ("Pressure record 1", _hex(wire.record_request(wire.PRESSURE_RECORDS, 1))),
                ("End the download", _hex(wire.bare(wire.END_RECORDS))),
                ("Erase the records", _hex(wire.bare(wire.ERASE_RECORDS))),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, f"fitbed-{fn.__name__}", fn) for fn in (types, controls, checks, private)
]
