"""Skye Nightstand 1.19 for iPhone. Synthetic travel and reports on the two frozen formats."""

from typing import Any

from scripts.wire_calls import method, press, stop

from . import Notify, ReadDenied, Recipe, Route
from ._purple_powerbase import _DATA, _FIRMWARE, _alarm, _Module108, _Module110


class SkyeProbes:
    """Only the tested loss and probes for absent features may fail."""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and name == "fault:link_loss" and error == "ConnectionError":
            return "The link dropped as the movement started."
        if not declared and error == "ValueError":
            if name in ("memory_recall_1", "memory_program_1"):
                return "Skye has no user memory keys."
            if name == "light_color":
                return "Skye has no color control."
        return None


class OldOrNew(SkyeProbes, _Module108):
    """The same 108 frames and callbacks, minus memories and with the identify key."""

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "write":
            if uuid == _DATA and data == bytes.fromhex("55 32 67"):
                self.massage[1] = min(10, self.massage[1] + 1)
                self.report(0, notify)
                return b""
            if data[1] in (*range(0x11, 0x15), *range(0x21, 0x25)):
                raise ValueError("Skye has no memory keys")
        return super().respond(action, uuid, data, now_ms, notify)


class Direct(SkyeProbes, _Module110):
    """The 110 receiver replies to layout queries and reports raw levels."""

    def __init__(self, layout: int, firmware: bytes, *, silent_light_level: int | None):
        super().__init__(6, firmware, False)
        self.layout = layout
        self.silent_light_level = silent_light_level

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if uuid == _FIRMWARE and action == "subscribe":
            return b""
        return super().respond(action, uuid, data, now_ms, notify)

    def _value(self, number: str) -> bytes:
        if number == "10A0" and self.light == self.silent_light_level:
            raise ReadDenied("Light status unavailable")
        if number in ("1020", "1021", "1022", "1023", "1043", "10C0", "10D0"):
            return b"\0"
        return super()._value(number)

    def _write(self, number: str, data: bytes, notify: Notify) -> None:
        if number == "10E0":
            if data == b"\x00\x0a":
                notify("db8010e0-f324-29c3-38d1-85c0c2e86885", bytes((0, 0, self.layout)))
            elif data in (b"\x01\x0a\x00\x00", b"\x01\x0a\x01\x00"):
                self.layout = data[2]
            else:
                raise ValueError("Invalid layout command")
        elif number in ("1060", "1061") and len(data) == 1 and data[0] <= 60:
            self.massage[number == "1060"] = data[0]
            notify(f"db80{number}-f324-29c3-38d1-85c0c2e86885", data)
        elif number == "10A0" and len(data) == 1 and data[0] <= 100:
            self.light = data[0]
            if self.light != self.silent_light_level:
                notify("db8010a0-f324-29c3-38d1-85c0c2e86885", data)
        elif number == "10D0" and len(data) == 1 and data[0] not in (1, 2, 3):
            raise ValueError("Unknown preset")
        elif number == "10D0" and len(data) == 10 and max(data[4:6]) > 10:
            raise ValueError("Stored massage uses unscaled levels")
        else:
            super()._write(number, data, notify)


def build(route: Route) -> Recipe:
    options = route.receiver_options
    direct = options["module"] == "110"
    third = {"lumbar_position": 4} if direct and not route.sid.endswith(":two") else {}
    bed = (
        Direct(
            options["layout"],
            bytes.fromhex(options.get("firmware", "0301")),
            silent_light_level=options.get("silent_light_level"),
        )
        if direct
        else OldOrNew(options.get("old", False))
    )
    extra: dict[str, dict[str, Any]] = {
        "comfort": {
            "service": "skye_nightstand.comfort",
            "data": {
                "head_position": 25,
                "foot_position": 10,
                "head_massage": 5,
                "foot_massage": 3,
                **third,
            },
        },
        "comfort:stop": {**method("stop_all"), "before": {"wait_ms": 45000}},
    }
    if options.get("old"):
        extra["wake_up"] = {
            "service": "skye_nightstand.wake_up",
            "data": {"head_position": 1, "foot_position": 0, "head_massage": 5, "foot_massage": 3},
        }
        extra["wake_up:complete"] = {**method("stop_all"), "before": {"wait_ms": 90000}}
    else:
        extra["set_alarm:1"] = _alarm(6, **third)
    for zone in ("head", "foot"):
        for direction in ("up", "down"):
            control = f"massage_{zone}_{direction}"
            extra[f"seed:{control}"] = method("set_massage_intensity", zone, 5)
            extra[f"release:{control}"] = method("hold_control", control, 1100)
            extra[f"stop:{control}"] = stop(method("hold_control", control, 5000), True, 0.6)
    extra["timer:start"] = method("set_massage_timer", 10)
    extra["timer:complete"] = {**method("stop_all"), "before": {"wait_ms": 601000}}
    if direct:
        extra["set_alarm:2"] = _alarm(7, slot=2, **third)
        extra["set_alarm:off"] = method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": False,
                    "weekdays": [],
                    "reference_time": "local_start",
                    "record_identity": None,
                    "slot_provided": False,
                    "confirm_slot_overwrite": True,
                }
            },
        )
        extra["brightness:45"] = method("set_light_level", 45)
        extra["brightness:44"] = method("set_light_level", 44)
    if not options.get("old"):
        setting = extra["comfort"]["data"]
        alarms = [{"at": "06:15:17", "comforts": [setting]}]
        if direct:
            # An empty entry consumes a slot. Both routine steps reuse the next one.
            flat = dict.fromkeys(setting, 0)
            alarms.extend([
                {"at": "06:20:00", "comforts": []},
                {"at": "07:00:05", "comforts": [setting, flat]},
            ])
        extra["reload_alarms"] = {
            "service": "skye_nightstand.reload_alarms",
            "data": {"alarms": alarms},
        }
    extra["fault:link_loss"] = method("move_back_up")
    extra["after_reconnect:stop"] = method("move_back_stop")
    extra["after_reconnect:identify"] = press("skye_identify")
    return Recipe(
        bed,
        startup=("settle_notifications",),
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=3,
    )
