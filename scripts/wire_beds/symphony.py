"""Symphony Sleep Sense com.okin.ist 2.8.0 and 2.8.3 receiver exchanges.

E-SESSION, E-FRAMES, E-CALENDAR, E-ALARM and G1/G2/G6 distinguish the model,
selector and sides. Status fields follow LV01–04, PV01–08 and the repaired
notification boundaries. The report excluded audio. Speaker keys and prompt
fields use the Symphony section of docs/beds/okin-soundwave.md and the
literal exchanges in tests/test_symphony.py.

Identity, mixed services, initial values, reserved bytes, reply latency,
state changes, silence and link loss are synthetic. No motor position is
inferred. Confirmation and diagnostic writes have no modeled reply.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from scripts.wire_calls import Description, method, press, set_value, steps

from . import Notify, Recipe, Route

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
# HILO has M instead of M1/M2. Its Save modifier has no Flat binding.
_HILO_PRESETS_AND_SAVES = (_PRESETS - {0x40000}) | {
    0x2000,
    0x4000,
    0x41000,
    0x42000,
    0x44000,
    0x48000,
    0x50000,
}
# G1: third/fourth axis, grouped motion, and the split P1 side overrides.
_MOTOR_MASKS = {
    (0, 0): {1, 2, 4, 8, 5, 10, 16, 32},
    (10, 1): {1, 2, 4, 8, 5, 10, 64, 128},
    (10, 2): {1, 2, 4, 8, 5, 10, 64, 128},
    (13, 0): {1, 2, 4, 8, 16, 32, 64, 128},
    (15, 1): {16, 32, 4, 8, 20, 40, 1, 2},
    (15, 2): {64, 128, 4, 8, 68, 136, 1, 2},
    (16, 0): {1, 2},
    (17, 0): {1, 2, 4, 8, 16, 32},
    (20, 0): {1, 2, 4, 8, 5, 10, 16, 32, 80, 160},
}
# The rendered selector-6 position groups (the fifth SS800 axis uses AA).
_SELECTOR6_MASKS = {
    1: {1, 2, 4, 8},
    2: {1, 2, 4, 8, 64, 128},
    3: {1, 2, 4, 8, 5, 10, 64, 128},
    4: {1, 2, 4, 8, 16, 32, 64, 128},
    5: {1, 2, 4, 8, 5, 10, 64, 128},
    6: {1, 2, 4, 8, 16, 32, 64, 128},
    8: {1, 2, 4, 8, 5, 10, 64, 128},
    9: {1, 2, 4, 8, 16, 32, 64, 128},
    11: {1, 2, 4, 8, 5, 10, 64, 128},
    12: {1, 2, 4, 8, 16, 32, 64, 128},
    14: {1, 2, 4, 8, 5, 10},
}
_PREMIER_MASSAGE = {3, 4, 8, 9}
_SELECTOR6_MASSAGE = {0, 5, 6, 10, 11, 14, 15, 17} | _PREMIER_MASSAGE
# Retained direct probes use legacy words even on selectors with no such page.
_BLIND_MASSAGE = {0x100, 0x200, 0x400, 0x800, 0x00800000, 0x01000000}
_LEGACY_MASSAGE = {0x100, 0x200, 0x02000000, 0x10000000}
_LIGHT_SETTINGS = {
    *(
        f"select:symphony_light_color={name}"
        for name in ("white", "red", "orange", "yellow", "green", "blue", "purple")
    ),
    "number:symphony_light_brightness=20",
    "number:symphony_light_brightness=80",
}
_SONIC_SETTINGS = {
    f"button:symphony_massage_{name}"
    for name in ("head_strength", "foot_strength", "wave_next", "timer")
}


@dataclass(frozen=True)
class _Alarm:
    hour: int = 0
    minute: int = 0
    week: int = 0
    mode: int = 0
    enabled: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        if self.hour > 23 or self.minute > 59:
            raise ValueError("invalid Symphony alarm time")

    def p1_fields(self) -> bytes:
        return bytes((self.hour, self.minute, self.week, self.mode))

    def p3_fields(self) -> bytes:
        return bytes((0, self.week, self.mode, self.hour, self.minute, 0, self.enabled))


@dataclass
class _Receiver:
    loss_deadline_ms: ClassVar[int] = 1000  # The hold runs out before the loss is reported.

    product: int
    selector: int
    side: int
    writer: str
    notification: str
    readable: frozenset[str]
    missing_status: bool = False
    unanswered: set[str] = field(default_factory=set)
    subscribed: bool = False
    movement: tuple[int, int] | None = None
    driver_stop: bool = False
    light: tuple[int, int] = (3, 50)
    light_on: bool = True
    strengths: list[int] = field(default_factory=lambda: [6, 6])
    wave: int = 3
    timer: int = 2
    sonic: bool = False
    privacy: bool = False
    snore_strength: int = 0
    volume: int = 4
    speaker_volume: int = 12
    muted: bool = False
    alarms: list[_Alarm] = field(default_factory=lambda: [_Alarm(), _Alarm()])

    @property
    def wire(self) -> int:
        return 1 if self.selector == 4 else 2 if self.selector in (8, 9) else 3

    @property
    def soundwave(self) -> bool:
        return self.product in (12, 13)

    @property
    def split(self) -> bool:
        return self.product in (10, 15)

    @property
    def rtg(self) -> bool:
        return self.product in (16, 17)

    @property
    def position_wire(self) -> int:
        return 1 if self.product == 15 else self.wire

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.movement = None
            self.driver_stop = False
        elif action == "before":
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
            case b"\x00\xb0" if self.wire in (2, 3):
                reply = self._legacy_massage()
            case b"\x00\xc0" if self.wire == 3 or self.product == 20 or self.rtg:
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
            case b"\x04\x0b\x02\x01\x01" if self.wire == 3:
                return  # Legacy head-lift demonstration.
            case _ if self._calendar(data):
                return
            case _ if data[:3] == _ALARM_P1 and self.position_wire == 1 and not self.soundwave:
                self._store_p1_alarm(data)
            case _ if (
                len(data) == 9 and data[:2] == b"\x07\x05"
                and (self.wire == 3 or self.product == 20 or self.rtg)
            ):
                week, mode, hour, minute, reserved, enabled, side = data[2:]
                if (
                    reserved
                    or enabled not in (0, 1)
                    or side != (self.side if self.split else enabled)
                    or not enabled
                    and any((week, mode, hour, minute))
                ):
                    raise ValueError("invalid Symphony P3 alarm flags")
                if self.selector == 5:
                    hour, minute = ((value >> 4) * 10 + (value & 15) for value in (hour, minute))
                self.alarms[max(0, side - 1)] = _Alarm(
                    hour, minute, week, mode, enabled=bool(enabled)
                )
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
            if self.selector == 5:
                month, day, hour, minute, second = (
                    (value >> 4) * 10 + (value & 15) for value in (*date, *time)
                )
                date, time = (month - 1, day), (hour, minute, second)
            if data[5] not in (range(7) if self.selector == 5 else range(1, 8)):
                raise ValueError("invalid Symphony P3 weekday")
        elif (
            (self.soundwave or self.wire == 2)
            and len(data) == 13 and data[:6] == b"\xaa\0\0\x03\x01\x07"
        ):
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
        if wire == 1 and not side and word in _BLIND_MASSAGE:
            # The split P1 foot helper is genuinely unsided. Generic HA probes
            # on other drivers do not imply extra buttons or a state change.
            if self.product == 15 and word == 0x400 or self.product == 0 and self.wire == 1:
                self._legacy_setting(word)
            return
        if not side and word == 0x20000 and (
            self.product in (0, 10, 15) and wire == self.wire
            or self.product == 17 and wire == (1 if self.wire == 1 else 3)
            or self.selector == 6 and wire == 3 and self.product not in (2, 12, 13, 16, 20)
        ):
            self.light_on = not self.light_on
            return
        if self.rtg and not side and wire == self.wire and word in (
            {0x08000000} if self.product == 16 else _PRESETS
        ):
            return  # One-shot preset, no release key on these pages.
        if self.product == 17 and not side and wire == (1 if self.wire == 1 else 3) and word in (
            _LEGACY_MASSAGE | {0x400, 0x800}
        ):
            self._legacy_setting(word)
            return
        if self.product == 20 and self.wire == 2 and wire == 3 and side == 0 and word in (
            0x2000, 0x4000, 0x41000, 0x42000, 0x44000, 0x48000, 0x50000,
        ):
            # Reading, TV and the Save modifier use fixed P3 builders.
            self.movement = (2, 0)
            return
        expected_side = self.side if self.split else 0
        if self.selector == 6 and self.product == 10 and wire == 3 and not word and not side:
            return  # The massage release is generic, unlike the movement release.
        if wire != self.position_wire or side != expected_side:
            raise ValueError(f"wrong Symphony legacy driver or side: {wire}/{side}")
        if not word:
            self._release(wire, side)
        elif self.movement:
            raise ValueError("new Symphony press before STOP")
        elif (
            word in _MOTOR_MASKS.get((self.product, side), ())
            or self.selector == 6 and word in _SELECTOR6_MASKS.get(self.product, ())
            or self.product in (0, 10, 15)
            and word in _PRESETS
            or self.selector == 6 and self.product in _SELECTOR6_MASKS and not self.soundwave
            and word in ({0x08000000, 0x1000} if self.product == 1 else _PRESETS)
            or self.product == 20
            and word in _HILO_PRESETS_AND_SAVES
        ):
            self.movement = (wire, side)
        elif (
            self.product in (0, 10, 15)
            and word in _LEGACY_MASSAGE
            or self.product == 0
            and word == 0xC00
            or self.split
            and word == (0x400 if self.product == 10 and side == 2 else 0x800)
            or self.selector == 6 and self.product in _SELECTOR6_MASSAGE and word in (
                _LEGACY_MASSAGE | {0xC00, 0x01800000, 0x80000, 0x400, 0x800}
            )
        ):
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
        elif word in (0x10000000, 0x80000):
            self.wave = (self.wave + (1 if word == 0x10000000 else -1)) % 5
        else:
            down = word in (0x00800000, 0x01000000, 0x01800000)
            # Split P3 uses the foot-strength key for the right head.
            foot = self.product != 10 and word in (0x400, 0x01000000)
            zones = (0, 1) if word in (0xC00, 0x01800000) else (int(foot),)
            for zone in zones:
                self.strengths[zone] = (self.strengths[zone] + (-2 if down else 2)) % 10

    def _legacy_massage(self) -> bytes | None:
        if self.product not in (0, 10, 15, 17) and not (
            self.selector == 6 and self.product in _SELECTOR6_MASSAGE
        ):
            return None
        head, foot = self.strengths
        if self.wire == 1:
            # LV01/LV02: split head levels occupy adjacent bytes; foot is byte 13.
            frame = bytearray(b"\xf4\xfe\x16" + bytes(19))
            frame[11:13] = bytes((head, foot))
            if self.product == 15:
                frame[11:14] = bytes((head, 5, foot) if self.side == 1 else (3, head, foot))
            frame[19], frame[21] = self.timer, self.wave
            return bytes(frame)
        frame = bytearray(b"\xa5\x0b" + bytes(15))
        seconds = max(1, (self.timer - 1) * 600) if self.timer else 0
        time = seconds.to_bytes(2, "big")
        if self.selector == 6 and self.product in (10, 15, 17):
            # Selector 6 carries a separate duration, wave and head level per side.
            frame[4:8] = bytes.fromhex("02580303")
            frame[11:15] = bytes.fromhex("02580302")
            start = 4 if self.side == 1 else 11
            frame[start : start + 4] = time + bytes((self.wave, head // 2))
        else:
            frame[4:9] = time + bytes((self.wave, head // 2, foot // 2))
        return bytes(frame)

    def _store_p1_alarm(self, data: bytes) -> None:
        if len(data) != 16 or sum(data) & 255 != 255:
            raise ValueError("invalid Symphony P1 alarm table")
        if self.split:
            table = [_Alarm(*data[i : i + 4]) for i in (7, 11)]
            peer = 2 - self.side
            if any(data[3:7]) or table[peer] != self.alarms[peer]:
                raise ValueError("Symphony alarm changed the other side")
            self.alarms[:] = table
        else:
            if any(data[7:15]):
                raise ValueError("unexpected split fields in Symphony alarm")
            # Only P1 has no separate enable field for the ordinary page's P3 readback.
            self.alarms[0] = _Alarm(*data[3:7], enabled=bool(data[5]))

    def _alarm_reply(self) -> bytes:
        first, second = self.alarms
        if self.soundwave:
            return _ALARM_P2 + bytes(
                (first.week, first.mode, first.enabled, first.hour, first.minute, 0)
            )
        if self.product == 15:
            table = _ALARM_P1 + bytes(4) + first.p1_fields() + second.p1_fields()
            return table + bytes(((255 - sum(table)) & 255,))
        # The normal app page consumes A50C0E even with selector 4. ED8003
        # is its P1 setting frame, not an accepted readback on that page.
        return _ALARM_P3 + first.p3_fields() + (second.p3_fields() if self.split else b"")

    def _soundwave(self, data: bytes) -> bytes | None:
        if data == _CONFIRM and self.wire == 2:
            return None
        if self.product == 17 and self.wire == 2 and data in (
            bytes.fromhex("aa000002010140"), bytes.fromhex("aa000002010141")
        ):
            return None
        if self.rtg and self.wire == 2:
            if data[:6] == b"\xaa\0\0\x01\x01\x04" and len(data) == 10 and not any(data[7:]):
                if data[6] == 0:
                    self._release(2, 0)
                    self.driver_stop = True
                elif data[6] in _MOTOR_MASKS[(self.product, 0)] and self.movement is None:
                    self.movement = (2, 0)
                else:
                    raise ValueError("invalid Rooms To Go movement")
                return None
            if data == b"\xaa\0\0\x01\x02\0" and self.driver_stop:
                self.driver_stop = False
                return None
            if data[:6] == b"\xaa\0\0\x01\x03\x01" and len(data) == 7 and data[6] in (
                (9,) if self.product == 16 else (1, 4, 5, 6, 9)
            ):
                return None
        if self.soundwave or self.product == 20 and self.wire == 2:
            match data:
                case b"\x2a\0\0\x03\x81\x01\x01":
                    return self._alarm_reply()
                case b"\x2a\0\0\x04\x81\0":
                    if self.missing_status:
                        self.unanswered.add("light")
                        return None
                    color, brightness = self.light if self.light_on else (0, 0)
                    return bytes((42, 0, 0, 4, 129, 6, 2, color, 0, 0, 0, brightness))
                case _ if data[:7] == b"\xaa\0\0\x03\x02\x07\x01" and len(data) == 13:
                    week, mode, enabled, hour, minute, second = data[7:]
                    if (
                        second
                        or enabled not in (0, 1)
                        or enabled
                        and not 1 <= mode <= 9
                        or not enabled
                        and any((week, mode, hour, minute))
                    ):
                        raise ValueError("invalid Symphony P2 alarm flags")
                    self.alarms[0] = _Alarm(hour, minute, week, mode, enabled=bool(enabled))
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
                    masks = (
                        _MOTOR_MASKS[(20, 0)] | {0}
                        if self.product == 20 else {0, 1, 2, 4, 8, 16, 32, 64, 128}
                    )
                    motor = self.wire == 2 and not fifth and axis in masks
                    lift = self.product == 13 and not axis and fifth in (0, 1, 2)
                    if low or high or not (motor or lift):
                        raise ValueError("invalid Symphony P2 movement mask for this route")
                    if axis or fifth:
                        if self.movement:
                            raise ValueError("new Symphony press before STOP")
                        self.movement = (2, 0)
                    else:
                        self._release(2, 0)
                        self.driver_stop = True
                    return None
                case b"\xaa\0\0\x01\x02\0" if self.driver_stop:
                    self.driver_stop = False
                    return None
                case _ if len(data) == 7 and (
                    data[:6] == b"\xaa\0\0\x01\x03\x01"
                    and data[6] in (1, 4, 5, 6, 9)
                    or data[:6] == b"\xaa\0\0\x01\x05\x01"
                    and data[6] in (33, 36, 37, 38)
                ):
                    return None
        if self.wire == 2:
            return self._sonic_control(data)
        raise ValueError(f"unknown Symphony write {data.hex()}")

    def _sonic_control(self, data: bytes) -> bytes | None:
        match data:
            case b"\x2a\0\0\x07\x81\0":
                fields = bytes(
                    (bool(self.snore_strength), 2, self.snore_strength, 0, 0, self.privacy)
                )
                return bytes.fromhex("2a0000078109") + fields + bytes(4)
            case _ if len(data) == 14 and data[:6] == b"\xaa\0\0\x07\x01\x08":
                enabled, mode, strength, axis = data[6:10]
                if (
                    mode != 2
                    or any(data[10:])
                    or not (
                        enabled == strength == axis == 0
                        or enabled == 1
                        and strength in (1, 2, 3)
                        and axis in (1, 6 if self.product == 13 else 2)
                    )
                ):
                    raise ValueError("invalid Symphony automatic anti-snore fields")
                self.snore_strength = strength
            case b"\x2a\0\0\x06\x81\0":
                if self.missing_status:
                    self.unanswered.add("sonic")
                    return None
                head, foot = self.strengths
                time = (self.timer * 600).to_bytes(2, "little")
                prompt = 0 if self.muted else 16
                fields = bytes((self.speaker_volume << 4 | head, self.volume << 4 | foot, self.sonic, 0, self.wave, prompt))
                return bytes.fromhex("2a000006810b00") + fields + time * 2
            case _ if (
                self.selector == 9
                and len(data) == 7
                and data[:6] == b"\xaa\0\0\x07\x02\x01"
                and data[6] in (0, 1)
            ):
                self.privacy = bool(data[6])
            case _ if (
                len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x05\x02\0" and data[7] in (0, 1)
            ):
                self.sonic = bool(data[7])
            case _ if (
                len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x0c\x02\0" and data[7] in (0, 1)
            ):
                self.strengths[:] = [6, 4] if data[7] else [0, 0]
                self.timer = 1 if data[7] else 0
            case _ if (
                len(data) == 9
                and data[:7] == b"\xaa\0\0\x06\x02\x03\0"
                and (data[7] in (1, 2) and data[8] in (4, 6, 8))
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
            case _ if len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x04\x02\0" and data[7] <= 15:
                self.speaker_volume = data[7]
            case _ if (
                len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x09\x02\0" and data[7] in (1, 2, 3)
            ):
                if data[7] != 1:
                    self.muted = data[7] == 2
            case _ if (
                len(data) == 8 and data[:7] == b"\xaa\0\0\x06\x0a\x02\0" and data[7] in (5, 6, 7)
            ):
                return None  # Speaker keys have no bed-state readback.
            case _:
                raise ValueError(f"unknown Symphony SoundWave command {data.hex()}")
        return None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and (name, error) == ("fault:link_loss", "BedNotConnectedError"):
            return "The link dropped during the hold, so its release could not go out."
        if declared and (self.product, self.selector) == (12, 9):
            if (
                "sonic" in self.unanswered
                and (name == "number:symphony_prompt_volume=15" or name.startswith("button:symphony_prompt_"))
                and error == "timeout"
                and not detail
            ):
                return "The silent sonic query leaves the prompt mute state unknown"
            if error == "ValueError":
                if (
                    "sonic" in self.unanswered
                    and name in _SONIC_SETTINGS
                    and detail == "No fresh sonic massage response"
                ):
                    return "The silent sonic query gives no starting value to cycle"
                if (
                    "light" in self.unanswered
                    and name in _LIGHT_SETTINGS
                    and detail
                    == "No fresh light state; explicitly provide both color and brightness"
                ):
                    return "The silent light query leaves the other setting unknown"
        if declared and self.soundwave and error == "ServiceValidationError":
            if name == "switch:symphony_light=off" and detail == "The bed has not reported that its light is on.":
                return "Turning off requires a report that the light is on."
            if name == "alarm:disable_local" and detail == "The bed has not reported an enabled alarm.":
                return "Closing an alarm requires a report that the alarm is enabled."
            if name in _LIGHT_SETTINGS and detail == "This receiver cannot report the light settings. Provide both color and brightness.":
                return "This receiver cannot supply the companion setting for a single-field update."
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
        if name == "child:reject_motion" and detail == "Symphony local child mode is on":
            return "The app's local child gate blocks movement before writing."
        if (
            (self.product, self.selector) == (10, 6)
            and self.alarms[2 - self.side] == _Alarm(21, 5, 0xC1, 1, enabled=True)
            and name == "alarm:reject_same_time"
            and detail == "The opposite side already has an enabled alarm at that time"
        ):
            return (
                "The split-head app rejects an enabled alarm at the opposite side's current time."
            )
        return None


def build(route: Route) -> Recipe | None:
    """Select the last recognized GATT role independently of the control driver."""
    variant, product = route.variant, str(route.entry_data.get("product_type", "0"))
    if route.bed_type != "symphony" or variant is None:
        return None
    rtg = product in ("16", "17")
    selector6_catalog = variant == "6" and int(product) in (
        set(_SELECTOR6_MASKS) | {0, 10, 13, 15, 16, 17}
    )
    soundwave = product in ("12", "13") and variant in ("8", "9")
    if not rtg and not selector6_catalog and not soundwave and (product, variant) not in {
        ("0", "3"),
        ("0", "4"),
        ("10", "6"),
        ("13", "4"),
        ("13", "8"),
        ("15", "4"),
        ("15", "6"),
        ("20", "6"),
        ("20", "7"),
        ("20", "8"),
        ("20", "9"),
    }:
        return None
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
    receiver = _Receiver(
        int(product),
        int(variant),
        side,
        writer,
        reader,
        frozenset(char for char in services.get(_INFO, ()) if char in _READS),
        missing_status=bool(route.receiver_options.get("missing_status")),
    )
    if receiver.split:
        # A distinct peer alarm makes accidental overwrites visible.
        receiver.alarms[2 - side] = (
            _Alarm(21, 5, 0xC1, 13) if product == "15" else _Alarm(21, 5, 0xC1, 1, enabled=True)
        )
    # Synthetic starting levels chosen to exercise LV01/02/04, including
    # the distinct split head and shared foot offsets.
    if product == "15":
        receiver.strengths = [3 if side == 1 else 5, 7]
    elif product == "10":
        receiver.strengths = [6 if side == 1 else 4, 0]
    elif product == "0":
        receiver.strengths = [3, 5] if variant == "4" else [4, 8]
    # Use the explicit 07:30 and encoded week from AL01, AL04, AL05 and AV01.
    mode = "flat" if rtg or product in ("1", "20") else "massage" if product == "10" and side == 2 else "memory_1"
    extra: dict[str, Description] = {
        "alarm:enable_local": steps(
            method("prepare_alarm"),
            method("set_alarm", enabled=True, hour=7, minute=30, week=0x3E, mode=mode),
        ),
    }
    if product == "10":
        extra["alarm:reject_same_time"] = steps(
            method("prepare_alarm"),
            method("set_alarm", enabled=True, hour=21, minute=5, week=0x3E, mode=mode),
        )
    extra.update(
        {
            "alarm:disable_local": steps(
                method("prepare_alarm", enabling=False),
                method("set_alarm", enabled=False, hour=7, minute=30, week=0, mode=mode),
            ),
            "child:enable": set_value("switch", "symphony_child_mode", True),
            "child:reject_motion": method("hold_control", "head_up", 1000),
            "child:stop": method("stop_all"),
            "child:disable": set_value("switch", "symphony_child_mode", False),
            "child:restored": method("hold_control", "head_up", 1000),
        }
    )
    if receiver.wire == 2 and not rtg:
        axis = "elevation" if product == "13" else "head"
        extra["snore:enable"] = method(
            "configure_snore", enabled=True, axis=axis, strength=1 if product == "13" else 3
        )
        extra["snore:disable"] = method("configure_snore", enabled=False, axis=axis, strength=1)
    if receiver.wire == 2:
        extra["speaker:volume"] = {
            "entity": "media_player", "key": "symphony_speaker", "action": "set_volume", "value": 9,
        }
    if receiver.missing_status or receiver.soundwave and receiver.wire != 2:
        extra["light:explicit"] = method("set_light", color=7, brightness=80)
    elif receiver.soundwave and receiver.wire == 2:
        # Exercise a cold restart and the next timer step after the off switch.
        extra["massage:restart"] = steps(
            press("symphony_massage_head_strength"),
            press("symphony_massage_timer"),
            press("symphony_massage_timer"),
        )
    loss = bool(route.receiver_options.get("link_loss"))
    if loss:
        extra["fault:link_loss"] = method("hold_control", "elevation_up", 1000)
        extra["motion:reconnected"] = method("hold_control", "elevation_down", 1000)
    if receiver.wire != 2 and product not in ("12", "13"):
        extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if product == "20" and receiver.wire == 2:
        for preset in ("reading", "tv"):
            extra[f"stop_after_{preset}"] = steps(method("recall", preset), method("stop_all"))
    if route.sid == "symphony:0:3":
        extra["stop_after_demo"] = steps(
            method("configure_snore", enabled=False, axis="head", strength=1, demo=True),
            method("stop_all"),
        )
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        receiver, extra=extra, renew=(1200, 800), loss_after_ms=155 if loss else None,
        omit_undeclared_prefixes=("",) if rtg or selector6_catalog and product not in ("10", "15") else (),
    )
