"""花花卡莎's keys and layouts, from its catalog."""

from __future__ import annotations

from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog
from custom_components.adjustable_bed.codec.richmat import command
from custom_components.adjustable_bed.profiles import fafacasa

from ._common import _block, _hex, _table


def render() -> str:
    layouts = catalog(fafacasa.APP)
    names: dict[tuple[int, int], dict[str, None]] = {}
    count: dict[tuple[int, int], int] = {}
    for model in layouts.values():
        for control in model.controls:
            key = (control.code, control.keep_ms)
            label = control.label
            if control.kind in ("up", "down", "save"):
                label = f"Save {label}" if control.kind == "save" else f"{label} {control.kind}"
            names.setdefault(key, {})[label] = None
            count[key] = count.get(key, 0) + 1
    return _block(
        f"{len(layouts)} layouts. The last column counts the layouts with the key.",
        _table(
            ("Key", "Layouts call it", "Bytes", "Sent", "Layouts"),
            (
                (
                    f"`{code:02X}`",
                    "; ".join(sorted(names[code, keep])),
                    _hex(command(code)),
                    f"every {keep} ms" if keep else "once",
                    str(count[code, keep]),
                )
                for code, keep in sorted(names)
            ),
        ),
        "Layouts with an alarm: "
        + ", ".join(sorted(key.upper() for key, model in layouts.items() if model.features.alarm))
        + ".",
    )


BLOCKS = [("docs/beds/richmat.md", "fafacasa-layouts", render)]
