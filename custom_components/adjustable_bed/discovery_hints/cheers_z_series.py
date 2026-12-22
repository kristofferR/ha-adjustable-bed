"""芝华仕智能床Z系 receiver names. Their FFE0 service is shared with many beds."""

from ..const import BED_TYPE_CHEERS_Z_SERIES
from ..profiles.cheers_z_series import FULL_REMOTE_TOKEN, NAME_TOKEN
from ._hints import names

HINTS = (
    # The app lists no name without RMT, so CZJM alone only starts a longer pattern.
    names(
        NAME_TOKEN, f"{FULL_REMOTE_TOKEN}*{NAME_TOKEN}",
        anywhere=True, bed_types={BED_TYPE_CHEERS_Z_SERIES},
    ),
)
