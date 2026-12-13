"""Nightstand 3.3.3.8 union-repair-005, fixed-mode central dashboard.

Synthetic runtime inputs from native_model.py's interleaving/login vectors.
"""

from __future__ import annotations

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from . import Notify
from .reverie import Motion

_WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
_NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
_HOME = bytes.fromhex("be150000")
_APP = b"1122"
_SESSION = bytes.fromhex("10203040")
_PREFIX = bytes(x for pair in zip(_HOME, _APP, strict=True) for x in pair)


def _block(label: bytes, data: bytes, *, decrypt: bool = False) -> bytes:
    cipher = Cipher(algorithms.AES(_PREFIX + label), modes.ECB())
    ctx = cipher.decryptor() if decrypt else cipher.encryptor()
    return ctx.update(data) + ctx.finalize()


def _mix(data: bytes) -> bytes:
    return bytes(n ^ _SESSION[i % 4] for i, n in enumerate(data))


def _wrap(frame: bytes) -> bytes:
    count = 16 - len(frame[6:]) % 16
    return b"\x06" + frame[1:6] + _mix(_block(b"EVENTKEY", frame[6:] + bytes([count]) * count))


def _unwrap(frame: bytes) -> bytes:
    data = _block(b"EVENTKEY", _mix(frame[6:]), decrypt=True)
    count = data[-1]
    if not 1 <= count <= 16 or data[-count:] != bytes([count]) * count:
        raise ValueError("invalid Pairlink padding")
    return b"\x03" + frame[1:6] + data[:-count]


class Pairlink(Motion):
    def __init__(self) -> None:
        super().__init__()
        self.logged_in = False
        self.joined = False
        self.first = {0xA8, 0xA9}
        self.state = {
            5: 30, 6: 25, 7: 76, 8: 35, 9: 152, 10: 61, 11: 0, 12: 2, 13: 1, 14: 20, 17: 1,
        }

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "unsupported":
            # Nightstand union 005, P4 fixed dashboard commands.
            return {
                "neck_up": "R510L has head, foot and lumbar axes only",
                "preset_tv": "R510L offers flat, zero gravity and anti-snore presets",
                "massage_toggle": "R510L uses separate strength and stop controls",
            }.get(name)
        if (error == "ValueError" and name in {f"memory_program_{n}" for n in range(1, 5)}
                and detail == "This bed cannot save memory positions"):
            return "The R510L dashboard recalls slots 1 to 4 but cannot save them"
        if (not declared and name in {"massage_head_down", "massage_foot_down"} and error == "ValueError"
                and detail == "Pairlink massage intensity must be between 0 and 10"):
            return "A relative decrement after massage off would set level −1"
        return None

    @staticmethod
    def event(command: int, field: int, value: int, notify: Notify) -> None:
        envelope = bytes.fromhex("03ffffffff2011223344")
        notify(_NOTIFY, _wrap(envelope + bytes([2, command, field, value])))

    def report(self, axis: int, notify: Notify) -> None:
        self.event(0xA7, axis + 1, self.levels[axis], notify)

    def status(self, selector: int, notify: Notify) -> None:
        if 1 <= selector <= 3:
            self.report(selector - 1, notify)
        else:
            self.event(0xA7, selector, self.state[selector], notify)

    def dashboard(self, frame: bytes, now: int, notify: Notify) -> None:
        if not self.joined or frame[:6] != bytes.fromhex("03ffffffff20") or frame[10] != 1:
            raise ValueError("expected a joined dashboard broadcast")
        self.advance(now)
        op, value, arg = frame[11:]
        if op in {0xA8, 0xA9}:
            # Initial sync marks each supported selector dirty. Thereafter changes
            # arrive as individual A7 events, with no pending bits left to poll.
            flags = (0xF7, 0x3F) if op == 0xA8 else (1, 0)
            self.event(op, *(flags if op in self.first else (0, 0)), notify)
            self.first.discard(op)
            return
        if op == 0xA7:
            if value == 0x20:
                self.status(arg, notify)
            else:
                selector = {16: 7, 17: 8, 18: 9, 19: 10, 20: 13, 21: 12, 22: 14}[value]
                self.state[selector] = arg
                self.status(selector, notify)
            return
        if arg != 0:
            raise ValueError("unexpected dashboard trailer")
        if 1 <= op <= 9:
            axis, action = divmod(op - 1, 3)
            if not action and value <= 100:
                self.levels[axis] = value
                self.run(axis, 0, now, notify)
            elif (action == 2 and not value) or (action < 2 and value == 255):
                self.run(axis, (1, -1, 0)[action], now, notify)
            else:
                raise ValueError("invalid axis movement")
        elif op in {28, 98, 101} or 41 <= op <= 44:
            self.stop()
            if 41 <= op <= 44:
                self.levels = self.memory[op - 40].copy()
            else:
                self.levels[:2] = {28: [0, 0], 98: [38, 29], 101: [19, 0]}[op]
            for axis in range(3):
                self.report(axis, notify)
        elif op in {92, 93}:
            self.state[17] = 93 - op
            self.status(17, notify)
        elif op == 72:
            for selector in (5, 6, 12):
                self.state[selector] = 0
                self.status(selector, notify)
        elif op in {77, 79}:
            if value and value not in range(20, 66, 5):
                raise ValueError("invalid massage strength")
            selector = 5 if op == 77 else 6
            self.state[selector] = value
            self.status(selector, notify)
        else:
            raise ValueError(f"unsupported dashboard command {op:x}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.stop()
            self.logged_in = self.joined = False
            self.first = {0xA8, 0xA9}
        if action == "subscribe":
            if uuid != _NOTIFY:
                raise ValueError("wrong Pairlink characteristic")
            notify(_NOTIFY, b"\x01\x19" + _block(b"LOGINKEY", _HOME + _SESSION + bytes([0xAA]) * 8))
        if action != "write":
            return b""
        if uuid != _WRITE:
            raise ValueError("unexpected Pairlink command characteristic")
        if data == bytes.fromhex("021968fccf83d25e0e70c9f4e3ac2fb729b4"):
            self.logged_in = True
            notify(_NOTIFY, bytes.fromhex("023108"))
        elif data == bytes.fromhex("0120") and self.logged_in:
            self.joined = True
        elif data == bytes.fromhex("011a") and self.logged_in:
            notify(_NOTIFY, bytes.fromhex("021a") + now_ms.to_bytes(4, "little"))
        elif data.startswith(b"\x06"):
            if not self.logged_in:
                raise ValueError("request before login")
            self.dashboard(_unwrap(data), now_ms, notify)
        else:
            raise ValueError(f"unhandled Pairlink request {data.hex()}")
        return b""
