"""Synthetic ZXA responses, including the embedded report and its final ACK."""

from __future__ import annotations

from scripts.wire_calls import method, press, set_value, steps

from . import Notify, Recipe, Route

_RX = "0000fff1-0000-1000-8000-00805f9b34fb"
_TX = "0000fff2-0000-1000-8000-00805f9b34fb"
_FRAME = ("zxal", "zxap", "zxap2")
_MONITOR = ("zxam", "zxao")
_HEAT = ("zxan", "zxan2")
_DOUBLE = ("zxab2", *_HEAT)
_KEYS = {f"{m}_{d}" for m in ("head", "back", "legs", "feet") for d in ("up", "down", "stop")} | {
    "memory_program_1",
    "memory_recall_1",
}


class Bed:
    def __init__(self, key: str):
        self.key = key
        self.frame = key in _FRAME
        self.dual = key.startswith(("zxae", "zxai"))
        self.prefix = bytes.fromhex("a601" if self.frame else "a521" if self.dual else "a523")
        self.pad = bytes(11) if not (self.dual or self.frame or key in _MONITOR) else b""
        self.angles = bytes.fromhex("0f0007000300")
        self.pressure = 500
        self.subscribed = False
        self.scene = 0x14

    def packet(self, option: int, size: int) -> bytearray:
        return bytearray(
            self.prefix + bytes([1, size - 6, 0, 0, 3]) + option.to_bytes(2) + bytes(size - 9)
        )

    def status(self, notify: Notify, *, start: bool = False) -> None:
        if self.frame:
            if start:
                settings = self.packet(0x580, 61)
                settings[10:15] = bytes((1, 0, 3, 2, 1))
                notify(_RX, bytes(settings))
            data = self.packet(0x680, 78)
            data[10] = data[36] = 2
            data[62:68] = self.angles
            data[68] = self.scene
            data[75] = 1
            notify(_RX, bytes(data))
        elif self.dual:
            data = self.packet(0x2A4, 46)
            data[10] = 2 if self.key.endswith("left") else 1
            data[13:15] = self.pressure.to_bytes(2, "little")
            data[22:24] = bytes([1, 3])
            data[27] = 1
            data[30] = 2
            notify(_RX, bytes(data))
        elif self.key == "zxao":
            data = self.packet(0x1A4, 34)
            data[10:14] = bytes([1, 9, 74, 16])
            notify(_RX, bytes(data))
        else:
            data = self.packet(0x1A4, 113)
            data[10:12] = bytes([2, 69])
            data[20:22] = self.pressure.to_bytes(2, "little")
            data[33] = 0 if self.key in ("classic", "zxah") and not start and self.empty else 1
            data[52:55] = bytes([3, 1, 2])
            data[67] = 1
            data[102:106] = bytes([1, 9, 74, 16])
            notify(_RX, self.pad + data)
            if self.key in _HEAT and start:
                heat = self.packet(0x0AA4, 62)
                heat[48:52] = bytes([1, 8, 68, 15])
                notify(_RX, self.pad + heat)
        if start and (self.frame or self.key == "zxan2"):
            data = self.packet(0x683, 28)
            data[15:] = b"Asia/Shanghai"
            notify(_RX, self.pad + data)

    empty = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("disconnect", "before"):
            return b""
        if action == "subscribe" and uuid == _RX:
            self.subscribed = True
            self.status(notify, start=True)
            return b""
        if (
            action != "write"
            or uuid != _TX
            or not self.subscribed
            or data[:2] != self.prefix
            or not 1 <= data[2] <= 100
            or data[6] != 3
        ):
            raise ValueError("Invalid ZXA transport")
        if self.frame or self.dual:
            crc = 0
            for b in data[:5] + bytes(1) + data[6:]:
                crc ^= b
                for _ in range(8):
                    crc = ((crc << 1) ^ 7 if crc & 128 else crc << 1) & 255
            if data[5] != crc ^ 85:
                raise ValueError("Invalid ZXA CRC")
        elif sum(data) % 256 != 255:
            raise ValueError("Invalid ZXA sum")
        op = int.from_bytes(data[7:9])
        if op in (0x1A1, 0x2A1):
            # The sleeper leaves after the last air tap, allowing a reset.
            self.empty = data[-2:] == bytes((8, 178))
            self.pressure += 1 if (data[-1] == 177 or data[-2] == 1) else -1
            self.status(notify)
        elif op == 0x181:
            self.angles = data[10:]
            self.status(notify)
        elif op == 0x281:
            self.scene = {9: 0x12, 6: 12, 3: 6, 5: 10, 2: 4, 7: 14, 8: 16, 11: 24}[data[10]]
            self.angles = bytes(6) if data[10] == 2 else bytes.fromhex("0f0007000300")
            self.status(notify)
        elif op == 0x0D80:
            notify(_RX, bytes(self.packet(op, 10)))
        elif op in (0x283, 0x783):
            reply = self.packet(op, 11)
            reply[10] = 2
            notify(_RX, self.pad + reply)
        elif op == 0x983:
            notify(_RX, self.pad + self.packet(op, 28))
        elif op == 0x383:
            reply = self.packet(op, 18)
            if self.key in _MONITOR:
                reply[10], reply[13] = data[11], data[10]
            reply[17] = 1
            notify(_RX, self.pad + reply)
        elif op == 0x483:
            if data[10] == 255:
                notify(_RX, self.pad + self.packet(op, 10))
            else:
                stream = bytes.fromhex(
                    "1f8b08000000000002ffab562a4ece2f4a55b2b230ac05003f616e440c000000"
                )
                reply = self.packet(op, 11 + len(stream))
                reply[10] = 1
                reply[11:] = stream
                notify(_RX, self.pad + reply)
        elif op == 0x3A5:
            reply = self.packet(op, 17)
            reply[10] = 1 if len(data) == 11 and data[10] != 6 or data[-1] == 26 else 4
            notify(_RX, self.pad + reply)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError":
            if name in _KEYS and "relative motor commands" in detail:
                return "No relative axis writes or programmable memories."
            if (
                not self.frame
                and name in ("preset_flat", "lights_on", "lights_off", "massage_toggle")
                and "frame controls" in detail
            ):
                return "This receiver has no frame."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "cnzxa":
        return None
    key = route.entry_data["product_type"]
    extra = {}
    if key in _FRAME:
        extra["alarm:weekly"] = method(
            "configure_alarm",
            {
                "alarm": {
                    "record_identity": None,
                    "reference_time": "local_start",
                    "enabled": True,
                    "hour": 7,
                    "minute": 30,
                    "weekdays": [0, 6],
                    "wake_action": "wake_mode_1",
                }
            },
        )
        extra["angles"] = method("set_motor_positions", {"back": 60, "legs": 40, "lumbar": 30})
        extra["angles:flat"] = method("set_motor_positions", {"back": 0, "legs": 0, "lumbar": 0})
    if key in (*_MONITOR, *_FRAME, "zxan2"):
        extra["sleep:day"] = method("report", "day", "left", None, 0)
    elif not key.startswith(("zxae", "zxai")):
        extra["sleep:hourly"] = method("report", "hourly", "single", None, 2)
    if key.startswith("zxai_"):
        extra["automatic"] = steps(
            set_value("number", "cnzxa_strength", 2),
            set_value("switch", "cnzxa_automatic_air", True),
        )
    held = key in (*_DOUBLE, "zxag") or key.startswith("zxai_")
    first = (
        "button:cnzxa_consent"
        if key in _DOUBLE
        else "number:cnzxa_strength=1"
        if key.startswith("zxai_")
        else None
    )
    return Recipe(
        Bed(key),
        first_command=first,
        blocked_hold=not held,
        extra=extra,
        lease_control="waist_up" if held else None,
        renew=(1200, 800) if held else None,
        lease_setup=press("cnzxa_consent") if key in _DOUBLE else None,
    )
