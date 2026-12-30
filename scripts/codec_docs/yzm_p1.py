"""Render the shared direct YZM P1 protocol guide."""

from custom_components.adjustable_bed.codec import yzm_p1 as wire
from custom_components.adjustable_bed.profiles import yzm_p1 as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/mindcloud-cisleep.md"


def transport() -> str:
    return _block(_table(("Role", "UUID"), (
        ("Service", f"`{wire.SERVICE}`"),
        ("Write with response", f"`{wire.WRITE}`"),
        ("Notify", f"`{wire.NOTIFY}`"),
    )))


def profiles() -> str:
    return _block(_table(("App", "Layout options", "Arrow repeat", "Traction versions"), (
        (
            key, ", ".join(app.LAYOUTS.values()),
            "One-shot targets" if profile.cisleep else f"{app.ARROW_INTERVAL_MS} ms while held",
            ", ".join(str(version) for version in (3, 33) if profile.traction(version)),
        )
        for key, profile in app.APPS.items()
    )))


def commands() -> str:
    mindcloud = app.APPS[app.MINDCLOUD].format
    cisleep = app.APPS[app.CISLEEP].format
    return _block(_table(("Action and example", "MindCloud", "CISleep"), (
        ("Graphical lift, independent heads", _hex(mindcloud.lift((7, 6, 9, 6))), _hex(cisleep.lift((7, 6, 9, 12)))),
        ("Scoped flat, left side", _hex(mindcloud.lift((0, 0, 9, 0), voice=True)), _hex(cisleep.lift((0, 0, 9, 0), voice=True))),
        ("Firmness setpoints", _hex(mindcloud.firmness((25, 10, 15, 20))), _hex(cisleep.firmness((25, 10, 15, 20)))),
        ("Right traction on", _hex(mindcloud.traction(True, True)), _hex(cisleep.traction(True, True))),
        ("Right traction off", _hex(mindcloud.traction(True, False)), _hex(cisleep.traction(True, False))),
        ("Heat level 3", _hex(mindcloud.heat(3)), _hex(cisleep.heat(3))),
        ("Anti-snore enabled", _hex(mindcloud.mode(1)), _hex(cisleep.mode(1))),
        ("Wake, Monday at 06:35", _hex(mindcloud.schedule(6, 35, (0,))), _hex(cisleep.schedule(6, 35, (0,)))),
        ("Wake off, 06:35", _hex(mindcloud.schedule(6, 35, ())), _hex(cisleep.schedule(6, 35, ()))),
        ("Air fill off, 23:45", _hex(mindcloud.schedule(23, 45, (), air_fill=True)), "—"),
        ("Air fill, Tuesday and Thursday at 06:05", _hex(mindcloud.schedule(6, 5, (1, 3), air_fill=True)), "—"),
    )))


def presets() -> str:
    def mirror(levels: tuple[int, int]) -> wire.Levels:
        head, foot = levels
        return head, foot, head, foot

    return _block(_table(("App", "Preset", "Mirrored frame", "Reduced in mode 8 or 9"), (
        (
            key, name, _hex(profile.format.lift(mirror(levels))),
            _hex(profile.format.lift(mirror(reduced))) if (reduced := profile.reduced_presets.get(name)) else "—",
        )
        for key, profile in app.APPS.items()
        for name, levels in profile.graphical_presets.items()
    )))


def scoped_presets() -> str:
    return _block(_table(("App", "Preset", "Head level", "Foot level", "Scopes"), (
        (key, name, str(head), str(foot), "All, left or right" if name in app.SIDE_SCOPED_PRESETS else "All")
        for key, profile in app.APPS.items()
        for name, (head, foot) in profile.voice_presets.items()
    )))


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "yzm-profiles", profiles),
    (GUIDE, "yzm-transport", transport),
    (GUIDE, "yzm-commands", commands),
    (GUIDE, "yzm-presets", presets),
    (GUIDE, "yzm-scoped-presets", scoped_presets),
)
