"""GM Bed Control 3.0.0. Ordered synthetic GATT, no handshake or application replies."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.wire_calls import press

from . import Notify, Recipe, Route, gatt_properties

_VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "tests/fixtures/gmcontrol_vectors.json").read_text()
)

# The app stores zero gravity on these remotes with memory 3's code. This one is zero
# gravity's own, from the vendor's later apps.
_ZERO_GRAVITY_SAVES = ("U1RM", "Y2RM")


class Receiver:
    """Accept the selected form's gestures only, including a separate release."""

    def __init__(self, code: str, writer: str):
        self.writer = writer
        self.allowed: set[bytes] = set()
        self.streams: set[bytes] = set()
        self.pending = b""
        if code in _ZERO_GRAVITY_SAVES:
            self.allowed.add(b"fff")
        for ids in _VECTORS["screens"][code].values():
            for ref in ids:
                mode, _, writes = _VECTORS["events"][ref]
                frame = bytes.fromhex(writes)
                if mode in (1, 7):
                    self.streams.add(frame)
                elif mode == 4:
                    self.allowed.add(frame[:-1])
                elif mode in (3, 5):
                    self.allowed.add(frame)
                    if code == "T1RM" and mode == 5:
                        self.allowed.add(frame + frame[:1])  # Set can enable the timer.

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.pending = b""
        elif action == "before":
            if self.pending:
                raise ValueError("Missing GM Bed Control release")
        elif action != "write" or uuid != self.writer or len(data) != 1:
            raise ValueError("Expected a single byte on the second characteristic")
        elif data == b"n":
            if self.pending and self.pending not in self.allowed | self.streams:
                raise ValueError("Incomplete GM Bed Control batch")
            self.pending = b""
        elif self.pending in self.streams and data == self.pending[-1:]:
            pass  # Continued hold, without another prefix.
        elif self.pending in self.streams and data in self.streams:
            self.pending = data  # R2RM's Stop key, after the motor key that ends a position.
        else:
            self.pending += data
            if not any(seq.startswith(self.pending) for seq in self.allowed | self.streams):
                raise ValueError("Unknown GM Bed Control gesture")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> None:
        return None


def build(route: Route) -> Recipe | None:
    code = route.variant if route.variant not in (None, "auto") else route.entry_data.get("protocol_variant")
    if not isinstance(code, str) or code not in _VECTORS["screens"]:
        return None
    services = list(route.layout.get("services", {}).values())
    if len(services) < 3 or len(services[2]) < 2:
        return None
    writer = services[2][1]
    if not {"write", "write-without-response"}.intersection(gatt_properties(route.layout, writer)):
        return None
    extra = {}
    if code in {"I1RM", "U5RM"}:
        extra["light:alternate"] = press("gmcontrol_under_bed_light")
    return Recipe(
        Receiver(code, writer), connect=("async_on_connect",), renew=(1200, 800), extra=extra
    )
