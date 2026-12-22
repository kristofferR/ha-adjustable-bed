"""Generate the Beyond Sleep and vibrasonic references."""

from custom_components.adjustable_bed.codec import okin_5a, vibra_sonic
from custom_components.adjustable_bed.const import (
    BED_TYPE_BEYOND_SLEEP,
    BED_TYPE_VIBRA_SONIC,
    BED_TYPE_VIBRASONIC,
    DEVICE_INFO_CHARS,
    DEVICE_INFO_SERVICE_UUID,
)
from custom_components.adjustable_bed.profiles import beyond_sleep as app
from custom_components.adjustable_bed.profiles import vibrasonic

from ._common import Block, _block, _hex, _table

GUIDE = "docs/beds/beyond-sleep.md"


def profiles() -> str:
    return _block(_table(
        ("App", "Bed type", "Selection", "Startup"),
        (
            ("Beyond Sleep", f"`{BED_TYPE_BEYOND_SLEEP}`", "Manual, base", "Revision, subscribe, wake, manufacturer"),
            ("Beyond Sleep", f"`{BED_TYPE_VIBRA_SONIC}`", "Manual, mattress", "Subscribe"),
            ("vibrasonic", f"`{BED_TYPE_VIBRASONIC}`", f"Mattress service and `{vibrasonic.NAME_PREFIX}` prefix",
             "Subscribe when available, query version"),
        ),
    ))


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


def audio_frames() -> str:
    return _block(_table(
        ("Button", "Frame"),
        (
            *((key.label, _hex(vibra_sonic.command(key.word))) for key in vibrasonic.KEYS.values()),
            ("Refresh firmware version", _hex(vibra_sonic.VERSION_QUERY)),
        ),
    ))


def audio_timing() -> str:
    return _block(_table(
        ("Held control", "Short press", "Threshold", "At threshold"),
        (
            (f"`{control}`", vibrasonic.KEYS[control].label,
             f"{vibrasonic.POWER_MS if action is None else vibrasonic.LONG_MS} ms",
             "No command" if action is None else vibrasonic.KEYS[action].label)
            for control, action in vibrasonic.LONG_ACTIONS.items()
        ),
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
    (GUIDE, "beyond-sleep-profiles", profiles),
    (GUIDE, "beyond-sleep-gatt", gatt),
    (GUIDE, "beyond-sleep-base", base_frames),
    (GUIDE, "beyond-sleep-vibration", vibration_frames),
    (GUIDE, "beyond-sleep-timing", timing),
    (GUIDE, "vibrasonic-frames", audio_frames),
    (GUIDE, "vibrasonic-timing", audio_timing),
]
