"""The five Paulsvee Labs remotes of December 2026, from their frozen reports.

나우슬립 1.0.68, 노바앤슬립 1.0.10, 베드스테이 1.0.4, 모션샵 1.0.5 and 웨일슬립 1.2.34. A bed
sends nothing but its answer to a save, and only the CB37 format can carry one.
"""

from scripts.wire_calls import method

from . import Notify, Recipe, Route

BED_TYPES = ("nowsleep", "whale_sleep")

_NORDIC = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NORDIC_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_CONFIG = bytes.fromhex("2a000005810901ffff00002225124b")
_SAVED = bytes.fromhex("2a000001050125")
_WAYS = {0: (0, 0), 1: (1, 0), 2: (-1, 0), 4: (0, 1), 8: (0, -1), 5: (1, 1), 10: (-1, -1)}
_RICHMAT_WAYS = {
    0x6E: (0, 0), 0x24: (1, 0), 0x25: (-1, 0), 0x26: (0, 1), 0x27: (0, -1), 0x29: (1, 1), 0x2A: (-1, -1),
}
_RICHMAT_PRESETS = {0x31, 0xAC, 0x79, 0x2E, 0x2F}
_KEY_PRESETS = {0x08000000, 0x2000, 0x1000, 0x10000, 0x40000}


class Bed:
    """Two motors that run while a key repeats and end with STOP."""

    loss_deadline_ms = 450

    def __init__(self, fmt: str, *, memory_2: bool) -> None:
        self.format, self.memory_2 = fmt, memory_2
        self.way = (0, 0)
        self.position = [40, 40]
        self.moved_at = 0
        self.configured = fmt != "cb37"
        self.saved: dict[int, tuple[int, ...]] = {}
        self.lost_hold = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_hold |= self.way != (0, 0)
            self.way, self.configured = (0, 0), self.format != "cb37"
        elif action == "before":
            if self.way != (0, 0):
                raise ValueError("A movement was left running")
        elif action == "write":
            self._write(data, now_ms, notify)
        elif action not in ("subscribe", "unsubscribe"):
            raise ValueError(f"The apps never {action} on {uuid}")
        return b""

    def _decode(self, data: bytes) -> tuple[str, int]:
        """The kind of a frame and its number, read as the report describes it."""
        if self.format == "byte" and len(data) == 1:
            return "richmat", data[0]
        if self.format == "frame" and data[:3] == b"\x6e\x01\x00" and len(data) == 5:
            if sum(data[:4]) & 0xFF == data[4]:
                return "richmat", data[3]
        if self.format == "cb37":
            if data == _CONFIG:
                return "config", 0
            if data == bytes.fromhex("aa0000010200"):
                return "key", 0
            if data[:6] == b"\x2a\x00\x00\x01\x01\x04" and len(data) == 10:
                return "key", int.from_bytes(data[6:], "little")
            if data[:6] == b"\x2a\x00\x00\x01\x03\x01" and len(data) == 7:
                return "position", data[6]
            if data[:6] == b"\xaa\x00\x00\x01\x05\x01" and len(data) == 7:
                return "save", data[6]
        if self.format == "64bit" and data[:2] == b"\x08\x02" and data[6:] == bytes(4):
            return "key", int.from_bytes(data[2:6], "big")
        if self.format == "ffe5" and data[:3] == b"\xe6\xfe\x16" and len(data) == 9:
            if data[7] == 0 and ~sum(data[:8]) & 0xFF == data[8]:
                return "key", int.from_bytes(data[3:7], "little")
        raise ValueError(f"Not a {self.format} frame: {data.hex()}")

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        kind, number = self._decode(data)
        if kind == "config":
            self.configured = True
            return
        if not self.configured:
            raise ValueError("The app asks for the configuration before any command")
        for motor, way in enumerate(self.way):
            moved = self.position[motor] + way * (now_ms - self.moved_at) // 100
            self.position[motor] = max(0, min(100, moved))
        self.moved_at = now_ms
        ways = _RICHMAT_WAYS if kind == "richmat" else _WAYS if kind == "key" else {}
        if number in ways:
            way = ways[number]
            if way != (0, 0) and self.way not in ((0, 0), way):
                raise ValueError("A movement replaced another without STOP")
            self.way = way
            return
        if self.way != (0, 0):
            raise ValueError("A preset or save interrupted a movement")
        if kind == "save" and number == 0x25 or kind == "richmat" and number in (0x2B, 0x2C):
            self.saved[number] = tuple(self.position)
            if kind == "save":
                notify(_NORDIC_NOTIFY, _SAVED)
            return
        if kind == "richmat" and number in _RICHMAT_PRESETS:
            return
        second = number == (6 if kind == "position" else 0x40000)
        known = {1, 2, 5, 6, 9} if kind == "position" else _KEY_PRESETS
        if number not in known or second and not self.memory_2:
            raise ValueError(f"The app never sends {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and self.lost_hold and error == "BedNotConnectedError":
            return "The link dropped during a hold, so its STOP could not be sent."
        if error != "ServiceValidationError":
            return None
        if name.startswith("memory_program"):
            return "The app has no frame that saves this position in this format."
        if declared:
            return None
        if name in ("head_up", "head_down", "feet_up", "feet_down"):
            return "The app moves the back and the legs, never the head or feet alone."
        return None


def build(route: Route) -> Recipe | None:
    choice = route.entry_data.get("product_type")
    writers = {uuid for chars in route.layout["services"].values() for uuid in chars}
    if choice == "richmat":
        fmt = "byte" if _NORDIC in writers else "frame"
    elif _NORDIC in writers:
        fmt = "64bit" if choice == "other" else "cb37"
    elif _FFE9 in writers:
        fmt = "ffe5"
    else:
        return None
    slots = 2 if route.bed_type == "nowsleep" else 1
    saves = 2 if choice == "richmat" else int(fmt == "cb37")
    return Recipe(
        Bed(fmt, memory_2=slots == 2),
        renew=(1200, 800),
        stop_ms=2050,
        extra={
            **{f"recall:{slot}": method("preset_memory", slot) for slot in range(1, slots + 1)},
            **{
                f"save_confirmed:{slot}": method("program_memory_confirmed", slot)
                for slot in range(1, saves + 1)
            },
            "fault:link_loss": method("move_back_up"),
            "after_reconnect:move": method("move_back_down"),
        },
        loss_after_ms=400,
    )
