"""AI MATTRESS model groups, connection and control examples."""

from datetime import time

from custom_components.adjustable_bed.beds.ai_mattress import protocol
from custom_components.adjustable_bed.beds.sensai import protocol as common
from custom_components.adjustable_bed.profiles import ai_mattress as app
from custom_components.adjustable_bed.profiles import sensai as shared

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/stareep.md"


def profiles() -> str:
    groups: dict[tuple[str, str, str], list[str]] = {}
    for model in (*app.MODELS, "L22", "sofa", "MM", "NEX"):
        p = app.identify(model)
        assert p
        features = [
            feature
            for enabled, feature in (
                (p.motors, "Motion"),
                (p.heat, "Heat"),
                (p.rates or p.pad, "Heart and breathing rates"),
                (p.knead, "Kneading"),
                (p.vibration, "Vibration"),
                (p.pad, "Water pad"),
                (p.model == "sofa", "Sofa"),
                (p.alarms, "Alarms"),
            )
            if enabled
        ]
        key = (
            "Linked or separate" if p.pad else ", ".join(p.sides),
            "1" if model == "L22" else str(len(p.zones)) if p.zones else "None",
            ", ".join(features) or "Firmness only",
        )
        groups.setdefault(key, []).append(model)
    return _block(
        "### AI MATTRESS models",
        _table(
            ("Model token", "Sides", "Firmness zones per side", "Other controls and readings"),
            ((", ".join(names), *key) for key, names in groups.items()),
        ),
        _table(
            ("AI MATTRESS connection", "Value"),
            (
                ("Scan prefixes", ", ".join(f"`{p}`" for p in app.SCAN_PREFIXES)),
                ("Service", f"`{shared.SERVICE}`"),
                ("Write", f"`{shared.WRITE}`"),
                ("Notify or indicate", f"`{shared.NOTIFY}`"),
                ("After subscription", "Settings then versions"),
                ("Second settings query", f"{app.REFRESH_DELAY} s"),
                ("Setting feedback guard", f"{shared.SETTING_PENDING} s"),
                ("Pad feedback guard", f"{shared.PAD_PENDING} s"),
                ("Pad timer guard", f"{app.TIMER_GUARD:g} s"),
                ("Plan expectation", f"{app.PLAN_PENDING} s"),
                ("Curve delay", f"{app.CURVE_DELAY * 1000:g} ms"),
                ("Test arming and result delays", f"{app.TEST_DELAY} s each"),
            ),
        ),
    )


def commands() -> str:
    rows = [
        ("Refresh settings", common.SETTINGS),
        ("Refresh versions", common.VERSIONS),
        ("Enable child lock", common.child_lock(True)),
        ("Left automatic firmness", common.air("left", 0, 1)),
        ("Left calming massage", common.knead("left", 0, 1)),
        (
            "Right foot level 10 with three motors",
            protocol.message(protocol.motor("right", "foot", 10, 3)),
        ),
        (
            "Right foot level 10 with four motors",
            protocol.message(protocol.motor("right", "foot", 10, 4)),
        ),
        ("Left flat timer, 30 minutes", protocol.message(protocol.partial(128, 6, 0, 30))),
        ("Left tile 1 at 32 °C", protocol.message(protocol.manual_heat(16, 32))),
        ("Left tile 1 for 30 minutes", protocol.message(protocol.manual_heat(16, minutes=30))),
        (
            "Left tile 1 schedule, daily 22:00 to 07:00",
            protocol.message(protocol.schedule(16, True, time(22), time(7), 127, 33, 32)),
        ),
        ("Left L22 at 50", protocol.message(protocol.pressure(98, 1, {0: 50}))),
        (
            "Left pad curve, first slot",
            protocol.message(b"\xf0" + protocol.curve(1, [22, 25.3, 24])),
        ),
    ]
    rows.extend(
        (f"Left {name}", common.paired(83, "left", code)) for name, code in shared.PRESETS.items()
    )
    for index, modes in enumerate(app.SOFA_MODES):
        for mode, code in modes.items():
            group = ("support", "electric")[index]
            rows.append(
                (
                    f"Sofa {group} {mode.replace('_', ' ')}",
                    protocol.message(protocol.partial(243, 2, index, code)),
                )
            )
    return _block(
        "#### AI MATTRESS commands",
        _table(
            ("Control", "Complete example write"), ((name, _hex(packet)) for name, packet in rows)
        ),
        _table(
            ("Format", "Zones per side", "Set left waist to 50"),
            (
                (
                    f"`{op:02X}`",
                    str(count),
                    _hex(protocol.message(protocol.pressure(op, count, {index: 50}))),
                )
                for op in (98, 139)
                for count, index in ((3, 1), (6, 2))
            ),
        ),
    )


BLOCKS: list[Block] = [
    (GUIDE, "ai-mattress-profiles", profiles),
    (GUIDE, "ai-mattress-commands", commands),
]
