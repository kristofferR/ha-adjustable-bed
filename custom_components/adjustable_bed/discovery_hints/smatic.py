"""S-Matic mattresses by name. The app has no service to look for."""

from ..profiles.smatic import NAME, SHORT_NAME
from ._hints import Case, names

HINTS = (
    names(NAME, bed_types={"smatic"}, case=Case.IGNORE_CASE, anywhere=True),
    # Too short to start discovery. Setup offers the app for it instead.
    names(SHORT_NAME, bed_types={"smatic"}, case=Case.IGNORE_CASE, anywhere=True, manifest=False),
)
