"""Alya Smart Furnishing 1.0.2 (3), frozen P1–P4 packet and parser tables.

State and acknowledgement timing are synthetic. Repeats until release
represent one press. Level 1 is the lowest active intensity. Only the
separate power control turns it off. The app reports no motor angles.
"""

from __future__ import annotations

from . import Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_ORE = ("00001001" + _SIG, "00001002" + _SIG)
_SINO = ("0000ffe9" + _SIG, "0000ffe4" + _SIG)
_UART = ("6e400002" + _NUS, "6e400003" + _NUS)


def _bcd(value: int) -> int:
    return 16 * (value // 10) + value % 10


class Alya:
    def __init__(self, variant: str) -> None:
        model, count = variant.rsplit("_", 1)
        self.device = model
        self.write, self.reply = {"bluetooth": _ORE, "cb": _SINO}.get(model, _UART)
        self.motors = int(count)
        self.side = int(variant == "dacheng_5")
        self.p4 = count == "5"
        self.alarm_modes = (0, 9, 13, 20) if self.p4 else (0, 13, 14, 15, 16, 20, 19, 18, 9, 21)
        # CB24 five uses the P4 parser. Dacheng two uses the Sino parser.
        self.sino = model == "cb" or variant == "dacheng_2"
        self.single = model == "cb1221"
        self.head, self.foot = 2, 0 if self.single else 1
        self.timer, self.wave = 2, 1
        self.light = False
        self.alarm = (6, 45, 127, 13)
        self.held = b""
        self.motor = 0
        self.clock = b""

    def _massage(self) -> bytes:
        if self.device == "bluetooth":
            return bytes([0xA5, 0x5A, 0, 0, 7, 0x20, 0x50, 0, self.head, self.foot,
                          self.timer, self.wave, int(self.light), int(bool(self.head or self.foot))])
        if self.sino:
            status = bytearray(23)
            status[:3] = bytes.fromhex("f4fe16")
            status[11], status[12] = self.head * 2, self.foot * 2
            status[19], status[21] = self.timer, self.wave + 1
            return bytes(status)
        intensity = (0, 1, 2, 3) if self.p4 else (0, 1, 3, 6)
        return bytes([0, 11, 0, 0, (0, 1, 3, 5)[self.timer], 0, self.wave + 1,
                      intensity[self.head], intensity[self.foot], 0])

    def _alarm(self) -> bytes:
        hour, minute, repeat, kind = self.alarm
        if self.sino:
            return bytes([0xED, 0x80, 3, hour, minute, repeat, kind]) + bytes(9)
        if self.p4:
            hour, minute = _bcd(hour), _bcd(minute)
        return bytes([0, 12, 0, 0, repeat, self.alarm_modes.index(kind), hour, minute, 0, int(any(self.alarm))])

    def _power(self, on: bool) -> None:
        self.head, self.foot = int(on), int(on and not self.single)
        self.timer = int(on)

    def _p1(self, data: bytes) -> None:
        if (len(data) < 7 or data[:2] != b"\xa5Z" or data[4] != len(data) - 7
                or sum(data[2:]) & 255 != 255 or data[5] != 0x20):
            raise ValueError("bad Alya P1 envelope")
        op = data[6]
        if op == 0 and data[7:] == b"\0":
            self._power(False)
        elif op in {*range(9), 11, 12, 0x60, 0x61, 0x62, 0x63, 0x64, 0x66}:
            self.motor = op
            return
        elif op == 0x80:
            self.light = not self.light
        elif op == 0x81:
            self._power(bool(data[7]))
        elif op == 0x82:
            self.timer = data[7] // 10
        elif op == 0x83:
            self.wave = data[7] - 1
        elif op == 0x86:
            self.head = self.foot = data[7]
        elif op in {0x96, 0x97}:
            self.head = self.foot = max(1, min(3, self.head + (1 if op == 0x96 else -1)))
        elif op in {0x70, 0x71}:
            self.wave = (self.wave + (1 if op == 0x70 else -1)) % 3
        elif op != 0x50:
            raise ValueError("unknown P1 operation")

    def _mask(self, value: int, tail: int = 0) -> None:
        if value in {0, 1, 2, 4, 5, 8, 10, 16, 32, 64, 128, 0x1000, 0x2000, 0x4000, 0x8000,
                     0x10000, 0x40000, 0x8000000, 0x40000000, 0x80000000}:
            self.motor = value
            return
        if value == 0x20000:
            self.light = not self.light
            return
        if value == 0x100:
            self._power(not (self.head or self.foot))
        elif value == 0x200:
            self.timer = tail >> 6 if tail else self.timer % 3 + 1
        elif value == 0x100000 and self.device != "cb":
            self.timer = max(1, self.timer - 1)
        elif value in {0x10000000, 0x4000000}:
            self.wave = ((tail >> 6) - 1 if tail else
                         (self.wave + (1 if value == 0x10000000 else -1)) % (3 if self.device == "cb" else 4))
        elif value in {0x80000, 0x100000, 0x200000}:
            self.head = self.foot = value.bit_length() - 19
        elif value in {0xC00, 0x1800000}:
            self.head = self.foot = max(1, min(3, self.head + (1 if value == 0xC00 else -1)))
        elif value in {0x800, 0x800000}:
            self.head = max(1, min(3, self.head + (1 if value == 0x800 else -1)))
        elif value in {0x400, 0x1000000}:
            self.foot = max(1, min(3, self.foot + (1 if value == 0x400 else -1)))
        elif value != 3:
            raise ValueError(f"unknown Alya mask {value:x}")

    def _set_alarm(self, data: bytes) -> None:
        if data[0] == 0xED:
            self.alarm = (data[3], data[4], data[5], data[6])
            return
        repeat, code, hour, minute, _, enabled, _side = data[2:]
        if self.p4:
            hour, minute = int(f"{hour:02x}"), int(f"{minute:02x}")
        self.alarm = (hour, minute, repeat, self.alarm_modes[code]) if enabled else (0, 0, 0, 0)

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action == "subscribe":
            if uuid != self.reply:
                raise ValueError("wrong Alya feedback characteristic")
            return b""
        if action == "disconnect":
            self.held, self.motor = b"", 0
        if action != "write":
            return b""
        if uuid != self.write:
            raise ValueError("wrong Alya control characteristic")
        if self.device == "cb":
            if data[:1] not in {b"\xe2", b"\xe6", b"\xe7", b"\xed"} or sum(data) & 255 != 255:
                raise ValueError("bad Sino envelope")
        elif self.device != "bluetooth":
            if data[:2] in {b"\x03\x03", b"\x05\x02", b"\x07\x05"} and data[-1] != self.side:
                raise ValueError("wrong Alya bed side")
            if data[:1] not in {b"\0", b"\x03", b"\x05", b"\x07"}:
                raise ValueError("bad N-frame envelope")
        if self.device == "bluetooth":
            if data != self.held:
                self._p1(data)
                self.held = data if data[6] not in {0, 0x50} else b""
                if 0x60 <= data[6] <= 0x64:
                    notify(self.reply, bytes((0xA5, 0x5A, 0, 0, 0, 0x20, data[6])))
            if data[6] != 0x50:
                return b""
        elif data.startswith((b"\xe7\x80\x01", b"\x07\x04")):
            self.clock = data
            return b""
        elif data.startswith((b"\xed\x80\x03", b"\x07\x05")):
            self._set_alarm(data)
            return b""
        elif data in {b"\xe2\x80\x03\0\x9a", b"\0\xc0"}:
            notify(self.reply, self._alarm())
            return b""
        elif data.startswith(b"\xe6\xfe\x16"):
            mask = int.from_bytes(data[3:7], "little")
            if data != self.held:
                self._mask(mask, data[7])
                self.held = data if mask not in {0, 3} else b""
            if mask != 3:
                return b""
        elif data.startswith(b"\x05\x02"):
            if data != self.held:
                mask = int.from_bytes(data[2:6])
                self._mask(mask)
                self.held = data if mask else b""
            return b""
        elif data.startswith(b"\x03\x03"):
            key, value = data[2:4]
            if key == 1:
                self.timer = value
            elif key == 2:
                self.head = value
            elif key == 3:
                self.foot = value
            elif key == 4:
                self.wave = value - 1
            else:
                raise ValueError("bad massage selector")
            return b""
        elif data != b"\0\xb0":
            raise ValueError(f"unknown Alya packet {data.hex()}")
        state = self._massage()
        notify(self.reply, state[:20])
        if len(state) > 20:
            notify(self.reply, state[20:])
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        reason = detail.removeprefix("Alya control unavailable: ")
        if reason == "The selected layout does not expose this control" and not declared:
            if name in {"head_up", "head_down"} and self.motors < 3:
                return "No head-tilt actuator on a two-motor layout"
            if name in {"lumbar_up", "lumbar_down"} and self.motors < 4:
                return "No lumbar actuator below four motors"
            if name == "lights_toggle" and self.single:
                return "CB1221 omits lighting"
            if name in {"preset_tv", "preset_lounge"} and self.device in {"cb24", "cb1221", "dacheng"} and self.motors != 4:
                return "This preset menu uses M1 and M2 instead of TV and lounge"
        if name in {"memory_program_1", "memory_program_2"} and reason == "The Alya app has no memory save command":
            return "The delayed save callback after recall has no programming frame"
        if name == "sync_clock" and reason == "This layout has no clock" and (
            self.device == "bluetooth" or self.device == "dacheng" and self.motors == 2
        ):
            return "The app has no clock on this route"
        if name in {"massage_all_0", "massage_head_0", "massage_foot_0"} and reason == "Unsupported massage zone or level":
            return "Intensity starts at 1. Off has a separate control"
        if self.device != "bluetooth" and name in {"lights_on", "lights_off"} and reason == (
            f"Refresh the light report before turn_{name.split('_')[-1]}; use toggle otherwise"
        ):
            return "Only P1 reports the state of the light"
        return None


def build(route: Route) -> Recipe:
    model = Alya(route.variant or "bluetooth_2")
    calls = {}
    if model.device != "bluetooth" and route.variant != "dacheng_2":
        for key, enabled, days in (("weekly", True, [0, 4, 6]), ("once", True, []), ("off", False, [])):
            calls[f"clock_alarm:{key}"] = {
                "method": "configure_clock_alarm", "args": [],
                "kwargs": {"enabled": enabled, "weekdays": days, "hour": 6, "minute": 45, "preset": "zero_g"},
            }
    return Recipe(model, extra=calls, observe_after_notify=("received",))
