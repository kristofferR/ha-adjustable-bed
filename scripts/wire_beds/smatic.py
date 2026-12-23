"""S-Matic 2.0 (2.1), from its frozen report. The channel UUID and levels are synthetic."""

from __future__ import annotations

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_beds.glamour import absent_controls
from scripts.wire_calls import press, set_value


class Mattress:
    def __init__(self, channel: str) -> None:
        self.channel = channel
        # Reads count five units for a level, writes count one.
        self.raw = [50, 75]
        self.read = self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.read = self.subscribed = False
            return b""
        if action == "before":
            return b""
        if uuid != self.channel:
            raise ValueError("Unexpected S-Matic channel")
        if action == "read":
            self.read = True
            return bytes((1, 1, self.raw[0], 0, 2, self.raw[1], 0))
        if action == "subscribe" and self.read:
            self.subscribed = True
            return b""
        if action != "write" or not self.subscribed or len(data) != 7:
            raise ValueError("Unexpected S-Matic operation")
        if data == bytes.fromhex("02010000020000"):
            self.raw = [0, 0]
            notify(uuid, b"\x03")
            notify(uuid, b"\x05")
        elif (data[0], data[1], data[3], data[4], data[6]) == (1, 1, 0, 2, 0) and max(
            data[2], data[5]
        ) < 20:
            self.raw = [data[2] * 5, data[5] * 5]
        else:
            raise ValueError("Unexpected S-Matic frame")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return absent_controls(name, error, declared=declared)


def build(route: Route) -> Recipe:
    (channels,) = route.layout["services"].values()
    shoulder, hip = "smatic_shoulder_firmness", "smatic_hip_firmness"
    return Recipe(
        Mattress(channels[-1]),
        finite=FiniteProbe(set_value("number", shoulder, 12), 5, 3, cancel_only=True),
        extra={
            "shoulder:softest": set_value("number", shoulder, 1),
            "shoulder:firmest": set_value("number", shoulder, 20),
            "hip:softest": set_value("number", hip, 1),
            "hip:firmest": set_value("number", hip, 20),
            "recalibrate": press("smatic_recalibrate"),
        },
    )
