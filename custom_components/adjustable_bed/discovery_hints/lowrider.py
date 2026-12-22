"""LowRider and Power Bob Plus list any named device, so neither gives a hint.

Their service substring is a connected GATT check only. The iFLEX Remote app
also needs service FFF0, which detection checks: a hint for that generic
service would offer the app to every other bed that advertises it.
"""

from ..const import BED_TYPE_KINGTRONIC
from ..profiles.kingtronic import NAME_FRAGMENT
from ._hints import Hint, names

HINTS: tuple[Hint, ...] = (
    # FFF0's own matcher already admits every receiver detection accepts.
    names(NAME_FRAGMENT, bed_types={BED_TYPE_KINGTRONIC}, anywhere=True, manifest=False),
)
