"""Shared controller-state keys for Malouf bed controllers."""

from __future__ import annotations

from typing import Final

from ...controller_state import StateKey

MASSAGE_REMAINING_MINUTES: Final = StateKey[int | None]("massage_remaining_minutes")

# Passive OKIN-BLE (FFE4) links have no status query and take ~4.0-4.5 s after
# notification subscription before streaming periodic F4 FE 16 status frames.
LEGACY_LIGHT_REPORT_WAIT_SECONDS: Final = 6.0
