"""Selected Richmat MH controls and ranges from each app's own catalog."""

from custom_components.adjustable_bed.beds.richmat_mh.app_catalog import catalog
from custom_components.adjustable_bed.beds.richmat_mh.controller import load_model
from custom_components.adjustable_bed.codec.richmat import command

from ._common import _block, _table


def render(app: str = "bedtech_classic") -> str:
    records = catalog(app)
    doctor = app == "doctor_sleep"
    controls = sorted(
        {
            (c.route, c.kind, c.label, c.code, c.keep_ms)
            for name in records
            if (model := load_model(app, name)) is not None
            for c in model.controls
        }
    )
    return _block(
        f"{len(records)} selectable layouts including the named receivers without saved numbers. The feedback page needs both a version and an initialization reply."
        if doctor
        else f"{len(records)} selectable surfaces. Controls below are offered only by surfaces that declare them; entity pages require the receiver's version and initialization replies.",
        _table(
            ("Page", "Control", "Gesture", "Mode 0 bytes", "Refresh ms"),
            [
                (
                    ("Feedback" if doctor else "Entity")
                    if route == "C"
                    else "Button light"
                    if route == "B"
                    else "Generic",
                    label,
                    kind,
                    command(code).hex(" ").upper(),
                    str(interval) if interval else "once",
                )
                for route, kind, label, code, interval in controls
            ],
        ),
        _table(
            ("Model", "Angle controls", "Massage levels"),
            [
                (
                    name.upper().replace("_PLAIN", " (unsaved)"),
                    "; ".join(
                        f"{label} {low}–{high}"
                        if doctor
                        else f"{label}: {low}..{high}° (display offset {offset})"
                        for _, label, low, high, offset in model.features.angles
                    ),
                    "; ".join(
                        f"{label}: {low}..{high}"
                        for _, label, low, high in model.features.intensity
                    ),
                )
                for name, model in records.items()
                if model.features.angles or model.features.intensity
            ],
        ),
    )


BLOCKS = [
    ("docs/beds/richmat.md", "bedtech-classic-controls", render),
    ("docs/beds/richmat.md", "doctor-sleep-controls", lambda: render("doctor_sleep")),
]
