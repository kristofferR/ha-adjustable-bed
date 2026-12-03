"""Generate the Taly Sleep A75 profile, transport and frame examples."""

from __future__ import annotations

from custom_components.adjustable_bed.codec import taly as codec
from custom_components.adjustable_bed.profiles import taly as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/taly.md"
SCOPE = bytes.fromhex("A1234567")


def profiles() -> str:
    return _block(
        _table(
            ("Profile", "Saved variant", "Normalized name"),
            (
                (profile.name, f"`{profile.key}`", f"`{profile.pattern}`")
                for profile in app.PROFILES.values()
            ),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                (role, f"`{uuid}`")
                for role, uuid in (
                    ("Service", codec.SERVICE),
                    ("Write", codec.WRITE),
                    ("Notify", codec.NOTIFY),
                )
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Command", "Example frame"),
            (
                (name, _hex(frame))
                for name, frame in (
                    ("Raise back", codec.bed_move(SCOPE, 3)),
                    ("Lower back", codec.bed_move(SCOPE, 4)),
                    ("Raise legs", codec.bed_move(SCOPE, 6)),
                    ("Lower legs", codec.bed_move(SCOPE, 7)),
                    ("STOP", codec.bed_move(SCOPE, 0)),
                    ("Flat", codec.bed_move(SCOPE, 8)),
                    ("Cradle", codec.bed_move(SCOPE, 0x6A)),
                    ("Recall saved television preset", codec.bed_move(SCOPE, 5, 0x51)),
                    ("Save first memory", codec.bed_move(SCOPE, 0x0A, 0xA0)),
                    ("Query frame features", codec.bed_query(SCOPE, 0x2A)),
                    ("Query light memory", codec.bed_query(SCOPE, 0x1C, b"\x02")),
                    ("Query hub slot count", codec.bed_query(codec.BROADCAST, 0x26, b"\x01")),
                    ("Query airbag features", codec.airbag(SCOPE, 2, 9, bytes(10))),
                    ("Inflate chamber 11", codec.airbag_jog(SCOPE, 10, 0x10)),
                    ("Deflate chamber 11", codec.airbag_jog(SCOPE, 10, 1)),
                    ("Release chamber 11", codec.airbag_jog(SCOPE, 10, 0)),
                    ("Set chamber 11 to 50 kPa", codec.airbag_pressure(SCOPE, 10, 50)),
                    ("Read airbag sequence", codec.airbag(SCOPE, 2, 1, b"\0")),
                    ("Run airbag sequence", codec.airbag(SCOPE, 1, 2)),
                    ("Query temperature", codec.temperature(0)),
                    ("Super-cool at 10 °C", codec.temperature_execution(2, 10, 1, boost=True)),
                    (
                        "Save temperature schedule",
                        codec.TemperatureSchedule(2, 0x10, 10, 2, 45, 3, 1, 2).encode(),
                    ),
                    ("Set alarm time to 21:45", codec.temperature_alarm(21, 45, 2, 10, 2)),
                )
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "taly-profiles", profiles),
    (GUIDE, "taly-transport", transport),
    (GUIDE, "taly-commands", commands),
]
