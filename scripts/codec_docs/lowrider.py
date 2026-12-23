"""Render the LowRider key frame's profiles, transports and complete command sets."""

from custom_components.adjustable_bed.codec import lowrider as codec
from custom_components.adjustable_bed.const import BED_TYPE_LOWRIDER
from custom_components.adjustable_bed.profiles import kingtronic
from custom_components.adjustable_bed.profiles import lowrider as app
from custom_components.adjustable_bed.profiles.kingtronic import KINGTRONIC
from custom_components.adjustable_bed.profiles.power_bob_plus import POWER_BOB_PLUS
from scripts.codec_docs._common import _block, _hex, _table

GUIDE = "docs/beds/lowrider.md"


def profile() -> str:
    ceiling = app.EXECUTION.hold_ceiling_ms
    assert ceiling is not None
    return _block(
        _table(
            (
                "Bed type",
                "Home Assistant tap",
                "Hold mode",
                "Hold ceiling",
                "Wait after each frame",
                "Startup commands",
            ),
            [
                (
                    f"`{bed_type}`",
                    f"{app.TAP_MS} ms",
                    str(app.EXECUTION.hold),
                    f"{ceiling / 1000:g} s",
                    f"{gap_ms} ms" if gap_ms else "None",
                    "None",
                )
                for bed_type, gap_ms in (
                    (BED_TYPE_LOWRIDER, 0),
                    (KINGTRONIC.key, KINGTRONIC.write_gap_ms),
                    (POWER_BOB_PLUS.key, POWER_BOB_PLUS.write_gap_ms),
                )
            ],
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Bed types", "Service UUID", "Characteristic UUID", "Selection"),
            [
                (
                    f"`{BED_TYPE_LOWRIDER}`, `{POWER_BOB_PLUS.key}`",
                    f"Contains `{codec.SERVICE_FRAGMENT}`",
                    f"`{codec.WRITE}`",
                    "Last matching characteristic",
                ),
                (
                    f"`{KINGTRONIC.key}`",
                    f"`{kingtronic.CONTROL_SERVICE}`",
                    "Not checked",
                    f"By position: characteristic {kingtronic.NOTIFY_INDEX + 1} notifies, "
                    f"characteristic {kingtronic.WRITE_INDEX + 1} is written",
                ),
            ],
        )
    )


def movements() -> str:
    return _block(
        _table(
            ("Hold control", "Press", "Release"),
            [
                (f"`{name}`", _hex(codec.frame(motion.press)), _hex(codec.frame(motion.releases[0])))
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


def remote(profile: app.KeyRemote) -> str:
    return _block(
        _table(
            ("Control", "Press", "Release"),
            [
                (
                    f"`{name}`",
                    _hex(codec.frame(press.press)),
                    ", then ".join(_hex(codec.frame(code)) for code in press.releases) or "None",
                )
                for name, press in profile.controls.items()
            ],
        )
    )


BLOCKS = [
    (GUIDE, "lowrider-profile", profile),
    (GUIDE, "lowrider-transport", transport),
    (GUIDE, "lowrider-movement", movements),
    (GUIDE, "lowrider-presets", presets),
    (GUIDE, "lowrider-massage", massage),
    (GUIDE, "kingtronic-commands", lambda: remote(KINGTRONIC)),
    (GUIDE, "power-bob-plus-commands", lambda: remote(POWER_BOB_PLUS)),
]
