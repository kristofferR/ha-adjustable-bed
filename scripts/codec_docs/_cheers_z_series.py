"""CHEERS Z series tables over the shared HHC binary frame."""

from custom_components.adjustable_bed.codec.motomotion import binary_command
from custom_components.adjustable_bed.profiles import cheers_z_series as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/motomotion.md"


def _yes(value: bool) -> str:
    return "Yes" if value else "No"


def models() -> str:
    names = {"Z007": f"contains `{app.NAME_TOKEN}`, without `{app.FULL_REMOTE_TOKEN}`"}
    for last, model in app.BY_LAST_CHARACTER.items():
        names[model] = f"contains both tokens and ends in `{last}`"
    names["Z009-A"] += " or any other character"
    return _block(_table(
        ("Model", "Bluetooth name", "Motors", "Zero gravity, TV, anti-snore", "Massage", "Memory", "Light"),
        (
            (model, names[model], ", ".join(axis.replace("_", " ") for axis in remote.motors),
             _yes(remote.presets), _yes(remote.massage),
             f"{len(app.MEMORY_RECALL)} slots" if remote.memory else "No", _yes(remote.light))
            for model, remote in app.REMOTES.items()
        ),
    ))


def commands() -> str:
    rows: dict[tuple[str, int], list[str]] = {}
    for model, remote in app.REMOTES.items():
        for axis, codes in remote.motors.items():
            for way, code in zip(("up", "down"), codes, strict=True):
                rows.setdefault((f"{axis.replace('_', ' ').capitalize()} {way}", code), []).append(model)
    held = f"every {app.INTERVAL_MS} ms, then Stop {app.RELEASE_SENDS} times"
    table = [(label, _hex(binary_command(code)), ", ".join(models), held) for (label, code), models in rows.items()]

    def shared(has: str) -> str:
        return ", ".join(model for model, remote in app.REMOTES.items() if getattr(remote, has))

    burst = f"{app.PRESET_SENDS} times, {app.INTERVAL_MS} ms apart"
    click = f"once, {app.INTERVAL_MS} ms after the prelude"
    names = {"anti_snore": "Anti-snore", "tv": "TV", "zero_g": "Zero gravity"}
    table += [
        ("Flat", _hex(binary_command(app.FLAT)), "All", f"every {app.INTERVAL_MS} ms, no release"),
        *((names[key], _hex(binary_command(code)), shared("presets"), burst) for key, code in app.PRESETS.items()),
        *((f"Recall memory {slot}", _hex(binary_command(code)), shared("memory"), burst)
          for slot, code in enumerate(app.MEMORY_RECALL, 1)),
        *((f"Save memory {slot}", _hex(binary_command(code)), shared("memory"), burst)
          for slot, code in enumerate(app.MEMORY_SAVE, 1)),
        ("Head massage", _hex(binary_command(app.MASSAGE_HEAD)), shared("massage"), click),
        ("Foot massage", _hex(binary_command(app.MASSAGE_FOOT)), shared("massage"), click),
        ("Massage off", _hex(binary_command(app.MASSAGE_OFF)), shared("massage"), click),
        ("Light", _hex(binary_command(app.LIGHT)), shared("light"), click),
        ("Prelude", _hex(binary_command(app.PRELUDE)), shared("light"), "once before massage and light"),
        ("Stop", _hex(binary_command(app.STOP)), "All", f"{app.RELEASE_SENDS} times, {app.INTERVAL_MS} ms apart"),
    ]
    return _block(_table(("Action", "Frame", "Models", "Sent"), table))


BLOCKS: list[Block] = [
    (GUIDE, "cheers-z-series-models", models),
    (GUIDE, "cheers-z-series-commands", commands),
]
