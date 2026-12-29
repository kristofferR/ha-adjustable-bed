"""CheersSleep tables generated from shipped catalog, codec and timing data."""

from custom_components.adjustable_bed.codec import cheerssleep as codec
from custom_components.adjustable_bed.profiles import cheerssleep as app

from ._common import Block, _block, _hex, _table
from ._easyctrl import BLOCKS as EASYCTRL_BLOCKS
from ._relax_remote import BLOCKS as RELAX_REMOTE_BLOCKS

GUIDE = "docs/beds/cheerssleep.md"


def models() -> str:
    return _block(
        _table(
            ("Key", "Model", "Page", "Format", "Axes", "Features"),
            (
                (
                    str(m.key),
                    m.label,
                    m.page,
                    m.format.upper(),
                    ", ".join(m.axes),
                    ", ".join(
                        name
                        for name, enabled in (
                            (f"{m.memory} {'memory' if m.memory == 1 else 'memories'}", m.memory),
                            ("ZZ/TV/ZG", m.presets),
                            ("light", m.light),
                            ("vibration", m.massage),
                            ("split sides", m.split),
                            ("sonic and audio", m.sonic),
                            ("sonic AS", m.as_layout),
                            ("RGB", m.rgb),
                        )
                        if enabled
                    ),
                )
                for m in app.MODELS.values()
            ),
        )
    )


def transports() -> str:
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            (
                ("Write", f"`{codec.SERVICE}`", f"`{codec.WRITE}`"),
                ("Notify", f"`{codec.SERVICE}`", f"`{codec.NOTIFY}`"),
            ),
        )
    )


def movement() -> str:
    rows = []
    for side, mapping in ((0, app.P1_AXES), *app.P1_SPLIT.items()):
        for axis, values in mapping.items():
            rows.append(("P1", str(side), axis, *(_hex(codec.p1(2, 1, v)) for v in values)))
    for axis, values in {
        **app.P2_AXES,
        "all2": (5, 10),
        "all3": (21, 42),
        "400I neck": (64, 128),
        "600I neck": (1024, 2048),
    }.items():
        rows.append(
            (
                "P2",
                "0 (or selected side)",
                axis,
                *(_hex(codec.normal(v)) for v in values),
                _hex(codec.normal(0)),
            )
        )
    return _block(_table(("Format", "Side", "Axis", "Up", "Down", "Release"), rows))


def controls() -> str:
    rows = []
    for name, (legacy, modern) in app.PRESETS.items():
        rows.append((name, _hex(codec.p1(2, 1, legacy)), _hex(codec.normal(modern))))
    rows.extend(
        (
            ("flat", _hex(codec.p1(2, 1, 0x111)), _hex(codec.normal(0x08000000))),
            ("second preset tap", _hex(codec.p1(2, 1, 1)), _hex(codec.normal(0x40000000))),
            ("memory1 recall", _hex(codec.p1(2, 1, 0x311)), _hex(codec.normal(0x10000))),
            ("memory2 recall", _hex(codec.p1(2, 1, 0x313)), _hex(codec.normal(0x40000))),
            ("memory1 save", _hex(codec.p1(2, 1, 0x310)), _hex(codec.setting(6, 5))),
            ("memory2 save", _hex(codec.p1(2, 1, 0x312)), _hex(codec.setting(6, 6))),
            ("light off / toggle", _hex(codec.p1(2, 1, 0x500)), _hex(codec.normal(0x20000))),
            ("light on", _hex(codec.p1(2, 1, 0x501)), "Toggle only"),
        )
    )
    for name, word in app.SONIC.items():
        rows.append((name, "Unavailable", _hex(codec.normal(word))))
    return _block(_table(("Action", "P1 serial2", "P2 side0"), rows))


def profiles() -> str:
    return _block(
        _table(
            ("Format", "Movement", "Release", "Tap burst", "Startup"),
            (
                (
                    "P1",
                    "One frame; the hold is latched for up to 10 s",
                    "STOP for the same motor 120 ms after release",
                    "One write",
                    "Pages Two and Two1: up to 20 address queries, each after a 120 ms wait",
                ),
                (
                    "P2",
                    "Repeats every 100 ms while held, within the hold limit",
                    "Zero key at once, for both sides",
                    "Three command frames and three release frames, 100 ms apart. Each burst starts fresh.",
                    "Simple pages send a B0 query; pages with navigation send a D0 query for side 0 when the parent page resumes or a destination opens",
                ),
                (
                    "P3",
                    "Repeats every 100 ms while held",
                    "Unscoped little-endian zero for every motor release",
                    "Most controls send once. CS-400I color and sound levels use the three-plus-three setting burst.",
                    "AS-100 and CS-400I query D0. AS-200 queries B0 and D0. The other models query B0.",
                ),
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "cheerssleep-models", models),
    (GUIDE, "cheerssleep-transports", transports),
    (GUIDE, "cheerssleep-movement", movement),
    (GUIDE, "cheerssleep-controls", controls),
    (GUIDE, "cheerssleep-profiles", profiles),
]


def p3_movement() -> str:
    normal = app.PROFILES["p3"].normal
    rows = [
        (
            str(key),
            "Right" if key == 294 else "Shared receiver",
            axis,
            _hex(normal(up)),
            _hex(normal(down)),
        )
        for key, axes in app.P3_AXES.items()
        for axis, (up, down) in axes.items()
    ]
    rows.extend(
        (
            "294",
            "Left",
            axis,
            _hex(normal(up | app.LEFT_KEY_BIT)),
            _hex(normal(down | app.LEFT_KEY_BIT)),
        )
        for axis, (up, down) in app.P3_LEFT_AXES.items()
    )
    return _block(_table(("Key", "Target", "Axis", "Up", "Down"), rows))


def p3_controls() -> str:
    normal = app.PROFILES["p3"].normal
    rows = [
        ("Motor release", _hex(normal(0))),
        ("Flat", _hex(normal(0x08000000))),
        ("Flat, BS-300YM left", _hex(normal(0x08000000 | app.LEFT_KEY_BIT))),
        ("Memory 1 recall", _hex(codec.setting(8, 1))),
        ("Memory 2 save, BS-300YM left", _hex(codec.setting(6, 2, 1))),
        ("Light selector 1", _hex(codec.setting(4, 1))),
        ("Light selector 2", _hex(codec.setting(4, 2))),
        ("CS-400I color tab light toggle", _hex(normal(0x20000))),
        ("RGB, example 17/34/51", _hex(codec.setting(5, 17, 34, 51))),
        ("Brightness 100", _hex(codec.setting(10, 100))),
        ("Setting release", _hex(codec.setting(0xAA))),
        ("Basic query", _hex(codec.query())),
        ("Music and color query", _hex(codec.query(True))),
    ]
    rows.extend((name, _hex(normal(word))) for name, word in app.P2_MASSAGE.items())
    rows.extend((name, _hex(normal(word))) for name, (_, word) in app.PRESETS.items())
    rows.extend((name, _hex(normal(word))) for name, word in app.SONIC.items())
    rows.extend((name, _hex(normal(word))) for name, word in app.I_MUSIC.items())
    rows.extend(
        (f"{name} level 60", _hex(codec.setting(11, channel, 60)))
        for name, channel in app.I_LEVELS.items()
    )
    return _block(_table(("Control", "P3 frame"), rows))


BLOCKS.extend(
    [
        (GUIDE, "cheerssleep-p3-movement", p3_movement),
        (GUIDE, "cheerssleep-p3-controls", p3_controls),
    ]
)


def massage_and_settings() -> str:
    rows = []
    for selected, zones in app.P1_STEADY.items():
        for zone, commands in zones.items():
            rows.extend(
                (f"P1 side{selected} {zone} steady {level}", _hex(codec.p1(2, 1, command)))
                for level, command in enumerate(commands)
            )
    for selected, zones in app.P1_WAVE.items():
        for zone, commands in zones.items():
            rows.extend(
                (f"P1 side{selected} {zone} wave {level}", _hex(codec.p1(2, 1, command)))
                for level, command in enumerate(commands, 1)
            )
    for selected, commands in app.P1_WAVE_MODE.items():
        rows.extend(
            (f"P1 side{selected} wave mode{mode}", _hex(codec.p1(2, 1, command)))
            for mode, command in enumerate(commands)
        )
    for name, command in app.P2_MASSAGE.items():
        rows.append((f"P2 conventional {name}", _hex(codec.normal(command))))
    for side in (1, 2):
        for slot in (1, 2):
            rows.append(
                (
                    f"P1 side{side} memory{slot} recall",
                    _hex(codec.p1(2, 1, (0x6530 if side == 1 else 0x6538) + slot - 1)),
                )
            )
            rows.append(
                (
                    f"P1 side{side} memory{slot} save",
                    _hex(codec.p1(2, 1, (0x6540 if side == 1 else 0x6548) + slot - 1)),
                )
            )
        for name, (legacy, _) in app.PRESETS.items():
            rows.append(
                (
                    f"P1 side{side} {name}",
                    _hex(codec.p1(2, 1, (0x6511 if side == 1 else 0x6521) + legacy - 0x301)),
                )
            )
    for name, command in app.P1_SETTINGS.items():
        if name == "delay":
            rows.append(
                (
                    "P1 delay10..120 (example10, independent counter1)",
                    _hex(codec.p1(1, 3, command, 10)),
                )
            )
        else:
            rows.extend(
                (f"P1 {name} {value}", _hex(codec.p1(2, 3, command, value))) for value in (0, 1)
            )
    for speed, command in enumerate(app.YB_SPEEDS, 1):
        rows.extend(
            (f"P1 Yb speed{speed} timer{timer}", _hex(codec.p1(2, 1, command, timer)))
            for timer in app.YB_TIMERS
        )
    rows.extend(
        (
            (
                "P1 RGB preview112233/brightness44 (serial5)",
                _hex(codec.p1(5, 1, 0x501, codec.rgb_parameter(17, 34, 51, 68))),
            ),
            (
                "P1 RGB save112233/brightness44 (serial2)",
                _hex(codec.p1(2, 1, 0x50F, codec.rgb_parameter(17, 34, 51, 68))),
            ),
            ("P2 RGB112233, always side0", _hex(codec.setting(5, 17, 34, 51))),
            ("P2 brightness0..100, example100", _hex(codec.setting(10, 100))),
            ("P2 I/HI sonic0..100, example60", _hex(codec.setting(11, 3, 60))),
            ("P2 AS sonic decrease", _hex(codec.setting(11, 2, 0))),
            ("P2 AS sonic increase", _hex(codec.setting(11, 2, 1))),
            ("P2 AS sonic toggle", _hex(codec.setting(11, 2, 3))),
            *(
                (f"P2 AS {name.replace('_', ' ')}", _hex(codec.setting(11, *pair)))
                for name, pair in (
                    *app.AS_MUSIC.items(),
                    ("play", app.AS_PLAY),
                    ("pause", app.AS_PAUSE),
                )
            ),
            *(
                (f"P2 AS {name} {step}", _hex(codec.setting(11, channel, value)))
                for name, channel in app.AS_STEPS.items()
                if name != "sonic"
                for step, value in (("decrease", 0), ("increase", 1))
            ),
            *(
                (f"P2 I/HI {name}", _hex(codec.normal(key)))
                for name, key in zip(
                    ("previous track", "play/pause", "next track"),
                    app.I_MUSIC.values(),
                    strict=True,
                )
            ),
            *(
                (f"P2 I/HI {name}0..100, example60", _hex(codec.setting(11, channel, 60)))
                for name, channel in app.I_LEVELS.items()
                if name != "sonic"
            ),
            ("P2 setting release", _hex(codec.setting(0xAA))),
            ("P1 sleep MAC query (current serial1)", _hex(codec.p1(1, 7, 0))),
            ("P2 B0 query", _hex(codec.query())),
            ("P2 shared D0 query", _hex(codec.query(True))),
        )
    )
    return _block(_table(("Action / parameter", "Frame"), rows))


BLOCKS.append((GUIDE, "cheerssleep-massage-settings", massage_and_settings))

BLOCKS.extend(EASYCTRL_BLOCKS)
BLOCKS.extend(RELAX_REMOTE_BLOCKS)
