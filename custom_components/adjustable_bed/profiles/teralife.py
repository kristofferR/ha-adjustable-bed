"""Teralife 1.0.9 (9), one two-sided massage mattress on a single receiver."""

from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class TeralifeProfile:
    key: str = "teralife"
    # The app lists only this exact name and shows it as "Teralife".
    name: str = "Bioquantico"


TERALIFE: Final = TeralifeProfile()
