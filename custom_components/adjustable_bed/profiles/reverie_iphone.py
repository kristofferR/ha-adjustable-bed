"""Types shared by the Reverie iPhone profiles."""

from dataclasses import dataclass
from typing import Literal, NamedTuple

type Module = Literal["108", "110"]


@dataclass(frozen=True, slots=True)
class Receiver:
    """What the app reads from a bed's exact Bluetooth name."""

    module: Module
    massage_step: int = 1
    # The older 108 module sends a shorter status and stores no alarm.
    old: bool = False


class Setting(NamedTuple):
    """A comfort setting: raw 0-100 positions and massage levels 0-10."""

    head: int
    foot: int
    third: int
    head_massage: int | None = 0
    foot_massage: int | None = 0


@dataclass(frozen=True, slots=True)
class Travel:
    """How long the app allows the head and foot for a move."""

    head_s: float
    foot_s: float
    shortest_s: float = 0.0

    def seconds(
        self, current: tuple[int | None, int | None], target: tuple[int, int]
    ) -> tuple[float, float]:
        """Return the head and foot time; an unknown position counts as the far end."""

        def one(now: int | None, to: int, span: float, full: float) -> float:
            distance = max(to, 100 - to) if now is None else abs(now - to)
            return max(distance / span * full, self.shortest_s) if distance else 0.0

        return (
            one(current[0], target[0], 75.0, self.head_s),
            one(current[1], target[1], 80.0, self.foot_s),
        )
