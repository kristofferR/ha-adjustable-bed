"""N32 Motion Bed 1.1.14 (38), sole P1 Okin24 route.

The sealed row080 command table, alarm parser vectors and REPAIR_AUDIT001
define this exchange. Initial slot contents, reply-at-write-completion,
the echo of stored alarm fields and the link fault are synthetic. Motion has
no position feedback.
"""

from datetime import datetime

from ..wire_calls import method, steps
from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

# Catalog IDs 6–20 with live UI callers. Individual upper motors are dormant.
_HELD = {
    bytes.fromhex(body)
    for body in (
        "00 00 00 05 00",
        "00 00 00 0a 00",
        "00 00 00 40 00",
        "00 00 00 80 00",
        "00 00 00 10 00",
        "00 00 00 20 00",
        "00 01 00 00 00",
        "00 04 00 00 00",
        "00 00 80 00 00",
        "00 00 20 00 00",
        "00 00 40 00 00",
        "00 00 10 00 00",
        "08 00 00 00 00",
    )
}
_STOP = b"\x05\x02\0\0\0\0\0"
_QUERIES = {b"\0\xc0": 1, b"\0\xd0": 2, b"\0\xe0": 3}
_DISABLED = b"\0" * 6

# Generic planner probes deliberately call inherited methods the P1 UI omits.
_MISSING = {
    "lumbar_up": ("lumbar_up", "The active app page has no lumbar axis."),
    "lumbar_down": ("lumbar_down", "The active app page has no lumbar axis."),
    "preset_anti_snore": (
        "anti_snore",
        "The app labels this preset M3 and has no anti-snore action.",
    ),
    "lights_toggle": ("light_toggle", "The app has no reachable light control."),
    "lights_on": ("light_on", "The app has no reachable light control."),
    "lights_off": ("light_off", "The app has no reachable light control."),
    "massage_toggle": ("massage_switch", "The active P1 route has no massage control."),
    "massage_head_down": ("strength_down", "The active P1 route has no massage control."),
    "massage_head_up": ("strength_up", "The active P1 route has no massage control."),
    "massage_mode_step": ("wave_mode", "The active P1 route has no massage control."),
}


class _Receiver:
    loss_deadline_ms = 7  # Synthetic ATT completion boundary.

    def __init__(self) -> None:
        self.alarms = {
            1: _DISABLED,
            2: bytes.fromhex("3e 05 06 1e 00 01"),  # v-alarm-response-enabled
            3: bytes.fromhex("7f 04 16 05 00 00"),  # v-alarm-response-disabled
        }
        self.clock: datetime | None = None
        self.held: bytes | None = None
        self.last_press_ms = 0
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError("N32 movement crossed a command boundary without STOP")
        elif action == "disconnect":
            # The receiver tracks the gesture, with no firmware stop model.
            self.held = None
            self.subscribed = False
        elif action in {"subscribe", "unsubscribe"} and uuid == _RX:
            self.subscribed = action == "subscribe"
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected N32 GATT operation: {action} {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _STOP:
            self.held = None
        elif data[:2] == b"\x05\x02" and data[2:] in _HELD:
            if self.held is not None and (self.held != data or now_ms - self.last_press_ms < 200):
                raise ValueError("N32 changed or refreshed a held key without its release cadence")
            self.held = data
            self.last_press_ms = now_ms
        elif data in _QUERIES:
            slot = _QUERIES[data]
            # The parser retains the two opaque flags. Use the source fixture's
            # nonzero values for slot 3 without assigning them control meaning.
            flags = b"\x01\x01" if slot == 3 else b"\0\0"
            report = bytes((0xA5, 11 + slot, 0, 0)) + self.alarms[slot] + flags
            notify(_RX, report)
        elif len(data) == 9 and data[:2] == b"\x07\x04":
            year, month, day, weekday, hour, minute, second = data[2:]
            clock = datetime(2000 + year, month, day, hour, minute, second)
            if clock.isoweekday() != weekday:
                raise ValueError("Invalid N32 clock weekday")
            self.clock = clock
        elif len(data) == 10 and data[0] == 7 and data[1] in (5, 6, 7):
            week, mode, hour, minute, pad, enabled, marker, reserved = data[2:]
            if (
                mode not in (0, 4, 5, 6, 9)
                or hour > 23
                or minute > 59
                or enabled not in (0, 1)
                or pad
                or marker != 1
                or reserved
                or (enabled and not (week in (2, 4, 8, 16, 32, 64) or week >= 128))
            ):
                raise ValueError(f"Invalid N32 alarm fields: {data.hex()}")
            self.alarms[data[1] - 4] = data[2:8]
        else:
            raise ValueError(f"No live P1 command for {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "N32 BLE session changed or disconnected"
        ):
            return "The interrupted ATT write never reaches the receiver and cleanup finds no live link."
        if declared:
            return None
        missing = _MISSING.get(name)
        if missing and error == "KeyError" and detail == repr(missing[0]):
            return missing[1]
        if (
            name in ("memory_program_1", "memory_program_2", "memory_program_3")
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support saving memory presets."
        ):
            return "The 5300 ms memory hold uses recall bytes; the app has no separate save frame."
        return None


def _alarm(slot: int, hour: int, minute: int, wake: str, *weekdays: int) -> dict[str, object]:
    return {
        "alarm": {
            "enabled": True,
            "slot": slot,
            "hour": hour,
            "minute": minute,
            "wake_action": wake,
            "weekdays": list(weekdays),
            "reference_time": "local_start",
            "record_identity": None,
        }
    }


def build(route: Route) -> Recipe | None:
    if route.bed_type != "n32_motion_bed" or route.variant not in (None, "auto"):
        return None
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    if (
        _TX not in chars
        or _RX not in chars
        or "write" not in props.get(_TX, ())
        or not {"notify", "indicate"}.intersection(props.get(_RX, ()))
    ):
        return None
    return Recipe(
        _Receiver(),
        lease_control="head_up",  # The combined upper motor has a named renewable hold.
        renew=(1250, 750),
        extra={
            "hold:memory_threshold": method("hold_control", "memory_1", 6000),
            "alarm:recurring": method("configure_alarm", _alarm(1, 6, 30, "memory_1", 0)),
            "alarm:once": method("configure_alarm", _alarm(2, 2, 30, "memory_2")),
            "alarm:third_slot": method("configure_alarm", _alarm(3, 8, 45, "flat", 6)),
            "alarm:disable": method(
                "configure_alarm",
                {
                    "alarm": {
                        "enabled": False,
                        "slot": 1,
                        "reference_time": "local_start",
                        "time_provided": False,
                        "weekdays": [],
                        "record_identity": None,
                    }
                },
            ),
            "alarm:delete": method("apply_alarm", 3, "delete", None),
            "fault:link_loss": method("move_back_up"),
            "after_reconnect:refresh": method("refresh_alarms"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            "notify:stop": method("stop_notify"),
        },
        loss_after_ms=3,
    )
