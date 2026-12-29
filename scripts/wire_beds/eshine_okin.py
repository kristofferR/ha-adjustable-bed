"""Eshine Sleep P1 commands and feedback.

The report establishes selectors, GATT roles, packet literals and the a5 0b 0e
and a5 0c 0e fields. Reply timing, starting state, one light toggle per press,
massage cycling and countdown, and alarm persistence are simulated. The
accepted report's fe/16 correction concerns the app parser. Normal query
replies use neither that marker nor any position format. The injected link
loss retires the simulated press and leaves the stored alarm and light intact.
The Memory key has no reported acknowledgment or position.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = "05020000000000"
_LIGHT = "05020002000000"
_MEMORY = "05020001000000"
_READING_TV = {"05020000200000", "05020000400000"}
_TILT = {"05020000001000", "05020000002000"}
_HELD = {
    "05020000000100",
    "05020000000200",
    "05020000000400",
    "05020000000800",
    "05020800000000",
    "05020000100000",
    "05020000800000",
    "05020800100000",
    _LIGHT,
    _MEMORY,
    *_READING_TV,
    *_TILT,
}
_PRODUCTS = {"eshine_e2000", "eshine_e30003100", "eshine_e3101g", "eshine_e5000"}


class Eshine:
    loss_deadline_ms = 514  # The second write fails at 314 ms, then release waits 200 ms.
    loss_write_count = 2

    def __init__(self, product: str) -> None:
        self.massage = product in {"eshine_e30003100", "eshine_e5000"}
        self.has_light = product != "eshine_e2000"
        self.memory = product == "eshine_e3101g"
        self.tilt = product == "eshine_e5000"
        self.pressed: str | None = None
        self.lost_press: str | None = None
        self.subscribed = False
        self.light = self.has_light
        self.wave, self.head, self.foot = (2, 3, 1) if self.massage else (0, 0, 0)
        self.until = 0
        self.alarm = bytes.fromhex("a50c0e00000000000001")  # ALARM-PARSE-ZERO-ON-NORMALIZED

    def _state(self, now_ms: int) -> bytes:
        seconds = max(0, self.until - now_ms + 999) // 1000
        return (
            bytes.fromhex("a50b0e00")
            + seconds.to_bytes(2, "big")
            + bytes((self.wave, self.head, self.foot, 0, 0, 0, 0, self.light))
        )

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            if uuid != _NOTIFY:
                raise ValueError("wrong eShine status characteristic")
            self.subscribed = True
        elif action in {"unsubscribe", "disconnect"}:
            if action == "disconnect":
                self.lost_press = self.pressed
            self.subscribed = False
            self.pressed = None
        elif action == "write":
            if uuid != _WRITE or not self.subscribed:
                raise ValueError("expected eShine UART subscription before commands")
            self._command(data, now_ms, notify)
        return b""

    def _command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        frame = data.hex()
        if frame == _STOP:
            self.pressed = None
        elif frame in _HELD:
            if (
                (frame in _TILT and not self.tilt)
                or (frame == _LIGHT and not self.has_light)
                or (frame == _MEMORY and not self.memory)
                or (frame in _READING_TV and self.memory)
            ):
                raise ValueError("control absent on this eShine product")
            if self.pressed not in (None, frame):
                raise ValueError("new eShine press before release")
            if frame == _LIGHT and self.pressed is None:
                self.light = not self.light
            self.pressed = frame
        elif frame == "00b0":
            notify(_NOTIFY, self._state(now_ms))
        elif frame == "00c0":
            notify(_NOTIFY, self.alarm)
        elif len(data) == 9 and data[:2] == b"\x07\x04":
            # The report gives the local clock builder and a later alarm query.
            # It gives no clock reply or behavior on the receiver's calendar.
            return
        elif frame == "070500000000000000":
            self.alarm = bytes.fromhex("a50c0e00000000000000")
        elif len(data) == 9 and data[:2] == b"\x07\x05" and data[6:] == b"\x00\x01\x01":
            day, preset, hour, minute = data[2:6]
            if day not in (1, 2, 4, 8, 16, 32, 64) or preset not in (1, 9, 8):
                raise ValueError("expected a one-day eShine alarm")
            if (preset == 8 and not self.massage) or hour >= 24 or minute >= 60:
                raise ValueError("invalid eShine alarm choice")
            self.alarm = bytes.fromhex("a50c0e00") + data[2:6] + b"\x00\x01"
        elif not self.massage:
            raise ValueError("this eShine product has no massage")
        elif frame == "05020200000000":
            self.until = 0
        elif frame == "05020000010000":
            self.until = now_ms + 600_000
        elif frame == "05020000020000":
            bucket = max(0, self.until - now_ms + 599_999) // 600_000
            self.until = now_ms + (bucket % 3 + 1) * 600_000
        elif frame == "05020000080000":
            self.head = (self.head + 1) % 4
        elif frame == "05020000040000":
            self.foot = (self.foot + 1) % 4
        elif frame == "05021000000000" and now_ms < self.until:
            self.wave = self.wave % 4 + 1
        else:
            raise ValueError("unexpected eShine command or disabled wave")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_press == (_LIGHT if self.memory else "05020000000100")
            and (name, error, detail)
            == (
                "fault:link_loss",
                "ConnectionError",
                "The eShine BLE session changed or disconnected",
            )
        ):
            return "The delayed release checks the retired UART session before writing STOP."
        if self.memory and error == "ServiceValidationError":
            if (
                name in {"preset_reading", "preset_tv"} and not declared
                and detail == f"Contract Test Bed does not support {name.removeprefix('preset_')}."
            ):
                return "E3101G replaces Reading and Watch TV with Night Light and Memory"
            if (
                name in {"massage_toggle", "massage_off", "massage_mode_step"} and declared
                and detail == "Contract Test Bed does not support massage."
            ):
                return "E3101G has Position and Alarm tabs without massage controls"
        if error != "ValueError":
            return None
        if (
            not self.tilt
            and name in {"pillow_up", "pillow_down"}
            and not declared
            and detail == "Head Tilt is only exposed by E5000"
        ):
            return "E-VARIANTS exposes Head Tilt buttons only on E5000"
        if not self.massage:
            if (
                name in {"lights_toggle", "lights_on", "lights_off"}
                and not declared
                and detail == "E2000 has no Night Light control"
            ):
                return "E-VARIANTS excludes Night Light from E2000"
            if (
                name in {"massage_toggle", "massage_off", "massage_mode_step"}
                and declared
                and detail == "E2000 has no massage controls"
            ):
                return "E-VARIANTS excludes the massage tab from E2000"
        elif (
            name == "massage_mode_step"
            and declared
            and detail == "Refresh massage state and enable massage before changing the wave"
        ):
            return "E-UI-STATE blocks wave while massage is off. The active-wave probe writes"
        return None


def build(route: Route) -> Recipe | None:
    if route.variant is None or route.variant not in _PRODUCTS:
        return None
    bed = Eshine(route.variant)
    extra = {}
    if bed.massage:
        extra["probe:active_wave"] = method("massage_mode_step")
    if bed.memory:
        extra["probe:memory_recall_limit"] = method("hold_control", "memory_1", 60000)
    for preset in ("zero_g", "flat", "massage", "off"):
        if preset == "massage" and not bed.massage:
            continue
        extra[f"probe:alarm_{preset}"] = method(
            "configure_clock_alarm",
            enabled=preset != "off",
            weekdays=[],
            hour=3,
            minute=0,
            preset=preset if preset != "off" else "flat",
        )
    loss = route.receiver_options.get("link_loss") is True
    if loss:
        extra["fault:link_loss"] = method("hold_control", "light" if bed.memory else "head_up", 1000)
        extra["after_reconnect:head_down"] = method("hold_control", "head_down", 650)
    return Recipe(
        bed,
        extra=extra,
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=310 if loss else None,
    )
