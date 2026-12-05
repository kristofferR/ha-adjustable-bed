"""Generated Stareep FI and MI command and model tables."""

from custom_components.adjustable_bed.codec import stareep_mi as mi
from custom_components.adjustable_bed.profiles import stareep as app
from custom_components.adjustable_bed.profiles import stareep_106 as app106

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/stareep.md"


def profiles() -> str:
    axes = dict.fromkeys(app.CHOICES, "Back, legs")
    axes.update(dict.fromkeys(app.FI_EXTRA_MOTORS, "Back, legs, head, waist"))
    axes[app.THERMAL_MODEL] = "Left and right temperature zones"
    return _block(
        _table(
            ("Model", "Variant", "Axes or zones"),
            ((name, f"`{variant}`", axes[variant]) for variant, name in app.CHOICES.items()),
        ),
        _table(
            (
                "Route",
                "Settle after subscription",
                "Tap before release",
                "Release delay",
                "Write mode",
            ),
            (
                (
                    "FI",
                    f"{app.NOTIFY_SETTLE_MS} ms",
                    f"{app.TAP_MS} ms",
                    f"{app.FI_RELEASE_MS} ms",
                    "Write without response",
                ),
                (
                    "MI motor base",
                    f"{app.NOTIFY_SETTLE_MS} ms",
                    f"{app.TAP_MS} ms",
                    "Immediate",
                    f"Write without response, {mi.WRITE_SIZE} bytes",
                ),
                (
                    "MI 70",
                    f"{app.NOTIFY_SETTLE_MS} ms",
                    "N/A",
                    "N/A",
                    f"Write without response, {mi.WRITE_SIZE} bytes",
                ),
            ),
        ),
    )


def commands() -> str:
    axes = {1: "head", 2: "back", 3: "legs", 4: "waist"}
    return _block(
        "#### FI commands",
        _table(
            ("Command", "Frame"),
            (
                (label, _hex(frame))
                for label, frame in (
                    *(
                        (control.replace("_", " ").capitalize(), frame)
                        for control, frame in app.FI_MOVEMENT.items()
                    ),
                    ("STOP", app.FI_STOP),
                    ("Flat", app.FI_FLAT),
                    ("Zero gravity", app.FI_ZERO_G),
                    ("TV", app.FI_TV),
                    ("Anti-snore position", app.FI_ANTI_SNORE),
                    *app.FI_QUICK_SCENES.values(),
                    *(
                        (f"Night light, {option}", frame)
                        for option, frame in app.FI_LIGHT_TIMERS.items()
                    ),
                    ("Night light off", app.FI_LIGHT_OFF),
                    ("Query night light", app.FI_LIGHT_QUERY),
                    *(
                        (f"Night light {n * 10}%", frame)
                        for n, frame in enumerate(app.FI_LIGHT_LEVELS)
                    ),
                    ("Child lock on", app.FI_CHILD_LOCK[True]),
                    ("Child lock off", app.FI_CHILD_LOCK[False]),
                    ("Query child lock", app.FI_CHILD_LOCK_QUERY),
                    ("Motion-activated light on", app.FI_SENSOR_LIGHT[True]),
                    ("Motion-activated light off", app.FI_SENSOR_LIGHT[False]),
                    ("Query motion-activated light", app.FI_SENSOR_LIGHT_QUERY),
                    ("Query massage", app.FI_MASSAGE_QUERY),
                    ("Sleep massage on", app.FI_SLEEP_MASSAGE_WRITES[True]),
                    ("Sleep massage off", app.FI_SLEEP_MASSAGE_WRITES[False]),
                    ("Query sleep massage", app.FI_SLEEP_MASSAGE_QUERY),
                    ("Query FI firmware", app.FI_VERSION_QUERY),
                    ("Query Sleep aid rate", app.FI_RATE_QUERY),
                    *((f"Sleep aid rate, {rate}", frame) for rate, frame in app.FI_RATE_WRITES.items()),
                    (
                        "Wake alarm at 07:30 with buzzer",
                        app.fi_alarm(
                            enabled=True, hour=7, minute=30, weekdays=(),
                            wake_action="none", massage=False, buzzer=True,
                        ),
                    ),
                    *(
                        (f"Massage for {minutes} min", frame)
                        for minutes, frame in app.FI_MASSAGE_TIMERS.items()
                    ),
                    *(
                        (f"{name} massage level {level}", frame)
                        for name, zone in (("Back", "head"), ("Leg", "foot"))
                        for level, frame in enumerate(app.FI_MASSAGE_FORCE[zone])
                    ),
                    *(
                        (f"Massage frequency {index}", frame)
                        for index, frame in enumerate(app.FI_MASSAGE_FREQUENCY, start=1)
                    ),
                    ("Query anti-snore module", app.FI_SNORE_QUERY),
                    *(
                        (
                            f"Anti-snore {mode.replace('_', ' ')}, {sensitivity} sensitivity",
                            app.fi_snore_settings(mode, sensitivity),
                        )
                        for mode in app.SNORE_MODES
                        for sensitivity in app.SNORE_SENSITIVITY
                    ),
                    *(
                        (
                            f"Anti-snore {mode.replace('_', ' ')} with module unplugged",
                            app.fi_snore_settings(mode, None),
                        )
                        for mode in app.SNORE_MODES
                    ),
                )
            ),
        ),
        "#### FI scenes",
        _table(
            ("Scene", "Pre-frames", "Targets in order", "Delay after each target"),
            (
                (
                    scene.label,
                    ", ".join(_hex(frame) for frame in scene.before),
                    ", ".join(f"{axes[axis]} {angle}°" for axis, angle in scene.angles),
                    f"{scene.angle_delay_ms:,} ms",
                )
                for scene in app.FI_SCENES.values()
            ),
        ),
        "#### MI commands",
        _table(
            ("Command", "Frame"),
            (
                (label, _hex(frame))
                for label, frame in (
                    ("Query motor base", mi.BASE_QUERY),
                    *(
                        (f"{motor} {motion.name.lower()}", mi.motor(slot, motion))
                        for slot, motor in enumerate(("Back", "Legs"))
                        for motion in mi.Motion
                    ),
                    ("Flat", mi.recall(mi.Preset.FLAT)),
                    ("Zero gravity", mi.recall(mi.Preset.ZERO_G)),
                    ("Cradle sleep", mi.recall(mi.Preset.CRADLE_SLEEP)),
                    ("Stretch raise", mi.STRETCH_RAISE),
                    ("Stretch flat", mi.STRETCH_FLAT),
                    ("Stretch STOP", mi.STRETCH_STOP),
                    (
                        "MI30 night light at 1% for 15 minutes",
                        mi.night_light(
                            True, app.MI_NIGHT_MIN_ON_LEVEL, app.MI_LIGHT_TIMERS["15 min"]
                        ),
                    ),
                    ("MI30 night light at 73% for 4 hours", mi.night_light(True, 73, 240)),
                    ("MI30 night light off", mi.night_light(False, 0, 0)),
                    ("MI30 Lullaby sync on", mi.lullaby_settings({mi.LullabyField.SYNC: 1})),
                    ("MI30 Lullaby sync off", mi.lullaby_settings({mi.LullabyField.SYNC: 0})),
                    ("MI30 standard lullaby settings", mi.LULLABY_STANDARD),
                    ("MI 70 query temperature zones", mi.THERMAL_QUERY),
                    (
                        "MI 70 left temperature control on",
                        mi.thermal_power(mi.ThermalSide.LEFT, True),
                    ),
                    (
                        "MI 70 right temperature control off",
                        mi.thermal_power(mi.ThermalSide.RIGHT, False),
                    ),
                    ("MI 70 right target 32.9 °C", mi.thermal_target(mi.ThermalSide.RIGHT, 32.9)),
                    ("MI 70 left Turbo", mi.thermal_adjustment(mi.ThermalSide.LEFT, mi.ThermalAdjustment.TURBO)),
                    ("MI 70 right Turbo", mi.thermal_adjustment(mi.ThermalSide.RIGHT, mi.ThermalAdjustment.TURBO)),
                )
            ),
        ),
    )


def app_106() -> str:
    fixed = (
        ("FI", "TV", app106.FI_TV),
        ("FI", "Anti-snore", app106.FI_ANTI_SNORE),
        *(("FI", label, frame) for label, frame in app106.FI_QUICK_SCENES.values()),
        *(("FI", label, frame) for label, frame in app106.FI_SETTINGS.values()),
        ("MI", "TV", app106.MI_TV),
        *(("MI", label, frame) for label, frame in app106.MI_SCENES.values()),
    )
    return _block(
        _table(("Route", "Action", "Frame"), ((family, label, _hex(frame)) for family, label, frame in fixed)),
        _table(("FI scene", "Back", "Legs", "Waist", "Head"),
               ((scene.label, *(f"{degrees}°" for degrees in scene.targets))
                for scene in app106.FI_ANGLE_SCENES.values())),
    )


BLOCKS: list[Block] = [(GUIDE, "stareep-profiles", profiles), (GUIDE, "stareep-commands", commands), (GUIDE, "stareep-106", app_106)]
