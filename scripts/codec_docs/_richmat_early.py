"""The early Richmat remote apps' names, keys and frames."""

from collections.abc import Iterator

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import richmat_early as p
from custom_components.adjustable_bed.profiles.richmat_early_data import ROWS, Tokens

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/richmat.md"
_LETTERS = {app.letter: name for name, app in p.APPS.items()}
_NAMES = {
    **{name: label for name, (label, _kind) in p.BUTTONS.items()},
    **p.NAMED_PRESETS,
    "flat": "Flat",
    "zero_g": "Zero gravity",
    "anti_snore": "Anti-snore",
    "tv": "TV",
    "lounge": "Lounge",
    "light": "Light",
    "light_off": "Light off",
    "set": "Program a position",
    "p_key": "Remote key P",
    "reset": "Reset",
    "back_legs": "Back and legs",
    "head_back": "Head and back",
    "lumbar_in_out": "Lumbar in/out",
    "zero_gravity_motor": "Zero gravity motor",
}


def _name(key: str) -> str:
    if key.startswith("timer_") and key.removeprefix("timer_").isdigit():
        return f"Timer {key.removeprefix('timer_')}"
    return _NAMES.get(key) or key.replace("_", " ").capitalize()


def _token(token: str) -> str:
    if not token:
        return "none"
    raw, digits = ord(token[0]), token[1:5] if len(token) >= 5 else ""
    text = f"{raw:02X}" if digits else f"{raw:02X}!"
    if digits and int(digits, 16) != raw:
        text = f"{raw:02X}→{int(digits, 16):02X}"
    held = "*" if token.endswith("*") and len(token) in (2, 6) else ""
    return text + held


def _keys(tokens: dict[str, Tokens]) -> str:
    return "; ".join(
        f"{_name(key)} `{'/'.join(map(_token, (value,) if isinstance(value, str) else value))}`"
        for key, value in tokens.items()
    )


def _codes() -> Iterator[tuple[int, str]]:
    frames = {
        code: codec.command(code)
        for app, profile in p.APPS.items()
        if profile.framed
        for layout in p.layouts(app)
        for code in _framed(app, layout)
    }
    for code in sorted(frames):
        yield code, _hex(frames[code])


def _framed(app: str, layout: str) -> Iterator[int]:
    remote = p.remote(app, layout, nordic=False)
    for up, down in remote.axes.values():
        yield up
        if down is not None:
            yield down
    for preset in remote.presets.values():
        yield preset.recall.code
        if preset.save is not None:
            yield preset.save.code
    yield from (command.code for command in remote.buttons.values())
    yield from remote.timers.values()


def render() -> str:
    apps = _table(
        ("App", "Layouts", "Bed connections", "Name prefixes", "Recall and save", "Alarm layouts"),
        (
            (
                f"{app.name} ({app.letter})",
                str(len(p.layouts(name))),
                "bare and framed" if app.framed else "bare only",
                "; ".join(
                    (
                        *(f"{prefix} opens {layout}" for prefix, layout in app.aliases.items()),
                        *(f"{prefix} offers {', '.join(codes)}" for prefix, codes in app.pickers.items()),
                    )
                )
                or "layout code only",
                f"{app.burst} write{'s' if app.burst > 1 else ''} and a release"
                + (
                    f"; framed: {app.framed_recalls} recall write{'s' if app.framed_recalls > 1 else ''},"
                    " no release"
                    if app.framed
                    else ""
                ),
                ", ".join(sorted(app.alarm_layouts)) or "none",
            )
            for name, app in p.APPS.items()
        ),
    )
    timing = _table(
        ("Step", "Bytes and time"),
        (
            ("Framed greeting", f"{_hex(p.HELLO)} once notifications are on, then {p.HELLO_SETTLE_MS} ms"),
            ("Held key", f"every {p.TICK_MS} ms, then one release"),
            ("Tap", f"one write, then a release {p.TICK_MS} ms later"),
            ("Release", f"{_hex(codec.encode('nordic', codec.STOP))} bare, {_hex(codec.command(codec.STOP))} framed"),
            (f"{' and '.join(sorted(p.PREFIXED_LAYOUTS))} press", f"{_hex(p.PREFIX)} before the first write"),
            ("Alarm query and answer", f"{_hex(p.ALARM_QUERY)}, {_hex(p.ALARM_REPLY)} within {p.ALARM_REPLY_TIMEOUT_MS} ms"),
            (
                "Alarm in 90 minutes, zero gravity with massage",
                f"{f', {p.ALARM_SPACING_MS} ms, '.join(map(_hex, codec.countdown(90, 0x79)))}",
            ),
            ("Alarm off", ", ".join(map(_hex, codec.countdown(0, 0)))),
        ),
    )
    layouts = _table(
        ("Layouts", "Apps", "Keys"),
        ((codes.replace(" ", ", "), letters, _keys(tokens)) for letters, codes, tokens in ROWS),
    )
    return _block(
        "Letters mark each app in the key table.",
        apps,
        timing,
        "Keys show the byte a bare connection takes, and the code in the frame where it "
        "differs (`34→24`). A key marked `!` has no framed code, so it exists only on a "
        "bare connection. `*` is a preset the remote repeats while held. Two codes are up "
        "and down, or recall and save.",
        layouts,
        "Each framed code as it is sent:",
        _table(("Code", "Frame"), ((f"`{code:02X}`", frame) for code, frame in _codes())),
    )


BLOCKS: list[Block] = [(GUIDE, "richmat-early", render)]
