"""Vindö 1.0.18 (108), corrected A63 report E-session, E-wire, E-motion and E-feedback.

Metro 567, 574 and 586 give the position channels, little-endian counts and
control writes. Metro 590 and 592 give the light and massage writes. Neither
accessory has a status channel.
Initial counts, limits, travel rates, sampling at refresh/release and idle
report cadence are synthetic. Only writes delivered to the receiver count.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SUFFIX = "-338a-1024-8a49-009c0215f78a"
_CONTROL_SERVICE = "99fa0001" + _SUFFIX
_CONTROL = "99fa0002" + _SUFFIX
_POSITION_SERVICE = "99fa0020" + _SUFFIX
_FOOT = "99fa0027" + _SUFFIX
_HEAD = "99fa0028" + _SUFFIX
_IDLE = (0, 0)
_MOTION = {
    0x00: (-1, -1),  # Flat
    0x08: (0, -1),
    0x09: (0, 1),
    0x0A: (-1, 0),
    0x0B: (1, 0),
    0x34: (-1, -1),
    0x35: (1, -1),
    0x36: (-1, 1),
    0x37: (1, 1),
    0xFF: _IDLE,
}
_ACCESSORIES = {0x80, 0x81, 0x8D, 0x8E, 0x8F, 0x90, 0x91, 0x92, 0x93, 0x94, 0x9E, 0x9F}


class Vindo:
    """Apply elapsed travel under the last active direction until the next frame."""

    loss_deadline_ms = 307

    def __init__(self) -> None:
        self.subscriptions: list[str] = []
        self.head = 172_000  # Thousandths of a raw count.
        self.foot = 115_000
        self.direction = _IDLE
        self.started_ms = 0
        self.last_report_ms = 0
        self.lost_during_head_up = False

    def _advance(self, now_ms: int) -> None:
        elapsed = now_ms - self.started_ms
        head, foot = self.direction
        self.head = min(440_000, max(0, self.head + elapsed * 45 * head))
        self.foot = min(335_000, max(0, self.foot + elapsed * 36 * foot))

    def _publish(self, now_ms: int, notify: Notify) -> None:
        self.last_report_ms = now_ms
        notify(_FOOT, (self.foot // 1000).to_bytes(2, "little"))
        notify(_HEAD, (self.head // 1000).to_bytes(2, "little"))

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "subscribe":
            if (self.subscriptions, uuid) == ([], _FOOT):
                self.subscriptions.append(uuid)
            elif (self.subscriptions, uuid) == ([_FOOT], _HEAD):
                self.subscriptions.append(uuid)
                self._publish(now_ms, notify)
            else:
                raise ValueError("Expected Vindö subscriptions in foot, head order")
        elif action == "before":
            if self.direction != _IDLE:
                raise ValueError("Missing Vindö release before the next command")
            if self.subscriptions == [_FOOT, _HEAD] and now_ms - self.last_report_ms >= 1300:
                self._publish(now_ms, notify)
        elif action == "write":
            if (
                self.subscriptions != [_FOOT, _HEAD]
                or uuid != _CONTROL
                or len(data) != 2
                or data[1]
            ):
                raise ValueError("Expected a two-byte Vindö control frame after both subscriptions")
            opcode = data[0]
            if opcode in _MOTION:
                if self.direction != _IDLE:
                    self._advance(now_ms)
                    self._publish(now_ms, notify)
                self.direction = _MOTION[opcode]
                self.started_ms = now_ms
            elif opcode not in _ACCESSORIES or self.direction != _IDLE:
                raise ValueError(f"Unexpected Vindö command {data.hex()}")
        elif action == "disconnect":
            self._advance(now_ms)
            self.lost_during_head_up = self.direction == (1, 0)
            self.direction = _IDLE
            self.subscriptions.clear()
        else:
            raise ValueError(f"Unexpected Vindö GATT operation {action}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "memory_recall_1"
            and error == "ServiceValidationError"
            and detail == "Memory 1 on Contract Test Bed is empty. Save a position to it first."
        ):
            return "The first recall precedes the first app-local save. The saved slot is recalled after reconnect."
        if (
            self.lost_during_head_up
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped between the first head-up write and its next refresh."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    if (
        route.bed_type != "vindo"
        or route.variant not in (None, "auto")
        or _CONTROL not in services.get(_CONTROL_SERVICE, ())
        or not {_HEAD, _FOOT}.issubset(services.get(_POSITION_SERVICE, ()))
    ):
        return None
    properties = route.layout.get("properties", {})
    for char, required in (
        (_CONTROL, {"write"}),
        (_FOOT, {"notify", "indicate"}),
        (_HEAD, {"notify", "indicate"}),
    ):
        props = properties.get(char, properties.get("*"))
        if props is not None and required.isdisjoint(props):
            return None
    return Recipe(
        Vindo(),
        renew=(1250, 750),
        loss_after_ms=150,
        extra={
            "memory:replace_2": method("program_memory", 2),
            "fault:link_loss": method("move_back_up"),
            "memory:recall_saved_1": method("preset_memory", 1),
            "memory:recall_saved_2": method("preset_memory", 2),
            "link:unsubscribe": method("stop_notify"),
        },
    )
