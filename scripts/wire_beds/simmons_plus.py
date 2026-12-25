"""SIMMONS+ 1.1.0 (10): the basic and full remotes, and SIMMONS HK 1.1.1 (11).

Command bytes, the status layout, the write queue and the release rules come from
each app's frozen report. SIMMONS HK sends the poll whatever the bed is called.
Neither report proves no reply to a key, so the immediate status replies, the
starting values, each key's step and the lost link are synthetic. The bed has no
position report.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_ZERO = "04020000000000"
_MOTORS = {
    "04020000000100": "head", "04020000000200": "head",
    "04020000000400": "foot", "04020000000800": "foot",
}
_BASIC_KEYS = {"04020800000000", "04020000100000"}
_FULL_KEYS = _BASIC_KEYS | {
    "04020001000000", "04020000400000", "04020000200000", "04020000800000",
    "04024000000000", "04028000000000", "04020000040000", "04020400000000",
    "04020000020000", "04020002000000",
}
_SNORE = "0603000080005a19"
_REFUSED = {
    "preset_tv": "the TV preset",
    "preset_reading": "the Reading preset",
    "lights_toggle": "a light",
    "memory_program_1": "saving memory presets",
}


class Bed:
    def __init__(self, *, full: bool, status: bool, hk: bool = False) -> None:
        self.full, self.status, self.hk = full, status, hk
        self.refresh_ms = 200 if hk else 100
        # The refresh after the loss finds the link gone. SIMMONS HK's first frame
        # waits 93 ms for the write queue here, and its next one comes 200 ms later.
        self.loss_deadline_ms = 293 if hk else 200
        self.last_write: int | None = None
        self.keys = _FULL_KEYS if full else _BASIC_KEYS
        self.subscribed = False
        # Each held motor's last refresh, and whether another key is still down.
        self.held: dict[str, tuple[str, int]] = {}
        self.pressed = False
        self.leg = 1
        self.mode = 2
        self.seconds = 1200
        self.program = 0
        self.light = False
        self.alarms = bytes(12)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held or self.pressed:
                raise ValueError("A key was left down")
            return b""
        if action == "disconnect":
            self.held.clear()
            self.pressed = self.subscribed = False
            self.last_write = None
            return b""
        if action == "subscribe" and uuid == _NOTIFY and (self.status or self.hk):
            self.subscribed = True
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError("The app writes FFE9 and listens on FFE4 only")
        if self.hk:
            if self.last_write is not None and now_ms - self.last_write < 100:
                raise ValueError("The app's queue starts writes at least 100 ms apart")
            self.last_write = now_ms
        frame = data.hex()
        if data[:3] in (b"\xe7\x80\x01", b"\xed\x80\x03"):
            self._setting(data)
        elif frame == _ZERO:
            self.held.clear()
            self.pressed = False
        elif frame in _MOTORS:
            motor = _MOTORS[frame]
            if self.pressed:
                raise ValueError("A motor key before the last key's release")
            last = self.held.get(motor)
            if last is not None and (last[0] != frame or now_ms - last[1] < self.refresh_ms):
                raise ValueError(f"A held motor repeats one key every {self.refresh_ms} ms")
            if self.hk and self.held.keys() - {motor}:
                raise ValueError("The app holds one motor at a time")
            self.held[motor] = frame, now_ms
        elif frame == "00b0":
            if not self.subscribed:
                raise ValueError("The status poll follows the subscription")
            notify(_NOTIFY, self._report())
        elif frame == _SNORE and not self.full:
            pass
        elif frame in self.keys and not self.pressed:
            self.pressed = True
            self._press(frame)
        else:
            raise ValueError("Unknown key for this remote")
        return b""

    def _setting(self, data: bytes) -> None:
        if data[-1] != ~sum(data[:-1]) & 0xFF:
            raise ValueError("Wrong checksum")
        if data[0] == 0xE7:
            if len(data) != 10 or not (data[4] < 12 and 1 <= data[5] <= 31 and data[6] < 24):
                raise ValueError("Not a clock")
            return
        if len(data) != 16:
            raise ValueError("Three alarm slots go out together")
        for slot in (data[3:7], data[7:11], data[11:15]):
            hour, minute, days, effect = slot
            if any(slot) and not (
                hour < 24 and minute < 60 and effect in (0x80, 0x90) and (days > 0x80 or days == 0x7F)
            ):
                raise ValueError("Not an alarm")
        self.alarms = data[3:15]

    def _press(self, frame: str) -> None:
        if frame == "04020000040000":
            self.leg = (self.leg + 1) % 4
        elif frame == "04020400000000":
            self.mode = self.mode % 3 + 1
        elif frame == "04020000020000":
            self.seconds = {1200: 1800, 1800: 600, 600: 1200}[self.seconds]
        elif frame == "04020002000000":
            self.light = not self.light
        elif frame in ("04024000000000", "04028000000000"):
            code = 1 if frame == "04024000000000" else 2
            self.program = 0 if self.program == code else code

    def _report(self) -> bytes:
        return (
            b"\xa5\x0b\x00" + self.seconds.to_bytes(2, "big")
            + bytes((self.mode, 0, self.leg * 2, 0, 0, 0, self.program, self.light, 0, 0, 0))
            + (300 if self.program else 0).to_bytes(2, "big")
        )

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The release belongs to the lost connection."
        if name == "alarm:unconfirmed" and error == "ServiceValidationError" and (
            "replaces all three" in detail
        ):
            return "The first alarm write replaces every alarm set in the app."
        if declared:
            return None
        if error == "ServiceValidationError" and detail == (
            f"Contract Test Bed does not support {_REFUSED.get(name)}."
        ):
            return "This remote has no such key."
        if name == "memory_recall_1" and not self.full and error == "ValueError":
            return "The basic remote has no memory key."
        return None


def _alarm(
    slot: int, hour: int, minute: int, days: list[int], effect: str, *, confirm: bool = False
) -> Description:
    return method("configure_alarm", {
        "alarm": {
            "enabled": True, "slot": slot, "hour": hour, "minute": minute, "weekdays": days,
            "wake_action": effect, "reference_time": "local_start", "record_identity": None,
            **({"confirm_slot_overwrite": True} if confirm else {}),
        }
    })


def build(route: Route) -> Recipe | None:
    hk = route.variant == "simmons_hk"
    remote = route.entry_data.get("product_type")
    if not hk and remote not in ("basic", "full"):
        return None
    full = hk or remote == "full"
    status = full and str(route.entry_data.get("ble_device_name", "")).startswith("KSBT05C")
    extra: dict[str, Description] = {
        "alarm:unconfirmed": _alarm(1, 7, 30, [0, 1, 2, 3, 4], "head_up"),
        "alarm:weekdays": _alarm(1, 7, 30, [0, 1, 2, 3, 4], "head_up", confirm=True),
        "alarm:once": _alarm(3, 22, 5, [], "zero_g"),
        **({} if hk else {"overlap:both_motors": {
            "overlap": [
                {"motor": "back", "action": "up", "at_ms": 0, "duration_ms": 900},
                {"motor": "legs", "action": "up", "at_ms": 150, "duration_ms": 900},
            ]
        }}),
        "fault:link_loss": method("move_back_up"),
    }
    if status:
        extra["program:status"] = steps(press("lull"), method("async_refresh_diagnostics"))
        extra["light:off_then_on"] = steps(method("lights_off"), method("lights_on"))
    extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    return Recipe(
        Bed(full=full, status=status, hk=hk), renew=(1200, 800), stop_ms=2050,
        loss_after_ms=250 if hk else 150, extra=extra,
    )
