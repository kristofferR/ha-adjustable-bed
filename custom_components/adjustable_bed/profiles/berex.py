"""BEREX Smart Mattress 1.0.2 (4), Coway air mattresses.

The label's product ID selects the model. Setup reads it once and discards it.
"""

from __future__ import annotations

from typing import Final

from .king_care import Model

APP: Final = "berex"
LABEL: Final = "BEREX Smart Mattress"
COMPANY: Final = "COW"
# The class letter of the product ID. Any other letter is a Standard mattress.
_CLASSES: Final = {"B": "deluxe", "D": "deluxe_plus"}
_DOUBLE: Final = "KQ"

MODELS: Final = {
    f"{APP}_{key}_{sleepers}": Model(
        f"{name}, {'one sleeper' if sleepers == 'single' else 'two sleepers'}",
        single=sleepers == "single",
        posture=key == "deluxe_plus",
        comfort=key != "standard",
    )
    for key, name in (
        ("standard", "Standard"),
        ("deluxe", "Deluxe"),
        ("deluxe_plus", "DeluxePlus"),
    )
    for sleepers in ("single", "double")
}

POLL_SECONDS: Final = 4.0
# The app shows a stopping program as busy. Wait this often and long for its end.
SETTLE_SECONDS: Final = 0.5
SETTLE_ATTEMPTS: Final = 8


def identify(product_id: str, name: str | None) -> str | None:
    """Return the model when the ID belongs to the mattress with this Bluetooth name."""
    code = product_id.strip()
    if len(code) < 18 or not name:
        return None
    company, kind, size, serial = code[:3], code[4], code[5], code[13:]
    tail = f"{kind}{size}{serial}" if company == COMPANY else f"{kind}-{serial}"
    if not name.startswith(company) or not name.endswith(tail):
        return None
    sleepers = "double" if size in _DOUBLE else "single"
    return f"{APP}_{_CLASSES.get(kind, 'standard')}_{sleepers}"
