"""ELECTROBED 1.6 (6), com.sn.b4u W11-1..7 and December 5 follow-up Q1-Q3.

The FFE1 service, device names, M1 initially saved, alarm disabled, light 5,
sleep byte, massage levels, immediate parser-shaped replies, and link loss
are synthetic. The app's three startup workers can overlap. HA serializes
the tied clock and lighting queries. No measured motor positions are known.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from scripts.wire_calls import method, press

from . import Notify, Recipe, Route

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FF = b"\xff" * 4
_STOP = "000000d700"
_ARROWS = {
    "0000039701": (3, 4, 11, 13),
    "000004d6c3": (3, 4, 11, 13),
    "0000065702": (3, 4, 11, 13),
    "00000796c2": (3, 4, 11, 13),
    "00000d16c5": (3, 11, 13),  # W11 height, otherwise lumbar
    "00000e56c4": (3, 11, 13),
    "05002b871e": (3,),
    "05002cc6dc": (3,),
    "0000211718": (13,),
    "0000225719": (13,),
    "000028d71e": (13,),
    "00002916de": (13,),
}
_CYCLES = {"0500e4c74a", "0500e8c74f", "0500e6468b", "0500e5068a"}
_K11_CLICKS = {"0000211718", "0000225719", "000028d71e", "00002916de"}
# Q1/Q2 in control order M1, M2, TV, zero gravity and anti-snore.
_SHORT = ("2800039f09", "3000031f0e", "1800039f06", "2000031ecb", "3800039ecc")
_LONG = ("2800091f0e", "310009cec9", "1600097ec2", "1f0009aec0", "3a0009bf0b")
_PRESETS = {
    frame: (slot, operation)
    for slot, frames in enumerate(
        (
            ("00a00a2f07", "00af0a2af7", "00a10a2e97", None),
            ("00b00be307", "00bf0be6f7", "00b10be297", None),
            ("0050052b03", "005f052ef3", "0051052a93", "0000051703"),
            ("0090097b06", "009f097ef6", "0091097a96", "0000091706"),
            ("00f00fd304", "00ff0fd6f4", "00f10fd294", "00000f9704"),
        )
    )
    for operation, frame in zip(("save", "clear", "recall", "factory"), frames, strict=True)
    if frame is not None
}
_LIGHT = (
    "00002396d9",
    "0001239749",
    "00022397b9",
    "0003239629",
    "0004239419",
    "0005239589",
    "0006239579",
    "00072394e9",
    "0008239119",
    "0009239089",
    "000a239079",
)
_MASSAGE = {
    "000010d6cc": (0, 1),
    "000011170c": (0, -1),
    "000012570d": (1, 1),
    "00001396cd": (1, -1),
    "000014d70f": (2, 1),
    "00001516cf": (2, -1),
}
_LEVELS = (
    ("0100d690", "011e5698", "011f9758", "0120d748"),
    ("0200d660", "02211678", "02225679", "022397b9"),
    ("0324d7eb", "0325162b", "0326562a", "032797ea"),
)
_TIMERS = {"00001656ce", "000017970e", "000018d70a", "00001cd6c9"}
_SYNC = ("0100090b001104", "0100090b011204")
_SLEEP_QUERY = "02000e0b001704"
_LIGHT_QUERY = "050005ff23c728"
_SYNC_QUERY = "01000a0b0f2104"


def _bcd(value: int) -> int:
    return int(f"{value:02x}")


@dataclass
class Electrobed:
    layout: int
    short: bool
    massage: bool
    saved: set[int] = field(default_factory=lambda: {0})
    selected: set[int] = field(default_factory=set)
    levels: list[int] = field(default_factory=lambda: [0, 0, 0])
    light: int = 5
    sync: bool = False
    alarm: bytes = bytes.fromhex("0100030b00")
    start: int | None = None
    query: int = 0
    motion: tuple[str, int] | None = None
    lost_while_held: bool = False
    loss_deadline_ms = 1000

    def _preset(self, frame: str, data: bytes, notify: Notify) -> None:
        slot, operation = _PRESETS[frame]
        if operation in {"save", "clear"}:
            if self.layout == 11 and slot == 4:
                raise ValueError("K9 has no long anti-snore action")
            if (operation == "clear") != (slot in self.selected):
                raise ValueError("wrong save/clear branch for selected preset")
            if operation == "save":
                self.saved.add(slot)
                self.selected.add(slot)
            else:
                self.saved.discard(slot)
                self.selected.discard(slot)
            notify(_FFE1, data)
        elif (operation == "recall") != (slot in self.selected):
            raise ValueError("wrong recall branch for selected preset")

    def _control(self, frame: str, data: bytes, now_ms: int, notify: Notify) -> None:
        if frame == _STOP:
            self.motion = None
        elif self.motion is not None:
            raise ValueError("missing ELECTROBED release")
        elif self.layout in _ARROWS.get(frame, ()):
            self.motion = (frame, now_ms)
        elif frame in _PRESETS:
            self._preset(frame, data, notify)
        elif frame in _LIGHT:
            self.light = _LIGHT.index(frame)
            notify(_FFE1, _FF + bytes((5, 0, 1, self.light)))
        elif self.massage and frame in _MASSAGE:
            zone, step = _MASSAGE[frame]
            index = max(0, min(3, self.levels[zone] + step))
            self.levels[zone] = index
            notify(_FFE1, _FF + b"\x05\x00\x00" + bytes.fromhex(_LEVELS[zone][index]))
        elif self.massage and frame in _TIMERS:
            if frame == "00001cd6c9":
                self.levels[:2] = [0, 0]
        elif not (
            frame in {"000008d6c6", "00001916ca", "00001a56cb", "00001b970b"}
            or (self.layout == 13 and frame == "00002a56df")
            or (self.layout == 3 and frame in _CYCLES)
        ):
            raise ValueError(f"unknown control {frame} for W{self.layout}")

    def _time(self, data: bytes, notify: Notify) -> None:
        if int.from_bytes(data[-2:], "little") != sum(data[:-2]):
            raise ValueError("bad ELECTROBED checksum")
        if data[4:8] == b"\x01\x00\x01\x11" and len(data) == 17:
            h, m, s, day, y, month, d = map(_bcd, data[8:15])
            if datetime(2000 + y, month, d, h, m, s).isoweekday() != day:
                raise ValueError("invalid clock weekday")
            notify(_FFE1, _FF + self.alarm)
        elif data[4:8] == b"\x01\x00\x02\x13" and len(data) == 19:
            enabled, h, m, zero, days, repeat, mode, massage, ring = data[8:17]
            if (
                enabled not in (1, 0xA1)
                or _bcd(h) > 23
                or _bcd(m) > 59
                or zero
                or days & 1
                or repeat != bool(days)
                or mode not in (1, 2, 3)
                or max(massage, ring) > 1
            ):
                raise ValueError("invalid ELECTROBED alarm")
            # Home's configured-alarm report uses 0F for enabled, not the Save flag.
            self.alarm = (
                bytes.fromhex("010004130f") + data[9:17]
                if enabled == 1
                else bytes.fromhex("0100030b00")
            )
        else:
            raise ValueError("unknown ELECTROBED time frame")

    def _startup(self, frame: str, data: bytes, now_ms: int, notify: Notify) -> None:
        queries = _SHORT if self.short else _LONG
        q = ["0300" + query for query in queries]
        schedule = (
            (300, q[0]),
            (500, _SLEEP_QUERY),
            (800, q[1]),
            (1000, None),
            (1000, _LIGHT_QUERY),
            (1300, q[2]),
            (1500, _SYNC_QUERY),
            (1800, q[3]),
            (2300, q[4]),
        )
        delay, expected = schedule[self.query]
        if (
            self.start is None
            or now_ms < self.start + delay
            or (frame != expected if expected else not frame.startswith("01000111"))
        ):
            raise ValueError("incorrect ELECTROBED bootstrap query, order or delay")
        self.query += 1
        if frame in q:
            slot = q.index(frame)
            if slot in self.saved:
                prefix = "030600" if self.short else "031200"
                code = (10, 11, 5, 9, 15)[slot] + (0 if self.short else 0xA0)
                # K2's alternate parser selects both M2 and TV on AB, ignores A5.
                if self.layout == 3 and code == 0xAB:
                    self.selected.update((1, 2))
                elif self.layout != 3 or code != 0xA5:
                    self.selected.add(slot)
                notify(_FFE1, _FF + bytes.fromhex(prefix) + bytes([code]))
        elif frame == _SLEEP_QUERY:
            notify(_FFE1, _FF + bytes.fromhex("02000e0b1e"))
        elif frame == _SYNC_QUERY:
            notify(_FFE1, _FF + bytes.fromhex("01000a0b") + bytes([int(self.sync)]))
        elif frame == _LIGHT_QUERY:
            notify(_FFE1, _FF + bytes((5, 0, 1, self.light)))
        else:
            self._time(data, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_while_held = self.motion is not None
            self.start = self.motion = None
            self.selected.clear()
            self.query = 0
        elif action == "before":
            if self.query != 9:
                raise ValueError("incomplete ELECTROBED startup")
            if self.motion is not None:
                frame, at = self.motion
                if self.layout != 13 or frame not in _K11_CLICKS or at != now_ms:
                    raise ValueError("ELECTROBED arrow ended without D7 00 release")
                self.motion = None
        elif uuid != _FFE1:
            raise ValueError("ELECTROBED requires FFE1")
        elif action == "subscribe" and self.start is None:
            self.start = now_ms
        elif action == "write" and data.startswith(_FF):
            frame = data[4:].hex()
            if self.query < 9:
                self._startup(frame, data, now_ms, notify)
            elif frame.startswith("0500"):
                self._control(frame[4:], data, now_ms, notify)
            elif frame in _SYNC:
                self.sync = frame == _SYNC[1]
                notify(_FFE1, data)
            else:
                self._time(data, notify)
        else:
            raise ValueError("unexpected ELECTROBED GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError":
            axis, _, action = name.partition("_")
            if (
                axis in {"head", "feet"}
                and action in {"up", "down", "stop"}
                and (detail == f"Contract Test Bed does not support {axis} movement.")
            ):
                return "The app has back and leg arrows, with no separate head or feet controls."
            if (
                not self.massage
                and name
                in {"massage_head_up", "massage_head_down", "massage_foot_up", "massage_foot_down"}
                and detail == "This ELECTROBED layout does not offer that setting."
            ):
                return "A QMS2 title hides the Massage tab."
        if (
            declared
            and name == "fault:link_loss"
            and not self.short
            and self.lost_while_held
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The simulated link dropped during the press, before the release deadline."
        if (
            declared
            and name == "memory_program_1:unconfirmed"
            and (error, detail)
            == ("ServiceValidationError", "Confirm this action before sending it.")
        ):
            return "Memory programming requires explicit confirmation."
        return None


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    flags = set(props.get(_FFE1, props.get("*", ("notify", "write-without-response"))))
    if (
        route.bed_type != "electrobed"
        or route.variant not in (None, "auto")
        or sum(chars.count(_FFE1) for chars in route.layout.get("services", {}).values()) != 1
        or "notify" not in flags
        or not flags.intersection({"write", "write-without-response"})
    ):
        return None
    title = route.entry_data.get("ble_device_name", "S3-4")
    if "QMS-NQ" in title or "QMS3" in title:
        layout = 3
    elif "QMS-MQ" in title:
        layout = 4
    elif "S3-4" in title:
        layout = 11
    elif "S5-Y" in title:
        layout = 13
    else:
        return None
    short = layout == 11 or (
        layout != 13 and any(marker in title for marker in ("QMS-MQ", "QMS2", "S3-2", "QMS3"))
    )
    massage = "QMS2" not in title.upper()
    extra = {
        "lights_off:before_on": method("lights_off"),
        "lights_on:from_off": method("lights_on"),
        "memory_program_1:unconfirmed": method("program_memory", 1),
        "memory_recall_2:cleared": method("preset_memory", 2),
        "memory_save_2": press("program_memory_2"),
        "memory_recall_2:saved": method("preset_memory", 2),
        "alarm:enable": method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "hour": 6,
                    "minute": 42,
                    "weekdays": [0, 2],
                    "wake_action": "zero_g",
                    "massage": True,
                    "sound": "alarm",
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        ),
        "alarm:readback": method("sync_clock"),
    }
    if massage:
        extra["massage_timer_cancel"] = method("set_massage_timer", 0)
    for preset in ("tv", "zero_g", "anti_snore"):
        if preset == "anti_snore" and layout == 11:
            continue
        extra[f"preset_{preset}:saved"] = method(f"preset_{preset}")
        extra[f"preset_{preset}:clear"] = press(f"electrobed_program_{preset}")
    observe = {
        "alarm:readback": ("alarm", "sleep_timer"),
        "memory_recall_2:cleared": ("selected_presets",),
        "memory_recall_2:saved": ("selected_presets",),
    }
    if not short:
        extra.update(
            {
                "fault:link_loss": method("move_back_up"),
                "after_reconnect:tv": method("preset_tv"),
                "after_reconnect:back_up": method("move_back_up"),
            }
        )
        observe["after_reconnect:tv"] = ("selected_presets", "alarm")
    # Probe the empty slot before a real save echo makes recall possible.
    return Recipe(
        Electrobed(layout, short, massage),
        first_command="memory_recall_2",
        timed_lease=True,
        renew=(1200, 800),
        extra=extra,
        observe_after=observe,
        loss_after_ms=300,
    )
