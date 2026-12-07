"""ErgoSportive tables from its explicit subset profile over the AA codec."""

from custom_components.adjustable_bed.codec import ergosportive_settings as settings
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.profiles import ergosportive as app

from ._common import _block, _hex, _table

GUIDE = "docs/beds/sleep-assistant.md"


def profiles() -> str:
    return _block(
        _table(
            ("Release selection", "Bed type", "Movement refresh", "Release"),
            (
                (
                    label,
                    "ergosportive",
                    f"{app.REFRESH_MS} ms",
                    f"{app.RELEASE_MS} ms neutral"
                    + (f", {app.SECONDARY_MS} ms secondary" if key == "hardware221" else ""),
                )
                for key, label in app.VARIANTS.items()
            ),
        ),
        _table(
            ("Sensor layout", "Side tag at byte 15"),
            (
                (layout.label, ", ".join(
                    f"{side}: {tag:02X}" for side, tag in layout.channels if tag is not None
                ) or ("None" if layout.channels else "Sensor readings disabled"))
                for layout in app.SENSOR_LAYOUTS.values()
            ),
        ),
    )


def commands() -> str:
    rows = [
        (app.CONTROLS.get(name, name), _hex(codec.instruction(word)))
        for name, word in app.WORDS.items()
    ]
    rows += [
        ("Neutral release", _hex(codec.instruction(0))),
        ("Hardware221 secondary release", _hex(codec.ergosportive_secondary_release())),
    ]
    rows += [
        (f"Lamp brightness {level}", _hex(codec.light(level, False)))
        for level in (1, app.BRIGHTNESS_MAX)
    ]
    rows += [
        ("Alarm with zero gravity, slot 1, Monday 07:30",
         _ascii(settings.alarm(1, 7, 30, "zero_g", 2, extended=False))),
        ("Alarm with raised head and light on, Monday 07:30",
         _ascii(settings.alarm(1, 7, 30, "backrest", 2, extended=True, light=1))),
        ("Alarm with 20-minute light fade, Monday 07:30",
         _ascii(settings.alarm(1, 7, 30, "none", 2, extended=True, light=1, duration=20))),
        ("Read sleep data storage", _ascii(codec.storage_query())),
        ("Read anti-snore head angle", _hex(settings.ANTI_SNORE_ANGLE_QUERY)),
        ("Run bed self-check", _hex(settings.DIAGNOSIS)),
        ("One-key sleep", _ascii(codec.ergosportive_one_key(sleep=True))),
        ("One-key recovery", _ascii(codec.ergosportive_one_key(sleep=False))),
        ("Little swallow pose", _hex(codec.instruction(app.LITTLE_SWALLOW))),
        ("Hardware221 one-key yoga frame", _hex(codec.ergosportive_yoga(*app.ONE_KEY_221))),
        ("Hardware221 yoga page frame", _hex(codec.ergosportive_yoga(*app.YOGA_221))),
        ("Massage timer, 10 minutes", _ascii(codec.ergosportive_massage_timer(10))),
        *(
            (app.SEQUENCES[name], _ascii(codec.ergosportive_soundwave_massage(*program)))
            for name, program in app.SOUNDWAVE_MASSAGES.items()
        ),
    ]
    return _block(_table(("Action", "Frame"), rows))


def _ascii(frame: bytes) -> str:
    return f"`{frame.decode('ascii')}` (ASCII)"


BLOCKS = [(GUIDE, "ergosportive-profiles", profiles), (GUIDE, "ergosportive-commands", commands)]
