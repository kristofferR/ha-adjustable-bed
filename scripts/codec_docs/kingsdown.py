"""Kingsdown SleepSmart device and command tables, in the Air-Pedic codec guide."""

from custom_components.adjustable_bed.codec import air_pedic as air
from custom_components.adjustable_bed.profiles.kingsdown import (
    FIRMNESS_PRESETS,
    PROFILES,
    PUMP,
    ROUTES,
)
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/air-pedic.md"
_LEVELS = {"massage_head", "massage_foot"}


def bed_types() -> dict[str, tuple[str, ...]]:
    return dict.fromkeys(ROUTES, ("kingsdown",))


def devices() -> str:
    rows = [(ROUTES[PUMP.key], "Firmness only", f"`{PUMP.service}`", f"`{PUMP.write}`", "")]
    for key, profile in PROFILES.items():
        repeat = "Once" if profile.repeat_ms is None else f"Every {profile.repeat_ms} ms"
        rows.append(
            (
                ROUTES[key],
                ", ".join(profile.axes),
                f"`{profile.service}`",
                f"`{profile.write}`",
                repeat,
            )
        )
    return _block(
        _table(("Device", "Motion", "Service", "Write characteristic", "Held direction"), rows)
    )


def pump() -> str:
    rows = []
    for side in air.SIDES:
        for name, op in (("Read", air.PRESSURE), ("Reserve", air.RESERVE), ("Stop", air.STOP)):
            rows.append((side, name, _hex(air.anm(4, op, side))))
        for name, level in FIRMNESS_PRESETS.items():
            target = air.Pressure(level, level)
            label = name.replace("_", "/").capitalize()
            rows.append((side, f"{label} ({level})", _hex(air.anm(4, air.TARGET, side, target))))
        rows.append(
            (side, "Middle 20, ends 30", _hex(air.anm(4, air.TARGET, side, air.Pressure(20, 30))))
        )
    return _block(_table(("Side", "Action", "Frame"), rows))


def bases() -> str:
    keys = tuple(dict.fromkeys(action for p in PROFILES.values() for action in p.codes))
    return _block(
        "Massage levels are shown at 5 for the Reverie base.",
        _table(
            ("Control", *(ROUTES[key] for key in PROFILES)),
            (
                (
                    action,
                    *(
                        _hex(profile.frame(action, 5 if action in _LEVELS else 0)[1])
                        if action in profile.codes
                        else "No"
                        for profile in PROFILES.values()
                    ),
                )
                for action in keys
            ),
        ),
    )


BLOCKS: tuple[Block, ...] = (
    (GUIDE, "kingsdown-devices", devices),
    (GUIDE, "kingsdown-pump", pump),
    (GUIDE, "kingsdown-bases", bases),
)
