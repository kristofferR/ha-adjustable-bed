"""Render the shared direct YZM P1 protocol guide."""

from custom_components.adjustable_bed.codec import ldfy
from custom_components.adjustable_bed.codec import yzm_p1 as wire
from custom_components.adjustable_bed.profiles import yzm_p1 as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/mindcloud-cisleep.md"


def transport() -> str:
    return _block(_table(("Receiver", "Service", "Write with response", "Notify"), (
        (label, f"`{uuid}`", f"`{endpoint.write}`", f"`{endpoint.notify}`")
        for label, endpoint in (("P1", app.P1), ("LDFY ECBed", app.ECBED), ("LDFY OKIN", app.OKIN))
        for uuid in endpoint.services
    )))


def profiles() -> str:
    return _block(_table(("App", "Layout options", "Arrow repeat", "Traction versions"), (
        (
            key, ", ".join((app.LDFY_LAYOUTS if profile.ldfy else app.LAYOUTS).values()),
            f"{app.ARROW_INTERVAL_MS} ms while held" if profile.mindcloud else "One-shot targets",
            ", ".join(str(version) for version in (3, 33) if profile.traction(version)) or "—",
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
    def scopes(profile: app.App, name: str) -> str:
        if (
            name in app.SIDE_SCOPED_PRESETS or profile.ldfy and name != "anti_snore"
            or profile.yunzhimian and name in app.YUN_LONG_TAIL
        ):
            return "All, left or right"
        return "All"

    return _block(_table(("App", "Preset", "Head level", "Foot level", "Scopes"), (
        (key, name, str(head), str(foot), scopes(profile, name))
        for key, profile in app.APPS.items()
        for name, (head, foot) in profile.voice_presets.items()
    )))


def direct() -> str:
    yun = app.APPS[app.YUNZHIMIAN].format
    fly = app.APPS[app.LDFY].format
    levels = (7, 10, 7, 10)
    sides = ((3, 8, 180), (7, 8, 3600))
    return _block(_table(("Example", "Yunzhimian", "LDFY P1", "LDFY OKIN"), (
        ("Lift targets", _hex(yun.lift(levels)), _hex(fly.lift(levels)), _hex(ldfy.lift(levels))),
        ("Stop", "—", _hex(ldfy.STOP), _hex(ldfy.STOP)),
        ("Firmness", _hex(yun.firmness((20, 40, 60, 80))), _hex(fly.firmness((20, 40, 60, 80))), "—"),
        ("Heat 1", _hex(yun.heat(1)), "—", "—"),
        ("Child mode on", _hex(yun.mode(4)), "—", "—"),
        ("Child mode off", _hex(yun.mode(0)), "—", "—"),
        ("Left schedule, 22:05 to 06:15", _hex(wire.mode_time(False, 22, 5, 6, 15)), "—", "—"),
        ("Right schedule, 22:05 to 06:15", _hex(wire.mode_time(True, 22, 5, 6, 15)), "—", "—"),
        ("Air fill, Mon/Wed/Sun at 22:30", _hex(yun.schedule(22, 30, (0, 2, 6), air_fill=True)), "—", "—"),
        ("Anti-snore, both", _hex(wire.snore(sides[0])), _hex(ldfy.snore_level(3)), _hex(wire.snore(sides[0]))),
        ("Anti-snore, separate sides", _hex(wire.snore(*sides)), "—", "—"),
        *((f"Wake, Mon/Sun at 06:30, level {value}", "—", _hex(fly.schedule(6, 30, (0, 6), level=value)), "—")
          for value in app.WAKE_LEVELS.values()),
    )))


def ecbed() -> str:
    return _block(_table(("ECBed control", "Example indexed write"), (
        ("Stop", _hex(ldfy.indexed(1, ldfy.INDEXED_STOP))),
        *((f"{name} to level 10", _hex(ldfy.indexed(2, ldfy.position(axis, 10))))
          for axis, name in enumerate(("Head", "Foot", "Right head"))),
        ("Lift targets", _hex(ldfy.indexed(2, ldfy.lift((7, 10, 7, 10))))),
        ("Firmness", _hex(ldfy.indexed(2, ldfy.firmness((25, 40, 45, 55))))),
        *((f"{name} ({scope})", _hex(ldfy.indexed(2, ldfy.preset(name, scope))))
          for name in (*app.SCREEN_PRESETS, "tv", "anti_snore")
          for scope in ldfy.PRESET_BASE if name != "anti_snore" or scope == "all"),
    )))


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "yzm-profiles", profiles),
    (GUIDE, "yzm-transport", transport),
    (GUIDE, "yzm-commands", commands),
    (GUIDE, "yzm-direct", direct),
    (GUIDE, "yzm-ecbed", ecbed),
    (GUIDE, "yzm-presets", presets),
    (GUIDE, "yzm-scoped-presets", scoped_presets),
)
