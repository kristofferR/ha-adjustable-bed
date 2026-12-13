"""SonicSleep 1.0.4 (10400), IQRM.

E-GATT/E-SESSION select the transport, E-BUILD/E-MOTOR/E-PRESET define the
functions, and E-NOTIFY/E-EXTENDED/E-ALARM-CALLERS define the reports and alarm
workflow, including repair R179-A001. Positions, refresh expiry, sample
timing and initially populated alarm storage are synthetic. The source
decodes raw motor angles but does not establish calibration or a watchdog.
"""

from __future__ import annotations

from datetime import datetime

from . import Notify, Recipe, Route

_BASE = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_RICHMAT = "d44bc439-abfd-45a2-b575-92541612"
_W5 = "-3c17-d293-8e48-14fe2e4da212"
_NORDIC = "6e400001" + _UART
_WRITERS = {
    _NORDIC: "6e400002" + _UART,
    "0000fee9" + _BASE: _RICHMAT + "9600",
    "0000fee9-0000-1000-8000-00805f9b34bb": _RICHMAT + "9622",
    "0000ffe0" + _BASE: "0000ffe2" + _BASE,
    "0000fff0" + _BASE: "0000fff2" + _BASE,
    "0000e0ff" + _W5: "00000002" + _W5,
}
_LINK = bytes.fromhex("6e0820060300009f")
_LIST = bytes.fromhex("6e0820050100009c")
_MOTORS = {0x24: (1, 0), 0x25: (-1, 0), 0x26: (0, 1), 0x27: (0, -1), 0x29: (1, 1), 0x2A: (-1, -1)}
_SAVED = {0x66: 0x45, 0x65: 0x59, 0x64: 0x58, 0x69: 0x46, 0x2B: 0x2E, 0x2C: 0x2F}


def _checked(body: bytes) -> bytes:
    return body + bytes((sum(body) & 0xFF,))


class SonicSleep:
    def __init__(self, writer: str, notifier: str, raw: bool) -> None:
        self.writer = writer
        self.notifier = notifier
        self.raw = raw
        self.setup = 0
        self.subscribed = False
        self.epoch: tuple[int, int] | None = None
        self.calendar: datetime | None = None
        self._calendar_pending = False
        self.alarms = {3: bytes.fromhex("0307061e4583"), 9: bytes.fromhex("0988fafba755")}
        self.positions = (2000, 1200)  # Hundredths of a synthetic raw angle unit.
        self._sample = self.positions
        self._motion = (0, 0)
        self._renewed = 0
        self._last_ms = self._sample_ms = 0
        self._presets = {
            code: (3000 + index * 400, 1500 + index * 200)
            for index, code in enumerate(_SAVED.values())
        }

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self._travel(now_ms)
        if action == "before" or (
            action == "write" and self._motion != (0, 0) and now_ms - self._sample_ms >= 500
        ):
            for axis, (old, angle) in enumerate(zip(self._sample, self.positions, strict=True)):
                if old // 100 != angle // 100:
                    notify(
                        self.notifier, _checked(bytes((0x6E, 0x90, 0x31 | axis << 2, angle // 100)))
                    )
            self._sample = self.positions
            self._sample_ms = now_ms
        if action == "before":
            return b""
        if action == "subscribe" and uuid == self.notifier:
            self.subscribed = True
            self.setup = 0
            self._calendar_pending = False
        elif action == "disconnect":
            self.subscribed = False
            self._motion = (0, 0)
        elif action == "write" and uuid == self.writer and self.subscribed:
            if self.setup < 3:
                self._startup(data, notify)
            elif self.setup < 5 or self._calendar_pending or data[2:3] == b"\x20":
                self._extended(data, notify)
                self.setup = min(5, self.setup + 1)
            else:
                self._function(data, now_ms)
        else:
            raise ValueError(f"unexpected SonicSleep operation {action} on {uuid}")
        return b""

    def _startup(self, data: bytes, notify: Notify) -> None:
        exit_limit, query = (
            (b"\x00", b"\x01")
            if self.raw
            else (
                bytes.fromhex("6e02010071"),
                bytes.fromhex("6e08010178"),
            )
        )
        if data != (exit_limit, query, _LINK)[self.setup]:
            raise ValueError(f"out-of-order SonicSleep startup: {data.hex()}")
        self.setup += 1
        if data == query:
            notify(self.notifier, bytes.fromhex("6e09010078"))
        elif data == _LINK:
            notify(self.notifier, bytes.fromhex("6e200d06030200524d2d4100b3"))

    def _travel(self, now_ms: int) -> None:
        # Let consecutive refreshes accumulate travel. In this simulation,
        # silence beyond one 100 ms tick plus write latency ends refresh.
        expires = self._renewed + 110
        elapsed = max(0, min(now_ms, expires) - self._last_ms)
        head, foot = (
            min(9000, max(0, old + elapsed * direction))
            for old, direction in zip(self.positions, self._motion, strict=True)
        )
        self.positions = (head, foot)
        self._last_ms = now_ms
        if now_ms >= expires:
            self._motion = (0, 0)

    def _function(self, data: bytes, now_ms: int) -> None:
        if self.raw and len(data) == 1:
            code = data[0]
        elif (
            not self.raw
            and len(data) == 5
            and data[:3] == b"\x6e\x01\x00"
            and data == _checked(data[:-1])
        ):
            code = data[3]
        else:
            raise ValueError(f"invalid SonicSleep function: {data.hex()}")
        if code in _MOTORS:
            self._motion = _MOTORS[code]
            self._renewed = now_ms
        elif code == 0x31 or code in self._presets:
            self._motion = (0, 0)
            self.positions = self._presets.get(code, (0, 0))
        elif code in _SAVED:
            self._presets[_SAVED[code]] = self.positions
        else:
            raise ValueError(f"unsupported SonicSleep function: {code:02x}")

    def _extended(self, data: bytes, notify: Notify) -> None:
        if (
            len(data) < 8
            or data[0] != 0x6E
            or data[1] != len(data)
            or data[2] != 0x20
            or data != _checked(data[:-1])
        ):
            raise ValueError(f"invalid SonicSleep extended frame: {data.hex()}")
        command, payload = data[3:6], data[6:-1]
        if (self.setup == 3 and command != b"\x08\x02\x01") or (
            self._calendar_pending and command != b"\x08\x03\x01"
        ):
            raise ValueError("SonicSleep requires an epoch write followed by calendar")
        if command == b"\x08\x02\x01" and len(payload) == 5:
            self.epoch = (
                int.from_bytes(payload[:4], "big"),
                int.from_bytes(payload[4:], signed=True),
            )
            self._calendar_pending = True
        elif command == b"\x08\x03\x01" and len(payload) == 6 and self._calendar_pending:
            year, month, day, hour, minute, second = payload
            self.calendar = datetime(1970 + year, month, day, hour, minute, second)
            self._calendar_pending = False
        elif data == _LINK:
            notify(self.notifier, bytes.fromhex("6e200d06030200524d2d4100b3"))
        elif data == _LIST:
            for record in self.alarms.values():
                notify(self.notifier, _checked(bytes.fromhex("6e200d050102") + record))
        elif command == b"\x05\x01\x01" and len(payload) == 6:
            self._upsert(payload)
            notify(self.notifier, bytes.fromhex("6e07010177"))
        elif command == b"\x05\x02\x01" and len(payload) == 1 and payload[0] in self.alarms:
            del self.alarms[payload[0]]
            notify(self.notifier, bytes.fromhex("6e07010278"))
        else:
            raise ValueError(f"unsupported SonicSleep extended frame: {data.hex()}")

    def _upsert(self, payload: bytes) -> None:
        number, opaque, hour, minute, preset, repeat = payload
        existing = self.alarms.get(number)
        form = opaque == 0 and hour < 24 and minute < 60 and preset in _SAVED.values()
        toggle = (
            existing is not None
            and payload[:-1] == existing[:-1]
            and repeat >> 1 == existing[-1] >> 1
        )
        next_id = next((i for i in range(1, 8) if i not in self.alarms), None)
        if not toggle and not (form and (existing is not None or number == next_id)):
            raise ValueError(f"invalid SonicSleep alarm fields: {payload.hex()}")
        self.alarms[number] = payload

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and (name, error, detail) == ("preset_zero_g", "unsupported", ""):
            return "SonicSleep exposes Zero Gravity through its dedicated preset button (E-PRESET)"
        return None


def _request(operation: str, **data: object) -> dict:
    return {"service": "sonicsleep.request", "data": {"operation": operation, **data}}


def build(route: Route) -> Recipe | None:
    if route.bed_type != "sonicsleep" or route.entry_data.get("product_type", "one") != "one":
        return None
    props = route.layout.get("properties", {})
    default = props.get("*", ())
    # Each fixture describes one complete, unambiguous receiver GATT table.
    for service, chars in route.layout.get("services", {}).items():
        writer = _WRITERS.get(service)
        if writer is None or writer not in chars or "write" not in props.get(writer, default):
            continue
        notifier = next((char for char in chars if "notify" in props.get(char, default)), None)
        if notifier is not None:
            break
    else:
        return None

    return Recipe(
        SonicSleep(writer, notifier, service == _NORDIC),
        extra={
            "alarm:list": _request("list"),
            "alarm:toggle_off": _request("toggle", id=3, enabled=False),
            "alarm:toggle_on": _request("toggle", id=3, enabled=True),
            "alarm:new": _request("new", hour=6, minute=37, days=[0, 6], enabled=True),
            "alarm:readback": _request("list"),
            "alarm:toggle_raw": _request("toggle", id=9, enabled=False),
            "alarm:edit": _request("edit", id=9, hour=6, minute=30, days=[0, 6], enabled=False),
            "alarm:delete": _request("delete", id=9),
            "alarm:after_delete": _request("list"),
        },
    )
