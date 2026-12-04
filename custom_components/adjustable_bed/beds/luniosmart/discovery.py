"""The app catalog is discovery vocabulary, never a physical capability table."""

from pathlib import Path
from typing import Final, TypedDict

from ... import catalog_json
from ...profiles.luniosmart import KEYWORDS


class AliasRow(TypedDict):
    id: str
    code: str
    eligible: bool


ALIASES: Final[tuple[AliasRow, ...]] = tuple(
    AliasRow(
        id=fields["id"].text(),
        code=fields["code"].text(),
        eligible=fields["eligible"].flag(),
    )
    for fields in (item.entries() for item in catalog_json.load(Path(__file__).parent, "aliases").items())
)
SCAN_CODES: Final = tuple(row["code"] for row in ALIASES if row["eligible"])


def matches(name: str) -> bool:
    return any(keyword in name for keyword in (*KEYWORDS, *SCAN_CODES))
