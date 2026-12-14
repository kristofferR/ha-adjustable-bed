"""Hestia Motion 1.2 (3) and ComfortBase 1.2.3 (6), com.ore.yorkfeng.

The Hestia Motion P1 report (E04–E12) and corrected ComfortBase A118
report (E03, E07–E13) independently give the same 28 keys. The alternate
pair, light gate, massage gestures and RTC options depend on the app.
FFE4 is opaque, so there is no simulated feedback, travel or acknowledgement.
Containing services, ATT properties, address and link interruption are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = ("hestia_motion", "comfortbase_ore")
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_DIRECTIONS = (1, 2, 4, 8, 5, 10)
_NO_LIGHT = ("1", "4")  # Ascend and KD400


class Hestia:
    """Check gesture boundaries, including the separate preset-cancel latch."""

    loss_deadline_ms = 207  # First write, refresh wait and attempted release.

    def __init__(self, model: str | None, *, notify: bool = True) -> None:
        self.model = model  # None is the fixed Hestia Motion remote.
        self.notify = notify
        self.direction = 0
        self.last_key_ms = 0
        self.preset = 0
        self.awaiting_intensity = False
        self.interrupted = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.direction or self.awaiting_intensity:
                raise ValueError("missing movement release or massage intensity")
        elif action == "disconnect":
            self.interrupted = self.direction == 1
            self.direction = 0
            self.awaiting_intensity = False
            if self.model is None:
                self.preset = 0
        elif action == "subscribe" and uuid == _RX and self.notify:
            pass  # Raw logging only.
        elif action == "write" and uuid == _TX:
            if data[1:3] != b"\xfe\x16" or sum(data) % 256 != 255:
                raise ValueError("invalid frame header or checksum")
            if len(data) == 8 and data[0] == 0xE5 and data[4:6] == b"\0\0":
                self._key(data[3], data[6], now_ms)
            elif (
                len(data) == 13
                and data[0] == 0xEA
                and not self.direction
                and not self.awaiting_intensity
            ):
                self._alarm(data)
            else:
                raise ValueError("unexpected frame or interrupted gesture")
        else:
            raise ValueError(f"unexpected {action} on {uuid}")
        return b""

    def _key(self, group: int, value: int, now_ms: int) -> None:
        if self.direction and (group or value not in (0, self.direction)):
            raise ValueError("expected the same direction or motor release")
        if self.awaiting_intensity and not (group == 0x10 and value in range(0x10, 0x14)):
            raise ValueError("expected intensity after wave")
        if (self.direction or self.awaiting_intensity) and now_ms - self.last_key_ms < 100:
            raise ValueError("gesture interval below 100 ms")
        if group == 0 and value in (0, *_DIRECTIONS):
            self.direction = value
        elif group == 0x21 and value in (0, 1, 2, 3, 4, 6):
            if value and value == self.preset:
                raise ValueError("a repeated preset must send preset cancel")
            self.preset = value
        elif group == 0x21 and value in (0x14, 0x16):
            pass  # Long-click save does not select the preset.
        elif group == 0x31 and value in (0, 1) and self.model not in _NO_LIGHT:
            pass
        elif group == 0x10 and value in range(0x20, 0x24):
            # Only ComfortBase also sends wave and intensity as individual edits.
            self.awaiting_intensity = self.model is None
        elif group == 0x10 and value in range(0x10, 0x14):
            if self.model is None and not self.awaiting_intensity and value != 0x10:
                raise ValueError("Hestia Motion requires wave before intensity")
            self.awaiting_intensity = False
        elif group != 0x10 or value not in (0x30, 0x31, 0x32):
            raise ValueError("unknown key for this remote")
        self.last_key_ms = now_ms

    def _alarm(self, data: bytes) -> None:
        second, minute, hour, wake_min, wake_hour, intensity, wave, timer, memory = data[3:-1]
        if second > 59 or minute > 59 or hour > 23:
            raise ValueError("invalid local RTC")
        if data[6:-1] == b"\xff" * 6:
            return
        if wake_min > 59 or wake_hour > 23 or memory not in (4, 6, 255):
            raise ValueError("invalid alarm time or wake position")
        if data[8:11] == b"\xff" * 3:
            return
        # Hestia can enable enhancement at zero intensity. ComfortBase cannot.
        if not (
            (intensity in (0x11, 0x12, 0x13) or self.model is None and intensity == 255)
            and wave in range(0x20, 0x24)
            and timer in range(0x30, 0x33)
        ):
            raise ValueError("invalid enhancement options")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.model in (None, "0")
            and self.interrupted
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link drops after the first back-up key, before refresh or release."
        if (
            not declared
            and self.model in _NO_LIGHT
            and name in ("lights_on", "lights_off", "lights_toggle")
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support under-bed lights."
        ):
            return "ComfortBase hides the light on Ascend and KD400."
        return None


def _alarm(intensity: int, *, enhancement: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": True,
                "hour": 6,
                "minute": 25,
                "weekdays": [],
                "wake_action": "memory_1",
                "massage": enhancement,
                "massage_intensity": intensity,
                "massage_duration": 30,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant not in (None, "auto"):
        return None
    roles = [char for chars in route.layout.get("services", {}).values() for char in chars]
    props = route.layout.get("properties", {})
    modes = {"write", "write-without-response"}.intersection(props.get(_TX, ()))
    rx = _RX in roles and bool({"notify", "indicate"}.intersection(props.get(_RX, ())))
    if roles.count(_TX) != 1 or not modes:
        return None
    motion = route.bed_type == "hestia_motion"
    model = None
    if motion:
        if not rx:
            return None
    else:
        model = route.entry_data.get("product_type")
        address = route.entry_data.get("address")
        peer = route.entry_data.get("comfortbase_ore_receiver")
        if (
            model not in ("0", "1", "2", "3", "4", "5")
            or len(modes) != 1
            or not isinstance(address, str)
            or not address
            or not isinstance(peer, str)
            or address.casefold() != peer.casefold()
        ):
            return None
    extra = {
        "memory:repeat_after_move": steps(
            method("preset_memory", 1), method("move_legs_up"), method("preset_memory", 1)
        ),
    }
    start = set_value("switch", "hestia_massage", True)
    if motion:
        for wave, intensity in ((0, 0), (1, 2), (2, 1)):
            extra[f"massage:level_{intensity}"] = steps(
                set_value("select", "hestia_wave", str(wave)),
                set_value("select", "hestia_intensity", str(intensity)),
                start,
            )
    else:
        # The ordinary number probes leave both settings at 3.
        extra["massage:level_2"] = steps(set_value("number", "comfortbase_ore_intensity", 2), start)
        extra["massage:wave_2"] = set_value("number", "comfortbase_ore_wave", 2)
    extra["alarm:memory_a"] = _alarm(2, enhancement=motion)
    extra["alarm:zero_intensity"] = _alarm(0, enhancement=motion)
    if model == "0":
        # A118 has sixteen ordered Massage On vectors, including intensity zero.
        for wave in range(4):
            actions = [set_value("number", "comfortbase_ore_wave", wave)]
            for level in range(4):
                actions.extend((set_value("number", "comfortbase_ore_intensity", level), start))
            extra[f"massage:start_wave_{wave}"] = steps(*actions)
    fault = motion or model == "0"
    if fault:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:back_up"] = method("move_back_up")
    extra["alarm:disable"] = set_value("switch", "hestia_alarm", False)
    return Recipe(
        Hestia(model, notify=rx),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=55 if fault else None,
    )
