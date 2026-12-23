"""Frozen app layout catalogs, preloaded on the import executor."""

from dataclasses import replace
from pathlib import Path
from typing import Final

from ..catalog_json import Node, load
from .smart_base import Binding, Layout


def _binding(node: Node) -> Binding:
    framed, raw, delay, held, raw_release = node.row(5)
    return Binding(
        framed.integer() if framed.value is not None else None,
        raw.integer() if raw.value is not None else None,
        delay.integer(), held.flag(), raw_release.flag(),
    )


def _layout(node: Node) -> Layout:
    mode, alarms, bindings = node.row(3)
    return Layout(
        mode.integer(),
        tuple(action.text() for action in alarms.items()),
        {key: _binding(binding) for key, binding in bindings.entries().items()},
    )


# The catalogs name an action after the code's resource. These two reuse codes of an
# earlier remote, so their keys do what the app draws on them (``REUSED_CODES``).
_DRAWN_ACTIONS: Final[dict[str, dict[str, str]]] = {
    "BERM": {"memory_2": "motor_4_up"},
    "GVRM": {
        "flat": "motor_1_up", "lounge": "motor_1_down",
        "memory_1": "tv", "save_memory_1": "lounge",
        "memory_2": "zero_g", "save_memory_2": "flat",
    },
}


def _read_layouts(name: str) -> dict[str, Layout]:
    layouts = {
        key: _layout(layout)
        for key, layout in load(Path(__file__).with_name("data"), name).entries().items()
    }
    for key, drawn in _DRAWN_ACTIONS.items():
        layout = layouts[key]
        layouts[key] = replace(layout, bindings={
            drawn.get(action, action): binding for action, binding in layout.bindings.items()
        })
    return layouts


LAYOUTS: Final = _read_layouts("smart_base_bedtech")
# Smart Base 1.3.1 follow-up LAYOUTS.tsv and LAYOUT-CONTROLS.tsv.
SMART_BASE_LAYOUTS: Final = _read_layouts("smart_base")
# Easy Rest 1.1.1 layout-catalog.json; scripts/generate_easy_rest_layouts.py builds it.
EASY_REST_SETTINGS_LAYOUTS: Final = _read_layouts("smart_base_easy_rest")
