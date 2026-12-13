"""Write-only P1 receiver for six ORE comfort-bed apps.

The exhaustive command tables for OKIN Comfort Bed 1.1.6, AMERICANSTAR 1.0,
Avanti Bases 1.0.5, Bedsense Bases 1.1, Dynasty Bases 1.0.2 and MaxCoil Una
1.1.0 independently show the same words and timing. Both FFE9 and FFE4
must exist, but the apps only enable notifications locally and discard the
bits extracted from FFE4. No command reply or state report is reconstructed.
State below tracks accepted commands. It does not predict physical travel,
watchdog behavior or whether firmware applied a command.
"""

from __future__ import annotations

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

BED_TYPES = ("keeson",)
_VARIANTS = {
    "okin_comfort_bed",
    "americanstar",
    "avanti_bases",
    "bedsense_bases",
    "dynasty_bases",
    "maxcoil_una",
}
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_AXES = {
    2: ("back", "foot", "combined"),
    3: ("back", "foot", "head"),
    4: ("back", "foot", "waist", "lumbar"),
}
_PRESETS = {1: "zero_g", 2: "flat", 8: "a", 9: "b"}
_LEVELS = {0x10000020: "wave", 0x10000010: "head", 0x11000010: "foot"}
_TIMERS = {0x10000030: 10, 0x10000031: 20, 0x10000032: 30}
_DELAY_MS = 100


class OreComfortBed:
    def __init__(self, motors: int) -> None:
        self.motions = {
            1 << (2 * index + direction): (axis, way)
            for index, axis in enumerate(_AXES[motors])
            for direction, way in enumerate(("up", "down"))
        }
        self.motion: tuple[str, str] | None = None
        self.preset: str | None = None
        self.saved: set[str] = set()
        self.light: bool | None = None
        self.levels: dict[str, int] = {}
        self.timer_minutes: int | None = None
        self._since_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion is not None:
                raise ValueError("movement left running at the next command")
            self._since_ms = now_ms
        elif action == "disconnect":
            self.motion = self.preset = None
        elif action == "write":
            if uuid != _TX or len(data) != 8 or data[:3] != b"\xe5\xfe\x16":
                raise ValueError("expected an eight-byte E5 FE 16 frame on FFE9")
            if sum(data) % 256 != 255:
                raise ValueError("invalid ORE checksum")
            word = int.from_bytes(data[3:7], "big")
            if (self.motion is not None or word not in self.motions) and (
                now_ms - self._since_ms < _DELAY_MS
            ):
                raise ValueError("ORE refresh or single write arrived before 100 ms")
            self._apply(word)
            self._since_ms = now_ms
        elif action in {"read", "subscribe"}:
            raise ValueError("ORE has no command read or remote subscription")
        return b""

    def _apply(self, word: int) -> None:
        family, value = word >> 24, word & 0x00FFFFFF
        if word == 0:
            self.motion = self.preset = None
        elif word in self.motions:
            self.motion = self.motions[word]
            self.preset = None
        elif family == 0x01 and value in _PRESETS:
            self.motion, self.preset = None, _PRESETS[value]
        elif family == 0x20 and value in _PRESETS:
            self.saved.add(_PRESETS[value])
        elif family == 0x31 and value in (0, 1):
            self.light = bool(value)
        elif word in _TIMERS:
            self.timer_minutes = _TIMERS[word]
        elif (zone := _LEVELS.get(word & ~3)) is not None:
            self.levels[zone] = word & 3
        else:
            raise ValueError(f"unrecognized command word {word:08x} for the selected screen")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


def build(route: Route) -> Recipe | None:
    if route.variant not in _VARIANTS:
        return None
    chars = {uuid for group in route.layout["services"].values() for uuid in group}
    if not {_TX, _RX} <= chars:
        raise ValueError("ORE requires both FFE9 and FFE4")
    motors = route.entry_data.get("motor_count", 2)
    return Recipe(
        OreComfortBed(motors),
        extra={
            "massage:stop_then_start": steps(
                method("set_massage_level", "head", 2),
                method("set_massage_level", "foot", 1),
                method("massage_off"),
                method("massage_start"),
            ),
        },
    )
