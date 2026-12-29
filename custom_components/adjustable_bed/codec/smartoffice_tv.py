"""SmartOffice TV mount frames and notification parsing."""

from dataclasses import dataclass
from typing import Final

_STATUS: Final = {1: "resetting", 3: "motor_disconnected", 4: "overload"}
FAULT_STATUSES: Final = frozenset({_STATUS[3], _STATUS[4]})
_MOTION: Final = {0: "opening", 1: "closing", 2: "stopped"}
_MODES: Final = {0: "manual", 1: "auto"}


def frame(command: int, payload: bytes = b"\x00") -> bytes:
    length = len(payload) + 3
    # The app's lazy payload checksum iterator is never consumed.
    return (
        bytes((0xAE, 0xA7, length, command))
        + payload
        + bytes(((length + command) & 0xFF, 0xBC, 0xB7))
    )


@dataclass(frozen=True, slots=True)
class TvNotice:
    status: str
    rotation: str
    tilt: str
    mode: str | None


class TvParser:
    """Accept early fields of truncated messages without caching them."""

    def __init__(self) -> None:
        self._last = b""
        self._last_at = 0.0

    def feed(
        self, data: bytes, now: float, *, accept_repeated_fault: bool = False
    ) -> TvNotice | None:
        if not data.startswith(b"\xae\xa7") or len(data) < 7:
            return None
        status = _STATUS.get(data[4], "normal")
        if (
            data == self._last
            and now - self._last_at < 1.2
            and not (accept_repeated_fault and status in FAULT_STATUSES)
        ):
            return None
        if len(data) >= 9:
            self._last, self._last_at = data, now
        return TvNotice(
            status,
            _MOTION.get(data[5], "stopped"),
            _MOTION.get(data[6], "stopped"),
            _MODES.get(data[7]) if len(data) >= 8 else None,
        )
