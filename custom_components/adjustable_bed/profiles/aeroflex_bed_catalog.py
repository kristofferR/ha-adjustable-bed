"""Aeroflex Bed's independently frozen name-selected controls and accessory tags."""

from pathlib import Path
from typing import Final

from ..beds.richmat.labels import drawn_label, resource_label
from ..catalog_json import Node, load
from .aeroflex_bed import LAYOUTS, REFRESH_MS, RELEASE_MS, CatalogAction, Code, Layout, Preset

_DATA: Final = load(Path(__file__).with_name("data"), "aeroflex_bed").entries()
ALARM_TAGS: Final = {
    layout: frozenset(row.items()[1].text() for row in image.items() if row.items()[0].text() == "alarm")
    for layout, image in _DATA.items()
}


def _code(node: Node, raw: bool) -> Code | None:
    value = node.row(2)[raw]
    return Code(value.integer()) if value.value is not None else None


def layout_for(layout: str, *, raw: bool) -> Layout:
    if layout in LAYOUTS:
        return LAYOUTS[layout]
    movement: dict[str, Code] = {}
    presets: dict[str, Preset] = {}
    memories: dict[int, Preset] = {}
    timers: dict[int, Code] = {}
    actions: dict[str, CatalogAction] = {}
    light: Code | None = None
    light_off: Code | None = None
    massage_off: Code | None = None
    for node in _DATA[layout].items():
        if node.items()[0].text() == "alarm":
            continue
        kind, index, resource, short, long, gesture, variant = node.row(7)
        field, name = kind.text(), resource.text()
        code, save = _code(short, raw), _code(long, raw)
        if code is None and save is None:
            continue
        if field == "movement" and code is not None:
            movement.setdefault(name, code)
        elif field == "preset" and code is not None:
            if name in presets and presets[name].recall != code:
                # A second button for the same preset, sending its own code.
                actions[f"catalog_{index.integer()}"] = CatalogAction(
                    f"Second {resource_label(name).lower()}", code, None, False, False, False,
                )
            presets.setdefault(name, Preset(code, save))
        elif field == "memory" and code is not None:
            memories.setdefault(int(name), Preset(code, save))
        elif field == "light":
            light, light_off = code, save
        elif field == "timer" and code is not None:
            timers.setdefault(int(name), code)
        else:
            key = f"catalog_{index.integer()}"
            status = gesture.integer()
            if name in ("com_msg_on", "com_msg_wave") and status == 3:
                # A long press of the wave or on button stops massage.
                massage_off, save = save, None
            framed, single = (_code(short, False), _code(short, True))
            if raw and name == "com_msg_10min" and single != framed:
                name = "com_msg_off"  # Its single-byte code only turns massage off.
            reused = single if raw or single == framed else None
            label = {
                "com_reset": "Reset bed settings",
                "com_zg2_return": "Second zero gravity",
            }.get(name) or drawn_label(layout, reused and reused.framed) or resource_label(name)
            held = status == 1 and not label.lower().startswith(("save", "reset"))
            actions[key] = CatalogAction(
                label, code, save, held, variant.flag(), name == "com_reset",
                release_delay_ms=0 if status == 3 else REFRESH_MS + RELEASE_MS,
            )
            if held and code is not None:
                movement[key] = code
    return Layout(
        movement, presets, tuple(memories.get(slot) for slot in range(1, max(memories, default=0) + 1)),
        light=light, light_off=light_off, timers=timers, actions=actions, massage_off=massage_off,
    )
