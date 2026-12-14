"""SleepIQ 5.4.11 (1787576046), P1 blob/SYCG and P2 UART/bind vectors.

The pump capture in #939 also shows the MCR reply node, acknowledgment bit,
assigned suffix and split bind. #1263 corroborates clearing presets on halt.
Identities, actuator travel, initial values, homing, preset positions,
reply timing, loss and the unbonded read error are synthetic.
"""

from __future__ import annotations

import asyncio
import json
import zlib

from scripts.wire_calls import cover, method

from . import FiniteProbe, Notify, ReadDenied, Recipe, Route

BED_TYPES = ("sleep_number", "sleep_number_mcr")

_AUTH = "8d4675a5-b5fa-42b2-b587-0ee71c46b709"
_BAM = "421e00f3-ae76-4c49-ab6e-39e4df4a5333"
_SESSION = bytes.fromhex("00112233445566778899aabbccddeeff")
_MCR_TX = "ffffd1fd-388d-938b-344a-939d1f6efee1"
_MCR_RX = "ffffd1fd-388d-938b-344a-939d1f6efee2"
# MCR PRESETS in reproduce_parsers.py, synthetic head and foot targets.
_MCR_PRESETS = {1: (32, 17), 2: (43, 12), 3: (51, 16), 4: (0, 0), 5: (33, 29), 6: (12, 0)}

# P1-sycg-parser and ENUM_DOMAINS.json.
_ANSWERS = {
    "SYAG": "king-split c360 dual",
    "SYSA": "done SKUA",
    "FWPG": "1",
    "THPG": "true",
    "CLPG": "false",
    "LBPG": "in",
}


def _blob(data: bytes) -> bytes:
    frame = b"fUzIoN" + (len(data) + 14).to_bytes(4, "little") + data
    return frame + zlib.crc32(frame).to_bytes(4, "little")


class _Motion:
    """RH, LH, RF, LF. One percentage point every 50 simulated milliseconds."""

    def __init__(self) -> None:
        self.positions = bytearray([35, 31, 22, 19])
        self.moves: dict[int, tuple[int, int, int]] = {}

    def move(self, motor: int, target: int, now_ms: int) -> None:
        if not 0 <= target <= 100:
            raise ValueError("outside receiver travel")
        self.moves[motor] = now_ms, self.positions[motor], target

    def advance(self, now_ms: int) -> None:
        for motor, (when, start, goal) in list(self.moves.items()):
            moved = min(abs(start - goal), (now_ms - when) // 50)
            self.positions[motor] = start + (moved if goal >= start else -moved)
            if self.positions[motor] == goal:
                del self.moves[motor]


def _motor(side: str, location: str) -> int:
    return {"left": 1, "right": 0}[side] + {"head": 0, "foot": 2}[location]


class Fuzion:
    loss_deadline_ms = 7135

    def __init__(self, *, bonded: bool = True, footwarmer: bool = False) -> None:
        self.footwarmer = footwarmer
        self.refusal = (
            None
            if bonded
            else {
                "error": "BleakError",
                "detail": "Insufficient authentication",
                "read": _AUTH,
                "attempts": 3,
                "connect_only": True,
            }
        )
        self.generation = 0
        self.session = b""
        self.subscribed = False
        self.written = bytearray()
        self.pending = b""
        self.light = "off 0"
        self.foot = {"left": "off 0 0", "right": "off 0 0"}
        self.modes = {(unit, side): "off 0" for unit in ("CL", "TH") for side in ("left", "right")}
        self.firmness = {"left": "55", "right": "55"}
        self.favorites = {"left": "45", "right": "45"}
        self.motion = _Motion()
        self.auto_light = "true low"
        self.responsive = {"left": "1", "right": "1"}
        self.privacy = "active"
        self.memory = {"left": (32, 17), "right": (32, 17)}
        self.preset = {"left": "none", "right": "none"}
        self.homing_until_ms = 0

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "disconnect":
            self.generation += 1
            self.session = self.pending = b""
            self.written.clear()
            self.subscribed = False
        if action == "read" and uuid == _AUTH:
            if self.refusal:
                raise ReadDenied(self.refusal["detail"])
            self.session = (int.from_bytes(_SESSION) + self.generation).to_bytes(16)
            return self.session
        if action == "subscribe" and uuid == _BAM and self.session:
            self.subscribed = True
        if action == "read" and uuid == _BAM:
            chunk, self.pending = self.pending[:35], self.pending[35:]
            return chunk
        if action != "write":
            return b""
        if uuid != _BAM or not self.subscribed:
            raise ValueError("Fuzion requires Auth and a command subscription")
        self.written.extend(data)
        if len(self.written) < 10 or len(self.written) < int.from_bytes(
            self.written[6:10], "little"
        ):
            return b""
        frame = bytes(self.written)
        self.written.clear()
        if frame != _blob(frame[10:-4]):
            raise ValueError("Fuzion blob magic, size or CRC mismatch")
        key, args = frame[10:-4].decode().split(" ", 1)
        if key == "BAMG":
            requests = json.loads(args)
            if len(requests) > 15:
                raise ValueError("too many grouped calls")
            replies = [self._reply(r["bamkey"], r["args"], now_ms) for r in requests]
            text = json.dumps(replies, separators=(",", ":"))
        else:
            text = self._reply(key, args, now_ms)

        link = self.generation

        def ready() -> None:
            if link == self.generation:
                self.pending = _blob(text.encode())
                notify(_BAM, self.session)

        asyncio.get_running_loop().call_later(0.120, ready)
        return b""

    def _reply(self, key: str, args: str, now_ms: int) -> str:
        self.motion.advance(now_ms)
        words = args.split()
        value = "ACK"
        if key == "SYCG":
            modules = "yes none" if self.footwarmer else "no heat_cool"
            value = f"dual yes yes yes {modules}" + " yes" * 10
        elif key in _ANSWERS:
            value = _ANSWERS[key]
        elif key == "ACTG":
            value = str(self.motion.positions[_motor(words[0], words[1])])
        elif key == "ACTM":
            value = " ".join(str(int(i in self.motion.moves)) for i in (0, 2, 1, 3))
        elif key in {"ACTS", "ASTM"}:
            self.motion.move(_motor(words[0], words[1]), int(words[2]), now_ms)
            self.preset[words[0]] = "none"
        elif key == "ACHA":
            self.motion.moves.clear()
            self.preset = {"left": "none", "right": "none"}
        elif key == "ACHS":
            self.homing_until_ms = now_ms + 800
            for motor in range(4):
                self.motion.move(motor, 0, now_ms)
            self.preset = {"left": "none", "right": "none"}
        elif key == "ACHG":
            value = "in_progress" if now_ms < self.homing_until_ms or self.motion.moves else "done"
        elif key == "AGCP":
            moving = any(_motor(args, axis) in self.motion.moves for axis in ("head", "foot"))
            value = "in_progress" if moving else self.preset[args]
        elif key in {"ASTP", "ACSP"}:
            goals = {
                "flat": (0, 0),
                "zero_g": (33, 29),
                "snore": (12, 0),
                "read": (43, 12),
                "watch_tv": (51, 16),
                "favorite": self.memory[words[0]],
            }
            self.preset[words[0]] = words[1]
            for axis, pos in zip(("head", "foot"), goals[words[1]], strict=True):
                self.motion.move(_motor(words[0], axis), pos, now_ms)
        elif key == "ACPS" and words[1] == "favorite":
            self.memory[words[0]] = int(words[2]), int(words[3])
        elif key == "ACFR" and words[1] in {"all", "favorite"}:
            self.memory[words[0]] = (32, 17)
        elif key == "PSNS":
            self.firmness[words[0]] = words[1]
        elif key == "SNCG":
            value = f"0 {self.firmness[args]} {self.firmness[args]}"
        elif key == "SNFS":
            self.favorites[words[0]] = words[1]
        elif key == "SNFG":
            value = self.favorites[args]
        elif key == "SPRG":
            value = self.privacy
        elif key == "SPRS":
            self.privacy = args
        elif key == "LRAG":
            value = self.responsive[args]
        elif key == "LRAS":
            self.responsive[words[0]] = words[1]
        elif key == "UBAG":
            value = self.auto_light
        elif key == "UBAS":
            self.auto_light = args
        elif key == "UBLG":
            value = self.light
        elif key == "UBLS":
            self.light = args
        elif key == "FWTG":
            value = self.foot[args]
        elif key == "FWTS":
            self.foot[words[0]] = f"{words[1]} {words[2]} {words[2]}"
        elif key in {"CLMG", "THMG"}:
            value = self.modes[key[:2], args]
        elif key in {"CLMS", "THMS"}:
            self.modes[key[:2], words[0]] = " ".join(words[1:])
        elif key not in {"SYRS", "SYTS"}:
            raise ValueError(f"unmodelled Fuzion request {key} {args}")
        return "PASS:" + value

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and error == "timeout"
            and detail == "Sleep Number response deadline expired"
        ):
            return "Lost the pending BAM reply before its deadline"
        if (
            name == "connect"
            and self.refusal
            and error == self.refusal["error"]
            and detail == self.refusal["detail"]
        ):
            return "Auth reads require a bonded link"
        if (
            not self.footwarmer
            and not declared
            and name in {"turn_footwarming_off", "turn_footwarming_on"}
            and error == "ValueError"
            and detail == "The warming module is not present on the requested side"
        ):
            return "Heat/cool module selected instead of a standalone foot warmer"
        if (
            self.footwarmer
            and not declared
            and name == "turn_thermal_on"
            and error == "ValueError"
            and detail == "No thermal module present on this Sleep Number bed"
        ):
            return "Standalone foot warmers are fitted without a heat/cool module"
        return None


def _checksum(body: bytes) -> bytes:
    total = sum((len(body) - i) * b for i, b in enumerate(body))
    return (total & 65535).to_bytes(2, "big")


class MCR:
    """UART binding, split-king position and control queries (report P2)."""

    loss_deadline_ms = 907

    def __init__(self) -> None:
        self.subscribed = False
        self.generation = 0
        self.bound = False
        self.client = bytes(2)
        self.bed = bytes.fromhex("5678")
        self.buffer = bytearray()
        self.motion = _Motion()
        self.light = bytearray([75, 45])
        self.outlets: dict[int, bytes] = {}
        self.preset = [0, 0]
        self.memory = [_MCR_PRESETS.copy(), _MCR_PRESETS.copy()]
        self.pressure = bytearray([50, 50])
        self.favorites = bytearray([45, 60])
        self.massage = [bytearray(11), bytearray(11)]
        self.warming = [bytes(3), bytes(3)]

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "subscribe" and uuid == _MCR_TX:
            self.subscribed = True
        if action == "disconnect":
            self.generation += 1
            self.subscribed = self.bound = False
            self.buffer.clear()
        if action != "write":
            return b""
        if not self.subscribed or uuid != _MCR_RX:
            raise ValueError("MCR needs a UART subscription")
        self.buffer.extend(data)
        if len(self.buffer) < 12 or len(self.buffer) < 14 + (self.buffer[11] & 15):
            return b""
        raw = bytes(self.buffer)
        self.buffer.clear()
        body = raw[2:-2]
        if raw[:2] != b"\x16\x16" or raw[-2:] != _checksum(body) or body[:3] != body[5:8]:
            raise ValueError("bad MCR frame")
        node, opcode, sub = body[0], body[8], body[9] >> 4
        payload = body[10:]
        if len(payload) != body[9] & 15:
            raise ValueError("bad MCR length")
        if (node, opcode) == (2, 0):
            if body[1:5] != bytes(4) or len(payload) != 8 or self.bound:
                raise ValueError("expected an unbound MCR client")
            # The client suffix and split bind follow #939. The initial
            # reply's zero destination is a simulation assumption.
            self.client = payload[-2:]
            self.bound = True
            result = payload + self.client
        else:
            if not self.bound or body[1:5] != self.client + self.bed:
                raise ValueError("incorrect client or destination after MCR bind")
            result = self._command(node, opcode, sub, payload, now_ms)
            if (node, opcode) == (2, 0x12):
                # GetPumpStatusCall uses the reply subfield for the chamber type.
                sub = 1  # dual
        # The same capture shows reply class one lower and ACK high bit set.
        source = bytes([node - 1]) + self.bed
        reply = (
            source
            + (self.client if opcode else bytes(2))
            + source
            + bytes([opcode | 0x80, sub << 4 | len(result)])
            + result
        )
        frame = b"\x16\x16" + reply + _checksum(reply)
        link = self.generation

        def send(chunk: bytes) -> None:
            if link == self.generation:
                notify(_MCR_TX, chunk)

        loop = asyncio.get_running_loop()
        loop.call_later(0.100, send, frame[:13])
        loop.call_later(0.120, send, frame[13:])
        return b""

    def _command(self, node: int, op: int, sub: int, data: bytes, now_ms: int) -> bytes:
        self.motion.advance(now_ms)
        match node, op:
            case 0x72, 0x12:
                return bytes([0x71, 0x01, 0x51, 0x41])
            case 0x72, 0x11:
                return b""
            case 0x02, 0x02:
                pass
            case 0x42, 0x28:
                return bytes(5)
            case 0x42, 0x13:
                self.outlets[sub] = data
            case 0x42, 0x14:
                return self.outlets.get(sub, bytes(3))
            case 0x02, 0x61:
                return bytes([1, 0, 1, 0])  # two standard chambers
            case 0x02, 0x12:
                return bytes([0, *self.pressure])
            case 0x02, 0x14:
                return bytes(self.favorites)
            case 0x02, 0x11:
                self.pressure[sub] = data[1]
            case 0x02, 0x13:
                self.favorites[sub] = data[0]
            case 0x42, 0x25:
                return bytes([2, *self.light, 31, 7, 0, 0])
            case 0x42, 0x12:
                moving = [int(i in self.motion.moves) for i in range(4)]
                return bytes(
                    [
                        64 | int(any(moving)),
                        *self.motion.positions,
                        *bytes(4),
                        *moving,
                        0,
                        self.preset[1] << 4 | self.preset[0],
                    ]
                )
            case 0x42, 0x1A:
                return bytes(self.massage[sub])
            case 0x42, 0x2A:
                return self.warming[sub]
            case 0x42, 0x29:
                self.warming[sub] = data
            case 0x42, 0x24:
                for side, level in enumerate(data[1:]):
                    if level != 255:
                        self.light[side] = level
            case 0x42, 0x15:
                head, foot = self.memory[sub][data[0]]
                self.preset[sub] = data[0]
                self.motion.move(sub, head, now_ms)
                self.motion.move(sub + 2, foot, now_ms)
            case 0x42, 0x11:
                for offset in (0, 2):
                    if data[offset] != 255:
                        self.motion.move(sub + offset, data[offset], now_ms)
                massage = self.massage[sub]
                for offset in (4, 5, 6):
                    if data[offset] != 255:
                        massage[offset - 3] = data[offset]
                if data[10:] != b"\xff\xff":
                    massage[5:7] = data[10:]
            case 0x42, 0x16:
                if data[0] not in _MCR_PRESETS:
                    raise ValueError("unknown MCR preset")
                self.memory[sub][data[0]] = (
                    self.motion.positions[sub],
                    self.motion.positions[sub + 2],
                )
            case 0x52, 0x1B if data[:4] in {b"MFUL", b"MFUR", b"MFFL", b"MFFR"}:
                motor = (2 if data[2:3] == b"F" else 0) + int(data[3:4] == b"L")
                self.motion.move(motor, int(data[4:].split(b"_")[0]), now_ms)
            case 0x52, 0x1B if data in {b"MFHL110", b"MFHR110"}:
                side = int(data[3:4] == b"L")
                self.preset[side] = 0
                for motor in (side, side + 2):
                    self.motion.moves.pop(motor, None)
            case 0x52, 0x1B if data[:4] in {b"MFRL", b"MFRR"}:
                slot = int(data[4:])
                self.memory[int(data[3:4] == b"L")][slot] = _MCR_PRESETS[slot]
            case _:
                raise ValueError(f"unmodelled MCR operation {node:02x}/{op:02x}/{sub} {data.hex()}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Sleep Number command belongs to an ended BLE session"
        ):
            return "MCR refuses to continue a query on an ended session"
        return None


def build(route: Route) -> Recipe:
    if route.bed_type == "sleep_number" and route.receiver_options.get("bonded") is False:
        return Recipe(Fuzion(bonded=False))
    read = method("read_positions")
    reconnect = {"fault:link_loss": read, "after_reconnect:read_positions": read}
    if route.bed_type == "sleep_number_mcr":
        command = "async_execute_sleep_number_command"
        extra = {
            "pressure:left": method("set_sleep_number_setting_for_side", "left", 55),
            "pressure:save_right": method(
                command, "firmness_favorite", {"side": "right", "firmness": 65}
            ),
            "pressure:readback": method("query_config"),
            "foundation:flat": method("preset_flat"),
            "foundation:stop_right": method(command, "stop", {"side": "right"}),
            "foundation:readback": read,
            **reconnect,
        }
        # Let status and pinch preflight complete before interrupting the motor.
        move = cover("back_right", "open")
        return Recipe(MCR(), finite=FiniteProbe(move, 625, 475), extra=extra, loss_after_ms=50)
    if route.receiver_options.get("footwarmer"):
        # Interrupt after the move reply so the halt has its own acknowledgment.
        return Recipe(
            Fuzion(footwarmer=True),
            finite=FiniteProbe(cover("back", "open"), 400, 300),
            extra={"warming:readback": method("query_config")},
        )
    # The early STOP races an outstanding acknowledgment. Let its final
    # notification arrive before starting the independent link-loss probe.
    extra = {"after_stop:read_positions": {**read, "before": {"wait_ms": 200}}, **reconnect}
    return Recipe(Fuzion(), extra=extra, loss_after_ms=50)
