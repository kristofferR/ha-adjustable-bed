"""ErgoBQ's scan-name tokens lead to a separate product service-data check."""

from ..profiles.ergobq import SCAN_NAMES
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    names(*SCAN_NAMES, bed_types={"ergobq"}, anywhere=True, connectable=True),
)
