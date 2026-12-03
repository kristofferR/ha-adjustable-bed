"""The single-receiver TSI RFP app profile."""

from __future__ import annotations

from typing import Final

SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dc4179"
WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dc4179"
NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dc4179"
CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
AB: Final = 0
BURST_COUNT: Final = 3
BURST_INTERVAL_MS: Final = 100
STATUS_REPLY_SECONDS: Final = 2.0
STATUS_FRESH_SECONDS: Final = 10.0


def receiver_confirmed(address: object, confirmed: object) -> bool:
    """Bind the owner's app confirmation to this exact receiver."""
    return (
        isinstance(address, str)
        and bool(address)
        and isinstance(confirmed, str)
        and address.casefold() == confirmed.casefold()
    )
