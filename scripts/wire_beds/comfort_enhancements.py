"""Comfort Enhancements 1.0.3 (4), from the frozen com.okin.enhancements report.

Source: com.okin.enhancements-1.0.3-2026-11-03-bulk101-188-001/report,
with the work/report-continuation-001 alarm correction accepted by audit/round002. MyService's
FFE4 callback rejects every payload and the app proves no receiver reply
format. Model settled alarm inputs; the app's phone UI callback race does
not change their encoding.

The GATT service and properties, initial receiver state and accumulated
stroke time used for saved memories are synthetic. The parser tracks manual
and preset commands separately without asserting physical movement or latency.
A synthetic disconnect discards the unfinished gesture without saving a stroke.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_WRITER = "0000ffe9-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_WRITE_REQUIRED = "Comfort Enhancements requires an FFE9 characteristic with write support"
_MOTION = {1, 2, 4, 8, 0x10, 0x20}
_MASSAGE = {(0x10, 0x10): "head", (0x11, 0x10): "foot", (0x10, 0x20): "wave"}
_BUTTON_PREFIX = "comfort_enhancements_"

# Each listed MC2 action reaches ordinary FFE9 write selection. Keep the
# refusal specific to this property probe and these actions.
_MC2_WRITES = {
    "connect",
    "stop_all",
    "preset_flat",
    "preset_zero_g",
    "preset_tv",
    "memory_recall_1",
    "memory_recall_2",
    "memory_program_1",
    "memory_program_2",
    "lights_on",
    "lights_off",
    "massage_off",
    "massage_foot_toggle",
    "massage_head_toggle",
    "massage_mode_step",
    "sync_clock",
    "massage_timer_10",
    "massage_timer_20",
    "massage_timer_30",
    *(f"button:{_BUTTON_PREFIX}{key}" for key in ("quiet_sleep", "head_cycle", "foot_cycle")),
    *(
        f"{axis}_{action}"
        for axis in ("head", "back", "legs", "feet")
        for action in ("up", "down", "stop")
    ),
    "lumbar_stop",
    "bed_height_stop",
    *(
        f"cover:{axis}_{action}"
        for axis in ("back", "legs", "both")
        for action in ("open", "close", "stop")
    ),
    *(f"stop:{axis}_{action}" for axis in ("back", "legs", "both") for action in ("open", "close")),
}


class ComfortEnhancements:
    loss_deadline_ms = 307  # The second write fails at 207 ms, then release waits 100 ms.
    loss_write_count = 2

    def __init__(self, variant: str, *, refuses_wwr: bool) -> None:
        self.variant = variant
        self.refusal = (
            {"error": "ConnectionError", "detail": _WRITE_REQUIRED} if refuses_wwr else None
        )
        self.slots = (8, 9) if variant in ("mc2", "mc3") else (3,)
        self.motion: tuple[int, int] | None = None
        self.lost_moving = False
        self.last_stroke: tuple[int, int] | None = None
        self.motion_ms: dict[int, int] = {}
        self.preset: int | None = None
        self.memories: dict[int, dict[int, int]] = {}
        self.light = False
        self.massage = dict.fromkeys(_MASSAGE.values(), 0)
        self.timer_minutes = 0
        self.clock: tuple[int, int, int, int] | None = None
        self.alarm: tuple[int, int, int, bool, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if self.refusal:
            raise ValueError("GATT traffic on a refused Comfort Enhancements layout")
        if action == "disconnect":
            self.lost_moving = self.motion is not None and self.motion[0] == 1
            self.motion = None
            return b""
        if action == "subscribe" and uuid == _NOTIFY:
            return b""
        if action != "write" or uuid != _WRITER:
            raise ValueError(f"unexpected Comfort Enhancements GATT operation {action} {uuid}")
        if len(data) not in (8, 14) or data[1:3] != b"\xfe\x16" or sum(data) % 256 != 255:
            raise ValueError("invalid Comfort Enhancements frame")
        if data[0] in (0xE2, 0xEB):
            self._time(data)
        elif data[0] == 0xE5 and len(data) == 8:
            self._control(*data[3:7], now_ms)
        else:
            raise ValueError("unknown Comfort Enhancements frame")
        return b""

    def _control(
        self, group: int, reserved_a: int, reserved_b: int, value: int, at_ms: int
    ) -> None:
        if reserved_a or reserved_b:
            raise ValueError("nonzero reserved Comfort Enhancements control field")
        if group == 0x00 and (value == 0 or value in _MOTION):
            if self.motion is not None and self.motion[0] != value:
                direction, started = self.motion
                elapsed = at_ms - started
                self.last_stroke = (direction, elapsed)
                self.motion_ms[direction] = self.motion_ms.get(direction, 0) + elapsed
                self.motion = None
            if value and self.motion is None:
                self.motion = (value, at_ms)
        elif group == 0x01 and (0 <= value <= 4 or value in self.slots):
            self.preset = value or None
        elif group == 0x20 and value in self.slots:
            self.memories[value] = self.motion_ms.copy()
        elif self.variant != "mc3" and group == 0x31 and value in (0, 1):
            self.light = bool(value)
        elif self.variant != "mc3" and group == 0x10 and 0x30 <= value <= 0x32:
            self.timer_minutes = (value - 0x2F) * 10
        elif self.variant != "mc3" and (zone := _MASSAGE.get((group, value & 0xFC))):
            self.massage[zone] = value & 3
        else:
            raise ValueError(
                f"unsupported Comfort Enhancements {self.variant} control {group:02x}/{value:02x}"
            )

    def _time(self, data: bytes) -> None:
        clock_only = data[0] == 0xE2
        if len(data) != (8 if clock_only else 14):
            raise ValueError("wrong Comfort Enhancements time frame length")
        second, minute, hour = data[3:6]
        day = data[6 if clock_only else 8]
        if second > 59 or minute > 59 or hour > 23 or day > 6:
            raise ValueError("invalid Comfort Enhancements local clock")
        if not clock_only:
            wake_minute, wake_hour = data[6:8]
            day_mask, massage_a, massage_b, memory = data[9:13]
            if (*data[6:8], *data[9:13]) == (0xFF,) * 6:
                self.alarm = None
            elif (
                wake_minute > 59
                or wake_hour > 23
                or day_mask not in (1 << day, 1 << (day + 1) % 7)
                or (massage_a, massage_b) not in ((0, 0), (0x11, 0x33))
                or (memory != 0xFF and memory - 0xF0 not in self.slots)
            ):
                raise ValueError("invalid Comfort Enhancements alarm fields")
            else:
                self.alarm = (wake_hour, wake_minute, day_mask, bool(massage_a), memory)
        self.clock = (hour, minute, second, day)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_moving
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "Not connected to bed")
        ):
            return "The link dropped during back-up refresh, before the delayed manual STOP."
        if (
            self.refusal
            and self.variant == "mc2"
            and name in _MC2_WRITES
            and {"error": error, "detail": detail} == self.refusal
        ):
            return "MyService rejects FFE9 without PROPERTY_WRITE (0x08)"
        if error != "ValueError":
            return None
        for axis, variant in (("lumbar", "mc4"), ("bed_height", "mc5")):
            if (
                self.variant != variant
                and name in (f"{axis}_up", f"{axis}_down")
                and detail == f"This bed model has no {axis} control"
                and not declared
            ):
                return f"PositionsFragment exposes {axis} only on {variant.upper()}"
        if (
            self.variant in ("mc4", "mc5")
            and name == "preset_tv"
            and detail == "TV is only available on MC2/MC3"
            and not declared
        ):
            return "MemoryFragment offers the single Memory in place of TV on MC4/MC5"
        if self.variant == "mc3":
            if (
                not declared
                and name in ("lights_on", "lights_off")
                and detail == "MC3 has no light control"
            ):
                return "MC3 has no LightFragment page"
            if (
                declared
                and name
                in (
                    "massage_off",
                    "massage_foot_toggle",
                    "massage_head_toggle",
                    "massage_mode_step",
                )
                and detail == "MC3 has no massage page"
            ):
                return "MC3 has no MessageFragment page"
        return None


def _alarm(
    enabled: bool,
    *,
    hour: int = 6,
    minute: int = 45,
    wake_action: str = "none",
    massage: bool = False,
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "time_provided": True,
                "weekdays": [],
                "wake_action": wake_action,
                "massage": massage,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    variant = route.variant
    if route.bed_type != "comfort_enhancements" or variant not in ("mc2", "mc3", "mc4", "mc5"):
        return None
    properties = route.layout.get("properties", {})
    writer = properties.get(_WRITER, properties.get("*", ()))
    bed = ComfortEnhancements(
        variant, refuses_wwr="write-without-response" in writer and "write" not in writer
    )
    if bed.refusal:
        return Recipe(bed)
    extra = {
        "alarm:enabled_0645": _alarm(True, wake_action="memory_1", massage=True),
        "preset:repeat_flat": steps(method("preset_flat"), method("preset_flat")),
    }
    if variant in ("mc2", "mc3"):
        # Midnight has passed in both captures, so it names tomorrow.
        extra["alarm:memory_b"] = _alarm(True, hour=0, minute=0, wake_action="memory_2")
    extra["alarm:no_wake_action"] = _alarm(True, hour=6, minute=9)
    extra["alarm:disable"] = _alarm(False)
    if variant != "mc3":
        # Continue from the level-2 cycle buttons and wave-1 command in the original plan.
        extra["massage:level_1"] = steps(
            press(f"{_BUTTON_PREFIX}head_cycle"), press(f"{_BUTTON_PREFIX}foot_cycle")
        )
        extra["massage:wave_cycle"] = steps(*(method("massage_mode_step") for _ in range(3)))
    loss = route.receiver_options.get("link_loss") is True
    if loss:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back_down"] = method("move_back_down")
    return Recipe(bed, extra=extra, renew=(1300, 700), loss_after_ms=203 if loss else None)
