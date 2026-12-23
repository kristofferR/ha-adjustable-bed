"""Diamond Mattress com.diamondmattress.control 17, layouts AF-DM05 and AF-DM06.

The app writes one characteristic, never reads or subscribes, and sends nothing
when a motor button is released. The GATT properties and the write time are
synthetic, and what a key does on the base is unverified.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route, gatt_properties

_SERVICE = "0000fee9-0000-1000-8000-00805f9b34fb"
_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
_MOTORS = bytes.fromhex("24252627")
_TAPS = bytes.fromhex("31454658592e2f3c")
_MASSAGE_AND_SAVE = bytes.fromhex("4c4e482b2c")
_REFRESH_MS = 150
_NOT_CONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)


class DiamondMattress:
    loss_deadline_ms = 2 * _REFRESH_MS  # The third refresh finds the dropped link.

    def __init__(self, layout: str) -> None:
        self.massaging = layout == "af_dm05"
        self.keys = _MOTORS + _TAPS + (_MASSAGE_AND_SAVE if self.massaging else b"")
        self.held: tuple[int, int] | None = None
        self.lost_held = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            if action == "disconnect":
                self.lost_held |= self.held is not None
            self.held = None  # Only the end of the refresh releases a motor.
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError(f"Unexpected Diamond Mattress {action} on {uuid}")
        if len(data) != 5 or data[:3] != b"\x6e\x01\x00" or data[4] != sum(data[:4]) & 0xFF:
            raise ValueError(f"Invalid Diamond Mattress frame {data.hex()}")
        key = data[3]
        if key not in self.keys:
            raise ValueError(f"No button sends {data.hex()} on this layout")
        if self.held is not None and (key, now_ms) != self.held:
            raise ValueError("A held motor refreshes every 150 ms with its own key")
        if key in _MOTORS:
            self.held = key, now_ms + _REFRESH_MS
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if name == "fault:link_loss" and self.lost_held and detail == _NOT_CONNECTED:
                return "The link dropped while the button was held. No release is owed."
            return None
        if (
            not self.massaging
            and name.startswith("memory_program_")
            and error == "ServiceValidationError"
        ):
            return "AF-DM06 recalls both memories and saves neither."
        if error == "unsupported" and not detail and name.startswith("massage_"):
            return (
                "AF-DM05 only has head massage, foot massage and mode."
                if self.massaging
                else "AF-DM06 has no massage."
            )
        return None


def build(route: Route) -> Recipe | None:
    layout = route.entry_data.get("product_type")
    if (
        route.variant not in (None, "auto")
        or layout not in ("af_dm05", "af_dm06")
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
        or not {"write", "write-without-response"}.intersection(
            gatt_properties(route.layout, _WRITE)
        )
    ):
        return None
    return Recipe(
        DiamondMattress(layout),
        renew=(1200, 800),
        stop_ms=1375,
        loss_after_ms=200,
        extra={
            "fault:link_loss": method("move_back_up"),
            "after_reconnect:legs_down": method("move_legs_down"),
        },
    )
