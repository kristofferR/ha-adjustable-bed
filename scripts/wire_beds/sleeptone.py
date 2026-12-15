"""Sleeptone 1.0.3 (4), S5000. The receiver is independent of the product codecs.

The two routes report massage and alarm settings, never travel. Subscription
and query replies here are synthetic deliveries of the app's parser examples.
They do not imply a write acknowledgement or a physical position.
"""

from __future__ import annotations

import json
from datetime import datetime
from functools import cache
from pathlib import Path

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_SERVICES = {
    "box15": ("0000ffe5" + _BT, "0000ffe0" + _BT),
    "box24": (_UART, _UART),
}


@cache
def _vectors() -> dict:
    return json.loads(
        (Path(__file__).resolve().parents[2] / "tests/fixtures/sleeptone.json").read_text()
    )


def _clock(data: bytes, box15: bool) -> bool:
    if box15:
        if len(data) != 10 or data[:3] != b"\xe7\x80\x01" or sum(data) % 256 != 255:
            return False
        year, month, day, hour, minute, second = data[3:9]
        datetime(1900 + year, month, day, hour, minute, second)
        return True
    if len(data) != 9 or data[:2] != b"\x07\x04":
        return False
    year, month, day, weekday, hour, minute, second = data[2:]
    return datetime(2000 + year, month, day, hour, minute, second).isoweekday() == weekday


class Sleeptone:
    def __init__(self, branch: str) -> None:
        samples = _vectors()[branch]
        self.writer, self.notifier = samples["write"], samples["notify"]
        self.box15 = branch == "box15"
        self.frames = {bytes.fromhex(value): name for name, value in samples["frames"].items()}
        reports = samples["reports"]
        self.massage = bytes.fromhex(reports["massage-23" if self.box15 else "massage"]["input"])
        self.alarm = bytes.fromhex(reports["alarm" if self.box15 else "alarm-memory-a"]["input"])
        self._subscribed = False
        self._held: str | None = None
        self._last_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.notifier and not self._subscribed:
            self._subscribed = True
            notify(uuid, self.massage)
        elif action == "before":
            if self._held is not None:
                raise ValueError("Sleeptone press missing STOP")
        elif action == "write" and uuid == self.writer and self._subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected Sleeptone {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        key = self.frames.get(data)
        elapsed = now_ms - self._last_ms
        if key == "stop":
            if self._held is not None and not 200 <= elapsed <= 400:
                raise ValueError("Sleeptone STOP outside the release window")
            self._held = None
        elif self._held is not None:
            if self._held != key or elapsed != 200:
                raise ValueError("Expected matching Sleeptone refresh after 200 ms or STOP")
        elif key == "query_alarm":
            notify(self.notifier, self.alarm)
        elif key == "query_massage":
            notify(self.notifier, self.massage)
        elif key and key.startswith("alarm_"):
            # A simulated readback uses the corresponding parser's field order.
            self.alarm = data[:7] if self.box15 else b"\xa5\x0c\0\0" + data[2:6]
        elif key is None or key == "clock":
            if not _clock(data, self.box15):
                raise ValueError(f"Unknown Sleeptone frame: {data.hex()}")
        else:
            self._held = key
        self._last_ms = now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        unsupported = {
            "memory_recall_1": "Contract Test Bed does not support memory recall.",
            "memory_program_1": "Contract Test Bed does not support memory programming.",
        }
        if not declared and error == "ServiceValidationError" and unsupported.get(name) == detail:
            return "S5000 only offers Memory A and B as alarm effects."
        return None


def build(route: Route) -> Recipe | None:
    variant = route.variant
    if route.bed_type != "sleeptone" or not variant or variant not in _SERVICES:
        return None
    write_service, notify_service = _SERVICES[variant]
    bed = Sleeptone(variant)
    services, props = route.layout.get("services", {}), route.layout.get("properties", {})
    if (
        bed.writer not in services.get(write_service, ())
        or bed.notifier not in services.get(notify_service, ())
        or "write" not in props.get(bed.writer, ())
        or not {"notify", "indicate"}.intersection(props.get(bed.notifier, ()))
    ):
        return None
    return Recipe(bed, renew=(1250, 750), stop_ms=1475)
