"""Adaptiq Sleep command, feedback and calculation tables."""

from custom_components.adjustable_bed.codec import adaptiq as wire
from custom_components.adjustable_bed.profiles import adaptiq as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/adaptiq.md"


def bed_types() -> dict[str, tuple[str, ...]]:
    return {profile.key: ("adaptiq",) for profile in app.PROFILES.values()}


def profiles() -> str:
    return _block(
        _table(
            ("Profile", "Bed type", "Advertised service", "Visible zones", "Zone spacing"),
            (
                (
                    profile.key,
                    "`adaptiq`",
                    f"`{service}`",
                    str(profile.visible_zones),
                    f"{profile.interval_ms} ms",
                )
                for profile, service in (
                    (app.ADAPTIQ, app.ADVERTISED_SERVICE),
                    (app.ADAPTIQ_V2, app.ADVERTISED_SERVICE_V2),
                )
            ),
        ),
        _table(
            ("Adjustment", "Zone 1", "Zone 2", "Zone 3", "Zone 4", "Zone 5"),
            (
                (f"{kind} {name}", *map(str, values))
                for kind, cases in (("Posture", app.POSTURES), ("Body", app.BODIES))
                for name, values in cases.items()
            ),
        ),
    )


def commands() -> str:
    rows = [
        *((f"Zone {i} at 0.5", wire.target(i, 0.5)) for i in range(1, 6)),
        *(
            (name.replace("_", " ").capitalize(), wire.play(i, None))
            for i, name in enumerate(app.MODES)
        ),
        *((f"{minutes} minutes", wire.duration(minutes)) for minutes in app.DURATIONS),
        *((f"Intensity {level}", wire.intensity(level)) for level in app.INTENSITIES),
        *(
            (f"{name.capitalize()} preset", wire.slot(name, (0.3, 0.4, 0.5, 0.6, 0.7)))
            for name in wire.SLOTS
        ),
        *((f"Clear {name}", wire.slot(name, wire.EMPTY)) for name in wire.SLOTS),
        *(
            (f"Detection {'on' if enabled else 'off'}", wire.detection(enabled))
            for enabled in (False, True)
        ),
    ]
    return _block(
        _table(
            ("Control", "Characteristic", "Value"),
            ((name, f"`{w.uuid}`", _hex(w.data)) for name, w in rows),
        ),
        _table(
            ("Firmness", "Value for any target"),
            ((str(level), _hex(wire.target(1, level).data)) for level in app.LEVELS),
        ),
    )


def responses() -> str:
    rows = [
        *((f"Zone {i} current", uuid, "Float") for i, uuid in enumerate(wire.CURRENT, 1)),
        *((f"Zone {i} target", uuid, "Float") for i, uuid in enumerate(wire.TARGET, 1)),
        ("Adjusting", wire.ACTIVE, "First byte equals one"),
        ("Current relaxation", wire.MODE, "Signed byte"),
        ("Duration", wire.DURATION, "Signed 32-bit milliseconds"),
        ("Intensity", wire.INTENSITY, "Float"),
        ("Progress", wire.PROGRESS, "Float fraction"),
        *(
            (f"{name.capitalize()} preset", uuid, "Five floats")
            for name, uuid in wire.SLOTS.items()
        ),
        ("Detection", wire.DETECTION, "First byte equals one"),
        ("Detection result", wire.RESULT, "Opaque signed byte"),
        ("Error flags", wire.ERRORS, "Signed 64-bit mask"),
        ("Warning flags", wire.WARNINGS, "Signed 64-bit mask"),
        ("Serial number", wire.SERIAL, "Private Latin-1 string"),
        ("Firmware version", wire.FIRMWARE, "Latin-1 string"),
    ]
    return _block(
        _table(
            ("Reading", "Characteristic", "Format"),
            ((label, f"`{uuid}`", fmt) for label, uuid, fmt in rows),
        ),
        _table(
            ("Mask", "Bit", "Meaning"),
            (
                ("Error" if uuid == wire.ERRORS else "Warning", str(i), name.replace("_", " "))
                for uuid, flags in wire.FLAGS.items()
                for i, name in enumerate(flags)
            ),
        ),
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "adaptiq-profiles", profiles),
    (GUIDE, "adaptiq-commands", commands),
    (GUIDE, "adaptiq-responses", responses),
)
