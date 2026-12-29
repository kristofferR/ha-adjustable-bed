"""Tables shared by the SmartOffice desk and mount guide."""

from custom_components.adjustable_bed.codec import okin_5a, okin_cb37, okin_dotbase
from custom_components.adjustable_bed.profiles import smartoffice as app

from ._common import _block, _table

_GUIDE = "docs/beds/smartoffice.md"


def models() -> str:
    return _block(
        _table(
            ("Profile", "BLE name prefix", "Rotation"),
            (
                (
                    model.label,
                    f"`{model.prefix}`",
                    "Yes" if model.rotates else "N/A" if model.desk else "No",
                )
                for model in app.OFFICE_MODELS.values()
            ),
        )
    )


def gatt() -> str:
    return _block(
        _table(
            ("Routes", "Service", "Write without response", "Notify or indicate"),
            (
                ("DotDesk", *(f"`{uuid}`" for uuid in app.DESK_GATT)),
                ("Other models", *(f"`{uuid}`" for uuid in app.UART_GATT)),
            ),
        )
    )


def commands() -> str:
    rows = (
        ("DeskBt startup", app.DESK_START),
        ("Raise desk", (app.DESK_MOVE["height"][0],)),
        ("Lower desk", (app.DESK_MOVE["height"][1],)),
        ("Stop desk", (app.DESK_STOP,)),
        ("Reset desk", app.DESK_RESET),
        *((f"Recall desk memory {slot}", frames) for slot, frames in app.DESK_RECALL.items()),
        *((f"Save desk memory {slot}", frames) for slot, frames in app.DESK_SAVE.items()),
        *((f"Set desk display to {unit}", frames) for unit, frames in app.DESK_UNITS.items()),
        ("Tilt up", (app.TV_MOVE["tilt"][0],)),
        ("Tilt down", (app.TV_MOVE["tilt"][1],)),
        ("Rotate right", (app.TV_MOVE["rotation"][0],)),
        ("Rotate left", (app.TV_MOVE["rotation"][1],)),
        ("Stop mount", (app.TV_STOP,) * 3),
        ("Toggle movement mode", app.TV_MODE),
        ("Calibrate mount", (app.TV_CALIBRATE,)),
        ("Stop calibration", (app.TV_END_CALIBRATION,)),
        ("Reset mount position", app.TV_HOME),
        ("Recall mount memory", app.TV_RECALL[1] + (app.TV_STOP,) * app.TV_RECALL_RELEASES),
        ("Save mount memory", app.TV_SAVE[1]),
        ("CB37 configuration page 1", (okin_cb37.QUERY_CONFIG,)),
        ("CB37 software version", (okin_cb37.QUERY_SOFTWARE,)),
        ("Elevate and Star manufacturer keep-connect", (okin_5a.WAKE,)),
        ("DotBase software version", (okin_dotbase.QUERY_VERSION,)),
    )
    return _block(
        _table(
            ("Action", "Writes in order"),
            (
                (label, " → ".join(f"`{frame.hex(' ').upper()}`" for frame in frames))
                for label, frames in rows
            ),
        )
    )


BLOCKS = (
    (_GUIDE, "smartoffice-models", models),
    (_GUIDE, "smartoffice-gatt", gatt),
    (_GUIDE, "smartoffice-commands", commands),
)
