"""Generate the Bryte Balance radio and command reference without session inputs."""

from custom_components.adjustable_bed.codec import bryte as wire
from custom_components.adjustable_bed.codec.bryte import Command, Request, Side
from custom_components.adjustable_bed.profiles import bryte as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/bryte.md"


def profiles() -> str:
    return _block(
        _table(
            ("Profile", "Models", "License IDs", "Initial reads"),
            [
                (
                    "Bryte Balance",
                    ", ".join(app.MODELS),
                    ", ".join(map(str, app.LICENSES)),
                    "Model, serial, manufacturer (V3 only), firmware, software",
                )
            ],
        ),
        _table(
            ("Preview delay", "Property delay", "Confirmation", "Response", "Timeline response"),
            [
                (
                    f"{app.PREVIEW_DELAY:g} s",
                    f"{app.SAVE_DELAY} s",
                    f"{app.CONFIRM_TIMEOUT} s",
                    f"{app.RESPONSE_TIMEOUT} s",
                    f"{app.TIMELINE_TIMEOUT} s",
                )
            ],
        ),
    )


def transports() -> str:
    def roles(route):
        return (
            route.service,
            route.writer,
            route.response,
            route.broadcast,
            route.info,
            *route.reads,
        )

    return _block(
        _table(
            ("Role", "V3", "V4"),
            (
                (name, f"`{a}`", f"`{b}`" if b else "Skipped")
                for name, a, b in zip(
                    (
                        "Service",
                        "Write",
                        "Initial response",
                        "Broadcast",
                        "Information service",
                        "Model",
                        "Serial",
                        "Manufacturer",
                        "Firmware",
                        "Software",
                    ),
                    roles(app.V3),
                    roles(app.V4),
                    strict=True,
                )
            ),
        )
    )


def commands() -> str:
    left, right, both = Side
    groups = {
        "Session and startup": [
            ("Request a channel", wire.channel(-81985529216486896)),
            ("Challenge", wire.challenge("12345678-1234-4567-8123-0123456789ab")),
            ("Authorize", Request(Command.AUTHORIZE)),
            ("Validate earlier firmware", wire.read_settings(*app.validation_ids((0, 9)))),
            ("Validate current firmware", wire.read_settings(*app.validation_ids((1, 0, 20)))),
            ("Read reachability", wire.information(1)),
            ("Read clock", wire.information(30)),
            ("Read clock and package", wire.information(30, 32)),
            ("Read package", wire.information(32)),
            ("Set clock", wire.clock(1700000000)),
            ("Read operations", wire.REFRESH),
        ],
        "Firmness and motion": [
            ("Preview right", wire.quick(right, range(1, 9), "default", restore=False)),
            ("Restore right", wire.quick(right, [50] * 8, "default", restore=True)),
            ("Save left zones", wire.zones(left, range(10, 81, 10))),
            ("Equalize right", wire.adaptive(right, 50)),
            ("Accentuate left", wire.adaptive(left, 60, 1.5)),
            ("Plain timeline", wire.timeline(left, 300, "A", "B", "[ 1 ]", compress=False)),
            ("Compressed timeline", wire.timeline(both, 120, "A", "", "[ ]", compress=True)),
            ("Stop timeline", wire.stop(7, wire.TIMELINE)),
            ("Stop wake wave", wire.stop(9, wire.WAVE)),
            ("Stop wake timeline", wire.stop(9, wire.WAKE)),
            *((f"Stop {side.name.lower()}", wire.surface_stop(side)) for side in Side),
        ],
        "Preferences and maintenance": [
            (
                "Bed name and time zone",
                Request(Command.SYSTEM_SETTINGS, wire.setting(4, "Bed") + wire.setting(2, "UTC")),
            ),
            (
                "Monday and six clear days",
                wire.side_settings(right, wire.schedule([(1, 420, 1340)])),
            ),
            *(
                (f"Wake offset {n} min", wire.side_settings(right, [wire.wake_offset(60 * n)]))
                for n in (0, 5, 10)
            ),
            ("Bed information", wire.read_settings(6, 5)),
            ("Pressure reporting on", wire.reporting(True)),
            ("Pressure reporting off", wire.reporting(False)),
            ("Rebalance left", wire.side_settings(left, [wire.setting(1, True)])),
            ("Mark right occupied", wire.occupancy(right, True)),
            ("Restart", wire.RESTART),
            ("Reset right", wire.reset_side(right)),
            ("Reset mattress", wire.RESET),
        ],
    }
    assert {req.command for group in groups.values() for _, req in group} == set(Command)
    parts: list[str | list[str]] = []
    for name, group in groups.items():
        parts.extend(
            [
                f"#### {name}",
                _table(
                    ("Action", "Opcode (decimal)", "Example payload before framing"),
                    (
                        (
                            label,
                            str(int(req.command)),
                            "Length-prefixed proof"
                            if req.command == Command.AUTHORIZE
                            else _hex(req.data)
                            if req.data
                            else "Empty",
                        )
                        for label, req in group
                    ),
                ),
            ]
        )
    return _block(*parts)


BLOCKS: list[Block] = [
    (GUIDE, "bryte-profiles", profiles),
    (GUIDE, "bryte-transports", transports),
    (GUIDE, "bryte-commands", commands),
]
