"""HA can index a leading INTEX marker or name. Detection still requires both."""

from ..const import BED_TYPE_INTEX
from ..profiles.intex import MARKER, PROFILES
from ._hints import manufacturer, names

_marker = bytes.fromhex(MARKER)
HINTS = (
    manufacturer(
        int.from_bytes(_marker[:2], "little"), data_start=_marker[2:], bed_types={BED_TYPE_INTEX}
    ),
    names(*PROFILES, anywhere=True, device_name_only=True, bed_types={BED_TYPE_INTEX}),
)
