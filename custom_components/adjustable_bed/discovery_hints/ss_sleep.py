"""SS-Sleep names. Their FFE0 service is shared with many beds."""

from ..const import BED_TYPE_SS_SLEEP
from ..profiles.ss_sleep import accepts
from ._hints import NameHint


class _ExactName(NameHint):
    """The app's whole rule: nine characters with SS and CZ anywhere in them."""

    def matches_name(self, name: str) -> bool:
        return accepts(name)


HINTS = (
    # Home Assistant needs three literal characters first, so only names that start
    # with both tokens can start discovery themselves. A bed that advertises FFE0
    # starts it with any name.
    _ExactName(patterns=("SSCZ", "CZSS"), bed_types=frozenset({BED_TYPE_SS_SLEEP}), anywhere=True),
)
