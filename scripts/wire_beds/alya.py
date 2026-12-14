"""Alya Smart Furnishing 1.0.2 (3), com.okin.bedding.alya.

The sealed report's GATT table, variant inventory, E-BUILDERS, E-PARSERS
and E-RELEASE define the endpoints, routes, packet forms and report fields.
Initial levels, alarm, light, feedback timing and the simulated effects of
presses are synthetic. Repeats before STOP represent one press. The app
reports no motor position.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_ORE = ("00001001" + _SIG, "00001002" + _SIG)
_SINO = ("0000ffe9" + _SIG, "0000ffe4" + _SIG)
_UART = ("6e400002" + _NUS, "6e400003" + _NUS)
_LAYOUTS = {
    "bluetooth_2",
    "bluetooth_3",
    "bluetooth_4",
    "cb_2",
    "cb_3",
    "cb_4",
    "cb1221_2",
    "cb24_2",
    "cb24_4",
    "cb24_5",
    "dacheng_2",
    "dacheng_5",
}
_UNAVAILABLE = "Alya control unavailable: "
_LAYOUT_ERROR = _UNAVAILABLE + "The selected layout does not expose this control"
_MASSAGE_OFF = (
    _UNAVAILABLE + "Refresh massage state and enable massage before changing its settings"
)
_N_FRAME_LENGTHS = {b"\x03\x03": 5, b"\x05\x02": 7, b"\x07\x04": 9, b"\x07\x05": 9}
_SINO_LENGTHS = {b"\xe2\x80\x03": 5, b"\xe6\xfe\x16": 9, b"\xe7\x80\x01": 10, b"\xed\x80\x03": 16}


def _bcd(value: int) -> int:
    return 16 * (value // 10) + value % 10


class Alya:
    # A loss 177 ms into the hold is detected at the 307 ms refresh.
    # Cleanup waits another 300 ms, then refuses to use the old link.
    loss_deadline_ms = 607

    def __init__(self, variant: str, *, side: int = 0) -> None:
        model, count = variant.rsplit("_", 1)
        self.device = model
        self.write, self.reply = {"bluetooth": _ORE, "cb": _SINO}.get(model, _UART)
        self.motors = int(count)
        self.side = side
        self.p4 = count == "5"
        self.has_clock = model != "bluetooth" and variant != "dacheng_2"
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

    def _massage(self) -> bytes:
        if self.device == "bluetooth":
            return bytes(
                [
                    0xA5,
                    0x5A,
                    0,
                    0,
                    7,
                    0x20,
                    0x50,
                    0,
                    self.head,
                    self.foot,
                    self.timer,
                    self.wave,
                    int(self.light),
                    int(bool(self.head or self.foot)),
                ]
            )
        if self.sino:
            status = bytearray(23)
            status[:3] = bytes.fromhex("f4fe16")
            status[11], status[12] = self.head * 2, self.foot * 2
            status[19], status[21] = self.timer, self.wave + 1
            return bytes(status)
        intensity = (0, 1, 2, 3) if self.p4 else (0, 1, 3, 6)
        return bytes(
            [
                0,
                11,
                0,
                0,
                (0, 1, 3, 5)[self.timer],
                0,
                self.wave + 1,
                intensity[self.head],
                intensity[self.foot],
                0,
            ]
        )

    def _alarm(self) -> bytes:
        hour, minute, repeat, kind = self.alarm
        if self.sino:
            return bytes([0xED, 0x80, 3, hour, minute, repeat, kind]) + bytes(9)
        if self.p4:
            hour, minute = _bcd(hour), _bcd(minute)
        return bytes(
            [
                0,
                12,
                0,
                0,
                repeat,
                self.alarm_modes.index(kind),
                hour,
                minute,
                0,
                int(any(self.alarm)),
            ]
        )

    def _power(self, on: bool) -> None:
        self.head, self.foot = int(on), int(on and not self.single)
        self.timer = int(on)

    def _p1(self, data: bytes) -> None:
        if (
            len(data) < 7
            or data[:2] != b"\xa5\x5a"
            or data[3] != 0
            or data[4] != len(data) - 7
            or sum(data[2:]) & 255 != 255
            or data[5] != 0x20
        ):
            raise ValueError("bad Alya P1 envelope")
        op, payload = data[6], data[7:]
        if op == 0 and payload == b"\0":
            self._power(False)
        elif not payload and op in {*range(9), 11, 12, 0x60, 0x61, 0x62, 0x63, 0x64, 0x66}:
            self.motor = op
        elif op == 0x80 and not payload:
            self.light = not self.light
        elif op == 0x81 and payload == b"\x01":
            self._power(True)
        elif op == 0x82 and payload in {b"\x0a", b"\x14", b"\x1e"}:
            self.timer = data[7] // 10
        elif op == 0x83 and payload in {b"\x01", b"\x02", b"\x03"}:
            self.wave = data[7] - 1
        elif op == 0x86 and payload in {b"\x01", b"\x02", b"\x03"}:
            self.head = self.foot = data[7]
        elif not payload and op in {0x96, 0x97}:
            self.head = self.foot = max(1, min(3, self.head + (1 if op == 0x96 else -1)))
        elif not payload and op in {0x70, 0x71}:
            self.wave = (self.wave + (1 if op == 0x70 else -1)) % 3
        elif not (op == 0x50 and not payload):
            raise ValueError(f"unknown P1 operation {data.hex()}")

    def _mask(self, value: int, tail: int = 0) -> None:
        if value in {
            0,
            1,
            2,
            4,
            5,
            8,
            10,
            16,
            32,
            64,
            128,
            0x1000,
            0x2000,
            0x4000,
            0x8000,
            0x10000,
            0x40000,
            0x8000000,
            0x40000000,
            0x80000000,
        }:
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
            self.wave = (
                (tail >> 6) - 1
                if tail
                else (self.wave + (1 if value == 0x10000000 else -1))
                % (3 if self.device == "cb" else 4)
            )
        elif value in {0x80000, 0x100000, 0x200000}:
            self.head = self.foot = value.bit_length() - 19
        elif value in {0xC00, 0x1800000}:
            self.head = self.foot = max(1, min(3, self.head + (1 if value == 0xC00 else -1)))
        elif value in {0x800, 0x800000}:
            self.head = max(1, min(3, self.head + (1 if value == 0x800 else -1)))
        elif value in {0x400, 0x1000000}:
            self.foot = max(1, min(3, self.foot + (1 if value == 0x400 else -1)))
        else:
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
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "subscribe":
            if uuid != self.reply:
                raise ValueError("wrong Alya feedback characteristic")
            return b""
        if action == "disconnect":
            self.held, self.motor = b"", 0
            return b""
        if action == "before":
            return b""
        if action != "write":
            raise ValueError(f"unexpected Alya GATT operation {action}")
        if uuid != self.write:
            raise ValueError("wrong Alya control characteristic")
        if self.device == "bluetooth":
            if data != self.held:
                self._p1(data)
                self.held = data if data[6] not in {0, 0x50} else b""
                if 0x60 <= data[6] <= 0x64:
                    notify(self.reply, b"\xa5\x5a\0\0\0\x20" + data[6:7])
            if data[6] == 0x50:
                self._report_massage(notify)
        elif self.device == "cb":
            self._write_sino(data, notify)
        else:
            self._write_uart(data, notify)
        return b""

    def _report_massage(self, notify: Notify) -> None:
        state = self._massage()
        notify(self.reply, state[:20])
        if len(state) > 20:
            notify(self.reply, state[20:])

    def _write_sino(self, data: bytes, notify: Notify) -> None:
        header = data[:3]
        if _SINO_LENGTHS.get(header) != len(data) or sum(data) & 255 != 255:
            raise ValueError(f"bad Sino envelope {data.hex()}")
        if data == b"\xe2\x80\x03\0\x9a":
            notify(self.reply, self._alarm())
        elif header == b"\xed\x80\x03":
            self._set_alarm(data)
        elif header == b"\xe6\xfe\x16":
            mask, tail = int.from_bytes(data[3:7], "little"), data[7]
            if tail and (mask not in (0x200, 0x10000000) or tail not in (0x40, 0x80, 0xC0)):
                raise ValueError("bad Sino timer or wave tail")
            if mask == 3:
                self._report_massage(notify)
            elif data != self.held:
                self._mask(mask, tail)
                self.held = data if mask else b""
        elif header != b"\xe7\x80\x01":
            raise ValueError(f"unknown Sino write {data.hex()}")

    def _write_uart(self, data: bytes, notify: Notify) -> None:
        if data == b"\0\xb0":
            self._report_massage(notify)
            return
        if data == b"\0\xc0" and self.has_clock:
            notify(self.reply, self._alarm())
            return
        header = data[:2]
        if _N_FRAME_LENGTHS.get(header) != len(data):
            raise ValueError(f"bad Alya UART envelope {data.hex()}")
        if header != b"\x07\x04" and data[-1] != self.side:
            raise ValueError("wrong Alya bed side")
        if header.startswith(b"\x07"):
            if not self.has_clock:
                raise ValueError("Alya UART route has no clock or alarm")
            if header == b"\x07\x05":
                self._set_alarm(data)
        elif header == b"\x05\x02":
            if data != self.held:
                mask = int.from_bytes(data[2:6])
                self._mask(mask)
                self.held = data if mask else b""
        else:
            key, value = data[2:4]
            if key == 1 and 1 <= value <= 3:
                self.timer = value
            elif key == 2 and 1 <= value <= 3:
                self.head = value
            elif key == 3 and 1 <= value <= 3 and not self.single:
                self.foot = value
            elif key == 4 and 2 <= value <= 4:
                self.wave = value - 1
            else:
                raise ValueError(f"bad Alya massage selector or level {data.hex()}")
            self.held = data

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == ("Alya Bluetooth session changed or disconnected")
        ):
            return "A refresh cannot use the ended Bluetooth session; reconnect binds new handles"
        if error != "ServiceValidationError":
            return None
        if detail == _LAYOUT_ERROR and not declared:
            if name in {"head_up", "head_down"} and self.motors < 3:
                return "No head-tilt actuator on a two-motor layout"
            if name in {"lumbar_up", "lumbar_down"} and self.motors < 4:
                return "No lumbar actuator below four motors"
            if name == "lights_toggle" and self.single:
                return "CB1221 omits lighting"
            if (
                name in {"preset_tv", "preset_lounge"}
                and self.device in {"cb24", "cb1221", "dacheng"}
                and self.motors != 4
            ):
                return "This preset menu uses M1 and M2 instead of TV and lounge"
        if name in {"memory_program_1", "memory_program_2"} and detail == (
            _UNAVAILABLE + "The Alya app has no memory save command"
        ):
            return "The delayed save callback after recall has no programming frame"
        if (
            name == "sync_clock"
            and detail == _UNAVAILABLE + "This layout has no clock"
            and not self.has_clock
        ):
            return "The app has no clock on this route"
        if detail == _UNAVAILABLE + "Unsupported massage zone or level" and (
            name == "massage_all_0"
            and self.device in {"bluetooth", "cb"}
            or name == "massage_head_0"
            and self.device not in {"bluetooth", "cb"}
            or name == "massage_foot_0"
            and self.device not in {"bluetooth", "cb", "cb1221"}
        ):
            return "Intensity starts at 1. Off has a separate control"
        if (
            self.device != "bluetooth"
            and name in {"lights_on", "lights_off"}
            and detail
            == (
                _UNAVAILABLE
                + f"Refresh the light report before turn_{name.split('_')[-1]}; use toggle otherwise"
            )
        ):
            return (
                "This layout has no light"
                if self.single
                else "Only P1 reports the state of the light"
            )
        if name == "massage:timer_while_off" and detail == _MASSAGE_OFF:
            return "The massage settings require an active massage report"
        return None


def build(route: Route) -> Recipe | None:
    variant = route.variant or route.entry_data.get("protocol_variant")
    if not isinstance(variant, str) or variant not in _LAYOUTS:
        return None
    side = 0
    if variant == "dacheng_5":
        side = {0: 0, 0xAA: 1, 0xBB: 2}[route.entry_data.get("cb24_bed_selection", 0xAA)]
    model = Alya(variant, side=side)
    calls: dict[str, Description] = {}
    if model.has_clock:
        for key, enabled, days in (
            ("weekly", True, [0, 4, 6]),
            ("once", True, []),
            ("off", False, []),
        ):
            calls[f"clock_alarm:{key}"] = method(
                "configure_clock_alarm",
                enabled=enabled,
                weekdays=days,
                hour=6,
                minute=45,
                preset="zero_g",
            )
        calls["clock_alarm:read_disabled"] = method("execute", "query-alarm")
    if model.device == "bluetooth":
        calls["light:on_from_off"] = method("lights_on")
        calls["light:off_from_on"] = method("lights_off")
    calls.update(
        {
            "massage:turn_off": method("execute", "massage-off"),
            "massage:report_off": method("execute", "query-massage"),
            "massage:timer_while_off": method("set_massage_timer", 20),
            "massage:turn_on": method("execute", "massage-on"),
            "massage:report_on": method("execute", "query-massage"),
            "massage:timer_while_on": method("set_massage_timer", 20),
        }
    )
    fault = variant == "dacheng_5" and side == 2
    if fault:
        calls.update(
            {
                "fault:link_loss": method("move_back_up"),
                "after_reconnect:head_up": method("move_back_up"),
                "after_reconnect:massage": method("execute", "query-massage"),
            }
        )
    return Recipe(
        model,
        extra=calls,
        observe_after_notify=("received",),
        lease_control="headup",
        renew=(1200, 800),
        loss_after_ms=177 if fault else None,
    )
