"""Rondure / 1500 Tilt Base Remote (com.sfd.rondure_hump), FFE9 route only.

The Rondure section of docs/beds/keeson.md and the pre-v5 literals in
tests/keeson_vectors.py describe E5/E6. App 1.2.0 repeats the direction key
every 100 ms, sends Flat once, and releases directions with a zero key. The guide gives no timer packet layout, so
the receiver stays silent. Properties, link loss and probe times are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method, steps

from . import FiniteProbe, Notify, Recipe, Route
from ._keeson_frames import FFE_WRITE, key_word

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_SIDES = {None: 0, "auto": 0, "both": 0, "side_a": 1, "side_b": 2}
_MOTORS = {1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80}
_PRESETS = {0x100, 0x1000, 0x2000, 0x4000, 0x8000, 0x08000000}
_MASSAGE = {0x400, 0x800, 0x80000, 0x100000, 0x200000, 0x400000}
_LIGHT = 0x20000
_MEMORY = {
    "memory_recall_1": "Contract Test Bed does not support memory presets.",
    "memory_program_1": "Contract Test Bed does not support saving memory presets.",
}


class Rondure:
    loss_deadline_ms = 121  # Third write completes after two 50 ms gaps and three 7 ms writes.

    def __init__(self, side: int) -> None:
        self.side = side
        self.active = 0
        self.lost_during_move = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_during_move = self.side == 2 and self.active == 2
            self.active = 0
        elif action == "before":
            if self.active:
                raise ValueError("Rondure movement ended without a zero key")
        elif action == "write" and uuid == FFE_WRITE:
            key = key_word("e6side" if self.side else "e5le", data)
            if key is None or (self.side and data[7] != self.side):
                raise ValueError("Wrong Rondure side or frame")
            if self.active and key not in (0, self.active):
                raise ValueError("Rondure key changed before release")
            if key == 0 or key in _MOTORS:
                self.active = key
            elif key not in _PRESETS and key not in _MASSAGE and key != _LIGHT:
                raise ValueError("Unknown Rondure key")
        else:
            raise ValueError("Rondure expects only FFE9 writes")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _MEMORY
            and error == "ServiceValidationError"
            and detail == _MEMORY[name]
        ):
            return "Rondure has factory presets and no programmable memory slots."
        if (
            declared
            and self.lost_during_move
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "Side B lost its link during the third head-down write."
        return None


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type != "rondure"
        or route.variant not in _SIDES
        or FFE_WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
    ):
        return None
    side = _SIDES[route.variant]
    extra = {
        "massage_lumbar_toggle": method("massage_lumbar_toggle"),
        "massage_mode_2": method("massage_mode_2"),
        "massage_mode_3": method("massage_mode_3"),
    }
    if side == 2:
        extra["fault:link_loss"] = cover("back", "close")
        extra["after_reconnect:back_close"] = cover("back", "close")
        extra["after_reconnect:light"] = method("lights_toggle")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    extra["stop_after_anti_snore"] = steps(method("preset_anti_snore"), method("stop_all"))
    extra["cover_stop_after_flat"] = steps(method("preset_flat"), cover("back", "stop"))
    return Recipe(
        Rondure(side),
        finite=FiniteProbe(cover("back", "open"), expire_ms=550, stop_ms=250),
        loss_after_ms=117 if side == 2 else None,
        extra=extra,
    )
