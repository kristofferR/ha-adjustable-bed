"""The Platinum app accepts an exact, case-sensitive AMB2 name prefix."""

from ..profiles.aminach import PROFILES
from ._hints import NameHint

HINTS = tuple(
    NameHint(patterns=(profile.name_prefix,), bed_types=frozenset({bed_type}))
    for bed_type, profile in PROFILES.items()
)
