"""Render the Octo Star2 key table and the profiles that send it."""

from custom_components.adjustable_bed.codec.octo_star2 import Key, key_frame
from custom_components.adjustable_bed.const import (
    BED_TYPE_OCTO,
    BED_TYPE_OCTO_INTELLIGENT_HOME,
    BED_TYPE_PMT,
    BED_TYPE_SWISS_SENSE,
    OCTO_STAR2_CHAR_UUID,
    OCTO_STAR2_SERVICE_UUID,
    OCTO_VARIANT_STAR2,
    get_motor_pulse_defaults,
)
from custom_components.adjustable_bed.profiles import pmt
from custom_components.adjustable_bed.profiles import swiss_sense as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/octo-star2.md"


def _key_label(key: Key) -> str:
    return key.name.replace("_", " ").capitalize()


def profiles() -> str:
    star2_count, star2_ms = get_motor_pulse_defaults(BED_TYPE_OCTO, OCTO_VARIANT_STAR2)
    swiss_count, _ = get_motor_pulse_defaults(BED_TYPE_SWISS_SENSE)
    oih_count, _ = get_motor_pulse_defaults(BED_TYPE_OCTO_INTELLIGENT_HOME)
    pmt_count, _ = get_motor_pulse_defaults(BED_TYPE_PMT)
    return _block(_table(
        ("Profile", "Bed type", "Refresh", "Tap", "Light key"),
        [
            ("Octo Remote Star2", f"`{BED_TYPE_OCTO}`, variant `{OCTO_VARIANT_STAR2}`",
             f"{star2_ms} ms", f"{star2_count} frames", "Not sent"),
            ("Spirit Adaptix and Swiss Sense", f"`{BED_TYPE_SWISS_SENSE}`",
             f"{app.SWISS_SENSE.refresh_ms} ms", f"{swiss_count} frames", "One frame per press; repeats while held"),
            ("OCTO-Intelligent Home", f"`{BED_TYPE_OCTO_INTELLIGENT_HOME}`",
             f"{app.OCTO_INTELLIGENT_HOME.refresh_ms} ms", f"{oih_count} frames", "One frame per press (tap only)"),
            ("PMT (SMART CONTROL)", f"`{BED_TYPE_PMT}`",
             f"{pmt.REFRESH_MS} ms", f"{pmt_count} frames", "One frame per press (tap only)"),
        ],
    ))


def transport() -> str:
    return _block(_table(
        ("Role", "UUID", "Used by"),
        [
            ("Control service", f"`{OCTO_STAR2_SERVICE_UUID}`", "All profiles"),
            ("Write characteristic", f"`{OCTO_STAR2_CHAR_UUID}`", "Star2 by name; the apps write every writable characteristic of the service"),
            ("Notify characteristic", f"`{app.NOTIFY}`", "Spirit Adaptix, Swiss Sense, OCTO-Intelligent Home and PMT, in any service"),
            ("Firmware revision characteristic", f"`{app.FIRMWARE_CHAR}`", "OCTO-Intelligent Home, read on connect before notifications when present"),
            ("Immediate Alert service", f"`{app.ALERT_SERVICE}`", "Spirit Adaptix, Swiss Sense, OCTO-Intelligent Home and PMT, when present"),
        ],
    ))


def keys() -> str:
    return _block(_table(
        ("Key", "Code", "Frame"),
        ((_key_label(key), f"`{key:02X}`", _hex(key_frame(key))) for key in Key),
    ))


def pmt_layouts() -> str:
    axis_names = {"back": "Back", "legs": "Legs", "back_legs": "Back + legs"}
    rows = []
    for key, layout in pmt.LAYOUTS.items():
        controls = ", ".join(
            f"**{axis_names[axis]}** (`{up:02X}` / `{down:02X}`)"
            for axis, (up, down) in layout.motors.items()
        )
        default_note = " (default)" if key == pmt.DEFAULT_LAYOUT else ""
        rows.append((f"`{key}`{default_note}", layout.label, f"{controls}, **Toggle light** (`{Key.LIGHT:02X}`)"))
    return _block(_table(("Layout", "Setup choice", "Controls (open / close)"), rows))


BLOCKS: list[Block] = [
    (GUIDE, "octo-star2-profiles", profiles),
    (GUIDE, "octo-star2-transport", transport),
    (GUIDE, "octo-star2-keys", keys),
    (GUIDE, "octo-star2-pmt-layouts", pmt_layouts),
]
