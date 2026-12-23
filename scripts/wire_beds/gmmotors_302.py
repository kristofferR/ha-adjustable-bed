"""GM Bed Control 3.0.2. Ordered synthetic handles, no fixed receiver UUIDs.

Frozen per-form attempts and whole-value replies. No reported positions.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from scripts.wire_calls import method, press, steps

from . import FiniteProbe, Notify, Recipe, Route

_VECTORS = json.loads((Path(__file__).parents[2] / "tests/fixtures/gmmotors_302.json").read_text())


@dataclass
class Bed:
    tx: str
    rx: str
    raw: bool
    allowed: set[str]
    held: set[str]
    release: str
    selectors: set[int]
    subscribed: bool = False
    reported: bool = False
    ready: bool = False
    active: str | None = None
    queried: bool = False
    alarm_low: tuple[int, int] | None = None
    recovering: bool = False
    loss_deadline_ms = 7

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        frame = data.hex()
        if action == "before":
            if not self.ready or self.recovering or self.active is not None or self.queried:
                raise ValueError("Incomplete startup, movement or alarm")
        elif action == "subscribe" and uuid == self.rx:
            self.subscribed = True
            self.ready = self.raw
        elif action == "disconnect":
            self.subscribed = self.ready = self.queried = False
            self.active = self.alarm_low = None
            self.recovering = not self.raw
        elif action != "write" or uuid != self.tx or not self.subscribed:
            raise ValueError("Unexpected GATT operation")
        elif not self.ready:
            if frame != "6e02010071":
                raise ValueError("Expected service-ready probe")
            self.ready = True
            if not self.selectors:
                notify(self.rx, bytes.fromhex("6e09010078"))
        elif self.recovering and frame == "6e03010072":
            self.recovering = False
        elif self.queried:
            if len(data) != 5 or data[0] != 0x6E or sum(data[:4]) & 255 != data[4]:
                raise ValueError("Malformed alarm frame")
            if self.alarm_low is None:
                if data[1] != 5 or data[3]:
                    raise ValueError("Expected low minute byte first")
                self.alarm_low = (data[2], now_ms)
            else:
                low, at = self.alarm_low
                minutes = low + (data[2] << 8)
                if data[1] != 6 or now_ms - at < 50 or minutes >= 1440:
                    raise ValueError("Invalid high minute byte or gap")
                if data[3] not in (self.selectors if minutes else {0}):
                    raise ValueError("Unsupported alarm selection")
                self.queried = False
                self.alarm_low = None
                notify(self.rx, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        elif self.selectors and frame == "6e08010178":
            self.queried = True
            notify(self.rx, bytes.fromhex("6e09010078"))
        elif frame in (self.release, "6e01006edd"):
            self.active = None
        elif frame not in self.allowed:
            raise ValueError(f"Unexpected remote key {frame}")
        elif frame in self.held:
            self.active = frame
        if action == "write" and self.raw and not self.selectors and not self.reported:
            # An unsolicited report can arrive even when the remote has no alarm menu.
            notify(self.rx, bytes.fromhex("6e07010177"))
            self.reported = True
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not self.selectors and name == "alarm:cancel" and error == "ServiceValidationError":
            return "This remote has no alarm choices. Clearing must be refused before probing."
        if (
            name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The injected link loss interrupts recall. Recovery must not replay it."
        return None


def build(route: Route) -> Recipe | None:
    model = route.variant
    if model is None or model not in _VECTORS and model != "TE00":
        return None
    first, second = list(route.layout["services"].values())[2][:2]
    raw = "write" in route.layout["properties"][second]
    index = int(not raw)
    tx, rx = (second, first) if raw else (first, second)
    allowed: set[str] = set()
    held: set[str] = set()
    extra = {}
    if model == "TE00":
        allowed.update(pair[index] for pair in _VECTORS["playback"].values())
        extra["record:loop"] = steps(
            method("recording", "record"),
            method("recording", "head_up"),
            method("recording", "finish"),
            method("recording", "play", 3),
            method("recording", "stop"),
        )
    else:
        for number, (mode, branches, _up, pair) in enumerate(_VECTORS[model], 1):
            allowed.add(pair[index])
            for branch in branches:
                if (frame := branch[index]) is not None:
                    allowed.add(frame)
                    if mode in (1, 7):
                        held.add(frame)
            if mode == 7 and raw:
                allowed.add("6d")
            if branches[0][index] is not None:
                extra[f"key:{number}"] = method("press", number)
    if not raw:
        # Resuming the same link must not send the reconnect command.
        extra["recover"] = method("async_resume_session")
    fault = None
    if not raw and model == "B8TT":
        fault = 3
        extra["fault:link_loss"] = method("preset_memory", 1)
        extra["after_reconnect:hold"] = method("hold_control", "key_1", 400)
    alarms = _VECTORS["alarms"].get(model, [])
    if alarms:
        for _, _, wake, massage, _, _, _ in alarms:
            extra[f"alarm:{wake}" + ("+massage" if massage else "")] = method(
                "configure_alarm",
                {
                    "alarm": {
                        "enabled": True,
                        "hour": 7,
                        "minute": 15,
                        "wake_action": wake,
                        "massage": massage,
                        "reference_time": "local_start",
                        "weekdays": [],
                        "record_identity": None,
                    }
                },
            )
    if alarms or not raw:
        extra["alarm:cancel"] = method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": False,
                    "reference_time": "local_start",
                    "weekdays": [],
                    "time_provided": False,
                    "record_identity": None,
                }
            },
        )
    if model == "T1RM":
        extra["armed"] = steps(press("gm_arm"), method("press", 1))
    if model == "GVRM":
        extra["leg"] = steps(press("gm_select_1"), method("press", 1))
    if model == "U3RM":
        extra["lounge"] = steps(method("preset_memory", 1), method("press", 3))
    release = "6e" if raw else "6e01006edd" if model == "I4RM" else "6e0100006f"
    bed = Bed(tx, rx, raw, allowed, held, release, {bytes.fromhex(row[-1])[3] for row in alarms})
    if model == "TE00":
        return Recipe(
            bed,
            extra=extra,
            finite=FiniteProbe(method("recording", "play", 3), 250, 150),
            lease_setup=steps(
                method("recording", "record"),
                method("recording", "head_up", 1),
                method("recording", "finish"),
            ),
        )
    return Recipe(
        bed,
        extra=extra,
        loss_after_ms=fault,
        lease_control="key_1" if model in ("GVRM", "BERM") else None,
    )
