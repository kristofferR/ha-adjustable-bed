"""Paramount Active Sleep 1.3.5 P1 receiver from frozen report A96.

ANALYSIS E-wire/E-auth/E-spec/E-parsers and NSOperation.getResponseCode
establish the exchanges. The December 5 addendum Q1/Q2 separates app templates
and warning timing from wire fields. Capabilities, serial, stored ID, initial
state, travel rates and immediate notification delivery are synthetic.
On link loss the simulated goal is cleared but the observed pose persists
through a fresh handshake; physical behavior on disconnect is unverified.
"""

from functools import reduce
from operator import xor

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method

_SERVICE = "bc2f4cc6-aaef-4351-9034-d66268e328f0"
_CHANNEL = "06d1e5e7-79ad-4a71-8faa-373789f7d93c"
_STORED_ID = b"0123456789ABCDEF"  # A96 authentication-synthetic16 vector
_BOUNDS = ((0, 70), (0, 30), (20, 50), (0, 10))
# Limit bits for each physical axis. Combination additionally checks bit 3.
_AXIS_LOCKS = (1, 2, 4, 16)
_DIRECTIONS = {
    0x01: (0, 0, 0, 0),  # Multi-button safety state suspends travel.
    0x02: (1, 0, 0, 0),
    0x03: (-1, 0, 0, 0),
    0x04: (0, 1, 0, 0),
    0x05: (0, -1, 0, 0),
    0x06: (0, 0, 1, 0),
    0x07: (0, 0, -1, 0),
    0x08: (1, 1, 0, 0),
    0x09: (-1, -1, 0, 0),
    0x10: (0, 0, 0, -1),
    0x11: (0, 0, 0, 1),
}


class _Bed:
    loss_deadline_ms = 464
    loss_write_count = 2

    def __init__(
        self,
        *,
        base: bool = True,
        mattress: bool = True,
        analyzer: bool = True,
    ) -> None:
        self.base = base
        self.mattress = mattress
        self.analyzer = analyzer
        self.subscribed = False
        self.handshake = 0
        self.pose = [10000, 5000, 42000, 0]  # Thousandths of the reported units.
        self.goal: tuple[int, ...] | None = None
        self.lost_moving = False
        self.updated_at = 0
        self.lock_mask = 0
        self.fast = 0
        self.pressure = bytes.fromhex("21436583")  # Six zones and sound on.
        self.sequence = 0

    def _advance(self, now_ms: int) -> None:
        elapsed = now_ms - self.updated_at
        self.updated_at = now_ms
        if self.goal is None:
            return
        for axis, (goal, rate) in enumerate(zip(self.goal, (12, 9, 5, 4), strict=True)):
            travel = elapsed * rate * (1 + self.fast)
            delta = goal - self.pose[axis]
            self.pose[axis] += max(-travel, min(travel, delta))

    def _posture(self) -> bytes:
        return bytes((position // 1000) & 255 for position in self.pose)

    def _motion(self, payload: bytes) -> bytes:
        selector, *targets = payload
        if selector != 0x16 and targets != [127] * 4:
            raise ValueError("invalid Active Sleep arrow padding")
        if selector == 0:
            self.goal = None
        else:
            if selector in _DIRECTIONS:
                targets = [
                    255 if not direction else (low if direction < 0 else high)
                    for direction, (low, high) in zip(
                        _DIRECTIONS[selector],
                        _BOUNDS,
                        strict=True,
                    )
                ]
            elif selector != 0x16:
                raise ValueError("unknown Active Sleep movement selector")
            if selector in (8, 9) and self.lock_mask & 8:
                raise ValueError("Active Sleep combination motor is locked")
            goal = []
            for target, current, (low, high), lock in zip(
                targets,
                self.pose,
                _BOUNDS,
                _AXIS_LOCKS,
                strict=True,
            ):
                if target == 255:
                    goal.append(current)
                elif not low <= target <= high or self.lock_mask & lock:
                    raise ValueError("unavailable Active Sleep movement target")
                else:
                    goal.append(target * 1000)
            self.goal = tuple(goal)
        # NSOperation maps FREE_TERMINATE to 34 too. NSManager parses its
        # position fields and drops the delegate callback for TERMINATE.
        return bytes((selector,)) + self._posture() + b"\0"

    def _write(self, opcode: int, payload: bytes) -> bytes:
        if opcode == 0x81 and self.handshake == 0:
            self.handshake = 1
            return b"TEST0001"
        if opcode == 0x82 and self.handshake == 1:
            self.handshake = 2
            return bytes(
                (
                    0x31 if self.analyzer else 0,
                    0,
                    0,
                    0x13 if self.base else 0,
                    0,
                    0,
                    0x21 if self.mattress else 0,
                    0,
                    0,
                )
            )
        if opcode == 0x84 and self.handshake == 2:
            if payload == _STORED_ID:
                self.handshake = 3
                return b"\0"
            return b"\x01"  # NSConstants.NS_AUTH_FAIL
        if self.handshake != 3 or opcode in (0x81, 0x82, 0x84):
            raise ValueError(
                "Active Sleep requires serial, specification and authentication in order"
            )
        if self.base:
            match opcode:
                case 0xB1:
                    return bytes(bound for limits in _BOUNDS for bound in limits) + b"\x1f"
                case 0xB2:
                    return self._posture() + bytes((self.lock_mask, 0, self.fast, 0))
                case 0xB3:
                    mask, reserved, speed = payload
                    if mask & ~31 or reserved or speed not in (0, 1):
                        raise ValueError("invalid Active Sleep bed settings")
                    self.lock_mask, self.fast = mask, speed
                    return b""
                case 0xB4:
                    return self._motion(payload)
        if self.mattress:
            if opcode == 0xC1:
                return self.pressure + bytes(12)
            if opcode == 0xC2:
                if payload[3] & 0x20:
                    raise ValueError("Active Sleep Fukatto uses bit 4 on writes")
                if (payload[3] & 0x0F) not in (1, 3, 5, 11, 12, 15):
                    raise ValueError("unknown Active Sleep mattress mode")
                self.pressure = payload
                return b""
        if self.analyzer and opcode == 0xA2:
            self.sequence = (self.sequence + 1) % 256
            return bytes((self.sequence,)) + bytes(9) + bytes((75, 72))
        raise ValueError(f"Active Sleep operation {opcode:02x} is absent on this product")

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        self._advance(now_ms)
        if action == "before":
            if self.goal is not None:
                raise ValueError("Active Sleep movement ended without STOP")
        elif action == "disconnect":
            self.lost_moving = self.goal is not None and self.goal[0] == 0
            self.goal = None
            self.handshake = 0
            self.subscribed = False
        elif action == "subscribe" and uuid == _CHANNEL:
            self.subscribed = True
        elif action == "write" and uuid == _CHANNEL and self.subscribed:
            if len(data) < 3 or reduce(xor, data, 0):
                raise ValueError("invalid Active Sleep checksum")
            opcode, count = data[:2]
            payload = data[2:-1]
            expected = {0x84: 16, 0xB3: 3, 0xB4: 5, 0xC2: 4}.get(opcode, 0)
            if count != expected or len(payload) != count:
                raise ValueError("invalid Active Sleep request length")
            reply = self._write(opcode, payload)
            notify(_CHANNEL, bytes((opcode & 0x7F, len(reply))) + reply)
        else:
            raise ValueError("Active Sleep requires its subscribed write characteristic")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_moving
            and (error, detail)
            == (
                "BedNotConnectedError",
                "The bed connection changed. Reconnect before trying again.",
            )
        ):
            return "The Active Sleep hold lost its original link after two head-down writes."
        if not declared or error != "ServiceValidationError":
            return None
        if name == "button:active_sleep_height_ack" and detail == (
            "There is no active bed height warning to acknowledge."
        ):
            return "Height acknowledgement requires an active warning."
        if name == "height:blocked" and detail == (
            "Bed height warning: check clearance and the area beneath the bed. "
            "Acknowledge the bed height warning before lowering again."
        ):
            return "An unacknowledged model 3 height warning inhibits the first lowering write."
        return None


def build(route: Route) -> Recipe | None:
    """The capture layout has the P1 GATT channel and all three presence flags."""
    if (
        route.bed_type != "active_sleep"
        or route.variant is not None
        or route.layout.get("services", {}).get(_SERVICE) != [_CHANNEL]
        or set(route.layout.get("properties", {}).get(_CHANNEL, ())) != {"write", "notify"}
    ):
        return None
    extra = {
        "height:approach_warning": method("hold_control", "height_down", 1150),
        "height:blocked": method("hold_control", "height_down", 500),
        "height:acknowledge": method("press", "acknowledge"),
        "height:acknowledged_move": method("hold_control", "height_down", 500),
    }
    loss = route.receiver_options.get("movement_link_loss") is True
    if loss:
        extra["fault:link_loss"] = method("hold_control", "head_down", 650)
        extra["after_reconnect:head"] = method("hold_control", "head_up", 400)
    return Recipe(bed=_Bed(), renew=(1400, 600), extra=extra, loss_after_ms=325 if loss else None)
