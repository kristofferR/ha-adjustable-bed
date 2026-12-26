"""AMADA 1.0.0 (com.bestqi.amadaandroid), AA/AB/BB direct BLE controls.

The app's frozen command and parser examples are in tests/fixtures/amada.
Model isolated gestures only. R1 leaves overlapping delayed STOP callbacks
and SDK failure ordering unresolved. A and B are app markers.
The initial blocks are synthetic parser examples. Applying a batch once,
value changes, persistence, reply timing and link loss are synthetic too.
The app decodes no motor position reports.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, cover, method, press, steps, stop

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_SELECTORS = {"a": 0xAA, "ab": 0, "b": 0xBB}
_STATUS = b"\x00\xb0"
_ALARM = b"\x00\xc0"
_SAVES = {0x1000, 0x2000, 0x4000, 0x8000, 0x10000}
_STREAMS = _SAVES | {1, 2, 4, 8, 5, 10, 16, 32, 0x08000000, 0x08001000}
_STRENGTH = {0x800: (4, 2), 0x800000: (4, -2), 0x400: (5, 2), 0x1000000: (5, -2)}


class Amada:
    loss_deadline_ms = 200

    def __init__(self, selector: int) -> None:
        self.selector = selector
        self.sides = (selector,) if selector else (0xAA, 0xBB)
        self.status = {
            0xAA: bytearray.fromhex("aa000001020400"),
            0xBB: bytearray.fromhex("bb025903030601"),
        }
        self.alarms = {0xAA: bytes.fromhex("aabe01071e0000"), 0xBB: bytes.fromhex("bb010917050001")}
        self.subscribed = False
        self.clock_set = False
        self.pending: tuple[bytes, ...] = ()
        self.held: int | None = None
        self.pulses = 0
        self.lost_stream: tuple[int | None, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_stream = (self.held, self.pulses)
            self.held = None
            self.pulses = 0
            self.pending = ()
            self.subscribed = self.clock_set = False
        elif action == "subscribe" and uuid == _RX and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.held is not None:
                raise ValueError("Amada stream ended without STOP")
            if self.pending or not self.clock_set:
                raise ValueError("Incomplete Amada batch")
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError(f"Unexpected Amada {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.pending:
            if data != self.pending[0]:
                raise ValueError("Amada batch out of order")
            self.pending = self.pending[1:]
        elif data.startswith(b"\x05\x02") and self.clock_set:
            if len(data) != 7 or data[-1] != self.selector:
                raise ValueError("Wrong Amada key length or selector")
            self._key(int.from_bytes(data[2:6]), data)
        elif self.held is not None:
            raise ValueError("Amada request before STOP")
        elif data.startswith(b"\x07\x04"):
            year, month, day, weekday, hour, minute, second = data[2:]
            local = datetime(2000 + year, month, day, hour, minute, second)
            if weekday != local.isoweekday() % 7:
                raise ValueError("Wrong Amada local weekday")
            self.clock_set = True
            self.pending = (data,) * 3 + (_STATUS, _STATUS, _ALARM, _ALARM)
        elif not self.clock_set:
            raise ValueError("Amada clock batch required")
        elif data in (_STATUS, _ALARM):
            self.pending = (data,) * 3
        elif data.startswith(b"\x07\x05"):
            self._set_alarm(data)
        else:
            raise ValueError("Unknown Amada frame")
        if data == _STATUS:
            notify(_RX, b"\xa5\x0b\x0e" + self.status[0xAA] + self.status[0xBB])
        elif data == _ALARM:
            notify(_RX, b"\xa5\x0c\x0e" + self.alarms[0xAA] + self.alarms[0xBB])

    def _key(self, key: int, data: bytes) -> None:
        if key == 0:
            self.held = None
            self.pulses = 0
        elif self.held is not None and key != self.held:
            raise ValueError("Amada key changed before STOP")
        elif key in _STREAMS:
            self.held = key
            self.pulses += 1
            if key in _SAVES and self.pulses == 60:
                # A complete six-second save ends refresh with no STOP.
                self.held = None
                self.pulses = 0
        else:
            for side in self.sides:
                self._utility(key, self.status[side])
            self.pending = (data,) * 3 + (_STATUS,) * (2 if key == 0x1000000 else 4)

    @staticmethod
    def _utility(key: int, block: bytearray) -> None:
        remaining = int.from_bytes(block[1:3])
        if key == 0x20000:
            block[6] ^= 1
        elif key == 0x100:
            block[1:3] = (0 if remaining else 600).to_bytes(2)
        elif key == 0x200:
            bucket = (remaining + 599) // 600
            block[1:3] = ((bucket % 3 + 1) * 600).to_bytes(2)
        elif key == 0x10000000:
            block[3] = block[3] % 3 + 1
        elif key in _STRENGTH:
            index, change = _STRENGTH[key]
            block[index] = min(6, max(0, block[index] + change))
        else:
            raise ValueError("Unknown Amada key")

    def _set_alarm(self, data: bytes) -> None:
        repeat, kind, hour, minute, reserved, enabled, selector = data[2:]
        if (
            not repeat & 0x7F
            or kind not in (0, 1, 2, 3, 4, 5, 7, 8, 9)
            or hour > 23
            or minute > 59
            or reserved
            or enabled > 1
            or selector != self.selector
        ):
            raise ValueError("Invalid Amada alarm")
        for side in self.sides:
            self.alarms[side] = bytes([side]) + data[2:8]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.selector == 0
            and self.lost_stream == (1, 2)
            and error == "ConnectionError"
            and detail == "Amada BLE session changed or disconnected"
        ):
            return "Link loss interrupts the Amada head stream before refresh three."
        if not declared and error == "KeyError":
            if name in ("lumbar_up", "lumbar_down") and detail == repr(name):
                return "AMADA provides head, foot, tilt and combined keys only."
            if name in ("lights_on", "lights_off") and detail == repr(
                name.replace("lights", "light")
            ):
                return "AMADA has only a light toggle."
        return None


def _alarm(
    hour: int = 0, minute: int = 0, *, enabled: bool = True, weekdays: bool = False
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": list(range(5)) if weekdays else [],
                "wake_action": "zero_g" if weekdays else "flat",
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    product = route.entry_data.get("product_type")
    if not isinstance(product, str) or product not in _SELECTORS:
        return None
    selector = _SELECTORS[product]
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "amada"
        or route.variant not in (None, "auto")
        or not {_TX, _RX} <= set(route.layout.get("services", {}).get(_SERVICE, ()))
        or "write-without-response"
        not in props.get(_TX, props.get("*", ("write-without-response",)))
        or not {"notify", "indicate"}.intersection(props.get(_RX, props.get("*", ("notify",))))
    ):
        return None
    query = press("amada_query_192")
    extra = {"alarm:disable_initial": _alarm(enabled=False)} if selector == 0xBB else {}
    extra.update(
        {
            "alarm:weekdays": _alarm(7, 30, weekdays=True),
            "alarm:read_weekdays": query,
            "alarm:once": _alarm(2, 45),
            "alarm:read_once": query,
            "alarm:disable": _alarm(enabled=False),
            "alarm:read_disabled": query,
        }
    )
    if selector == 0:
        extra.update(
            {
                "fault:link_loss": cover("back", "open"),
                "after_reconnect:back_down": cover("back", "close"),
            }
        )
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "amada:a":
        extra["stop_during_save"] = stop(method("program_memory", 1), scheduled=True, after_s=1)
    return Recipe(
        Amada(selector),
        lease_control="head_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=155 if selector == 0 else None,
    )
