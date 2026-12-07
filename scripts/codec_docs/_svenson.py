"""SVEN & SON 2.0.1 layout and wire reference."""

from collections.abc import Iterator

from custom_components.adjustable_bed.beds.richmat_classic import protocol as settings
from custom_components.adjustable_bed.beds.richmat_classic.transport import ROUTES
from custom_components.adjustable_bed.codec.richmat import command, encode
from custom_components.adjustable_bed.profiles import svenson as p

from ._common import _block, _hex, _table

_PRESS = {"tap": "Tap", "hold": "Held"}


def _controls(layout: p.Layout) -> Iterator[tuple[str, tuple[int, ...]]]:
    for name, up, down in layout.motors:
        yield name.replace("_", " ").capitalize(), (up, down)
    if layout.combined_raise is not None:
        yield "Raise head and foot (held)", (layout.combined_raise,)
    if layout.flat is not None:
        yield "Flat", (layout.flat,)
    for label, preset in (
        ("Zero gravity", layout.zero_g),
        ("Anti-snore", layout.anti_snore),
        ("TV", layout.tv),
        ("Lounge", layout.lounge),
        *((f"Memory {i}", preset) for i, preset in enumerate(layout.memory, 1)),
    ):
        if preset is not None:
            yield label, tuple(code for code in preset if code is not None)
    if layout.light:
        yield "Toggle bed light", (p.LIGHT_TOGGLE,)
    for _, label, code in layout.massage:
        yield label, (code,)
    if layout.massage_power is not None:
        yield "Massage on / off", layout.massage_power
    if layout.timers:
        for minutes, code in p.MASSAGE_TIMERS.items():
            yield f"Massage {minutes} minutes", (code,)


def render() -> str:
    transports = _table(
        ("Priority", "Service", "Write", "Observe", "Encoding"),
        (
            (str(i), f"`{service}`", f"`{tx}`", f"`{rx}`", wire)
            for i, (service, tx, rx, wire) in enumerate(ROUTES, 1)
        ),
    )
    selectors = _table(
        ("Bluetooth name prefix", "Handset layout"),
        (
            *(
                (", ".join(key for key, value in p.ALIASES.items() if value == target), target)
                for target in dict.fromkeys(p.ALIASES.values())
            ),
            *((picker, ", ".join(targets)) for picker, targets in p.PICKERS.items()),
        ),
    )
    timing = _table(
        ("Operation", "Timing"),
        (
            (
                "Framed startup after notification registration",
                f"`{_hex(p.INITIALIZE)}` after {p.STARTUP_MS} ms",
            ),
            (
                "Held refresh",
                f"{p.DEFAULT_TICK_MS} ms, {p.interval_ms('TWRM', raw=False)} ms for a TWRM name, {p.interval_ms('6BRM', raw=True)} ms for raw 6BRM",
            ),
            ("One shot", f"END after {p.TAP_RELEASE_MS} ms"),
            ("Held release", f"END after {p.HELD_RELEASE_MS} ms"),
            ("Combined preset save", f"{p.SAVE_MS} ms, in whole refresh intervals"),
            (
                "Five-second preset save",
                f"{p.SLOW_SAVE_MS} ms on " + ", ".join(
                    code for code, layout in p.LAYOUTS.items() if layout.slow_saves
                ),
            ),
            ("E3RM armed save", "First refresh tick, then END using held-release timing"),
            (
                "Long press of a key with no tap action",
                f"END after {p.HELD_RELEASE_MS} ms on framed links, no END on Nordic",
            ),
        ),
    )
    grouped: dict[tuple[str, str, str], list[str]] = {}
    for name, layout in p.HAND_TUNED_LAYOUTS.items():
        legacy = dict(layout.raw_overrides)
        for label, codes in _controls(layout):
            if codes[0] in layout.held_recall:
                label += " (held recall)"
            raw = " / ".join(
                f"`{_hex(encode('nordic', legacy.get(code, code)))}`" for code in codes
            )
            framed = " / ".join(f"`{_hex(command(code))}`" for code in codes)
            grouped.setdefault((label, raw, framed), []).append(name)
    grouped[("END", f"`{_hex(encode('nordic', p.END))}`", f"`{_hex(command(p.END))}`")] = ["All"]
    commands = _table(
        ("Control", "Raw", "Framed", "Layouts"),
        ((*key, ", ".join(layouts)) for key, layouts in grouped.items()),
    )
    ((_, gvrm_up, gvrm_down),) = p.GVRM_LAYOUT.motors
    gvrm = _table(
        ("GVRM control", "Nordic", "WI_LINKE"),
        (
            (
                label,
                "Unavailable" if raw is None else f"`{_hex(encode('nordic', raw))}`",
                "Unavailable" if framed is None else f"`{_hex(command(framed))}`",
            )
            for label, raw, framed in (
                ("Raise head", gvrm_up, gvrm_up),
                ("Lower head", gvrm_down, gvrm_down),
                *((extra.label, extra.raw, extra.framed) for extra in p.GVRM_LAYOUT.extras),
                ("Release", p.END, p.END),
            )
        ),
    )
    extras: dict[tuple[str, str, str, str], list[str]] = {}
    for name, layout in p.LAYOUTS.items():
        if name == "GVRM":
            continue
        rows: list[tuple[str, str, int | None, int | None]] = []
        if name not in p.HAND_TUNED_LAYOUTS:
            legacy = dict(layout.raw_overrides)
            if (code := layout.combined_raise) is not None:
                rows.append(("Raise head and foot", "Held", legacy.get(code, code), code))
            if layout.sync == "long_only":
                press = f"Long press ({p.SAVE_MS} ms)"
                rows += [("Synchronization on", press, 0xBC, 0xBC), ("Synchronization off", press, 0xBD, 0xBD)]
        for extra in layout.extras:
            press = _PRESS.get(extra.gesture, f"Long press ({extra.press_ms} ms)")
            rows.append((extra.label, press, extra.raw, extra.framed))
        for label, press, raw, framed in rows:
            key = (
                label,
                press,
                "Unavailable" if raw is None else f"`{_hex(encode('nordic', raw))}`",
                "Unavailable" if framed is None else f"`{_hex(command(framed))}`",
            )
            extras.setdefault(key, []).append(name)
    others = _table(
        ("Other handset control", "Press", "Raw", "Framed", "Layouts"),
        ((*key, ", ".join(layouts)) for key, layouts in sorted(extras.items())),
    )
    queries = _table(
        ("Setting", "Query", "Accepted capability reply"),
        (
            ("Alarm", f"`{_hex(settings.ALARM_QUERY)}`", "`6E 09 01 00 78`"),
            ("LED lamp", f"`{_hex(settings.LAMP_QUERY)}`", "`6E 0E 00 01 7D` or `6E 0E 00 03 7F`"),
            ("Aroma", f"`{_hex(settings.AROMA_QUERY)}`", "`6E 1A 00 01 89`"),
        ),
    )
    return _block(selectors, transports, timing, commands, gvrm, others, queries)


BLOCKS = [("docs/beds/richmat.md", "svenson-controls", render)]
