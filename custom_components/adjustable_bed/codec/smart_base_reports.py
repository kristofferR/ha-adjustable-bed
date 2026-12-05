"""Checksummed capability reports from the Smart Base 1.3.1 data channel."""

from typing import Final

from .richmat import is_valid

_HEADERS: Final = (
    "6e90", "6e08", "6e94", "6e92", "6e97", "6e070101", "6e070102",
    "6e090100", "6e0e0001", "6e0e0003", "6e1a0001", "6e1a0002", "6e1a0003",
)
_MAX_HEX_CHARS: Final = 4096


def _first_record(suffix: str, width: int) -> bytes | None:
    for header in _HEADERS:
        while (index := suffix.find(header)) >= 0 and index + width <= len(suffix):
            candidate = bytes.fromhex(suffix[index:index + width])
            if is_valid(candidate):
                return candidate
            suffix = suffix[index + 4:]
    return None


class ReportBuffer:
    """Reassemble notifications with the app's header and record-width priority."""

    def __init__(self) -> None:
        self._buffer = ""

    def feed(self, data: bytes) -> bytes | None:
        if len(self._buffer) > 100 and data.startswith(b"\x6e"):
            self._buffer = ""
        self._buffer = (self._buffer + data.hex())[-_MAX_HEX_CHARS:]
        size = len(self._buffer)
        if size < 10:
            return None
        if (size >= 32 and _first_record(self._buffer, 32)) or (
            size < 32 and _first_record(self._buffer, 14)
        ):
            # The app consumes these records before entering the bed observers.
            self._clear()
            return None
        frame = _first_record(self._buffer, 10)
        if frame is not None:
            self._clear()
        return frame

    def _clear(self) -> None:
        self._buffer = "6e" if self._buffer.endswith("6e") else ""
