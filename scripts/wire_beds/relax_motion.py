"""Relax Motion 1.5.0 (521), E-SELECT, E-GATT, E-P1/P2, E-REPLY and E-NEWBOX.

GATT layouts and reply latency are synthetic. The response uses the report's
sleep-true-reply vector as the initial state. Motion and memory track requested
targets only. Neither protocol reports measured angles.

The older page can use the P1 builder, though its one-byte scanner cannot
discover 500. The Cheers pages exercise conditional branches of this APK.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import Notify, Recipe, Route

_SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_SLEEP_REPLY = bytes.fromhex("de82011203000000")
_P2_STOP = bytes.fromhex("0000000000")
_CONTROL_ERROR = (
    "This control is unavailable for the selected Relax Motion model, app page or current state."
)
_MEMORY_ERROR = "Choose a memory slot supported by the selected Relax Motion model."
_PRESETS = {"preset_anti_snore", "preset_tv", "preset_zero_g"}
_AXES = {0x103: "back", 0x107: "legs", 0x10B: "lumbar"}
_P2_MOVES = {
    1: ("back", 1),
    2: ("back", -1),
    4: ("legs", 1),
    8: ("legs", -1),
    16: ("lumbar", 1),
    32: ("lumbar", -1),
}


@dataclass(frozen=True)
class Product:
    axes: tuple[str, ...]
    presets: bool = False
    light: bool = False
    massage: bool = False
    memory: int = 0


_PRODUCTS = {
    14: Product(("all_motors",)),
    31: Product(("back", "legs", "lumbar"), presets=True, light=True, memory=5),
    32: Product(("back", "legs"), presets=True, light=True, massage=True, memory=5),
    500: Product(("back", "legs"), memory=5),
    725: Product(("back", "legs", "lumbar")),
}

type Target = tuple[str, int]


class Receiver:
    def __init__(self, route: Route, page: str, number: int) -> None:
        self.page = page
        self.product = _PRODUCTS[number]
        self.p2 = page == "relax" and number > 450
        self.memory_slots = self.product.memory
        if page == "cheers_en":
            self.memory_slots = 0
        elif self.p2:
            self.memory_slots = min(1, self.memory_slots)
        services: dict[str, list[str]] = route.layout["services"]
        if number > 450:
            chars = services.get(_SERVICE, next(iter(services.values())))
        else:
            chars = next(reversed(services.values()))
        properties: dict[str, list[str]] = route.layout["properties"]
        self.writer = [
            char
            for char in chars
            if {"write", "write-without-response"}.intersection(properties[char])
        ][-1]
        self.notifications = tuple(
            char for char in chars if {"notify", "indicate"}.intersection(properties[char])
        )
        self.subscribed: list[str] = []
        self.queries = 0
        self.snore_ready = False
        self.target: Target | None = None
        self.motion: Target | None = None
        self.memory: dict[int, Target | None] = {}
        self.settings: dict[int, int] = {}
        self.rhythm = 0
        self.massage = [0, 0]
        self.light: int | None = None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if (
            detail == _MEMORY_ERROR
            and not self.memory_slots
            and name
            in {
                "memory_program_1",
                "memory_recall_1",
            }
        ):
            if self.page == "cheers_en":
                return "The alternative page only populates memory under the Chinese label."
            return "This route has no reachable memory slot."
        if detail != _CONTROL_ERROR:
            return None
        if name in _PRESETS and (self.p2 or not self.product.presets):
            return "This product exposes the recovery preset only."
        if name in {"lights_on", "lights_off"} and (self.p2 or not self.product.light):
            return "This product and page have no light toggle."
        if name == "massage_off" and (self.p2 or not self.product.massage):
            return "This product and page have no massage controls."
        if self.product.axes == ("all_motors",) and name in {
            "head_up",
            "head_down",
            "back_up",
            "back_down",
            "legs_up",
            "legs_down",
            "feet_up",
            "feet_down",
        }:
            return "Storage Bed has a combined actuator only."
        return None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            if uuid not in self.notifications:
                raise ValueError("wrong Relax Motion notification characteristic")
            self.subscribed.append(uuid)
        elif action == "disconnect":
            self.subscribed.clear()
            self.queries = 0
            self.snore_ready = False
            self.motion = None
        elif action == "write":
            if uuid != self.writer:
                raise ValueError("wrong Relax Motion writer")
            if self.p2:
                self._newbox(data)
            else:
                self._legacy(data, notify)
        elif action != "before":
            raise ValueError(f"unexpected Relax Motion operation: {action}")
        return b""

    def _move(self, axis: str, target: int) -> None:
        self.motion = self.target = (axis, target)

    def _newbox(self, data: bytes) -> None:
        if data == _P2_STOP:
            self.motion = None
            return
        if len(data) == 9 and data[-2:] == b"\x00\xc0":
            if data[:3] == b"\xee\x01\x05":
                mask = int.from_bytes(data[3:7], "big")
                if mask in _P2_MOVES:
                    axis, direction = _P2_MOVES[mask]
                    if axis in self.product.axes:
                        self._move(axis, direction)
                        return
                elif mask == 0x08000000:
                    self._move("flat", 0)
                    return
                elif mask == 0x00010000 and self.memory_slots:
                    self.motion = self.target = self.memory.get(1)
                    return
            elif data[:7] == bytes.fromhex("ee020506050000") and self.memory_slots:
                self.memory[1] = self.target
                return
        raise ValueError(f"invalid new-box frame {data.hex()}")

    def _legacy(self, data: bytes, notify: Notify) -> None:
        if len(data) != 8:
            raise ValueError(f"invalid P1 frame length: {data.hex()}")
        pid = data[1]
        cid = int.from_bytes(data[2:4], "little")
        value = int.from_bytes(data[4:], "little")
        if (pid, cid, value) == (2, 0x1201, 0) and self.queries < len(self.subscribed):
            target = self.subscribed[self.queries]
            self.queries += 1
            self.snore_ready = True
            notify(target, _SLEEP_REPLY)
        elif pid == 3 and (
            cid == 0x1101
            and 10 <= value <= 6000
            and value % 10 == 0
            or self.snore_ready
            and cid == 0x1103
            and value in (0, 1)
            or self.snore_ready
            and cid == 0x1105
            and value <= 7200
            and value % 60 == 0
        ):
            self.settings[cid] = value
        elif pid != 1 or not self._legacy_control(cid, value):
            raise ValueError(f"invalid P1 command {data.hex()}")

    def _legacy_control(self, cid: int, value: int) -> bool:
        if self.product.light and cid == 0x501 and 0xFFFFFF00 <= value <= 0xFFFFFFFF:
            self.light = value & 255
            return True
        if cid in _AXES:
            axis = _AXES[cid]
            if axis not in self.product.axes or value not in (0, 10000):
                return False
            self._move(axis, value)
            return True
        if value:
            return False
        if cid == 1:
            self.motion = None
        elif cid in (0x100, 0x104, 0x108) and self.memory_slots:
            axis = _AXES[cid + 3]
            if axis not in self.product.axes:
                return False
            if self.motion is not None and self.motion[0] == axis:
                self.motion = None
        elif cid == 0x111 or cid == 0x110 and self.product.axes == ("all_motors",):
            self._move("all_motors", int(cid == 0x110))
        elif cid in (0x301, 0x302, 0x303) and self.product.presets:
            self._move("preset", cid)
        elif cid == 0x601 and self.page.startswith("cheers_"):
            self._move("comfort", 1)
        elif 0x310 <= cid < 0x310 + 2 * self.memory_slots:
            slot, recall = divmod(cid - 0x310, 2)
            if recall:
                self.motion = self.target = self.memory.get(slot + 1)
            else:
                self.memory[slot + 1] = self.target
        elif cid == 0x500 and self.product.light:
            self.light = None
        elif self.product.massage:
            return self._massage(cid)
        else:
            return False
        return True

    def _massage(self, cid: int) -> bool:
        if cid == 0x200:
            self.rhythm = 0
            self.massage = [0, 0]
        elif self.page == "cheers_en":
            return False
        elif self.page == "cheers_zh" and cid in (0x230, 0x231):
            self.rhythm = cid - 0x22F
        elif self.rhythm and 0x220 <= cid <= 0x222:
            self.massage[0] = cid - 0x21F
        elif self.rhythm and 0x228 <= cid <= 0x22A:
            self.massage[1] = cid - 0x227
        elif not self.rhythm and cid in (0x123, 0x124):
            self.massage[cid - 0x123] = 0
        elif not self.rhythm and 0x201 <= cid <= 0x206:
            zone, level = divmod(cid - 0x201, 3)
            self.massage[zone] = level + 1
        else:
            return False
        return True


def build(route: Route) -> Recipe | None:
    page = route.variant or route.entry_data.get("protocol_variant", "relax")
    if page not in ("relax", "legacy", "cheers_en", "cheers_zh"):
        return None
    value = str(route.entry_data.get("product_type", ""))
    if not value.isascii() or not value.isdecimal():
        return None
    number = int(value)
    if number not in _PRODUCTS:
        return None
    return Recipe(Receiver(route, page, number), renew=(1250, 750))
