"""Svane Remote 1.8 (8), com.svane.svaneremote, P1 and P2.

Revision 003's GATT and command tables, E_UI/E_MEMORY/E_PARSE and the
audited IA001/IA002/IA004 corrections define reads, release and raw feedback.
The starting opaque arrays use the report's memory examples. Travel changes
one byte per 100 ms purely to distinguish samples. Memory recall settles
immediately. DIS values, P2 notification timing and the empty P1 legacy
position read are synthetic. The Svane position preset has no known target.
No write produces an assumed ACK.
"""

from dataclasses import dataclass

from scripts.wire_calls import method

from . import Notify, Recipe, Route


def _uuid(short: str) -> str:
    return f"0000{short}-0000-1000-8000-00805f9b34fb"


_HEAD, _FEET, _OLD, _LAMP, _SOFTWARE, _DIS = map(_uuid, ("abcb", "c258", "1234", "d07b", "f92a", "180a"))
_UP, _DOWN, _POSITION, _PRESET, _CHANNEL, _QUERY = map(_uuid, ("01ac", "bae9", "143d", "fb6e", "1111", "a592"))
_LEVEL, _MORE, _LESS = map(_uuid, ("a8e0", "b5e9", "3fb2"))
_DIS_VALUES = {_uuid("2a26"): b"1.0RC18", _uuid("2a27"): b"2", _uuid("2a29"): b"Svane"}


@dataclass
class _Axis:
    raw: bytes
    direction: int = 0
    since: int = 0

    def advance(self, now_ms: int) -> None:
        if self.direction:
            steps = (now_ms - self.since) // 100
            self.since += steps * 100
            self.raw = bytes((min(255, max(0, self.raw[0] + steps * self.direction)),)) + self.raw[1:]

    def move(self, direction: int, now_ms: int) -> None:
        if direction != self.direction:
            self.direction = direction
            self.since = now_ms


class SvaneBed:
    def __init__(self, *, p2: bool) -> None:
        self.p2 = p2
        self.axes = {_HEAD: _Axis(b"\x81\x38"), _FEET: _Axis(b"\x81\x13")}
        self.level = 0
        self.preset_selected = False
        self._last_report: bytes | None = None
        self._old_subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        return self.respond_gatt(action, "", uuid, data, now_ms, notify)

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        for axis in self.axes.values():
            axis.advance(now_ms)
        old = (service, uuid) == (_OLD, _CHANNEL)
        axis = self.axes.get(service) if not self.p2 else None
        if action == "before":
            if any(motor.direction for motor in self.axes.values()):
                raise ValueError("Svane motion crossed a command boundary without release")
            self._notify_position(notify)
        elif action == "disconnect":
            self._old_subscribed = False
            self._last_report = None
            for motor in self.axes.values():
                motor.move(0, now_ms)
        elif action == "subscribe" and old:
            self._old_subscribed = True
            self._notify_position(notify)
        elif action == "subscribe" and axis is not None and uuid == _POSITION:
            pass  # The app enables CCCDs after reads. No axis push cadence is known.
        elif action == "read":
            if old:
                return self._position_report() if self.p2 else b""
            if axis is not None and uuid == _POSITION:
                return axis.raw
            if service == _DIS and uuid in _DIS_VALUES:
                return _DIS_VALUES[uuid]
            raise ValueError("Unexpected Svane read destination")
        elif action == "write":
            self._write(service, uuid, data, now_ms)
        else:
            raise ValueError(f"Unexpected Svane operation: {action} {service}/{uuid}")
        return b""

    def _position_report(self) -> bytes:
        return b"\x10\x00" + self.axes[_HEAD].raw + self.axes[_FEET].raw

    def _notify_position(self, notify: Notify) -> None:
        if self.p2 and self._old_subscribed and (report := self._position_report()) != self._last_report:
            self._last_report = report
            notify(_CHANNEL, report)

    def _write(self, service: str, char: str, data: bytes, now_ms: int) -> None:
        if (service, char) == (_SOFTWARE, _QUERY) and self._old_subscribed and data == b"\x04" + bytes(5):
            return
        if self.p2 and (service, char) == (_OLD, _CHANNEL):
            self._write_p2(data, now_ms)
            return
        if not self.p2:
            if (axis := self.axes.get(service)) is not None:
                if char in (_UP, _DOWN):
                    direction = 1 if char == _UP else -1
                    if data == b"\x01\x00" and axis.direction in (0, direction):
                        axis.move(direction, now_ms)
                        return
                    if data == b"\x00\x00" and axis.direction in (0, direction):
                        axis.move(0, now_ms)
                        return
                if char == _POSITION and data:
                    axis.raw = data
                    return
                if (service, char, data) == (_HEAD, _PRESET, b"\x03\x00"):
                    self.preset_selected = True
                    return
            if service == _LAMP and char in (_LEVEL, _MORE, _LESS):
                self._set_lamp(data, char)
                return
        raise ValueError(f"Unexpected Svane write: {service}/{char} {data.hex()}")

    def _write_p2(self, data: bytes, now_ms: int) -> None:
        if len(data) != 6:
            raise ValueError("Svane P2 commands require six bytes")
        if data[:2] == b"\x13\x02":
            self._set_lamp(data, _LEVEL)
            return
        if data[:2] == b"\x10\x04":
            self.axes[_HEAD].raw, self.axes[_FEET].raw = data[2:4], data[4:6]
            return
        if data == b"\x10\x81" + bytes(4):
            self.preset_selected = True
            return
        mask = data[1]
        if data[0] != 0x10 or any(data[2:]) or (mask & 0x0F) > 2 or (mask >> 4) > 2:
            raise ValueError(f"Invalid Svane P2 movement mask or frame: {data.hex()}")
        directions = (0, 1, -1)
        self.axes[_HEAD].move(directions[mask & 0x0F], now_ms)
        self.axes[_FEET].move(directions[mask >> 4], now_ms)

    def _set_lamp(self, data: bytes, char: str) -> None:
        if char == _LEVEL and data == b"\x13\x02" + bytes(4):
            self.level = 0
            return
        if len(data) != 6 or data[:2] != b"\x13\x02" or data[3:] != b"\x01\x00\x64":
            raise ValueError(f"Invalid Svane lamp frame: {data.hex()}")
        level = data[2]
        if (char == _MORE and level != self.level + 5) or (char == _LESS and level != self.level - 5):
            raise ValueError("Svane P1 lamp adjustment used the wrong direction")
        self.level = level

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (not self.p2 and declared and name == "memory_recall_1" and error == "ValueError"
                and detail == "Save this memory position before recalling it"):
            return "Svane P1 starts without a saved Read position. This slot is recalled again after save."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "svane" or route.variant not in (None, "auto", "svane_remote_jmc"):
        return None
    p2 = route.variant == "svane_remote_jmc"
    services = route.layout.get("services", {})
    if _CHANNEL not in services.get(_OLD, ()) or (
        not p2 and not all(_POSITION in services.get(axis, ()) for axis in (_HEAD, _FEET))
    ):
        return None
    return Recipe(
        SvaneBed(p2=p2),
        lease_control="head_down",
        extra={
            "motion:read_after_leases": method("read_positions"),
            "motion:read_at_rest": {**method("read_positions"), "before": {"wait_ms": 500}},
            "motion:overlap": {"overlap": [
                {"motor": "back", "action": "up", "at_ms": 0, "duration_ms": 600},
                {"motor": "legs", "action": "down", "at_ms": 100, "duration_ms": 750},
            ]},
            "memory:recall_saved_1": method("preset_memory", 1),
            "memory:read_recalled_1": method("read_positions"),
            "link:unsubscribe": method("stop_notify"),
        },
    )
