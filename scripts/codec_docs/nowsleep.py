"""The Nowsleep family's services and frames, by setup answer."""

from custom_components.adjustable_bed.const import BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP
from custom_components.adjustable_bed.profiles import nowsleep as app
from scripts.codec_docs._common import Block, _block, _hex, _table

GUIDE = "docs/beds/nowsleep.md"
_ANSWERS = {
    (BED_TYPE_NOWSLEEP, "richmat"): "Nowsleep, Richmat",
    (BED_TYPE_NOWSLEEP, "okin"): "Nowsleep, OKIN",
    (BED_TYPE_WHALE_SLEEP, "smartbed_18"): "whaleSLEEP, 18-character SmartBed",
    (BED_TYPE_WHALE_SLEEP, "other"): "whaleSLEEP, any other name",
}
_CONTROLS = {
    "back_up": "Back up", "back_down": "Back down", "legs_up": "Legs up", "legs_down": "Legs down",
    "all_motors_up": "Both up", "all_motors_down": "Both down", app.STOP: "Stop",
    "flat": "Flat", "lounge": "Lounge", "zero_g": "Zero gravity",
    "memory_1": "Recall memory 1", "memory_2": "Recall memory 2",
    "save_1": "Save memory 1", "save_2": "Save memory 2",
}


def _format(route: app.Route) -> str:
    if route.key.startswith("richmat"):
        return "Richmat byte" if len(route.frames[app.STOP]) == 1 else "Richmat frame"
    return {"okin_cb37": "OKIN CB37", "okin_64bit": "OKIN 64-bit", "okin_ffe5": "OKIN FFE5"}[route.key]


def routes() -> str:
    return _block(_table(
        ("Setup answer", "Service", "Write", "Notify", "Format", "Write type when both work"),
        (
            (_ANSWERS[bed_type, choice], f"`{route.service}`", f"`{route.write}`", f"`{route.notify}`",
             _format(route), "with response" if route.prefers_response else "without response")
            for bed_type, choices in app.APPS.items()
            for choice, box in choices.items()
            for route in box.routes
        ),
    ))


def commands() -> str:
    formats: dict[str, dict[str, bytes]] = {}
    for choices in app.APPS.values():
        for box in choices.values():
            for route in box.routes:
                formats.setdefault(_format(route), {}).update(route.frames)

    def table(names: tuple[str, ...]) -> list[str]:
        return _table(
            ("Action", *names),
            (
                (label, *(_hex(formats[name][key]) if key in formats[name] else "–" for name in names))
                for key, label in _CONTROLS.items()
                if any(key in formats[name] for name in names)
            ),
        )

    greeting = next(
        route.greeting for box in app.APPS[BED_TYPE_NOWSLEEP].values() for route in box.routes if route.greeting
    )
    return _block(
        table(("Richmat byte", "Richmat frame")),
        table(("OKIN CB37", "OKIN 64-bit", "OKIN FFE5")),
        f"OKIN CB37 beds first get one configuration request: {_hex(greeting)}.",
    )


BLOCKS: list[Block] = [(GUIDE, f"nowsleep-{fn.__name__}", fn) for fn in (routes, commands)]
