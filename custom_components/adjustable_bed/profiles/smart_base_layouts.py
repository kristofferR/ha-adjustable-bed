"""Frozen Bedtech layout catalog, preloaded on the import executor."""

from pathlib import Path
from typing import Final

from ..catalog_json import Node, load
from .smart_base import Binding, Layout


def _binding(node: Node) -> Binding:
    framed, raw, delay, held, raw_release = node.row(5)
    return Binding(
        framed.integer(), raw.integer() if raw.value is not None else None,
        delay.integer(), held.flag(), raw_release.flag(),
    )


def _layout(node: Node) -> Layout:
    mode, alarms, bindings = node.row(3)
    return Layout(
        mode.integer(),
        tuple(action.text() for action in alarms.items()),
        {key: _binding(binding) for key, binding in bindings.entries().items()},
    )


LAYOUTS: Final = {
    key: _layout(layout)
    for key, layout in load(Path(__file__).with_name("data"), "smart_base_bedtech").entries().items()
}
