"""Symphony Sleep Sense 2.8.0 (194), E-SESSION/E-FRAMES/E-ALARM and repair001.

Model and selector are independent. Reply fields follow LV01–04, the alarm
page bindings and the repaired notification boundaries. Initial state,
reserved reply fields, delivery and massage progression are synthetic.
Movement tracks release only: the app's raw telemetry has no proven motor
position meaning. The confirmation and diagnostic writes have no modeled ACK.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method, set_value, steps

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FFE0 = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE4 = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_READS = {
    "00002a26-0000-1000-8000-00805f9b34fb": b"1.1.0",
    "00002a27-0000-1000-8000-00805f9b34fb": b"SENSOR_VOICE",
}
_CONFIRM = bytes.fromhex("2a000005810901ffff00002225124b")
_ALARM_P1 = b"\xed\x80\x03"
_ALARM_P3 = b"\xa5\x0c\x0e"
_ALARM_P2 = b"\x2a\x00\x00\x03\x81\x07\x01"
_PRESETS = {0x1000, 0x8000, 0x10000, 0x40000, 0x08000000}
_HILO_PRESETS_AND_SAVES = {0x2000, 0x4000, 0x41000, 0x42000, 0x44000, 0x48000, 0x50000}
# G1: third/fourth axis, grouped motion, and the split P1 side overrides.
_MOTOR_MASKS = {
    (0, 0): {1, 2, 4, 8, 5, 10, 16, 32},
    (10, 1): {1, 2, 4, 8, 5, 10, 64, 128},
    (10, 2): {1, 2, 4, 8, 5, 10, 64, 128},
    (13, 0): {1, 2, 4, 8, 16, 32, 64, 128},
    (15, 1): {16, 32, 4, 8, 20, 40, 1, 2},
    (15, 2): {64, 128, 4, 8, 68, 136, 1, 2},
    (20, 0): {1, 2, 4, 8, 5, 10, 16, 32, 80, 160},
}
# Retained direct probes use legacy words even on selectors with no such page.
_BLIND_MASSAGE = {0x100, 0x200, 0x400, 0x800, 0x00800000, 0x01000000}


@dataclass(frozen=True)
class _Alarm:
    hour: int = 0
    minute: int = 0
    week: int = 0
    mode: int = 0

    @classmethod
    def p1(cls, fields: bytes) -> _Alarm:
        return cls(*fields)

    def p1_fields(self) -> bytes:
        return bytes((self.hour, self.minute, self.week, self.mode))

    def p3_fields(self) -> bytes:
        return bytes((0, self.week, self.mode, self.hour, self.minute, 0, bool(self.week)))


@dataclass
class _Receiver:
    product: int
    selector: int
    side: int
    writer: str
    notification: str
    readable: frozenset[str]
    subscribed: bool = False
    movement: tuple[int, int] | None = None
    driver_stop: bool = False
    light: tuple[int, int] = (2, 40)
    light_on: bool = True
    strengths: list[int] = field(default_factory=lambda: [6, 4])
    wave: int = 3
    timer: int = 2
    sonic: bool = False
    privacy: bool = False
    volume: int = 4
    muted: bool = False
    alarms: list[_Alarm] = field(default_factory=lambda: [_Alarm(), _Alarm()])

    @property
    def wire(self) -> int:
        return 1 if self.selector == 4 else 2 if self.selector == 9 else 3

    @property
    def soundwave(self) -> bool:
        return self.product in (12, 13)

    @property
    def split(self) -> bool:
        return self.product in (10, 15)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.movement is not None or self.driver_stop:
                raise ValueError("Symphony motion crossed a command boundary without full STOP")
        elif action == "subscribe" and uuid == self.notification:
            self.subscribed = True
        elif action == "read" and uuid in self.readable:
            return _READS[uuid]
        elif action == "write" and uuid == self.writer and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError(f"unexpected Symphony {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        reply = None
        if self.driver_stop and data != bytes.fromhex("aa0000010200"):
            raise ValueError("Symphony driver STOP must be followed by command STOP")
        match data:
            case b"\x01\xb4\x01":
                return  # Diagnostic query has no evidence-backed reply for these routes.
            case b"\x00\xb0" if self.wire == 3:
                reply = self._legacy_massage()
            case b"\x00\xc0" if self.wire == 3:
                reply = self._alarm_reply()
            case b"\xe1\x80\x03\x9b" if self.wire == 1 and not self.soundwave:
                reply = self._alarm_reply()
            case _ if len(data) == 9 and data[:3] == b"\xe6\xfe\x16":
                if sum(data) & 255 != 255:
                    raise ValueError("invalid Symphony P1 checksum")
                word, side = int.from_bytes(data[3:7], "little"), data[7]
                if not word and not side and self.wire == 1 and self.movement is None:
                    reply = self._legacy_massage()
                else:
                    self._word(1, word, side)
            case _ if len(data) == 7 and data[:2] == b"\x05\x02":
                self._word(3, int.from_bytes(data[2:6], "big"), data[6])
            case _ if self._calendar(data):
                return
            case _ if data[:3] == _ALARM_P1 and self.wire == 1 and not self.soundwave:
                self._store_p1_alarm(data)
            case _ if len(data) == 9 and data[:2] == b"\x07\x05" and self.wire == 3:
                week, mode, hour, minute, reserved, enabled, side = data[2:]
                if reserved or enabled not in (0, 1) or side not in (0, 1, 2) or (
                    (self.split and not side) or (not self.split and side != enabled)
                ):
                    raise ValueError("invalid Symphony P3 alarm flags")
                self.alarms[max(0, side - 1)] = _Alarm(hour, minute, week if enabled else 0, mode)
            case _:
                reply = self._soundwave(data)
        if reply is not None:
            notify(self.notification, reply)

    def _calendar(self, data: bytes) -> bool:
        # E-CALENDAR. A SoundWave alarm page uses the P2 clock even on selector 4.
        if self.wire == 1 and len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            if sum(data) & 255 != 255:
                raise ValueError("invalid Symphony P1 clock checksum")
            date, time = data[4:6], data[6:9]
        elif self.wire == 3 and len(data) == 9 and data[:2] == b"\x07\x04":
            date, time = data[3:5], data[6:9]
            if not 1 <= data[5] <= 7:
                raise ValueError("invalid Symphony P3 weekday")
        elif self.soundwave and len(data) == 13 and data[:6] == b"\xaa\0\0\x03\x01\x07":
            date, time = bytes((data[7] - 1, data[8])), data[10:13]
            if not 1 <= data[9] <= 7:
                raise ValueError("invalid Symphony P2 weekday")
        else:
            return False
        month, day = date
        hour, minute, second = time
        if month > 11 or not 1 <= day <= 31 or hour > 23 or minute > 59 or second > 59:
            raise ValueError("invalid Symphony clock fields")
        return True

    def _word(self, wire: int, word: int, side: int) -> None:
        if wire == 1 and not side and word in _BLIND_MASSAGE and (self.wire != 1 or self.soundwave):
            return  # Unsupported legacy compatibility probe, with no inferred receiver effect.
        expected_side = self.side if self.split else 0
        if wire != self.wire or side != expected_side:
            # The split models still use a generic, unsided light builder.
            if wire == self.wire and not side and word == 0x20000:
                self.light_on = not self.light_on
                return
            if self.product == 15 and wire == 1 and not side and word in _BLIND_MASSAGE:
                self._legacy_setting(word)
                return
            raise ValueError(f"wrong Symphony legacy driver or side: {wire}/{side}")
        if not word:
            self._release(wire, side)
        elif (
            word in _MOTOR_MASKS.get((self.product, side), ())
            or not self.soundwave and word in _PRESETS
            or self.product == 20 and word in _HILO_PRESETS_AND_SAVES
        ):
            self.movement = (wire, side)
        elif word == 0x20000:
            self.light_on = not self.light_on
        elif word in _BLIND_MASSAGE | {0xC00, 0x80000, 0x01800000, 0x02000000, 0x04000000, 0x10000000}:
            self._legacy_setting(word)
        else:
            raise ValueError(f"unknown Symphony legacy command {word:#x}")

    def _release(self, wire: int, side: int) -> None:
        if self.movement is not None and self.movement != (wire, side):
            raise ValueError("Symphony STOP used the wrong motion driver or side")
        self.movement = None

    def _legacy_setting(self, word: int) -> None:
        if word == 0x100:
            self.strengths[:] = [6, 4]
            self.timer = self.timer or 1
        elif word == 0x02000000:
            self.strengths[:] = [0, 0]
            self.timer = 0
        elif word == 0x200:
            self.timer = (self.timer + 1) % 5
            # Change the compared strength fields when starting/stopping.
            if not self.timer:
                self.strengths[:] = [0, 0]
        elif word in (0x10000000, 0x04000000, 0x80000):
            self.wave = (self.wave + (1 if word == 0x10000000 else -1)) % 5
        else:
            down = word in (0x00800000, 0x01000000, 0x01800000)
            zones = (0, 1) if word in (0xC00, 0x01800000) else (int(word in (0x400, 0x01000000)),)
            for zone in zones:
                self.strengths[zone] = (self.strengths[zone] + (-2 if down else 2)) % 10

    def _legacy_massage(self) -> bytes | None:
        if self.product not in (0, 10, 15):
            return None
        head, foot = self.strengths
        if self.wire == 1:
            # LV01/LV02: split head levels occupy adjacent bytes; foot is byte 13.
            frame = bytearray(b"\xf4\xfe\x16" + bytes(19))
            frame[11:14] = bytes((head, foot, foot))
            frame[19], frame[21] = self.timer, self.wave
            return bytes(frame)
        frame = bytearray(b"\xa5\x0b" + bytes(15))
        seconds = (self.timer - 1) * 600 + 1 if self.timer else 0
        time = seconds.to_bytes(2, "big")
        frame[4:9] = time + bytes((self.wave, head // 2, foot // 2))
        if self.product == 10:
            frame[11:15] = time + bytes((self.wave, foot // 2))
        return bytes(frame)

    def _store_p1_alarm(self, data: bytes) -> None:
        if len(data) != 16 or sum(data) & 255 != 255:
            raise ValueError("invalid Symphony P1 alarm table")
        if self.split:
            self.alarms[:] = [_Alarm.p1(data[i:i + 4]) for i in (7, 11)]
        else:
            self.alarms[0] = _Alarm.p1(data[3:7])

    def _alarm_reply(self) -> bytes:
        first, second = self.alarms
        if self.soundwave:
            return _ALARM_P2 + bytes((first.week, first.mode, bool(first.week), first.hour, first.minute, 0))
        if self.product == 15:
            table = _ALARM_P1 + bytes(4) + first.p1_fields() + second.p1_fields()
            return table + bytes(((255 - sum(table)) & 255,))
        # The normal app page consumes A50C0E even with selector 4. ED8003
        # is its P1 setting frame, not an accepted readback on that page.
        return _ALARM_P3 + first.p3_fields() + (second.p3_fields() if self.split else b"")

    def _soundwave(self, data: bytes) -> bytes | None:
        if data == _CONFIRM and self.selector == 9:
            return None
        if self.soundwave:
            match data:
                case b"\x2a\0\0\x03\x81\x01\x01":
                    return self._alarm_reply()
                case b"\x2a\0\0\x04\x81\0":
                    color, brightness = self.light if self.light_on else (0, 0)
                    return bytes((42, 0, 0, 4, 129, 6, 2, color, 0, 0, 0, brightness))
                case _ if data[:7] == b"\xaa\0\0\x03\x02\x07\x01" and len(data) == 13:
                    week, mode, enabled, hour, minute, second = data[7:]
                    if second or enabled not in (0, 1):
                        raise ValueError("invalid Symphony P2 alarm flags")
                    self.alarms[0] = _Alarm(hour, minute, week if enabled else 0, mode)
                    return None
                case _ if data[:7] == b"\xaa\0\0\x04\x01\x05\x02" and len(data) == 12:
                    color, brightness = data[7], data[11]
                    if not 1 <= color <= 7 or data[8:11] != bytes(3) or not 20 <= brightness <= 80:
                        raise ValueError("invalid Symphony light settings")
                    self.light, self.light_on = (color, brightness), True
                    return None
                case _ if data in (b"\xaa\0\0\x04\x01\x05\0\0", b"\xaa\0\0\x04\x01\x05\0\x01"):
                    self.light_on = bool(data[-1])
                    return None
                case _ if data[:6] == b"\xaa\0\0\x01\x01\x04" and len(data) == 10:
                    axis, fifth, low, high = data[6:]
                    if low or high or not (
                        (self.selector == 9 and not fifth and axis in (0, 1, 2, 4, 8, 16, 32, 64, 128))
                        or (self.product == 13 and not axis and fifth in (0, 1, 2))
                    ):
                        raise ValueError("invalid Symphony P2 movement mask for this route")
                    if axis or fifth:
                        self.movement = (2, 0)
                    else:
                        self._release(2, 0)
                        self.driver_stop = True
                    return None
                case b"\xaa\0\0\x01\x02\0" if self.driver_stop:
                    self.driver_stop = False
                    return None
                case _ if len(data) == 7 and (
                    data[:6] == b"\xaa\0\0\x01\x03\x01" and data[6] in (1, 4, 5, 6, 9)
                    or data[:6] == b"\xaa\0\0\x01\x05\x01" and data[6] in (33, 36, 37, 38)
                ):
                    return None
        if self.selector == 9:
            return self._sonic_control(data)
        raise ValueError(f"unknown Symphony write {data.hex()}")

    def _sonic_control(self, data: bytes) -> bytes | None:
        match data:
            case b"\x2a\0\0\x07\x81\0":
                return bytes((42, 0, 0, 7, 129, 9, 0, 2, 1, 0, 0, self.privacy))
            case b"\x2a\0\0\x06\x81\0":
                head, foot = self.strengths
                time = (self.timer * 600).to_bytes(2, "little")
                return bytes((42, 0, 0, 6, 129, 11, 0, head, self.volume << 4 | foot,
                              self.sonic, 0, self.wave, 0 if self.muted else 16)) + time * 2
            case _ if len(data) == 7 and data[:6] == b"\xaa\0\0\x07\x02\x01" and data[6] in (0, 1):
                self.privacy = bool(data[6])
            case _ if len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x05\x02\0" and data[7] in (0, 1):
                self.sonic = bool(data[7])
            case _ if len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x0c\x02\0" and data[7] in (0, 1):
                self.strengths[:] = [6, 4] if data[7] else [0, 0]
                self.timer = 1 if data[7] else 0
            case _ if len(data) == 9 and data[:7] == b"\xaa\0\0\x06\x02\x03\0" and (
                data[7] in (1, 2) and data[8] in (4, 6, 8)
            ):
                self.strengths[data[7] - 1] = data[8]
            case _ if len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x03\x02\0" and data[7] <= 8:
                self.wave = data[7]
            case _ if len(data) == 10 and data[:8] == b"\xaa\0\0\x06\x0b\x04\0\x01":
                seconds = int.from_bytes(data[8:], "little")
                if seconds not in (600, 1200, 1800):
                    raise ValueError("invalid Symphony sonic timer")
                self.timer = seconds // 600
            case _ if len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x0d\x02\0" and data[7] <= 15:
                self.volume = data[7]
            case _ if len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x09\x02\0" and data[7] in (1, 2, 3):
                if data[7] != 1:
                    self.muted = data[7] == 2
            case _ if len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x0a\x02\0" and data[7] in (5, 6, 7):
                return None  # Speaker keys have no bed-state readback.
            case _:
                raise ValueError(f"unknown Symphony SoundWave command {data.hex()}")
        return None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ValueError":
            return None
        if not declared:
            # G1 position admission and preset callbacks. Keep the probes
            # separate from real controls so a newly declared failure stays open.
            if detail == "Choose a motor this bed offers and a duration from 0.1 to 30 seconds":
                if name in ("tilt_up", "tilt_down"):
                    return "The product page has no tilt axis."
                if self.product in (10, 15, 20) and name in ("lumbar_up", "lumbar_down"):
                    return "This split-head or HILO page has no lumbar axis."
            if detail == "This product has no requested recall/save action":
                if name == "preset_lounge":
                    return "The app has no Lounge preset."
                if self.product != 20 and name == "preset_tv":
                    return "Only the HILO page in these routes has a TV preset."
                if self.product in (0, 10, 15) and name in ("memory_program_1", "memory_program_2"):
                    return "Long presses on this page have no memory-save write."
            return None
        if (
            name == "child:reject_motion"
            and detail == "Symphony local child mode is on"
        ):
            return "The app's local child gate blocks movement before writing."
        if (
            (self.product, self.selector) == (10, 6) and name == "alarm:reject_same_time"
            and detail == "The opposite side already has an enabled alarm at that time"
        ):
            return "The split-head app rejects an enabled alarm at the opposite side's current time."
        return None


def build(route: Route) -> Recipe | None:
    """Select the last recognized GATT role independently of the control driver."""
    variant, product = route.variant, str(route.entry_data.get("product_type", "0"))
    if route.bed_type != "symphony" or (product, variant) not in {
        ("0", "3"), ("0", "4"), ("10", "6"), ("12", "9"), ("13", "4"), ("15", "4"), ("20", "7"),
    }:
        return None
    assert variant is not None
    writer = reader = None
    services = route.layout.get("services", {})
    for service, chars in services.items():
        for char in chars:
            if (service, char) in ((_UART, _TX), (_FFE5, _FFE9)):
                writer = char
            if (service, char) in ((_UART, _RX), (_FFE0, _FFE4)):
                reader = char
    if writer is None or reader is None:
        return None

    side = 2 if route.entry_data.get("symphony_side") == "right" else 1
    receiver = _Receiver(int(product), int(variant), side, writer, reader, frozenset(
        char for char in services.get(_INFO, ()) if char in _READS
    ))
    if receiver.split:
        # A distinct peer alarm makes accidental overwrites visible.
        receiver.alarms[2 - side] = _Alarm(21, 5, 0xC1, 13 if product == "15" else 1)
    extra = {
        "alarm:enable_local": steps(
            method("prepare_alarm"),
            method("set_alarm", enabled=True, hour=7, minute=30, week=0xBE, mode="memory_1"),
        ),
    }
    if product == "10":
        extra["alarm:reject_same_time"] = steps(
            method("prepare_alarm"),
            method("set_alarm", enabled=True, hour=21, minute=5, week=0xBE, mode="memory_1"),
        )
    extra.update({
        "alarm:disable_local": steps(
            method("prepare_alarm"),
            method("set_alarm", enabled=False, hour=7, minute=30, week=0, mode="memory_1"),
        ),
        "child:enable": set_value("switch", "symphony_child_mode", True),
        "child:reject_motion": method("hold_control", "head_up", 1000),
        "child:disable": set_value("switch", "symphony_child_mode", False),
        "session:unsubscribe": method("stop_notify"),
    })
    # Native named holds are renewable; the cover taps use finite pulses.
    return Recipe(receiver, extra=extra, renew=(1200, 800))
