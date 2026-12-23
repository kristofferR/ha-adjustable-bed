"""Diamond Mattress layouts and commands."""

from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.profiles import diamond_mattress as app
from scripts.codec_docs._common import _block, _hex, _table

_LABELS = {
    "head_up": "Head up",
    "head_down": "Head down",
    "feet_up": "Foot up",
    "feet_down": "Foot down",
    "flat": "Flat",
    "zero_g": "Zero gravity",
    "anti_snore": "Anti-snore",
    "tv": "TV",
    "lounge": "Lounge",
    "light_toggle": "Light",
    "massage_head": "Head massage",
    "massage_foot": "Foot massage",
    "massage_mode": "Massage mode",
}


def render() -> str:
    """Each control's frame and the layouts that have it."""
    rows: dict[str, tuple[int, list[str]]] = {}
    for layout, profile in app.PROFILES.items():
        controls = {_LABELS[key]: code for key, code in (profile.codes or {}).items()}
        for slot, (recall, save) in enumerate(profile.memory, 1):
            controls[f"M{slot}"] = recall
            if layout in app.MEMORY_SAVE_LAYOUTS:
                controls[f"Save M{slot}"] = save
        for label, code in controls.items():
            rows.setdefault(label, (code, []))[1].append(layout)
    motors = {_LABELS[key] for key in ("head_up", "head_down", "feet_up", "feet_down")}
    return _block(
        _table(
            ("Layout", "Profile"),
            ((label, f"`{layout}`") for layout, label in app.LAYOUTS.items()),
        ),
        _table(
            ("Route", "Value"),
            [
                ("Name", f"starts with `{app.NAME_PREFIX}`, in any case"),
                ("Write characteristic", f"`{app.WRITE_UUID}`"),
                ("Motor refresh", f"{app.REFRESH_MS} ms; no release frame"),
            ],
        ),
        _table(
            ("Control", "Frame", "Layouts", "Timing"),
            (
                (
                    label,
                    _hex(codec.command(code)),
                    ", ".join(layout.upper().replace("_", "-") for layout in layouts),
                    f"{app.REFRESH_MS} ms until release" if label in motors else "once",
                )
                for label, (code, layouts) in rows.items()
            ),
        ),
    )


BLOCKS = [("docs/beds/richmat.md", "diamond-mattress", render)]
