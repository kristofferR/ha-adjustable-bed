"""DAUPHIN SMART CONTROL 0.0.1 (14), report com.okin.dauphin-0.0.1-2026-12-01.

The report is PARTIAL only for legacy history and unlabelled status fields.
Both write routes are complete: the P1 and P2 command tables, the FJORA
product gates, 200 ms refresh, the two STOP attempts, the P2 MFP query
before the clock at 300 ms and the RX parser layouts. Replies use the
report's synthetic RX vectors as initial state and change only through
writes. Synthetic: MFP paging, the P1 step cycles, the reported encoding of a
commanded massage level or timer and the reply latency. The
P2 head level 4 and foot level 0 share 0x53, so that byte changes neither.
The E09 setupAlarm table transposes two pairs. In its archived trace
the page sends [hour, minute, ff, mode, soft] at 0x3206cc-0x320724.
Both drivers dispatch that list in registers 2,3,7,6,5 (0x414e04 and
0x415a18), then emit 7,6,2,3,5 at 0x415278 and 0x417474. The last
field comes from a switch at 0x320290. It is a flag, not minutes.
"""

from __future__ import annotations

import datetime

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002" + _NUS
RX = "6e400003" + _NUS

# Mask bits shared by both routes (P2 packs the same values in 24 bits).
MOTION = {"m1up": 1, "m1down": 2, "m2up": 4, "m2down": 8, "m1m2up": 5, "m1m2down": 10,
          "m3up": 16, "m3down": 32, "m4up": 64, "m4down": 128, "m3m4up": 80, "m3m4down": 160}
P1_M5 = {"m5up": 1 << 30, "m5down": 1 << 31}
P2_M5 = {"m5up": 256, "m5down": 512}
P1_KEYS = {"flat": 27, "zero": 12, "tv": 14, "antisnore": 15, "m1m5": 16, "m2m6": 18,
           "timeUp": 9, "waveUp": 28, "strengHeadUp": 11, "strengFootUp": 10, "lightTurnOnOff": 17}
P2_RECALL = {9: "flat", 1: "zero", 3: "tv", 4: "antisnore", 5: "m1m5", 6: "m2m6"}

# FJORA product gates from the report's model table.
_PRODUCTS = {
    "fjora": ({"m1up", "m1down", "m2up", "m2down"}, {"tv", "flat", "antisnore", "zero"}, False),
    "confort": ({"m1up", "m1down", "m2up", "m2down", "m3up", "m3down"},
                {"m1m5", "flat", "m2m6", "tv", "zero", "antisnore"}, True),
    "signature": ({"m1up", "m1down", "m2up", "m2down", "m3up", "m3down", "m4up", "m4down"},
                  {"m1m5", "m2m6", "tv", "flat", "zero", "antisnore"}, True),
    "duo": (set(MOTION) | set(P1_M5), {"flat", "m1m5", "zero", "m2m6", "tv", "antisnore"}, False),
}


def _date(year: int, month: int, day: int, weekday: int, hour: int, minute: int, second: int) -> None:
    """Dart weekday is Monday=1. A wrong field fails the date or the weekday."""
    if datetime.date(year, month, day).isoweekday() != weekday or hour > 23 or minute > 59 or second > 59:
        raise ValueError("inconsistent clock")


class Dauphin:
    def __init__(self, route: str, product: str) -> None:
        self.p2 = route == "p2"
        self.axes, self.presets, self.accessories = _PRODUCTS[product]
        self.subscribed_ms: int | None = None
        self.clock_pending = False
        self.held: tuple[bytes, int] | None = None
        self.active: str | None = None
        self.log: list[tuple[int, str]] = []
        self.saved: set[str] = set()
        # P2-light-normal, P2-alarm-open / P1-alarm-open; massage starts off.
        self.light = [0, 0, 0x28, 0x10, 0x20, 0xFF]  # mode, power, four channels
        self.alarm = {"week": 0xFF, "mode": 5, "open": 1, "hour": 7, "minute": 45, "soft": 1}
        self.massage = {"head": 0, "foot": 0, "mode": 0, "timer": 0}
        self.mfp_page = 0

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action == "subscribe":
            if uuid != RX:
                raise ValueError("DAUPHIN subscribes to the UART RX characteristic")
            self.subscribed_ms, self.clock_pending, self.mfp_page = now_ms, True, 0
        if action == "disconnect":
            self.subscribed_ms, self.held, self.active = None, None, None
        if action != "write":
            return b""
        if uuid != TX or self.subscribed_ms is None:
            raise ValueError("DAUPHIN writes go to TX after the RX subscription")
        name = self._p2(data, notify, now_ms) if self.p2 else self._p1(data, notify, now_ms)
        self.log.append((now_ms, name))
        return b""

    def _start_clock(self, now_ms: int) -> None:
        if self.clock_pending:
            assert self.subscribed_ms is not None
            if now_ms - self.subscribed_ms < 300:
                raise ValueError("clock sent before the 300 ms connection delay")
            self.clock_pending = False

    def _motion(self, key: str, data: bytes, now_ms: int) -> str:
        if key not in self.axes and key not in self.presets:
            raise ValueError(f"{key} is not offered on this product")
        if self.held is not None and self.held[0] == data and now_ms - self.held[1] < 200:
            raise ValueError("held command refreshed faster than 200 ms")
        self.held, self.active = (data, now_ms), key
        return key

    def _stop(self) -> str:
        self.held = self.active = None
        return "stop"

    def _p1(self, data: bytes, notify: Notify, now_ms: int) -> str:
        if data == b"\x00\xb0":
            notify(RX, self._p1_status())
            return "checkState"
        if data == b"\x00\xc0":
            notify(RX, self._p1_alarm())
            return "checkAlarm"
        if data[:2] == b"\x07\x04" and len(data) == 9:
            self._start_clock(now_ms)
            _date(1900 + data[2], data[3] + 1, data[4], data[5] + 1, *data[6:9])
            return "calibrationTime"
        if data[:2] == b"\x07\x05" and len(data) == 10:
            return self._set_alarm(*data[2:6], data[6:9], data[9], closed=not any(data[2:]))
        if len(data) != 7 or data[:2] != b"\x05\x02" or data[6]:
            raise ValueError(f"unknown P1 frame {data.hex()}")
        mask = int.from_bytes(data[2:6])
        if not mask:
            return self._stop()
        keys = {**MOTION, **P1_M5, **{key: 1 << bit for key, bit in P1_KEYS.items()}}
        key = next((k for k, v in keys.items() if v == mask), None)
        if key is None:
            raise ValueError(f"unknown P1 mask {mask:x}")
        if key in {"timeUp", "waveUp", "strengHeadUp", "strengFootUp", "lightTurnOnOff"}:
            if not self.accessories:
                raise ValueError(f"{key} is not offered on this product")
            self._p1_step(key)
            return key
        return self._motion(key, data, now_ms)

    def _p1_step(self, key: str) -> None:
        state = self.massage
        if key == "timeUp":
            state["timer"] = (state["timer"] + 1) % 4
        elif key == "waveUp":
            state["mode"] = state["mode"] % 4 + 1
        elif key == "strengHeadUp":
            state["head"] = (state["head"] + 1) % 5
        elif key == "strengFootUp":
            state["foot"] = (state["foot"] + 1) % 5
        else:
            self.light[1] ^= 1

    def _p1_status(self) -> bytes:
        # Levels invert n%3 + n//3 + (n>1); a timer count of 600(k-1)+300 reads as k.
        level = (0, 1, 3, 4, 5)
        state = self.massage
        count = 600 * state["timer"] - 300 if state["timer"] else 0
        body = bytearray(19)
        body[:2] = b"\xa5\x0b"
        body[4:6] = count.to_bytes(2, "little")
        body[6], body[7], body[8] = state["mode"], level[state["head"]], level[state["foot"]]
        body[14:17] = b"\x8a\x9b\x06"  # P1-status vector; meanings unresolved
        return bytes(body)

    def _p1_alarm(self) -> bytes:
        a = self.alarm
        if not a["open"]:
            return b"\xa5\x0c" + bytes(9)
        return bytes((0xA5, 0x0C, 0, 0, a["week"], a["mode"], a["hour"], a["minute"], 0, 1, a["soft"]))

    def _set_alarm(
        self, week: int, mode: int, hour: int, minute: int, fixed: bytes, soft: int, *, closed: bool,
    ) -> str:
        if closed:
            self.alarm["open"] = 0
            return "closeAlarm"
        if (
            fixed != (b"\x00" if self.p2 else b"\x00\x01\x01")
            or week != 0xFF or mode not in (5, 6, 8) or hour > 23 or minute > 59 or soft > 1
        ):
            raise ValueError("invalid alarm setup")
        self.alarm.update(week=week, mode=mode, hour=hour, minute=minute, open=1, soft=soft)
        return "setupAlarm"

    def _p2(self, data: bytes, notify: Notify, now_ms: int) -> str:
        if data[:5] == b"\x2a\x00\x00\x05\x81":
            if data[5:6] != b"\x09" or data[7:] != bytes.fromhex("ffff00002225124b"):
                raise ValueError("bad MFP query")
            page = data[6]
            if page != self.mfp_page + 1:
                raise ValueError("MFP pages are requested in order from page 1")
            self.mfp_page = page
            # Page 1 (P2-MFP-page-advance) selects normal light mode; page 2 completes.
            reply = bytes((0x2A, 0, 0, 5, 0x81, 0x0E, page, 0 if page == 1 else 2, 0, 0, 0, 0, int(page == 1)))
            notify(RX, reply)
            return f"checkMFP:{page}"
        if not self.mfp_page:
            raise ValueError("P2 starts with MFP page 1")
        queries = {
            "2a0000078100": ("checkState", bytes.fromhex("2a0000078109330055000077")),
            "2a000003810101": ("checkAlarm", None),
            "2a000002810103": ("checkMassage", None),
            "2a0000048100": ("checkLight", None),
        }
        if (query := queries.get(data.hex())) is not None:
            name, fixed = query
            if name == "checkLight" and not self.accessories:
                raise ValueError("light query on a product without lighting")
            reply = fixed or {"checkAlarm": self._p2_alarm, "checkMassage": self._p2_massage,
                              "checkLight": lambda: bytes((0x2A, 0, 0, 4, 0x81, 6, *self.light))}[name]()
            notify(RX, reply)
            return name
        if data[:3] != b"\xaa\x00\x00" or len(data) < 5:
            raise ValueError(f"unknown P2 frame {data.hex()}")
        group, body = data[3], data[4:]
        if group == 1 and body[:2] == b"\x01\x04" and len(body) == 6 and not body[5]:
            mask = int.from_bytes(body[2:5], "little")
            if not mask:
                return self._stop()
            key = next((k for k, v in {**MOTION, **P2_M5}.items() if v == mask), None)
            if key is None or key not in self.axes:
                raise ValueError(f"P2 mask {mask:x} is not offered on this product")
            return self._motion(key, data, now_ms)
        if group == 1 and body[:2] == b"\x03\x01" and len(body) == 3 and body[2] in P2_RECALL:
            key = P2_RECALL[body[2]]
            if key not in self.presets:
                raise ValueError(f"{key} is not offered on this product")
            self.active = key
            return key
        if group == 1 and body[:2] == b"\x05\x01" and len(body) == 3 and body[2] - 0x20 in P2_RECALL:
            key = P2_RECALL[body[2] - 0x20]
            if key == "flat" or key not in self.presets:
                raise ValueError("this preset has no save callback")
            self.saved.add(key)
            return f"save_{key}"
        if group == 2 and body[:2] == b"\x01\x01" and len(body) == 3 and self.accessories:
            return self._p2_massage_step(body[2])
        if group == 3 and body[:2] == b"\x01\x08" and len(body) == 10:
            self._start_clock(now_ms)
            _date(2000 + body[2], *body[3:9])
            if not -12 <= int.from_bytes(body[9:], signed=True) <= 14:
                raise ValueError("UTC hour offset out of range")
            return "calibrationTime"
        if group == 3 and body[:3] == b"\x02\x08\x01" and len(body) == 10:
            closed = not any(body[3:])
            if not closed and body[5] != 1:
                raise ValueError("invalid alarm setup")
            week, mode, _, hour, minute = body[3:8]
            return self._set_alarm(week, mode, hour, minute, body[8:9], body[9], closed=closed)
        if group == 4 and body[:2] == b"\x01\x06" and len(body) == 8 and self.accessories:
            mode, power, channels = body[2], body[3], list(body[4:])
            if mode != self.light[0] or channels != self.light[2:] or power > 1:
                raise ValueError("light toggle must reuse the reported mode and channels")
            self.light[1] = power
            return f"light:{power}"
        raise ValueError(f"unknown P2 frame {data.hex()}")

    def _p2_massage_step(self, code: int) -> str:
        state = self.massage
        if code == 0x41:
            state["timer"] = 0
        elif 0x49 <= code <= 0x4B:
            state["timer"] = code - 0x48
        elif 0x42 <= code <= 0x45:
            state["mode"] = code - 0x41
        elif 0x4F <= code <= 0x52:
            state["head"] = code - 0x4F
        elif 0x54 <= code <= 0x57:
            state["foot"] = code - 0x53
        elif code != 0x53:
            raise ValueError(f"unknown P2 massage step {code:x}")
        return f"massage:{code:02x}"

    def _p2_massage(self) -> bytes:
        # Nibble n reads as n//3 + 1; a timer count of 600k reads as k.
        state = self.massage

        def zone(level: int) -> int:
            return state["mode"] << 4 | (0, 1, 3, 6, 9)[level]

        count = (600 * state["timer"]).to_bytes(2, "little")
        return bytes((0x2A, 0, 0, 2, 0x81, 1, 3, zone(state["head"]), *count, zone(state["foot"]), *count))

    def _p2_alarm(self) -> bytes:
        a = self.alarm
        return bytes((0x2A, 0, 0, 3, 0x81, 1, 1, a["week"], a["mode"], a["open"], a["hour"], a["minute"], a["soft"]))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.p2 or declared or error != "ServiceValidationError":
            return None
        if name in {"memory_program_1", "memory_program_2"} and detail.endswith(
            "does not support memory programming."
        ):
            return "P1 has no save frame; only P2 offers save callbacks"
        if name in {"lights_on", "lights_off"} and detail.endswith("does not support light power."):
            return "P1 only toggles the light and has no light query"
        return None


def build(route: Route) -> Recipe | None:
    product = route.entry_data.get("product_type")
    if not isinstance(product, str) or product not in _PRODUCTS or route.variant not in {"p1", "p2"}:
        return None
    bed = Dauphin(route.variant, product)
    modes = ["memory_1", "memory_2", "off"]
    if bed.accessories:
        modes.insert(0, "massage")
    extra = {}
    for mode in modes:
        request = {
            "enabled": mode != "off", "hour": 6, "minute": 45, "weekdays": list(range(7)),
            "wake_action": "none" if mode == "off" else mode, "reference_time": "local_start",
            "confirm_custom_position": mode.startswith("memory_"), "record_identity": None,
        }
        extra[f"probe:alarm_{mode}"] = method("configure_alarm", {"alarm": request})
    return Recipe(bed, extra=extra)
