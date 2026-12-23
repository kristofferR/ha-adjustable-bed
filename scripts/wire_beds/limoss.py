"""Limoss Remote 7.1.8 (44), accepted repair 004, E-TRANSPORT, E-PACKET,
E-NATIVE, E-CAPABILITY, E-HOLD, E-MEMORY and E-SETTINGS. The historical
Limoss/Stawett route has no matching report. It uses only the legacy section
of docs/beds/limoss.md and the pre-v5 literals in tests/limoss_vectors.py.
In particular it repeats one frame, sends one STOP, and recalls unsigned
positions autonomously. It does not inherit the app's version or release rules.

Both fixtures use synthetic capabilities, versions, reply counters, immediate
feedback, missed replies and link loss. Travel is one raw unit per virtual ms
on individual channels. It is not a measured speed, an angle or a claim about
the wiring of combined keys. HA chooses write mode from the GATT properties.
The app inherits Android's default. A calibration reply proves only receipt.
"""

from __future__ import annotations

import struct

from scripts.wire_calls import cover, method, steps

from . import FiniteProbe, Notify, Recipe, Route

BED_TYPES = ("limoss", "limoss_remote")
_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_CHAR = "0000ffe1-0000-1000-8000-00805f9b34fb"
_MASK = 0xFFFFFFFF
_DELTA = 0x9E3779B9
_ZERO = bytes(4)
_CAPABILITIES = bytes.fromhex("0200000003")
_VERSIONS = (bytes.fromhex("00ff0405ff"), bytes.fromhex("0101020304"))
_DISCONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)
_CHANNELS = {0x12, 0x13, 0x22, 0x23, 0x32, 0x33, 0x42, 0x43}
_GENERIC_MOVES = {
    f"{axis}_{direction}"
    for axis in ("head", "back", "legs", "feet")
    for direction in ("up", "down")
}


def _mix(word: int, total: int) -> int:
    return ((word << 4) + 0x55551494) ^ (word + total) ^ ((word >> 5) + 0x74385555)


def _checksum(data: bytes) -> bytes:
    return bytes((sum(data) & 255,))


def dd_frame(body: bytes, counter: int) -> bytes:
    """Encode one fixed-width DD packet using the reported 16-round TEA."""
    inner = b"\xaa" + body + bytes((counter & 255,))
    left, right = struct.unpack(">II", inner + _checksum(inner))
    for cycle in range(1, 17):
        total = cycle * _DELTA & _MASK
        left = (left + _mix(right, total)) & _MASK
        right = (right + _mix(left, total)) & _MASK
    outer = b"\xdd" + struct.pack(">II", left, right)
    return outer + _checksum(outer)


def decode_dd(frame: bytes) -> tuple[bytes, int]:
    """Validate both sums on transmitted commands, independently of the app's RX parser."""
    if len(frame) != 10 or frame[0] != 0xDD or frame[-1:] != _checksum(frame[:-1]):
        raise ValueError("invalid DD envelope")
    left, right = struct.unpack(">II", frame[1:9])
    for cycle in range(16, 0, -1):
        total = cycle * _DELTA & _MASK
        right = (right - _mix(left, total)) & _MASK
        left = (left - _mix(right, total)) & _MASK
    inner = struct.pack(">II", left, right)
    if inner[0] != 0xAA or inner[-1:] != _checksum(inner[:-1]):
        raise ValueError("invalid DD plaintext")
    return inner[1:6], inner[6]


class _Limoss:
    def __init__(self, route: Route) -> None:
        self.legacy = route.bed_type == "limoss"
        self.silent_link = bool(route.receiver_options.get("silent_link"))
        self.miss_first_query = bool(route.receiver_options.get("miss_first_query"))
        self.chair = bool(route.receiver_options.get("chair_alpha"))
        self.flags = _ZERO
        self.off: set[int] = set()
        if self.legacy:
            self.positions = [16000, 32000]
            if route.receiver_options.get("four_motors"):
                self.positions.extend((48000, 0xFFFFFFFF))
            count = len(self.positions)
            self.capabilities = bytes((2, 0, count, 6, 1))
            self.keys = {op for op in _CHANNELS if op >> 4 <= count} | {0x51}
        else:
            self.flags = bytes(
                bool(route.entry_data.get(f"reverse_motor_{i}")) for i in range(1, 5)
            )
            if self.chair:
                # V13 configuration 1, with the signed extremes from V14 and V15.
                self.capabilities = bytes.fromhex("0208240114")
                self.positions = [-(2**31), 0x12345678, 144, 2**31 - 1]
                self.keys = _CHANNELS
            else:
                self.capabilities = bytes.fromhex("0208140102")
                self.positions = [16000, -32000, 48000, 64000]
                self.keys = {0x12, 0x13, 0x22, 0x23, 0x50, 0x51, 0x52, 0x53}
                light = route.entry_data.get("has_light")
                if light:
                    self.keys.add(0x70)
                    self.off.add(0x71)
                if route.entry_data.get("has_massage"):
                    self.keys.update((0x64, 0x65) if light else (0x60, 0x61, 0x62, 0x63))
                    self.off.add(0x66)
        self.queries = tuple(range(0x10, 0x10 * (len(self.positions) + 1), 0x10))
        self.expected: tuple[int, ...] = ()
        self.subscribed = False
        self.held: int | None = None
        self.targets: dict[int, int] = {}
        self.last_ms = 0
        self.rx_counter = 9 if self.chair else 0
        self.release_burst = b""
        self.remaining = 0
        self.quiet = self.silent_link
        self.interrupted: int | None = None
        # The next refresh after one 7 ms write on a finite tap or an 80 ms key.
        self.loss_deadline_ms = 87 if self.legacy else 160

    def _advance(self, now_ms: int) -> None:
        elapsed = now_ms - self.last_ms
        self.last_ms = now_ms
        if self.held is not None and self.held in _CHANNELS:
            axis = (self.held >> 4) - 1
            sign = -1 if (self.held & 1) ^ self.flags[axis] else 1
            low, high = (0, _MASK) if self.legacy else (-(2**31), 2**31 - 1)
            self.positions[axis] = min(high, max(low, self.positions[axis] + sign * elapsed))
        for axis, target in self.targets.items():
            distance = target - self.positions[axis]
            self.positions[axis] += max(-elapsed, min(elapsed, distance))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self._advance(now_ms)
        if action == "before":
            if self.remaining or self.held is not None or (self.targets and not self.legacy):
                raise ValueError("missing Limoss release before next command")
            if self.expected:
                raise ValueError("incomplete Limoss query sequence")
        elif action == "disconnect":
            self.interrupted = self.held
            self.quiet = False
            self.subscribed = False
            self.held = None
            self.remaining = 0
            self.targets.clear()
        elif uuid == _CHAR and action == "subscribe":
            self.subscribed = True
            self.expected = (2,)
        elif uuid == _CHAR and action == "write" and self.subscribed:
            body, _ = decode_dd(data)
            if reply := self._write(body):
                notify(_CHAR, dd_frame(reply, self.rx_counter))
                self.rx_counter += 1
        else:
            raise ValueError("unexpected Limoss GATT operation")
        return b""

    def _write(self, body: bytes) -> bytes | None:
        op, data = body[0], body[1:]
        if self.expected and op != self.expected[0]:
            raise ValueError(f"expected Limoss query {self.expected[0]:02x}")
        if self.remaining:
            if body != self.release_burst:
                raise ValueError("incomplete Limoss release burst")
            self.remaining -= 1
            return None
        if op == 0xFF and data == self.flags and self.held != 5:
            self._release(body)
            return None
        if op == 3 and data == _ZERO and self.held == 5:
            self._release(body)
            return None
        if self.held is not None and op != self.held:
            raise ValueError("Limoss key changed without release")
        if op - 1 in self.queries:
            self.targets[(op >> 4) - 1] = int.from_bytes(data, "big", signed=not self.legacy)
            return None
        if self.targets and not self.legacy:
            raise ValueError("Limoss recall requires STOP")
        if body == _CAPABILITIES:
            if self.miss_first_query:
                self.miss_first_query = False
                return None
            self.expected = self.queries if self.legacy else (0, 1)
            return None if self.quiet else self.capabilities
        if op in (0, 1) and self.expected and data == b"\0\0\0\x03":
            self.expected = self.expected[1:]
            return _VERSIONS[op]
        if op in self.queries and data == _ZERO and (self.expected or op == 0x10):
            self.expected = self.queries[op >> 4 :]
            if self.quiet:
                return None
            raw = self.positions[(op >> 4) - 1]
            return bytes((op,)) + raw.to_bytes(4, "big", signed=not self.legacy)
        if self.legacy and op in (0x60, 0x61, 0x62, 0x63, 0x64, 0x65, 0x70) and data == _ZERO:
            return None
        if op in self.off and data == _ZERO:
            return None
        if op in self.keys and data == self.flags:
            self.targets.clear()
            self.held = op
            return None
        if not self.legacy and op == 5 and data == self.flags:
            first = self.held is None
            self.held = op
            return bytes.fromhex("0500000000") if first else None
        raise ValueError(f"unexpected Limoss command {body.hex()}")

    def _release(self, body: bytes) -> None:
        self.held = None
        self.targets.clear()
        if not self.legacy:
            self.release_burst, self.remaining = body, 4

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.interrupted == 0x12 and declared and name == "fault:link_loss":
            if (
                self.legacy
                and self.silent_link
                and (error, detail) == ("BedNotConnectedError", _DISCONNECTED)
            ):
                return "The first link dropped between legacy back pulses"
            if self.chair and (error, detail) == ("ConnectionError", "Not connected"):
                return "The chair disconnected before the first motor 1 refresh"
        if self.legacy:
            if self.silent_link:
                if not declared and (name, error, detail) == (
                    "memory_recall_1",
                    "ValueError",
                    "This memory slot is unavailable",
                ):
                    return "The first link never reported a memory capacity"
                if declared and (name, error, detail) == (
                    "memory_program_1",
                    "ServiceValidationError",
                    "Contract Test Bed has not reported its position yet, so memory 1 was not saved. "
                    "Move the bed a little, then save again.",
                ):
                    return "No raw position reply arrived on the first link to copy into the slot"
            elif declared and (name, error, detail) == (
                "memory_recall_1",
                "ServiceValidationError",
                "Memory 1 on Contract Test Bed is empty. Save a position to it first.",
            ):
                return "The legacy slot has not been saved yet"
            return None
        if not declared and error == "ValueError":
            if (
                name in _GENERIC_MOVES
                and detail == "Use this remote's own channel controls instead"
            ):
                return "Limoss Remote exposes numbered channels instead of generic anatomical axes"
            if name == "preset_flat" and detail == "There is no flat preset in this app":
                return "Limoss Remote has a held combined-down key and no flat preset"
        if declared and error == "ValueError":
            if (
                name == "memory_recall_1"
                and detail == "Save this memory position before recalling it"
            ):
                return "The initial local slot has no saved motor rows"
            if (
                name == "calibration:unconfirmed"
                and detail == "Calibration needs explicit confirmation and a memory-capable profile"
            ):
                return "The calibration gesture requires confirmation"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or _CHAR not in route.layout.get("services", {}).get(
        _SERVICE, ()
    ):
        return None
    bed = _Limoss(route)
    if bed.legacy:
        extra = {"positions:after_taps": method("read_positions")}
        if bed.silent_link:
            extra.update(
                {
                    "fault:link_loss": method("move_back_up"),
                    "memory:save_after_reconnect": method("program_memory", 1),
                    "after_reconnect:back_up": method("move_back_up"),
                }
            )
        elif len(bed.positions) == 2:
            extra["massage:zones"] = steps(*(method("massage_zone", i) for i in range(1, 7)))
            extra["massage:outside_range"] = method("massage_zone", 7)
        extra.update(
            {
                "memory:restore": method("preset_memory", 1),
                "positions:readback": {**method("read_positions"), "before": {"wait_ms": 2000}},
            }
        )
        return Recipe(
            bed,
            finite=FiniteProbe(cover("back", "open"), 520, 230),
            extra=extra,
            loss_after_ms=45 if bed.silent_link else None,
        )

    extra = {
        "memory:sample_after_hold": method("program_memory", 2),
        "calibration:unconfirmed": method("hold_calibration", 350, confirmed=False),
        # Let the previous 80 ms write slot clear before sampling the 100 ms timer.
        "calibration:confirmed": {
            **method("hold_calibration", 350, confirmed=True),
            "before": {"wait_ms": 80},
        },
    }
    if bed.chair:
        extra["fault:link_loss"] = method("hold_control", "motor_1_up", 1000)
    extra.update(
        {
            "memory:restore": method("recall_memory", 1, hold_ms=4500),
            "memory:readback": method("program_memory", 2),
        }
    )
    return Recipe(
        bed,
        lease_control="motor_1_down" if bed.chair else "motor_1_up",
        renew=(1250, 750),
        extra=extra,
        observe_after={"button:limoss_remote_refresh_info": ("layout", "visible_opcodes")},
        loss_after_ms=120 if bed.chair else None,
        first_command=None if bed.chair else "hold_motor_1_up",
    )
