"""Per-receiver feedback correction for the two myisense lighting paths."""

from dataclasses import dataclass

from ...profiles.keeson import KeesonCommands as K
from ...profiles.myisense import ZERO


@dataclass
class Light:
    secondary: bool = False
    pending: bool = False
    expected: bool | None = None
    desired: bool | None = None
    flip: bool = False
    phase: int = 0
    attempts: int = 0

    def prime(self) -> None:
        if self.expected != self.desired:
            self.flip, self.phase, self.expected = True, 4, self.desired

    def observe(self, on: bool) -> int | None:
        if self.secondary:
            return None
        if not self.pending:
            # A remote change is authoritative until we request a toggle.
            self.expected = self.desired = on
            self.attempts = 0
            return None
        if self.expected is None or self.expected == on:
            self.attempts = 0
            if self.desired == self.expected:
                self.pending = False
                self.expected = on
            return None
        self.flip = not self.flip
        self.phase = (self.phase + 1) % 5
        if self.phase:
            return None
        self.attempts += 1
        if self.attempts == 20:
            self.attempts = 0
            self.expected = self.desired = on
        return K.TOGGLE_SAFETY_LIGHTS if self.flip else ZERO
