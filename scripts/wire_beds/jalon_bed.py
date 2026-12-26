"""OkinComfortBed II 1.4, com.ore.jalon.neworebeding_android, 2026-11-10 queue001.

Use this app's repaired ANALYSIS.md and java-vectors.tsv. The layout changes
the available motors, never the model byte. Initial light state, timer cycle,
report timing/fragmentation, ATT mode and the link fault are synthetic.
E-NOTIFY/E-PARSER report only a timer indicator and light, with no position,
alarm readback, acknowledgement or proof of the effect of a held preset.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_TX_SERVICE = "0000ffe5-0000-1000-8000-00805f9b34fb"
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"

# E-SELECT/E-MOTOR. The headrest and waist each add a separate pair.
_BASE = {1, 2, 4, 8}
_MOTORS = {
    "20": _BASE,
    "30": _BASE | {16, 32},
    "31": _BASE | {64, 128},
    "40": _BASE | {16, 32, 64, 128},
}
_FLAT = 0x08000000
_PRESETS = {_FLAT, 0x1000, 0x2000, 0x4000, 0x8000, 0x10000, 0x40000, 0x08001000}
_TIMER = 0x200
_LIGHT = 0x20000
_UTILITY = {0x100, _TIMER, 0x400, 0x800, _LIGHT, 0x10000000}


class JalonBed:
    """The single GATT link and the receiver's current gesture."""

    loss_deadline_ms = 107  # A 7 ms clock write followed by the 100 ms delay.

    def __init__(self, layout: str) -> None:
        self.motors = _MOTORS[layout]
        self.subscribed = False
        self.light = False
        self.timer = 0
        self.reported = False
        # Classification runs after the session, including its later reports.
        self.unreported_toggle = False
        self.clock: datetime | None = None
        self.alarm: bytes | None = None
        self.lost_after_clock = False
        self._reset_gesture()

    def _reset_gesture(self) -> None:
        self.key = self.repeats = self.stops = self.alarm_writes = 0
        self.synced_at: int | None = None

    def _finish(self) -> None:
        # A direct STOP can add its own three releases after motor cleanup.
        if self.key in self.motors and self.stops not in (3, 6):
            raise ValueError("Jalon motor missing three releases")
        if self.key in _UTILITY and (self.repeats, self.stops) != (3, 2):
            raise ValueError("Jalon utility needs three presses and two releases")
        if self.key in _PRESETS and self.stops:
            if self.stops != 1 or self.repeats not in ((2, 3) if self.key == _FLAT else (3,)):
                raise ValueError("Jalon preset tap burst")
        if self.alarm_writes and (self.stops != 1 or self.alarm_writes != (1 if self.alarm else 2)):
            raise ValueError("Jalon alarm requires one release after set or double disable")
        self._reset_gesture()

    def _utility(self, notify: Notify) -> None:
        if self.key == _LIGHT:
            self.light = not self.light
            # Keep the blind toggle and guarded on/off probes before the first status.
            if not self.reported:
                self.unreported_toggle = True
                return
        elif self.key == _TIMER:
            self.timer = (self.timer + 1) % 4
        else:
            return
        self.reported = True
        # E-PARSER: signed >> 6. C0 is -1, not a selected light.
        light = 0x40 if self.light else 0xC0
        if self.key == _LIGHT:
            notify(_RX, bytes(13) + bytes((light, self.timer, 0)))
        elif self.timer == 2:
            # E-NOTIFY: an F4 FE 16 prefix and its short tail form a 23-byte report.
            notify(_RX, b"\xf4\xfe\x16" + bytes(15) + bytes((light, 0xF2)))
            notify(_RX, bytes(3))
        else:
            notify(_RX, bytes(7) + bytes((light, self.timer, 0)))

    def _control(self, key: int, notify: Notify) -> None:
        if key == 0:
            self.stops += 1
            if self.key in _UTILITY and self.stops == 2:
                if self.repeats != 3:
                    raise ValueError("Jalon incomplete utility burst")
                self._utility(notify)
            return
        if key not in self.motors and key not in _UTILITY and key not in _PRESETS:
            raise ValueError("Jalon key unavailable on this layout")
        if self.key in _PRESETS and self.stops == 1 and key == 1:
            # A released preset can be followed by a Back up interrupt.
            self._finish()
        elif self.key:
            if self.key != key or self.stops:
                raise ValueError("Jalon changed key within a gesture")
        elif self.stops != (3 if key in self.motors else 0):
            raise ValueError("Jalon requires three STOPs before motor movement only")
        self.key = key
        self.repeats += 1
        self.stops = 0

    def _schedule(self, data: bytes, now_ms: int) -> None:
        hour, minute, days, mode = data[3:7]
        if any(data[7:15]) or self.stops:
            raise ValueError("Jalon supports one alarm row before release")
        if not any(data[3:7]):
            if self.synced_at is not None or self.alarm_writes >= 2:
                raise ValueError("Jalon disable has no preceding clock")
            self.alarm = None
        else:
            if self.synced_at is None or now_ms - self.synced_at < 100 or self.alarm_writes:
                raise ValueError("Jalon alarm requires a clock then a 100 ms delay")
            if (
                hour > 23
                or minute > 59
                or mode not in (0, 9, 0x11, 0x13)
                or not days & 0x7F
                or (days < 128 and days.bit_count() != 1)
            ):
                raise ValueError("Jalon alarm time, weekday or wake mode")
            self.alarm = data[3:7]
        self.alarm_writes += 1

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if (service, uuid) not in {(_TX_SERVICE, _TX), (_RX_SERVICE, _RX)}:
            raise ValueError("Jalon requires FFE9 under FFE5 and FFE4 under FFE0")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._finish()
        elif action == "disconnect":
            self.lost_after_clock = self.synced_at is not None and not self.alarm_writes
            self.reported = self.subscribed = False
            self._reset_gesture()
        elif action == "subscribe" and uuid == _RX and not self.subscribed:
            self.subscribed = True
        elif action != "write" or uuid != _TX or not self.subscribed:
            raise ValueError("Jalon expects FFE4 subscription and FFE9 writes")
        elif sum(data) & 255 != 255:
            raise ValueError("Jalon complement checksum")
        elif len(data) == 9 and data[:3] == b"\xe6\xfe\x16" and data[7] == 0:
            self._control(int.from_bytes(data[3:7], "little"), notify)
        elif len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
            self.synced_at = now_ms
        elif len(data) == 16 and data[:3] == b"\xed\x80\x03":
            self._schedule(data, now_ms)
        else:
            raise ValueError("Jalon unexpected frame or nonzero model")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in {"head_up", "head_down"}
            and 16 not in self.motors
            and (error, detail) == ("ValueError", "This bed has no such motor")
        ):
            return "E-SELECT: only layouts 30 and 40 have the separate headrest motor."
        if (
            not declared
            and name in {"lights_on", "lights_off"}
            and self.unreported_toggle
            and (error, detail)
            == ("ValueError", "Jalon light state is unknown; use the light toggle")
        ):
            return "E-MASSAGE: only a toggle exists. No E-PARSER light report has arrived yet."
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_after_clock
            and (error, detail)
            == ("ConnectionError", "Jalon session ended before scheduled alarm write")
        ):
            return "The injected disconnect after clock sync prevents a stale alarm and STOP."
        return None


def _alarm(
    hour: int, minute: int, days: tuple[int, ...], action: str, *, enabled: bool = True
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": list(days),
                "wake_action": action,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    layout = str(route.entry_data.get("product_type", "40"))
    if route.bed_type != "jalon_bed" or layout not in _MOTORS:
        return None
    extra = {
        "light:off": method("lights_off"),
        "light:on": method("lights_on"),
        "light:already_on": method("lights_on"),
        "timer:next": press("jalon_massage_timer"),
        "alarm:workdays": _alarm(7, 30, (0, 1, 2, 3, 4), "memory_1"),
        "alarm:daily": _alarm(23, 59, tuple(range(7)), "memory_2"),
        "alarm:sunday": _alarm(6, 0, (6,), "massage"),
        "alarm:once": _alarm(2, 45, (), "none"),
        "alarm:disable": _alarm(0, 0, (), "none", enabled=False),
    }
    interrupt = route.receiver_options.get("interrupt_alarm", False)
    if interrupt:
        extra["fault:link_loss"] = extra["alarm:workdays"]
        extra["after_reconnect:alarm"] = extra["alarm:workdays"]
    extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(
        JalonBed(layout), renew=(1200, 800), extra=extra, loss_after_ms=50 if interrupt else None
    )
