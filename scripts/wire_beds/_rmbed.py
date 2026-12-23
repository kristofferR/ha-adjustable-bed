"""RMBed 1.1.5 (9) and RMSmart Bed 1.0.2 (3): one synthetic control box per layout.

Built from the two clean-room reports. The box checks the press rhythm (80 ms
refresh, END 100 ms after a tap and 120 ms after a hold), moves its angles while a
motor key repeats and keeps its alarms, levels, light and mattress settings.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

_UART = tuple(f"6e40000{n}-b5a3-f393-e0a9-e50e24dcca9e" for n in (1, 2, 3))
_FFF0 = tuple(f"0000fff{n}-0000-1000-8000-00805f9b34fb" for n in (0, 2, 1))
_FEATURES = "6e02010071 6e08010178 6e0a000179 6e1a000088 5e1a000179 5e1b00017a 6e2100008f 6e22000090"
_LISTS = {
    0: f"{_FEATURES} 6e9ac000c8 6e15010185",
    1: f"{_FEATURES} 6e9a100018 6e9a300139 6e9a30023a 6e9a30033b 6e9a30043c 6e9aa000a8 6e9ab000b8"
    " 6e15010185",
    2: "6e9a100018 6e9a300139 6e9aa000a8 6e08010178 6e2008010300009a 6e2008010500009c"
    " 6e20080b020000a3 6e20080201000099",
}
_WEEKLY_LIST = "6e2008050100009c"


@dataclass(frozen=True)
class Layout:
    """Held and tapped keys of the pages this receiver opens, and what it answers."""

    held: str
    taps: str
    version: int = 0
    modes: int = 1
    answers: str = "alarm"
    alarm: int | None = 0x45  # The first choice of the alarm page.
    slot: int = 0  # Alarm slots 1-3 on a version 1 page.
    spoken: str = ""  # Keys only the page's voice phrases send.


_LAYOUTS = {
    ("rmbed", "model_uzrm"): Layout(
        "24 25 26 27 29 2a",
        "2b 2c 2d 2e 2f 30 31 34 35 45 48 58 59 5f 61 62 63 64 65 66",
        answers="alarm air",
    ),
    ("rmbed", "model_6hrm"): Layout(
        "24 25 26 27 29 2a",
        "2b 2c 2d 2e 2f 30 31 34 35 45 48 58 59 5f 61 62 63 64 65 66",
        modes=2, answers="alarm", alarm=None,
    ),
    ("rmbed", "model_2i"): Layout("24 25 26 27", "2b 2e 31", alarm=0x2E),
    ("rmbed", "model_j2rm"): Layout(
        "24 25 26 27",
        "2b 2c 2e 2f 31 3c 45 46 48 49 4a 4c 4e 58 59 5e 5f 61 63 64 65 66 69 75",
        answers="light", alarm=None,
    ),
    ("rm_smart_bed", "model_2i"): Layout("24 25 26 27", "2b 2e 31", version=2, alarm=0x2E),
    ("rm_smart_bed", "model_m6rm"): Layout(
        "24 25 26 27 29 2a", "2b 2c 2e 2f 31 34 3c 45 46 48 4c 4e 5e 66 69", answers="", alarm=None
    ),
    ("rm_smart_bed", "model_cfrm"): Layout(
        "24 25 26 27 3f 40 41 42 71 72",
        "2b 2e 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69",
        answers="alarm light snore waist test lock",
    ),
    ("rm_smart_bed", "model_7irm"): Layout(
        "24 25 26 27 3f 40 41 42",
        "2b 2c 2d 2e 2f 30 31 3c 45 46 48 58 5e 5f 61 62 63 64 66 b2 b3 f4 f5",
        version=1, slot=2, alarm=0x2F, spoken="4c 4e",
    ),
    ("rm_smart_bed", "model_4i"): Layout(
        "24 25 26 27 29",
        "2b 2c 2d 2e 2f 30 31 3c 45 46 48 58 5e 5f 61 62 63 64 66 69",
        version=2, alarm=0x2E, spoken="4c 4e",
    ),
    ("rm_smart_bed", "model_e2rn"): Layout(
        "24 25 26 27",
        "2b 2e 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69 c4 d2 d3 d4 d5 d6 d7 d8",
        answers="weekly music",
    ),
    ("rm_smart_bed", "model_uyrm"): Layout(
        "24 25 26 27 29 2a", "2b 2e 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69",
        answers="aroma", alarm=None,
    ),
    # Picked by its name: a drawing of A5RN without a saved number.
    ("rm_smart_bed", "auto"): Layout(
        "24 25 26 27 3f 40 41 42 71 72",
        "2b 2e 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69 75 d4 d5 d6 d8",
        answers="light", alarm=None,
    ),
}


def _sum(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


def _hex(body: str) -> bytes:
    return _sum(bytes.fromhex(body))


class RMBed:
    def __init__(self, layout: Layout, tx: str, rx: str, *, late_version: bool = False) -> None:
        self.layout, self.tx, self.rx = layout, tx, rx
        self.late = late_version
        self.held, self.taps = bytes.fromhex(layout.held), bytes.fromhex(layout.taps + layout.spoken)
        self.answers = set(layout.answers.split())
        self.queue: list[str] | None = None
        self.listed: list[int] = []
        self.key: tuple[int, int] | None = None
        self.last = 0
        self.due: tuple[int, ...] = ()
        # Version 1 motors 0, 1 and 3; version 2 motors 1 and 2.
        self.angles = {0: 12, 1: 4, 3: 7} if layout.version == 1 else {1: 12, 2: 4}
        self.levels = {1: 1, 2: 2}
        self.row = bytes.fromhex("0201060f4500")
        self.asked = False
        self.usb = 0
        self.locked = 0
        self.air = dict.fromkeys(range(10), 0) | {0: 1, 1: 2, 8: 1}

    # ---------------------------------------------------------------- startup

    def _startup(self, frame: str, notify: Notify) -> None:
        assert self.queue is not None
        if not self.queue or self.queue[0] != frame:
            raise ValueError(f"expected {self.queue[:1]} at startup, got {frame}")
        self.queue.pop(0)
        version = self.layout.version
        if frame == "6e9a000008":
            if version and not self.late:
                notify(self.rx, bytes((0x6E, 0x90, 0, version, 0xFF)))
            self._list(0 if self.late else version)
            return
        if self.late and frame == "6e1a000088" and self.listed == [0]:
            notify(self.rx, bytes((0x6E, 0x90, 0, version, 0xFF)))
        if not self.queue and self.late and self.listed == [0]:
            self._list(version)
        self._answer(frame, notify)

    def _list(self, version: int) -> None:
        assert self.queue is not None
        self.listed.append(version)
        self.queue += _LISTS[version].split()

    def _answer(self, frame: str, notify: Notify) -> None:
        replies = {
            "alarm": ("6e08010178", "6e0901" + ("01" if self.layout.slot else "00")),
            "light": ("6e0a000179", "6e0e0003"),
            "aroma": ("6e1a000088", "6e1a0001"),
            "snore": ("6e2100008f", "6e210001"),
            "test": ("6e9ac000c8", "6e90c101"),
            # Powered: left heat 2 h, pressure 2, 20 minutes and a daily left alarm at 07:30.
            "waist": (
                "5e1b00017a",
                "5e1b" "0001" "0100" "020103000400" "050206000700" "080209000a00" "0b020103071e",
            ),
            "air": ("5e1a000179", "5e1a" + self._air_state()),
        }
        for feature, (query, reply) in replies.items():
            if feature in self.answers and frame == query:
                notify(self.rx, _hex(reply))
        if "music" in self.answers and frame == "6e15010185":
            self._music(notify)
        if self.layout.version == 1:
            if frame.startswith("6e9a30") and (motor := int(frame[6:8]) - 1) in self.angles:
                self._angle(motor, notify)
            elif frame == "6e9aa000a8":
                self._levels(notify)
        elif self.layout.version == 2:
            if frame == "6e2008010300009a":
                notify(self.rx, _sum(bytes((0x6E, 0x20, 13, 1, 3, 2, 1, 0, self.angles[1], 2, 0, self.angles[2]))))
            elif frame == "6e2008010500009c":
                notify(self.rx, _hex("6e201101050201000000" + "20" + "0200000019"))
            elif frame == "6e20080201000099":
                notify(self.rx, _sum(bytes((0x6E, 0x20, 11, 2, 1, 2, 1, self.levels[1], 2, self.levels[2]))))

    # ----------------------------------------------------------------- pushes

    def _angle(self, motor: int, notify: Notify) -> None:
        if self.layout.version == 1:
            notify(self.rx, _sum(bytes((0x6E, 0x90, 0x30 | motor << 2, self.angles[motor]))))
        else:
            notify(self.rx, _sum(bytes((0x6E, 0x20, 10, 1, 3, 2, motor, 0, self.angles[motor]))))

    def _levels(self, notify: Notify) -> None:
        notify(self.rx, _sum(bytes((0x6E, 0x90, 0xA0, self.levels[2] << 3 | self.levels[1]))))

    def _music(self, notify: Notify) -> None:
        notify(self.rx, _sum(bytes((0x6E, 0x90, 0xB0 | self.usb, 0))))

    def _air_state(self) -> str:
        state = "".join(f"{key:02x}{value:02x}" for key, value in sorted(self.air.items()))
        return f"{state}0b0102071e"  # A daily alarm at 07:30.

    # ------------------------------------------------------------------- keys

    def _press(self, mode: int, code: int, now: int, notify: Notify) -> None:
        if mode >= self.layout.modes and not (code == 0x6E and mode == 0):
            raise ValueError(f"mode {mode} is not on this layout")
        if code == 0x6E:
            if self.key is not None:
                wait = 120 if self.key[1] in self.held else 100
                if mode != self.key[0] or now - self.last < wait:
                    raise ValueError("END in another mode or too early")
                self._travel(notify, final=True)
            self.key = None
            return
        if code == 0x84 and "lock" in self.answers and self.key is None:
            self.locked ^= 1
            notify(self.rx, _sum(bytes((0x6E, 0x23, self.locked ^ 1, 0x84))))
            return
        if code not in self.held and code not in self.taps:
            raise ValueError(f"key {code:02x} is not on this layout")
        if self.key is not None:
            if self.key != (mode, code) or code not in self.held or now - self.last not in (80, 87):
                raise ValueError(f"{now - self.last} ms after another press")
            self._travel(notify)
        self.key, self.last = (mode, code), now
        if code == 0xC4:
            self.usb ^= 1
            self._music(notify)

    def _travel(self, notify: Notify, *, final: bool = False) -> None:
        assert self.key is not None
        code = self.key[1]
        first = 0 if self.layout.version == 1 else 1
        axes = {0x24: first, 0x26: first + 1, 0x41: 3}
        up = next((key for key in axes if code in (key, key + 1)), None)
        if not self.layout.version or up is None:
            return
        motor = axes[up]
        if motor in self.angles:
            self.angles[motor] = max(0, min(25, self.angles[motor] + (1 if code == up else -1)))
            if final:
                self._angle(motor, notify)

    # ---------------------------------------------------------------- records

    def _weekly(self, data: bytes, notify: Notify) -> None:
        body = data[3:-1]
        if data.hex() == _WEEKLY_LIST:
            if self.asked and self.row:
                notify(self.rx, _hex("6e200d050102" + self.row.hex()))
            self.asked = True
        elif body[:3] == b"\x08\x02\x01" and len(data) == 12:
            self.due = (8, 3)
        elif body[:3] == b"\x08\x03\x01" and len(data) == 13 and self.due == (8, 3):
            self.due = ()
        elif body[:3] == b"\x05\x01\x01" and len(data) == 13 and body[3:5] == self.row[:2]:
            self.row = body[3:]
        elif body[:3] == b"\x05\x02\x01" and len(data) == 8 and body[3:4] == self.row[:1]:
            self.row = b""
        else:
            raise ValueError(f"unknown weekly record {data.hex()}")

    def _extended(self, data: bytes, notify: Notify) -> None:
        body = data[3:-1]
        if data.hex() == "6e2008010300009a":
            self._answer(data.hex(), notify)
        elif body[:3] == b"\x01\x03\x01" and len(data) == 10 and body[3] in self.angles and body[4] == 0:
            self.angles[body[3]] = body[5]
            self._angle(body[3], notify)
        elif body[:3] == b"\x02\x01\x01" and len(data) == 9 and body[3] in (1, 2) and body[4] <= 7:
            self.levels[body[3]] = body[4]
            notify(self.rx, _sum(bytes((0x6E, 0x20, 9, 2, 1, 2, body[3], body[4]))))
        else:
            raise ValueError(f"unknown version 2 record {data.hex()}")

    def _mattress(self, data: bytes, notify: Notify) -> None:
        if data[1] == 3 and "waist" in self.answers:
            limits = dict.fromkeys(range(2, 11), 3)
            if data[2] == 1 and data[3] not in (0, 1, 2, 4, 5, 9):
                raise ValueError(f"no button starts waist mode {data[3]}")
            limits[1] = 9
            if len(data) == 11 and data[2] == 0x0B and data[3] in (1, 2) and data[4] in (1, 2, 3):
                notify(self.rx, _sum(data[:8]))
            elif len(data) == 5 and (data[3] <= limits.get(data[2], -1) or data[2] == 0x0B and data[3] in (16, 17, 18)):
                notify(self.rx, data)
            else:
                raise ValueError(f"unknown waist frame {data.hex()}")
        elif data[1] in (1, 2) and "air" in self.answers:
            limits = {1: 3, 2: 3, 3: 4, 4: 3, 5: 5, 6: 2, 7: 3, 9: 3}
            if len(data) == 10 and data[2] == 0x0B and data[3] in (1, 2) and data[4] in (1, 2, 3):
                notify(self.rx, _sum(data[:7]))
            elif len(data) == 5 and (data[3] <= limits.get(data[2], -1) or data[2:4] == b"\x0b\x10"):
                notify(self.rx, data)
            else:
                raise ValueError(f"unknown air frame {data.hex()}")
        else:
            raise ValueError(f"no mattress for {data.hex()}")

    def _feature(self, data: bytes, notify: Notify) -> None:
        kind, a, b = data[1:4]
        if self.due and kind != self.due[0]:
            raise ValueError("unfinished exchange")
        slot = self.layout.slot
        if kind == 5 and b == slot and "alarm" in self.answers and self.layout.alarm:
            self.due = (6,)
        elif kind == 6 and self.due == (6,) and (a, b) in ((0, 0), (1, self.layout.alarm)):
            self.due = ()
            notify(self.rx, _sum(bytes((0x6E, 7, slot or 1, 1 if b else 2))))
        elif kind == 0x13 and self.layout.version and a < 24 and b < 60:
            self.due = (0x14,)
        elif kind == 0x14 and self.due == (0x14,) and a < 60 and b == 0xFF:
            self.due = ()
        elif kind == 0x13 and "snore" in self.answers and a == 0 and b in (0, 0x45, 0x46):
            notify(self.rx, _hex("6e070101" if b else "6e070102"))
        elif kind == 0x0B and "light" in self.answers and ((a, b) == (255, 255) or a << 8 | b <= 900):
            pass
        elif kind in (0x1B, 0x1C, 0x1D) and "aroma" in self.answers and a and not b:
            self.due = (kind + 1,) if kind < 0x1D else ()
        elif kind == 0x88 and a == 0xC2 and b in (16, 32) and "test" in self.answers:
            notify(self.rx, _sum(bytes((0x6E, 0x90, 0xC2, b))))
            if b == 16:
                notify(self.rx, _hex("6e90c311"))
                notify(self.rx, _hex("6e90c323"))
        elif kind == 0x88 and self.layout.version == 1 and a in (0x14, 0x18, 0x1C) and not b:
            notify(self.rx, _sum(bytes((0x6E, 0x90, a, 0))))
        elif kind == 0x88 and self.layout.version == 1 and a == 0xA0:
            self.levels = {1: b & 7, 2: b >> 3}
            self._levels(notify)
        elif kind == 0x88 and self.layout.version == 1 and a & 0xF3 == 0x30 and a >> 2 & 3 in self.angles:
            self.angles[a >> 2 & 3] = b
            self._angle(a >> 2 & 3, notify)
        elif kind == 0x9A and self.layout.version == 1 and data.hex() in _LISTS[1]:
            self._answer(data.hex(), notify)
        else:
            raise ValueError(f"unexpected write {data.hex()}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.queue, self.listed, self.key, self.due, self.asked = None, [], None, (), False
        elif action == "subscribe" and uuid == self.rx and self.queue is None:
            self.queue = ["6e9a000008"]
        elif action == "before":
            if self.queue != [] or self.key is not None or self.due:
                raise ValueError("incomplete exchange")
        elif action != "write" or uuid != self.tx or self.queue is None:
            raise ValueError(f"unexpected {action} on {uuid}")
        elif data[:3] == b"\x6e\x0c\xff" and len(data) == 10 and "light" in self.answers:
            if _sum(data[:4]) != data[:5] or _sum(data[5:9]) != data[5:] or data[6] != 0x0D:
                raise ValueError("bad colour frames")
        elif _sum(data[:-1]) != data:
            raise ValueError(f"bad checksum {data.hex()}")
        elif self.queue:
            self._startup(data.hex(), notify)
        elif data[0] == 0x5E:
            self._mattress(data, notify)
        elif data[0] != 0x6E:
            raise ValueError(f"unexpected header {data.hex()}")
        elif data[1] == 1 and len(data) == 5:
            self._press(data[2], data[3], now_ms, notify)
        elif data[1] == 0x20 and data[2] == len(data):
            if data[3] in (5, 8) and "weekly" in self.answers:
                self._weekly(data, notify)
            else:
                self._extended(data, notify)
        elif len(data) == 5:
            self._feature(data, notify)
        else:
            raise ValueError(f"unexpected write {data.hex()}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "sync_clock"
            and not declared
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed has no clock to set."
        ):
            return "Only a weekly alarm page or a version 1 or 2 alarm page sets a clock"
        return None


def _alarm(layout: Layout, *, enabled: bool, side: str | None = None) -> dict[str, object]:
    weekly = "weekly" in layout.answers
    wake = {0x45: "zero_g", 0x2E: "memory_1"}.get(layout.alarm or 0, "none")
    return {
        "alarm": {
            "enabled": enabled,
            "hour": 7 if enabled or side else 0,
            "minute": 30 if enabled or side else 0,
            "slot": layout.slot or (2 if weekly else 1),
            "slot_provided": bool(layout.slot or weekly),
            "wake_action": wake if enabled and not side and not layout.slot else "none",
            "weekdays": [0, 6] if enabled and weekly else [],
            "reference_time": "local_start",
            "record_identity": None,
            **({"mattress_side": side, "massage_intensity": 2} if side else {}),
        }
    }


def build(route: Route) -> Recipe | None:
    named = route.variant is None  # The automatic choice, by name.
    layout = _LAYOUTS.get((route.bed_type, route.variant or "auto"))
    options = dict(route.receiver_options)
    late = options.pop("late_version", False)
    # The named receiver has the FFF0 service, whose writes need no reply.
    service, tx, rx = _FFF0 if named else _UART
    writes = ["write", *(["write-without-response"] if named else [])]
    if (
        layout is None
        or route.layout.get("services") != {service: [tx, rx]}
        or route.layout.get("properties") != {tx: writes, rx: ["notify"]}
        or options != ({"version": layout.version} if layout.version else {})
        or named and route.entry_data.get("ble_device_name") != "A5RN0001"
    ):
        return None
    bed = RMBed(layout, tx, rx, late_version=bool(late))
    extra: dict[str, dict[str, object]] = {}
    if layout.alarm:
        for enabled in (True, False):
            request = _alarm(layout, enabled=enabled)
            write = method("configure_alarm", request)
            extra["alarm:enable" if enabled else "alarm:disable"] = (
                steps(method("check_alarm", request), {**write, "bind": "alarm_record_identity"})
                if "weekly" in bed.answers
                else write
            )
    if "weekly" in bed.answers:
        extra["alarm:delete"] = method("delete_alarm", 2)
    for feature, side in (("air", "right"), ("waist", "both")):
        if feature in bed.answers:
            for enabled in (True, False):
                extra[f"mattress_alarm:{'enable' if enabled else 'disable'}"] = method(
                    "configure_alarm", _alarm(layout, enabled=enabled, side=side)
                )
    if layout.version:
        extra["angle:back"] = method("set_angle", 0 if layout.version == 1 else 1, 20)
    if "aroma" in bed.answers:
        extra["aroma"] = method("richmat_mh_aroma", 30, 10, 2)
    return Recipe(bed, extra=extra, renew=(1200, 800), lease_control="mh_24")
