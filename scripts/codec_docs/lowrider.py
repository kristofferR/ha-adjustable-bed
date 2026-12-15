"""Render the LowRider profile and its complete C002 command set."""

from custom_components.adjustable_bed.codec import lowrider as codec
from custom_components.adjustable_bed.const import BED_TYPE_LOWRIDER
from custom_components.adjustable_bed.profiles import lowrider as app
from scripts.codec_docs._common import _block, _hex, _table

GUIDE = "docs/beds/lowrider.md"


def profile() -> str:
    ceiling = app.EXECUTION.hold_ceiling_ms
    assert ceiling is not None
    return _block(
        _table(
            ("Bed type", "Home Assistant tap", "Hold mode", "Hold ceiling", "Startup commands"),
            [
                (
                    f"`{BED_TYPE_LOWRIDER}`",
                    f"{app.TAP_MS} ms",
                    str(app.EXECUTION.hold),
                    f"{ceiling / 1000:g} s",
                    "None",
                )
            ],
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Service UUID", "Characteristic UUID", "Selection"),
            [
                (
                    f"Contains `{codec.SERVICE_FRAGMENT}`",
                    f"`{codec.WRITE}`",
                    "Last matching characteristic",
                )
            ],
        )
    )


def movements() -> str:
    return _block(
        _table(
            ("Hold control", "Press", "Release"),
            [
                (f"`{name}`", _hex(codec.frame(motion.press)), _hex(codec.frame(motion.release)))
                for name, motion in app.MOTIONS.items()
            ],
        ),
        f"A new lift press or preset interrupts a held lift with {_hex(codec.frame(codec.Key.RELEASE))}.",
    )


def presets() -> str:
    return _block(
        _table(
            ("Preset", "Frame", "Local wait before Flat"),
            [("Flat", _hex(codec.frame(codec.Key.FLAT)), "None")]
            + [
                (
                    key.name.replace("_", " ").capitalize(),
                    _hex(codec.frame(key)),
                    f"{delay / 1000:g} s",
                )
                for key, delay in app.FLAT_GUARD_MS.items()
            ],
        )
    )


def massage() -> str:
    return _block(
        _table(
            ("Level", "Setting", "Frame"),
            [
                (str(i), label, _hex(codec.frame(key)))
                for i, (label, key) in enumerate(
                    zip(("Off", "Low / On", "Medium", "High"), app.MASSAGE, strict=True)
                )
            ],
        )
    )


BLOCKS = [
    (GUIDE, "lowrider-profile", profile),
    (GUIDE, "lowrider-transport", transport),
    (GUIDE, "lowrider-movement", movements),
    (GUIDE, "lowrider-presets", presets),
    (GUIDE, "lowrider-massage", massage),
]
