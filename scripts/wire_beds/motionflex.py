"""com.richmat.motionflex 1.0.2 (10200), E07–E29 and December 3/5 corrections.

The Series picker and retained AW Motion selectors have separate command gates.
The AW picker is unreachable in the shipped Motion flavor. The main report still
traces those catalog controls, so the legacy cases exercise the retained HA routes.

Capability replies and acknowledgments use source literals. Extended fields
follow the corrected parser, including the repeat alarm list/readback layout.
The receiver's installed GATT order, capabilities, initial alarm, physics,
report cadence and peripheral state are synthetic. There is no established
Series position entity, hardware trace, or alarm list terminator.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import ClassVar, Final

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_NORDIC = "-b5a3-f393-e0a9-e50e24dcca9e"
_W5 = "-3c17-d293-8e48-14fe2e4da212"
_ROLES: Final = {
    "0000fee9" + _SIG: "d44bc439-abfd-45a2-b575-925416129600",
    "0000fee9-0000-1000-8000-00805f9b34bb": "d44bc439-abfd-45a2-b575-925416129622",
    "0000ffe0" + _SIG: "0000ffe2" + _SIG,
    "0000fff0" + _SIG: "0000fff2" + _SIG,
    "0000e0ff" + _W5: "00000002" + _W5,
    "6e400001" + _NORDIC: "6e400002" + _NORDIC,
}
_BOOT: Final = ("6e02010071", "6e08010178", "6e0a000179", "6e15010185")
_CLOCK_CAP = bytes.fromhex("6e09010078")
_LIGHT_CAP = bytes.fromhex("6e0e00037f")
_MUSIC_CAP = bytes.fromhex("6e16010186")
_ALARMS = bytes.fromhex("6e2008050100009c")
_STOP = 0x6E
_MASSAGE = {0x48, 0x4C, 0x4E, 0x5E, 0x5F, 0x61, 0x63}
_LEGACY = {"sn300", "sn500", "hc800"}
_TRAVEL: Final = {
    0x24: ((0, 1),),
    0x25: ((0, -1),),
    0x26: ((1, 1),),
    0x27: ((1, -1),),
    0x29: ((0, 1), (1, 1)),
    0x2A: ((0, -1), (1, -1)),
    0x3F: ((2, 1),),
    0x40: ((2, -1),),
    0x41: ((3, 1),),
    0x42: ((3, -1),),
}
_RECALL_SAVE: Final = {
    0x45: 0x66,
    0x46: 0x69,
    0x58: 0x64,
    0x59: 0x65,
    0x2E: 0x2B,
    0x2F: 0x2C,
}


def _checked(data: bytes) -> bytes:
    return data + bytes((sum(data) % 256,))


def _report(category: int, sub: int, payload: bytes) -> bytes:
    return _checked(bytes((0x6E, 0x20, len(payload) + 7, category, sub, 2)) + payload)


@dataclass
class _Bed:
    loss_deadline_ms: ClassVar[int] = 200

    model: str
    tx: str | None
    rx: str | None
    nordic: bool
    link_loss: bool
    malformed: bool
    startup: int = 0
    subscribed: bool = False
    ready: bool = False
    light_reported: bool = False
    alarm_reported: bool = False
    lost_while_moving: bool = False
    held: int | None = None
    last_ms: int = 0
    sample_ms: int = 0
    positions: list[int] = field(default_factory=lambda: [4500, 1800, 2200, 1000])
    presets: dict[int, list[int]] = field(default_factory=dict)
    massage: list[int] = field(default_factory=lambda: [0, 0])
    massage_mode: int = 0
    white_led: bool = False
    awaiting_calendar: bool = False
    clock_set: bool = False
    countdown_low: int | None = None
    repeat: dict[int, bytes] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.legacy = self.model in _LEGACY
        self.rgb = self.legacy or self.model == "series_3"
        self.motors = {0x24, 0x25, 0x26, 0x27}
        if self.model in {"series_1", "series_2", "sn300"}:
            self.motors.update((0x29, 0x2A))
        else:
            self.motors.update((0x3F, 0x40))
            if self.model != "hc800":
                self.motors.update((0x41, 0x42))
        self.memory = {0x45, 0x46}
        if self.model != "sn500":
            self.memory.add(0x2E)
        if self.model in {"series_1", "sn300"}:
            self.memory.add(0x58)
        if self.model == "series_1":
            self.memory.add(0x59)
        elif self.model == "series_2":
            self.memory.add(0x2F)
        if self.model == "series_3":
            self.repeat[3] = bytes.fromhex("0300071e8101")  # Dec 5 Q2 list example.

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        elapsed = now_ms - self.last_ms
        self.last_ms = now_ms
        if self.held in _TRAVEL:
            for axis, direction in _TRAVEL[self.held]:
                self.positions[axis] = max(0, min(9000, self.positions[axis] + direction * elapsed))
        if action == "before":
            if self.held is not None or self.countdown_low is not None or self.awaiting_calendar:
                raise ValueError("MotionFlex command left a release, clock or alarm frame pending")
        elif action == "subscribe" and uuid == self.rx and self.tx is not None:
            self.subscribed = True
            self.startup = 0
            self.awaiting_calendar = self.clock_set = False
            self.ready = self.light_reported = self.alarm_reported = False
        elif action == "disconnect":
            self.lost_while_moving = self.held in _TRAVEL
            self.subscribed = self.ready = False
            self.held = None
            self.countdown_low = None
        elif action == "write" and uuid == self.tx and self.subscribed and self.rx is not None:
            if reply := self._write(data):
                notify(self.rx, reply)
                if reply == _MUSIC_CAP:
                    # Dec 5 common status, H=b. Retain the original synthetic
                    # idle sample separately from discovery of the music page.
                    notify(self.rx, bytes.fromhex("6e90b000ae"))
        else:
            raise ValueError(f"unexpected MotionFlex GATT {action} on {uuid}")
        return b""

    def _write(self, data: bytes) -> bytes:
        if not self.ready:
            return self._bootstrap(data)
        if self.held is not None:
            return self._simple(data)
        if self.awaiting_calendar:
            self._clock(data)
            return b""
        if self.countdown_low is not None and not data.startswith(b"\x6e\x06"):
            raise ValueError("MotionFlex countdown missing high frame")
        if data == _ALARMS and self.model == "series_3" and self.alarm_reported:
            return b"".join(_report(5, 1, row) for row in self.repeat.values())
        if data[1:2] == b"\x20" and data[3] == 5 and self.model == "series_3" and self.alarm_reported:
            self._repeat_alarm(data)
        elif data[:2] == b"\x6e\x20":
            self._clock(data)
        elif (
            len(data) == 5
            and data[:2] in (b"\x6e\x05", b"\x6e\x06")
            and self.legacy
            and self.alarm_reported
        ):
            return self._single_alarm(data)
        elif self.rgb and self.light_reported and len(data) == 10:
            if data[:3] != b"\x6e\x0c\xff" or data[5:7] != b"\x6e\x0d":
                raise ValueError("invalid MotionFlex RGB frame")
            self._valid(data[:5])
            self._valid(data[5:])
            return _report(4, 1, bytes((0, data[3], data[7], data[8])))
        elif self.rgb and self.light_reported and len(data) == 5 and data[:2] == b"\x6e\x0b":
            self._valid(data)
            seconds = int.from_bytes(data[2:4], "big")
            if seconds != 65535 and seconds not in range(60, 901, 60):
                raise ValueError("invalid MotionFlex light timer")
            if seconds != 65535:
                return _report(4, 2, bytes((0, *divmod(seconds, 60))))
        else:
            return self._simple(data)
        return b""

    @staticmethod
    def _valid(data: bytes) -> None:
        if data != _checked(data[:-1]):
            raise ValueError("invalid MotionFlex checksum")

    def _bootstrap(self, data: bytes) -> bytes:
        # The Nordic route uses the same byte for three different menu probes.
        if self.startup == 1 and self.rgb and not self.clock_set:
            self._clock(data)
            return b""
        expected = (
            bytes((int(self.startup != 0),)) if self.nordic else bytes.fromhex(_BOOT[self.startup])
        )
        if data != expected:
            raise ValueError(f"unexpected MotionFlex menu probe {data.hex()} at {self.startup}")
        step = self.startup
        self.startup += 1
        self.ready = self.startup == (3 if self.legacy else 4)
        if step == 1:
            self.alarm_reported = not self.malformed
            return _CLOCK_CAP if self.alarm_reported else bytes.fromhex("6e09010079")
        if step == 2:
            self.light_reported = not self.malformed
            return _LIGHT_CAP if self.light_reported else _LIGHT_CAP + b"\0"
        if step == 3 and self.model == "series_3" and not self.malformed:
            # Keep the two original speaker probes reachable via the source capability literal.
            return _MUSIC_CAP
        return b""

    def _clock(self, data: bytes) -> None:
        if not self.rgb or not self.startup or len(data) not in (12, 13) or data[2] != len(data):
            raise ValueError("unexpected MotionFlex clock write")
        self._valid(data)
        if data[:6] == bytes.fromhex("6e200c080201"):
            if self.awaiting_calendar:
                raise ValueError("MotionFlex calendar required after epoch")
            self.awaiting_calendar = True
        elif data[:6] == bytes.fromhex("6e200d080301") and self.awaiting_calendar:
            self.awaiting_calendar = False
            self.clock_set = True
        else:
            raise ValueError("out-of-order MotionFlex clock write")

    def _single_alarm(self, data: bytes) -> bytes:
        self._valid(data)
        if data[1] == 5 and data[3] == 0 and self.countdown_low is None:
            self.countdown_low = data[2]
            return b""
        if data[1] != 6 or self.countdown_low is None:
            raise ValueError("out-of-order MotionFlex countdown")
        minutes = data[2] * 256 + self.countdown_low
        action = data[3]
        if (minutes, action) != (0, 0) and (not 0 < minutes <= 1440 or action not in self.memory):
            raise ValueError("invalid MotionFlex countdown or wake preset")
        self.countdown_low = None
        return bytes.fromhex("6e07010177" if minutes else "6e07010278")

    def _repeat_alarm(self, data: bytes) -> None:
        self._valid(data)
        if data[:6] == bytes.fromhex("6e200d050101") and len(data) == 13:
            slot, auxiliary, hour, minute, mode, mask = data[6:-1]
            if (
                (slot not in self.repeat and slot not in range(1, 8))
                or hour >= 24
                or minute >= 60
                or mode not in self.memory
            ):
                raise ValueError("invalid MotionFlex repeat alarm fields")
            self.repeat[slot] = bytes((slot, auxiliary, hour, minute, mask, mode))
        elif (
            data[:6] == bytes.fromhex("6e2008050201") and len(data) == 8 and data[6] in self.repeat
        ):
            del self.repeat[data[6]]
        else:
            raise ValueError("unexpected MotionFlex repeat alarm")

    def _simple(self, data: bytes) -> bytes:
        if self.nordic and len(data) == 1:
            code = data[0]
        elif not self.nordic and len(data) == 5 and data[:3] == b"\x6e\x01\0":
            self._valid(data)
            code = data[3]
        else:
            raise ValueError("invalid MotionFlex simple command")
        held = self.held
        if held is not None and code != _STOP and (code != held or held not in _TRAVEL):
            raise ValueError("MotionFlex command changed or repeated a key without STOP")
        if code == _STOP:
            self.held = None
            if held in _TRAVEL:
                return self._motor(held)
        elif code in self.motors:
            self.held = code
            if held is None or self.last_ms - self.sample_ms >= 500:
                self.sample_ms = self.last_ms
                return self._motor(code)
        elif code == 0x31:
            self.positions[:] = [0] * 4
            self.held = code
        elif code in self.memory:
            if code in self.presets:
                self.positions[:] = self.presets[code]
        elif (
            recall := next((r for r in self.memory if _RECALL_SAVE[r] == code), None)
        ) is not None:
            self.presets[recall] = self.positions.copy()
        elif code == 0x3C and (self.legacy or self.model == "series_2"):
            self.white_led = not self.white_led
            self.held = code
            return _report(3, 1, bytes((0, self.white_led)))
        elif code == 0x75 and self.rgb and self.light_reported:
            return _report(4, 4, b"\x00\x00")
        elif code in _MASSAGE and self.model != "series_1":
            self.held = code
            return self._massage(code)
        elif code not in {0xD6, 0xD7} or self.model != "series_3" or self.malformed:
            raise ValueError(f"unexpected MotionFlex opcode {code:02x} for {self.model}")
        return b""

    def _motor(self, code: int) -> bytes:
        # E29 reports a single raw motor. The synthetic type is not a physical mapping.
        axis = _TRAVEL[code][0][0]
        return _report(1, 2, bytes((0, 1, 44, 2 + axis, self.positions[axis] // 100, 0, 100)))

    def _massage(self, code: int) -> bytes:
        if code in (0x4C, 0x4E):
            zone = int(code == 0x4E)
            self.massage[zone] = (self.massage[zone] + 1) % 4
        elif code == 0x5E:
            self.massage[:] = [0, 0]
        elif code == 0x48:
            self.massage_mode = (self.massage_mode + 1) % 4
            return _report(2, 2, bytes((0, self.massage_mode)))
        else:
            return b""
        return _report(2, 1, bytes((1, self.massage[0], 2, self.massage[1])))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.link_loss
            and self.lost_while_moving
            and declared
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "MotionFlex client disconnected")
        ):
            return "MotionFlex rejects the next refresh once the pinned GATT link has dropped"
        if (
            self.rgb
            and self.light_reported
            and not declared
            and name == "lights_on"
            and (error, detail) == ("unsupported", "")
        ):
            return "MotionFlex RGB offers color and close, with no independent on command"
        if (
            self.model == "sn500"
            and not declared
            and name in {"memory_recall_1", "memory_program_1"}
            and (error, detail) == ("ValueError", "This MotionFlex model has no such memory")
        ):
            return "SN500 has no memory position in the frozen AW Motion catalog"
        if self.model == "series_3" and self.malformed and error == "ServiceValidationError":
            if (
                not self.light_reported
                and name in {"lights_off", "light_color", "rgb:source_vector"}
                and declared == (name == "rgb:source_vector")
                and detail == "The connected bed has not reported support for advanced lighting."
            ):
                return "Series 3 RGB requires the exact live 6E 0E 00 03 7F response"
            if (
                not self.alarm_reported
                and name in {"async_prepare_alarm_capability", "alarm:missing_capability"}
                and declared == (name == "alarm:missing_capability")
                and detail == "Contract Test Bed has no alarm."
            ):
                return "Series 3 repeat alarm requires the exact live 6E 09 01 00 78 response"
        if (
            self.model == "series_3"
            and self.alarm_reported
            and 3 not in self.repeat
            and declared
            and name == "repeat_alarm:deleted"
            and (error, detail)
            == (
                "ServiceValidationError",
                "Refresh the bed alarm list and choose a current alarm number.",
            )
        ):
            return "The repeat alarm list no longer contains deleted row 3"
        return None


def _gatt_roles(layout: Mapping) -> tuple[str | None, str | None, bool]:
    tx = rx = None
    nordic = False
    properties = layout["properties"]
    for service, chars in layout["services"].items():
        if (writer := _ROLES.get(service)) is None:
            continue
        nordic = service == "6e400001" + _NORDIC
        for char in chars:
            roles = properties.get(char, ())
            if tx is None and char == writer and "write" in roles:
                tx = char
            if rx is None and "notify" in roles:
                rx = char
    return tx, rx, nordic


def _alarm(enabled: bool) -> dict:
    return {
        "alarm": {
            "enabled": enabled,
            "hour": 6,
            "minute": 30,
            "time_provided": enabled,
            "wake_action": "zero_g" if enabled else "none",
            "reference_time": "local_start",
            "weekdays": [],
            "record_identity": None,
        }
    }


def build(route: Route) -> Recipe | None:
    if route.bed_type != "motionflex" or route.variant not in _LEGACY | {
        "series_1",
        "series_2",
        "series_3",
    }:
        return None
    tx, rx, nordic = _gatt_roles(route.layout)
    bed = _Bed(
        route.variant,
        tx,
        rx,
        nordic,
        link_loss=bool(route.receiver_options.get("link_loss")),
        malformed=bool(route.receiver_options.get("malformed_capabilities")),
    )
    extra = {}
    after = {}
    if bed.rgb:
        extra["rgb:source_vector"] = method("set_light_color", {"tuple": [18, 52, 86]})
        if not bed.malformed:
            after["lights_on"] = ("observed",)
    if bed.legacy:
        for enabled in (True, False):
            extra[f"countdown:{'enable' if enabled else 'cancel'}"] = method(
                "configure_alarm", _alarm(enabled)
            )
    elif bed.model == "series_3":
        if bed.malformed:
            extra["alarm:missing_capability"] = method("refresh_alarms")
        else:
            after.update(
                (name, ("repeat_alarms",))
                for name in ("repeat_alarm:add", "repeat_alarm:edit", "repeat_alarm:delete")
            )
            extra["repeat_alarm:deleted"] = method("delete_repeat_alarm", 3)
    if bed.link_loss:
        extra["fault:link_loss"] = method("hold_control", "head_up", 1000)
        extra["after_reconnect:lights_off"] = method("lights_off")
    return Recipe(
        bed,
        lease_control="head_up",
        renew=(1200, 800),
        stop_ms=1375,
        extra=extra,
        observe_after=after,
        # Series 1/2 parse these menu replies even without an alarm or RGB entity.
        observe_after_notify=("observed",),
        loss_after_ms=150 if bed.link_loss else None,
    )
