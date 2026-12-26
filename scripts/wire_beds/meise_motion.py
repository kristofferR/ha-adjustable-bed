"""meise.motion 1.0.3 (4), com.okin.meise.

RECHECK corrects the clock, alarm and release selectors. The December 3
COMMANDS and light correction define the keys. December 5 and 5b cover
history and the ignored FE 16 fragments. Metadata, settings, alarm replies,
history, timing of notifications and link loss are synthetic. The app has no
motor position feedback. Capture the HA motor/preset refresh intervals as
observed, without attributing periodic refresh to every app widget.
"""

from dataclasses import dataclass

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route
from .mline import HISTORY_ACK, HISTORY_ALL, HISTORY_NEW, Receiver, control_word, select_link

# Six-model lift and neck/lumbar always use raw frames, even on OKIN.
_LIFT = {bytes.fromhex("05020000005000"), bytes.fromhex("0502000000a000")}
_SIX_NECK_LUMBAR = {
    "sleep": {bytes.fromhex(f"0502{mask}00000000") for mask in ("e0", "60", "a0", "c0")},
    "okin": {bytes.fromhex(f"0502200000{mask}00") for mask in ("10", "20", "40", "80")},
}
_TV = bytes.fromhex("05020000400000")
_INTERRUPT = bytes.fromhex("05020000000300")
# HA matches the original M1, TV and ZG vectors. The Dec 3 addendum lists
# 05020000040000, 05020000440000 and 05020000140000 respectively. Its stated
# mask OR M1 recall would yield 05020001040000. No save success is inferred.
_OBSERVED_SAVES = {
    bytes.fromhex(frame) for frame in ("05020005000000", "05020004400000", "05020004100000")
}
_MASSAGE = {0x100, 0x02000000, 0x10000000, 0x0C00, 0x0200}


@dataclass(kw_only=True)
class _MeiseMotion(Receiver):
    loss_deadline_ms = 300
    light: bool
    massage: bool
    fragment: bool
    interrupt_at: int | None = None
    alarm: bytes = bytes(4)
    alarm_at: int | None = None

    @property
    def six(self) -> bool:
        return self.product == "six"

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" and self.interrupt_at is not None:
            raise ValueError("Incomplete meise.motion save sequence")
        if action == "disconnect":
            self.interrupt_at = None
        return super().respond(action, uuid, data, now_ms, notify)

    def command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.interrupt_at is not None:
            if data not in _OBSERVED_SAVES or now_ms - self.interrupt_at != 1000:
                raise ValueError("Invalid meise.motion save after interruption")
            self.interrupt_at = None
        elif self.six and data == _INTERRUPT:
            self.interrupt_at = now_ms
        elif self.six and (data in _LIFT or data in _SIX_NECK_LUMBAR[self.variant]):
            self.press(data, now_ms, 200)
        elif self.six and data == _TV:
            self.press(data, now_ms, 300)
        elif data.startswith((b"\x05\x02", b"\xe6\xfe\x16")):
            self._control(data, now_ms)
        elif data == b"\0\xb0":
            if self.variant == "sleep":
                if self.fragment:
                    # The assembled Dec 5b example keeps FE at byte 1. It must
                    # not be published as the A5 0B settings reply on the retry.
                    notify(self.link.rx, bytes.fromhex("a5fe160000000000000000000000000106000102"))
                    notify(self.link.rx, bytes.fromhex("31323334"))
                    self.fragment = False
                else:
                    notify(self.link.rx, bytes(self.sleep_status()))
        elif data == (bytes.fromhex("e180039b") if self.okin else b"\0\xc0"):
            if self.alarm_at is not None and now_ms - self.alarm_at < 300:
                raise ValueError("Alarm query before the meise.motion readback delay")
            # The alarm page consumes A5 0C 0E on either route, never ED.
            notify(self.link.rx, b"\xa5\x0c\x0e\0" + self.alarm + bytes((0, int(any(self.alarm)))))
        elif data.startswith(b"\xed\x80\x03" if self.okin else b"\x07\x05"):
            self._alarm(data)
            self.alarm_at = now_ms
        elif self.variant == "sleep" and data in (b"\x01\xb2\0", b"\x01\xb2\x01"):
            self.privacy = bool(data[2])
        elif self.variant == "sleep" and data in (HISTORY_NEW, HISTORY_ALL, HISTORY_ACK):
            self.history(data, now_ms, notify, idle_ms=1000, repeat_ms=107)
        elif self.variant == "sleep" and len(data) == 5 and data[:2] == b"\x04\x0b":
            enabled, level, position = data[2:]
            if data[2:] == bytes(3) or (enabled == 1 and position in (1, 2) and level in (1, 3, 6)):
                self.snore_angle = level
            elif enabled == 2 and level == 1 and position in (1, 2):
                self.press(data, now_ms, 307)
            else:
                raise ValueError("Invalid meise.motion anti-snore settings")
        else:
            raise ValueError(f"Unexpected meise.motion command {data.hex()}")

    def _control(self, data: bytes, now_ms: int) -> None:
        word = control_word(data, okin=self.okin)
        # A six-model tilt uses axis 4 on Sleep and 3 on other receivers.
        axes = {16, 32} if self.okin else {64, 128}
        if word in {1, 2, 4, 8} or word in (axes if self.six else {16, 32, 64, 128}):
            self.press(data, now_ms, 200)
        elif word in {0x08000000, 0x1000, 0x10000} or (not self.six and word in {0x8000, 0x40000}):
            self.press(data, now_ms, 300)
        elif word and not (word == 0x20000 and self.light or word in _MASSAGE and self.massage):
            raise ValueError(f"Unavailable meise.motion control {word:08x}")

    def _alarm(self, data: bytes) -> None:
        if self.okin and len(data) == 16 and sum(data) % 256 == 255 and data[7:15] == bytes(8):
            # Table frame: hour, minute, days, position. The raw one starts with the days.
            fields = data[5:7] + data[3:5]
        elif not self.okin and len(data) == 9 and data[6:] in (b"\0\x01\x01", bytes(3)):
            fields = data[2:6]
            if (data[6:] == bytes(3)) != (fields == bytes(4)):
                raise ValueError("Invalid meise.motion alarm enable trailer")
        else:
            raise ValueError("Invalid meise.motion alarm frame")
        wake, mode, hour, minute = fields
        if self.okin:
            modes = (17,) if self.six else (17, 19)
        else:
            modes = (1, 3, 5, 9) if self.six else (1, 4, 5, 6, 9)
        if any(fields) and (
            not wake & 0x7F
            or (not wake & 0x80 and wake.bit_count() != 1)
            or mode not in modes
            or hour >= 24
            or minute >= 60
        ):
            raise ValueError("Invalid meise.motion weekday, wake action or alarm time")
        self.alarm = fields

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.variant == "sleep"
            and self.lost == bytes.fromhex("05020000000100")
            and (name, error, detail)
            == (
                "fault:link_loss",
                "BedNotConnectedError",
                "The bed is not connected. Check that it is powered on and in range, then try again.",
            )
        ):
            return "The back-up press lost its link before the next refresh."
        if declared or error != "ServiceValidationError":
            return None
        if (
            name == ("preset_anti_snore" if self.six else "preset_tv")
            and detail
            == "Choose an available control and a duration from 1 millisecond to 60 seconds."
        ):
            return (
                "The six-control layout has no anti-snore preset."
                if self.six
                else "The four-motor page has no TV preset."
            )
        if (
            not self.six
            and name in {"memory_program_1", "memory_program_2"}
            and detail == "This meise.motion layout does not offer that saved position."
        ):
            return "Only the six-control page offers preset saving."
        if (
            self.six
            and name == "lights_toggle"
            and detail == "Contract Test Bed does not support ambient light."
        ):
            return "The six-control page skips the ambient light button."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "meise_motion" or route.variant is not None:
        return None
    product = str(route.entry_data.get("product_type"))
    name = str(route.entry_data.get("ble_device_name", "")).upper()
    if "OKIN" in name:
        variant = "okin"
    elif not name or ("SLEEP" in name and "SMART" not in name):
        variant = "sleep"
    else:
        return None
    link = select_link(route)
    if link is None or product not in ("four", "six"):
        return None

    alarm = {
        "hour": 7,
        "minute": 42,
        "weekdays": [0, 1],
        "wake_action": "memory_1",
        "reference_time": "local_start",
        "record_identity": None,
    }
    extra = {
        "alarm:one_shot": method(
            "configure_alarm",
            {
                "alarm": {
                    **alarm,
                    "enabled": True,
                    "hour": 2,
                    "minute": 15,
                    "weekdays": [],
                    "wake_action": "memory_2"
                    if variant == "okin" and product == "four"
                    else "memory_1",
                }
            },
        ),
        "alarm:weekdays": method("configure_alarm", {"alarm": {**alarm, "enabled": True}}),
        "alarm:disable": method("configure_alarm", {"alarm": {**alarm, "enabled": False}}),
    }
    if variant == "sleep":
        extra.update(
            {
                "anti_snore:head_low": method("set_anti_snore", True, 1, 1),
                "anti_snore:enable": method("set_anti_snore", True, 2, 6),
                "anti_snore:disable": method("set_anti_snore", False, 0, 0),
                "history:new": method("read_history", all_records=False),
                "history:all": method("read_history", all_records=True, acknowledge=True),
                "history:no_new": method("read_history", all_records=False, acknowledge=True),
            }
        )
    loss = route.receiver_options.get("loss_during_hold")
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after:reconnect"] = method("move_back_down")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if variant == "sleep":
        extra["stop_after_demo"] = steps(method("anti_snore_demo", 1), method("stop_all"))
    return Recipe(
        _MeiseMotion(
            variant=variant,
            product=product,
            link=link,
            light=product != "six" and bool(route.entry_data.get("has_light")),
            massage=bool(route.entry_data.get("has_massage")),
            legacy_sensor=bool(route.receiver_options.get("legacy_sensor")),
            fragment=bool(route.receiver_options.get("fragment")),
        ),
        extra=extra,
        renew=(1200, 800),
        loss_after_ms=155 if loss else None,
    )
