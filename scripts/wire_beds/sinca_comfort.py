"""The Comfort Bed App 1.0.2 (5), corrected A44 source report.

ANALYSIS.md and TX/RX vectors give the carrier roles, press/release words,
clock formats, status and alarm fields. The initial settings, firmware, stored
alarm and history timestamps are synthetic. No position reports or alarm-set
writes were found. A press stays active until the zero-mask release arrives.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method

_BASE = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_TX = {"6e400001" + _UART: "6e400002" + _UART, "0000ffe5" + _BASE: "0000ffe9" + _BASE}
_RX = {"6e400001" + _UART: "6e400003" + _UART, "0000ffe0" + _BASE: "0000ffe4" + _BASE}
_FIRMWARE = "00002a26" + _BASE
_PROTOCOL = "00002a27" + _BASE
_AXIS_WORDS = {1, 2, 4, 8}
_THIRD_AXIS = {16, 32}
_PRESETS = {0x8000000, 0x2000, 0x8000, 0x4000, 0x1000, 0x10000, 0x40000}
_ALARM_OFF = bytes.fromhex("070500000000000000")
_OKIN_ALARM_OFF = bytes.fromhex("ed80030000000000000000000000008f")
_HISTORY_ACK = bytes.fromhex("01b301")
type Variant = Literal["sleep", "okin", "smart", "smartsainuo", "unknown"]


def _bcd(byte: int) -> int:
    high, low = divmod(byte, 16)
    if high > 9 or low > 9:
        raise ValueError("invalid BCD clock digit")
    return high * 10 + low


@dataclass
class _Receiver:
    variant: Variant
    product: str
    tx: str
    rx: str
    subscribed: bool = False
    press: int = 0
    lamp: bool = False
    head: int = 1
    foot: int = 2
    wave: int = 2
    timer: int = 2
    privacy: bool = False
    anti_snore: tuple[int, int, int] = (0, 0, 0)
    alarm: bool = True
    clock: tuple[datetime, int] | None = None
    new_history: bool = True
    history_sent: int | None = None
    history_ack: int | None = None

    @property
    def missing_axes(self) -> tuple[str, ...]:
        if self.product == "two":
            return ("neck", "lumbar")
        if self.product == "triple":
            return ("lumbar",)
        return ()

    @property
    def extended(self) -> bool:
        return self.variant == "okin"

    def _set_clock(self, data: bytes, now_ms: int) -> None:
        match self.variant:
            case "okin":
                if len(data) != 10 or data[:3] != b"\xe7\x80\x01" or sum(data) % 256 != 255:
                    raise ValueError("invalid extended clock packet")
                yr, month, day, hour, minute, second = data[3:-1]
                stamp = datetime(1900 + yr, month + 1, day, hour, minute, second)
            case _:
                if len(data) != 9 or data[:2] != b"\x07\x04":
                    raise ValueError("invalid legacy clock packet")
                yr, month, day, weekday, hour, minute, second = data[2:]
                if self.variant == "smartsainuo":
                    stamp = datetime(2000 + _bcd(yr), _bcd(month), _bcd(day),
                                     _bcd(hour), _bcd(minute), _bcd(second))
                    expected = stamp.isoweekday() % 7
                elif self.variant == "sleep":
                    stamp = datetime(1900 + yr, month + 1, day, hour, minute, second)
                    expected = stamp.weekday()
                else:
                    stamp = datetime(2000 + yr, month + 1, day, hour, minute, second)
                    expected = stamp.isoweekday()
                if weekday != expected:
                    raise ValueError("weekday does not match the clock date")
        if self.clock is not None:
            prior, prior_ms = self.clock
            # The wire has whole-second precision and writes complete after ATT latency.
            if abs((stamp - prior).total_seconds() * 1000 - (now_ms - prior_ms)) > 1010:
                raise ValueError("clock advance does not match elapsed time")
        self.clock = stamp, now_ms

    def _status(self, notify: Notify) -> None:
        if self.extended:
            data = bytearray(23)
            data[:3] = b"\xf4\xfe\x16"
            data[11], data[12], data[19], data[21] = 2 * self.head, 2 * self.foot, self.timer, self.wave
            notify(self.rx, bytes(data[:20]))
            notify(self.rx, bytes(data[20:]))
            return
        data = bytearray(20 if self.variant == "sleep" else 9)
        data[:2] = b"\xa5\x0b"
        duration = max(1, 600 * (self.timer - 1)) if self.timer else 0
        data[4:6] = duration.to_bytes(2, "little" if self.variant == "sleep" else "big")
        raw = (0, 1, 3, 4)
        data[6:9] = bytes((self.wave, raw[self.head], raw[self.foot]))
        if self.variant == "sleep":
            data[15], data[16] = self.anti_snore[0], self.anti_snore[2]
            data[19] = 2 * self.privacy
        notify(self.rx, bytes(data))

    def _alarm_reply(self) -> bytes:
        # The app can read a stored alarm but its enable path fails before BLE.
        hour, minute, week = 7, 37, 0x85
        if self.extended:
            return b"\xed\x80\x03" + (bytes((hour, minute, week, 17)) if self.alarm else bytes(4))
        mode = 2 if self.variant == "smartsainuo" else 5
        return (bytes((0xA5, 0x0C, 0x0E, 0, week, mode, hour, minute, 0, 1))
                if self.alarm else b"\xa5\x0c\x00")

    def _control(self, data: bytes, notify: Notify) -> None:
        if self.extended:
            if len(data) != 9 or data[:3] != b"\xe6\xfe\x16" or sum(data) % 256 != 255:
                raise ValueError(f"invalid extended Sinca frame {data.hex()}")
            word = int.from_bytes(data[3:-1], "little")
        else:
            if len(data) != 7 or data[:2] != b"\x05\x02":
                raise ValueError(f"invalid legacy Sinca frame {data.hex()}")
            word = int.from_bytes(data[2:6], "big") | data[6] << 32
        if not word:
            # The extended status request and release share a frame. Model
            # the zero mask while idle as a read, and while pressed as STOP.
            if self.extended and not self.press:
                self._status(notify)
            self.press = 0
            return
        if self.press:
            raise ValueError("another press arrived before Sinca STOP")
        if word in _THIRD_AXIS and "neck" in self.missing_axes:
            raise ValueError("third actuator is unavailable on the two-motor layout")
        if word in _AXIS_WORDS | _THIRD_AXIS | _PRESETS:
            self.press = word
            return
        match word:
            case 0x20000:
                self.lamp = not self.lamp
                return
            case 0x100:
                self.head = self.foot = int(not (self.head or self.foot))
            case 0x800:
                self.head = (self.head + 1) % 4
            case 0x400:
                self.foot = (self.foot + 1) % 4
            case 0x200:
                self.timer = (self.timer + 1) % 5
            case 0x10000000:
                self.wave = (self.wave + 1) % 5
            case _:
                raise ValueError(f"unknown Sinca control {word:010x}")
        self.press = word

    def _history(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _HISTORY_ACK:
            if self.history_sent is None or now_ms - self.history_sent < 2000:
                raise ValueError("history ACK preceded the received transfer's idle deadline")
            if self.history_ack is not None and now_ms - self.history_ack != 100:
                raise ValueError("history ACK repeat was not 100 ms later")
            self.new_history = False
            self.history_ack = now_ms
        elif self.history_sent is None and (self.new_history or data == b"\x01\xb1\x01"):
            # Both history headers feed Reader. The all-records transfer spans 10 minutes.
            recent = bytes.fromhex("a63000000003017e0001170a")
            earlier = bytes.fromhex("a63100000003017e00011700")
            notify(self.rx, earlier + recent if data == b"\x01\xb1\x01" else recent)
            self.history_sent = now_ms

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == b"\x00\xb0":
            # Settings entry sends this legacy probe even on the extended route.
            if not self.extended:
                self._status(notify)
        elif data[:2] in (b"\x07\x04", b"\xe7\x80"):
            self._set_clock(data, now_ms)
        elif data == (b"\xe1\x80\x03\x9b" if self.extended else b"\x00\xc0"):
            notify(self.rx, self._alarm_reply())
        elif data == (_OKIN_ALARM_OFF if self.extended else _ALARM_OFF):
            self.alarm = False
        elif data in (b"\x01\xb1\x01", b"\x01\xb1\x02", _HISTORY_ACK):
            self._history(data, now_ms, notify)
        elif self.variant == "sleep" and data in (b"\x01\xb2\x00", b"\x01\xb2\x01"):
            self.privacy = bool(data[2])
        elif self.variant == "sleep" and len(data) == 5 and data[:2] == b"\x04\x0b":
            mode, position, angle = data[2:]
            if (mode, position, angle) == (0, 0, 0) or (
                mode == 1 and position in (1, 2) and angle in (1, 3, 6)
            ):
                self.anti_snore = mode, position, angle
            elif not (mode == 2 and position == 1 and angle in (1, 2)):
                raise ValueError("invalid Sinca anti-snore setting")
        else:
            self._control(data, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.press:
                raise ValueError("Sinca press was left active across commands")
            self.history_sent = self.history_ack = None
        elif action == "subscribe" and uuid == self.rx:
            self.subscribed = True
        elif action == "write" and self.subscribed and uuid == self.tx:
            self._write(data, now_ms, notify)
        elif action == "read" and uuid == _FIRMWARE:
            return b"1.1" if self.variant == "sleep" else b"1.0"
        elif action == "read" and uuid == _PROTOCOL:
            return b"SENSOR_VOICE" if self.variant == "sleep" else b""
        elif action == "disconnect":
            self.subscribed = False
        else:
            raise ValueError(f"unexpected Sinca GATT {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        if not declared and detail == "Choose an available motor and a hold between 1 millisecond and 60 seconds.":
            for axis in self.missing_axes:
                if name in {f"{axis}_up", f"{axis}_down"}:
                    return f"The {self.product} layout has no {axis} row in the app."
        if declared and self.variant != "sleep" and detail == "This action is available only on the Sleep receiver.":
            if name == "settings:anti_snore":
                return "The app's automatic anti-snore settings require the Sleep classifier."
            if name == "settings:demo_anti_snore":
                return "The app's automatic anti-snore demonstration requires the Sleep classifier."
        if declared and self.variant == "sleep" and name == "history:unconfirmed_all" and detail == (
            "This bed has report-length history. Confirm that the bed may mark those records as received."
        ):
            return "The app waits for a history consumer before acknowledging report-length data."
        return None


def build(route: Route) -> Recipe | None:
    variant = route.variant
    if route.bed_type != "sinca_comfort" or variant not in (
        "sleep", "okin", "smart", "smartsainuo", "unknown",
    ):
        return None
    services = route.layout["services"]
    tx = next(_TX[service] for service in reversed(services)
              if service in _TX and _TX[service] in services[service])
    rx = next(_RX[service] for service in reversed(services)
              if service in _RX and _RX[service] in services[service])
    bed = _Receiver(variant, str(route.entry_data.get("product_type", "two")), tx, rx)
    extra = {
        "settings:anti_snore": method("set_anti_snore", True, 2, 6, demo=False),
        "settings:demo_anti_snore": method("set_anti_snore", True, 2, 1, demo=True),
    }
    if variant == "sleep":
        extra.update({
            "settings:anti_snore_off": method("set_anti_snore", False, 1, 1, demo=False),
            "history:new": method("consume_history", all_records=False, confirmed=False),
            "history:no_new": method("consume_history", all_records=False, confirmed=False),
            "history:unconfirmed_all": method("consume_history", all_records=True, confirmed=False),
            "history:confirmed_all": method("consume_history", all_records=True, confirmed=True),
        })
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "async_on_connect", "async_after_connect"),
        lease_control="back_up",  # This controller offers a named hold without a timed cover callback.
        renew=(1200, 800),
        extra=extra,
        observe_after={
            "button:sinca_refresh_alarm": ("alarm_action", "alarm_repeat"),
            "button:sinca_disable_alarm": ("alarm_action", "alarm_repeat"),
        },
    )
