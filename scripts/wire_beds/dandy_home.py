"""DANDY HOME 1.0.50 (55), OK6 receiver on Nordic UART.

E03/E05/E06/E10–E14 and the corrected schedule vectors describe the transport,
motion words and VERSION_6 table. The initially empty slot and immediate
readback from simulated storage are synthetic. Motion has no feedback frame.
"""

from __future__ import annotations

from datetime import datetime

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
QUERY = bytes.fromhex("e28003009a")
_MOTOR_BITS = 0xCF
_PRESETS = {0x08000000, 0x1000, 0x2000, 0x40000, 0x10000, 0x8000}
_ALARM_POSITIONS = {13, 14, 16, 17, 19, 28}
_ALARM_HEADER = b"\xed\x80\x03"


class DandyHome:
    def __init__(self) -> None:
        self.motion = 0
        self.clock: datetime | None = None
        self.alarm = (0, 0, 0, 0)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == RX:
            return b""
        if action in {"before", "disconnect"}:
            return b""
        if action != "write" or uuid != TX:
            raise ValueError(f"unexpected DANDY HOME operation {action} on {uuid}")
        if data.startswith(b"\x05\x02"):
            self._motion(data)
            return b""
        if self.motion:
            raise ValueError("alarm operation during active movement")
        if data == QUERY:
            table = _ALARM_HEADER + bytes(self.alarm) + bytes(8)
            notify(RX, table + bytes([~sum(table) & 0xFF]))
            return b""
        if sum(data) % 256 != 255:
            raise ValueError(f"invalid VERSION_6 checksum: {data.hex()}")
        if data.startswith(b"\xe7\x80\x01") and len(data) == 10:
            year, month, day, hour, minute, second = data[3:9]
            if not 100 <= year <= 199:
                raise ValueError("VERSION_6 year outside 2000–2099")
            self.clock = datetime(year + 1900, month + 1, day, hour, minute, second)
        elif data.startswith(_ALARM_HEADER) and len(data) == 16:
            self._set_alarm(data)
        else:
            raise ValueError(f"unexpected VERSION_6 packet: {data.hex()}")
        return b""

    def _motion(self, frame: bytes) -> None:
        if len(frame) != 7 or frame[-1]:
            raise ValueError(f"invalid DANDY HOME motion frame: {frame.hex()}")
        word = int.from_bytes(frame[2:6], "big")
        if word in _PRESETS:
            return  # Recall and save use the same word. There is no storage receipt.
        if word & ~_MOTOR_BITS:
            raise ValueError(f"unknown DANDY HOME movement word: {word:x}")
        self.motion = word

    def _set_alarm(self, frame: bytes) -> None:
        hour, minute, days, position = frame[3:7]
        weekdays = days & 0x7F
        if days:
            valid = (
                hour < 24 and minute < 60 and position in _ALARM_POSITIONS
                and (weekdays > 0 if days & 0x80 else weekdays.bit_count() == 1)
            )
        else:
            valid = (hour, minute, position) == (0, 0, 0)
        if not valid or any(frame[7:15]):
            raise ValueError(f"invalid VERSION_6 schedule: {frame.hex()}")
        self.alarm = hour, minute, days, position

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared and name in {"feet_up", "feet_down", "feet_stop"}
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support separate foot movement."
        ):
            return "DANDY HOME has three axes, including Legs, and no separate Feet axis"
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(SERVICE, ())
    props = route.layout.get("properties", {})
    if not (
        TX in chars and RX in chars
        and {"write", "write-without-response"}.issubset(props.get(TX, ()))
        and "notify" in props.get(RX, ())
    ):
        return None

    extra = {}
    for name, weekdays, preset in (
        ("once", [], "memory_1"),
        ("repeat", [0, 2, 4], "memory_3"),
        ("clear", [], "none"),
    ):
        extra[f"alarm:{name}"] = {
            "method": "configure_alarm", "kwargs": {}, "args": [{"alarm": {
                "enabled": name != "clear", "hour": 6, "minute": 37,
                "weekdays": weekdays, "wake_action": preset, "confirm_custom_position": True,
                "reference_time": "local_start", "record_identity": None,
            }}],
        }
    return Recipe(
        DandyHome(), extra=extra, timed_lease=True,
        observe_after=dict.fromkeys(
            ("sync_clock", "button:dandy_home_alarm_status_refresh", *extra),
            ("alarm_status",),
        ),
    )
