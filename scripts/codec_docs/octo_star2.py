"""Render the Octo Star2 key table and the two profiles that send it."""

from custom_components.adjustable_bed.codec.octo_star2 import Key, key_frame
from custom_components.adjustable_bed.const import (
    BED_TYPE_OCTO,
    BED_TYPE_SWISS_SENSE,
    OCTO_STAR2_CHAR_UUID,
    OCTO_STAR2_SERVICE_UUID,
    OCTO_VARIANT_STAR2,
    get_motor_pulse_defaults,
)
from custom_components.adjustable_bed.profiles import swiss_sense as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/octo-star2.md"


def profiles() -> str:
    star2_count, star2_ms = get_motor_pulse_defaults(BED_TYPE_OCTO, OCTO_VARIANT_STAR2)
    count, _ = get_motor_pulse_defaults(BED_TYPE_SWISS_SENSE)
    return _block(_table(
        ("Profile", "Bed type", "Refresh", "Tap", "Light key"),
        [
            ("Octo Remote Star2", f"`{BED_TYPE_OCTO}`, variant `{OCTO_VARIANT_STAR2}`",
             f"{star2_ms} ms", f"{star2_count} frames", "Not sent"),
            ("Spirit Adaptix and Swiss Sense", f"`{BED_TYPE_SWISS_SENSE}`",
             f"{app.REFRESH_MS} ms", f"{count} frames", "One frame per press"),
        ],
    ))


def transport() -> str:
    return _block(_table(
        ("Role", "UUID", "Used by"),
        [
            ("Control service", f"`{OCTO_STAR2_SERVICE_UUID}`", "Both"),
            ("Write characteristic", f"`{OCTO_STAR2_CHAR_UUID}`", "Star2 by name; the two apps write every writable characteristic of the service"),
            ("Notify characteristic", f"`{app.NOTIFY}`", "Spirit Adaptix and Swiss Sense, in any service"),
            ("Immediate Alert service", f"`{app.ALERT_SERVICE}`", "Spirit Adaptix and Swiss Sense, when present"),
        ],
    ))


def keys() -> str:
    return _block(_table(
        ("Key", "Code", "Frame"),
        ((key.name.replace("_", " ").capitalize(), f"`{key:02X}`", _hex(key_frame(key))) for key in Key),
    ))


BLOCKS: list[Block] = [
    (GUIDE, "octo-star2-profiles", profiles),
    (GUIDE, "octo-star2-transport", transport),
    (GUIDE, "octo-star2-keys", keys),
]
