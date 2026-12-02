"""Generate the ComfortBase model, key and RTC tables over Keeson K1."""

from datetime import datetime, time

from custom_components.adjustable_bed.profiles import comfortbase_a118 as app
from custom_components.adjustable_bed.profiles import hestia as keys
from custom_components.adjustable_bed.profiles.keeson import encode
from scripts.codec_docs._common import _block, _hex, _table


def render() -> str:
    profile = app.PROFILE
    assert profile.memory_save is not None
    release_word = profile.release.steps[0][1]
    assert isinstance(release_word, int)
    words = {
        "Head up": keys.AXES["back"][0],
        "Head down": keys.AXES["back"][1],
        "Foot up": keys.AXES["legs"][0],
        "Foot down": keys.AXES["legs"][1],
        "Tilt or combined up": keys.AXES["both"][0],
        "Tilt or combined down": keys.AXES["both"][1],
        "Movement release": release_word,
        "Preset cancel": keys.PRESET_CANCEL,
        "Zero gravity": profile.presets["zero_g"],
        "Flat": profile.presets["flat"],
        "Anti-snore": profile.presets["anti_snore"],
        **{f"Memory {'AB'[slot - 1]} recall": word for slot, word in profile.memory.items()},
        **{f"Memory {'AB'[slot - 1]} save": word for slot, word in profile.memory_save.words.items()},
        **{f"Light {'on' if on else 'off'}": word for on, word in keys.LIGHTS.items()},
        **{
            f"Massage {kind} {level}": base + level
            for kind, base in (("intensity", keys.INTENSITY), ("wave", keys.WAVE))
            for level in range(4)
        },
        **{f"Massage timer {minutes} min": word for minutes, word in keys.TIMERS.items()},
    }
    now = datetime(2026, 1, 1, 17, 58, 42)
    return _block(
        _table(
            ("Model", "Third movement control", "Under-bed light"),
            (
                (model.name, {"tilt": "Tilt", "both": "Back and legs"}[model.alternate_axis],
                 "Yes" if model.light else "No")
                for model in app.MODELS.values()
            ),
        ),
        _table(("Control", "Frame"),
               ((name, _hex(encode(profile, word))) for name, word in words.items())),
        _table(
            ("Operation", "Schedule"),
            (
                ("Movement", f"Immediate, then {profile.refresh_ms} ms after each completed write"),
                ("Movement release", f"One zero key after {profile.release.steps[0][0]} ms"),
                ("Tap commands", f"{profile.tap_wait_ms} ms before each key"),
                ("Massage On", "Wave, then intensity"),
                ("Bed alarm", "One EA FE 16 frame"),
            ),
        ),
        _table(
            ("Example clock at 17:58:42", "Frame"),
            (
                (
                    label,
                    _hex(app.alarm(now, target, intensity=intensity, wave=3, timer=20,
                                   memory="memory_2")),
                )
                for label, target, intensity in (
                    ("06:25, Memory B, intensity 0", time(6, 25), 0),
                    ("06:25, Memory B, intensity 3, wave 3, 20 min", time(6, 25), 3),
                    ("Cancel alarm", None, 0),
                )
            ),
        ),
    )


BLOCKS = [("docs/beds/keeson.md", "keeson-comfortbase-a118", render)]
