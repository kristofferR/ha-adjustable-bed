"""Langjue P1 receivers. No P2 accessory, position data or automatic travel.

Comfort Smart Bed 1.0.6 P1-W01–21, Alya Smart Bed 1.0.1 build 2 tx-01–35
and receive recheck, Rest Assist 1.0.0 E01–E07, E20, E30, V01–95.
The Alya ranges for configurable alarms and massage follow the bed guide
where its partial report only traces dynamic inputs. The phone selects GATT
roles by properties. Their UUIDs, immediate replies, initial settings, loss
and reconnect are synthetic. Logged-only replies carry no inferred values.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "5a020001-c591-e131-0eb8-a30e24fe1275"
_ALYA = "alya_smart_bed"
_REST = "rest_assist"
_INIT = bytes.fromhex("000200007efa1cf7")
_STARTUP = (0x81, 0x82, 0x83, 0x18)
_PRESETS = {1, 2, 4, 8, 9, 0x20, 0x80}
_UNCONFIRMED = {
    f"{motor}_{direction}"
    for motor in ("head", "feet", "back", "legs")
    for direction in ("up", "down")
}
_REST_AXIS_PROBES = {
    f"{motor}_{direction}"
    for motor in ("lumbar", "neck", "pillow", "tilt", "hip", "bed_height")
    for direction in ("up", "down", "stop")
}


# Catalog layouts with a scenario, by the motor count their bed reports.
_WIDTHS = {"5515": 5, "4442": 4}


class Langjue:
    loss_deadline_ms = 500

    def __init__(self, route: Route, writer: str, reader: str, width: int) -> None:
        self.writer, self.reader = writer, reader
        self.rest = route.variant == _REST
        self.alya = route.variant == _ALYA
        self.marker = 0xAA if self.rest else 0x55
        self.width = width
        self.catalog = route.entry_data.get("product_type") in _WIDTHS
        self.confirmed = self.catalog or route.entry_data.get("product_type") == "head_foot"
        self.light = self.catalog or route.entry_data.get("has_light") is True
        self.massage = self.catalog or route.entry_data.get("has_massage") is True
        self.memory = {1, 2, 3} if self.alya else {5, 6, 7}
        self.subscribed = self.lost_held = False
        self.startup = 0
        self.motion = b""
        self.lamp = 2
        self.levels = {1: 0, 2: 0}
        self.pattern = self.timer = 1
        # V95 toggles a populated record without dropping its ninth byte.
        self.alarm = bytes.fromhex(
            "0001020441072d00aa" if route.receiver_options.get("alarm_tail") else "0001010300080000"
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.reader and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.motion:
                raise ValueError("Langjue control ended without all-motor release")
        elif action == "disconnect":
            self.lost_held = self.motion == b"\x85" + b"\x83" * (self.width - 1)
            self.subscribed = False
            self.startup = 0
            self.motion = b""
        elif action == "write" and uuid == self.writer and self.subscribed:
            op, arg, payload = self._decode(data)
            if op == 1 and self.startup == len(_STARTUP):
                self._move(payload)
            else:
                if self.motion:
                    raise ValueError("Langjue action before release")
                reply = self._exchange(op, arg, payload)
                prefix = bytes((self.marker, 0, 0, 0, op))
                if self.alya and op == 4:
                    notify(self.reader, prefix)  # Five-byte save result in the receive recheck.
                else:
                    # V95's extra alarm byte is outside its declared eight-byte record.
                    size = 8 if op == 0x32 else len(reply)
                    notify(self.reader, prefix + bytes((size,)) + reply)
        else:
            raise ValueError("Unexpected Langjue GATT operation")
        return b""

    def _decode(self, frame: bytes) -> tuple[int, int, bytes]:
        if len(frame) < 6 or frame[0] != self.marker or frame[3]:
            raise ValueError("Invalid P1 header")
        # Alya inserts a reserved byte only on its with-response writes.
        offset = 5 if self.alya and frame[4] == 0 else 4
        if len(frame) < offset + 2:
            raise ValueError("Short P1 frame")
        op, arg = frame[offset : offset + 2]
        payload = frame[offset + 2 :]
        if self.alya and (offset == 4) != (op in (1, 2, 4, 0x10)):
            raise ValueError("Wrong Alya envelope")
        if frame[1] != sum(payload) & 255:
            raise ValueError("Invalid P1 checksum")
        flag, size = 0, len(payload)
        if op == 1:
            flag, size = (1, self.width) if self.rest or self.alya else (self.width, 1)
        elif op in (0x18, 0x31):
            size = 8
        if (frame[2], arg) != (flag, size):
            raise ValueError("Invalid P1 control or argument")
        return op, arg, payload

    def _move(self, vector: bytes) -> None:
        if len(vector) != self.width or not set(vector) <= {0x83, 0x85, 0x68}:
            raise ValueError("Invalid motor vector")
        if vector == b"\x83" * self.width:
            self.motion = b""
            return
        if not self.confirmed or (self.width == 4 and vector[2] != 0x83):
            raise ValueError("Unconfigured motor slot")
        # All three apps edit one slot of a shared vector per press, so a press
        # can replace an active direction or add a slot (A18 un_down_btn.dart
        # 0x5c3708, A34 0x60c014, A197 E20). Releasing any slot clears them all.
        if self.motion and any(
            old != 0x83 and new == 0x83 for old, new in zip(self.motion, vector, strict=True)
        ):
            raise ValueError("Motor dropped before full release")
        self.motion = vector

    def _exchange(self, op: int, arg: int, payload: bytes) -> bytes:
        if self.startup < len(_STARTUP):
            if op != _STARTUP[self.startup] or payload != (_INIT if op == 0x81 else b""):
                raise ValueError("Wrong Langjue startup sequence")
            self.startup += 1
            if op == 0x81:
                return bytes((self.width,))
            return bytes((self.lamp,)) if op == 0x18 else b""
        if op in (2, 4) and arg == 1:
            # Alya recall 1 and 2 share the Zero G and Reading bytes.
            if payload[0] in self.memory or (op == 2 and payload[0] in _PRESETS):
                return b""
        if op == 0x10 and self.light and payload in (b"\x01", b"\x02"):
            self.lamp = payload[0]
            return payload
        if self.massage and 0x20 <= op <= 0x2A:
            return self._massage(op, payload)
        if op == 0x30 and arg == 4:
            day, hour, minute, second = payload
            if day < 7 and hour < 24 and minute < 60 and second < 60:
                return b""
        if op == 0x32 and payload == b"\x00":
            return self.alarm
        if op == 0x31 and len(payload) >= 8:
            first, enabled, recurrence, wake, mask, hour, minute, last = payload[:8]
            if not enabled and payload[2:] != self.alarm[2:]:
                raise ValueError("Disabling an alarm must preserve the live record")
            if (
                not first
                and not last
                and enabled <= 1
                and 3 <= wake <= 12
                and ((recurrence == 1 and not mask) or (recurrence == 2 and 0 < mask < 128))
                and hour < 24
                and minute < 60
                and (len(payload) == 8 or (self.rest and payload[2:] == self.alarm[2:]))
            ):
                self.alarm = payload
                return b""
        raise ValueError(f"Unexpected P1 command {op:02x}")

    def _massage(self, op: int, payload: bytes) -> bytes:
        match op, list(payload):
            case 0x20, [zone, level] if zone in self.levels and level <= 3:
                self.levels[zone] = level
            case 0x21, [0, pattern] if 1 <= pattern <= 4:
                self.pattern = pattern
            case 0x22, [0, timer] if 1 <= timer <= 3:
                self.timer = timer
            case 0x28, [zone] if zone in self.levels:
                return bytes((zone, self.levels[zone]))
            case 0x29, []:
                return bytes((self.timer if self.alya or self.rest else self.timer << 4,))
            case 0x2A, []:
                return bytes((self.pattern,))
            case _:
                raise ValueError("Unexpected massage command")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                name == "fault:link_loss"
                and self.lost_held
                and error == "ConnectionError"
                and detail == "Langjue command belongs to a previous connection"
            ):
                return "The held movement lost its link before its next refresh and release."
            return None
        if self.rest and error == "unsupported" and not detail:
            if name in _REST_AXIS_PROBES:
                if self.width == 4 and name.startswith("lumbar_"):
                    return "Layout 4442 exposes Lumbar through its fourth-slot cover."
                return "The selected Rest Assist catalog row has no such motor."
            if name == "preset_tv":
                return "TV is an alarm wake action only."
            if name == "lights_toggle":
                return "Rest Assist uses separate light on and off commands."
            if name == "massage_toggle":
                return "Rest Assist exposes massage power as a switch."
        if error == "ValueError" and not self.rest and not self.alya and not self.confirmed:
            if (
                name in _UNCONFIRMED
                and detail == "Directional control requires the confirmed two-motor layout"
            ):
                return "The handshake sizes STOP but does not identify the motor layout."
            if (
                not self.light
                and name in ("lights_on", "lights_off")
                and detail == "Enable light controls for this bed in Configure"
            ):
                return "No light control was configured."
            if (
                not self.massage
                and name == "massage_off"
                and detail == "Enable massage controls for this bed in Configure"
            ):
                return "No massage control was configured."
        return None


def _alarm(hour: int, minute: int, *, weekly: bool) -> Description:
    request = {
        "alarm": {
            "enabled": True,
            "hour": hour,
            "minute": minute,
            "weekdays": [0, 6] if weekly else [],
            "wake_action": "zero_g" if weekly else "flat",
            "reference_time": "local_start",
            "record_identity": None,
        }
    }
    return steps(method("check_alarm", request), method("configure_alarm", request))


def build(route: Route) -> Recipe | None:
    if route.bed_type != "langjue" or route.variant not in (None, "auto", _ALYA, _REST):
        return None
    rest = route.variant == _REST
    product = route.entry_data.get("product_type")
    if product in _WIDTHS and route.variant != _ALYA:
        width = _WIDTHS[product]
    elif product in ("head_foot", "bed") and not rest:
        width = 2
    else:
        return None

    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    writers: list[str] = []
    readers: list[str] = []
    default = props.get("*", ("write", "write-without-response", "notify"))
    for uuid in chars:
        modes = props.get(uuid, default)
        if "write" in modes:
            writers.append(uuid)
        elif "notify" in modes:
            readers.append(uuid)
    if not writers or not readers or (not rest and (len(writers) != 1 or len(readers) != 1)):
        return None
    writer = writers[-1]
    if "write-without-response" not in props.get(writer, default):
        return None
    bed = Langjue(route, writer, readers[-1], width)
    extra: dict[str, Description] = {
        "alarm:once": _alarm(8, 5 if rest else 0, weekly=False),
        "alarm:weekly": _alarm(7 if rest else 6, 45 if rest else 30, weekly=True),
    }
    observe = {}
    if not bed.alya:
        observe["stop_all"] = ("reported_motor_count", "light_state_code")
    if bed.massage:
        observe["button:langjue_massage_refresh"] = ("massage_status_code",)
        extra["massage:asymmetric"] = steps(
            method("set_massage_intensity", "head", 3),
            method("set_massage_intensity", "foot", 2),
            method("set_massage_timer", 30),
            set_value("select", "langjue_massage_mode", "4")
            if rest
            else press("langjue_massage_pattern_3"),
            press("langjue_massage_refresh"),
        )
    if rest:
        extra["alarm:disable_weekly"] = set_value("switch", "langjue_alarm_enabled", False)
        extra["alarm:enable_weekly"] = set_value("switch", "langjue_alarm_enabled", True)
    if bed.confirmed:
        extra["overlap:two_slots"] = {
            "overlap": [
                {"motor": "legs", "action": "down", "at_ms": 0, "duration_ms": 900},
                {
                    "motor": "rotate" if width == 5 else "back",
                    "action": "up",
                    "at_ms": 100,
                    "duration_ms": 1000,
                },
            ]
        }
    if not bed.confirmed:
        return Recipe(
            bed, finite=FiniteProbe(method("preset_flat"), 5, 3), extra=extra, observe_after=observe
        )
    extra["fault:link_loss"] = method("move_head_up")
    extra["after_reconnect:alarm"] = press("langjue_alarm_refresh")
    return Recipe(
        bed,
        timed_lease=True,
        renew=(1200, 800),
        loss_after_ms=150,
        extra=extra,
        observe_after=observe,
    )
