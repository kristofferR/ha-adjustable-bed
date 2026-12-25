"""라클라우드 파라오 모션케어 1.10 (com.bodyfriend.pharaohbed): the app's one remote.

Command bytes, the reply layouts and the release rule come from the frozen report.
It proves that the bed answers a clock and an alarm message, but not when, so the
immediate replies and the stored alarm's starting value are synthetic. The bed has
no position report.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_STOP = "e6fe160000000005"
_MOTORS = {
    "e6fe16010000000004", "e6fe16020000000003", "e6fe16040000000001",
    "e6fe160800000000fd", "e6fe161000000000f5", "e6fe162000000000e5",
}
_BREATHING = "e6fe16000004000001"
_POSITIONS = {
    _BREATHING, "e6fe160010000000f5", "e6fe16000000040001", "e6fe160020000000e5",
    "e6fe160040000000c5", "e6fe160000000800fd", "e6fe16008000000085", "e6fe16000001000004",
}


class Bed:
    # The last alarm's 7 ms acknowledgement, then the refresh that finds the link gone.
    loss_deadline_ms = 247

    def __init__(self) -> None:
        self.subscribed = False
        self.held: tuple[str, int] | None = None
        self.breathing: list[int] = []
        self.unanswered = 0
        self.alarm = bytes((6, 45, 0xFF, 0x11))

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held:
                raise ValueError("A motor key was left down")
            if len(self.breathing) % 2:
                raise ValueError("The breathing key goes out twice")
            self.breathing.clear()
            return b""
        if action == "disconnect":
            self.held, self.subscribed, self.unanswered = None, False, 0
            self.breathing.clear()
            return b""
        if action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError("The app writes FFE9 and listens on FFE4 only")
        frame = data.hex()
        if frame == _STOP:
            self.held = None
        elif frame in _MOTORS:
            if self.held and (self.held[0] != frame or now_ms - self.held[1] < 120):
                raise ValueError("A held motor repeats one key every 120 ms")
            self.held = frame, now_ms
        elif frame in _POSITIONS:
            if self.held:
                raise ValueError("A position key before the motor's release")
            if frame == _BREATHING:
                if len(self.breathing) % 2 and now_ms - self.breathing[-1] < 50:
                    raise ValueError("The breathing key repeats after 50 ms")
                self.breathing.append(now_ms)
        elif frame == "e180009e":
            if not self.unanswered:
                raise ValueError("Nothing to acknowledge")
            self.unanswered -= 1
        else:
            self._setting(data, notify)
        return b""

    def _setting(self, data: bytes, notify: Notify) -> None:
        if data[-1] != ~sum(data[:-1]) & 0xFF:
            raise ValueError("Wrong checksum")
        if data == bytes.fromhex("e180039b"):
            report = bytes((0xED, 0x80, 0x03, *self.alarm)) + bytes(8)
        elif data[:3] == b"\xe7\x80\x01" and len(data) == 10:
            if not (1 <= data[4] <= 12 and 1 <= data[5] <= 31 and data[6] < 24):
                raise ValueError("Not a clock")
            report = data[:-1]
        elif data[:3] == b"\xed\x80\x03" and len(data) == 16:
            hour, minute, days, slot = data[3:7]
            on = hour < 24 and minute < 60 and days == 0xFF and slot in (0x10, 0x11)
            if any(data[7:15]) or (any(data[3:7]) and not on):
                raise ValueError("Not an alarm")
            self.alarm = data[3:7]
            report = data[:-1]
        else:
            raise ValueError("Unknown message for this bed")
        if self.subscribed:
            self.unanswered += 1
            notify(_NOTIFY, report + bytes((~sum(report) & 0xFF,)))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The release belongs to the lost connection."
        if name == "alarm:once" and error == "ServiceValidationError" and "daily alarm" in detail:
            return "The bed's alarm rings every day."
        if not declared and name.startswith("memory_program_") and error == "ServiceValidationError":
            return "Only the bed's own remote saves a memory."
        return None


def _alarm(hour: int, minute: int, days: list[int], wake: str) -> Description:
    return method("configure_alarm", {
        "alarm": {
            "enabled": True, "hour": hour, "minute": minute, "weekdays": days, "wake_action": wake,
            "reference_time": "local_start", "record_identity": None, "confirm_custom_position": True,
        }
    })


def build(_route: Route) -> Recipe:
    daily = list(range(7))
    return Recipe(
        Bed(), renew=(1200, 800), stop_ms=2050, loss_after_ms=180,
        extra={
            "alarm:read": press("lacloud_pharaoh_refresh_alarm"),
            "alarm:memory_a": _alarm(7, 30, daily, "memory_1"),
            "alarm:memory_b": _alarm(22, 5, daily, "memory_2"),
            "alarm:once": _alarm(7, 30, [], "memory_1"),
            "alarm:off": method("configure_alarm", {"alarm": {
                "enabled": False, "weekdays": [], "reference_time": "local_start",
                "record_identity": None,
            }}),
            "fault:link_loss": method("move_back_up"),
            "stop:running_flat": steps(method("preset_flat"), method("stop_all")),
        },
    )
