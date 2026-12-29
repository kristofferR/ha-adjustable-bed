"""EasyCtrl V1.3–1.4, com.ykd.newuieasyc, A95-F1 and A488 E-B325/E-LED-STATE.

The initial LED state, the query reply on RX at write completion,
the GATT property combinations and the link drop are synthetic.
The model tracks command targets and timers, without inferring position,
physical completion, a watchdog, or an alarm acknowledgement.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts import wire_calls

from . import Notify, Recipe, Route
from .cheerssleep import P1_AXES, RX, TX, SynData, p1_fields, select_route

# E-ORDERS: OrderUtil channels and the final graphic order selected by BDUtils.
_CHANNELS = (
    *P1_AXES,
    (0x10D, 0x10E, 0x10C),
    (0x114, 0x115, 1),
    (0x118, 0x119, 1),
)
_LAYOUTS = {
    "": (14, 16, 123, 300, 1077),
    "back_head legs": (100, 101, 102, 115, 124, 220, 301, 310),
    "back legs head": (103, 104, 105, 116),
    "back_head legs middle": (106, 107, 108, 117, 302),
    "both_backs right_back legs left_back": (109, 110, 111, 118),
    "back legs head middle": (112, 113, 114, 303),
    "left_head right_head": (119, 311),
    "left_back_head left_legs right_back_head right_legs both_back_head both_legs": (121,),
    "left_back left_legs right_back right_legs": (312,),
    "back legs": (324, 325),
    "seat_1 seat_2 seat_3 seat_4": (1091, 1102),
}


def _axes(others: str) -> dict[str, tuple[int, int, int]]:
    names = ("all", *others.split())
    indices = (0, 5, 1, 2, 3) if others.startswith("both_backs ") else range(len(names))
    return {name: _CHANNELS[index] for name, index in zip(names, indices, strict=True)}


_MOTION_LAYOUTS = {model: _axes(axes) for axes, models in _LAYOUTS.items() for model in models}
_STORAGE = {14, 16, 123}
_NO_MEMORY = _STORAGE | {119, 1102}
_NO_ALARM = _STORAGE | {1077, 1091, 1102}
_RGB = {100, 101, 103, 104, 106, 107, 109, 110, 112, 113, 121, 310, 324}
_MASSAGE = {100, 103, 106, 109, 112, 115, 116, 117, 118, 121, 124, 310, 312}
_STREAM = _RGB | {124, 312, 325}
_LIGHT_STATUS = {324, 325}
_LIGHT = _RGB | {124, 325}
_SHORT_LATCH = {102, 105, 108, 111, 114, 115, 116, 117, 118, 119, 220}
_KEEP = _STREAM | {301, 302, 303, 311, 1077, 1091, 1102}
_PRESET_CODES = {"anti_snore": 0x301, "tv": 0x302, "zero_g": 0x303}
_THREE_PRESETS = set(range(100, 119)) | {121, 124, 220, 310, 312, 325}
_CONTROL_ERROR = "Choose a control, value and duration supported by this EasyCtrl model."
_ALARM_REPEAT_ERROR = "Choose at least one repeat day for the EasyCtrl wake alarm."


@dataclass(frozen=True)
class Schedule:
    deadline_ms: int
    action: int


class EasyCtrl(SynData):
    loss_deadline_ms = 200  # Two 100 ms intervals, independent of ATT latency.

    def __init__(self, model: int, *, tx_notify: bool = False, led_on: bool = False) -> None:
        self.model = model
        self.axes = _MOTION_LAYOUTS[model]
        self.motion = {code: stop for up, down, stop in self.axes.values() for code in (up, down)}
        self.stop_count = 1 if model in _STORAGE else 3
        self.notifications = (RX, TX) if tx_notify else (RX,)
        self.subscribed = 0
        self.lost_during_hold = False
        self.sequence = 1
        self.cached_code = 0
        self.held: int | None = None
        self.tap_started = 0
        self.last_movement = 0
        self.release: list[int] = []
        self.stop_code = 0
        self.cached_release = False
        self.keep: list[int] = []
        self.light_on = led_on
        self.color = 0xFFFFFF80
        self.saved_color = self.color
        self.light_delay: int | None = None
        self.massage: tuple[int, int] | None = None
        self.power = dict.fromkeys((0x210, 0x211, 0x212), 5)
        self.swing = False
        self.swing_level_delta = 0
        self.swing_minutes = 0
        self.pending_schedule: tuple[int, int, int] | None = None
        self.wake: Schedule | None = None
        self.sleep: Schedule | None = None
        self.memory: dict[int, int | None] = {}
        self.target: int | None = None

    @property
    def presets(self) -> tuple[int, ...]:
        if self.model == 324:
            return (0x303,)
        if self.model in _THREE_PRESETS:
            return (0x301, 0x302, 0x303)
        return ()

    @property
    def slots(self) -> int:
        if self.model == 325:
            return 1
        return 0 if self.model in _NO_MEMORY else 3 if self.model in {312, 324} else 2

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._boundary(now_ms)
        elif action == "subscribe":
            if (
                self.subscribed == len(self.notifications)
                or uuid != self.notifications[self.subscribed]
            ):
                raise ValueError("Expected the EasyCtrl status role before the optional writer")
            self.subscribed += 1
        elif action == "disconnect":
            self.lost_during_hold = self.model in _LIGHT_STATUS and self.held == 0x101
            self.held, self.subscribed = None, 0
        elif action == "write" and uuid == TX and self.subscribed == len(self.notifications):
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected EasyCtrl GATT operation {action} on {uuid}")
        return b""

    def _boundary(self, now: int) -> None:
        if self.keep:
            raise ValueError("incomplete EasyCtrl KEEP burst")
        if self.held is not None:
            # Bed5, Bed8 and two-head have no release on a short Flat tap.
            if self.held != 0x111 or self.model not in _SHORT_LATCH or now - self.tap_started > 400:
                raise ValueError("EasyCtrl gesture crossed its boundary without STOP")
            self.held = None
        if self.release and len(self.release) != self.stop_count:
            raise ValueError("incomplete EasyCtrl release burst")
        if self.pending_schedule or self.light_delay is not None:
            raise ValueError("incomplete EasyCtrl setting")
        self.release.clear()
        self.cached_release = False
        if self.massage is not None and now >= self.massage[1]:
            self.massage = None

    def _write(self, data: bytes, now: int, notify: Notify) -> None:
        serial, pid, code, value = p1_fields(data)
        if 0 < len(self.release) < self.stop_count and (pid, code, value) != (1, self.stop_code, 0):
            raise ValueError("incomplete EasyCtrl release burst")
        if self.keep and (pid, code, value) != (1, 3, 0):
            raise ValueError("incomplete EasyCtrl KEEP burst")
        if self.held is not None and (
            pid != 1 or value or code not in (self.held, self.motion[self.held], 3)
        ):
            raise ValueError("Expected a refresh or the held motor's release")
        if self.pending_schedule and (pid, code) != (1, self.pending_schedule[0] + 1):
            raise ValueError("Expected the EasyCtrl timer action")
        if self.light_delay is not None and (pid, code) != (1, 0x50F):
            raise ValueError("Expected the EasyCtrl RGB save")
        if self.model in _LIGHT_STATUS and (serial, pid, code, value) == (0, 2, 0x305, 0):
            notify(RX, b"\x00\x82\x05\x03" + bytes((self.light_on, 0, 0, 0)))
            return
        if self.model in _RGB and (serial, pid, code, value) == (0, 3, 0x1101, 10):
            self.light_delay = now
            return
        if pid != 1:
            raise ValueError(f"unsupported EasyCtrl PID or parameter {data.hex()}")
        motor = value == 0 and (
            code in self.motion or code in {1, 3} or code in self.motion.values()
        )
        cached = motor and self._cached_motor(code)
        expected = (
            self.sequence if cached and code == self.cached_code else (self.sequence + 1) % 256
        )
        if serial != expected:
            raise ValueError(f"wrong EasyCtrl serial for {code:04x}: {serial}, expected {expected}")
        if motor:
            self._motor(code, now, cached=cached)
        else:
            self._control(code, value, now)
        self.sequence = serial
        if cached:
            self.cached_code = code

    def _cached_motor(self, code: int) -> bool:
        if code == 3:
            return True
        if code in self.motion:
            return self.model in _STREAM
        if self.held is None:
            return 0 < len(self.release) < self.stop_count and self.cached_release
        return self.model in _STREAM and (self.held != 0x111 or self.model in (324, 325))

    def _motor(self, code: int, now: int, *, cached: bool) -> None:
        if code in self.motion:
            if self.held is not None:
                if self.model not in _STREAM or now - self.last_movement != 100:
                    raise ValueError("unexpected EasyCtrl motor refresh")
            else:
                self.tap_started = now
            self.held, self.last_movement = code, now
            self.target = code
            return
        if code == 3:
            if (
                self.model not in _KEEP
                or self.held != 0x111
                or (not self.keep and now - self.tap_started > 400 + 50)
            ):
                raise ValueError("EasyCtrl KEEP is unavailable for this gesture")
            if now - (self.keep[-1] if self.keep else self.last_movement) < 50:
                raise ValueError("EasyCtrl KEEP must be delayed by at least 50 ms")
            self.keep.append(now)
            if len(self.keep) == 3:
                self.held = None
                self.keep.clear()
            return
        if len(self.release) == self.stop_count:
            self.release.clear()  # A separate explicit STOP after command cleanup.
        if self.model == 325 and self.held is None and not self.release and code == 1:
            # The graphic selection uses one uncached global STOP outside a press.
            return
        if not self.release and self.held is None and code != 1:
            raise ValueError("Unexpected EasyCtrl axis STOP without a press")
        if self.release and now - self.release[-1] != 20:
            raise ValueError("EasyCtrl STOP burst must be spaced at 20 ms")
        self.held, self.stop_code = None, code
        self.release.append(now)
        self.cached_release = cached

    def _control(self, code: int, value: int, now: int) -> None:
        if code in self.presets and value == 0:
            self.target = code
        elif 0x310 <= code < 0x310 + self.slots * 2 and value == 0:
            slot = (code - 0x310) // 2 + 1
            if code % 2:
                self.target = self.memory.get(slot)
            else:
                self.memory[slot] = self.target
        elif (
            code in {0x380, 0x390, 0x391}
            and value == 0
            and (code == 0x380 and self.model in {124, 312, 324, 325} or self.model == 312)
        ):
            self.target = code
        elif not (
            self.model in _MASSAGE
            and self._massage(code, value, now)
            or self.model == 124
            and value == 0
            and self._swing(code)
            or self._light(code, value, now)
            or self.model not in _NO_ALARM
            and self._schedule(code, value, now)
        ):
            raise ValueError(
                f"EasyCtrl model {self.model} has no command {code:04x} with parameter {value}"
            )

    def _massage(self, code: int, value: int, now: int) -> bool:
        if code == 0x200 and value == 0:
            self.massage = None
        elif 0x201 <= code <= 0x209 and value in {600, 1200, 1800}:
            self.massage = (code, now + value * 1000)
        elif code in self.power and value in {5, 8, 10}:
            self.power[code] = value
        else:
            return False
        return True

    def _swing(self, code: int) -> bool:
        if code in {0x260, 0x26F}:
            self.swing = code == 0x26F
        elif code in {0x268, 0x269}:
            self.swing_level_delta += 1 if code == 0x268 else -1
        elif 0x26C <= code <= 0x26E:
            self.swing_minutes = (code - 0x26B) * 10
        else:
            return False
        return True

    def _light(self, code: int, value: int, now: int) -> bool:
        if code == 0x501 and self.model in _LIGHT | {14}:
            if (
                self.model == 14 and value != 0
                or self.model in {124, 325} and value != 0xFFFFFF80
            ):
                return False
            self.light_on, self.color = True, value
        elif code == 0x500 and self.model in _LIGHT and value == self.color:
            self.light_on = False
        elif code == 0x50F and self.model in _RGB and value == self.color:
            if (
                self.light_delay is None
                or now - self.light_delay < 120
                or self.model == 324
                and not self.light_on
            ):
                raise ValueError("EasyCtrl RGB save must follow the delay setting")
            self.saved_color, self.light_delay = value, None
        else:
            return False
        return True

    def _schedule(self, code: int, value: int, now: int) -> bool:
        if (code == 0x410 and value < 86_400) or (
            code == 0x441 and 60 <= value <= 7200 and not value % 60
        ):
            self.pending_schedule = (code, now, now + value * 1000)
        elif code in {0x411, 0x442}:
            pending = self.pending_schedule
            delay = 200 if self.model == 325 and code == 0x411 else 150
            if pending is None or pending[0] != code - 1 or now - pending[1] < delay:
                raise ValueError("EasyCtrl action must follow its countdown")
            min_mask = 0 if self.model == 325 else 1
            if code == 0x411 and min_mask <= value >> 8 < 128 and value & 0xFF in {0, 1, 2, 4}:
                self.wake = Schedule(pending[2], value)
            elif code == 0x442 and value == 3:
                self.sleep = Schedule(pending[2], value)
            else:
                return False
            self.pending_schedule = None
        elif code == 0x412 and value == 0:
            self.wake = None
        elif code == 0x443 and value == 0:
            self.sleep = None
        else:
            return False
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_during_hold
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "Serial/PID physical session changed")
        ):
            return "The link dropped between back motor refreshes."
        if (
            declared
            and self.model not in _NO_ALARM
            and self.model != 325
            and (name, error, detail)
            == (
                "alarm:never_repeat",
                "ServiceValidationError",
                _ALARM_REPEAT_ERROR,
            )
        ):
            return "The wake-up screen refuses an enabled alarm with repeat set to Never."
        if declared:
            return None
        if (error, detail) == ("ValueError", "This memory slot is unavailable"):
            if not self.slots and name in {"memory_program_1", "memory_recall_1"}:
                return "This model has no memory buttons."
            return None
        if (error, detail) != ("ServiceValidationError", _CONTROL_ERROR):
            return None
        key, _, direction = name.rpartition("_")
        if direction in {"up", "down"} and key in {"back", "head", "feet", "legs"}:
            axis = "legs" if key == "feet" else key
            if axis not in self.axes and not (key in {"back", "head"} and "back_head" in self.axes):
                if any(candidate.endswith(f"_{axis}") for candidate in self.axes):
                    return f"This model exposes {axis} through side-specific controls."
                return f"This model has no standalone {axis} control."
        if name.startswith("preset_"):
            preset = name.removeprefix("preset_")
            if preset in _PRESET_CODES and _PRESET_CODES[preset] not in self.presets:
                return "This model has no button for that position preset."
        if name == "preset_flat" and self.model in _STORAGE:
            return "The storage-bed screen has open, close and STOP, with no Flat preset."
        if name == "light_color" and self.model not in _RGB:
            return "This model has no RGB settings."
        if name == "lights_on" and self.model not in _LIGHT | {14}:
            return "This model has no light control."
        if name == "lights_off" and self.model not in _LIGHT:
            return (
                "Model 14 provides light on only."
                if self.model == 14
                else "This model has no light control."
            )
        if name == "massage_off" and self.model not in _MASSAGE:
            return "This model has no massage controls."
        return None


def _alarm(
    wake_action: str, massage: bool, *, enabled: bool = True, weekdays: tuple[int, ...] = (0, 3)
) -> wire_calls.Description:
    return wire_calls.method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 2,
                "minute": 40,
                "weekdays": list(weekdays),
                "wake_action": wake_action,
                "massage": massage,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    selected = select_route(route, "easyctrl", _MOTION_LAYOUTS)
    if selected is None:
        return None
    model, tx, rx = selected
    signal = {"notify", "indicate"}
    if "write-without-response" not in tx or not (rx & signal):
        return None
    extra = {}
    if model not in _NO_ALARM:
        disable = _alarm("none", False, enabled=False)
        extra = {
            # V8's 0x55 day mask at the first instant on the corrected route.
            "alarm:both": _alarm(
                "backrest", True, weekdays=(0, 2, 4, 5) if model == 300 else (0, 3)
            ),
            "alarm:motor": wire_calls.steps(disable, _alarm("backrest", False)),
            "alarm:massage": wire_calls.steps(disable, _alarm("none", True)),
            "alarm:quiet": wire_calls.steps(disable, _alarm("none", False)),
            "alarm:disable": disable,
            ("alarm:without_weekdays" if model == 325 else "alarm:never_repeat"): _alarm(
                "none", False, weekdays=()
            ),
            "sleep:max_duration": wire_calls.steps(
                wire_calls.set_value("number", "easyctrl_sleep_minutes", 120),
                wire_calls.set_value("switch", "easyctrl_sleep", True),
                wire_calls.set_value("switch", "easyctrl_sleep", False),
            ),
        }
    if model == 325:
        extra["motion:all_up"] = wire_calls.timed_move("all", True, 230)
        extra["motion:long_flat"] = wire_calls.timed_move("all", False, 450)
    if model not in _STORAGE:
        extra["flat:explicit_stop"] = wire_calls.steps(
            wire_calls.method("preset_flat"), wire_calls.method("stop_all")
        )
    if model in _MASSAGE:
        extra["massage_timer_0"] = wire_calls.method("set_massage_timer", 0)
        for zone in ("head", "all", "foot"):
            key = f"easyctrl_{zone}_power"
            extra[f"number:{key}=2"] = wire_calls.set_value("number", key, 2)
    if model in _RGB:
        extra["light_color_with_level"] = wire_calls.method(
            "set_light_color_with_level", {"tuple": [18, 52, 86]}, 120
        )
    drop_hold = route.receiver_options.get("drop_hold") is True
    if drop_hold:
        extra["light:off_before_loss"] = wire_calls.method("lights_off")
        extra["fault:link_loss"] = wire_calls.method("hold_control", "back_up", 1000)
        extra["after_reconnect:light"] = wire_calls.method("lights_on")
    return Recipe(
        EasyCtrl(
            model, tx_notify=bool(tx & signal), led_on=route.receiver_options.get("led_on") is True
        ),
        # A95-F1 V12–V15 specify the initial serial and no intervening command.
        first_command="preset_flat" if model == 300 else None,
        timed_lease=True,
        renew=(1200, 800),
        loss_after_ms=155 if drop_hold else None,
        extra=extra,
        observe_after_notify=("status",) if model in _LIGHT_STATUS else (),
    )
