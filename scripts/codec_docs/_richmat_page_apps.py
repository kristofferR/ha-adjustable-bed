"""The download-page remote apps: what differs per app, and what each key shows."""

from __future__ import annotations

from collections import defaultdict

from custom_components.adjustable_bed.beds.richmat_classic import protocol as p
from custom_components.adjustable_bed.beds.richmat_classic.page_app import LOCK, SAVES
from custom_components.adjustable_bed.beds.richmat_classic.profiles import load_catalog
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import richmat_page_apps as profile
from custom_components.adjustable_bed.profiles.richmat_drawn_names import CODE_NAMES

from ._common import _block, _hex, _table

GUIDE = "docs/beds/richmat.md"


def _remotes(codes: list[str]) -> str:
    return ", ".join(codes)


def _exceptions() -> dict[str, dict[int, list[str]]]:
    """Name -> code -> the remotes whose key shows that name for that code, newest app first."""
    names: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    seen = set()
    for app in reversed(list(profile.APPS.values())):
        for layout, model in load_catalog(app.key).models.items():
            for control in model.controls:
                text = control.short or control.short_old or control.long
                if control.status not in (1, 2, 3) or text is None or control.node >= 0x1000:
                    continue
                code = int(text, 16)
                name = app.key_name(layout, control.node, code)
                if name is None or (layout, control.node, name) in seen:
                    continue
                seen.add((layout, control.node, name))
                if name != CODE_NAMES.get(code):
                    names[name][code].append(layout)
    return names


def render() -> str:
    previous: set[str] = set()
    added = []
    for app in profile.APPS.values():
        if new := sorted(set(app.layouts) - previous):
            added.append((app.name, str(len(new)), _remotes(new)))
        previous |= set(app.layouts)
    apps = _table(
        ("App", "Remotes", "Held key", "Start-up wait", "Light timer", "Groups", "Speech buttons"),
        (
            (
                f"{app.name} {app.version}",
                str(len(app.layouts)),
                f"{p.TICK_MS} ms"
                + (f", {p.FAST_TICK_MS} ms for {' and '.join(app.fast_names)}" if app.fast_names else ""),
                f"{app.startup_ms} ms",
                "0 to 15 minutes, 0 stays on" if app.lamp_minutes else "0 to 300 seconds",
                "yes" if app.groups else "no",
                "yes" if app.voice else "no",
            )
            for app in profile.APPS.values()
        ),
    )
    frames = _table(
        ("Step", "Bytes"),
        (
            ("Start, once notifications are on", _hex(p.INITIALIZE)),
            (
                "Questions: alarm, light, aroma",
                ", ".join(map(_hex, (p.ALARM_QUERY, p.LAMP_QUERY, p.AROMA_QUERY))),
            ),
            ("End of a press", f"{_hex(p.release('FRAMED'))}, or `6E` alone on a one-byte connection"),
            ("Alarm in 90 minutes, TV", ", then ".join(map(_hex, codec.countdown(90, 0x58)))),
            ("Light for 5 minutes", _hex(codec.light_timer(1, 44))),
            ("Light stays on (OHKAWA)", _hex(codec.light_timer(0xFF, 0xFF))),
            ("Light colour 18, 52, 86", _hex(codec.rgb(18, 52, 86))),
            ("Join group 1234, leave it", f"{_hex(codec.local_group('1234'))}, {_hex(codec.local_group(None))}"),
        ),
    )
    codes = _table(
        ("Code", "Usual key", "Frame", "Asks first"),
        (
            (f"`{code:02X}`", name, _hex(codec.command(code)), "yes" if code in SAVES | {LOCK} or name == "Factory reset" else "")
            for code, name in sorted(CODE_NAMES.items())
        ),
    )
    shown = _table(
        ("Key shows", "Code", "Remotes"),
        (
            (name, f"`{code:02X}`", _remotes(sorted(set(layouts))))
            for name, by_code in sorted(_exceptions().items())
            for code, layouts in sorted(by_code.items())
        ),
    )
    return _block(
        apps,
        "Raw 6BRM receivers repeat a held key every 170 ms.",
        frames,
        codes,
        "<details><summary>Keys that show something other than the usual name</summary>\n",
        shown,
        "</details>",
        "<details><summary>Remotes, by the app that first has them</summary>\n",
        _table(("App", "New", "Remotes"), added),
        "</details>",
    )


BLOCKS = [(GUIDE, "richmat-download-page-apps", render)]
