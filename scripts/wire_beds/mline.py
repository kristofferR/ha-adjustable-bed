"""M Line 1.2.2 (38), com.okin.mline. ANALYSIS, control and dynamic vectors, Audit001 F1.

The GATT roles, control envelopes and clocks are also independently specified
by The Comfort Bed App and meise.motion (corrected clock trace). The apps
differ in their key sets, timers, settings and alarm layouts. Firmware strings,
initial settings, readback association, samples, transfer contents and link
loss are synthetic. There is no motor position parser. The synthetic OKIN query reply
echoes the current ED record. M Line's alarm page ignores that format.
"""

from dataclasses import dataclass
from datetime import datetime

from scripts.wire_calls import method, steps, stop

from . import Notify, Recipe, Route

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
VARIANTS = ("sleep", "smart", "smartsainuo", "okin", "unknown")
RAW_STOP = bytes.fromhex("05020000000000")
OKIN_STOP = bytes.fromhex("e6fe16000000000005")
HISTORY_NEW = bytes.fromhex("01b102")
HISTORY_ALL = bytes.fromhex("01b101")
HISTORY_ACK = bytes.fromhex("01b301")


@dataclass(frozen=True)
class Link:
    tx: str
    rx: str
    readable: frozenset[str]


def select_link(route: Route) -> Link | None:
    """The last service match wins separately for TX and RX, before checking properties."""
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    default = props.get("*", ("read", "write-without-response", "notify"))
    tx = rx = None
    for service, chars in services.items():
        if (writer := _WRITERS.get(service)) in chars:
            tx = writer
        if (notifier := _NOTIFIERS.get(service)) in chars:
            rx = notifier
    if (
        not tx
        or not rx
        or "write-without-response" not in props.get(tx, default)
        or not {"notify", "indicate"}.intersection(props.get(rx, default))
    ):
        return None
    readable = frozenset(
        char
        for char in services.get("0000180a" + _SIG, ())
        if char in (_FIRMWARE, _PROTOCOL) and "read" in props.get(char, default)
    )
    return Link(tx, rx, readable)


def control_word(data: bytes, *, okin: bool) -> int:
    """Read the four control bytes in 05 02 order. Neither envelope has a side byte."""
    if okin:
        if (
            len(data) == 9
            and data[:3] == b"\xe6\xfe\x16"
            and not data[7]
            and sum(data) % 256 == 255
        ):
            return int.from_bytes(data[3:7], "little")
    elif len(data) == 7 and data[:2] == b"\x05\x02" and not data[6]:
        return int.from_bytes(data[2:6], "big")
    raise ValueError(f"Invalid control frame {data.hex()}")


def _decimal(value: int) -> int:
    high, low = divmod(value, 16)
    if high > 9 or low > 9:
        raise ValueError("Invalid BCD digit")
    return high * 10 + low


def _clock(variant: str, data: bytes) -> datetime:
    if variant == "okin":
        if len(data) != 10 or data[:3] != b"\xe7\x80\x01" or sum(data) % 256 != 255:
            raise ValueError("Invalid extended clock packet")
        year, month, day, hour, minute, second = data[3:-1]
        return datetime(1900 + year, month + 1, day, hour, minute, second)
    if len(data) != 9 or data[:2] != b"\x07\x04":
        raise ValueError("Invalid raw clock packet")
    year, month, day, week, hour, minute, second = data[2:]
    if variant == "smartsainuo":
        stamp = datetime(
            2000 + _decimal(year),
            _decimal(month),
            _decimal(day),
            _decimal(hour),
            _decimal(minute),
            _decimal(second),
        )
        expected = stamp.isoweekday() % 7
    elif variant == "sleep":
        stamp = datetime(1900 + year, month + 1, day, hour, minute, second)
        expected = stamp.weekday()
    else:
        stamp = datetime(2000 + year, month + 1, day, hour, minute, second)
        expected = stamp.isoweekday()
    if week != expected:
        raise ValueError("Incorrect clock weekday")
    return stamp


@dataclass(kw_only=True)
class Receiver:
    """A subscribed link and one active key. A dropped link retires its pending release."""

    variant: str
    product: str
    link: Link
    legacy_sensor: bool = False
    subscribed: bool = False
    clock: datetime | None = None
    clock_repeat: bytes | None = None
    pressed: bytes | None = None
    last_ms: int = 0
    refresh_ms: int | None = None
    lost: bytes | None = None
    privacy: bool = False
    snore_angle: int = 0
    new_history: bool = True
    history_at: int | None = None
    repeat_request: bytes | None = None
    ack_at: int | None = None

    def history(
        self,
        data: bytes,
        now_ms: int,
        notify: Notify,
        *,
        idle_ms: int,
        repeat_ms: int,
    ) -> None:
        """One synthetic batch per request pair. Only an ACK retires the new record."""
        if data == HISTORY_ACK:
            if self.repeat_request or self.history_at is None or now_ms - self.history_at < idle_ms:
                raise ValueError("History ACK before a completed transfer")
            if self.ack_at is not None and now_ms - self.ack_at != repeat_ms:
                raise ValueError("Unexpected history ACK interval")
            self.new_history = False
            self.ack_at = now_ms
        elif self.history_at is not None:
            if data != self.repeat_request or now_ms - self.history_at != repeat_ms:
                raise ValueError("Unexpected history request repeat")
            self.repeat_request = None
        elif data == HISTORY_ALL or self.new_history:
            # Both headers deliver 12-byte records. The pair spans ten minutes.
            earlier = bytes.fromhex("a63100000003017e00011700")
            recent = bytes.fromhex("a63000000003017e0001170a")
            notify(self.link.rx, earlier + recent if data == HISTORY_ALL else recent)
            self.repeat_request = data
            self.history_at = now_ms

    @property
    def okin(self) -> bool:
        return self.variant == "okin"

    def press(self, data: bytes, now_ms: int, refresh_ms: int | None = None) -> None:
        self.pressed, self.last_ms, self.refresh_ms = data, now_ms, refresh_ms

    def sleep_status(self) -> bytearray:
        status = bytearray(20)
        status[:2] = b"\xa5\x0b"
        status[15:17] = bytes((bool(self.snore_angle), self.snore_angle))
        if self.legacy_sensor:
            status[18] = int(self.privacy)
        else:
            status[19] = 2 * self.privacy
        return status

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.pressed:
                raise ValueError("Key left active across commands without STOP")
            if self.clock_repeat:
                raise ValueError("Missing second OKIN clock write")
            if self.repeat_request:
                raise ValueError("Missing repeated history request")
            self.history_at = self.ack_at = None
        elif action == "disconnect":
            self.lost, self.pressed = self.pressed, None
            self.subscribed = False
            self.clock = self.clock_repeat = None
            self.history_at = self.ack_at = None
            self.repeat_request = None
        elif action == "subscribe" and uuid == self.link.rx:
            self.subscribed = True
        elif action == "read" and self.subscribed and uuid in self.link.readable:
            if uuid == _FIRMWARE:
                return b"1.0" if self.legacy_sensor else b"1.1"
            return b"SENSOR_VOICE"
        elif action == "write" and self.subscribed and uuid == self.link.tx:
            if self.pressed:
                elapsed = now_ms - self.last_ms
                if data == (OKIN_STOP if self.okin else RAW_STOP):
                    if elapsed < (300 if self.okin else 100):
                        raise ValueError("STOP arrived before the release delay")
                    self.pressed = None
                elif data == self.pressed and elapsed == self.refresh_ms:
                    self.last_ms = now_ms
                else:
                    raise ValueError("Changed control or invalid refresh without STOP")
            elif self.clock_repeat:
                if data != self.clock_repeat:
                    raise ValueError("Expected identical second OKIN clock write")
                self.clock_repeat = None
            elif data.startswith((b"\x07\x04", b"\xe7\x80\x01")):
                self.clock = _clock(self.variant, data)
                if self.okin:
                    self.clock_repeat = data
            else:
                self.command(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected GATT {action} on {uuid}")
        return b""

    def command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        raise NotImplementedError


# M Line user controls, excluding the massage-off builder with no active caller.
_AXES = {
    "two": {1, 2, 4, 8, 5, 10},
    "triple": {1, 2, 4, 8, 16, 32},
    "four": {1, 2, 4, 8, 16, 32, 64, 128},
}
_PRESETS = {0x08000000, 0x00001000, 0x00008000, 0x00010000, 0x00040000}
_MASSAGE = {0x00000100, 0x10000000, 0x00000C00, 0x00000200}


@dataclass(kw_only=True)
class _MLine(Receiver):
    loss_deadline_ms = 300  # Next refresh and the delayed Sleep release.
    massage: bool
    truncated_live: bool
    live_sent: bool = False
    alarm: bytes = bytes(4)
    alarm_at: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        result = super().respond(action, uuid, data, now_ms, notify)
        if (
            action == "before"
            and self.variant == "sleep"
            and self.clock
            and not self.live_sent
            and now_ms > 500
        ):
            # Unsolicited input. An Audit001 F1 short frame precedes the valid sample.
            if self.truncated_live:
                notify(self.link.rx, bytes.fromhex("a61003"))
            notify(self.link.rx, bytes.fromhex("a61003471106"))
            self.live_sent = True
        return result

    def command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data.startswith((b"\x05\x02", b"\xe6\xfe\x16")):
            word = control_word(data, okin=self.okin)
            if word in _AXES[self.product] or word in _PRESETS:
                self.press(data, now_ms, 200)
            elif word not in (0, 0x00020000) and not (self.massage and word in _MASSAGE):
                raise ValueError(f"M Line control unavailable on this layout: {word:08x}")
        elif self.okin and data.startswith(b"\xed\x80\x03"):
            if len(data) != 16 or data[7:15] != bytes(8) or sum(data) % 256 != 255:
                raise ValueError("Invalid M Line OKIN alarm frame")
            hour, minute, wake, mode = data[3:7]
            self._set_alarm(wake, mode, hour, minute, now_ms)
        elif (
            not self.okin
            and len(data) == 9
            and data[:2] == b"\x07\x05"
            and (data[2:] == bytes(7) or data[6:] == b"\0\x01\x01" and data[2])
        ):
            self._set_alarm(*data[2:6], now_ms=now_ms)
        elif data == (bytes.fromhex("e180039b") if self.okin else b"\0\xc0"):
            if self.alarm_at is not None and now_ms - self.alarm_at < 300:
                raise ValueError("M Line alarm queried before the set/disable delay")
            if self.okin:
                record = b"\xed\x80\x03" + self.alarm[2:] + self.alarm[:2] + bytes(8)
                notify(self.link.rx, record + bytes((255 - sum(record) % 256,)))
            else:
                # The disabled fixture has all-zero fields and a stale enable flag.
                notify(self.link.rx, b"\xa5\x0c\x0e\0" + self.alarm + b"\0\x01")
        elif data == b"\0\xb0":
            if self.variant == "sleep":
                notify(self.link.rx, bytes(self.sleep_status()))
        elif self.variant == "sleep":
            self._sleep_command(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected M Line command {data.hex()}")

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
        self.alarm = bytes((wake, mode, hour, minute))
        self.alarm_at = now_ms

    def _sleep_command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data in (b"\x01\xb2\0", b"\x01\xb2\x01"):
            self.privacy = bool(data[-1])
        elif data == b"\x04\x0b\0\0\0":
            self.snore_angle = 0
        elif len(data) == 5 and data[:2] == b"\x04\x0b" and data[4] in (1, 2):
            if data[2] == 1 and data[3] in (1, 3, 6):
                self.snore_angle = data[3]
            elif data[2:4] != b"\x02\x01":
                raise ValueError("Invalid M Line anti-snore setting")
        elif data in (HISTORY_NEW, HISTORY_ALL, HISTORY_ACK):
            self.history(data, now_ms, notify, idle_ms=1000, repeat_ms=307)
        elif data != b"\x01\xb4\x01":
            raise ValueError(f"Unexpected M Line sleep command {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.variant == "sleep"
            and self.lost == bytes.fromhex("05020000000100")
            and (name, error, detail)
            == (
                "fault:link_loss",
                "ConnectionError",
                "M Line BLE session changed or disconnected",
            )
        ):
            return "The link dropped with back-up held, before the next refresh and release."
        if (
            declared
            or error != "ValueError"
            or detail != "Choose an available M Line control and a hold up to 60 seconds"
        ):
            return None
        if self.product == "two" and name in {"head_up", "head_down"}:
            return (
                "The two-motor page has a combined head/foot control and no independent neck motor."
            )
        if self.product in {"two", "triple"} and name in {"lumbar_up", "lumbar_down"}:
            return "Only the four-motor page has an independent lumbar motor."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "mline" or route.variant not in VARIANTS:
        return None
    product = str(route.entry_data.get("product_type", "two"))
    link = select_link(route)
    if link is None or product not in _AXES:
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
        "alarm:scheduled": method("configure_alarm", {"alarm": {**alarm, "enabled": True}}),
        "alarm:once": method(
            "configure_alarm", {"alarm": {**alarm, "enabled": True, "hour": 2, "weekdays": []}}
        ),
    }
    # Sample each classifier's remaining mode encodings once. HA also exposes
    # the vibration enum, which the app's five-icon picker omits.
    if product == "four":
        for wake in ("zero_g", "flat", "memory_2", "massage", "anti_snore"):
            extra[f"alarm:{wake}"] = method(
                "configure_alarm", {"alarm": {**alarm, "enabled": True, "wake_action": wake}}
            )
    extra["alarm:disable"] = method("configure_alarm", {"alarm": {**alarm, "enabled": False}})
    if route.variant == "sleep":
        if product == "four":
            for position, label in ((1, "head"), (2, "elevation")):
                for angle in (1, 3, 6):
                    if (position, angle) != (2, 6):
                        extra[f"anti_snore:{label}:{angle}"] = method(
                            "configure_anti_snore", True, angle, position
                        )
            extra["anti_snore:demo_elevation"] = method(
                "configure_anti_snore", False, 0, 2, demo=True
            )
        extra.update(
            {
                "privacy:on": method("configure_privacy", True),
                "privacy:off": method("configure_privacy", False),
                "anti_snore:enable": method("configure_anti_snore", True, 6, 2),
                "anti_snore:demo": method("configure_anti_snore", False, 0, 1, demo=True),
                "anti_snore:disable": method("configure_anti_snore", False, 0, 0),
            }
        )
        if route.receiver_options.get("history"):
            extra["history:new"] = method("read_history")
            extra["history:all"] = {"service": "mline.history_ack", "data": {"all_records": True}}
            extra["history:no_new"] = method("read_history")
    loss = route.receiver_options.get("loss_during_hold")
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after:reconnect"] = method("move_back_down")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "mline":
        extra["stop_after_demo"] = steps(
            method("configure_anti_snore", False, 0, 1, demo=True), method("stop_all"),
        )
        extra["stop_during_save"] = stop(method("hold_control", "memory_1", 5500), scheduled=True, after_s=1)
        extra["stop_after_save_threshold"] = stop(
            method("hold_control", "memory_1", 12000), scheduled=True, after_s=6.5,
        )
    return Recipe(
        _MLine(
            variant=route.variant,
            product=product,
            link=link,
            massage=bool(route.entry_data.get("has_massage")),
            legacy_sensor=bool(route.receiver_options.get("legacy_sensor")),
            truncated_live=bool(route.receiver_options.get("truncated_live")),
        ),
        extra=extra,
        renew=(1200, 800),
        loss_after_ms=155 if loss else None,
    )
