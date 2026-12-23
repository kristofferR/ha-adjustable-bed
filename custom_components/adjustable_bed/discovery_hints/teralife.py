"""The Teralife app lists one name. Detection requires all of it, not just the prefix."""

from ..profiles.teralife import TERALIFE
from ._hints import names

HINTS = (names(TERALIFE.name, bed_types={TERALIFE.key}),)
