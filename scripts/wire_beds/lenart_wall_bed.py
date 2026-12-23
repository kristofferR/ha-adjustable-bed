"""Lenart Electric Bed Concept 2.0.0 (pl.sevencomp.wallbed.wallbed_app).

From the frozen report: one opcode, then the UTC seconds of the same moment;
version 101; a one-byte cycle count; one event record per read until GATT error
14. The state bytes, the counts, the records and the travel are synthetic: the
app never decodes the state and the bed reports no position.
"""

import struct

from scripts.wire_calls import cover

from . import FiniteProbe, Notify, Recipe, Route

_SUFFIX = "c48246-774a-8687-ee4b-8ffdba3ada6f"
_COMMAND, _STATE, _CYCLES, _CLOCK, _EVENTS, _VERSION = (
    f"{prefix}{_SUFFIX}" for prefix in ("d7", "d8", "da", "dc", "dd", "e1")
)
# (code, value) of the synthetic log.
_LOG = ((1, 0), (12, 7), (18, 0))


class WallBed:
    def __init__(self) -> None:
        self.version_read = self.subscribed = False
        self.command: int | None = None
        self.cycles = 41
        self.unread = list(_LOG)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            if self.command is not None:
                raise ValueError("Every command is followed by the clock")
            if action == "disconnect":
                self.version_read = self.subscribed = False
            return b""
        if action == "read" and uuid == _VERSION and not self.version_read:
            self.version_read = True
            return b"\x65\x00"
        if action == "subscribe" and uuid == _STATE and self.version_read:
            self.subscribed = True
            notify(_STATE, b"\x00")
            return b""
        if not self.subscribed:
            raise ValueError("The app reads the version and subscribes first")
        if action == "read" and uuid == _CYCLES:
            return bytes((self.cycles,))
        if action == "read" and uuid == _EVENTS:
            if not self.unread:
                self.unread = list(_LOG)
                return b""  # A short value ends the log, as GATT error 14 does.
            code, value = self.unread.pop(0)
            return struct.pack("<q8xB3xB", 1_790_000_000, code, value)
        if action == "write" and uuid == _COMMAND and self.command is None and len(data) == 1:
            if not 1 <= data[0] <= 4:
                raise ValueError("Unknown command")
            self.command = data[0]
            return b""
        if action == "write" and uuid == _CLOCK and self.command is not None and len(data) == 4:
            self.cycles += self.command == 1
            notify(_STATE, bytes((self.command,)))
            self.command = None
            return b""
        raise ValueError(f"Unexpected {action} on {uuid}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        reasons = {
            "Contract Test Bed does not support bed sections.": "A wall bed has no sections or flat preset.",
            "Contract Test Bed does not support memory presets.": "The app has no memory.",
        }
        return reasons.get(detail)


def build(route: Route) -> Recipe:
    return Recipe(
        WallBed(),
        # The command and its clock take 7 ms each. End the press during either.
        finite=FiniteProbe(cover("wall_bed", "open"), 10, 3),
    )
