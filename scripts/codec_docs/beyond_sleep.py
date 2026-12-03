"""Generate references from the Beyond Sleep codecs and profile."""

from custom_components.adjustable_bed.codec import okin_5a, vibra_sonic
from custom_components.adjustable_bed.const import DEVICE_INFO_CHARS, DEVICE_INFO_SERVICE_UUID
from custom_components.adjustable_bed.profiles import beyond_sleep as app

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/beyond-sleep.md"


def gatt() -> str:
    base = app.BASE_TRANSPORT
    accessory = app.ACCESSORY_TRANSPORT
    return _block(_table(
        ("Receiver", "Role", "Service", "Characteristic"),
        (
            ("Base", "Write", base.service_uuid, base.write_uuid),
            ("Base", "Subscribe", base.service_uuid, base.notify_uuid),
            ("Base", "Software revision", DEVICE_INFO_SERVICE_UUID, DEVICE_INFO_CHARS["software_revision"]),
            ("Base", "Manufacturer", DEVICE_INFO_SERVICE_UUID, DEVICE_INFO_CHARS["manufacturer_name"]),
            ("Mattress", "Write", accessory.service_uuid, accessory.write_uuid),
            ("Mattress", "Subscribe", accessory.service_uuid, accessory.notify_uuid),
        ),
    ))


def base_frames() -> str:
    wake = _hex(okin_5a.WAKE)
    return _block(_table(
        ("Action", "5A", "N-frame"),
        (
            ("Startup", wake, wake),
            *(
                (key.replace("_", " "), _hex(value.frame(app.BaseDialect.OPCODE)),
                 _hex(value.frame(app.BaseDialect.MASK)))
                for key, value in app.BASE_KEYS.items()
            ),
        ),
    ))


def vibration_frames() -> str:
    return _block(_table(
        ("Action", "Frame"),
        ((key.replace("_", " "), _hex(vibra_sonic.command(word)))
         for key, word in app.ACCESSORY_KEYS.items()),
    ))


def timing() -> str:
    return _block(_table(
        ("Operation", "Timing"),
        (
            ("Base manufacturer read timeout", f"{app.MANUFACTURER_TIMEOUT_S} s"),
            ("Base held refresh", f"{app.BASE_REFRESH_MS} ms"),
            ("Base memory chord", f"{app.MEMORY_CHORD_MS} ms"),
            ("Vibration long-press threshold", f"{app.ACCESSORY_LONG_MS} ms"),
            ("Vibration intensity repeat", f"{app.ACCESSORY_TICK_MS} ms"),
        ),
    ))


BLOCKS: list[Block] = [
    (GUIDE, "beyond-sleep-gatt", gatt),
    (GUIDE, "beyond-sleep-base", base_frames),
    (GUIDE, "beyond-sleep-vibration", vibration_frames),
    (GUIDE, "beyond-sleep-timing", timing),
]
