"""蕾丝智慧睡眠V8 1.0 (1), com.leisi, from its frozen report.

The bed sends nothing back, so the model checks what the app's order implies: a held
movement ends in STOP, and a bed with sides has one selected before any other key. The
app selects one on every new link, so a link starts here without any.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff3-0000-1000-8000-00805f9b34fb"
_MOTORS = {0xA0: ("back", 1), 0xA1: ("back", -1), 0xA2: ("legs", 1), 0xA3: ("legs", -1)}
_LUMBAR = {0xA4: ("lumbar", 1), 0xA5: ("lumbar", -1)}
_PRESETS = {
    0xB9, 0xC3, 0xC0, 0xC4, 0xC5, 0xBC, 0xBD, 0xB8, 0x02, 0xB5, 0xBE, 0xB2, 0x01, 0xBA, 0x03,
    0x04, 0xB7, 0xB0, 0xB3, 0x05, 0x06,
}
_MASSAGE = {
    key: (zone, level)
    for zone, keys in (("back", (0xE8, 0xC7, 0xC8, 0xC9)), ("legs", (0xE9, 0xCA, 0xCB, 0xCC)))
    for level, key in enumerate(keys)
}
_LIGHT = {0xFE: True, 0xFC: False}
_SIDES = {0xF9: ("left", "right"), 0xFA: ("left",), 0xFB: ("right",)}


def _digits(value: int, limit: int) -> int:
    """Two decimal digits written as hex."""
    if value >> 4 > 9 or value & 15 > 9 or (number := (value >> 4) * 10 + (value & 15)) >= limit:
        raise ValueError(f"invalid Leisi time field {value:02x}")
    return number


class _Bed:
    loss_deadline_ms = 450

    def __init__(self, layout: str) -> None:
        self.two_sided = layout == "sides"
        self.motors = _MOTORS | (_LUMBAR if layout == "lumbar" else {})
        self.loss_write_count = 2 if self.two_sided else 1
        self.sides = ("left", "right") if self.two_sided else ("bed",)
        self.selected: tuple[str, ...] = () if self.two_sided else self.sides
        self.held: dict[str, tuple[str, int]] = {}
        self.position = {side: {"back": 40, "legs": 40, "lumbar": 40} for side in self.sides}
        self.massage: dict[tuple[str, str], int] = {}
        self.light: dict[str, bool] = {}
        self.saved: dict[tuple[str, int], tuple[int, ...]] = {}
        self.moved_at = 0
        self.lost_hold = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_hold = bool(self.held)
            self.held.clear()
            self.selected = () if self.two_sided else self.sides
        elif action == "before":
            if self.held:
                raise ValueError("a Leisi movement was left running")
        elif action == "write" and uuid == _WRITE:
            self._write(data, now_ms)
        else:
            raise ValueError(f"unexpected Leisi {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int) -> None:
        check = 0
        for value in data[:-2]:
            check ^= value
        if len(data) < 5 or data[0] != 5 or data[-1] != 13 or data[-2] != check:
            raise ValueError("invalid Leisi frame")
        for side, (motor, step) in self.held.items():
            moved = self.position[side][motor] + step * (now_ms - self.moved_at) // 100
            self.position[side][motor] = max(0, min(100, moved))
        self.moved_at = now_ms
        function, fields = data[1], data[2:-2]
        if function == 0x0A and len(fields) == 1:
            self._key(fields[0])
            return
        if not self.selected:
            raise ValueError("a Leisi setting came before its side")
        if function in (0x0E, 0x1E) and len(fields) == 7:
            times = [_digits(value, limit) for value, limit in zip(fields, (24, 60, 60, 24, 60), strict=False)]
            enabled = fields[5]
            known = fields[6] == 0
        elif function == 0x2E and len(fields) == 8:
            times = [_digits(value, limit) for value, limit in zip(fields, (24, 60, 24, 60), strict=False)]
            enabled = fields[5]
            known = fields[4] == 0 and fields[6] < 3 and fields[7] == 0
        else:
            raise ValueError(f"unknown Leisi function {function:02x}")
        if not known or enabled > 1:
            raise ValueError("invalid Leisi setting")
        for side in self.selected:
            self.saved[side, function] = (*times, enabled, fields[-2])

    def _key(self, key: int) -> None:
        if key in _SIDES and self.two_sided:
            self.selected = _SIDES[key]
            return
        if not self.selected:
            raise ValueError("a Leisi key came before its side")
        for side in self.selected:
            if key == 0:
                self.held.pop(side, None)
                continue
            if side in self.held:
                raise ValueError("a Leisi key replaced a held movement without STOP")
            if key in self.motors:
                self.held[side] = self.motors[key]
            elif key in _PRESETS:
                self.position[side] |= {"back": key & 15, "legs": key >> 4}
            elif key in _MASSAGE:
                zone, level = _MASSAGE[key]
                self.massage[side, zone] = level
            elif key in _LIGHT:
                self.light[side] = _LIGHT[key]
            else:
                raise ValueError(f"unknown Leisi key {key:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_hold
            and error == "BedNotConnectedError"
        ):
            return "The link dropped during a hold. The next one starts with STOP."
        if error != "ServiceValidationError":
            return None
        if name in ("feet_up", "feet_down", "head_up", "head_down"):
            return "The app moves the back and the legs, never the head or feet alone."
        if name in ("lumbar_up", "lumbar_down") and 0xA4 not in self.motors:
            return "Only the app's lumbar layout has this motor."
        if name.startswith("memory_"):
            return "The app saves and recalls no position."
        return None


def _timer(action: str, hour: int, minute: int, *, enabled: bool = True) -> Description:
    return method("configure_alarm", {"alarm": {
        "enabled": enabled, "hour": hour, "minute": minute, "weekdays": [], "wake_action": action,
        "reference_time": "local_start", "record_identity": None,
    }})


def _snore(sensitivity: str, *, enabled: bool = True) -> Description:
    return method(
        "set_snore_response", {"local_time": [22, 0]}, {"local_time": [6, 30]},
        enabled=enabled, sensitivity=sensitivity,
    )


def _settings() -> dict[str, Description]:
    return {
        "timer:wake": _timer("wake_up", 7, 30),
        "timer:wake_off": _timer("wake_up", 7, 30, enabled=False),
        "timer:sleep": _timer("flat", 22, 15),
        "timer:sleep_off": _timer("flat", 22, 15, enabled=False),
        **{f"snore:{level}": _snore(level) for level in ("low", "medium", "high")},
        "snore:off": _snore("medium", enabled=False),
    }


def build(route: Route) -> Recipe | None:
    layout = route.entry_data.get("product_type")
    if (
        route.bed_type != "leisi"
        or not isinstance(layout, str)
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
    ):
        return None
    extra = _settings()
    if layout == "sides":
        for side in ("left", "right"):
            extra |= {
                f"{side}:{name}": {**call, "side": side}
                for name, call in {
                    "back_up": method("hold_control", "back_up", 500),
                    "legs_down": method("hold_control", "legs_down", 500),
                    "flat": method("preset_flat"),
                    "back_massage": method("set_massage_level", "back", 2),
                    "light_on": method("lights_on"),
                    "stop": method("stop_all"),
                    **_settings(),
                }.items()
            }
    extra["fault:link_loss"] = method("hold_control", "back_up", 1200)
    extra["after_reconnect:move"] = method("move_back_down")
    extra["after_reconnect:light"] = method("lights_on")
    return Recipe(_Bed(layout), renew=(1200, 800), extra=extra, loss_after_ms=450)
