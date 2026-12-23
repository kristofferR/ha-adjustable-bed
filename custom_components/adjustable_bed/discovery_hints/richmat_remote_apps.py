"""Names the Richmat remote apps list, one hint per brand.

The apps scan by name only, case-sensitive and anywhere in the name.
"""

from ..beds.rmcontrol.discovery import scan_words
from ..const import RICHMAT_REMOTE_APPS
from ._hints import Case, Hint, names

HINTS: tuple[Hint, ...] = tuple(
    names(*scan_words(app), bed_types={app}, case=Case.EXACT, anywhere=True)
    for app in RICHMAT_REMOTE_APPS
)
