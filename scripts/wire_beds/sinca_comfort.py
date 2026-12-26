"""The Comfort Bed App 1.0.2 (5), com.okin.bedding.sincacomfortbed.

Corrected A44 ANALYSIS, FINAL-SCOPE and TX/RX vectors. Its GATT roles, clocks
and control envelopes match M Line's. Its image buttons run their key again every
200 ms while held (XCImageButtonState.touchAction 0x67838c), as M Line's do.
The massage cycles, metadata, history, response timing and link loss are
synthetic. The report calls the alarm setter broken, but setAlarm (0x61a058)
stores the looked-up number before it builds the frame. No motor position
reports are known.
"""

from dataclasses import dataclass

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route
from .mline import (
    HISTORY_ACK,
    HISTORY_ALL,
    HISTORY_NEW,
    VARIANTS,
    Receiver,
    control_word,
    select_link,
)

_MOTORS = {1, 2, 4, 8, 16, 32}
_PRESETS = {0x08000000, 0x2000, 0x8000, 0x4000, 0x1000, 0x10000, 0x40000}
_ALARM_OFF = bytes.fromhex("070500000000000000")
_OKIN_ALARM_OFF = bytes.fromhex("ed80030000000000000000000000008f")


@dataclass(kw_only=True)
class _Sinca(Receiver):
    loss_deadline_ms = 300  # Next refresh and the delayed Sleep release.
    head: int = 1
    foot: int = 2
    wave: int = 2
    timer: int = 2
    # Days, mode, hour, minute as the raw frame orders them. None is a cleared alarm.
    alarm: bytes | None = b""

    def _status(self, notify: Notify) -> None:
        if self.okin:
            # F4's wave byte follows a 20-byte FE 16 start and requires reassembly.
            data = bytearray(23)
            data[:3] = b"\xf4\xfe\x16"
            data[11], data[12], data[19], data[21] = (
                2 * self.head,
                2 * self.foot,
                self.timer,
                self.wave,
            )
            notify(self.link.rx, bytes(data[:20]))
            notify(self.link.rx, bytes(data[20:]))
            return
        data = self.sleep_status() if self.variant == "sleep" else bytearray(9)
        data[:2] = b"\xa5\x0b"
        duration = max(1, 600 * (self.timer - 1)) if self.timer else 0
        data[4:6] = duration.to_bytes(2, "little" if self.variant == "sleep" else "big")
        raw = (0, 1, 3, 4)
        data[6:9] = bytes((self.wave, raw[self.head], raw[self.foot]))
        notify(self.link.rx, bytes(data))

    def _alarm_reply(self) -> bytes:
        if self.alarm == b"":  # Stored before Home Assistant connected.
            mode = 17 if self.okin else 2 if self.variant == "smartsainuo" else 5
            self.alarm = bytes((0x85, mode, 7, 37))
        if self.okin:
            fields = self.alarm or bytes(4)
            return b"\xed\x80\x03" + fields[2:] + fields[:2]
        if self.alarm is None:
            return b"\xa5\x0c\x00"
        return b"\xa5\x0c\x0e\0" + self.alarm + b"\0\x01"

    def _set_alarm(self, data: bytes) -> None:
        if self.okin:
            if len(data) != 16 or sum(data) % 256 != 255 or data[7:15] != bytes(8):
                raise ValueError("Invalid Sinca alarm table")
            fields = data[5:7] + data[3:5]
        elif len(data) == 9 and data[6:] == b"\0\x01\x01":
            fields = data[2:6]
        else:
            raise ValueError("Invalid Sinca alarm frame")
        days, mode, hour, minute = fields
        if self.variant == "smartsainuo":
            minute = int(f"{minute:02x}")  # It takes the minute as decimal digits.
        modes = {
            "okin": (13, 17, 19, 9, 16, 14, 15),
            "smartsainuo": (1, 2, 3),
        }.get(self.variant, (1, 5, 6, 8, 4, 2, 3))
        if (
            mode not in modes
            or not days & 0x7F
            or (not days & 0x80 and days.bit_count() != 1)
            or hour > 23
            or minute > 59
        ):
            raise ValueError("Invalid Sinca alarm days, wake type or time")
        self.alarm = bytes((days, mode, hour, minute))

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        word = control_word(data, okin=self.okin)
        if not word:
            # Active zero masks release the press in Receiver. At idle the
            # identical OKIN packet is also the status request.
            if self.okin:
                self._status(notify)
            return
        if word == 0x20000:
            return  # One stateless light toggle, without release.
        if word in {16, 32} and self.product == "two":
            raise ValueError("Third actuator is unavailable on the two-motor layout")
        if word == 0x100:
            self.head = self.foot = int(not (self.head or self.foot))
        elif word == 0x800:
            self.head = (self.head + 1) % 4
        elif word == 0x400:
            self.foot = (self.foot + 1) % 4
        elif word == 0x200:
            self.timer = (self.timer + 1) % 5
        elif word == 0x10000000:
            self.wave = (self.wave + 1) % 5
        elif word not in _MOTORS and word not in _PRESETS:
            raise ValueError(f"Unknown Sinca control {word:08x}")
        # Massage buttons send once and only wait for the release.
        self.press(data, now_ms, 200 if word in _MOTORS or word in _PRESETS else None)

    def command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == b"\x00\xb0":
            # Settings entry sends this legacy probe even on the extended route.
            if not self.okin:
                self._status(notify)
        elif data == (b"\xe1\x80\x03\x9b" if self.okin else b"\x00\xc0"):
            notify(self.link.rx, self._alarm_reply())
        elif data == (_OKIN_ALARM_OFF if self.okin else _ALARM_OFF):
            self.alarm = None
        elif data.startswith(b"\xed\x80\x03" if self.okin else b"\x07\x05"):
            self._set_alarm(data)
        elif data in (HISTORY_NEW, HISTORY_ALL, HISTORY_ACK):
            self.history(data, now_ms, notify, idle_ms=2000, repeat_ms=100)
        elif self.variant == "sleep" and data in (b"\x01\xb2\x00", b"\x01\xb2\x01"):
            self.privacy = bool(data[2])
        elif self.variant == "sleep" and len(data) == 5 and data[:2] == b"\x04\x0b":
            mode, angle, position = data[2:]
            if (mode, angle, position) == (0, 0, 0) or (
                mode == 1 and position in (1, 2) and angle in (1, 3, 6)
            ):
                self.snore_angle = angle
            elif not (mode == 2 and angle == 1 and position in (1, 2)):
                raise ValueError("Invalid Sinca anti-snore setting")
        else:
            self._control(data, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost == bytes.fromhex("05020000000100")
            and (name, error) == ("fault:link_loss", "BedNotConnectedError")
        ):
            return "The link dropped with back-up held, before the next refresh and release."
        if error != "ServiceValidationError":
            return None
        if not declared and detail == (
            "Choose an available motor and a hold between 1 millisecond and 60 seconds."
        ):
            missing = {"two": ("neck", "lumbar"), "triple": ("lumbar",)}
            for axis in missing.get(self.product, ()):
                if name in {f"{axis}_up", f"{axis}_down"}:
                    return f"The {self.product} layout has no {axis} row in the app."
        if (
            declared
            and self.variant != "sleep"
            and name in {"settings:anti_snore", "settings:demo_anti_snore"}
            and detail == "This action is available only on the Sleep receiver."
        ):
            return "Automatic anti-snore settings and demonstrations require the Sleep classifier."
        if (
            declared
            and self.variant == "sleep"
            and name == "history:unconfirmed_all"
            and detail
            == (
                "This bed has report-length history. Confirm that the bed may mark those records as received."
            )
        ):
            return "The app waits for a history consumer before acknowledging report-length data."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "sinca_comfort" or route.variant not in VARIANTS:
        return None
    link = select_link(route)
    product = str(route.entry_data.get("product_type", "two"))
    if link is None or product not in ("two", "triple", "four", "unknown"):
        return None
    alarm = {
        "enabled": True,
        "hour": 7,
        "minute": 42,
        "weekdays": [0, 1],
        "wake_action": "memory_1",
        "reference_time": "local_start",
        "record_identity": None,
    }
    extra = {
        "alarm:weekdays": method("configure_alarm", {"alarm": alarm}),
        "alarm:one_shot": method(
            "configure_alarm",
            {"alarm": {**alarm, "hour": 2, "minute": 15, "weekdays": [], "wake_action": "zero_g"}},
        ),
        "alarm:disable": method("configure_alarm", {"alarm": {**alarm, "enabled": False}}),
        "stop:running_flat": steps(method("preset_flat"), method("stop_all")),
        "settings:anti_snore": method("set_anti_snore", True, 2, 6, demo=False),
        "settings:demo_anti_snore": method("set_anti_snore", True, 2, 1, demo=True),
    }
    if route.variant == "sleep":
        extra.update(
            {
                "settings:head_medium": method("set_anti_snore", True, 1, 3, demo=False),
                "settings:elevation_low": method("set_anti_snore", True, 2, 1, demo=False),
                "settings:demo_head": method("set_anti_snore", True, 1, 1, demo=True),
                "settings:anti_snore_off": method("set_anti_snore", False, 1, 1, demo=False),
                "history:new": method("consume_history", all_records=False, confirmed=False),
                "history:no_new": method("consume_history", all_records=False, confirmed=False),
                "history:unconfirmed_all": method(
                    "consume_history", all_records=True, confirmed=False
                ),
                "history:confirmed_all": method(
                    "consume_history", all_records=True, confirmed=True
                ),
            }
        )
    loss = route.receiver_options.get("loss_during_hold")
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after:reconnect"] = method("move_back_down")
    if route.variant == "sleep":
        extra["stop_after_demo"] = steps(
            method("set_anti_snore", True, 1, 1, demo=True), method("stop_all"),
        )
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        _Sinca(variant=route.variant, product=product, link=link),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=155 if loss else None,
        observe_after={
            "button:sinca_refresh_alarm": ("alarm_action", "alarm_repeat"),
            "button:sinca_disable_alarm": ("alarm_action", "alarm_repeat"),
        },
    )
