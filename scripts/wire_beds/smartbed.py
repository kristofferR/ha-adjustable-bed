"""SmartBed 2.4.2 (28), com.okin.bedding.smartbedwifi, E-P1–E-P5 and E-V-*.

The frozen report includes the AUDIT1-M01 correction for the P5 arrows, with
its scoped recheck pending. E-SESSION, E-HOLD, the builders and profile parsers
give the endpoints, keys, release timing and status fields. GATT properties,
initial state, key effects, timer tiers, padding, reply latency, radio loss
and missing notifications are synthetic. No position feedback is established.

Alarm replies exercise the receive parsers. In particular, the five-motor
CB24 sends P4 BCD times but parses raw CB24 hours and minutes. Supplying the
outgoing kind to that parser is a synthetic test, not a hardware readback.
The separate CB24 massage-off key comes from the SmartBed guide (#185).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from scripts.wire_calls import method, press, steps, stop

from . import Notify, Recipe, Route

_UART_SUFFIX = "-b5a3-f393-e0a9-e50e24dcca9e"
_SIG_SUFFIX = "-0000-1000-8000-00805f9b34fb"
_UART = ("6e400002" + _UART_SUFFIX, "6e400003" + _UART_SUFFIX)
_STANDARD = ("00001001" + _SIG_SUFFIX, "00001002" + _SIG_SUFFIX)
_CB = ("0000ffe9" + _SIG_SUFFIX, "0000ffe4" + _SIG_SUFFIX)

_PROTOCOLS = {
    "standard": 1,
    "cb": 2,
    "dacheng": 2,
    "cb1221": 3,
    "cb24": 3,
    "cb24_ab": 3,
    "cb27": 3,
    "headboard126": 3,
    "headboard265": 3,
    "cb27new": 5,
}
_MOTION = {1, 2, 4, 5, 8, 10}
_PRESETS = {0x08000000, 0x8000, 0x2000, 0x10000, 0x1000, 0x4000, 0x40000}
_MASSAGE_STEPS = {
    0xC00: (0, 1),
    0x1800000: (0, -1),
    0x800: (2, 1),
    0x800000: (2, -1),
    0x400: (3, 1),
    0x1000000: (3, -1),
    0x10000000: (4, 1),
    0x4000000: (4, -1),
    0x200: (1, 1),
    0x100000: (1, -1),
}
_P1_STEPS = {
    0x2020: (2, 1),
    0x2021: (2, -1),
    0x2030: (3, 1),
    0x2031: (3, -1),
    0x2070: (4, 1),
    0x2071: (4, -1),
    0x2096: (0, 1),
    0x2097: (0, -1),
}
_P5_QUERY_CONFIG = bytes.fromhex("2a0000058109")
_P5_QUERY_CONFIG_TAIL = bytes.fromhex("ffff00002225124b")
_P5_QUERY_LIGHT = bytes.fromhex("2a0000048100")
_P5_QUERY_MASSAGE = bytes.fromhex("2a0000028101ff")
_P5_QUERY_ALARM = bytes.fromhex("2a000003810101")
_P5_QUERY_SONIC = bytes.fromhex("2a0000068100")
_P5_STOP = bytes.fromhex("aa0000010200")
_ALARM_QUERY_P2 = bytes.fromhex("e28003009a")
_ZERO_LEVEL = "Choose a value from 1 to 3, in steps of 1."
_UNAVAILABLE = "The bed no longer offers this option. Reload the bed, then try again."
_LIGHT_UNKNOWN = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once "
    "so the bed reports it, then try again."
)


@dataclass
class Massage:
    timer: int = 0  # Ten-minute steps.
    head: int = 0
    foot: int = 0
    wave: int = 1
    enabled: bool = False

    def set_level(self, field: int, level: int) -> None:
        match field:
            case 0:
                self.head = self.foot = level
            case 1:
                self.timer = level
            case 2:
                self.head = level
            case 3:
                self.foot = level
            case 4:
                self.wave = level
            case _:
                raise ValueError(f"unknown SmartBed massage field {field}")

    def step(self, field: int, delta: int, wave_max: int) -> None:
        levels = (max(self.head, self.foot), self.timer, self.head, self.foot, self.wave)
        self.set_level(
            field, max(int(field == 4), min(levels[field] + delta, wave_max if field == 4 else 3))
        )


@dataclass(frozen=True)
class Alarm:
    hour: int = 0
    minute: int = 0
    repeat: int = 0
    kind: int = 0
    enabled: bool = False


def _bcd(value: int) -> int:
    upper, lower = divmod(value, 16)
    if upper > 9 or lower > 9:
        raise ValueError("invalid SmartBed BCD digit")
    return 10 * upper + lower


def _status5(group: int, fields: bytes, *, marker: int = 15) -> bytes:
    # Frozen P5 profile vectors use a 20-byte response envelope. A 10-, 16-
    # or 23-byte response would also trigger the app's legacy fallback.
    return bytes((0x2A, 0, 0, group, 0x81, 0, marker)) + fields.ljust(13, b"\0")


class SmartBed:
    # The next refresh at 300 ms detects a stale session. Cleanup checks the old link 100 ms later.
    loss_deadline_ms = 400

    def __init__(
        self,
        profile: str,
        motors: int,
        *,
        rgb: bool = False,
        sonic: bool = False,
        miss_light_after_loss: bool = False,
    ) -> None:
        self.profile = profile
        self.protocol = 4 if profile == "cb24" and motors == 5 else _PROTOCOLS[profile]
        self.motors, self.rgb, self.sonic = motors, rgb, sonic
        self.motion_masks = _MOTION.copy()
        if motors >= 3:
            self.motion_masks.update((0x10, 0x20))
        if motors >= 4:
            self.motion_masks.update((0x40, 0x80))
        if motors == 5 and self.protocol in (3, 4, 5):
            self.motion_masks.update(
                (0x40000000, 0x80000000) if self.protocol == 4 else (0x100, 0x200)
            )
        self.wave_max = 2 if profile == "headboard265" else 3 if self.protocol == 2 else 4
        self.tx, self.rx = {"standard": _STANDARD, "cb": _CB}.get(profile, _UART)
        self.sides = (0xAA, 0xBB) if profile == "cb24_ab" else (0,)
        self.miss_light_after_loss = miss_light_after_loss
        self.lost_motion = False
        self.missed_light_queries = 0
        self.subscribed = False
        self.queried_base = False
        self.motion: dict[int, int] = {}
        self.preset: dict[int, int] = {}
        self.saved: set[int] = set()
        self.light = dict.fromkeys(self.sides, False)
        self.massage = {side: Massage() for side in self.sides}
        self.alarms = {side: Alarm() for side in self.sides}
        self.sonic_head = self.sonic_foot = self.sonic_mode = self.sonic_timer = 0
        self.sonic_wave = self.sonic_volume = self.music_action = 0
        self.sonic_enabled = False
        self.clock: datetime | None = None
        self.clock_ms: int | None = None
        self.last_key: tuple[int, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in {"subscribe", "unsubscribe"}:
            if uuid != self.rx:
                raise ValueError("SmartBed notification characteristic mismatch")
            self.subscribed = action == "subscribe"
        elif action == "disconnect":
            self.lost_motion = bool(self.motion)
            self.subscribed = self.queried_base = False
            self.motion.clear()
            self.clock_ms = None
            self.last_key = None
        elif action == "before":
            if self.motion:
                raise ValueError("SmartBed movement ended without STOP")
            # A P3/P4 tap can end without a release. Treat refreshes in one
            # held gesture as one key press for the synthetic toggle state.
            self.last_key = None
        elif action == "read":
            raise ValueError("SmartBed app uses notification queries")
        elif action == "write":
            if uuid != self.tx:
                raise ValueError("SmartBed writer characteristic mismatch")
            reply = self._write(data, now_ms)
            if reply is not None and self.subscribed:
                if self.profile == "cb" and reply.startswith(b"\xf4\xfe\x16"):
                    # E-V-CBBleDeviceProfile, flow_vectors.py: 20 + 3 bytes.
                    notify(self.rx, reply[:20])
                    reply = reply[20:]
                notify(self.rx, reply)
        return b""

    def _write(self, data: bytes, now_ms: int) -> bytes | None:
        p = self.protocol
        if p == 1:
            return self._standard(data)
        if p == 2:
            if sum(data) % 256 != 255:
                raise ValueError("invalid SmartBed P2 checksum")
            if data == _ALARM_QUERY_P2:
                return self._alarm_reply()
            if len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
                year, month, day, hour, minute, second = data[3:-1]
                self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
                self.clock_ms = now_ms
                return None
            if len(data) == 16 and data.startswith(b"\xed\x80\x03") and data[7:-1] == bytes(8):
                hour, minute, repeat, kind = data[3:7]
                self._program_alarm(
                    0,
                    Alarm(hour, minute, repeat, kind, bool(hour or minute or repeat or kind)),
                    now_ms,
                )
                return None
            if len(data) == 9 and data.startswith(b"\xe6\xfe\x16"):
                return self._normal(int.from_bytes(data[3:7], "little"), 0, data[7])

        if p == 5 and data[:3] in {b"\xaa\0\0", b"\x2a\0\0"}:
            return self._new(data, now_ms)
        if p in (3, 4, 5) and len(data) == 7 and data.startswith(b"\x05\x02"):
            return self._normal(int.from_bytes(data[2:6], "big"), data[6])
        if p in (3, 4):
            if data == b"\x00\xb0":
                return self._massage_reply()
            if data == b"\x00\xc0" and not self.profile.startswith("headboard"):
                return self._alarm_reply()
            if len(data) == 5 and data[:2] == b"\x03\x03":
                field, level, side = data[2:]
                if self.profile == "headboard126" or (
                    self.profile == "headboard265" and field == 1
                ):
                    raise ValueError("unexpected headboard massage control")
                if field in (1, 2, 3, 4) and 1 <= level <= (self.wave_max if field == 4 else 3):
                    for target in self._targets(side):
                        state = self.massage[target]
                        state.set_level(field, level)
                        if field == 1:
                            state.enabled = True
                    return None
            if len(data) == 9 and data.startswith(b"\x07\x04"):
                self._set_clock(data[2:], now_ms)
                return None
            if (
                len(data) == 9
                and data.startswith(b"\x07\x05")
                and data[6] == 0
                and data[7] in (0, 1)
            ):
                repeat, kind, hour, minute, _, enabled, side = data[2:]
                if p == 4:
                    hour, minute = _bcd(hour), _bcd(minute)
                self._program_alarm(side, Alarm(hour, minute, repeat, kind, bool(enabled)), now_ms)
                return None
        raise ValueError(f"unknown SmartBed P{p} command: {data.hex()}")

    def _targets(self, side: int) -> tuple[int, ...]:
        if not side:
            return self.sides
        if side not in self.sides:
            raise ValueError(f"unexpected SmartBed selector {side:02x}")
        return (side,)

    def _set_clock(self, fields: bytes, now_ms: int) -> None:
        values = tuple(map(_bcd, fields)) if self.protocol == 4 else tuple(fields)
        year, month, day, weekday, hour, minute, second = values
        clock = datetime(2000 + year, month, day, hour, minute, second)
        if weekday != clock.isoweekday() % 7:
            raise ValueError("wrong SmartBed RTC weekday")
        self.clock, self.clock_ms = clock, now_ms

    def _program_alarm(self, side: int, alarm: Alarm, now_ms: int) -> None:
        if self.profile.startswith("headboard"):
            raise ValueError("no SmartBed headboard alarm")
        if alarm.hour > 23 or alarm.minute > 59:
            raise ValueError("invalid SmartBed alarm time")
        if not alarm.enabled and alarm != Alarm():
            raise ValueError("nonzero disabled SmartBed alarm")
        if self.protocol in (3, 5) and alarm.repeat == 0x80:
            raise ValueError("SmartBed one-shot repeat must be normalized")
        if alarm.enabled:
            kinds = {2: (9, 13, 14, 15, 16, 17, 18, 20, 21), 4: (1, 2, 3)}
            if alarm.kind not in kinds.get(self.protocol, range(1, 10)):
                raise ValueError("invalid SmartBed alarm action")
        if alarm.enabled and (self.clock_ms is None or now_ms - self.clock_ms < 300):
            raise ValueError("SmartBed alarm must follow RTC by at least 300 ms")
        for target in self._targets(side):
            self.alarms[target] = alarm
        self.clock_ms = None

    def _alarm_reply(self) -> bytes:
        def segment(a: Alarm) -> bytes:
            # CB24 also parses the P4 case. Exercise raw time and the same
            # kind byte, even though its meaning differs between the tables.
            return bytes((a.repeat, a.kind, a.hour, a.minute, 0, a.enabled, 0))

        if self.profile == "cb24_ab":
            return b"\0\x0c\0\xaa" + segment(self.alarms[0xAA]) + segment(self.alarms[0xBB])
        a = self.alarms[0]
        if self.profile == "cb":
            return bytes((0xED, 0x80, 3, a.hour, a.minute, a.repeat, a.kind)) + bytes(9)
        if self.profile == "dacheng":
            # P2 writes an unaddressed raw alarm. Supply matching synthetic
            # blocks in the Dacheng parser's own type table and BCD format.
            kind = {9: 1, 13: 2, 20: 3}.get(a.kind, 0)
            block = bytes(
                (a.repeat, kind, int(str(a.hour), 16), int(str(a.minute), 16), 0, a.enabled, 0)
            )
            return b"\0\x0c\0\x01" + block * 2
        return b"\0\x0c\0\x01" + segment(a)

    def _normal(self, mask: int, side: int, extra: int = 0) -> bytes | None:
        p = self.protocol
        targets = self._targets(side)
        if p == 2 and mask in (0x200, 0x10000000) and extra in (64, 128, 192):
            state = self.massage[0]
            state.set_level(1 if mask == 0x200 else 4, extra // 64)
            if mask == 0x200:
                state.enabled = True
            return None
        if extra:
            raise ValueError(f"unknown SmartBed P2 parameter: {extra:02x}")
        if p == 2 and mask == 3:
            return self._massage_reply()
        if p == 5:
            # The P5 catalog retains legacy timer arrow frames. Their effect
            # on a P5 receiver is unknown, so only validate the writes.
            if mask in (0x200, 0x100000):
                return None
            raise ValueError(f"unknown SmartBed P5 compatibility mask: {mask:08x}")
        # 0x100/0x200 overlap with older massage commands. The P3 report's
        # product gating distinguishes these from five-motor hip movement.
        if mask in self.motion_masks:
            for target in targets:
                self.motion[target] = mask
        elif mask == 0:
            for target in targets:
                self.motion.pop(target, None)
            self.last_key = None
        elif mask in _PRESETS and (p != 2 or mask != 0x40000):
            if self.profile.startswith("headboard") and mask not in (0x08000000, 0x10000, 0x40000):
                raise ValueError("unexpected SmartBed headboard preset")
            if p == 4 and mask in (0x2000, 0x4000):
                raise ValueError("unexpected five-motor CB24 preset")
            for target in targets:
                self.preset[target] = mask
        elif mask == 0x20000 and not self.profile.startswith("headboard"):
            self._toggle_light(mask, side)
        elif mask == 0x2000000 and p in (3, 4) and self.profile != "headboard126":
            # Integration-specific massage-off probe, absent from the app.
            # Keep the write visible without assigning a receiver effect.
            return None
        elif self.profile.startswith("headboard") and mask in (0xC00, 0x1800000):
            # Neither headboard has a combined massage control.
            return None
        elif self.profile == "headboard126" or (p == 2 and mask == 0x200):
            raise ValueError(f"unsupported SmartBed {self.profile} key {mask:08x}")
        elif mask in _MASSAGE_STEPS or mask in (0x100, 0x80000, 0x200000):
            self._old_massage(mask, side, targets)
        else:
            raise ValueError(f"unknown SmartBed P{p} mask: {mask:08x}")
        return None

    def _old_massage(self, mask: int, side: int, targets: tuple[int, ...]) -> None:
        if self.last_key == (mask, side):
            return
        self.last_key = (mask, side)
        for target in targets:
            state = self.massage[target]
            if mask == 0x100:
                state.enabled = not state.enabled
            elif mask in (0x80000, 0x200000) or (mask == 0x100000 and self.protocol == 2):
                state.set_level(0, {0x80000: 1, 0x100000: 2, 0x200000: 3}[mask])
            else:
                state.step(*_MASSAGE_STEPS[mask], self.wave_max)

    def _toggle_light(self, key: int, side: int) -> None:
        if self.last_key != (key, side):
            for target in self._targets(side):
                self.light[target] = not self.light[target]
        self.last_key = (key, side)

    def _standard(self, data: bytes) -> bytes | None:
        if (
            len(data) < 7
            or data[:2] != b"\xa5\x5a"
            or data[3] != 0
            or data[4] != len(data) - 7
            or sum(data[2:]) % 256 != 255
        ):
            raise ValueError("invalid SmartBed P1 header, length or checksum")
        opcode = int.from_bytes(data[5:7], "big")
        payload = data[7:]
        state = self.massage[0]
        if opcode == 0x2050 and not payload:
            return self._massage_reply()
        if not payload:
            if opcode == 0x2000:
                self.motion.clear()
                self.last_key = None
            elif opcode in range(0x2001, 0x2001 + min(self.motors, 4) * 2) or opcode in (
                0x200B,
                0x200C,
            ):
                self.motion[0] = opcode
            elif opcode in (0x2060, 0x2061, 0x2062, 0x2063, 0x2064, 0x2066):
                self.preset[0] = opcode
            elif opcode == 0x2080:
                self._toggle_light(opcode, 0)
            elif opcode in _P1_STEPS:
                if self.last_key != (opcode, 0):
                    state.step(*_P1_STEPS[opcode], 4)
                self.last_key = (opcode, 0)
            else:
                raise ValueError(f"unknown SmartBed P1 opcode {opcode:04x}")
            return None
        if len(payload) == 1:
            value = payload[0]
            if opcode == 0x2081 and value in (0, 1):
                state.enabled = bool(value)
                return None
            if opcode == 0x2082 and value in (10, 20, 30):
                state.timer = value // 10
                return None
            fields = {0x2083: 4, 0x2084: 2, 0x2085: 3, 0x2086: 0}
            if opcode in fields and 1 <= value <= (4 if opcode == 0x2083 else 3):
                state.set_level(fields[opcode], value)
                return None
        raise ValueError(f"invalid SmartBed P1 control {data.hex()}")

    def _massage_reply(self) -> bytes | None:
        m = self.massage[self.sides[0]]
        levels = bytes((0, 1, 3, 6))
        if self.protocol == 1:
            return bytes.fromhex("a55a000000205000") + bytes(
                (m.head, m.foot, m.timer, m.wave, self.light[0], m.enabled, 0, 0)
            )
        if self.profile == "cb":
            status = bytearray(23)
            status[:3] = b"\xf4\xfe\x16"
            status[11], status[12] = levels[m.head], levels[m.foot]
            status[19], status[21] = m.timer if m.enabled else 0, m.wave
            return bytes(status)
        if self.profile == "headboard126":
            return None
        if self.protocol == 5:
            return _status5(
                2,
                bytes((m.wave << 4 | levels[m.head],))
                + (m.timer * 600).to_bytes(2, "little")
                + bytes((levels[m.foot],)),
            )

        def segment(state: Massage) -> bytes:
            # The older profile packs timer tiers as 1/3/5 and uses the
            # timer field as a power indication. Use tier one for bare on.
            timer = max(1, 2 * state.timer - 1) if state.enabled else 0
            intensity = bytes(range(4)) if self.profile == "dacheng" else levels
            return bytes((timer, 0, state.wave, intensity[state.head], intensity[state.foot], 0, 0))

        if self.profile == "cb24_ab":
            return b"\0\x0b\0\xaa" + segment(self.massage[0xAA]) + segment(self.massage[0xBB])
        if self.profile == "dacheng":
            # The parser has two side blocks; the P2 writer addresses neither side.
            return b"\0\x0b\0\x01" + segment(m) * 2
        return b"\0\x0b\0\x01" + segment(m)

    def _new(self, data: bytes, now_ms: int) -> bytes | None:
        if data == _P5_STOP:
            self.motion.clear()
            return None
        if data.startswith(_P5_QUERY_CONFIG) and data[7:] == _P5_QUERY_CONFIG_TAIL:
            page_mask = data[6]
            if page_mask == 1:
                self.queried_base = True
                return _status5(
                    5,
                    bytes((1, (1 << self.motors) - 1, 0, 0, 2, 2 if self.rgb else 1)),
                    marker=3 if self.sonic else 1,
                )
            if page_mask == 2 and self.queried_base and self.sonic:
                self.queried_base = False
                return _status5(5, b"\0\x01\x07\0", marker=0)
        if data == _P5_QUERY_LIGHT:
            # Lose the startup reply and the first toggle's refresh. The next
            # toggle can query the still-current light state and recover.
            if self.lost_motion and self.miss_light_after_loss and self.missed_light_queries < 2:
                self.missed_light_queries += 1
                return None
            return _status5(4, bytes((self.light[0],)))
        if data == _P5_QUERY_MASSAGE:
            return self._massage_reply()
        if data == _P5_QUERY_ALARM:
            a = self.alarms[0]
            return _status5(3, bytes((a.repeat, a.kind, a.enabled, a.hour, a.minute)))
        if data == _P5_QUERY_SONIC and self.sonic:
            return _status5(
                6,
                bytes(
                    (
                        self.sonic_volume << 4 | self.sonic_head,
                        self.sonic_foot,
                        self.sonic_mode,
                        0,
                        self.sonic_wave,
                        0,
                    )
                )
                + self.sonic_timer.to_bytes(2, "little"),
            )
        if len(data) == 10 and data.startswith(bytes.fromhex("2a0000010104")):
            mask = int.from_bytes(data[6:], "little")
            if mask in self.motion_masks:
                self.motion[0] = mask
                return None
        if len(data) == 7:
            if data.startswith(bytes.fromhex("2a0000010301")) and data[6] in (1, 2, 3, 4, 5, 6, 9):
                self.preset[0] = data[6]
                return None
            if data.startswith(bytes.fromhex("aa0000010501")) and 0x21 <= data[6] <= 0x26:
                self.saved.add(data[6] - 0x20)
                return None
            if data.startswith(bytes.fromhex("2a0000020101")):
                self._new_massage(data[6])
                return None
        if len(data) == 13 and data.startswith(bytes.fromhex("aa0000030107")):
            self._set_clock(data[6:], now_ms)
            return None
        if (
            len(data) == 13
            and data.startswith(bytes.fromhex("aa000003020701"))
            and data[9] in (0, 1)
            and data[-1] == 0
        ):
            self._program_alarm(
                0, Alarm(data[10], data[11], data[7], data[8], bool(data[9])), now_ms
            )
            return None
        if len(data) == 12 and data.startswith(bytes.fromhex("aa0000040105")) and data[7] in (0, 1):
            if data[6] == (2 if self.rgb else 0) and data[8:] == (
                b"\0\0\0\xff" if self.rgb else bytes(4)
            ):
                self.light[0] = bool(data[7])
                return None
        if self.sonic and data[:4] == bytes.fromhex("aa000006"):
            self._sonic_write(data[4:])
            return None
        raise ValueError(f"unknown SmartBed P5 command: {data.hex()}")

    def _new_massage(self, action: int) -> None:
        state = self.massage[0]
        if action in (0x40, 0x41):
            state.enabled = action == 0x40
        elif 0x42 <= action <= 0x45:
            state.wave = action - 0x41
        elif 0x49 <= action <= 0x4B:
            state.timer = action - 0x48
        elif 0x50 <= action <= 0x57:
            state.set_level(2 + (action >= 0x54), (action + 1) % 4)
        else:
            raise ValueError(f"unknown SmartBed P5 massage action: {action:02x}")

    def _sonic_write(self, data: bytes) -> None:
        if len(data) == 6 and data.startswith(b"\x02\x04\0\x03") and set(data[4:]) <= {0, 4, 6, 8}:
            self.sonic_head, self.sonic_foot = data[4:]
            return
        if len(data) == 8 and data.startswith(b"\x0b\x02\0\xff") and data[4:6] == data[6:]:
            seconds = int.from_bytes(data[4:6], "little")
            if seconds in (600, 1200, 1800):
                self.sonic_timer = seconds
                return
        fields = {
            3: ("sonic_wave", range(7)),
            4: ("sonic_volume", range(16)),
            5: ("sonic_mode", range(2)),
            10: ("music_action", (1, 2, 5, 6, 7)),
        }
        if data in (b"\x0c\x02\0\0", b"\x0c\x02\0\x01"):
            self.sonic_enabled = bool(data[3])
            return
        if len(data) == 4 and data[1:3] == b"\x02\0" and data[0] in fields:
            field, values = fields[data[0]]
            if data[3] in values:
                setattr(self, field, data[3])
                return
        raise ValueError(f"unknown SmartBed P5 sonic command: {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.protocol == 5 and self.miss_light_after_loss and self.lost_motion and declared:
            if (
                name == "fault:link_loss"
                and error == "HomeAssistantError"
                and detail == "The bed reconnected or its controls changed. Try the action again."
            ):
                return "The next motor refresh detects the lost link. Cleanup cannot switch links."
            if (
                name == "fault:light_unknown"
                and self.missed_light_queries == 2
                and error == "ServiceValidationError"
                and detail == _LIGHT_UNKNOWN
            ):
                return (
                    "The new link missed both light reports. A blind toggle would guess the state."
                )
        if error != "ServiceValidationError":
            return None
        p = self.protocol
        headboard = self.profile in ("headboard126", "headboard265")
        if declared and detail == _ZERO_LEVEL:
            if (p in (1, 2) and name == "massage_all_0") or (
                p in (3, 4) and not headboard and name in {"massage_head_0", "massage_foot_0"}
            ):
                return "The older absolute massage intensity setters take levels 1–3."
        if detail != _UNAVAILABLE:
            return None
        if declared:
            if p == 5 and not self.sonic and name == "sonic:volume":
                return "P5 configuration did not advertise a sonic module."
            if p == 4 and name == "alarm:lounge":
                return "P4 can wake with massage, zero gravity or memory 1 only."
            if (headboard or p == 1) and name == "alarm:query":
                return "This SmartBed layout does not offer a bed alarm."
            return None
        if p != 5 and (name == "memory_program_1" or (p in (3, 4) and name == "memory_program_2")):
            return "The old app holds the recall key to save. Only P5 has an explicit save frame."
        if headboard:
            if name in {"preset_zero_g", "preset_anti_snore", "preset_tv", "preset_lounge"}:
                return "The Headboard position page only has Flat, M1 and M2."
            if name in {"lights_toggle", "lights_on", "lights_off"}:
                return "The Headboard layouts have no light control."
        elif p != 5 and name in {"lights_on", "lights_off"}:
            return "Both light actions send the same toggle frame on this protocol."
        if self.profile == "headboard126" and name in {
            "massage_toggle",
            "massage_off",
            "massage_head_up",
            "massage_head_down",
            "massage_foot_up",
            "massage_foot_down",
        }:
            return "Only the Headboard265 layout adds a massage page."
        if p == 4 and name in {"preset_tv", "preset_lounge"}:
            return "The five-motor CB24 UI does not expose TV or lounge."
        if p == 1 and name == "sync_clock":
            return "The Standard protocol has no RTC command."
        if p == 2 and name == "massage_off":
            return "The Sino builder has one shared massage toggle, with no discrete off frame."
        if p in (1, 5) and name == "massage_toggle":
            return "This layout uses explicit massage on/off commands."
        if p == 5 and name in {"massage_intensity_up", "massage_intensity_down"}:
            return "The corrected P5 arrows set cached head, foot or wave levels individually."
        return None


def build(route: Route) -> Recipe | None:
    # The prepared automatic route retains the integration's Nordic fallback.
    profile = route.variant or route.entry_data.get("protocol_variant", "auto")
    if profile == "auto":
        profile = "cb24"
    if route.bed_type != "smartbed" or profile not in _PROTOCOLS:
        return None
    motors = route.entry_data.get("motor_count", 2)
    options = route.receiver_options
    if profile == "cb27new":
        motors = options.get("motors", 2)
    if profile.startswith("headboard") or profile == "cb1221":
        motors = 2
    bed = SmartBed(
        profile,
        motors,
        rgb=bool(options.get("rgb")),
        sonic=bool(options.get("sonic")),
        miss_light_after_loss=bool(options.get("miss_light_after_loss")),
    )
    services = route.layout.get("services", {})
    writer_service, notify_service = {
        "standard": ("00001000" + _SIG_SUFFIX, "00001000" + _SIG_SUFFIX),
        "cb": ("0000ffe5" + _SIG_SUFFIX, "0000ffe0" + _SIG_SUFFIX),
    }.get(profile, ("6e400001" + _UART_SUFFIX, "6e400001" + _UART_SUFFIX))
    if bed.tx not in services.get(writer_service, ()) or bed.rx not in services.get(
        notify_service, ()
    ):
        return None

    extra = {}
    if profile == "standard" or profile.startswith("headboard"):
        extra["alarm:query"] = method("query_alarm")
    else:
        schedules = [
            ("once", 0, 0, [], "massage"),
            ("weekdays", 6, 37, [0, 2, 4], "zero_g"),
            ("disable", 0, 0, [], "none"),
        ]
        if profile == "cb24":
            # Same request on two- and five-motor CB24, with different allowed wake actions.
            schedules.insert(0, ("lounge", 7, 15, [], "lounge"))
        for label, hour, minute, days, action in schedules:
            extra[f"alarm:{label}"] = method(
                "configure_alarm",
                {
                    "alarm": {
                        "enabled": label != "disable",
                        "hour": hour,
                        "minute": minute,
                        "weekdays": days,
                        "wake_action": action,
                        "reference_time": "local_start",
                        "record_identity": None,
                    }
                },
            )
    if profile == "cb27new":
        # AUDIT1-M01 examples: these arrows must derive their absolute value
        # from a reported level and requery after the setter.
        extra.update(
            {
                "massage:head_1_up": steps(
                    method("set_massage_intensity", "head", 1), method("massage_head_up")
                ),
                "massage:head_1_down": steps(
                    method("set_massage_intensity", "head", 1), method("massage_head_down")
                ),
                "massage:foot_0_up": steps(
                    method("set_massage_intensity", "foot", 0), method("massage_foot_up")
                ),
                "massage:foot_3_down": steps(
                    method("set_massage_intensity", "foot", 3), method("massage_foot_down")
                ),
                "massage:wave_3_up": steps(method("set_wave", 3), press("smartbed_wave_up")),
                "massage:wave_4_down": steps(method("set_wave", 4), press("smartbed_wave_down")),
            }
        )
        extra["sonic:volume"] = method("set_sonic_volume", 12)
        if bed.sonic:
            extra["sonic:tracks_and_status"] = steps(
                method("sonic_music", 5),
                method("sonic_music", 6),
                method("set_sonic_mode", "acoustic"),
            )
        if bed.miss_light_after_loss:
            extra["fault:link_loss"] = method("hold_control", "head_down", 1000)
            extra["fault:light_unknown"] = method("lights_toggle")
            extra["after_reconnect:light"] = method("lights_toggle")
            extra["after_reconnect:move"] = method("move_head_up")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "smartbed:cb24_ab":
        extra["stop_during_save"] = stop(method("save", "memory_1"), scheduled=True, after_s=1)
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "async_on_connect", "settle_notifications"),
        # The follow-up configuration write completes after the startup hook.
        startup=({"wait_ms": 10},) if bed.sonic else (),
        extra=extra,
        lease_control="headboard_left_up" if profile.startswith("headboard") else "head_up",
        renew=(1300, 700),
        loss_after_ms=150 if bed.miss_light_after_loss else None,
    )
