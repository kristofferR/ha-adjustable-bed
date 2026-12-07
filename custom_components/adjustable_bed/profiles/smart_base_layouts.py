"""Frozen app layout catalogs, preloaded on the import executor."""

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


def _read_layouts(name: str) -> dict[str, Layout]:
    return {
        key: _layout(layout)
        for key, layout in load(Path(__file__).with_name("data"), name).entries().items()
    }


LAYOUTS: Final = _read_layouts("smart_base_bedtech")
# Smart Base 1.3.1 follow-up LAYOUTS.tsv and LAYOUT-CONTROLS.tsv.
SMART_BASE_LAYOUTS: Final = _read_layouts("smart_base")
# Easy Rest 1.1.1 layout-catalog.json; scripts/generate_easy_rest_layouts.py builds it.
EASY_REST_SETTINGS_LAYOUTS: Final = _read_layouts("smart_base_easy_rest")
