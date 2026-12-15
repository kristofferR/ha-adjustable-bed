"""GM Bed Control 3.0.2. Ordered synthetic handles, no fixed receiver UUIDs.

Frozen per-form attempts and whole-value replies. The unsolicited alarm-set
report models an already set alarm. This protocol has no reported positions.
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
    subscribed: bool = False
    reported: bool = False
    ready: bool = False
    active: str | None = None
    clear_at: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        frame = data.hex()
        if action == "before":
            if not self.ready or self.active is not None or self.clear_at is not None:
                raise ValueError("Incomplete startup, movement or alarm")
        elif action == "subscribe" and uuid == self.rx:
            self.subscribed = True
            self.ready = self.raw
        elif action == "disconnect":
            self.subscribed = self.ready = False
            self.active = self.clear_at = None
        elif action != "write" or uuid != self.tx or not self.subscribed:
            raise ValueError("Unexpected GATT operation")
        elif not self.ready:
            if frame != "6e02010071":
                raise ValueError("Expected service-ready probe")
            self.ready = True
            notify(self.rx, bytes.fromhex("6e09010078"))
            notify(self.rx, bytes.fromhex("6e07010177"))
        elif self.clear_at is not None:
            if frame != "6e06000074" or now_ms - self.clear_at < 50:
                raise ValueError("Alarm clear time step missing or too early")
            self.clear_at = None
            notify(self.rx, bytes.fromhex("6e07010278"))
        elif not self.raw and frame == "6e05000073":
            self.clear_at = now_ms
        elif not self.raw and frame == "6e03010072":
            notify(self.rx, bytes.fromhex("6e09010078"))
        elif frame == self.release:
            self.active = None
        elif frame not in self.allowed:
            raise ValueError(f"Unexpected remote key {frame}")
        elif frame in self.held:
            self.active = frame
        if action == "write" and self.raw and not self.reported:
            notify(self.rx, bytes.fromhex("6e07010177"))
            self.reported = True
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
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
        extra["recover"] = method("async_resume_session")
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
    bed = Bed(tx, rx, raw, allowed, held, release)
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
    return Recipe(bed, extra=extra, lease_control="key_1" if model in ("GVRM", "BERM") else None)
