"""Bed Operation (com.paramount.bedcontrol) 3.0.4, P1 BUTTON10.

E_TRANSPORT, E_SESSION, E_RESPONSES and E_PARSERS establish the ongoing query and
indication sequence. E_CONTROL, E_UI and E_SAVE establish held motion,
neutral release and the full settings exchange. The sealed static vectors
provide sample settings and posture. The first not-ready observation,
initial data, travel, link-loss timing and position freeze, serial,
characteristic properties and indication latency are synthetic.
The GATT roles follow the application's operations.
No hardware watchdog, received checksum or ongoing registration reply is
assumed. The app sends AUTH_REQ during setup; HA also exposes the literal
as a button on the ongoing connection.
"""

from __future__ import annotations

from functools import reduce
from operator import xor

from scripts import wire_calls

from . import Notify, Recipe, Route

_SERVICE = "32112022-0177-49cf-a554-254de334cae0"
_WRITE = "34670381-0ca7-47bc-abe3-e1e0dbf25240"
_INDICATE = "34670381-0ca7-47bc-abe3-e1e0dbf25241"
_SERIAL_SERVICE = "4a01231e-b9dd-469a-a33f-58ae392be7b0"
_SERIAL = "4e87d8b0-a810-44da-bd51-e4f983ed88a0"
_BOUNDS = ((0, 75), (0, 30), (20, 70), (0, 255))
_LINK_LOSS_MS = 160
_EMPTY_RANGE_PROBES = {
    f"number:paramount_{axis}_{field}={value}"
    for axis, (minimum, maximum) in zip(
        ("head", "legs", "height", "gearing"), _BOUNDS[:3] + (_BOUNDS[0],), strict=True
    )
    for field, value in (("min", maximum), ("max", minimum))
}
_RATES = (2, 2, 3, 2)  # Thousandths of each reported unit per millisecond.
_MOVES = {
    1: (0, 0, 0, 0),  # Concurrent push has no independently decoded axis target.
    2: (1, 0, 0, 0),
    3: (-1, 0, 0, 0),
    4: (0, 1, 0, 0),
    5: (0, -1, 0, 0),
    6: (0, 0, 1, 0),
    7: (0, 0, -1, 0),
    8: (1, 1, 0, 0),
    9: (-1, -1, 0, 0),
}


class Paramount:
    # Loss happens during the reply pacing interval; the next submission
    # notices the lost link at the 167 ms refresh boundary.
    loss_deadline_ms = 167

    def __init__(self) -> None:
        self._subscribed = False
        self._discovery = 0
        self._observed = False
        self.settings = bytes.fromhex("00 01 02 03 1e 0a 28 00 4b 1e ff 05")
        self._position = [30_000, 10_000, 40_000, 5_000]
        self._moved_at = 0
        self._target = self._position.copy()
        self.motion = 0

    @property
    def posture(self) -> bytes:
        return bytes(value // 1000 for value in self._position)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion:
                raise ValueError("Paramount motion ended without neutral release")
            return b""
        if action == "disconnect":
            self._advance(now_ms)
            self.motion = 0
            self._target = self._position.copy()
        if (action in {"subscribe", "unsubscribe"} and uuid == _INDICATE) or action == "disconnect":
            self._subscribed = action == "subscribe"
            self._discovery = 0
            self._observed = False
            return b""
        if action == "read" and uuid == _SERIAL and self._discovery >= 2:
            return bytes.fromhex("01 23 45 67 89 ab")
        if action != "write" or uuid != _WRITE or not self._subscribed:
            raise ValueError("Paramount exchange requires the write and indication channels")
        if len(data) < 4 or data[0] != 0x40 or data[2] != len(data) - 4 or reduce(xor, data):
            raise ValueError("invalid Paramount request header, length or XOR")

        opcode, payload = data[1], data[3:-1]
        if opcode == 0x86 and payload == b"AUTH_REQ":
            # Only the setup path documents a registration result and link transition.
            return b""
        if self._discovery < 3 and opcode != 0x81 + self._discovery:
            raise ValueError("Paramount must observe ready, then request device info and settings")
        if opcode == 0x81 and not payload:
            response = b"\x06" if self._observed else b"\x05"
            self._observed = True
            if response == b"\x06" and self._discovery == 0:
                self._discovery = 1
        elif opcode == 0x82 and not payload:
            response = bytes((0, 1, 2, 3, 4, 5, 20, 70, 8, 9, 0x1F, 11, 12, 13))
            self._discovery = max(self._discovery, 2)
        elif opcode == 0x83 and not payload:
            response = self.settings
            self._discovery = 3
        elif opcode == 0x84 and len(payload) == 5:
            response = self._control(payload, now_ms)
        elif opcode == 0x85 and len(payload) == 12:
            self.settings = payload
            response = b""  # Reply 05 carries no interpreted fields.
        else:
            raise ValueError(f"unsupported Paramount request {data.hex()}")
        notify(_INDICATE, bytes((0x40, opcode - 0x80, len(response))) + response)
        return b""

    def _control(self, payload: bytes, now_ms: int) -> bytes:
        operation, values = payload[0], payload[1:]
        if operation in (0x16, 0x17):
            targets = values
        elif (operation == 0 or operation in _MOVES) and values == bytes(4):
            targets = ()
        else:
            raise ValueError("invalid Paramount control operation or targets")
        if self.motion and operation not in (0, self.motion):
            raise ValueError("Paramount motion changed without neutral release")

        self._advance(now_ms)
        self.motion = operation
        if targets:
            self._target = [
                position if value == 255 and axis < 3 else value * 1000
                for axis, (position, value) in enumerate(zip(self._position, targets, strict=True))
            ]
        else:
            self._target = [
                position if direction == 0 else (bounds[1] if direction > 0 else bounds[0]) * 1000
                for position, bounds, direction in zip(
                    self._position,
                    _BOUNDS,
                    _MOVES.get(operation, (0, 0, 0, 0)),
                    strict=True,
                )
            ]
        return bytes((operation, *self.posture, 0xA8, 0xFF))

    def _advance(self, now_ms: int) -> None:
        elapsed = now_ms - self._moved_at
        for axis, (position, target, rate) in enumerate(
            zip(self._position, self._target, _RATES, strict=True)
        ):
            step = rate * elapsed
            self._position[axis] = min(max(target, position - step), position + step)
        self._moved_at = now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The synthetic link loss prevents more writes before a new connection."
        if (
            declared
            and name in _EMPTY_RANGE_PROBES
            and (error, detail) == ("ValueError", "Minimum must be lower than maximum")
        ):
            return "The local range probe sets one end to the other, leaving no travel."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    properties = route.layout.get("properties", {})
    if (
        route.bed_type != "paramount"
        or route.variant not in (None, "auto")
        or not {_WRITE, _INDICATE} <= set(services.get(_SERVICE, ()))
        or _SERIAL not in services.get(_SERIAL_SERVICE, ())
        or "write" not in properties.get(_WRITE, ())
        or "indicate" not in properties.get(_INDICATE, ())
        or "read" not in properties.get(_SERIAL, ())
    ):
        return None
    return Recipe(
        Paramount(),
        connect=("async_on_connect",),
        # The named hold uses the controller's 30 s ceiling, unlike a cover tap.
        lease_control="head_up",
        lease_setup=wire_calls.set_value("switch", "paramount_head_range", True),
        renew=(1250, 750),
        stop_ms=1360,
        loss_after_ms=_LINK_LOSS_MS,
        extra={
            # Run after lease:stop so this also checks that the session can resume.
            "refresh:idle_settings": wire_calls.steps(
                *(wire_calls.method("read_positions") for _ in range(5)),
            ),
            "number:head_max_inside_range": wire_calls.set_value(
                "number", "paramount_head_max", 60
            ),
            # Cancel three ms into a submitted write. The settled GATT write
            # completes before neutral, so each request gets its own reply.
            "fault:stop_during_refresh": {
                "move": wire_calls.method("hold_control", "head_down", 30000),
                "mode": "stream",
                "resource": "motion",
                "action": "down",
                "lease": "stop",
                "duration_ms": 1250,
                "renew_after_ms": 750,
                "ceiling_ms": 30000,
                "end_after_ms": 1378,
                "before": {"wait_ms": 100},
            },
            "fault:poll_after_stop": wire_calls.method("read_positions"),
            "fault:link_loss": wire_calls.method("hold_control", "head_down", 1000),
            "fault:poll_after_reconnect": wire_calls.method("read_positions"),
        },
    )
