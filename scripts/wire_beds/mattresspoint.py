"""MattressPoint 1.0.3 (5), com.okin.MattressPoint, P1 and December 5 Q1-Q7.

The follow-up distinguishes the two position pages, delayed light release,
and active-only massage controls. Model the delivered commands, including
HA's serialized alarm retries. Power-up levels, countdown, timer and mode
cycles, immediate query replies, persistence and link loss are synthetic.
The position page has no position parser or save acknowledgement.
"""

from datetime import datetime

from scripts.wire_calls import Description, cover, method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = bytes.fromhex("05020000000000")
# Head, foot, combined, Flat, ZG, reset and the light's delayed release.
_COMMON = {1, 2, 4, 8, 5, 10, 0x08000000, 0x1000, 0x08001000, 0x20000}
_HELD = {
    "BOX2422": _COMMON | {0x4000, 0x2000, 0x8000},
    "BOX2442": _COMMON | {0x10, 0x20, 0x40, 0x80},
}
_LEVELS = {0x800: (0, 1), 0x800000: (0, -1), 0x400: (1, 1), 0x01000000: (1, -1)}
_MODES = {0x10000000: 1, 0x04000000: -1}


class MattressPoint:
    loss_deadline_ms = 300

    def __init__(self, box: str) -> None:
        self.box = box
        self.subscribed = False
        self.held: bytes | None = None
        self.lost_motion = False
        self.alarm = bytes(6)
        self.levels = [0, 0]
        self.mode = self.expires_ms = 0
        self.reported_off = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_motion = self.held == bytes.fromhex("05020000000500")
            self.held = None
            self.subscribed = self.reported_off = False
        elif action == "before":
            if self.held is not None:
                raise ValueError("MattressPoint position or light ended without STOP")
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif action != "write" or uuid != _TX or not self.subscribed:
            raise ValueError("Expected a subscribed MattressPoint UART link")
        elif self.held is not None and data not in (self.held, _STOP):
            raise ValueError("MattressPoint key changed before STOP")
        elif data == _STOP:
            self.held = None
        elif data == b"\x00\xb0":
            remaining = self._remaining(now_ms)
            self.reported_off = not any(self.levels)
            state = bytes((self.mode, self.levels[0] * 2, self.levels[1] * 2))
            notify(_RX, b"\xa5\x0b\x0e\x00" + remaining.to_bytes(2) + state)
        elif data == b"\x00\xc0":
            notify(_RX, b"\xa5\x0c\x0e\x00" + self.alarm)
        elif len(data) == 7 and data.startswith(b"\x05\x02") and not data[-1]:
            key = int.from_bytes(data[2:6])
            if key in _HELD[self.box]:
                self.held = data
            else:
                self._massage(key, now_ms)
        elif len(data) == 9 and data.startswith(b"\x07\x04"):
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() != weekday:
                raise ValueError("Wrong MattressPoint local weekday")
        elif len(data) == 9 and data.startswith(b"\x07\x05"):
            if data[2:] != bytes(7) and (
                data[3] not in {1, 2, 3, 5, 8}
                or data[4] >= 24
                or data[5] >= 60
                or data[6:] != b"\x00\x01\x00"
            ):
                raise ValueError("Invalid MattressPoint alarm")
            self.alarm = data[2:8]
        else:
            raise ValueError(f"Invalid MattressPoint frame {data.hex()}")
        return b""

    def _remaining(self, now_ms: int) -> int:
        if now_ms >= self.expires_ms:
            self.levels = [0, 0]
            self.mode = 0
            return 0
        return (self.expires_ms - now_ms + 999) // 1000

    def _massage(self, key: int, now_ms: int) -> None:
        remaining = self._remaining(now_ms)
        if key == 0x100:
            if not remaining:
                self.levels = [1, 2]
                self.mode = 4
                self.expires_ms = now_ms + 600_000
        elif key == 0x02000000:
            self.levels = [0, 0]
            self.mode = self.expires_ms = 0
        elif key not in _LEVELS and key not in _MODES and key != 0x200:
            raise ValueError(f"Unknown MattressPoint {self.box} key {key:x}")
        elif not remaining:
            raise ValueError("MattressPoint adjustment while massage is off")
        elif key == 0x200:
            band = (remaining + 599) // 600
            self.expires_ms = now_ms + (band % 3 + 1) * 600_000
        elif key in _MODES:
            self.mode = (self.mode - 1 + _MODES[key]) % 4 + 1
        else:
            index, delta = _LEVELS[key]
            self.levels[index] = max(0, min(3, self.levels[index] + delta))
            if not any(self.levels):
                self.mode = self.expires_ms = 0
        self.reported_off = False

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                self.lost_motion
                and self.box == "BOX2442"
                and name == "fault:link_loss"
                and error == "BedNotConnectedError"
                and detail
                == "The bed is not connected. Check that it is powered on and in range, then try again."
            ):
                return "The link dropped during the combined head and foot hold."
            if (
                self.reported_off
                and name == "massage:timer_while_off"
                and error == "ServiceValidationError"
                and detail == "Start massage before changing its timer, level, or mode."
            ):
                return "The massage page disables the timer when both strengths are zero."
            return None
        if (name, error, detail) == (
            "memory_recall_1",
            "ValueError",
            "This memory slot is unavailable",
        ):
            return "The position page has named presets and no numbered memory button."
        if error != "ServiceValidationError":
            return None
        if (
            name == "memory_program_1"
            and detail == "Contract Test Bed does not support program_memory."
        ):
            return "Holding a named preset saves that preset. There is no numbered save button."
        if (
            self.box == "BOX2442"
            and name in {"preset_tv", "preset_lounge", "preset_anti_snore"}
            and detail == f"Contract Test Bed does not support {name.removeprefix('preset_')}."
        ):
            return "BOX2442 has only Flat and ZG on its position page."
        return None


def _alarm(action: str, hour: int, minute: int, days: list[int]) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": True,
                "hour": hour,
                "minute": minute,
                "weekdays": days,
                "wake_action": action,
                "confirm_custom_position": action != "massage",
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    box = route.variant
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write-without-response", "notify"))
    if (
        route.bed_type != "mattresspoint"
        or box is None
        or box not in _HELD
        or _TX not in chars
        or _RX not in chars
        or "write-without-response" not in props.get(_TX, default)
        or not {"notify", "indicate"}.intersection(props.get(_RX, default))
    ):
        return None

    extra = {}
    if box == "BOX2442":
        # Both boxes offer Lounge for alarms. Only BOX2422 has the preset button.
        extra["alarm:lounge"] = _alarm("lounge", 7, 0, [1])
    # A low-only day mask survives edits. Disabling resets it to FF.
    extra["alarm:daily_memory"] = steps(
        method("disable_alarm"), _alarm("memory_1", 7, 30, list(range(7)))
    )
    extra["alarm:from_daily"] = _alarm("massage", 6, 45, [0, 3])
    if box == "BOX2442":
        extra.update(
            {
                "fault:link_loss": method("hold_control", "both_up", 1000),
                "after_reconnect:tilt": cover("tilt", "close"),
                "after_reconnect:alarm": press("mattresspoint_query_alarm"),
            }
        )
    extra["massage:timer_while_off"] = press("mattresspoint_timer")
    extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(
        MattressPoint(box),
        # Let the regular On hold precede the timer, level and mode controls.
        first_command="hold_massage_off",
        renew=(1200, 800),
        loss_after_ms=150 if box == "BOX2442" else None,
        extra=extra,
        observe_after=dict.fromkeys(
            (
                "button:mattresspoint_disable_alarm",
                "set_alarm:memory_1",
                "set_alarm:massage",
                *(name for name in extra if name.startswith("alarm:")),
            ),
            ("alarm_report",),
        ),
    )
