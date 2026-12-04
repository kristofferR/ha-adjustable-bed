"""Reference tables for the Axis Adjustable Base Keeson profile."""

from custom_components.adjustable_bed.codec import axis, keeson
from custom_components.adjustable_bed.profiles import axis as app

from ._common import _block, _hex, _table

GUIDE = "docs/beds/keeson.md"


def transport() -> str:
    return _block(
        _table(
            ("Bluetooth name", "Service", "Write", "Notify"),
            (
                (
                    label,
                    f"`{route.service_uuid}`",
                    f"`{route.write_uuid}`",
                    f"`{route.notify_uuid}`",
                )
                for label, route in (
                    ("Ordinary", app.REGULAR),
                    (f"`{app.ALTERNATE_NAME_PREFIX}…`", app.ALTERNATE),
                )
            ),
        )
    )


def models() -> str:
    return _block(
        _table(
            ("Model", "Nearby prefix", "Motors", "Memory keys", "Massage and light"),
            (
                (
                    model.label,
                    f"`{model.prefix}`",
                    ", ".join(model.motors),
                    str(model.memory_slots),
                    "Yes" if model.massage_light else "No",
                )
                for model in app.MODELS.values()
            ),
        )
    )


def controls() -> str:
    motors = {"back": "Head", "legs": "Foot", "lumbar": "Lumbar"}
    words: list[tuple[str, tuple[int | None, ...]]] = []
    for motor, label in motors.items():
        for index, direction in enumerate(("up", "down")):
            words.append(
                (
                    f"{label} {direction}",
                    tuple(
                        model.motors.get(motor, (None, None))[index]
                        for model in app.MODELS.values()
                    ),
                )
            )
    for name, word in app.PRESETS.items():
        words.append(({"flat": "Flat", "zero_g": "Zero gravity"}[name], (word,) * len(app.MODELS)))
    for slot, word in enumerate(app.MEMORY, 1):
        words.append(
            (
                f"Memory {slot}",
                tuple(
                    word if slot <= model.memory_slots else None for model in app.MODELS.values()
                ),
            )
        )
    optional = (
        *app.MASSAGE.values(),
        ("Press snore key", app.SNORE_WORD),
        ("Toggle under-bed light", app.LIGHT_WORD),
    )
    for label, word in optional:
        words.append(
            (label, tuple(word if model.massage_light else None for model in app.MODELS.values()))
        )
    return _block(
        _table(
            ("Control", *(model.label for model in app.MODELS.values())),
            (
                (name, *(_hex(keeson.p2(word)) if word is not None else "—" for word in keys))
                for name, keys in words
            ),
        )
    )


def timing() -> str:
    return _block(
        _table(
            (
                "Model",
                "Movement delay",
                "Hold interval",
                "Poll period",
                "Queries per poll",
                "Delay per query",
                "First poll flag",
                "Status query",
            ),
            (
                (
                    model.label,
                    f"{model.movement_delay_ms} ms",
                    f"{model.repeat_ms} ms",
                    f"{app.POLL_INTERVAL:g} s",
                    str(model.poll_count),
                    f"{model.poll_delay_s:g} s",
                    _hex(axis.model_flag(model.flag)),
                    _hex(keeson.STATUS_QUERY),
                )
                for model in app.MODELS.values()
            ),
        )
    )


BLOCKS = [
    (GUIDE, "axis-models", models),
    (GUIDE, "axis-transport", transport),
    (GUIDE, "axis-controls", controls),
    (GUIDE, "axis-timing", timing),
]
