"""M Line 1.2.2 (38), com.okin.mline, unit 147.

ANALYSIS.md, vectors.json, dynamic_vectors.json and the Audit001 F1 repair
describe the app's writes and incoming fields. Device identity, initial state,
notification timing and query/readback exchanges are synthetic. No motor
position feedback is documented. The Okin ED alarm reply has no proven parser
or reply payload, so that route checks the writes and stays silent on query.
"""

from dataclasses import dataclass
from datetime import datetime

from scripts import wire_calls
from scripts.wire_beds import Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_FIRMWARE = "00002a26" + _SIG
_PROTOCOL = "00002a27" + _SIG
_WRITERS = {
    "6e400001" + _UART: "6e400002" + _UART,
    "0000ffe5" + _SIG: "0000ffe9" + _SIG,
}
_NOTIFIERS = {
    "6e400001" + _UART: "6e400003" + _UART,
    "0000ffe0" + _SIG: "0000ffe4" + _SIG,
}

# 05 02 control words and their reversed E6/FE/16 equivalents.
_AXES = {
    "two": frozenset({1, 2, 4, 8, 5, 10}),
    "triple": frozenset({1, 2, 4, 8, 16, 32}),
    "four": frozenset({1, 2, 4, 8, 16, 32, 64, 128}),
}
_PRESETS = frozenset({0x08000000, 0x00001000, 0x00008000, 0x00010000, 0x00040000})
_MASSAGE = frozenset({0x00000100, 0x10000000, 0x00000C00, 0x00000200})
_LIGHT = 0x00020000
_LEGACY_QUERY = bytes.fromhex("00 C0")
_OKIN_QUERY = bytes.fromhex("E1 80 03 9B")


def _decimal(value: int) -> int:
    high, low = divmod(value, 16)
    if high > 9 or low > 9:
        raise ValueError("Invalid M Line BCD digit")
    return high * 10 + low


@dataclass(frozen=True)
class _Alarm:
    wake: int
    mode: int
    hour: int
    minute: int

    def report(self) -> bytes:
        # The report includes an all-zero record with the enable byte still set.
        return bytes((0xA5, 0x0C, 0x0E, 0, self.wake, self.mode, self.hour, self.minute, 0, 1))


@dataclass
class _MLine:
    variant: str
    motors: str
    tx: str
    rx: str
    massage: bool
    legacy_sensor: bool
    truncated_live: bool
    subscribed: bool = False
    clock: datetime | None = None
    motion: int | None = None
    refresh_at: int = 0
    alarm: _Alarm = _Alarm(0, 0, 0, 0)
    alarm_at: int | None = None
    privacy: bool = False
    snore_angle: int = 0
    live_sent: bool = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in {"before", "disconnect"}:
            if self.motion is not None:
                raise ValueError("M Line movement crossed a command boundary without STOP")
            if action == "disconnect":
                self.subscribed = self.live_sent = False
                self.clock = None
            elif (
                self.variant == "sleep"
                and self.clock is not None
                and not self.live_sent
                and now_ms > 500
            ):
                # Unsolicited sensor input. Audit001 F1's truncated frame must
                # not prevent HA from publishing the following complete sample.
                if self.truncated_live:
                    notify(self.rx, bytes.fromhex("A6 10 03"))
                notify(self.rx, bytes.fromhex("A6 10 03 47 11 06"))
                self.live_sent = True
        elif action == "subscribe" and uuid == self.rx:
            self.subscribed = True
        elif action == "read" and self.subscribed:
            if uuid == _FIRMWARE:
                return b"1.0" if self.legacy_sensor else b"1.1"
            if uuid == _PROTOCOL:
                return b"SENSOR_VOICE"
            raise ValueError(f"Unexpected M Line read on {uuid}")
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected M Line GATT {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        okin = self.variant == "okin"
        if okin and data[:3] in (b"\xe6\xfe\x16", b"\xe7\x80\x01", b"\xed\x80\x03"):
            if sum(data) & 0xFF != 0xFF:
                raise ValueError("Invalid M Line P2 checksum")
        if okin and len(data) == 9 and data[:3] == b"\xe6\xfe\x16" and data[7] == 0:
            self._control(int.from_bytes(data[3:7], "little"), now_ms)
        elif not okin and len(data) == 7 and data[:2] == b"\x05\x02" and data[6] == 0:
            self._control(int.from_bytes(data[2:6], "big"), now_ms)
        elif (okin and len(data) == 10 and data[:3] == b"\xe7\x80\x01") or (
            not okin and len(data) == 9 and data[:2] == b"\x07\x04"
        ):
            self._clock(data)
        elif okin and len(data) == 16 and data[:3] == b"\xed\x80\x03" and data[7:15] == bytes(8):
            hour, minute, wake, mode = data[3:7]
            self._set_alarm(wake, mode, hour, minute, now_ms)
        elif (
            not okin
            and len(data) == 9
            and data[:2] == b"\x07\x05"
            and (data[2:] == bytes(7) or data[6:] == b"\0\x01\x01" and data[2])
        ):
            wake, mode, hour, minute = data[2:6]
            self._set_alarm(wake, mode, hour, minute, now_ms)
        elif data == (_OKIN_QUERY if okin else _LEGACY_QUERY):
            if self.alarm_at is not None and now_ms - self.alarm_at < 300:
                raise ValueError("M Line alarm queried before the set/disable delay")
            if not okin:
                notify(self.rx, self.alarm.report())
        elif data == b"\0\xb0":
            if self.variant == "sleep":
                self._status(notify)
        elif self.variant == "sleep":
            self._sleep_setting(data)
        else:
            raise ValueError(f"Unexpected M Line command {data.hex()}")

    def _control(self, word: int, now_ms: int) -> None:
        release_ms = 300 if self.variant == "okin" else 100
        if word == 0:
            if self.motion is not None and now_ms - self.refresh_at < release_ms:
                raise ValueError("M Line STOP arrived before the release delay")
            self.motion = None
        elif word in _AXES[self.motors] or word in _PRESETS:
            if self.motion is not None and (word != self.motion or now_ms - self.refresh_at != 200):
                raise ValueError("M Line motion changed without STOP or broke the 200 ms cadence")
            self.motion, self.refresh_at = word, now_ms
        elif word != _LIGHT and not (self.massage and word in _MASSAGE):
            raise ValueError(f"M Line control unavailable on this layout: {word:08x}")

    def _clock(self, data: bytes) -> None:
        if self.variant == "okin":
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
            return
        year, month, day, week, hour, minute, second = data[2:]
        if self.variant == "smartsainuo":
            clock = datetime(
                2000 + _decimal(year),
                _decimal(month),
                _decimal(day),
                _decimal(hour),
                _decimal(minute),
                _decimal(second),
            )
            expected = clock.isoweekday() % 7
        elif self.variant == "sleep":
            clock = datetime(1900 + year, month + 1, day, hour, minute, second)
            expected = clock.weekday()
        else:
            clock = datetime(2000 + year, month + 1, day, hour, minute, second)
            expected = clock.isoweekday()
        if week != expected:
            raise ValueError("Incorrect M Line clock weekday")
        self.clock = clock

    def _set_alarm(self, wake: int, mode: int, hour: int, minute: int, now_ms: int) -> None:
        modes = {
            "okin": (0, 17, 19),
            "smartsainuo": (0, 2, 3),
        }.get(self.variant, (1, 4, 5, 6, 8, 9))
        if self.variant == "smartsainuo":
            minute = _decimal(minute)
        if (
            (wake == 0 and any((mode, hour, minute)))
            or wake == 128
            or (0 < wake < 128 and wake.bit_count() != 1)
            or (wake > 0 and mode not in modes)
            or hour > 23
            or minute > 59
        ):
            raise ValueError("Invalid M Line alarm fields")
        self.alarm = _Alarm(wake, mode, hour, minute)
        self.alarm_at = now_ms

    def _status(self, notify: Notify) -> None:
        fields = bytearray(20)
        fields[:2] = b"\xa5\x0b"
        fields[15:17] = bytes((bool(self.snore_angle), self.snore_angle))
        fields[18 if self.legacy_sensor else 19] = int(self.privacy) * (
            1 if self.legacy_sensor else 2
        )
        notify(self.rx, bytes(fields))

    def _sleep_setting(self, data: bytes) -> None:
        if data in (b"\x01\xb2\0", b"\x01\xb2\x01"):
            self.privacy = bool(data[-1])
        elif data == b"\x04\x0b\0\0\0":
            self.snore_angle = 0
        elif len(data) == 5 and data[:2] == b"\x04\x0b" and data[4] in (1, 2):
            if data[2] == 1 and data[3] in (1, 3, 6):
                self.snore_angle = data[3]
            elif data[2:4] != b"\x02\x01":
                raise ValueError("Invalid M Line anti-snore setting")
        elif data != b"\x01\xb4\x01":
            raise ValueError(f"Unexpected M Line sleep command {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            or error != "ValueError"
            or detail != ("Choose an available M Line control and a hold up to 60 seconds")
        ):
            return None
        if self.motors == "two" and name in {"head_up", "head_down"}:
            return (
                "The two-motor page has a combined head/foot control and no independent neck motor."
            )
        if self.motors in {"two", "triple"} and name in {"lumbar_up", "lumbar_down"}:
            return "Only the four-motor page has an independent lumbar motor."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "mline" or route.variant not in {
        "sleep",
        "smart",
        "smartsainuo",
        "okin",
        "unknown",
    }:
        return None
    motors = str(route.entry_data.get("product_type", "two"))
    if motors not in _AXES:
        return None
    tx = rx = None
    for service, chars in route.layout["services"].items():
        if (writer := _WRITERS.get(service)) in chars:
            tx = writer
        if (notifier := _NOTIFIERS.get(service)) in chars:
            rx = notifier
    if tx is None or rx is None:
        return None

    alarm = {
        "hour": 7,
        "minute": 17,
        "weekdays": [0],
        "wake_action": "memory_1",
        "reference_time": "local_start",
        "record_identity": None,
    }
    extra = {
        "alarm:scheduled": wire_calls.method(
            "configure_alarm", {"alarm": {**alarm, "enabled": True}}
        ),
        "alarm:once": wire_calls.method(
            "configure_alarm", {"alarm": {**alarm, "enabled": True, "hour": 2, "weekdays": []}}
        ),
        "alarm:disable": wire_calls.method(
            "configure_alarm", {"alarm": {**alarm, "enabled": False}}
        ),
    }
    if route.variant == "sleep":
        extra.update(
            {
                "privacy:on": wire_calls.method("configure_privacy", True),
                "privacy:off": wire_calls.method("configure_privacy", False),
                "anti_snore:enable": wire_calls.method("configure_anti_snore", True, 6, 2),
                "anti_snore:demo": wire_calls.method(
                    "configure_anti_snore", False, 0, 1, demo=True
                ),
                "anti_snore:disable": wire_calls.method("configure_anti_snore", False, 0, 0),
            }
        )
    return Recipe(
        _MLine(
            route.variant,
            motors,
            tx,
            rx,
            bool(route.entry_data.get("has_massage")),
            bool(route.receiver_options.get("legacy_sensor")),
            bool(route.receiver_options.get("truncated_live")),
        ),
        extra=extra,
        renew=(1200, 800),
    )
