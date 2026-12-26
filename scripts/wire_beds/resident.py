"""Resident Adjustable Base 1.0.0 (1), com.okin.resident.release P1, E04-E13.

Only the live 36_33_01a catalog and parser vectors apply. Model text, initial
timer selection, cycling once per press, injection of malformed samples and
link loss are synthetic. The app ignores model contents and clock replies.
HA safely ignores the matching short frame that throws in the app.
There is no side selection, position report, memory programming or alarm.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_NOTIFY = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_CLOCK = b"\x08\x02\xe1\x80\x01"
_TIMER = b"\x00\x04"
_STOP = b"\x08\x02" + bytes(8)
_FRAGMENT = b"\x09\xfe\x16" + bytes(17)
_REPORT = b"\x09\x0b" + bytes(8)
_THIRTY = _REPORT + b"\x03"
# E10: short samples and two FE16 assemblies. Neither tail should publish.
_IGNORED = (b"\x09\x0b", b"\x09\x0b\x00", _FRAGMENT, _THIRTY, _FRAGMENT, b"\x01\x02", _THIRTY)
_START = ("async_discover_capabilities", "async_on_connect")
_MISSING = "Resident requires its exact write, notification and model-read roles"
_LOST = "Resident BLE session changed or disconnected"

# The catalog's first four bytes in transport order. The remaining four are zero.
_KEYS = {
    "head_up": "00000001",
    "head_down": "00000002",
    "foot_up": "00000004",
    "foot_down": "00000008",
    "head_foot_up": "00000005",
    "head_foot_down": "0000000a",
    "flat": "08000000",
    "zero_g": "00001000",
    "lounge": "00002000",
    "tv_pc": "00004000",
    "anti_snore": "00008000",
    "memory_1": "00010000",
    "memory_2": "00040000",
    "light_toggle": "00020000",
    "massage_switch": "00000100",
    "massage_off": "02000000",
    "strength_up": "00000c00",
    "strength_down": "01800000",
    "massage_timer": "00000200",
}
_CONTROLS = {bytes.fromhex(f"0802{word}00000000"): key for key, word in _KEYS.items()}

# Only these actions reach a live-link check after the missing-model refusal.
_PROBES = {
    *(
        f"{axis}_{action}"
        for axis in ("head", "back", "legs", "feet")
        for action in ("up", "down", "stop")
    ),
    "lumbar_stop",
    "preset_lounge",
    "massage_head_down",
    "massage_head_up",
    "massage_intensity_down",
    "massage_mode_step",
}
_ACTIONS = {
    *(f"hold_{key}" for key in _KEYS),
    *(
        f"cover:{axis}_{action}"
        for axis in ("back", "legs")
        for action in ("open", "close", "stop")
    ),
    *(f"stop:{axis}_{action}" for axis in ("back", "legs") for action in ("open", "close")),
    "stop_all",
    "preset_flat",
    "preset_zero_g",
    "preset_tv",
    "preset_anti_snore",
    "memory_recall_1",
    "memory_recall_2",
    "lights_toggle",
    "move_back_legs_up",
    "massage_toggle",
    "massage_off",
    "massage_intensity_up",
    "sync_clock",
    "button:resident_check_massage",
}


class Resident:
    # Two refreshes, loss at 455 ms, failed refresh at 600 ms, final STOP attempt at 900 ms.
    loss_deadline_ms = 900

    def __init__(self, *, missing_model: bool = False) -> None:
        self.refusal = {"error": "ValueError", "detail": _MISSING} if missing_model else None
        self._timer = 1
        self._samples_sent = False
        self._lost_during_move = False
        self._reset_link()

    def _reset_link(self) -> None:
        self._subscribed_at: int | None = None
        self._active: str | None = None
        self._first_stop: int | None = None
        self._timer_due = False
        self._clock_due = False
        self.clock: datetime | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if self.refusal:
            if action != "before":
                raise ValueError("Resident must reject missing model information before GATT")
        elif action == "disconnect":
            self._lost_during_move = self._active == "head_foot_down" and self._first_stop is None
            self._reset_link()
        elif action == "subscribe" and uuid == _NOTIFY and self._subscribed_at is None:
            self._subscribed_at = now_ms
        elif self._subscribed_at is None:
            raise ValueError("Resident requires a notification subscription")
        elif action == "before":
            if self._active or self._first_stop is not None or self._timer_due or self._clock_due:
                raise ValueError("Resident command ended without both releases or queries")
        elif action == "read" and uuid == _MODEL:
            if now_ms - self._subscribed_at < 1000:
                raise ValueError("Resident model read too early")
            return b"Test Base"
        elif action == "write" and uuid == _WRITE:
            self._write(data, now_ms, notify)
        else:
            raise ValueError("Unknown Resident operation or endpoint")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self._timer_due and data != _TIMER:
            raise ValueError("Resident massage STOP requires a timer query")
        if self._clock_due and data not in (_TIMER, _CLOCK):
            raise ValueError("Resident clock set requires a clock query")
        if data == _TIMER:
            self._timer_due = False
            if not self._samples_sent:
                for chunk in _IGNORED:
                    notify(_NOTIFY, chunk)
                self._samples_sent = True
            notify(_NOTIFY, _REPORT + bytes([self._timer]))
        elif data == _CLOCK and self._clock_due:
            self._clock_due = False
        elif len(data) == 9 and data.startswith(b"\xe7\x80\x01") and not self._clock_due:
            self.clock = datetime(1900 + data[3], 1 + data[4], data[5], data[6], data[7], data[8])
            self._clock_due = True
        elif data == _STOP:
            if self._first_stop is not None and now_ms - self._first_stop != 300:
                raise ValueError("Resident release must repeat after 300 ms")
            self._timer_due = bool(
                self._active and self._active.startswith(("massage_", "strength_"))
            )
            if self._first_stop is None:
                self._first_stop = now_ms
            else:
                self._active = self._first_stop = None
        elif key := _CONTROLS.get(data):
            if self._first_stop is not None or self._active not in (None, key):
                raise ValueError("Resident key changed before both releases")
            if not self._active and key == "massage_timer":
                self._timer = self._timer % 3 + 1
            self._active = key
        else:
            raise ValueError("Unknown Resident key or clock record")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal:
            if name == "connect" and not declared and (error, detail) == ("ValueError", _MISSING):
                return "Resident requires a readable model characteristic, even though it ignores the value."
            if name in (_ACTIONS if declared else _PROBES) and (error, detail) == (
                "ConnectionError",
                _LOST,
            ):
                return "No session was established without the model-read role."
        if not declared and error == "KeyError":
            if name in ("lumbar_up", "lumbar_down") and detail == repr(name):
                return "Resident has only head, foot and combined motion."
            if name in ("lights_on", "lights_off") and detail == repr(
                name.replace("lights_", "light_")
            ):
                return "Resident has only a light toggle."
        if (
            not declared
            and name in ("memory_program_1", "memory_program_2")
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support saving memory presets."
        ):
            return "Resident M1 and M2 only recall positions."
        if (
            self._lost_during_move
            and name == "fault:link_loss"
            and declared
            and (error, detail) == ("ConnectionError", _LOST)
        ):
            return "The combined move lost its link before the next refresh or STOP pair."
        if (
            not self.refusal
            and name == "combined:opposed"
            and declared
            and error == "ValueError"
            and detail == "Resident combines back and legs only in the same direction"
        ):
            return "Resident only combines both axes up or both axes down."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "resident"
        or route.variant not in (None, "auto")
        or not {_WRITE, _NOTIFY} <= set(services.get(_SERVICE, ()))
        or "write" not in props.get(_WRITE, ())
        or not {"notify", "indicate"}.intersection(props.get(_NOTIFY, ()))
    ):
        return None
    if set(services) == {_SERVICE} and set(services[_SERVICE]) == {_WRITE, _NOTIFY}:
        return Recipe(Resident(missing_model=True), connect=_START)
    if _MODEL not in services.get(_INFO, ()) or "read" not in props.get(_MODEL, ()):
        return None
    return Recipe(
        Resident(),
        connect=_START,
        lease_control="head_foot_up",
        renew=(1200, 800),
        loss_after_ms=455,
        extra={
            "combined:opposed": method("move_simultaneously", "back", True, "legs", False),
            "fault:link_loss": method("hold_control", "head_foot_down", 1000),
            "after_reconnect:timer": method("massage_mode_step"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
        },
    )
