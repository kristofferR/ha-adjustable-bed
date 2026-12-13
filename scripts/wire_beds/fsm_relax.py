"""FSM Relax 1.9/20 (075, accepted repair-001 E03–E14) and Caresse 1.3/13
(A155, E04–E16 and V-rx-05). Both reports independently describe FFE1/DD,
signed position queries and 03 recall release. The keyboard releases are
FF and 80 respectively. The handset owns memory slots.

The fixtures select eight keys and two memories. Initial raw positions,
travel rate, version values and reply timing are synthetic. Only documented
reply shapes are used. Caresse exercises the frozen calibration callback;
it proves neither physical calibration nor when a real receiver sends it.
The callback ends HA's pending guard, whereas Android keeps its settings
instance guard. Neither app establishes accessory state or physical travel.
"""

from . import Notify, Recipe, Route

BED_TYPES = ("fsm_relax", "caresse_limoss")

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
_MASK = 0xFFFFFFFF
_DELTA = 0x9E3779B9
_KEY_LEFT, _KEY_RIGHT = 0x55551494, 0x74385555
_AXES = (0x10, 0x20, 0x30, 0x40)
_CARESSE_CALIBRATION_REPLY = bytes.fromhex("dd6f6ff906b1a73ac612")  # V-rx-05


def _mix(word: int, total: int) -> int:
    return ((word << 4) + _KEY_LEFT) ^ (word + total) ^ ((word >> 5) + _KEY_RIGHT)


def _sum(data: bytes) -> bytes:
    return bytes((sum(data) & 255,))


def _frame(body: bytes, counter: int) -> bytes:
    data = b"\xaa" + body + bytes((counter & 255,))
    left = int.from_bytes(data[:4], "big")
    right = int.from_bytes(data[4:] + _sum(data), "big")
    for cycle in range(1, 17):
        total = cycle * _DELTA & _MASK
        left = (left + _mix(right, total)) & _MASK
        right = (right + _mix(left, total)) & _MASK
    outer = b"\xdd" + left.to_bytes(4, "big") + right.to_bytes(4, "big")
    return outer + _sum(outer)


def _body(frame: bytes) -> bytes:
    if len(frame) != 10 or frame[0] != 0xDD or frame[-1:] != _sum(frame[:-1]):
        raise ValueError("invalid DD envelope")
    left = int.from_bytes(frame[1:5], "big")
    right = int.from_bytes(frame[5:9], "big")
    for cycle in range(16, 0, -1):
        total = cycle * _DELTA & _MASK
        right = (right - _mix(left, total)) & _MASK
        left = (left - _mix(right, total)) & _MASK
    plain = left.to_bytes(4, "big") + right.to_bytes(4, "big")
    if plain[0] != 0xAA or plain[-1:] != _sum(plain[:-1]):
        raise ValueError("invalid DD plaintext")
    return plain[1:6]


class _Receiver:
    def __init__(self, route: Route) -> None:
        self.caresse = route.bed_type == "caresse_limoss"
        self.release = 0x80 if self.caresse else 0xFF
        chair = route.entry_data.get("product_type", "bed" if self.caresse else "chair") == "chair"
        light = not chair and route.entry_data.get("has_light", False)
        massage = not chair and route.entry_data.get("has_massage", False)
        self.keys = {0x12, 0x13, 0x22, 0x23, 0x50, 0x51}
        if not chair:
            self.keys.update((0x52, 0x53))
        elif self.caresse:
            self.keys.update((0x32, 0x33))
        if massage:
            self.keys.update((0x64, 0x65) if light else (0x60, 0x61, 0x62, 0x63))
        if light:
            self.keys.add(0x70)
        self.feature_off = {opcode for opcode, enabled in ((0x66, massage), (0x71, light))
                            if self.caresse and enabled}
        self.flags = bytes(bool(route.entry_data.get(f"reverse_motor_{axis}")) for axis in range(1, 5))
        self.positions = [48, -96, 144, 192]
        self.targets: dict[int, int] = {}
        self.held: int | None = None
        self.last_ms = 0
        self.subscribed = False
        self.ready = False
        self.version_stage = 0
        self.counter = 0

    def _advance(self, now_ms: int) -> None:
        elapsed = now_ms - self.last_ms
        self.last_ms = now_ms
        # Only draw a synthetic mapping for the individual illustrated pairs.
        if self.held in (0x12, 0x13, 0x22, 0x23, 0x32, 0x33):
            assert self.held is not None
            axis = self.held // 16 - 1
            direction = -1 if (self.held & 1) ^ self.flags[axis] else 1
            self.positions[axis] += direction * elapsed
        for axis, target in self.targets.items():
            distance = target - self.positions[axis]
            self.positions[axis] += max(-elapsed, min(elapsed, distance))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self._advance(now_ms)
        if action == "before":
            if self.held is not None or self.targets:
                raise ValueError("prior command left receiver motion active")
        elif action == "disconnect":
            self.subscribed = self.ready = False
            self.version_stage = 0
            self.held = None
            self.targets.clear()
        elif action in ("subscribe", "unsubscribe") and uuid == _CHAR:
            self.subscribed = action == "subscribe"
        elif action == "write" and uuid == _CHAR and self.subscribed:
            if reply := self._write(_body(data)):
                notify(_CHAR, reply)
        else:
            raise ValueError("unexpected FSM Relax/Caresse GATT operation")
        return b""

    def _write(self, body: bytes) -> bytes | None:
        opcode, data = body[0], body[1:]
        if body == b"\x02\0\0\0\x03":
            self.ready = True
            return self._reply(bytes((2, 8, 1, 0, 2)))
        if not self.ready:
            raise ValueError("fresh capability query required")
        if opcode in (0, 1) and data == b"\0\0\0\x03" and opcode == self.version_stage:
            self.version_stage += 1
            return self._reply(bytes((opcode, 1 + opcode, 2 + opcode, 3 + opcode, 4 + opcode)))
        if opcode in _AXES and data == bytes(4):
            axis = opcode // 16 - 1
            return self._reply(bytes((opcode,)) + self.positions[axis].to_bytes(4, "big", signed=True))
        if opcode - 1 in _AXES:
            self.targets[opcode // 16 - 1] = int.from_bytes(data, "big", signed=True)
        elif opcode == 3 and data == bytes(4):
            self.targets.clear()
        elif opcode == self.release and data == self.flags:
            self.held = None
        elif opcode in self.keys and data == self.flags:
            if self.held is not None and self.held != opcode:
                raise ValueError("keyboard key changed without release")
            self.held = opcode
        elif opcode == 5 and data == self.flags:
            if self.caresse:
                return _CARESSE_CALIBRATION_REPLY
        elif opcode not in self.feature_off or data != bytes(4):
            raise ValueError(f"unexpected keyboard body {body.hex()}")
        return None

    def _reply(self, body: bytes) -> bytes:
        self.counter += 1
        return _frame(body, self.counter)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (not self.caresse and name == "memory_recall_1"
                and error == "ValueError" and detail == "Save this memory position before recalling it"):
            return "FSM Relax 1.9 requires a local first-axis row before a recall can send positions"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or _CHAR not in route.layout.get("services", {}).get(_SERVICE, ()):
        return None
    bed = _Receiver(route)
    save = "program_memory_confirmed" if bed.caresse else "program_memory"
    extra = {
        "memory:sample_after_hold": {"method": save, "args": [2], "kwargs": {}},
        "memory:restore_after_hold": {"method": "recall_memory", "args": [1], "kwargs": {"hold_ms": 4500}},
        "memory:readback": {"method": save, "args": [2], "kwargs": {}},
    }
    if bed.feature_off:
        extra["accessories:off"] = {"method": "turn_off_features", "args": [False, False], "kwargs": {}}
    return Recipe(
        bed,
        lease_control="back_up" if bed.caresse else "command_12",
        renew=(1250, 750),
        extra=extra,
    )
