"""Teralife 1.0.9 (9), report sections 9 to 12.

This synthetic mattress reports after the subscription and after every command.
Which sides one power on starts, the timer steps and the reported Quantilife
frequency are illustrative; the app leaves all three to the mattress.
"""

from __future__ import annotations

from scripts.wire_calls import press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_AE02 = "0000ae02-0000-1000-8000-00805f9b34fb"
_START = bytes.fromhex("050102c8c803000000")
_BOTH_OFF = bytes.fromhex("0202c8c803000000")


class Mattress:
    def __init__(self) -> None:
        # Index 0 is side B and index 1 side A, as on the wire.
        self.on = [False, False]
        self.zones = 0b0011_0101
        self.levels = {0x0F: [2, 7], 0x10: [4, 9], 0x11: [0, 19]}
        self.minutes = [15, 15]
        self.quantilife = False
        self.subscribed = False

    def _report(self, notify: Notify) -> None:
        speed, intensity, program = self.levels[0x10], self.levels[0x0F], self.levels[0x11]
        running = self.zones & (0x0F * self.on[0] | 0xF0 * self.on[1])
        notify(_AE02, bytes((
            0, 0, 0, running, self.zones, 0x10 * self.on[0] | 0x20 * self.on[1],
            *speed, *intensity, *program, self.quantilife, 0, 7, 3, 0, 0, self.minutes[0], 0,
        )))
        notify(_AE02, bytes((self.minutes[1], 30, 0, 0, 0, 3, 0, 0, 0, 0, 0, 0, 0)))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.subscribed = False
            return b""
        if uuid != _AE02:
            raise ValueError("Teralife uses AE02 only")
        if action == "subscribe":
            self.subscribed = True
        elif action == "write" and self.subscribed:
            self._command(data)
        else:
            raise ValueError("Unexpected Teralife operation")
        self._report(notify)
        return b""

    def _command(self, data: bytes) -> None:
        if data == _START:
            self.on = [True, True]
        elif data == _BOTH_OFF:
            self.on = [False, False]
        elif len(data) == 9 and data[:2] == b"\x02\x02" and data[2] < 2 and not any(data[3:]):
            self.on[data[2]] = False
        elif len(data) == 9 and data[0] == 3 and data[1] in self.levels and data[2] < 2 and data[3] < 20 and not any(data[4:]):
            self.levels[data[1]][data[2]] = data[3]
        elif len(data) == 9 and data[:2] == b"\x02\x0a" and not any(data[3:]):
            self.zones = data[2]
        elif len(data) == 8 and data[:2] == b"\x02\x0c" and data[2] < 3 and not any(data[3:]):
            for side in (0, 1):
                if data[2] in (side, 2):
                    self.minutes[side] = self.minutes[side] % 30 + 5
        elif len(data) == 9 and data[0] == 1 and data[1] in (4, 5) and not any(data[2:]):
            self.quantilife = data[1] == 4
        else:
            raise ValueError("Unknown Teralife frame")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and detail == "Contract Test Bed does not support base movement or presets.":
            return "A mattress has no motors, presets or memory."
        return None


def build(route: Route) -> Recipe:
    def zone(side: str, number: int, on: bool) -> dict:
        return set_value("switch", f"teralife_{side}_zone_{number}", on)

    return Recipe(
        Mattress(),
        finite=FiniteProbe(set_value("number", "teralife_a_speed", 12), 5, 3, cancel_only=True),
        extra={
            "both:zone_2": steps(zone("a", 2, True), zone("b", 2, True)),
            "both:speed": steps(*(set_value("number", f"teralife_{side}_speed", 20) for side in "ab")),
            "session": steps(
                set_value("switch", "teralife_both_power", True), zone("b", 1, False),
                press("teralife_a_timer"), set_value("switch", "teralife_quantilife", True),
                set_value("switch", "teralife_b_power", False),
            ),
        },
    )
