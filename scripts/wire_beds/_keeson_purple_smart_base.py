"""Purple Smart Base Premium and Premium Plus, from the published app's field layouts."""

from __future__ import annotations

from scripts.wire_calls import method, press, set_value, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, UART_STATUS, UART_WRITE

VARIANTS = {"purple_premium", "purple_premium_plus"}
_STOP = bytes.fromhex("04020000000000")
_RESET = bytes.fromhex("04020200000000")
_START = {
    bytes.fromhex("04020000080000"): (0,),
    bytes.fromhex("04020000040000"): (1,),
    bytes.fromhex("04020000010000"): (0, 1),
}
_MOTION_KEYS = {1, 2, 4, 8}
_PRESETS = {0x08000000, 0x1000, 0x8000, 0x10000, 0x4000}


class PurpleSmartBase:
    """Run the two control carriers and emit only fields the app interprets."""

    def __init__(self, route: Route) -> None:
        self.plus = route.variant == "purple_premium_plus"
        self.tx, self.rx = (UART_WRITE, UART_STATUS) if self.plus else (FFE_WRITE, FFE_STATUS)
        self.angles = [10, 20, 0, 0]
        self.strength = [0, 0]
        self.until_ms = 0
        self.light = False
        self.motion_light = True
        self.ticks = 5

    def _report(self, now_ms: int, notify: Notify) -> None:
        seconds = max(0, (self.until_ms - now_ms + 999) // 1000)
        if not seconds:
            self.strength[:] = [0, 0]
        reply = bytearray(16)
        reply[:2] = b"\xa5\x0b"
        reply[3:5] = bytes(divmod(seconds, 255))
        reply[6:8] = bytes(self.strength)
        reply[12] = self.light
        reply[14:16] = bytes((self.motion_light, self.ticks))
        notify(self.rx, bytes(reply))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "write":
            if uuid != self.tx:
                raise ValueError(f"Unexpected Purple Smart Base writer {uuid}")
            self._write(data, now_ms, notify)
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == b"\x01\xc0\x00":
            notify(self.rx, b"\xa5\x0c" + bytes(9) + b"\x79")
        elif data == b"\x00\xb0":
            self._report(now_ms, notify)
        elif data == _STOP:
            return
        elif data == _RESET:
            self.until_ms = now_ms
            self._report(now_ms, notify)
        elif data in _START:
            if self.until_ms <= now_ms:
                self.until_ms = now_ms + 600_000
            for zone in _START[data]:
                self.strength[zone] = {0: 1, 1: 3, 3: 6, 6: 0}[self.strength[zone]]
            self._report(now_ms, notify)
        elif data == bytes.fromhex("04020000020000"):
            self.until_ms += 600_000
            self._report(now_ms, notify)
        elif self.plus and data == bytes.fromhex("04020002000000"):
            self.light = not self.light
            self._report(now_ms, notify)
        elif self.plus and data in (b"\x01\x05\x00", b"\x01\x05\x01"):
            self.motion_light = data[-1] == 1
            self._report(now_ms, notify)
        elif len(data) == 4 and data[:2] == b"\x02\x06" and self.motion_light and data[2] in (0, 1):
            self.ticks += data[3] if data[2] else -data[3]
            if not 0 <= self.ticks <= 21:
                raise ValueError("Purple Smart Base duration outside the app's editor")
        else:
            self._control(data)

    def _control(self, data: bytes) -> None:
        motors = _MOTION_KEYS | {16, 32, 64, 128} if self.plus else _MOTION_KEYS
        if self.plus and len(data) == 7 and data[:2] == b"\x04\x02" and data[-1] == 0:
            word = int.from_bytes(data[2:6], "big")
            presets = _PRESETS | {0x2000}
        elif (
            not self.plus
            and len(data) == 8
            and data[:3] == b"\xe5\xfe\x16"
            and sum(data) % 256 == 255
        ):
            word = int.from_bytes(data[3:7], "little")
            presets = _PRESETS | {0x2000}  # Lounge on Premium.
        else:
            raise ValueError(f"Unexpected Purple Smart Base carrier {data.hex()}")
        if word in motors:
            bit = word.bit_length() - 1
            self.angles[bit // 2] = max(
                0, min(100, self.angles[bit // 2] + (1 if bit % 2 == 0 else -1))
            )
            # The app has no decoder for motor position, so the fake bed sends none.
        elif word not in presets:
            raise ValueError(f"Unknown Purple Smart Base key {word:#x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name.startswith("button:purple_cycle_")
            and error == "ServiceValidationError"
            and "while massage is off" in detail
        ):
            return "The intensity keys are only on the running massage page."
        if not declared and error == "ServiceValidationError" and "does not support" in detail:
            return "The selected Purple Smart Base layout has no such control."
        if not declared and error in {"NotImplementedError", "not_implemented", "unsupported"}:
            return "The selected Purple Smart Base layout has no such control."
        return None


def recipe(route: Route) -> Recipe:
    extra = {
        f"massage:{zone}:{minutes}": steps(
            set_value("select", "purple_massage_zone", zone),
            method("set_massage_timer", minutes),
        )
        for zone in ("Head", "Legs", "Both")
        for minutes in (10, 20, 30)
    }
    for zone in ("head", "legs"):
        key = f"purple_cycle_{zone}_massage"
        extra[f"massage:cycle:{zone}"] = steps(method("set_massage_timer", 10), press(key))
    extra["stop:after_recall"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(PurpleSmartBase(route), extra=extra)
