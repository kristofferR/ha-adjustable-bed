"""SensAI's name gates, Bluetooth roles and commands over the shared MI carrier."""

from datetime import datetime, time

from custom_components.adjustable_bed.beds.sensai import protocol
from custom_components.adjustable_bed.profiles import sensai as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/stareep.md"


def profiles() -> str:
    groups: dict[tuple[str, str, str], list[str]] = {}
    for name in (*sorted(app.MODELS), "MM", "H-other"):
        profile = app.identify(name)
        assert profile
        features = [
            feature
            for enabled, feature in (
                (profile.motors, "Motion"),
                (profile.heat, "Warmth"),
                (profile.rates, "Heart and breathing rates"),
                (profile.knead, "Kneading"),
                (profile.vibration, "Vibration"),
                (profile.pad, "Water pad"),
                (profile.alarms, "Alarms"),
            )
            if enabled
        ]
        key = (
            ", ".join(profile.sides),
            str(len(profile.zones)) if profile.zones else "None",
            ", ".join(features),
        )
        groups.setdefault(key, []).append(
            "Other H, M or D name" if profile.model == "other" else name
        )
    return _block(
        "### SensAI models",
        _table(
            ("Bluetooth token", "Sides", "Firmness zones per side", "Other controls and readings"),
            ((", ".join(names), *key) for key, names in groups.items()),
        ),
        _table(
            ("SensAI connection", "Value"),
            (
                ("Service", f"`{app.SERVICE}`"),
                ("Write and read", f"`{app.WRITE}`"),
                ("Notifications", f"`{app.NOTIFY}`"),
                ("Settings after subscribing", f"{app.SETTLE_SECONDS * 1000:g} ms"),
                ("Version query after startup", f"{app.VERSION_DELAY} s"),
                ("Clock after enabling an alarm", f"{app.CLOCK_DELAY} s"),
                ("Ignore water pad updates after changes", f"{app.PAD_PENDING} s"),
                ("Ignore child lock updates after changes", f"{app.SETTING_PENDING} s"),
                ("Motor, preset, air mode, intensity or kneading feedback", f"Until echo or {app.SETTING_PENDING} s"),
            ),
        ),
    )


def commands() -> str:
    common = [
        ("Refresh settings", protocol.SETTINGS),
        ("Refresh versions", protocol.VERSIONS),
        ("Set clock at local 2026-01-02 03:04:05", protocol.clock(datetime(2026, 1, 2, 3, 4, 5))),
        ("Disable child lock", protocol.child_lock(False)),
        ("Enable child lock", protocol.child_lock(True)),
        *(
            (f"{label} {axis} travel limit", protocol.limit(op, index))
            for axis, index in app.LIMIT_AXES.items()
            for label, op in app.LIMIT_ACTIONS.items()
        ),
        ("Reset all travel limits", protocol.RESET_LIMITS),
    ]
    sided = []
    for i, side in enumerate(app.SIDES):
        sided.append(
            [
                *(
                    (label, protocol.paired(0x53, side, code))
                    for label, code in app.PRESETS.items()
                ),
                *(
                    (f"{axis.title()} to level 10", protocol.motor(side, axis, 10))
                    for axis in ("head", "foot")
                ),
                *(
                    (f"Intensity, {option}", protocol.paired(0x75, side, index))
                    for index, option in enumerate(app.INTENSITY)
                ),
                (
                    "Sleep from 22:15 to 07:30",
                    protocol.sleep_window(side, time(22, 15), time(7, 30)),
                ),
                (
                    "First alarm on at 06:30 on weekdays, two off",
                    protocol.alarms(side, bytes((1, 6, 30, 31)) + bytes(8)),
                ),
                ("Automatic firmness on", protocol.air(side, 0, 1)),
                *(
                    (f"Air mode, {option}", protocol.air(side, 1, index))
                    for index, option in enumerate(app.AIR_MODES)
                ),
                ("Anti-snore on", protocol.air(side, 2, 1)),
                *(
                    (f"Warm zone {j + 1} at 32 °C for 60 minutes", protocol.warmth(tile, 32, 60))
                    for j, tile in enumerate(app.HEAT_ZONES[i])
                ),
                ("Calm on", protocol.knead(side, 0, 1)),
                *(
                    (f"Kneading, {mode}", protocol.knead(side, 4, index))
                    for index, mode in enumerate(app.KNEAD_MODES)
                ),
                ("Vibration on at level 3", protocol.knead(side, 8, 1, 3)),
                ("Vibration level 3", protocol.knead(side, 10, 3)),
                ("Pad on", protocol.paired(0xE0, side, 1)),
                ("Pad target 26 °C", protocol.pad(0xE1, side, 26)),
                *(
                    (f"Pad, {mode}", protocol.pad(0xE2, side, index))
                    for index, mode in enumerate(app.PAD_MODES, 1)
                ),
                ("Pad timer 60 minutes", protocol.pad(0xE3, side, 60)),
                ("Pad heating", protocol.paired(0xE5, side, 1)),
                ("Pad cooling", protocol.paired(0xE5, side, 0)),
            ]
        )
    return _block(
        "#### SensAI control ranges",
        _table(
            ("Control", "Minimum", "Maximum", "Step"),
            (
                (label, str(bounds.minimum), str(bounds.maximum), str(bounds.step))
                for label, bounds in (
                    ("Head and foot level", app.MOTOR_LEVEL),
                    ("Manual firmness", app.FIRMNESS),
                    ("Warm tile temperature (°C)", app.TILE_TEMPERATURE),
                    ("Vibration level", app.VIBRATION_LEVEL),
                    ("MM water pad temperature (°C)", app.PAD_TEMPERATURE),
                    ("Warm tile and MM water pad timers (minutes)", app.TIMER_MINUTES),
                )
            ),
        ),
        "#### SensAI settings and travel limits",
        _table(("Action", "Write"), ((label, _hex(frame)) for label, frame in common)),
        "#### SensAI side controls",
        _table(
            ("Action", "Left write", "Right write"),
            (
                (label.replace("_", " "), _hex(left), _hex(right))
                for (label, left), (_, right) in zip(*sided, strict=True)
            ),
        ),
        "#### SensAI firmness",
        _table(
            ("Volume report", "Zones per side", "Set left waist to 25"),
            (
                (f"`{op:02X}`", str(count), _hex(protocol.firmness(op, count, {waist}, 25)))
                for op in (0x62, 0x8B)
                for count, waist in ((3, 1), (6, 2))
            ),
        ),
    )


BLOCKS: list[Block] = [(GUIDE, "sensai-profiles", profiles), (GUIDE, "sensai-commands", commands)]
