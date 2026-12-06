"""Render the Sleep Assistant codec reference from shipped data."""

from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.profiles import ergoguest, smart_life_base, wellness_retreat
from custom_components.adjustable_bed.profiles import sleep_assistant as app

from . import _ergosportive, _softide
from ._common import _block, _hex, _table

GUIDE = "docs/beds/sleep-assistant.md"


def bed_types() -> dict[str, tuple[str, ...]]:
    return {
        "ergoguest": ("ergoguest",),
        "softide": tuple(f"softide:{key}" for key in _softide.app.MODELS),
        "softide_335": tuple(f"softide_335:{key}" for key in _softide.softide_335.ROUTES),
        "sleep_assistant": ("sleep_assistant",),
        "wellness_retreat": tuple(f"wellness_retreat:{layout}" for layout in wellness_retreat.LAYOUTS),
        "smart_life_base": ("smart_life_base",),
        "ergosportive": ("ergosportive:remote", "ergosportive:hardware221"),
    }


def profile() -> str:
    return _block(
        _table(
            ("Profile", "Bed type", "Refresh", "Optional controls"),
            [
                (
                    "sleep_assistant",
                    "sleep_assistant",
                    "200 ms",
                    ", ".join(app.MASSAGE_KEYS.values()),
                )
            ],
        )
    )


def transports() -> str:
    return _block(
        _table(
            ("Role", "Service", "Characteristic"),
            [("Write", codec.SERVICE, codec.WRITE), ("Notify", codec.SERVICE, codec.NOTIFY)],
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Action", "Frame"),
            ((name, _hex(codec.instruction(word))) for name, word in app.WORDS.items()),
        )
    )


def settings() -> str:
    rows = [
        ("Alarm query", codec.ALARM_QUERY),
        ("Anti-snore query", codec.ANTI_SNORE_QUERY),
        ("Anti-snore hours (6, 21)", codec.anti_hours()),
        ("Storage query", codec.storage_query()),
        ("Light query", codec.light()),
    ]
    rows += [(f"Clear alarm {slot}", codec.clear_alarm(slot)) for slot in range(1, 7)]
    rows += [(f"Local storage {value}", codec.storage(value)) for value in (0, 1)]
    rows += [(f"Light palette {value}", codec.rgb(0, value)) for value in range(7)]
    return _block(_table(("Setting", "Frame"), ((name, _hex(frame)) for name, frame in rows)))


BLOCKS = [
    (GUIDE, "sleep-assistant-" + name, renderer)
    for name, renderer in (
        ("profiles", profile),
        ("transports", transports),
        ("commands", commands),
        ("settings", settings),
    )
]

BLOCKS.extend(_ergosportive.BLOCKS)

BLOCKS.extend(_softide.BLOCKS)


def ergoguest_commands() -> str:
    rows = [
        (name.replace("_", " ").capitalize(), _hex(ergoguest.frame(name)))
        for name in ergoguest.WORDS
    ]
    rows.append(("Read anti-snore sensitivity", _hex(codec.ANTI_SNORE_QUERY)))
    identity = ergoguest.identity("KSBT012345678")
    assert identity is not None
    rows.append(("Identity, name `KSBT012345678`", _hex(identity)))
    return _block(
        _table(("Action", "Frame"), rows)
    )


BLOCKS.append((GUIDE, "ergoguest-commands", ergoguest_commands))


def wellness_commands() -> str:
    return _block(
        _table(
            ("Action", "Layouts", "Both sides", "Side A", "Side B"),
            (
                (
                    action.replace("_", " ").capitalize(),
                    ", ".join(wellness_retreat.LAYOUTS[key] for key in wellness_retreat.LIMITED_COMMANDS[action])
                    if action in wellness_retreat.LIMITED_COMMANDS else "All",
                    *(_hex(wellness_retreat.frame(word, side)) for side in wellness_retreat.SIDES.values()),
                )
                for action, word in wellness_retreat.COMMANDS.items()
            ),
        )
    )


BLOCKS.append((GUIDE, "wellness-retreat-commands", wellness_commands))


def smart_life_commands() -> str:
    return _block(
        _table(
            ("Action", "Frame"),
            (
                (name.replace("_", " ").capitalize(), _hex(smart_life_base.key_frame(word)))
                for name, word in app.WORDS.items()
                if name not in ("tilt_up", "tilt_down", "lumbar_up", "lumbar_down", "one_button_sleep")
            ),
        )
    )


BLOCKS.append((GUIDE, "smart-life-base-commands", smart_life_commands))


def _series(catalog: app.SeriesCatalog) -> str:
    series = _table(
        ("Series", "Preset keys", "Other keys", "Light", "Lift and lowering frame"),
        (
            (
                f"`{name}`",
                ", ".join(app.MODEL_KEYS[key] for key in presets) or "None",
                ", ".join(app.MASSAGE_KEYS[key] for key in massage) or "None",
                "Yes" if light else "No",
                _hex(codec.bed_calibration(*timing)),
            )
            for name, presets, massage, light, timing in catalog.rows
        ),
    )
    levels = _table(
        ("Anti-snore level", "Frame"),
        (
            (("off", "high", "mid", "low")[level[0]].capitalize(), _hex(codec.anti_snore(*level)))
            for level in catalog.anti_snore
        ),
    )
    return _block(series, levels)


def sleep_assist_series() -> str:
    return _series(app.SERIES)


def smart_life_base_series() -> str:
    return _series(smart_life_base.SERIES)


BLOCKS.append((GUIDE, "sleep-assist-series", sleep_assist_series))
BLOCKS.append((GUIDE, "smart-life-base-series", smart_life_base_series))
