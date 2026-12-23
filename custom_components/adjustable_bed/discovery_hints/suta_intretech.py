"""SUTA (Intretech) scans by name containing ``suta`` (excluding ``suta voice*``)."""

from ..const import BED_TYPE_SUTA_INTRETECH
from ..profiles import suta_intretech as app
from ._hints import Case, Hint, names

HINTS: tuple[Hint, ...] = (
    names(
        *(prefix for prefix, _ in app.MODEL_NAME_PREFIXES),
        bed_types={BED_TYPE_SUTA_INTRETECH},
    ),
    names("suta", bed_types={BED_TYPE_SUTA_INTRETECH}, case=Case.EXACT),
    names(
        "suta",
        bed_types={BED_TYPE_SUTA_INTRETECH},
        case=Case.IGNORE_CASE,
        anywhere=True,
        manifest=False,
    ),
)
