"""Movita's shared name prefixes can offer app selection."""

from ..const import BED_TYPE_MOVITA
from ..profiles.movita import NAME_PREFIXES
from ._hints import Case, Hint, names

HINTS: tuple[Hint, ...] = (
    # Match generic Okin names only at an explicit name boundary in the manifest.
    names(
        NAME_PREFIXES[0], f"{NAME_PREFIXES[1]} ",
        bed_types={BED_TYPE_MOVITA}, case=Case.IGNORE_CASE, connectable=True,
    ),
)
