"""HomeLink 22.8. Synthetic registration, angle travel and state, independent of the sender."""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_HEADER = bytes.fromhex("5e367bc4")
_DID = bytes.fromhex("010203040506")
_TEMP = bytes.fromhex("deadc0de")


def _mask(data: bytes, key: bytes) -> bytes:
    return bytes(byte ^ key[i % len(key)] for i, byte in enumerate(data))


def _unpack(value: bytes) -> tuple[bytes, bytes]:
    state = [1, 1, 0, 0, 1, 0, 1]
    out = bytearray()
    for b in bytes(15) + value:
        for i in range(8):
            b ^= state[6] << i
            state = [state[6], *state[:3], state[3] ^ state[6], *state[4:6]]
        out.append(b)
    raw = bytes(out[15:])
    if raw.startswith(bytes.fromhex("8ef0aac34383")):
        inner = raw[6:-2]
    elif raw[:2] in (b"\x5a\xa5", b"\xa5\x5a"):
        inner = raw[2:]
    else:
        raise ValueError("invalid radio prefix")
    return _mask(inner[:4], _HEADER), inner[4:]


class Bed:
    def __init__(self, address: int, key: bytes) -> None:
        self.high, self.low = divmod(address, 256)
        self.key = key
        self.paired = address != 17
        self.seq = 32
        self.angles = [45, 15]
        self.last = 0
        self.speed = [0, 0]

    def _report(self) -> bytes:
        self.seq = self.seq % 255 + 1
        health = bytes.fromhex("12340146500a0204030101") + bytes(self.angles) + b"\x87"
        body = bytes((self.low, 0, 0xE0)) + health + b"\0"
        h = bytes((0x40 + self.high, self.seq, self.key[3]))
        return (
            b"\xa5\x5a"
            + _mask(h + bytes([(sum(h) + sum(body)) & 255]), _HEADER)
            + _mask(body, self.key)
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            return b""
        if action != "advertise" or uuid != "manufacturer:fff0":
            raise ValueError("unexpected HomeLink transport")
        header, encoded = _unpack(data)
        kind = header[0] >> 4
        key = {0: _HEADER, 2: _TEMP}.get(kind, self.key)
        body = _mask(encoded, key)
        if (sum(header[:3]) + sum(body)) & 255 != header[3]:
            raise ValueError("bad manufacturer checksum")
        if kind == 0 and body == bytes(12):
            return bytes.fromhex("4d177bc4010203040506b8afdeadc0de")
        if kind == 2 and body == _DID + b"\x11\x01" + self.key:
            self.paired = True
            return bytes.fromhex("6e163bca143137411225481624320452")
        if not self.paired or header[0] != 0xD0 + self.high:
            raise ValueError("unregistered or wrong network address")
        for i, speed in enumerate(self.speed):
            self.angles[i] = min(60, max(0, self.angles[i] + speed * ((now_ms - self.last) // 100)))
        self.last = now_ms
        if body[:2] == b"\x00\x40":
            if body[2] not in (0, 15) or body[3:] != bytes(
                [0, self.low, int(self.low != 0)]
            ) + bytes(12):
                raise ValueError("bad query")
            return self._report()
        if body[1] != self.low or body[0] not in (0x42, 0x72):
            raise ValueError("invalid target")
        for pos in range(2, 2 + (body[0] >> 4) - 1, 3):
            axis, size, arg = body[pos : pos + 3]
            if size != 1:
                raise ValueError("bad length")
            if axis in (1, 2) and arg in (0, 1):
                self.speed[axis - 1] = 1 if not arg else -1
            elif axis == 3 and arg == 0:
                self.speed = [0, 0]
            elif axis in (4, 5):
                self.angles[axis - 4] = arg
            else:
                raise ValueError("unexpected bed action")
        return self._report()

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError":
            if (
                name in {"head_up", "head_down", "feet_up", "feet_down"}
                and "additional motors" in detail
            ):
                return "The bed has only back and leg axes."
            if name in {"memory_program_1", "memory_recall_1"} and "memory presets" in detail:
                return "Saved positions are stored locally."
        return None


def build(route: Route) -> Recipe | None:
    address = route.entry_data.get("homelink_address")
    if address not in (17, 256, 273, 529) or route.layout.get("services"):
        return None
    key = bytes.fromhex("10203040" if address == 17 else "abcd01ef")
    return Recipe(
        Bed(address, key),
        lease_control="back_up",
        extra={
            "scene": method("set_motor_positions", {"back": 15, "legs": 40}),
            "poll": method("read_positions"),
        },
    )


def command(value: bytes, key: bytes, address: int) -> bytes | None:
    """Extract a selected bed's action from an observed advertisement."""
    header, body = _unpack(value)
    if header[0] != 0xD0 + (address >> 8):
        return None
    data = _mask(body, key)
    if data[0] not in (0x42, 0x72) or data[1] != address & 255:
        return None
    return data[2 : 1 + (data[0] >> 4)]
