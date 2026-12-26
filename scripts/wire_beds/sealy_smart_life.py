"""Sealy Smart Life China 1.2.6 (126), com.sealy.slble, A94 E01–E12 and E17.

Both name branches use the same ordinary type-12 remote. The selected name,
GATT properties, choice of feedback layout, link loss, immediate poll replies
and changes to the displayed light and massage values are synthetic. The app
does not map a name to a layout or parse motor positions or acknowledgments.
"""

from __future__ import annotations

import json
import re

from scripts.wire_calls import method, steps, stop

from . import Notify, Recipe, Route

_SERVICE = "000000ee-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ff04-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ff02-0000-1000-8000-00805f9b34fb"
_POLL = "AA00030002XXXX"
_STOP = "AA050805010000000200f7XX"
_ZERO = "AA010805010000000000F94D"
_HEAD_UP = "AA010805010100000000F84D"
_HELD = {
    _HEAD_UP,
    "AA010805010200000000F74D",  # Head down
    "AA010805010400000000F54D",  # Foot up
    "AA010805010800000000F14D",  # Foot down
    "AA010805010000010000F84D",  # Memory
    "AA010805010040000000B94D",  # TV
    "AA010805010020000000D94D",  # Reading
}
_LIGHT = "AA010805010000020000F74D"
_MASSAGE_OFF = "AA040805010000000200f7XX"
_LEG = "AA010805010004000000F54D"
_MODE = "AA010805010000000400F54D"
_TIMER = "AA010805010002000000F74D"
_TAPS = {
    _LIGHT,
    _MASSAGE_OFF,
    _LEG,
    _MODE,
    _TIMER,
    "AA010805010000000800F14D",  # Flat
    "AA010805010010000000E94D",  # Pressure relief
    "AA010805010000004000B94D",  # Sleep
    "AA010805010000020800EF4D",  # Pre-sleep relaxation
}
_DEMOS = {f"AA020B080100000078010F5A{level}xxxx" for level in ("22", "2C", "3A")}


def _packet(fields: dict[str, str | int]) -> bytes:
    return json.dumps(fields, separators=(",", ":")).encode()


class SealySmartLife:
    loss_write_count = 2
    loss_deadline_ms = 800  # The third 400 ms tick finds the link closed.

    def __init__(self, receiver: str, *, layout_2e: bool = False) -> None:
        self.receiver = receiver
        self.layout_2e = layout_2e
        self.subscribed_ms: int | None = None
        self.last_write_ms: int | None = None
        self.held: bytes | None = None
        self.tap = False
        self.lost_head = False
        # After the first light toggle the poll yields the report's parser example.
        self.light = not layout_2e
        self.head = 3
        self.leg, self.minutes, self.mode = (6, 10, 2) if layout_2e else (1, 21, 3)

    def _feedback(self) -> bytes:
        frame = bytearray(23 if self.layout_2e else 30)
        frame[0] = 0x2E if self.layout_2e else 0x21
        frame[11] = int(self.light)
        offset = 12 if self.layout_2e else 19
        frame[offset : offset + 2] = bytes((self.head, self.leg))
        frame[offset + 2 : offset + 6] = (self.minutes * 6000).to_bytes(4, "little")
        frame[-3] = self.mode
        return _packet({"id": self.receiver, "type": 12, "data_hex": frame.hex(" ").upper()})

    def _command(self, data: bytes) -> str:
        message = json.loads(data)
        if not isinstance(message, dict) or not isinstance(cmd := message.get("cmd"), str):
            raise ValueError("Expected a Sealy Smart Life command record")
        if cmd == _POLL:
            expected = _packet({"id": self.receiver, "cmd": cmd, "type": 12})
        else:
            ts = message.get("ts")
            if type(ts) is not int or ts < 0 or (ts == 0) != (cmd in {_STOP, _MASSAGE_OFF}):
                raise ValueError("Invalid Sealy Smart Life timestamp")
            expected = _packet({"cmd": cmd, "id": self.receiver, "ts": ts, "type": 12})
        if data != expected:
            raise ValueError("Wrong receiver or malformed Sealy Smart Life envelope")
        return cmd

    def _tap(self, cmd: str) -> None:
        """Sample one synthetic step per massage control after the all-off key."""
        self.tap = True
        if cmd == _LIGHT:
            self.light = not self.light
        elif cmd == _MASSAGE_OFF:
            self.head = self.leg = self.minutes = self.mode = 0
        elif cmd == _LEG:
            self.leg = 1
        elif cmd == _MODE:
            self.mode = 1
        elif cmd == _TIMER:
            self.minutes = 10

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_head = self.held is not None and self._command(self.held) == _HEAD_UP
            self.held = self.subscribed_ms = self.last_write_ms = None
            self.tap = False
        elif action == "subscribe" and uuid == _NOTIFY and self.subscribed_ms is None:
            self.subscribed_ms = now_ms
        elif self.subscribed_ms is None:
            raise ValueError("Sealy Smart Life requires FF02 notification readiness")
        elif action == "before":
            if self.held is not None or self.tap:
                raise ValueError("Missing Sealy Smart Life release before the next command")
        elif action == "write" and uuid == _WRITE:
            cmd = self._command(data)
            gap = now_ms - self.last_write_ms if self.last_write_ms is not None else None
            if gap is not None and gap < 200:
                raise ValueError("Sealy Smart Life writes must be at least 200 ms apart")
            if self.held is not None:
                if cmd == _STOP:
                    self.held = None
                elif data != self.held or gap != 400:
                    raise ValueError("Expected the same held record at 400 ms or a held STOP")
            elif self.tap:
                if cmd != _ZERO:
                    raise ValueError("Expected the zero key after a Sealy Smart Life tap")
                self.tap = False
            elif cmd in _HELD:
                self.held = data
            elif cmd in _TAPS:
                self._tap(cmd)
            elif cmd == _POLL:
                if now_ms - self.subscribed_ms < 2000:
                    raise ValueError("Premature Sealy Smart Life status poll")
                notify(_NOTIFY, self._feedback())
            elif cmd != _STOP and cmd not in _DEMOS:
                raise ValueError("Unknown Sealy Smart Life command")
            self.last_write_ms = now_ms
        else:
            raise ValueError(f"Unexpected Sealy Smart Life {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_head
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped between the first head-up refresh and the next tick."
        return None


def build(route: Route) -> Recipe | None:
    name = route.entry_data.get("ble_device_name")
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "write-without-response", "notify"))
    if (
        route.bed_type != "sealy_smart_life"
        or route.variant not in (None, "auto")
        or not isinstance(name, str)
        or not re.fullmatch(r"(KSPSBED|KSSLBED0[0369])[A-Za-z0-9_.-]*", name)
        or chars.count(_WRITE) != 1
        or chars.count(_NOTIFY) != 1
        or "notify" not in props.get(_NOTIFY, default)
        or {"write", "write-without-response"}.isdisjoint(props.get(_WRITE, default))
    ):
        return None
    # The app normalizes stored side selections to one shared receiver ID.
    receiver = "KSSLBED00" + name[9:] if name.startswith("KSSLBED") else name
    return Recipe(
        SealySmartLife(receiver, **route.receiver_options),
        observe_after_notify=("head_massage_level", "leg_massage_level", "massage_mode"),
        lease_control="back_up",
        renew=(1200, 800),
        loss_after_ms=550,
        extra={
            "fault:link_loss": method("hold_control", "back_up", 1200),
            "after_reconnect:lights_off": method("lights_off"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            **({
                "stop_during_save": stop(method("program_memory_confirmed", 1), scheduled=True, after_s=1),
            } if route.sid == "sealy_smart_life" else {}),
        },
    )
