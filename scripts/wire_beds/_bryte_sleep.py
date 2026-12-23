"""BRYTE Bed & Sleep Service 1.4.3 (140). A synthetic first-generation mattress."""

from __future__ import annotations

import struct

from scripts.wire_calls import method, set_value, steps

from . import Notify, Recipe, Route
from ._bryte_probes import BASE_PROBES

_SERVICE = "00001234-0000-1000-8000-00805f9b34fb"
_LENGTH_FIRST = {3, 15, 23, 41, 43, 44}
_NO_PAYLOAD = {34, 35, 37, 38}
_WAVE, _BOOST, _OVERNIGHT, _POOR_AIR = 0x01, 0x15, 0x0C, 0x1B
_TIMED = {0x0B, 0x14, 0x15, 0x16, 0x17, 0x18, 0x19}
_WAKE = {0x0D, 0x12, 0x13}
_RESULTS = {
    0x0F: (14, [(13, 1), (18, 1), (33, 1), (35, 2), (37, 1), (39, 1)]),
    0x10: (13, [(n, 1) for n in range(1, 55)]),
    0x11: (24, [(n, 2 if n == 5 else 1) for n in range(1, 31)]),
}
SUCCESS, INVALID, NOT_ALLOWED, NOT_FOUND = 1, 2, 6, 10


def packets(
    op: int, tx: int, data: bytes, *, status: int = 0, length: int | None = None
) -> list[bytes]:
    head = bytes((op, tx))
    declared = len(data) if length is None else length
    rows = [(head + b"\x02" + declared.to_bytes(4)).ljust(20, b"\0")]
    while len(data) > 16:
        rows.append(head + b"\0" + data[:17])
        data = data[17:]
    return [*rows, (head + b"\x01" + bytes([status]) + data).ljust(20, b"\0")]


def program(
    number: int, code: int, state: int, side: int, duration: int, remaining: int, extra: bytes = b""
) -> bytes:
    head = struct.pack(">BBBBHHB", number, code, state, side, duration, remaining, len(extra))
    return head + extra


class SleepMattress:
    def __init__(self, route: Route) -> None:
        self.writer, self.reply, self.broadcast = route.layout["services"][_SERVICE]
        info = next(chars for key, chars in route.layout["services"].items() if key != _SERVICE)
        self.info = info
        self.firmware = b"0.9.5" if route.sid.endswith(":early") else b"1.0.20"
        self.model, self.software, self.recovery = b"B1", b"3.0", b"no"
        # Number to code, side, seconds and extra bytes of what is running.
        self.running: dict[int, tuple[int, int, int, bytes]] = {}
        self.quiet = False
        # The nightly program resumes at a later query, not at the one that checks a stop.
        self.night = False
        self.poor_air = False
        self.refuse: set[int] = set()
        self.sent: list[tuple[int, bytes]] = []
        self.settings = {
            (side, key): bytes(value)
            for side in (0, 1)
            for key, value in {
                1: [1], 2: [2], 9: [3], 10: [1], 13: [2], 14: [20, 23, 0, 55, 0, 40, 15, 10],
                15: [1], 16: [1], 17: [1],
            }.items()
        }
        self.system = {3: b"BED1", 6: b"prod"}
        self.preview: dict[int, bytes] = {}
        self._number = 6
        self._next_tx = 1
        self._length: int | None = None
        self._body = bytearray()

    def _sides(self, side: int) -> tuple[int, ...]:
        if side > 2:
            raise ValueError("unassigned side")
        return (0, 1) if side == 2 else (side,)

    def report(self, notify: Notify, *rows: bytes) -> None:
        for frame in packets(20, 7, b"".join(rows)):
            notify(self.broadcast, frame)

    def start(
        self, notify: Notify, code: int, side: int, seconds: int, extra: bytes = b""
    ) -> int:
        self._number += 1
        self.running[self._number] = code, side, seconds, extra
        if not self.quiet:
            self.report(notify, program(self._number, code, 2, side, seconds, seconds, extra))
            self.report(notify, program(self._number, code, 3, side, seconds, seconds, extra))
        return self._number

    def end(self, notify: Notify, number: int) -> None:
        code, side, seconds, extra = self.running.pop(number)
        if not self.quiet:
            self.report(notify, program(number, code, 4, side, seconds, 0, extra))
            self.report(notify, program(number, code, 5, side, seconds, 0, extra))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "read":
            values = (self.model, b"0011223344556677", b"Bryte", self.firmware, self.software)
            return dict(zip(self.info, values, strict=True))[uuid]
        if action != "write":
            return b""
        if uuid != self.writer or len(data) != 20 or data[1] != self._next_tx:
            raise ValueError("wrong writer, transaction or fragment size")
        op, tx, kind = data[:3]
        if kind == 2:
            if any(data[7:]):
                raise ValueError("length frame padding")
            self._length = int.from_bytes(data[3:7])
            return b""
        if kind == 0:
            self._body.extend(data[3:])
            return b""
        if kind != 1 or data[3]:
            raise ValueError("expected a final frame")
        self._next_tx = tx % 250 + 1
        payload = bytes(self._body) + data[4:]
        if (self._length is None) != (op not in _LENGTH_FIRST and not self._body):
            raise ValueError("missing or needless length frame")
        if self._length is not None:
            if any(payload[self._length :]):
                raise ValueError("bad padding")
            payload = payload[: self._length]
        if op in _NO_PAYLOAD and any(payload):
            raise ValueError("unexpected payload")
        self._body.clear()
        self._length = None
        self.sent.append((op, payload))
        later: list[tuple[int, int, int, bytes]] = []
        status, body = (
            (NOT_ALLOWED, b"") if op in self.refuse else self._answer(op, payload, notify, later)
        )
        if op in (36, 42, 46, 50) and status == SUCCESS:
            for frame in packets(op, tx, body, status=status):
                notify(self.reply, frame)
        else:
            notify(self.reply, bytes((op, tx, 1, status)).ljust(20, b"\0"))
        for code, side, seconds, extra in later:
            self.start(notify, code, side, seconds, extra)
            if result := _RESULTS.get(code):
                kind, rows = result
                pairs = bytes(byte for row in rows for byte in row)
                # The length of these reports counts pairs.
                for frame in packets(kind, 8, pairs, length=len(rows)):
                    notify(self.broadcast, frame)
        return b""

    def _answer(
        self, op: int, data: bytes, notify: Notify, later: list[tuple[int, int, int, bytes]]
    ) -> tuple[int, bytes]:
        if op == 50:
            known = {6: self.firmware}
            return SUCCESS, b"".join(
                bytes((k, len(known[k]))) + known[k] for k in data[1 : 1 + data[0]]
            )
        if op == 42:
            known = {**self.system, 10: self.recovery}
            return SUCCESS, b"".join(
                bytes((k, len(known[k]))) + known[k] for k in data[1 : 1 + data[0]]
            )
        if op == 36:
            rows = [(side, key) for side in self._sides(data[0]) for key in data[2 : 2 + data[1]]]
            return SUCCESS, b"".join(
                bytes((*row, len(self.settings[row]))) + self.settings[row] for row in rows
            )
        if op == 46:
            sleeping = {side for code, side, *_ in self.running.values() if code == _OVERNIGHT}
            stopping = len(self.sent) > 1 and self.sent[-2][0] in (45, 55)
            if self.night and not stopping and self.firmware >= b"1.0":
                for side in {0, 1} - sleeping:
                    self.start(notify, _OVERNIGHT, side, 0)
            if self.poor_air:
                self.poor_air = False
                self.start(notify, _POOR_AIR, 2, 0)
            for side in (0, 1):
                notify(self.broadcast, bytes((2, side)) + struct.pack(">8H", *range(500, 900, 50)))
            notify(self.broadcast, bytes((5, 0, 0)))
            notify(self.broadcast, bytes((5, 1, 2)))
            return SUCCESS, b"".join(
                program(number, code, 3, side, seconds, seconds, extra)
                for number, (code, side, seconds, extra) in self.running.items()
                if data[side]
            )
        if op == 44:
            side, code, seconds, size = struct.unpack_from(">BBHB", data)
            extra = data[5:]
            self._sides(side)
            expected = {
                _WAVE: (5 * 60 <= seconds <= 30 * 60 and extra == b"\x28\x03"),
                0x14: seconds == 0 and not extra and self.firmware < b"1.0",
                _BOOST: seconds == 0 and extra in (b"\x01", b"\x02"),
                0x0F: (side, seconds, extra) == (2, 50, b""),
                0x10: (side, seconds, extra) == (2, 270, b""),
                0x11: (side, seconds, extra) == (2, 95, b""),
                **dict.fromkeys(
                    (0x16, 0x17, 0x18, 0x19),
                    seconds == 7200 and not extra and self.firmware >= b"1.0",
                ),
            }
            if size != len(extra) or not expected.get(code):
                raise ValueError("the app starts no such program")
            later.append((code, side, seconds, extra))
            return SUCCESS, b""
        if op == 45:
            return self._stop(data, notify), b""
        if op == 55:
            if data[1] != 1:
                raise ValueError("unknown task")
            for number, (code, side, _, _) in tuple(self.running.items()):
                if code in _WAKE and set(self._sides(side)) & set(self._sides(data[0])):
                    self.end(notify, number)
            return SUCCESS, b""
        if op == 22:
            side, position, *zones, transient = data[:11]
            if position != 1 or max(zones) > 100 or transient > 1:
                raise ValueError("bad firmness")
            for target in self._sides(side):
                self.preview[target] = bytes(zones)
                if not transient:
                    self.settings[target, 14] = bytes(zones)
            return SUCCESS, b""
        if op == 23:
            while data:
                side, key, size = data[:3]
                value, data = data[3 : 3 + size], data[3 + size :]
                if len(value) != size or key not in (*range(1, 5), *range(9, 18)):
                    raise ValueError("bad side setting")
                for target in self._sides(side):
                    self.settings[target, key] = value
            return SUCCESS, b""
        if op == 41:
            while data:
                key, size = data[:2]
                value, data = data[2 : 2 + size], data[2 + size :]
                if key not in (2, 4) or len(value) != size:
                    raise ValueError("only the name and time zone are user settings")
                value.decode()
                self.system[key] = value
            return SUCCESS, b""
        if op == 56:
            self.running.clear()
            notify(self.broadcast, bytes((22, 1)))
        elif op == 53:
            self._sides(data[0])
        elif op == 25 and data[0] == 3:
            self.poor_air = self.night
        else:
            raise ValueError("unexpected request")
        return SUCCESS, b""

    def _stop(self, data: bytes, notify: Notify) -> int:
        number, code, flag = data[:3]
        if number == 0xFF and (code, flag) == (_WAVE, 0):
            waves = [n for n, row in self.running.items() if row[0] == _WAVE]
            if not waves:
                return NOT_FOUND
            self.end(notify, waves[-1])
            return SUCCESS
        if number not in self.running:
            return NOT_FOUND
        running = self.running[number][0]
        wanted = (_WAVE, 0) if running == _WAVE else (0x0B if running in _TIMED else running, 1)
        if (code, flag) != wanted:
            return INVALID
        self.end(notify, number)
        return SUCCESS

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in BASE_PROBES
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "This mattress adjusts firmness and has no adjustable base motors."
        if ("_contour=" in name or "_firmness=" in name) and "current motion" in detail:
            return "The wave of an earlier row still runs. The firmness rows stop it first."
        if name == "button:bryte_resume_temperature" and "no pause" in detail:
            return "The air is good, so there is no pause to end."
        if self.firmware < b"1.0" and "unavailable for this bed" in detail:
            if name == "button:bryte_resume_temperature" or "_overnight_adjustment=" in name:
                return "Firmware before 1.0 does not offer this."
        return None


def build(route: Route) -> Recipe:
    early = route.sid.endswith(":early")
    level = "automatic" if early else "max_heat"
    off = method("set_temperature", 0, "off")
    waves_off = method("set_wave", 2, "off")
    mattress = SleepMattress(route)
    mattress.night = True
    return Recipe(
        mattress,
        blocked_hold=True,
        extra={
            "temperature:start_off": steps(method("set_temperature", 0, level), off),
            "temperature:both": steps(
                method("control", 2, level), method("control", 2, "temperature_off")
            ),
            "wave:start_stop": steps(method("set_wave", 1, "30"), method("set_wave", 1, "off")),
            "firmness:profile": steps(waves_off, set_value("select", "bryte_left_contour", "soft")),
            "firmness:level": set_value("number", "bryte_right_firmness", 60),
            "zones:save": method("firmness", 0, "save", [10, 20, 30, 40, 50, 60, 70, 80]),
            "zones:restore": method("firmness", 0, "restore"),
            "bed:preferences": method("preferences", 2, {"bed_name": "Søndre", "time_zone": "UTC"}),
            "side:preferences": method(
                "preferences", 0, {"privacy": True, "wake_assist": False, "wake_surface": "wave"}
            ),
            "side:schedule": method(
                "preferences",
                1,
                {"days": [{"day": 1, "wake": 420, "bed": 1350}, {"day": 7, "wake": 540, "bed": 65535}]},
            ),
            "check:sensors": method("control", 2, "check_sensors"),
            "check:air": method("control", 2, "check_air"),
            "check:temperature": steps(
                method("control", 2, "check_temperature"), method("control", 2, "stop_checks")
            ),
            "side:reset": method("control", 1, "reset_side"),
            "bed:restart": method("control", 2, "restart"),
            **({} if early else {"air:resume": method("control", 2, "resume_temperature")}),
            "bed:reset": method("control", 2, "reset"),
        },
    )
