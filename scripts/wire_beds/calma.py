"""Calma 1.0.1 (3), com.okin.calma, December 1 P1 report and scoped recheck.

The synthetic picker advertisement selects CB2422. Other Calma routes share its UART,
sender and numbered arrows. Initial light and alarm values, status timing,
immediate replies, a silent light and link loss are synthetic. P1 reports
no measured motor positions.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
ARROWS = tuple(bytes.fromhex("0502000000") + bytes((key, 0)) for key in (1, 2, 4, 8))
RELEASE = bytes.fromhex("05020000000000")
FLAT = bytes.fromhex("05020800000000")
_PRESETS = {
    bytes.fromhex(key)
    for key in (
        "05020001000000",
        "05020004000000",
        "05020000100000",
        "05020000800000",
        "05020000400000",
        "05020800100000",
    )
}
_TOGGLE = bytes.fromhex("05020002000000")
_LIGHT_UNKNOWN = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once "
    "so the bed reports it, then try again."
)


def supports(route: Route, service: str, char: str, *modes: str) -> bool:
    props = route.layout.get("properties", {})
    return char in route.layout.get("services", {}).get(service, ()) and bool(
        set(modes).intersection(props.get(char, props.get("*", modes)))
    )


def uart(route: Route) -> bool:
    return (
        route.bed_type == "calma"
        and route.variant is None
        and supports(route, SERVICE, TX, "write-without-response")
        and supports(route, SERVICE, RX, "notify", "indicate")
    )


def alarm_action(enabled: bool, *, flat: bool = False) -> Description:
    fields = {}
    if enabled:
        fields = (
            {"hour": 23, "minute": 59, "weekdays": [5], "wake_action": "flat"}
            if flat
            else {
                "hour": 6,
                "minute": 30,
                "weekdays": [6],
                "wake_action": "anti_snore",
                "confirm_custom_position": True,
            }
        )
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "reference_time": "local_start",
                "record_identity": None,
                "weekdays": [],
                **fields,
            }
        },
    )


def fault_calls() -> dict[str, Description]:
    return {
        "fault:link_loss": method("hold_control", "motor_1_out", 1000),
        "after_reconnect:move": method("hold_control", "motor_2_in", 400),
    }


class Calma:
    """One sender. A new action cannot stand in for the preceding arrow's release."""

    loss_deadline_ms = 193  # On the second tick after the previous 7 ms write.
    arrows = ARROWS
    release = RELEASE
    latched = False
    alarm_query = b"\x00\xc0"
    alarm_suffix = 0

    def __init__(self) -> None:
        self.subscribed = False
        self.held: bytes | None = None
        self.interrupted = False
        self.alarm = bytes(6)  # repeat, wake, hour, minute, seconds, enabled
        self.pending: list[bytes | str] = []

    def subscribe(self, notify: Notify) -> None:
        raise NotImplementedError

    def write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        raise NotImplementedError

    def report_motion(self, now_ms: int, notify: Notify) -> None:
        """Only CB25 reports progress."""

    def set_alarm(self, data: bytes) -> None:
        if len(data) != 9 or data[6] or data[8] != self.alarm_suffix:
            raise ValueError("wrong Calma alarm format")
        repeat, wake, hour, minute, _, enabled = data[2:8]
        if (
            hour >= 24
            or minute >= 60
            or enabled > 1
            or wake > 9
            or 0 < repeat < 0x81
            or (not enabled and data[2:6] != self.alarm[:4])
        ):
            raise ValueError("invalid Calma alarm or changed schedule on disable")
        self.alarm = data[2:8]
        self.pending = [self.alarm_query]

    def alarm_report(self) -> bytes:
        return b"\xa5\x0c\x00\x00" + self.alarm + bytes(7)

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "disconnect":
            self.interrupted = self.held is not None
            self.subscribed = False
            self.held = None
            self.pending.clear()
        elif action == "before":
            if self.held or self.pending:
                raise ValueError("missing Calma release or follow-up")
        elif action == "subscribe" and uuid == RX and not self.subscribed:
            self.subscribed = True
            self.subscribe(notify)
        elif action == "write" and uuid == TX and self.subscribed:
            if self.held and data != self.release and (self.latched or data != self.held):
                raise ValueError("missing Calma release before another key")
            if not self.pending and (data in self.arrows or data == self.release):
                self.held = None if data == self.release else data
                self.report_motion(now_ms, notify)
            else:
                self.write(data, now_ms, notify)
        else:
            raise ValueError("unexpected Calma UART operation")
        return b""

    def expect(self, key: bytes | str) -> None:
        if self.pending:
            if self.pending[0] != key:
                raise ValueError(f"expected Calma {self.pending[0]!r}")
            self.pending.pop(0)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.interrupted
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after the arrow reached the receiver and before its refresh."
        motor, _, direction = name.partition("_")
        if (
            not declared
            and error == "ServiceValidationError"
            and motor in ("head", "back", "legs", "feet")
            and direction in ("up", "down")
            and detail == f"Contract Test Bed does not support {motor} movement."
        ):
            return "Calma exposes Motor 1 and Motor 2 arrows without anatomical assignments."
        return None


class Dot(Calma):
    def __init__(self, *, light_feedback: bool) -> None:
        super().__init__()
        self.light_feedback = light_feedback
        self.light = True

    def subscribe(self, notify: Notify) -> None:
        self.pending = ["clock"]
        if self.light_feedback:
            status = bytearray.fromhex("a50b0000025902030400000000010000")
            status[13] = int(self.light)
            notify(RX, bytes(status))

    def write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        clock = data.startswith(b"\x07\x04") and len(data) == 9
        if clock:
            _, _, year, month, day, weekday, hour, minute, second = data
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() % 7 != weekday:
                raise ValueError("invalid CB24 weekday")
            self.expect("clock")
            self.pending = [self.alarm_query]
        elif data.startswith(b"\x07\x05") and len(data) == 9:
            if self.pending != ([self.alarm_query] if data[7] else []):
                raise ValueError("CB24 enables require a preceding clock")
            self.set_alarm(data)
        else:
            self.expect(data)
            if data == self.alarm_query:
                notify(RX, self.alarm_report())
            elif data == _TOGGLE:
                self.light = not self.light
                self.pending = [b"\x00\xb0"]
            elif data == b"\x00\xb0":
                if self.light_feedback:
                    notify(RX, b"\xa5\xb0" + bytes(11) + bytes((2 | self.light, 0, 0)))
            elif data != FLAT and data not in _PRESETS:
                raise ValueError("unknown CB24 key")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not self.light_feedback
            and not declared
            and name in ("lights_on", "lights_off")
            and (error, detail) == ("ServiceValidationError", _LIGHT_UNKNOWN)
        ):
            return "The simulated receiver withheld light reports. A toggle cannot set an unknown state."
        return super().intended(name, error, detail, declared=declared)


def build(route: Route) -> Recipe | None:
    if not uart(route) or route.receiver_options.get("receiver", "cb24") != "cb24":
        return None
    light = route.receiver_options.get("light_feedback", True)
    extra = {
        "alarm:clear": alarm_action(False),
        "alarm:anti_snore": alarm_action(True),
        "alarm:disable": alarm_action(False),
        "alarm:flat": alarm_action(True, flat=True),
    }
    if light:
        extra.update(fault_calls())
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        Dot(light_feedback=light),
        lease_control="motor_1_out",
        renew=(1200, 800),
        observe_after_notify=("bed_status",) if light else (),
        extra=extra,
        loss_after_ms=145 if light else None,
    )
