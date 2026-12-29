"""SmartOffice standing desk frames and notifications."""

from dataclasses import dataclass
from typing import Final

ERRORS: Final = {
    0x0E: "duty_cycle_timeout",
    0x1E: "temperature_high",
    0x2E: "overweight",
    0x3E: "short_circuit",
    **{0xE0 + code: f"error_{code}" for code in range(1, 10)},
}


def frame(key: int) -> bytes:
    return b"\x00\x00\xaa" + key.to_bytes(2, "big") + b"\x00\x00\x55"


@dataclass(frozen=True, slots=True)
class DeskNotice:
    height: float | None = None
    unit: str | None = None
    status: str | None = None


class DeskParser:
    """Keep the error debounce separate from freely repeated height reports."""

    def __init__(self) -> None:
        self._last = b""
        self._last_at = 0.0

    def feed(self, data: bytes, now: float) -> DeskNotice | None:
        if len(data) < 2 or data[0] != 0xAA:
            return None
        if data == self._last and now - self._last_at < 0.2:
            return None
        tag = data[1]
        if tag == 0x0A and len(data) >= 5:
            high, middle, low = (value & 0x0F for value in data[2:5])
            if data[3] & 0xF0:
                return DeskNotice(10 * high + middle + low / 10, "inch", "normal")
            return DeskNotice(float(100 * high + 10 * middle + low), "cm", "normal")
        if (status := ERRORS.get(tag)) is not None:
            self._last, self._last_at = data, now
            return DeskNotice(status=status)
        # Even an unknown tag can complete a pending memory write.
        return DeskNotice()
