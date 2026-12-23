"""SS-Sleep tables over the shared HHC binary frame."""

from custom_components.adjustable_bed.codec.motomotion import binary_command
from custom_components.adjustable_bed.profiles import ss_sleep as app
from custom_components.adjustable_bed.profiles.hhc_binary import INTERVAL_MS, STOP
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/motomotion.md"
# Only SS300-001 has a back, and it has two.
_AXES = {
    "head": "Head", "feet": "Feet", "all_motors": "All motors",
    "back": "Left back", "right_back": "Right back",
}


def _yes(value: bool) -> str:
    return "Yes" if value else "No"


def models() -> str:
    characters = {model: character for character, model in app.BY_NINTH_CHARACTER.items()}
    return _block(_table(
        ("Model", "Ninth character", "Motors", "Zero gravity, TV, anti-snore", "Massage", "Presets", "Light"),
        (
            (key, f"`{characters[key]}`", ", ".join(_AXES[axis] for axis in model.motors),
             _yes(model.positions), _yes(model.massage), str(len(model.presets) or "No"),
             _yes(model.light))
            for key, model in app.MODELS.items()
        ),
    ))


def commands() -> str:
    held = f"every {INTERVAL_MS} ms, no release"
    rows: dict[tuple[str, int, str], list[str]] = {}

    def add(label: str, code: int, sent: str, model: str) -> None:
        rows.setdefault((label, code, sent), []).append(model)

    for key, model in app.MODELS.items():
        for axis, codes in model.motors.items():
            for way, code in zip(("up", "down"), codes, strict=True):
                add(f"{_AXES[axis]} {way}", code,
                    f"every {INTERVAL_MS} ms, then Stop {app.RELEASE_SENDS} times", key)
    for key, model in app.MODELS.items():
        add("Flat", app.FLAT, held, key)
        if model.positions:
            for name, label in (("zero_g", "Zero gravity"), ("tv", "TV"), ("anti_snore", "Anti-snore")):
                add(label, app.POSITIONS[name], held, key)
        for slot, code in enumerate(model.presets, 1):
            add(f"Memory {slot}", code, "once", key)
        if model.massage:
            add("Massage prelude", app.MASSAGE_PRELUDE, "once before back or leg massage", key)
            after = f"{INTERVAL_MS} ms after the prelude, {held}"
            add("Back massage", app.MASSAGE_BACK, after, key)
            add("Leg massage", app.MASSAGE_LEGS, after, key)
            add("Massage off", app.MASSAGE_OFF, held, key)
        if model.light:
            add("Light on", app.LIGHT_ON, "once", key)
            add("Light off", app.LIGHT_OFF, "once", key)
        add("Stop", STOP, f"{app.RELEASE_SENDS} times, {INTERVAL_MS} ms apart", key)
    return _block(_table(
        ("Action", "Frame", "Models", "Sent"),
        (
            (label, _hex(binary_command(code)),
             "All" if len(having) == len(app.MODELS) else ", ".join(having), sent)
            for (label, code, sent), having in rows.items()
        ),
    ))


BLOCKS: list[Block] = [
    (GUIDE, "ss-sleep-models", models),
    (GUIDE, "ss-sleep-commands", commands),
]
