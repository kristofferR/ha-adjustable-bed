"""ErgoSportive's new-bed list uses a shared KSBT prefix."""

from ..const import BED_TYPE_ERGOSPORTIVE
from ._hints import names

HINTS = (names("KSBT", bed_types={BED_TYPE_ERGOSPORTIVE}, connectable=True),)


def accepts_name(name: str) -> bool:
    """Apply the app's case-sensitive prefix and Java's UTF-16 length check."""
    return name.startswith("KSBT") and len(name.encode("utf-16-le", "surrogatepass")) == 26
