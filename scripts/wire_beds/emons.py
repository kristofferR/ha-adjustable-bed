"""Emons Motion Bed 1.0.4 (5), com.emons.emonsmotionbed, FRAME, POSITION, PRESET, B707 and ALARM.

This is a write-only protocol. Track open gestures and the app's vibration
choices to check ordering, without simulating pose, acknowledgments or the
physical outcome of a lost release. The address, delivery timing and link
loss are synthetic. HA starts silently and exposes the alarm on M0. The
app also resends its stored alarm on discovery on all models.
"""

from scripts.wire_calls import Description, method, set_value, steps

from . import Notify, Recipe, Route

_SERVICE = "518effe5-7e41-9710-0214-00adf8a7e5e8"
_WRITE = "518effe9-7e41-9710-0214-00adf8a7e5e8"
_MOVE = {0xDB, 0x2C, 0x54, 0x44, 0x20, 0xAB}
_PRESET = {0x53, 0x49, 0xCE, 0x23, 0x75, 0x83, 0xFF, 0xAF, 0x42, 0x2A}


class _Receiver:
    loss_write_count = 1
    loss_deadline_ms = 1200

    def __init__(self, model: str) -> None:
        self.model = model
        self.held = self.lost_hold = False
        self.previous: bytes = b""
        self.intensity, self.wave = 0x1A, 0x37
        self.expected: tuple[int, ...] = ()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.expected:
                raise ValueError("Missing Emons release or vibration suffix")
            self.previous = b""
        elif action == "disconnect":
            self.lost_hold = self.held
            self.held = False
            self.previous = b""
            self.expected = ()
        elif action == "write" and uuid == _WRITE:
            if len(data) != 8 or data[:2] != b"\x1d\x5c" or sum(data) & 0xFF != 0xFF:
                raise ValueError("Invalid Emons framing or checksum")
            if data[2] == 0x55 and data[3:6] == bytes(3):
                self._key(data[6])
            elif self.held or self.expected:
                raise ValueError("Emons time frame interrupted a gesture or vibration sequence")
            else:
                self._time(data)
            self.previous = data
        else:
            raise ValueError(f"Unexpected Emons {action} on {uuid}")
        return b""

    def _key(self, key: int) -> None:
        if self.held:
            if key != 0x0E:
                raise ValueError("Only 0e releases an Emons movement")
            self.held = False
        elif self.expected:
            if key != self.expected[0]:
                raise ValueError("Emons vibration sequence did not restore the stored choices")
            self.expected = self.expected[1:]
        elif key in _MOVE:
            self.held = True
        elif key in _PRESET:
            return
        elif self.model != "m0":
            raise ValueError(f"Unexpected Emons {self.model} key {key:02x}")
        elif key in (0x1A, 0x65, 0xC1):
            self.intensity = key
        elif key in (0x37, 0x73, 0x7C):
            self.wave = key
            self.expected = (self.intensity,)
        elif key in (0x91, 0x30, 0x88):
            if key != 0x91 and self.previous != bytes.fromhex("1d5c55000000cb66"):
                raise ValueError("Emons timer change needs a preceding massage off")
            self.expected = (0x1A, self.wave, self.intensity)
        elif key != 0xCB:
            raise ValueError(f"Unexpected Emons key {key:02x}")

    def _time(self, data: bytes) -> None:
        kind, days, flags = data[2:5]
        seconds = int.from_bytes(data[5:7], "big")
        if kind != 0xA7 and not self.previous.startswith(b"\x1d\x5c\xa7"):
            raise ValueError("Emons schedule without a preceding clock")
        if kind == 0xDF:
            if days or flags or seconds not in (0, 600, 900, 1200, 1500, 1800, 2100):
                raise ValueError("Invalid Emons sleep duration")
            return
        # Noon is 43200 without the PM flag. Midnight is zero.
        if seconds > 43200 or (flags & 1 and seconds in (0, 43200)):
            raise ValueError("Invalid Emons half-day time")
        if kind == 0xA7:
            if days >= 128 or days.bit_count() != 1 or flags > 1:
                raise ValueError("Invalid Emons clock")
        elif kind == 0x8B and self.model == "m0":
            if days == 128 or flags & 0xFE not in (8, 16, 32, 64, 128) or seconds % 60:
                raise ValueError("Invalid Emons alarm")
        else:
            raise ValueError(f"Unexpected Emons {self.model} schedule {kind:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_hold
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after press-in. The release cannot use the next connection."
        if error != "ServiceValidationError":
            return None
        if (
            not declared
            and name in ("feet_up", "feet_down")
            and detail == "Contract Test Bed does not support independent foot movement."
        ):
            return "All three models have legs movement without a separate foot key."
        if (
            not declared
            and self.model == "m2"
            and name in ("head_up", "head_down")
            and detail == f"Contract Test Bed does not support {name}."
        ):
            return "The M2 third key moves back and legs together, with no head motor."
        if (
            declared
            and self.model == "m0"
            and name == "massage_all_0"
            and detail == "Contract Test Bed does not support massage intensity."
        ):
            return "Emons has intensity 1 to 3. Off uses its own switch frame."
        return None


def _alarm(
    hour: int, minute: int, *days: int, wake: str = "massage", level: int = 1, enabled: bool = True
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": list(days),
                "wake_action": wake,
                "massage_intensity": level,
                "confirm_custom_position": wake != "massage",
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "emons" or route.variant not in ("m0", "m1", "m2"):
        return None
    motors = 2 if route.variant == "m2" else 3
    props = route.layout.get("properties", {})
    if (
        route.entry_data.get("emons_confirmed_address") != "AA:BB:CC:DD:EE:FF"
        or route.entry_data.get("motor_count", motors) != motors
        or route.layout.get("services", {}).get(_SERVICE, ()).count(_WRITE) != 1
        or "write-without-response"
        not in props.get(_WRITE, props.get("*", ("write-without-response",)))
    ):
        return None
    key = "both_up" if route.variant == "m2" else "head_up"
    extra: dict[str, Description] = {}
    if route.variant == "m0":
        extra.update(
            {
                "alarm:morning": _alarm(11, 30, 0),
                "alarm:noon": _alarm(12, 0, 6),
                "alarm:afternoon": _alarm(12, 1, 1, level=2),
                "alarm:memory_a": _alarm(12, 30, 3, wake="memory_1"),
                "alarm:memory_b": _alarm(21, 40, 4, 6, wake="memory_2"),
                "alarm:after_midnight": _alarm(0, 30, 5),
                "alarm:disable": _alarm(23, 50, 2, level=3, enabled=False),
                "massage:choose_intensity": method("set_massage_intensity", "all", 2),
            }
        )
    extra["fault:link_loss"] = method("hold_control", key, 1200)
    extra["after_reconnect:move"] = method("move_back_down")
    if route.variant == "m0":
        extra["after_reconnect:massage"] = set_value("switch", "emons_massage", True)
        extra["after_reconnect:timer"] = method("set_massage_timer", 20)
    extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(
        _Receiver(route.variant),
        lease_control=key,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=450,
    )
