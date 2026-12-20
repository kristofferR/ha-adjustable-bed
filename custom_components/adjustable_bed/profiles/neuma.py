"""Neuma By Duroflex 1.0.1 (7), two chambers on a single receiver."""

from dataclasses import dataclass
from typing import Final

from ..execution import ExecutionCapabilities


@dataclass(frozen=True, slots=True)
class NeumaProfile:
    key: str = "neuma"
    name_prefix: str = "Neuma"
    connection_wait: int = 10
    ready_wait: int = 3
    operation_timeout: int = 15
    pressure_cycles: int = 5
    pressure_delay: float = 1
    status_delay: float = 0.5
    poll_gap: float = 1
    ignore_polls: int = 10
    queen_step: int = 26
    default_step: int = 34
    execution: ExecutionCapabilities = ExecutionCapabilities()

    def matches(self, platform_name: str | None, local_name: str | None) -> bool:
        name = platform_name or local_name
        return isinstance(name, str) and name.startswith(self.name_prefix)

    def duration(self, old: int, new: int, size: str | None) -> int:
        step = self.queen_step if size == "queen" else self.default_step
        return (1 + (abs(old - new) + 5) // 10) * step


NEUMA: Final = NeumaProfile()
PROFILES: Final = {NEUMA.key: NEUMA}
