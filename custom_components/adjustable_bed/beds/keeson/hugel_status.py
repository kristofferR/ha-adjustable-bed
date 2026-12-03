"""Hugel Motion Plus FFE4 massage feedback."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MassageStatus:
    timer_mode: int
    wave: int
    head_strength: int
    foot_strength: int

    @property
    def total_strength(self) -> int:
        return max(self.head_strength, self.foot_strength)

    @property
    def timer_minutes(self) -> int | None:
        return self.timer_mode * 10 if self.timer_mode < 4 else None


class MassageStatusAssembler:
    """Assemble the app's two-fragment status on one subscription."""

    def __init__(self) -> None:
        self._prefix: bytes | None = None

    def receive(self, data: bytes) -> MassageStatus | None:
        if len(data) < 3 or data.startswith(b"\xed\x80\x03"):
            return None
        if data.startswith(b"\xf4\xfe\x16"):
            self._prefix = data if len(data) in (18, 19) else None
        elif self._prefix is not None:
            data = self._prefix + data
            self._prefix = None
        else:
            return None
        if len(data) < 22:
            return None
        mode = data[19] & 0x0F
        wave = data[21]
        return MassageStatus(
            timer_mode=mode if mode <= 4 else 0,
            wave=wave if wave <= 4 else 0,
            head_strength=((data[11] & 0x0F) + 1) // 2,
            foot_strength=(data[12] + 1) // 2,
        )
