"""RMBed and RMSmart Bed's keys, layouts and feedback pages, from their shared catalog."""

from __future__ import annotations

from collections.abc import Iterable

from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog, details
from custom_components.adjustable_bed.codec.richmat import command
from custom_components.adjustable_bed.profiles import rmbed

from ._common import _block, _hex, _table


def _list(models: Iterable[str]) -> str:
    return ", ".join(
        f"{model.removesuffix('_plain').upper()}{' (by name)' if model.endswith('_plain') else ''}"
        for model in sorted(models)
    )


def render() -> str:
    smart, bed = catalog(rmbed.RM_SMART_BED), catalog(rmbed.RMBED)
    names: dict[tuple[int, int], dict[str, None]] = {}
    layouts: dict[tuple[int, int], set[str]] = {}
    pads: dict[tuple[str, str], set[str]] = {}
    for model, record in [*smart.items(), *bed.items()]:
        moves = {}
        for control in record.controls:
            key = (control.code, control.keep_ms)
            label = control.label
            if control.kind in ("up", "down", "save"):
                label = f"Save {label}" if control.kind == "save" else f"{label} {control.kind}"
            names.setdefault(key, {})[label] = None
            layouts.setdefault(key, set()).add(model.removesuffix("_plain"))
            if control.route == "L" and control.kind == "up":
                moves[control.code] = control.label
        pair = (moves.get(0x3F, "–"), moves.get(0x41, "–"))
        if model in smart and pair != ("–", "–"):
            pads.setdefault(pair, set()).add(model)
    keys = [
        (
            f"`{code:02X}`",
            "; ".join(sorted(names[code, keep])),
            _hex(command(code)),
            f"every {keep} ms" if keep else "once",
            str(len(layouts[code, keep])),
        )
        for code, keep in sorted(names)
    ]
    pages = []
    for model, record in smart.items():
        extended = details(rmbed.RM_SMART_BED, model).extended
        for version, features in (("1", record.features), ("2", extended)):
            if features is None or not features.call or model.endswith("_plain"):
                continue
            pages.append((
                model.upper(),
                version,
                "; ".join(f"{name} 0–{high}°" for _, name, _, high, _ in features.angles) or "–",
                "0–7" if features.intensity else "–",
                ", ".join(name.replace("Mode", "Mode ") for name in features.motor_modes) or "–",
            ))
    usual = {("Pillow", "–"), ("–", "Lumbar"), ("Pillow", "Lumbar")}
    return _block(
        f"RMSmart Bed has {len(rmbed.SURFACES)} numbered layouts, {len(rmbed.UNNUMBERED)} of which"
        f" it draws differently for a receiver chosen by its name. RMBed has"
        f" {len(rmbed.surfaces(rmbed.RMBED))}.",
        "#### Keys",
        "The last column counts the layouts with the key.",
        _table(("Key", "Layouts call it", "Bytes, first side", "Sent", "Layouts"), keys),
        "#### Pillow and lumbar keys",
        "On every layout not listed, `3F`/`40` move the pillow and `41`/`42` the lumbar pad.",
        _table(
            ("`3F`/`40`", "`41`/`42`", "Layouts"),
            [(*pair, _list(models)) for pair, models in sorted(pads.items()) if pair not in usual],
        ),
        "#### Feedback pages",
        _table(("Layout", "Version", "Degrees", "Massage levels", "Motor mode"), pages),
        "#### Weekly alarms",
        _list(rmbed.WEEKLY) + ".",
    )


BLOCKS = [("docs/beds/richmat.md", "rmbed-layouts", render)]
