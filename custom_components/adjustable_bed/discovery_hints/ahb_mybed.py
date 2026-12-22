"""AHB MyBed shares both name fragments with other apps' receivers."""

from ..profiles.ahb_mybed import BASE_NAME, PUMP_NAME
from ._hints import Case, NameHint

HINTS = tuple(
    NameHint(
        patterns=(fragment,),
        bed_types=frozenset({bed_type}),
        case=Case.IGNORE_CASE,
        anywhere=True,
    )
    for fragment, bed_type in ((BASE_NAME, "ahb_mybed"), (PUMP_NAME, "ahb_mybed_pump"))
)
