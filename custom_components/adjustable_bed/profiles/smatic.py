"""S-Matic 2.0 (2.1): the Starsprings mattress, its names and its channel."""

from __future__ import annotations

from collections.abc import Collection
from typing import Final

# The app looks for these anywhere in the name, in any case.
NAME: Final = "smatic"
SHORT_NAME: Final = "c&d"

# Seconds. The app reports a problem when calibration stays silent this long.
CALIBRATION_REPLY: Final = 5
# Bounds of this integration for one read or subscription, and one write.
OPERATION_TIMEOUT: Final = 10
WRITE_TIMEOUT: Final = 3


def matches(name: str | None) -> bool:
    return name is not None and any(token in name.lower() for token in (NAME, SHORT_NAME))


def is_channel(properties: Collection[str]) -> bool:
    """The app has no UUIDs. It takes a characteristic that reads, notifies and writes."""
    return {"read", "notify"}.issubset(properties) and not {
        "write",
        "write-without-response",
    }.isdisjoint(properties)
