"""Saatva 1.1.0 (7), P1 V01–V21/V23–V26 and the targetSides selector cases.

One physical receiver per route. Only the split top has two addressable
heads. P1 has no replies or release packet. GATT properties, the 7 ms
write duration and established-link loss are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_SERVICE = "0000fee9-0000-1000-8000-00805f9b34fb"
_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
_SPLIT_TOP = "bt3000fh_split_top"
_LAYOUTS = {
    "bt2000_standard": "standard",
    "bt2000_split": "split",
    "bt3000_standard": "standard",
    "bt3000_split": "split",
    _SPLIT_TOP: "splitTop",
}
_MOTORS = {0x24, 0x25, 0x26, 0x27}
_HEAD = {0x24, 0x25, 0x4C, 0x4D}
_BASE = _MOTORS | {0x31, 0x45, 0x46, 0x2B, 0x2C, 0x2E, 0x2F}
_PLUS = _BASE | {0x58, 0x4C, 0x4D, 0x4E, 0x4F, 0x5D, 0x48, 0x5F, 0x63, 0x3C}


class Saatva:
    loss_deadline_ms = 200  # The third refresh finds the dropped link.

    def __init__(self, variant: str) -> None:
        self.split_top = variant == _SPLIT_TOP
        self.keys = _BASE if variant.startswith("bt2000_") else _PLUS
        self.first: tuple[int, int] | None = None
        self.tick_ms = 0
        self.sent_right = self.lost_held = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_held = self.first == (1, 0x24) and now_ms - self.tick_ms < 100
            self.first = None
        elif action == "before":
            # The gesture ends by ceasing refresh, even when STOP cuts a pair short.
            self.first = None
        elif action == "write" and uuid == _WRITE:
            if len(data) != 5 or data[:2] != b"\x6e\x01" or data[4] != sum(data[:4]) & 255:
                raise ValueError("Invalid Saatva P1 frame")
            side, key = data[2:4]
            if key not in self.keys or (
                side and not (side == 1 and self.split_top and key in _HEAD)
            ):
                raise ValueError(f"Unavailable Saatva side or key {data.hex()}")
            self._press(side, key, now_ms)
        else:
            raise ValueError(f"Unexpected Saatva {action} on {uuid}")
        return b""

    def _press(self, side: int, key: int, now_ms: int) -> None:
        if self.first is not None:
            gap = now_ms - self.tick_ms
            if self.first == (0, key) and side == 1 and not self.sent_right and gap == 7:
                self.sent_right = True
                return
            if self.first != (side, key) or key not in _MOTORS or gap != 100:
                raise ValueError("Unexpected Saatva repeat or side order")
        self.first = side, key
        self.tick_ms = now_ms
        self.sent_right = False

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not self.split_top or not declared:
            return None
        if (
            self.lost_held
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The receiver lost its link during a right-head refresh sequence."
        if (
            name == "right:test_head"
            and error == "ServiceValidationError"
            and detail == "This runs on the left side. Select the bed or its left side."
        ):
            return "The setup test only raises the first head."
        return None


def build(route: Route) -> Recipe | None:
    variant = route.variant
    if (
        route.bed_type != "saatva"
        or variant is None
        or variant not in _LAYOUTS
        or route.entry_data.get("protocol_variant") != variant
        or route.entry_data.get("product_type") != _LAYOUTS[variant]
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
        or not {"write", "write-without-response"}.issubset(
            route.layout.get("properties", {}).get(_WRITE, ())
        )
    ):
        return None

    bed = Saatva(variant)
    extra: dict[str, Description] = {}
    if bed.split_top:
        extra["left:head_up"] = {**method("move_back_up"), "side": "left"}
        for key, call in (
            ("right:head_down", method("move_back_down")),
            ("right:massage_head_up", method("massage_head_up")),
            ("right:foot_down", method("move_legs_down")),
            ("right:flat", method("preset_flat")),
            ("right:lights_toggle", method("lights_toggle")),
            ("right:memory_recall_1", method("preset_memory", 1)),
            ("right:test_head", method("test_head")),
            ("fault:link_loss", method("move_back_up")),
            ("right:head_up", method("move_back_up")),
        ):
            extra[key] = {**call, "side": "right"}
    return Recipe(
        bed,
        extra=extra,
        pulse_lease=True,
        renew=(1200, 800),
        loss_after_ms=150 if bed.split_top else None,
    )
