"""Generate the Emons guide's transport, frame and model tables."""

from custom_components.adjustable_bed.codec import emons as codec
from custom_components.adjustable_bed.profiles import emons as app
from scripts.codec_docs._common import _block, _hex, _table

_AXIS_LABELS = {
    "back": "Back",
    "legs": "Legs",
    "third": "Head (M0/M1) or Back and legs (M2)",
}
_PRESET_LABELS = {
    "flat": "Flat", "zero_g": "Zero gravity", "anti_snore": "Anti-snore",
    "a": "Memory A", "b": "Memory B",
}


def profiles() -> list[str]:
    return _table(
        ("Model", "App choice", "Third motion control"),
        ((key.upper(), name, "Back and legs" if key == "m2" else "Head")
         for key, name in app.MODELS.items()),
    )


def transport() -> list[str]:
    return _table(
        ("Service UUID", "Characteristic UUID", "Write mode"),
        [(f"`{codec.SERVICE_UUID}`", f"`{codec.WRITE_UUID}`", "Without response")],
    )


def motion() -> list[str]:
    return _table(
        ("Control", "Up frame", "Down frame"),
        ((label, _hex(codec.command(codec.MOTION[f"{axis}_up"])),
          _hex(codec.command(codec.MOTION[f"{axis}_down"])))
         for axis, label in _AXIS_LABELS.items()),
    )


def presets() -> list[str]:
    rows = [
        (label, _hex(codec.command(codec.RECALL[key])),
         _hex(codec.command(codec.SAVE[key])) if key in codec.SAVE else "")
        for key, label in _PRESET_LABELS.items()
    ]
    rows.append(("Cancel preset", _hex(codec.command(codec.CANCEL_PRESET)), ""))
    return _table(("Preset", "Recall or cancel frame", "Save frame"), rows)


def release() -> list[str]:
    return _table(
        ("End of movement", "Frame", "Timing"),
        [("Release", _hex(codec.command(codec.RELEASE)), f"{app.TAP_MS} ms after a tap begins, or when a hold ends")],
    )


BLOCKS = [
    ("docs/beds/emons.md", "emons-profiles", lambda: _block(profiles())),
    ("docs/beds/emons.md", "emons-transport", lambda: _block(transport())),
    ("docs/beds/emons.md", "emons-motion", lambda: _block(motion())),
    ("docs/beds/emons.md", "emons-presets", lambda: _block(presets())),
    ("docs/beds/emons.md", "emons-release", lambda: _block(release())),
]
