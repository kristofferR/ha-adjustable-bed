"""The app lists case-sensitive KSBT names of exactly thirteen characters.

The manifest admits the prefix. Detection applies the exact length and offers
this app alongside other receivers sharing that prefix.
"""

from ..const import BED_TYPE_SMART_LIFE_BASE
from ._hints import names

HINTS = (names("KSBT", bed_types={"sleep_assistant", BED_TYPE_SMART_LIFE_BASE}, connectable=True),)
