"""Generate the Bryte radio and command reference without session inputs."""

from custom_components.adjustable_bed.codec import bryte as wire
from custom_components.adjustable_bed.codec.bryte import Command, Request, Side
from custom_components.adjustable_bed.profiles import bryte as app
from custom_components.adjustable_bed.profiles import bryte_sleep as sleep
from custom_components.adjustable_bed.profiles.bryte_sleep import Program, Setting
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
                ),
                (
                    "BRYTE Bed & Sleep Service",
                    "B1",
                    "None",
                    "Model, serial, manufacturer, firmware, software",
                ),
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
            ("Restart Bryte Balance", wire.RESTART),
            ("Restart a first-generation mattress", wire.DELAYED_RESTART),
            ("Reset right", wire.reset_side(right)),
            ("Reset mattress", wire.RESET),
        ],
    }
    groups |= _first_generation()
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


def _first_generation() -> dict[str, list[tuple[str, Request]]]:
    left, both = Side.LEFT, Side.BOTH

    def setting(key: Setting, value: int) -> Request:
        return wire.side_settings(left, [wire.setting(key, value)])

    return {
        "First-generation programs": [
            *(
                (f"{name.replace('_', ' ').capitalize()}, left", wire.run(left, code, sleep.LEVEL_SECONDS))
                for name, code in sleep.LEVELS.items()
            ),
            ("Before-bed setting now, left (firmware before 1.0)", wire.run(left, Program.MANUAL, 0)),
            *(
                (f"Overnight {name}, left", wire.run(left, Program.BOOST, 0, bytes([mode])))
                for name, mode in sleep.BOOSTS.items()
            ),
            *(
                (f"Wave {minutes} min, left", wire.run(left, Program.WAVE, minutes * 60, sleep.WAVE_SHAPE))
                for minutes in sleep.WAVE_MINUTES
            ),
            ("Stop wave 7", wire.stop(7, Program.WAVE)),
            ("Stop a wave that was not reported", wire.stop(sleep.UNREPORTED, Program.WAVE)),
            ("Stop manual, before-bed or adjusted program 7", wire.stop(7, Program.BEFORE_BED, cancel=True)),
            ("Stop overnight program 7", wire.stop(7, Program.OVERNIGHT, cancel=True)),
            ("End poor air quality pause 7", wire.stop(7, Program.POOR_AIR, cancel=True)),
            ("Skip today's wake program, left", wire.cancel_wake(left)),
            *(
                (f"{label} check", wire.run(both, code, sleep.CHECK_SECONDS[code]))
                for label, code in (
                    ("Sensor", Program.CHECK_SENSORS),
                    ("Air system", Program.CHECK_AIR),
                    ("Temperature system", Program.CHECK_CLIMATE),
                )
            ),
        ],
        "First-generation settings": [
            ("Preview soft and snuggly, left", wire.zones(left, sleep.FIRMNESS["soft"], preview=True)),
            ("Save medium, left", wire.zones(left, sleep.FIRMNESS["medium"])),
            *(
                (f"{label} {state}, left", setting(key, value))
                for key, label in (
                    (Setting.PRIVACY, "Sleep tracking"),
                    (Setting.SLEEP_ASSIST, "Sleep assist"),
                    (Setting.WAKE_ASSIST, "Wake assist"),
                    (Setting.OVERNIGHT, "Overnight temperature"),
                    (Setting.WAKE_WARMING, "Bed warming at wake"),
                    (Setting.WAKE_WAVE, "Wave at wake"),
                )
                for state, value in zip(("on", "off"), sleep.SWITCHES[key], strict=True)
            ),
            *(
                (f"Before-bed temperature {name}, left", setting(Setting.BEFORE_BED, value))
                for name, value in sleep.BEFORE_BED.items()
            ),
            *(
                (f"Overnight cooling {name}, left", setting(Setting.OVERNIGHT_LEVEL, value))
                for name, value in sleep.OVERNIGHT_LEVELS.items()
            ),
            (
                "Wake at 07:00 on Monday, left",
                wire.side_settings(left, [wire.setting(Setting.WAKE_TIME, wire.day_times([(1, 420)]))]),
            ),
            (
                "Bed time 22:30 on Monday, left",
                wire.side_settings(left, [wire.setting(Setting.BED_TIME, wire.day_times([(1, 1350)]))]),
            ),
            ("Read firmware", wire.information(sleep.FIRMWARE_INFO)),
            ("Read left settings", wire.read_side_settings(left, *sleep.READ_BACK)),
            ("Read recovery mode", wire.read_settings(10)),
        ],
    }


def firmware() -> str:
    def text(version: tuple[int, ...]) -> str:
        return ".".join(map(str, version)).removesuffix(".0") if version[2] == 0 else ".".join(map(str, version))

    return _block(
        _table(
            ("Firmware", "Adds"),
            [
                (text(sleep.CLIMATE_LEVELS), "Four bed temperature levels, warmer and cooler overnight"),
                (text(sleep.AIR_QUALITY), "Pause for poor air quality"),
                (text(sleep.NEUTRAL_BEFORE_BED), "Neutral before-bed temperature"),
                (text(sleep.HIGH_OVERNIGHT), "High overnight cooling"),
                (text(sleep.RECOVERY), "Recovery mode report"),
            ],
        ),
        _table(
            ("Program", "Runs for"),
            [
                ("Bed temperature level", f"{sleep.LEVEL_SECONDS // 3600} hours"),
                ("Wave", ", ".join(map(str, sleep.WAVE_MINUTES)) + " minutes"),
                *(
                    (f"{label} check", f"{sleep.CHECK_SECONDS[code]} s")
                    for label, code in (
                        ("Sensor", Program.CHECK_SENSORS),
                        ("Air system", Program.CHECK_AIR),
                        ("Temperature system", Program.CHECK_CLIMATE),
                    )
                ),
            ],
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, "bryte-profiles", profiles),
    (GUIDE, "bryte-transports", transports),
    (GUIDE, "bryte-commands", commands),
    (GUIDE, "bryte-sleep-programs", firmware),
]
