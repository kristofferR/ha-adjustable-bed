"""Sleep Sophie 4.0 (com.sddq.sophie) routes over the FFFF codec."""

from __future__ import annotations

from typing import Final

from ..codec.ff_frame import BACKGROUND_TAP, control, query

READ_DELAY_MS: Final = 200
QUERY_DELAY_MS: Final = 2000
QUERY_SPACING_MS: Final = 200

# Selection checks these against the raw name, in order. The scan admission
# predicate is shared with Sophie; selection happens after the user picks it.
NAME_GROUPS: Final = (
    ("A", ("JQ", "NQ", "QMS-700", "QMS-923", "QMS-N03", "QMS-J04", "QMS-950",
           "QMS-914", "QMS-954", "IQ", "I06", "LQ", "L04")),
    ("B", ("QMS-K01", "H")),
    ("E", ("420", "443", "720")),
    ("F", ("U700",)),
    ("G", ("430", "444", "730")),
    ("D", ("KQ2", "QMS-K12")),
    ("C", ("540Q", "370Q", "QMS-MQ2", "QMS-M02", "QMS-UPS441", "QMS-UPS100",
           "QMS-442", "QMS-192", "QMS-542", "QMS-152", "QMS-UPS", "MQ")),
)
QUERY_FIELDS: Final = {
    "A": ((0x16, 9), (0x1F, 9), (0x28, 9), (0x31, 9), (0x3A, 9)),
    "B": ((0x14, 3), (0x1C, 3), (0x24, 3), (0x2C, 3), (0x3A, 9)),
    "C": ((0x18, 3), (0x20, 3), (0x28, 3), (0x30, 3), (0x38, 3)),
    "D": ((0x18, 3), (0x20, 3), (0x28, 3), (0x30, 3), (0x3A, 9)),
    "E": ((0x76, 9), (0x7F, 9), (0x64, 9), (0x6D, 9), (0x3A, 9)),
    "F": ((0x64, 9), (0x6D, 9), (0x64, 9), (0x7F, 9), (0x3A, 9)),
    "G": ((0x64, 9), (0x6D, 9), (0x76, 9), (0x7F, 9), (0x3A, 9)),
}
QUERIES: Final = {
    group: tuple(query(register, count) for register, count in fields)
    for group, fields in QUERY_FIELDS.items()
}
FRAMES: Final = frozenset({
    *(control(code) for code in (0, 3, 4, 5, 6, 7, 8, 9, 0x0F, *range(0x10, 0x1D))),
    *(
        control(code, arg=((code << 4) | action) & 0xFF)
        for code in (5, 9, 0x0A, 0x0B, 0x0F)
        for action in (0, 1, 0x0F)
    ),
    BACKGROUND_TAP,
    *(frame for sequence in QUERIES.values() for frame in sequence),
})


def query_group(name: str) -> str:
    """Return the first matching TYPE's query group."""
    for group, tokens in NAME_GROUPS:
        if group == "B" and "KQ" in name and "H" not in name and "2" not in name:
            return group
        if any(token in name for token in tokens):
            return group
    return "A"
