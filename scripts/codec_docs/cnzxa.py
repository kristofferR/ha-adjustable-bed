"""Generate ZXA selection, transport and control tables."""

from custom_components.adjustable_bed.codec import cnzxa as codec
from custom_components.adjustable_bed.profiles import cnzxa as app

from ._common import Block, _block, _table

GUIDE = "docs/beds/cnzxa.md"


def layouts() -> str:
    return _block(
        _table(
            ("Layout", "Path", "Manual air", "Settings"),
            (
                (
                    p.label,
                    p.path.value,
                    ", ".join(s.replace("_", " ") for s in p.manual) or "None",
                    ", ".join(s.replace("_", " ") for s in p.choices) or "None",
                )
                for p in app.PROFILES.values()
            ),
        )
    )


def transport() -> str:
    return _block(
        _table(
            ("Role", "UUID"),
            (
                ("Service", f"`{codec.SERVICE}`"),
                ("Write", f"`{codec.WRITE}`"),
                ("Notifications", f"`{codec.NOTIFY}`"),
            ),
        )
    )


def commands() -> str:
    return _block(
        _table(
            ("Command", "Option"),
            ((op.name.replace("_", " ").capitalize(), f"`{op:04X}`") for op in codec.Command),
        )
    )


def scenes() -> str:
    return _block(
        _table(
            ("Preset", "Select", "Running", "Completed", "Ended"),
            (
                (name.replace("_", " ").capitalize(), *(f"`{v:02X}`" for v in values))
                for name, values in app.SCENES.items()
            ),
        )
    )


BLOCKS: list[Block] = [
    (GUIDE, "cnzxa-layouts", layouts),
    (GUIDE, "cnzxa-transport", transport),
    (GUIDE, "cnzxa-commands", commands),
    (GUIDE, "cnzxa-scenes", scenes),
]
