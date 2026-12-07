"""Shared controller-state keys for Malouf bed controllers."""

from __future__ import annotations

from typing import Final

from ...controller_state import StateKey

MASSAGE_REMAINING_MINUTES: Final = StateKey[int | None]("massage_remaining_minutes")
