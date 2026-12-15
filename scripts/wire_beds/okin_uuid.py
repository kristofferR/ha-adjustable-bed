"""Okimat handsets 82417 and 93332 on the plain, already bonded route.

No dedicated report. See docs/beds/okin-nframe.md (Okimat and Responses),
the pre-v5 literals in tests/okin_nframe_vectors.py, tools/okin_remotes/master.json
and the September handset tables pinned by v4.4.2's test_furnimove_profiles.py.
They include Reset out (55) and distinct Reset in words. The optional readable FFE4,
three prefix bytes, initial counts, linear travel, report timing, probe times
and dropped link are synthetic. Reset keys have no assumed physical effect.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_POSITION_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_POSITION = "0000ffe4-0000-1000-8000-00805f9b34fb"
_GATEWAY = "92111420-72ab-4564-62ef-2a881286a6b0"
_GATEWAY_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"

_TRAVEL = {1: (1, 0), 2: (-1, 0), 4: (0, 1), 8: (0, -1), 0xAA: (-1, -1)}
_LIGHT = 0x20000
_SAVE = 0x10000
# 93332 uses the same down word (20) for the tilt and feet keys.
_EXTRA_93332 = {0x10, 0x20, 0x40, 0x100, 0x1000, 0x2000, _SAVE}
_UNAVAILABLE = {
    "preset_zero_g": "the Zero G preset",
    "preset_anti_snore": "the Anti-snore preset",
    "child_lock_toggle": "the child lock",
}
_MISSING_82417 = {
    "memory_recall_1": "memory preset 1",
    "memory_program_1": "saving memory presets",
    "sync_positions": "syncing both sides",
}


class Okimat:
    loss_deadline_ms = 221  # Third 7 ms write, after two 107 ms pulse intervals.
    loss_write_count = 3

    def __init__(self, handset: str, feedback: bool) -> None:
        self.handset = handset
        self.keys = {0, _LIGHT, 0x55, *_TRAVEL}
        self.keys.update({0x100000AA} if handset == "82417" else _EXTRA_93332)
        self.feedback = feedback
        self.subscribed = False
        self.head, self.foot = 8000, 4000
        self.key = 0
        self.last_ms = 0
        self.lost_moving = False

    def _position(self) -> bytes:
        return bytes(3) + self.head.to_bytes(2, "little") + self.foot.to_bytes(2, "little")

    def _advance(self, now_ms: int) -> bool:
        elapsed = now_ms - self.last_ms
        self.last_ms = now_ms
        if not self.feedback or self.key not in _TRAVEL:
            return False
        head, foot = self.head, self.foot
        dh, df = _TRAVEL[self.key]
        self.head = min(16000, max(0, head + dh * elapsed))
        self.foot = min(12000, max(0, foot + df * elapsed))
        return (self.head, self.foot) != (head, foot)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._advance(now_ms)
            self.lost_moving = self.key == 1
            self.key = 0
            self.subscribed = False
        elif action == "before":
            if self.key not in (0, _LIGHT, _SAVE):
                raise ValueError("Okimat press ended without STOP")
            self.key = 0
        elif action == "subscribe" and uuid == _POSITION and self.feedback:
            self.subscribed = True
            notify(_POSITION, self._position())
        elif action == "read" and uuid == _POSITION and self.feedback:
            self._advance(now_ms)
            return self._position()
        elif action == "write" and uuid == _WRITE:
            if len(data) != 6 or data[:2] != b"\x04\x02":
                raise ValueError("Expected a plain Okimat frame")
            word = int.from_bytes(data[2:], "big")
            if self.key == _LIGHT or (self.key == _SAVE and word != _SAVE):
                raise ValueError("Unexpected extra write after an Okimat light or save key")
            if self.key and word not in (self.key, 0):
                raise ValueError("Okimat key changed before STOP")
            if word not in self.keys:
                raise ValueError(f"Key absent from Okimat handset {self.handset}")
            if self._advance(now_ms) and self.subscribed:
                notify(_POSITION, self._position())
            self.key = word
        else:
            raise ValueError("Unexpected Okimat GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_moving
            and declared
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "Not connected to bed")
        ):
            return "The link dropped during back-up, before STOP could reach the receiver."
        feature = _UNAVAILABLE.get(name)
        if self.handset == "82417" and name in _MISSING_82417:
            feature = _MISSING_82417[name]
        if (
            not declared
            and feature
            and error == "ServiceValidationError"
            and detail == f"Contract Test Bed does not support {feature}."
        ):
            return f"Okimat handset {self.handset} has no key for {feature}."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    handset = "82417" if route.variant in (None, "auto") else route.variant
    if (
        route.bed_type != "okin_uuid"
        or handset not in ("82417", "93332")
        or _WRITE not in services.get(_SERVICE, ())
        or "write" not in props.get(_WRITE, props.get("*", ("write",)))
        or _GATEWAY_NAME in services.get(_GATEWAY, ())
    ):
        return None
    feedback = any(_POSITION in chars for chars in services.values())
    if feedback and (
        _POSITION not in services.get(_POSITION_SERVICE, ())
        or not {"read", "notify"}.issubset(props.get(_POSITION, props.get("*", ("read", "notify"))))
    ):
        return None
    return Recipe(
        Okimat(handset, feedback),
        startup=("settle_notifications",) if feedback else (),
        finite=FiniteProbe(cover("back", "open"), expire_ms=550, stop_ms=250),
        loss_after_ms=217,
        extra={
            "fault:link_loss": cover("back", "open"),
            "after_reconnect:back_close": cover("back", "close"),
            "after_reconnect:read": method("read_positions"),
        },
    )
