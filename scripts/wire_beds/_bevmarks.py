"""P1 for com.loctek.powerbedapp 1.0.3 (3), layouts S5-V1 and S5-V2.

The app traces FFF0/FFF2 writes and unsolicited FFF1 massage reports. It has no
position report, query, login or acknowledgment. The GATT properties, the report
schedule, the initial settings and the level a power key leaves are synthetic,
and so is the effect of a reset, which only the key itself shows.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
# Slots each layout saves. Zero gravity is slot 5 and recall only.
_SLOTS = {"s5_v1": (3, 4), "s5_v2": (1, 2, 3, 4)}
_NOT_CONNECTED = (
    "The bed is not connected. Check that it is powered on and in range, then try again."
)
_UNAVAILABLE = (
    "Choose a control and value offered by the selected Bevmarks layout "
    "(holds must be 1 to 30,000 milliseconds)."
)


def _crc(body: bytes) -> bytes:
    result = 0xFFFF
    for value in body:
        result ^= value
        for _ in range(8):
            result = (result >> 1) ^ (0xA001 if result & 1 else 0)
    return result.to_bytes(2, "little")


class Bevmarks:
    loss_deadline_ms = 300  # Next 200 ms tick and 100 ms release delay.

    def __init__(self, layout: str) -> None:
        self.massage = layout == "s5_v2"
        self.slots = _SLOTS[layout]
        self.subscribed = self.lost_held = False
        self.active: tuple[int, int] | None = None
        self.head, self.foot, self.minutes, self.mode = 2, 3, 9, 1

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "disconnect":
            self.lost_held = self.active == (1, 1)
            self.active = None
            self.subscribed = False
        elif action == "before" and self.subscribed:
            if self.active:
                raise ValueError("Motor action ended before release")
            notify(_NOTIFY, self._report(0x26))
        elif action == "write" and uuid == _WRITE and self.subscribed:
            if self._write(data):
                notify(_NOTIFY, self._report(0x27))
        else:
            raise ValueError("Unexpected Bevmarks GATT operation")
        return b""

    def _report(self, opcode: int) -> bytes:
        # Byte 3 is the light the app stores and never shows; byte 8 it ignores.
        body = bytes((opcode, 2, self.head << 4 | self.foot, self.minutes, self.mode, 0, 1))
        return b"\x9b\x00" + body + bytes(10) + b"\x9d"  # The app checks no CRC.

    def _write(self, frame: bytes) -> bool:
        """Apply one key and return whether the massage report changed."""
        if len(frame) != 20 or frame[:2] != b"\x9b\x00" or frame[-1] != 0x9D:
            raise ValueError("Invalid Bevmarks envelope")
        if any(frame[4:17]) or _crc(frame[2:17]) != frame[17:19]:
            raise ValueError("Invalid Bevmarks padding or CRC")
        op, key = frame[2:4]
        if self.active and (op, key) not in (self.active, (3, self.active[1])):
            raise ValueError("Expected release of the active motor")
        if op in (1, 2, 3) and key in (1, 2):
            self.active = None if op == 3 else (op, key)
            return False
        if op == 5 and key in (2, 10) or op == 6 and key in self.slots:
            return False
        if op == 7 and key in (*self.slots, 5):
            return False
        if not self.massage:
            raise ValueError(f"S5-V1 has no key {op:02x}/{key:02x}")
        if op in (0x0C, 0x12) and not key:
            self.head = max(0, min(7, self.head + (1 if op == 0x0C else -1)))
        elif op in (0x11, 0x0D) and not key:
            self.foot = max(0, min(7, self.foot + (1 if op == 0x11 else -1)))
        elif op == 0x0E and key in (0, 1):
            self.head = self.foot = key
        elif op == 0x0F and key < 60:
            self.minutes = key
        elif op == 0x10 and key < 4:
            self.mode = key
        else:
            raise ValueError(f"Unknown Bevmarks key {op:02x}/{key:02x}")
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if (
                name == "fault:link_loss"
                and self.lost_held
                and error == "BedNotConnectedError"
                and detail == _NOT_CONNECTED
            ):
                return "Back motion lost its link before the second tick. A replacement link cannot carry the old release."
            return None
        if error == "ServiceValidationError" and detail == _UNAVAILABLE:
            if name in ("lights_on", "lights_off"):
                return "The app's light button is the phone's torch."
            if self.massage and name == "preset_reading":
                return "S5-V2 keeps M2 in the slot S5-V1 names Read books."
            if not self.massage and name.startswith(("massage_", "memory_")):
                return "S5-V1 has no massage and names its presets."
            return None
        if error == "unsupported" and not detail:
            return "Neither layout has this control."
        return None


def build(route: Route) -> Recipe | None:
    layout = route.entry_data.get("product_type")
    if (
        route.variant not in (None, "auto")
        or not isinstance(layout, str)
        or layout not in _SLOTS
    ):
        return None
    props = route.layout.get("properties", {})
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    modes = {"write", "write-without-response"}
    if (
        not {_WRITE, _NOTIFY}.issubset(chars)
        or modes.isdisjoint(props.get(_WRITE, props.get("*", modes)))
        or "notify" not in props.get(_NOTIFY, props.get("*", ("notify",)))
    ):
        return None
    return Recipe(
        Bevmarks(layout),
        lease_control="back_up",
        renew=(1200, 800),
        loss_after_ms=150,
        extra={
            "fault:link_loss": method("move_back_up"),
            "after_reconnect:feet_down": method("move_feet_down"),
        },
        observe_after={"after_reconnect:feet_down": ("layout", "status")},
    )
